"""Secrets do not leak through redact or scripts/check_inventories.py.

Table-driven: credential values hidden under sensitive keys, metadata-suffix
bypass attempts, URL userinfo and query parameters, and credential-shaped
member, file and folder names. The checker runs in a subprocess on files in a
temporary folder; its output must never contain the secret.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _support import bearer, github_token, openai_key, pem_block

from agent_platform.inventory import REDACTED, redact

REPO_ROOT = Path(__file__).resolve().parents[2]
CHECKER = REPO_ROOT / "scripts" / "check_inventories.py"
SECRET = "S3cr3tV4lu3" + "x" * 20


def sensitive_key_cases() -> dict[str, dict[str, Any]]:
    """Documents where SECRET sits under a key that redact must catch."""
    return {
        "plain": {"api_key": SECRET},
        "upper-compact": {"APIKEY": SECRET},
        "dotted-mixed": {"x-Auth.Token": SECRET},
        "camel": {"clientSecret": SECRET},
        "nested-dict": {"providers": {"openai": {"apiKey": SECRET}}},
        "in-list": {"items": [{"password": SECRET}]},
        "list-value": {"tokens": [SECRET, SECRET]},
        "dict-value": {"credential": {"value": SECRET}},
        "cookie": {"Set-Cookie": SECRET},
        "authorization": {"Authorization": "Bearer " + SECRET},
        "private-key": {"private_key": SECRET},
        "passphrase": {"ssh_passphrase": SECRET},
        # Metadata suffixes keep only the documented value types.
        "count-string": {"secret_count": SECRET},
        "count-list": {"secret_count": [SECRET]},
        "tokens-dict": {"input_tokens": {"v": SECRET}},
        "status-string": {"token_status": SECRET},
        "configured-string": {"credential_configured": SECRET},
        "present-dict": {"api_key_present": {"v": SECRET}},
        "compact-present-string": {"PRIVATEKEYPRESENT": SECRET},
        "non-sensitive-prefix-suffix": {"maxtokens": SECRET},
        # Only the exact allowlisted key and value survive.
        "audit-status-other": {"secrets_audit_status": SECRET},
        "audit-status-near-key": {"secret_audit_status": "clean " + SECRET},
        "audit-status-padded": {"secrets_audit_status": " clean"},
        # URLs: userinfo is dropped and sensitive query values are redacted.
        "url-userinfo": {"endpoint": f"https://user:{SECRET}@example.invalid/v1"},
        "url-query": {"endpoint": f"https://example.invalid/v1?access_token={SECRET}&x=1"},
        "url-query-key": {"endpoint": f"https://example.invalid/v1?API-KEY={SECRET}"},
        "url-in-list": {"urls": [f"wss://example.invalid/?token={SECRET}"]},
        "file-url-query": {"path": f"file:///tmp/x?secret={SECRET}"},
        # Parameter-shaped fragments get the same rules as the query.
        "url-fragment": {"endpoint": f"https://example.invalid/cb#access_token={SECRET}&state=1"},
        "url-fragment-key": {"endpoint": f"https://example.invalid/cb#X-Auth-Token={SECRET}"},
        "url-fragment-and-query": {"endpoint": f"https://example.invalid/cb?token={SECRET}#id_token={SECRET}"},
        "url-fragment-in-list": {"urls": [{"u": f"wss://example.invalid/#token={SECRET}"}]},
        "file-url-fragment": {"path": f"file:///tmp/x#secret={SECRET}"},
    }


class RedactLeakageTests(unittest.TestCase):
    def test_secret_never_survives_redact(self) -> None:
        for name, document in sensitive_key_cases().items():
            with self.subTest(case=name):
                redacted = redact(document)
                text = json.dumps(redacted, sort_keys=True)
                self.assertNotIn(SECRET, text)
                if name == "audit-status-padded":
                    self.assertEqual(redacted, {"secrets_audit_status": REDACTED})

    def test_redact_is_idempotent_on_adversarial_input(self) -> None:
        for name, document in sensitive_key_cases().items():
            with self.subTest(case=name):
                once = redact(document)
                self.assertEqual(redact(once), once)

    def test_documented_metadata_still_passes(self) -> None:
        """Control: the cases above fail on the value, not on the key alone."""
        kept = {
            "secret_count": 3,
            "input_tokens": 1.5,
            "credential_configured": True,
            "token_status": None,
            "secrets_audit_status": "clean",
            "monkey": SECRET,
        }
        self.assertEqual(redact(kept), kept)


def credential_values() -> dict[str, str]:
    return {
        "openai": openai_key(),
        "openai-embedded": "key=" + openai_key("A"),
        "github": github_token(),
        "github-in-parens": "(" + github_token("B") + ")",
        "bearer": bearer(),
        "bearer-lower": "bearer " + "z" * 24,
        "pem": pem_block(),
    }


class CheckInventoriesLeakageTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def run_checker(self, *arguments: str) -> tuple[int, str]:
        completed = subprocess.run(
            [sys.executable, str(CHECKER), *arguments],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
            cwd=str(self.dir),
        )
        return completed.returncode, completed.stdout + completed.stderr

    def write(self, relative: str, text: str) -> Path:
        path = self.dir / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def assert_flagged_without_leak(self, relative: str, text: str, *secrets: str) -> None:
        self.write(relative, text)
        status, output = self.run_checker(relative)
        self.assertEqual(status, 1, output)
        findings = json.loads(output)
        self.assertTrue(findings)
        for secret in secrets:
            self.assertNotIn(secret, output)
            # A JSON-escaped form (for example a PEM newline) must not leak either.
            self.assertNotIn(json.dumps(secret)[1:-1], output)

    def test_credential_values_are_flagged_without_printing_them(self) -> None:
        for name, value in credential_values().items():
            for shape, document in {
                "value": {"notes": value},
                "nested": {"a": [{"b": {"c": value}}]},
                "sensitive-key": {"api_key": value},
                "member-name": {value: True},
            }.items():
                with self.subTest(credential=name, shape=shape):
                    self.assert_flagged_without_leak(f"{name}-{shape}.json", json.dumps(document), value)

    def test_fragment_secret_is_flagged_without_leak(self) -> None:
        self.write("fragment.json", json.dumps({"endpoint": f"https://example.invalid/cb#access_token={SECRET}"}))
        status, output = self.run_checker("fragment.json")
        self.assertEqual(status, 1, output)
        findings = json.loads(output)
        self.assertIn({"file": "fragment.json", "pointer": "/endpoint", "reason": "value changes under redaction"}, findings)
        self.assertNotIn(SECRET, output)

    def test_duplicate_member_cannot_hide_a_credential(self) -> None:
        key = openai_key()
        text = '{"api_key": "%s", "api_key": "%s"}' % (key, REDACTED)
        self.assert_flagged_without_leak("dup.json", text, key)

    def test_invalid_files_do_not_echo_their_contents(self) -> None:
        key = openai_key()
        cases = {
            "truncated.json": '{"notes": "%s"' % key,
            "nan.json": '{"notes": "%s", "n": NaN}' % key,
            "trailing.json": '{"notes": "%s"} garbage' % key,
        }
        for relative, text in cases.items():
            with self.subTest(file=relative):
                self.assert_flagged_without_leak(relative, text, key)
        self.write("binary.json", "")
        (self.dir / "binary.json").write_bytes(b"\xff\xfe" + key.encode())
        status, output = self.run_checker("binary.json")
        self.assertEqual(status, 1)
        self.assertNotIn(key, output)

    def test_credential_shaped_file_and_folder_names_are_masked(self) -> None:
        names = {
            "file-openai": openai_key() + ".json",
            "file-github": github_token() + ".json",
            "folder-openai": openai_key("C") + "/evidence.json",
            "folder-glued": "dir" + openai_key("D") + "/evidence.json",
            "home-users": "Users/someone-private/evidence.json",
            "home-home": "home/someone-private/evidence.json",
        }
        for name, relative in names.items():
            with self.subTest(case=name):
                # Clean content, but a credential under a sensitive key so
                # the file shows up in the findings with its display name.
                self.write(relative, json.dumps({"api_key": openai_key("E")}))
                status, output = self.run_checker(relative)
                self.assertEqual(status, 1, output)
                findings = json.loads(output)
                self.assertTrue(all(REDACTED in item["file"] for item in findings), findings)
                for part in Path(relative).parts[:-1] + (Path(relative).name,):
                    if part.startswith(("sk-", "ghp_", "dirsk-")) or part.startswith("someone"):
                        self.assertNotIn(part, output)
                self.assertNotIn(openai_key("E"), output)

    def test_unreadable_target_names_are_masked(self) -> None:
        missing = openai_key("F") + "/missing.json"
        status, output = self.run_checker(missing)
        self.assertEqual(status, 1)
        self.assertNotIn(openai_key("F"), output)


if __name__ == "__main__":
    unittest.main()
