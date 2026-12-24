from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agent_platform.inventory import (
    AUDIT_STATUS_ALLOWLIST,
    CommandResult,
    InventoryCollector,
    home_relative,
    redact,
    shorten_file_urls,
)

REDACTED = "<redacted>"


def fake_secret(prefix: str = "sk-") -> str:
    # Built at runtime so the test file never contains a credential-shaped literal.
    return prefix + "x" * 40


class InventoryTests(unittest.TestCase):
    def test_redact_removes_secret_values_and_sensitive_environment_keys(self) -> None:
        source = {
            "OPENAI_API_KEY": "sk-secret",
            "nested": {"token": "bearer-value", "status": "configured"},
            "url": "https://example.test/path?api_key=secret&safe=yes",
        }

        sanitized = redact(source)

        self.assertEqual(sanitized["OPENAI_API_KEY"], "<redacted>")
        self.assertEqual(sanitized["nested"]["token"], "<redacted>")
        self.assertNotIn("secret", json.dumps(sanitized))
        self.assertIn("safe=yes", sanitized["url"])

    def test_collector_records_missing_hanging_and_ready_runners(self) -> None:
        results = {
            ("openclaw", "--version"): CommandResult(0, "2026.2.3-1", "", False),
            ("claude", "--version"): CommandResult(0, "2.1.39", "", False),
            ("codex", "--version"): CommandResult(None, "", "", True),
        }

        def locate(command: str) -> str | None:
            return None if command == "groq" else f"/usr/local/bin/{command}"

        def run(command: tuple[str, ...], timeout: float) -> CommandResult:
            return results.get(command, CommandResult(0, "1.0.0", "", False))

        with tempfile.TemporaryDirectory() as directory:
            collector = InventoryCollector(
                locate=locate,
                run=run,
                home=Path(directory),
                repositories=[],
            )
            inventory = collector.collect()

        runners = inventory["runners"]
        self.assertEqual(runners["openclaw"]["status"], "ready")
        self.assertEqual(runners["codex"]["status"], "timeout")
        self.assertEqual(runners["groq"]["status"], "missing")
        self.assertEqual(inventory["schema_version"], "1.1")

    def test_repository_inventory_does_not_include_diff_contents(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory) / "repo"
            repo.mkdir()

            def run(command: tuple[str, ...], timeout: float) -> CommandResult:
                if command[-2:] == ("status", "--porcelain=v1"):
                    return CommandResult(0, " M secret.txt\n?? new.txt", "", False)
                if command[-2:] == ("rev-parse", "--show-toplevel"):
                    return CommandResult(0, str(repo), "", False)
                if command[-3:] == ("rev-parse", "--abbrev-ref", "HEAD"):
                    return CommandResult(0, "main", "", False)
                if command[-2:] == ("rev-parse", "HEAD"):
                    return CommandResult(0, "abc123", "", False)
                return CommandResult(1, "", "not available", False)

            collector = InventoryCollector(
                locate=lambda _: None,
                run=run,
                home=Path(directory),
                repositories=[repo],
            )
            repository = collector.collect()["repositories"][0]

        self.assertTrue(repository["dirty"])
        self.assertEqual(repository["changed_files"], ["secret.txt", "new.txt"])
        self.assertNotIn("contents", repository)

    def test_git_status_takes_no_optional_locks(self) -> None:
        calls: list[tuple[str, ...]] = []

        def run(command: tuple[str, ...], timeout: float) -> CommandResult:
            calls.append(command)
            return CommandResult(0, "", "", False)

        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory).resolve()
            InventoryCollector(locate=lambda _: None, run=run, home=repo, repositories=[repo]).collect()

        status = [command for command in calls if "status" in command]
        self.assertEqual(status, [("git", "-C", str(repo), "--no-optional-locks", "status", "--porcelain=v1")])

    def test_configured_boolean_is_not_redacted(self) -> None:
        self.assertEqual(redact({"credential_configured": True}), {"credential_configured": True})

    def test_ecc_inventory_checks_known_installation_surfaces(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / ".claude" / "skills" / "everything-claude-code").mkdir(parents=True)
            inventory = InventoryCollector(
                locate=lambda _: None,
                run=lambda command, timeout: CommandResult(1, "", "", False),
                home=home,
                repositories=[],
            ).collect()

        self.assertTrue(inventory["ecc"]["claude"]["present"])
        self.assertFalse(inventory["ecc"]["codex"]["present"])

    def test_retired_kimi_is_not_collected_even_when_configured(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / ".kimi" / "skills" / "everything-claude-code").mkdir(parents=True)
            keys = {"KIMI_API_KEY": fake_secret(), "MOONSHOT_API_KEY": fake_secret()}
            with mock.patch.dict(os.environ, keys):
                inventory = InventoryCollector(
                    locate=lambda command: f"/usr/local/bin/{command}",
                    run=lambda command, timeout: CommandResult(0, "1.0.0", "", False),
                    home=home,
                    repositories=[],
                ).collect()

        for section in ("runners", "providers", "ecc"):
            with self.subTest(section=section):
                self.assertNotIn("kimi", inventory[section])

    def test_openclaw_inventory_keeps_metadata_but_drops_device_tokens(self) -> None:
        payloads = {
            ("openclaw", "agents", "list", "--bindings", "--json"): [
                {"id": "main", "isDefault": True, "bindings": 2, "routes": ["private-route"]}
            ],
            ("openclaw", "plugins", "list", "--json"): {
                "plugins": [{"id": "memory", "enabled": True, "status": "loaded", "configJsonSchema": {"secret": "x"}}]
            },
            ("openclaw", "cron", "list", "--all", "--json", "--timeout", "3000"): {
                "jobs": [{"id": "job-1", "enabled": True, "prompt": "do not save me"}]
            },
            ("openclaw", "devices", "list", "--json", "--timeout", "3000"): {
                "paired": [{"role": "operator", "tokens": ["secret"], "publicKey": "secret"}],
                "pending": [],
            },
            ("openclaw", "models", "list", "--json"): {
                "models": [{"key": "provider/model", "available": True, "contextWindow": 42}]
            },
        }

        def run(command: tuple[str, ...], timeout: float) -> CommandResult:
            if command == ("openclaw", "--version"):
                return CommandResult(0, "2026.2.3-1", "", False)
            if command in payloads:
                return CommandResult(0, json.dumps(payloads[command]), "", False)
            return CommandResult(1, "", "missing", False)

        with tempfile.TemporaryDirectory() as directory:
            inventory = InventoryCollector(
                locate=lambda command: "/bin/openclaw" if command == "openclaw" else None,
                run=run,
                home=Path(directory),
                repositories=[],
            ).collect()

        openclaw = inventory["openclaw"]
        self.assertEqual(openclaw["devices"], {"paired_count": 1, "pending_count": 0, "roles": ["operator"]})
        self.assertEqual(openclaw["cron"], {"job_count": 1, "enabled_count": 1})
        self.assertNotIn("secret", json.dumps(openclaw))
        self.assertNotIn("private-route", json.dumps(openclaw))

    def test_sensitive_key_matrix(self) -> None:
        secret = fake_secret()
        sensitive = [
            # Existing names.
            "api_key",
            "apikey",
            "api-key",
            "OPENAI_API_KEY",
            "token",
            "TOKEN",
            "github_token",
            "x-auth-token",
            "secret",
            "client_secret",
            "password",
            "db_password",
            "credential",
            "aws_credential",
            "authorization",
            "Authorization",
            # Requested names and their case/separator variants.
            "private_key",
            "PRIVATE_KEY",
            "private-key",
            "privateKey",
            "PrivateKey",
            "privatekey",
            "accessToken",
            "access_token",
            "ACCESS_TOKEN",
            "accesstoken",
            "refreshToken",
            "refresh_token",
            "REFRESH-TOKEN",
            "refreshtoken",
            "clientSecret",
            "ClientSecret",
            "clientsecret",
            "passphrase",
            "PASSPHRASE",
            "key_passphrase",
            "keyPassphrase",
            "cookie",
            "Cookie",
            "session_cookie",
            "cookies",
            "bearer",
            "BEARER",
            "bearer_value",
            "api_keys",
            "apiKeys",
            "API_KEYS",
            "tokens",
            "TOKENS",
            "Tokens",
            "secrets",
            "SECRETS",
            "client_secrets",
            "passwords",
            "PASSWORDS",
            "user_passwords",
            # Irregular casing that a camelCase split alone would break apart.
            "PaSsWoRd",
            "tOkEn",
            "pRiVaTe_KeY",
            "aPi_kEy",
            "SeCrEtS",
            "cLiEnTsEcReT",
            "pAsSpHrAsE",
            # Compact and dotted names fail closed after normalization.
            "PRIVATEKEYPRESENT",
            "PrivateKEYValue",
            "OPENAIAPIKEY",
            "x.auth.TOKEN",
            "Api.Key",
            "private.key",
            "AUTHORIZATIONHEADER",
            "SESSIONCOOKIEJAR",
            "DBPASSWORDHASH",
            # Words that merely contain a token are redacted too (fail closed).
            "tokenizer",
            "Tokenizer",
            "secretary",
            "credentials",
            "credentials_method",
        ]
        for key in sensitive:
            with self.subTest(key=key):
                self.assertEqual(redact({key: secret}), {key: REDACTED})
                self.assertEqual(redact({key: "opaque"}), {key: REDACTED})
                self.assertEqual(redact({key: [secret]}), {key: REDACTED})
                self.assertEqual(redact({key: {"inner": secret}}), {key: REDACTED})

        unrelated = [
            "monkey",
            "keyboard",
            "key",
            "public_key_id",
            "name",
            "status",
            "passage",
            "cookbook",
            "auth_policy",
            "auth_status",
            "path",
            "turnkey",
            "private",
            "api",
            "apiversion",
            "keyprivate",
            "task-list",
        ]
        for key in unrelated:
            with self.subTest(key=key):
                self.assertEqual(redact({key: "opaque"}), {key: "opaque"})

    def test_requested_examples(self) -> None:
        secret = "sk-" + "live-1"
        self.assertNotIn(secret, json.dumps(redact({"tokens": [secret]})))
        self.assertEqual(redact({"tokens": ["a", {"secrets": [secret]}]}), {"tokens": REDACTED})
        self.assertEqual(redact({"private_key": "x"}), {"private_key": REDACTED})
        self.assertEqual(redact({"passphrase": "x"}), {"passphrase": REDACTED})
        self.assertEqual(redact({"plaintext_secret_count": 0}), {"plaintext_secret_count": 0})

    def test_secret_metadata_matrix(self) -> None:
        numeric_keys = [
            "plaintext_secret_count",
            "unresolved_secret_ref_count",
            "token_count",
            "api_key_count",
            "input_tokens",
            "output_tokens",
            "projected_always_on_tokens",
            "secretCount",
            "SECRETCOUNT",
            "apikeycount",
            "sEcReTcOuNt",
            "Secret_TOKENS",
        ]
        for key in numeric_keys:
            for value in (0, 7, 1.5):
                with self.subTest(key=key, value=value):
                    self.assertEqual(redact({key: value}), {key: value})
            for value in (True, False, None, "0", fake_secret(), [1], {"n": 1}):
                with self.subTest(key=key, value=value):
                    self.assertEqual(redact({key: value}), {key: REDACTED})

        # Non-sensitive counts are untouched in any type; a sensitive key without a
        # metadata suffix is redacted even when its value is a number.
        self.assertEqual(redact({"job_count": "3", "enabled_count": 2}), {"job_count": "3", "enabled_count": 2})
        self.assertEqual(redact({"tokens_total": 4, "tokens": 4}), {"tokens_total": REDACTED, "tokens": REDACTED})
        # A compact suffix counts only when the rest still names a secret.
        self.assertEqual(redact({"maxtokens": 4, "PRESENT": 1}), {"maxtokens": REDACTED, "PRESENT": 1})
        self.assertEqual(redact({"PRIVATEKEYPRESENT": "yes"}), {"PRIVATEKEYPRESENT": REDACTED})

        status_keys = [
            "token_status",
            "secret_configured",
            "credential_configured",
            "api_key_present",
            "private_key_present",
            "password-status",
            "cookieConfigured",
            "PRIVATEKEYPRESENT",
            "secretconfigured",
            "Private.Key.Status",
            "privateKEYPRESENT",
            "pRiVaTeKeYpReSeNt",
        ]
        for key in status_keys:
            for value in (True, False, None):
                with self.subTest(key=key, value=value):
                    self.assertEqual(redact({key: value}), {key: value})
            for value in ("clean", "configured", fake_secret(), 0, 1, 2.5, [True], {"ok": True}, []):
                with self.subTest(key=key, value=value):
                    self.assertEqual(redact({key: value}), {key: REDACTED})

        # Opaque strings without credential prefixes are still redacted under sensitive keys.
        for key in ("tokens", "api_keys", "secret", "bearer"):
            with self.subTest(key=key):
                self.assertEqual(redact({key: "abc123"}), {key: REDACTED})

        # Other sensitive keys keep their existing boolean behavior.
        self.assertEqual(redact({"token": True, "secret": False}), {"token": True, "secret": False})
        self.assertEqual(redact({"token": None}), {"token": REDACTED})

    def test_audit_status_allowlist(self) -> None:
        self.assertEqual(AUDIT_STATUS_ALLOWLIST, {"secrets_audit_status": frozenset({"clean"})})
        key = "secrets_audit_status"
        for value in ("clean", True, False, None):
            with self.subTest(value=value):
                self.assertEqual(redact({key: value}), {key: value})
        for value in (
            "dirty",
            "clean ",
            " clean",
            "CLEAN",
            "Clean",
            "",
            fake_secret(),
            fake_secret("ghp_"),
            ["clean"],
            {"clean": True},
            0,
            1.0,
        ):
            with self.subTest(value=value):
                self.assertEqual(redact({key: value}), {key: REDACTED})
        # The exception is exact: normalized or neighbouring keys get no allowance.
        for other in ("SECRETS_AUDIT_STATUS", "secretsAuditStatus", "secret_audit_status", "secrets-audit-status"):
            with self.subTest(key=other):
                self.assertEqual(redact({other: "clean"}), {other: REDACTED})

    def test_redaction_urls_nesting_idempotence_and_nonmutation(self) -> None:
        secret = fake_secret()
        source = {
            "outer": [
                {"endpoint": f"https://user:{secret}@example.test/p?accessToken={secret}&token_count=3&safe=yes"},
                ({"clientSecret": secret, "label": "kept"},),
                {"deep": {"private_key": secret, "plaintext_secret_count": 0, "secrets_audit_status": "clean"}},
            ],
            "tokenizer": "dropped",
            "label": "kept",
        }
        snapshot = json.dumps(source, sort_keys=True)
        sanitized = redact(source)
        self.assertEqual(json.dumps(source, sort_keys=True), snapshot)
        self.assertNotIn(secret, repr(sanitized))
        url = sanitized["outer"][0]["endpoint"]
        self.assertIn("safe=yes", url)
        # URL query values get no metadata or allowlist exemptions.
        self.assertIn("token_count=%3Credacted%3E", url)
        self.assertEqual(sanitized["outer"][1][0], {"clientSecret": REDACTED, "label": "kept"})
        self.assertEqual(
            sanitized["outer"][2]["deep"],
            {"private_key": REDACTED, "plaintext_secret_count": 0, "secrets_audit_status": "clean"},
        )
        self.assertEqual(sanitized["tokenizer"], REDACTED)
        self.assertEqual(sanitized["label"], "kept")
        self.assertEqual(redact(sanitized), sanitized)
        self.assertEqual(redact({"tokens": REDACTED}), {"tokens": REDACTED})

    def test_redact_removes_sensitive_url_fragment_parameters(self) -> None:
        self.assertEqual(redact({"u": "https://h/p#access_token=VALUE"}), {"u": "https://h/p#access_token=%3Credacted%3E"})
        # Anchors and path segments are kept exactly.
        for kept in ("https://h/p#section", "https://api.example/botVALUE/getMe", "https://h/p#a/b?c"):
            with self.subTest(url=kept):
                self.assertEqual(redact({"u": kept}), {"u": kept})
        secret = fake_secret()
        cases = {
            f"https://h/p#state=ok&id_token={secret}": "https://h/p#state=ok&id_token=%3Credacted%3E",
            f"https://h/p#token={secret}&token={secret}": "https://h/p#token=%3Credacted%3E&token=%3Credacted%3E",
            "https://h/p#access_token=&x=": "https://h/p#access_token=%3Credacted%3E&x=",
            f"https://h/p#access%5Ftoken={secret}": "https://h/p#access_token=%3Credacted%3E",
            f"https://h/p#Client-Secret={secret}": "https://h/p#Client-Secret=%3Credacted%3E",
            f"https://h/p#API.Key={secret}": "https://h/p#API.Key=%3Credacted%3E",
            # Fragment parameters, like query parameters, get no metadata exemptions.
            "https://h/p#token_count=3&secrets_audit_status=clean": (
                "https://h/p#token_count=%3Credacted%3E&secrets_audit_status=%3Credacted%3E"
            ),
            f"https://h/p?token={secret}#refresh_token={secret}&view=1": (
                "https://h/p?token=%3Credacted%3E#refresh_token=%3Credacted%3E&view=1"
            ),
            f"file:///tmp/x#secret={secret}": "file:///tmp/x#secret=%3Credacted%3E",
        }
        for url, expected in cases.items():
            with self.subTest(url=url.replace(secret, "SECRET")):
                sanitized = redact({"u": url})
                self.assertEqual(sanitized, {"u": expected})
                self.assertNotIn(secret, repr(sanitized))
                self.assertEqual(redact(sanitized), sanitized)

    def test_redact_replaces_a_url_with_an_invalid_port(self) -> None:
        secret = fake_secret()
        for port in ("99999", "abc", "-1", "80:90"):
            for userinfo in ("", f"user:{secret}@"):
                with self.subTest(port=port, userinfo=bool(userinfo)):
                    self.assertEqual(redact({"u": f"http://{userinfo}host:{port}/"}), {"u": "<redacted-url>"})

    def test_redact_keeps_the_brackets_of_an_ipv6_host(self) -> None:
        secret = fake_secret()
        cases = {
            "http://[::1]:80/": "http://[::1]:80/",
            "http://[::1]/p#section": "http://[::1]/p#section",
            f"http://user:{secret}@[2001:DB8::1]:8080/p?token={secret}": "http://[2001:db8::1]:8080/p?token=%3Credacted%3E",
            f"http://user:{secret}@[::1]:99999/": "<redacted-url>",
            f"http://user:{secret}@[::1/": "<redacted-url>",
            # Without the userinfo, the host has an unpaired bracket.
            "http://user[@v1.a]/": "<redacted-url>",
            # An IPvFuture literal is bracketed too and may have no colon.
            "http://[v1.abc]/": "http://[v1.abc]/",
        }
        for url, expected in cases.items():
            with self.subTest(url=url.replace(secret, "SECRET")):
                sanitized = redact(url)
                self.assertEqual(sanitized, expected)
                self.assertEqual(redact(sanitized), sanitized)

    def test_redact_replaces_a_url_whose_path_could_become_its_host(self) -> None:
        # Older supported Python releases write these back as "http://a:token",
        # so a second redact would read the path as a host and port.
        for url in ("http:////a:token", "http://user@//a:token", "http://:0//a:token", "file:////a/b", "x:////a?b=1"):
            with self.subTest(url=url):
                sanitized = redact(url)
                self.assertEqual(sanitized, "<redacted-url>")
                self.assertEqual(redact(sanitized), sanitized)
        # With a host, or with one leading slash, the path is unambiguous.
        for kept in ("http://h//a:token", "file:///a//b"):
            with self.subTest(url=kept):
                self.assertEqual(redact(kept), kept)

    def test_redact_replaces_a_url_that_cannot_be_encoded(self) -> None:
        # JSON input can hold a lone surrogate, which has no UTF-8 encoding.
        for url in ("http://h/?a=\ud800", "http://h/#a=\udfff", "http://h/?\ud800=1"):
            with self.subTest(url=ascii(url)):
                self.assertEqual(redact({"u": url}), {"u": "<redacted-url>"})

    def test_paths_under_home_are_written_home_relative(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            (home / ".claude" / "skills" / "everything-claude-code").mkdir(parents=True)
            repo = home / "code" / "repo"
            repo.mkdir(parents=True)
            sibling = Path(directory) / "home-other" / "repo"
            sibling.mkdir(parents=True)
            resolved = str(home.resolve())

            def locate(command: str) -> str | None:
                # One runner reports the unresolved spelling of the home path.
                return f"{home}/.local/bin/{command}" if command in ("codex", "gemini", "node") else None

            def run(command: tuple[str, ...], timeout: float) -> CommandResult:
                if command == ("codex", "--version"):
                    return CommandResult(0, f"codex 1.0 ({resolved}/.nvm/codex)", "", False)
                if command == ("gemini", "--version"):
                    return CommandResult(0, f"file://{resolved}/g.js?token=hunter2&next={resolved}/p", "", False)
                if command == ("node", "--version"):
                    return CommandResult(0, f"file://localhost{resolved}/n.js", "", False)
                if command[-2:] == ("rev-parse", "--show-toplevel"):
                    return CommandResult(0, command[2], "", False)
                if command[-2:] == ("status", "--porcelain=v1"):
                    return CommandResult(0, "", "", False)
                return CommandResult(0, "main", "", False)

            inventory = InventoryCollector(
                locate=locate,
                run=run,
                home=home,
                repositories=[repo, sibling],
            ).collect()

        text = json.dumps(inventory)
        self.assertNotIn(str(home) + "/", text)
        self.assertNotIn(resolved + "/", text)
        self.assertEqual(inventory["installations"]["claude_config"]["path"], "~/.claude")
        self.assertEqual(inventory["ecc"]["claude"]["path"], "~/.claude/skills/everything-claude-code")
        self.assertEqual(inventory["runners"]["codex"]["executable"], "~/.local/bin/codex")
        self.assertEqual(inventory["runners"]["codex"]["version"], "codex 1.0 (~/.nvm/codex)")
        # A file:// URL under home is still redacted as a URL before it is
        # shortened to a plain "~" path.
        gemini_version = inventory["runners"]["gemini"]["version"]
        self.assertNotIn("hunter2", text)
        self.assertTrue(gemini_version.startswith("~/g.js?"), gemini_version)
        self.assertIn("token=%3Credacted%3E", gemini_version)
        # The non-sensitive query value is rewritten before redaction
        # percent-encodes it.
        self.assertIn("next=~%2Fp", gemini_version)
        self.assertEqual(inventory["runners"]["node"]["version"], "~/n.js")
        self.assertEqual(inventory["repositories"][0]["path"], "~/code/repo")
        # A sibling folder whose name only starts with the home folder name
        # is outside home and keeps its absolute path.
        self.assertTrue(inventory["repositories"][1]["path"].endswith("/home-other/repo"))
        self.assertFalse(inventory["repositories"][1]["path"].startswith("~"))

    def test_home_relative_matches_only_at_path_boundaries(self) -> None:
        homes = ("/Users/al",)
        self.assertEqual(home_relative("/Users/al", homes), "~")
        self.assertEqual(home_relative("/Users/al/x", homes), "~/x")
        self.assertEqual(home_relative("/Users/alice/x", homes), "/Users/alice/x")
        self.assertEqual(home_relative("/x/Users/al/y", homes), "/x/Users/al/y")
        self.assertEqual(home_relative("(/Users/al)", homes), "(~)")
        self.assertEqual(home_relative("/users/AL/x", homes), "~/x")
        self.assertEqual(home_relative("file:///Users/al/x.js:10", homes), "file:///~/x.js:10")
        self.assertEqual(home_relative("FILE://localhost/Users/al/x", homes), "FILE://localhost/~/x")
        self.assertEqual(home_relative("ssh://host/Users/al/t", homes), "ssh://host/~/t")
        self.assertEqual(home_relative("profile://localhost/Users/al/x", homes), "profile://localhost/~/x")
        self.assertEqual(home_relative("file://localhost/Users/alice/x", homes), "file://localhost/Users/alice/x")
        # Encoded paths are left for scripts/check_inventories.py to flag;
        # nothing is decoded, so "%23" cannot turn into a URL fragment.
        self.assertEqual(
            home_relative("https://e.test/?next=%2FUsers%2Fal%23s&token=v", homes),
            "https://e.test/?next=%2FUsers%2Fal%23s&token=v",
        )
        self.assertEqual(home_relative("?next=%2FUsers%2Falice", homes), "?next=%2FUsers%2Falice")
        self.assertEqual(
            shorten_file_urls(["file:///~/x?a=1", "FILE://localhost/~", "file:///~x", "profile:///~/x", "ssh://h/~/x"]),
            ["~/x?a=1", "~", "file:///~x", "profile:///~/x", "ssh://h/~/x"],
        )
        self.assertEqual(home_relative("/Users/al.bak", homes), "/Users/al.bak")
        self.assertEqual(home_relative({"k": ["/Users/al/a", 1]}, homes), {"k": ["~/a", 1]})

    def test_committed_inventories_are_stable_under_redaction(self) -> None:
        root = Path(__file__).resolve().parents[1] / "inventories"
        for path in sorted(root.glob("**/*.json")):
            with self.subTest(path=path.name):
                document = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(redact(document), document)


class EccPluginTests(unittest.TestCase):
    def collect(self, outputs: dict[str, object], *, home: Path | None = None) -> dict[str, Any]:
        """Collect with fake CLIs; ``outputs`` maps a harness to a payload or a ``CommandResult``."""
        self.calls: list[tuple[tuple[str, ...], float]] = []

        def run(command: tuple[str, ...], timeout: float) -> CommandResult:
            if command[1:] != ("plugin", "list", "--json"):
                return CommandResult(0, "1.0.0", "", False)
            self.calls.append((command, timeout))
            output = outputs[command[0]]
            if isinstance(output, CommandResult):
                return output
            return CommandResult(0, json.dumps(output), "", False)

        with tempfile.TemporaryDirectory() as directory:
            return InventoryCollector(
                locate=lambda name: f"/usr/local/bin/{name}" if name in outputs else None,
                run=run,
                home=home or Path(directory),
                repositories=[],
            ).collect()

    def claude(self, output: object) -> dict[str, Any]:
        result: dict[str, Any] = self.collect({"claude": output})["ecc_plugins"]["claude"]
        return result

    def test_one_plugin_per_harness(self) -> None:
        inventory = self.collect(
            {
                "claude": [{"id": "ecc@ecc", "version": "2.2.2", "scope": "user", "enabled": True}],
                "codex": {"installed": [{"pluginId": "everything-claude-code@m", "version": "2.2.2", "enabled": True}]},
            }
        )
        self.assertEqual(
            inventory["ecc_plugins"],
            {
                "claude": {
                    "status": "detected",
                    "reason": None,
                    "count": 1,
                    "plugins": [{"id": "ecc@ecc", "version": "2.2.2", "scope": "user", "enabled": True}],
                },
                "codex": {
                    "status": "detected",
                    "reason": None,
                    "count": 1,
                    "plugins": [{"id": "everything-claude-code@m", "version": "2.2.2", "scope": None, "enabled": True}],
                },
            },
        )
        self.assertEqual(
            self.calls,
            [(("claude", "plugin", "list", "--json"), 15.0), (("codex", "plugin", "list", "--json"), 15.0)],
        )
        # The legacy skill folder report is separate and unchanged.
        self.assertEqual(set(inventory["ecc"]["claude"]), {"present", "surface", "path"})
        self.assertFalse(inventory["ecc"]["claude"]["present"])

    def test_two_claude_scopes_count_twice_and_disabled_is_listed(self) -> None:
        found = self.claude(
            [
                {"id": "ecc@ecc", "scope": "user", "enabled": True},
                {"id": "ecc@ecc", "scope": "project", "enabled": False},
            ]
        )
        self.assertEqual((found["status"], found["count"]), ("detected", 2))
        self.assertEqual([item["scope"] for item in found["plugins"]], ["user", "project"])
        self.assertEqual([item["enabled"] for item in found["plugins"]], [True, False])

    def test_absent_when_no_ecc_entry_is_listed(self) -> None:
        absent = {"status": "absent", "reason": None, "count": 0, "plugins": []}
        others = [{"id": name} for name in ("eccentric@x", "other@ecc", "ECC@x", "my-ecc", " ecc@x")]
        for payload in ([], {"installed": []}, {"plugins": []}, others, [{"id": "ecc@ecc", "installed": False}]):
            with self.subTest(payload=payload):
                self.assertEqual(self.claude(payload), absent)

    def test_accepted_shapes_and_values(self) -> None:
        entry = {"id": "ecc"}
        for payload in (
            [entry],
            {"installed": [entry]},
            {"plugins": [entry]},
            {"installed": [entry], "plugins": [{"id": "ecc"}, {"id": "ecc"}]},
            {"installed": None, "plugins": [entry]},
        ):
            with self.subTest(payload=payload):
                self.assertEqual(self.claude(payload)["count"], 1)
        found = self.claude([{"id": "ecc", "version": 2, "scope": ["user"], "enabled": "yes", "installed": 0}])
        self.assertEqual(found["plugins"], [{"id": "ecc", "version": None, "scope": None, "enabled": None}])
        found = self.claude([{"id": "ecc", "version": "v" * 300, "scope": "s" * 300}])
        self.assertEqual((found["plugins"][0]["version"], found["plugins"][0]["scope"]), ("v" * 200, "s" * 200))

    def assert_unknown(self, found: dict[str, Any], reason: str) -> None:
        self.assertEqual(found, {"status": "unknown", "reason": reason, "count": None, "plugins": []})

    def test_each_unknown_reason(self) -> None:
        inventory = self.collect({})
        for harness in ("claude", "codex"):
            self.assert_unknown(inventory["ecc_plugins"][harness], "cli-missing")
        self.assertEqual(self.calls, [])
        listing = json.dumps([{"id": "ecc"}])
        self.assert_unknown(self.claude(CommandResult(None, listing, "", True)), "timeout")
        for code in (1, None):
            self.assert_unknown(self.claude(CommandResult(code, listing, "boom", False)), "command-failed")
        for stdout in ("", "not json", "[" * 200_000, "9" * 10_000):
            with self.subTest(stdout=stdout[:10]):
                self.assert_unknown(self.claude(CommandResult(0, stdout, "", False)), "unreadable-output")

    def test_output_that_is_not_text_is_unreadable(self) -> None:
        def run(command: tuple[str, ...], timeout: float) -> CommandResult:
            raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

        with tempfile.TemporaryDirectory() as directory:
            collector = InventoryCollector(locate=lambda name: f"/bin/{name}", run=run, home=Path(directory), repositories=[])
            self.assert_unknown(collector._ecc_plugin_list("claude"), "unreadable-output")

    def test_malformed_entries_make_the_whole_result_unreadable(self) -> None:
        good = {"id": "ecc@ecc"}
        bad_entries: list[object] = [
            "ecc",
            None,
            [],
            {},
            {"id": ""},
            {"id": 1, "pluginId": "ecc"},
            {"id": None, "pluginId": "ecc"},
            {"pluginId": ""},
            {"name": "ecc", "installed": False},
        ]
        for bad in bad_entries:
            with self.subTest(bad=bad):
                self.assert_unknown(self.claude([good, bad]), "unreadable-output")
        for payload in (None, 1, "ecc", {}, {"installed": {}}, {"items": [good]}):
            with self.subTest(payload=payload):
                self.assert_unknown(self.claude(payload), "unreadable-output")

    def test_other_fields_and_streams_are_never_copied(self) -> None:
        secret = fake_secret()
        entry = {"id": "ecc", "installPath": secret, "token": secret, "env": {"KEY": secret}}
        stdout = json.dumps({"installed": [entry], "available": [secret]})
        for result in (
            CommandResult(0, stdout, secret, False),
            CommandResult(1, secret, secret, False),
            CommandResult(0, secret, secret, False),
        ):
            with self.subTest(returncode=result.returncode):
                self.assertNotIn(secret, json.dumps(self.claude(result)))

    def test_kept_strings_are_redacted_before_they_are_cut(self) -> None:
        secret = fake_secret()
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            resolved = str(home.resolve())
            padding = "a" * 180
            entries = [
                {"id": f"ecc@{resolved}/market", "version": f"{resolved}/v", "scope": f"https://u:{secret}@h.test/{padding}"},
                # Cutting first would drop the "@" and leave the password as a port.
                {"id": "ecc", "version": f"https://user:{padding}{secret}@h.test/p", "scope": f"{resolved}/{'x' * 300}"},
                {"id": "ecc", "version": f"https://h.test/?token={secret}", "scope": "https://user:notaport"},
            ]
            found = self.collect({"claude": entries}, home=home)["ecc_plugins"]["claude"]
        first, second, third = found["plugins"]
        self.assertEqual((first["id"], first["version"]), ("ecc@~/market", "~/v"))
        self.assertEqual(first["scope"], f"https://h.test/{padding}"[:200])
        self.assertEqual(second["version"], "https://h.test/p")
        self.assertEqual(second["scope"], ("~/" + "x" * 300)[:200])
        self.assertEqual(third["version"], "https://h.test/?token=%3Credacted%3E")
        self.assertEqual(third["scope"], "<redacted-url>")
        self.assertNotIn(secret[:20], json.dumps(found))

    def test_credentials_are_removed_from_ids_versions_and_scopes(self) -> None:
        password = "fake-password"
        url = f"https://user:{password}@market.example/plugins"
        query = f"https://market.example/p?token={password}&view=1"
        values = [
            url,
            query,
            f"git+{url}",
            f"mirror {url}",
            f"other@{url}",
            f"https://market.example/?next={url}",
            f"user:{password}@market.example",
            f"market?token={password}",
        ]
        for value in values:
            for key in ("id", "pluginId"):
                with self.subTest(key=key, value=value):
                    found = self.claude([{key: f"ecc@{value}", "version": f"ecc@{value}", "scope": value}])
                    self.assertEqual((found["status"], found["count"]), ("detected", 1))
                    self.assertTrue(found["plugins"][0]["id"].startswith("ecc@"))
                    self.assertNotIn(password, json.dumps(found))
                    self.assertEqual(redact(found), found)
        ids = [item["id"] for item in self.claude([{"id": f"ecc@{url}"}, {"id": f"ecc@{query}"}])["plugins"]]
        self.assertEqual(ids, ["ecc@https://market.example/plugins", "ecc@https://market.example/p?token=%3Credacted%3E&view=1"])

    def test_credentials_nested_inside_a_single_url_are_removed(self) -> None:
        password = "fake-password"
        userinfo = f"user:{password}@mirror.example/plugins"
        encoded = f"user%3A{password}%40mirror.example"
        values = [
            f"https://market.example/?next=//{userinfo}",
            f"https://market.example/?next={userinfo}",
            f"https://market.example/?next=%2F%2F{encoded}",
            f"https://market.example/?next=%252F%252F{encoded.replace('%', '%25')}",
            f"https://market.example/?//{userinfo}",
            f"https://market.example/#//{userinfo}",
            f"https://market.example/#next=//{userinfo}",
            f"https://market.example/#{encoded}",
            f"https://market.example//{userinfo}",
            f"https://market.example/{encoded}",
            f"https://{encoded}/plugins",
            f"https:///{userinfo}",
            encoded,
            # "&" and "=" are valid in userinfo; the parameter rules must not remove the "@" unseen.
            f"https://market.example/#//user:{password}&token=x@mirror.example/plugins",
            f"https://market.example/?//user:{password}&token=x@mirror.example/plugins",
            f"https://market.example/?next=//user:{password}&token=x@mirror.example/plugins",
            f"https://market.example/#next=//user:{password}&token=x@mirror.example/plugins",
            f"https://market.example/?next=//user:{password}&token=x%40mirror.example/plugins",
            f"https://market.example/?next=//user:{password}&token=x%2540mirror.example/plugins",
            # Parameters hidden from the outer query rules.
            f"https://market.example/?next=/p?token={password}",
            f"https://market.example/?next=%3Ftoken%3D{password}",
            f"https://market.example/?token%3D{password}",
            f"https://market.example/?%2574oken={password}",
            f"https://market.example/?view=1;token={password}",
            f"https://market.example/p;token={password}",
            f"https://market.example/#token%3D{password}",
            # A lone surrogate cannot be percent-encoded; it must not stop the inventory.
            f"https://market.example/?next=\ud800{password}",
        ]
        for value in values:
            for key in ("id", "pluginId"):
                with self.subTest(key=key, value=ascii(value)):
                    inventory = self.collect({"claude": [{key: f"ecc@{value}", "version": value, "scope": value}]})
                    self.assertNotIn(password, json.dumps(inventory))
                    self.assertEqual(
                        inventory["ecc_plugins"]["claude"]["plugins"],
                        [{"id": f"ecc@{REDACTED}", "version": REDACTED, "scope": REDACTED, "enabled": None}],
                    )
        # Ordinary URLs keep their harmless parts.
        for value in ("https://market.example/a%20b?view=1&next=%2Fplugins#top", "ssh://market.example:22/p"):
            with self.subTest(value=value):
                plugin = self.claude([{"id": f"ecc@{value}", "version": value, "scope": value}])["plugins"][0]
                self.assertEqual(plugin, {"id": f"ecc@{value}", "version": value, "scope": value, "enabled": None})

    def test_the_length_limit_holds_after_every_redaction_pass(self) -> None:
        # Slide the sensitive parameter across the 200 character boundary.
        for padding in range(150, 201):
            for mark in ("?", "#"):
                value = "https://h/" + "a" * padding + mark + "token=x"
                with self.subTest(padding=padding, mark=mark):
                    plugin = self.claude([{"id": "ecc", "version": value, "scope": value}])["plugins"][0]
                    for member in ("version", "scope"):
                        self.assertLessEqual(len(plugin[member]), 200)
                        self.assertTrue(plugin[member].startswith("https://h/" + "a" * min(padding, 190)))
                    self.assertEqual(redact(plugin), plugin)


if __name__ == "__main__":
    unittest.main()
