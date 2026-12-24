from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import check_inventories  # noqa: E402

from agent_platform.backup import BackupManager  # noqa: E402
from agent_platform.inventory import CommandResult, InventoryCollector  # noqa: E402
from agent_platform.schema import (  # noqa: E402
    REASON_ADDITIONAL,
    REASON_ANY_OF,
    REASON_NOT_ALLOWED,
    REASON_PATTERN,
    REASON_RANGE,
    REASON_REQUIRED,
    REASON_TYPE,
    SchemaError,
    check_schema,
    json_equal,
    load_schema,
    validate,
)

CHECKER = REPO_ROOT / "scripts" / "check_inventories.py"
SCHEMAS = REPO_ROOT / "schemas"
INVENTORY_SCHEMA = load_schema(SCHEMAS / "inventory.schema.json")
MANIFEST_SCHEMA = load_schema(SCHEMAS / "backup-manifest.schema.json")
EVIDENCE_SCHEMA = load_schema(SCHEMAS / "evidence.schema.json")


def findings(instance: Any, schema: Any) -> set[tuple[str, str]]:
    return {("/" + "/".join(path) if path else "", reason) for path, reason in validate(instance, schema)}


def collect_inventory(home: Path, *, openclaw: bool, repositories: list[Path]) -> dict[str, Any]:
    payloads = {
        ("openclaw", "agents", "list", "--bindings", "--json"): [{"id": "main", "isDefault": True, "bindings": 2}],
        ("openclaw", "plugins", "list", "--json"): {
            "plugins": [{"id": "p", "enabled": True, "status": "loaded", "version": "1.0"}]
        },
        ("openclaw", "cron", "list", "--all", "--json", "--timeout", "3000"): {"jobs": [{"enabled": True}, {}]},
        ("openclaw", "devices", "list", "--json", "--timeout", "3000"): {"paired": [{"role": "operator"}], "pending": []},
        ("openclaw", "models", "list", "--json"): {
            "models": [{"key": "m", "available": True, "contextWindow": 1000, "local": False}]
        },
    }

    def locate(command: str) -> str | None:
        if command == "groq" or (command == "openclaw" and not openclaw):
            return None
        return f"/usr/local/bin/{command}"

    def run(command: tuple[str, ...], timeout: float) -> CommandResult:
        if command in payloads:
            return CommandResult(0, json.dumps(payloads[command]), "", False)
        if command == ("codex", "--version"):
            return CommandResult(None, "", "", True)
        if command[:1] == ("git",):
            # The collector passes the resolved path, so match on the name.
            if any(part.endswith(repositories[0].name) for part in command):
                return CommandResult(128, "", "fatal", False)
            outputs = {"--show-toplevel": "/repo", "--abbrev-ref": "main", "HEAD": "a" * 40}
            if "status" in command:
                return CommandResult(0, " M file.py\n", "", False)
            return CommandResult(0, outputs.get(command[-1], outputs.get(command[-2], "")), "", False)
        return CommandResult(0, "1.0.0", "", False)

    return InventoryCollector(locate=locate, run=run, home=home, repositories=repositories).collect()


class ValidatorTests(unittest.TestCase):
    def test_types(self) -> None:
        cases: list[tuple[str, Any, bool]] = [
            ("integer", 3, True),
            ("integer", 3.0, True),
            ("integer", 3.5, False),
            ("integer", True, False),
            ("number", 1.5, True),
            ("number", False, False),
            ("boolean", False, True),
            ("boolean", 0, False),
            ("null", None, True),
            ("null", 0, False),
            ("string", "x", True),
            ("array", [], True),
            ("object", {}, True),
            ("object", [], False),
        ]
        for name, value, valid in cases:
            with self.subTest(type=name, value=value):
                self.assertEqual(findings(value, {"type": name}), set() if valid else {("", REASON_TYPE)})
        self.assertEqual(findings(None, {"type": ["string", "null"]}), set())

    def test_object_keywords(self) -> None:
        schema = {
            "type": "object",
            "required": ["a", "b"],
            "properties": {"a": {"type": "string"}},
            "additionalProperties": False,
        }
        self.assertEqual(findings({"a": "x", "b": 1}, {**schema, "additionalProperties": True}), set())
        self.assertEqual(
            findings({"a": 1, "c": 2}, schema),
            {("/a", REASON_TYPE), ("/b", REASON_REQUIRED), ("/c", REASON_ADDITIONAL)},
        )
        self.assertEqual(findings({"x": 1}, {"additionalProperties": {"type": "string"}}), {("/x", REASON_TYPE)})

    def test_array_string_and_number_keywords(self) -> None:
        self.assertEqual(
            findings([1, "a"], {"items": {"type": "integer"}, "minItems": 3}), {("", REASON_RANGE), ("/1", REASON_TYPE)}
        )
        self.assertEqual(findings("ab", {"minLength": 3, "pattern": "^x"}), {("", REASON_RANGE), ("", REASON_PATTERN)})
        self.assertEqual(findings(-1, {"minimum": 0}), {("", REASON_RANGE)})
        self.assertEqual(findings(0, {"minimum": 0}), set())

    def test_final_dollar_anchors_at_the_end_of_input(self) -> None:
        # ECMA-262 "$" does not match before a trailing newline.
        self.assertEqual(findings("0644\n", {"pattern": "^[0-7]{4}$"}), {("", REASON_PATTERN)})
        self.assertEqual(findings("0644", {"pattern": "^[0-7]{4}$"}), set())
        self.assertEqual(findings("a$", {"pattern": "a\\$"}), set())
        self.assertEqual(findings("a\\", {"pattern": "a\\\\$"}), set())

    def test_enum_const_and_json_equality(self) -> None:
        self.assertEqual(findings(1, {"const": True}), {("", REASON_NOT_ALLOWED)})
        self.assertEqual(findings(True, {"enum": [1, "1"]}), {("", REASON_NOT_ALLOWED)})
        self.assertEqual(findings(1.0, {"const": 1}), set())
        self.assertTrue(json_equal({"a": [1, None]}, {"a": [1.0, None]}))
        self.assertFalse(json_equal({"a": 1}, {"b": 1}))
        self.assertFalse(json_equal([1], [1, 2]))
        self.assertFalse(json_equal("1", 1))

    def test_any_of_ref_and_boolean_schemas(self) -> None:
        schema = {"$defs": {"s": {"type": "string"}}, "anyOf": [{"$ref": "#/$defs/s"}, {"type": "null"}]}
        check_schema(schema)
        self.assertEqual(findings("x", schema), set())
        self.assertEqual(findings(None, schema), set())
        self.assertEqual(findings(1, schema), {("", REASON_ANY_OF)})
        self.assertEqual(findings(1, True), set())
        self.assertEqual(findings(1, False), {("", REASON_NOT_ALLOWED)})

    def test_check_schema_rejects_what_it_cannot_enforce(self) -> None:
        bad: list[Any] = [
            [],
            {"format": "date-time"},
            {"properties": {"a": {"oneOf": []}}},
            {"$ref": "other.json#/x"},
            {"$ref": "#/$defs/missing"},
            {"type": "date"},
            {"type": []},
            {"required": "a"},
            {"enum": "a"},
            {"pattern": 1},
            {"pattern": "("},
            {"minimum": "0"},
            {"properties": []},
            {"anyOf": []},
            {"items": {"maxItems": 1}},
        ]
        for schema in bad:
            with self.subTest(schema=schema), self.assertRaises(SchemaError):
                check_schema(schema)

    def test_repository_schemas_use_only_the_supported_subset(self) -> None:
        names = sorted(path.name for path in SCHEMAS.glob("*.json"))
        self.assertEqual(names, sorted(check_inventories.SCHEMA_FILES.values()))
        for name in names:
            with self.subTest(schema=name):
                schema = load_schema(SCHEMAS / name)
                self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")


class InventorySchemaTests(unittest.TestCase):
    def test_collector_output_matches_schema(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / ".claude" / "skills" / "everything-claude-code").mkdir(parents=True)
            repositories = [home / "not-a-repo", home / "repo"]
            for openclaw in (True, False):
                with self.subTest(openclaw=openclaw):
                    inventory = collect_inventory(home, openclaw=openclaw, repositories=repositories)
                    self.assertEqual(inventory["openclaw"]["status"], "ready" if openclaw else "missing")
                    self.assertEqual([item["status"] for item in inventory["repositories"]], ["not-a-repository", "ready"])
                    self.assertEqual(findings(inventory, INVENTORY_SCHEMA), set())

    def test_old_and_new_evidence_validate(self) -> None:
        # latest.json is overwritten by every default inventory run, so it may
        # hold either version; the 1.0 case below is built here instead.
        latest = json.loads((REPO_ROOT / "inventories" / "latest.json").read_text(encoding="utf-8"))
        self.assertEqual(findings(latest, INVENTORY_SCHEMA), set())
        with tempfile.TemporaryDirectory() as directory:
            inventory = collect_inventory(Path(directory), openclaw=False, repositories=[Path(directory) / "x"])
        self.assertEqual(inventory["schema_version"], "1.1")
        legacy = {**inventory, "schema_version": "1.0"}
        del legacy["ecc_plugins"]
        self.assertEqual(findings(legacy, INVENTORY_SCHEMA), set())
        plugin = {"id": "ecc@ecc", "version": None, "scope": None, "enabled": None}
        for result in (
            {"status": "detected", "reason": None, "count": 1, "plugins": [plugin]},
            {"status": "absent", "reason": None, "count": 0, "plugins": []},
            {"status": "unknown", "reason": "timeout", "count": None, "plugins": []},
        ):
            with self.subTest(status=result["status"]):
                inventory["ecc_plugins"] = {"claude": result, "codex": result}
                self.assertEqual(findings(inventory, INVENTORY_SCHEMA), set())

    def test_malformed_ecc_plugins_fail(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            inventory = collect_inventory(Path(directory), openclaw=False, repositories=[Path(directory) / "x"])
        plugin = {"id": "ecc", "version": "1", "scope": "user", "enabled": True}
        detected = {"status": "detected", "reason": None, "count": 1, "plugins": [plugin]}
        absent = {"status": "absent", "reason": None, "count": 0, "plugins": []}
        unknown = {"status": "unknown", "reason": "timeout", "count": None, "plugins": []}
        bad_results: list[Any] = [
            None,
            {key: value for key, value in detected.items() if key != "reason"},
            {**detected, "extra": 1},
            {**detected, "status": "present"},
            {**detected, "reason": "timeout"},
            {**detected, "count": 0},
            {**detected, "count": None},
            {**detected, "plugins": []},
            {**detected, "plugins": [{**plugin, "path": "x"}]},
            {**detected, "plugins": [{**plugin, "id": ""}]},
            {**detected, "plugins": [{**plugin, "version": 1}]},
            {**detected, "plugins": [{**plugin, "enabled": "yes"}]},
            {**detected, "plugins": [{"id": "ecc"}]},
            {**absent, "count": 1},
            {**absent, "count": None},
            {**absent, "plugins": [plugin]},
            {**unknown, "reason": None},
            {**unknown, "reason": "other"},
            {**unknown, "count": 0},
            {**unknown, "plugins": [plugin]},
        ]
        documents = [{"claude": bad, "codex": absent} for bad in bad_results]
        documents += [{"claude": absent}, {"claude": absent, "codex": absent, "gemini": absent}]
        for document in documents:
            with self.subTest(document=document):
                inventory["ecc_plugins"] = document
                self.assertNotEqual(findings(inventory, INVENTORY_SCHEMA), set())

    def test_malformed_inventory_fails(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            inventory = collect_inventory(Path(directory), openclaw=True, repositories=[Path(directory) / "x"])
        broken = copy.deepcopy(inventory)
        del broken["host"]
        broken["schema_version"] = "2.0"
        broken["runners"]["git"]["status"] = "unknown"
        broken["providers"]["openai"]["credential_configured"] = "yes"
        broken["openclaw"]["cron"]["job_count"] = -1
        broken["extra"] = 1
        self.assertEqual(
            findings(broken, INVENTORY_SCHEMA),
            {
                ("/host", REASON_REQUIRED),
                ("/schema_version", REASON_NOT_ALLOWED),
                ("/runners/git/status", REASON_NOT_ALLOWED),
                ("/providers/openai/credential_configured", REASON_TYPE),
                ("/openclaw", REASON_ANY_OF),
                ("/extra", REASON_ADDITIONAL),
            },
        )


class ManifestSchemaTests(unittest.TestCase):
    def make_manifest(self, root: Path) -> dict[str, Any]:
        source = root / ".openclaw"
        (source / "cron").mkdir(parents=True)
        (source / "openclaw.json").write_text('{"mode":"test"}')
        (source / "cron" / "jobs.json").write_text('{"jobs":[]}')
        (source / "link").symlink_to("openclaw.json")
        with mock.patch("agent_platform.backup.is_on_local_filesystem", return_value=True):
            result = BackupManager(source, root / "backups").create()
        manifest: dict[str, Any] = json.loads(result.manifest.read_text())
        return manifest

    def test_backup_manifest_matches_schema(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            manifest = self.make_manifest(Path(directory))
        self.assertEqual(manifest["symlinks"], {"link": "openclaw.json"})
        self.assertEqual(findings(manifest, MANIFEST_SCHEMA), set())
        encrypted = {
            **manifest,
            "encryption": {
                "tool": "age",
                "recipients": ["age1example"],
                "plaintext_archive": "a.tar.gz",
                "plaintext_archive_sha256": "0" * 64,
            },
        }
        self.assertEqual(findings(encrypted, MANIFEST_SCHEMA), set())

    def test_malformed_manifest_fails(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            manifest = self.make_manifest(Path(directory))
        broken = copy.deepcopy(manifest)
        del broken["archive"]
        broken["archive_sha256"] = "ABC"
        broken["restore_verified"] = False
        broken["file_metadata"]["openclaw.json"]["mode"] = "644"
        broken["encryption"] = {"tool": "age", "recipients": []}
        self.assertEqual(
            findings(broken, MANIFEST_SCHEMA),
            {
                ("/archive", REASON_REQUIRED),
                ("/archive_sha256", REASON_PATTERN),
                ("/restore_verified", REASON_NOT_ALLOWED),
                ("/file_metadata/openclaw.json/mode", REASON_PATTERN),
                ("/encryption", REASON_ANY_OF),
            },
        )


class EvidenceSchemaTests(unittest.TestCase):
    def test_evidence_needs_a_version_and_a_date(self) -> None:
        self.assertEqual(findings({"schema_version": "1.0", "captured": "2026-10-18", "any": [1]}, EVIDENCE_SCHEMA), set())
        self.assertEqual(
            findings({"schema_version": "", "validated_on": "2026-09-24"}, EVIDENCE_SCHEMA), {("/schema_version", REASON_RANGE)}
        )
        self.assertEqual(
            findings({"validated_on": "yesterday"}, EVIDENCE_SCHEMA), {("/schema_version", REASON_REQUIRED), ("", REASON_ANY_OF)}
        )
        self.assertEqual(findings([], EVIDENCE_SCHEMA), {("", REASON_TYPE)})


class CheckerSchemaTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def run_checker(self, *paths: Path) -> tuple[int, list[dict[str, str]], str]:
        completed = subprocess.run(
            [sys.executable, str(CHECKER), *map(str, paths)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
            cwd=str(self.dir),
        )
        self.assertEqual(completed.stderr, "")
        return completed.returncode, json.loads(completed.stdout), completed.stdout

    def write(self, name: str, document: Any) -> Path:
        path = self.dir / name
        path.write_text(json.dumps(document), encoding="utf-8")
        return Path(name)

    def test_document_kind(self) -> None:
        kind = check_inventories.document_kind
        self.assertEqual(kind(Path("x/manifest.json"), {}), "backup-manifest")
        self.assertEqual(kind(Path("a.json"), {"symlink_policy": "x"}), "backup-manifest")
        self.assertEqual(kind(Path("x/latest.json"), {}), "inventory")
        self.assertEqual(kind(Path("a.json"), {"providers": {}}), "inventory")
        self.assertEqual(kind(Path("a.json"), {"runners": {}}), "evidence")
        self.assertEqual(kind(Path("a.json"), []), "evidence")

    def test_committed_files_validate_against_their_schemas(self) -> None:
        kinds = {}
        for path in sorted((REPO_ROOT / "inventories").glob("**/*.json")):
            document = json.loads(path.read_text(encoding="utf-8"))
            kinds[path.name] = check_inventories.document_kind(path, document)
            self.assertEqual(check_inventories.schema_findings(path, document), [], path.name)
        self.assertEqual(kinds["latest.json"], "inventory")
        self.assertEqual(set(kinds.values()) - {"inventory"}, {"evidence"})

    def test_valid_and_invalid_document_of_each_kind(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            inventory = collect_inventory(Path(directory), openclaw=True, repositories=[Path(directory) / "x"])
            manifest = ManifestSchemaTests().make_manifest(Path(directory))
        # The source is an absolute temporary path; committed evidence would
        # hold the home-relative form, which the home path check expects.
        manifest["source"] = "~/.openclaw"
        valid = {
            "inventory.json": inventory,
            "manifest.json": manifest,
            "evidence.json": {"schema_version": "1.0", "validated_on": "2026-12-18", "result": "pass"},
        }
        code, found, _ = self.run_checker(*(self.write(name, doc) for name, doc in valid.items()))
        self.assertEqual((code, found), (0, []))

        marker = "unique-marker-value"
        invalid = {
            "inventory.json": {**inventory, "runners": {"git": {"status": marker}}},
            "manifest.json": {**manifest, "file_count": marker},
            "evidence.json": {"schema_version": 1, "note": marker},
        }
        code, found, stdout = self.run_checker(*(self.write(f"bad-{name}", doc) for name, doc in invalid.items()))
        self.assertEqual(code, 1)
        self.assertEqual(
            {(item["file"], item["pointer"], item["reason"]) for item in found},
            {
                ("bad-inventory.json", "/runners/git/executable", REASON_REQUIRED),
                ("bad-inventory.json", "/runners/git/version", REASON_REQUIRED),
                ("bad-inventory.json", "/runners/git/status", REASON_NOT_ALLOWED),
                ("bad-manifest.json", "/file_count", REASON_TYPE),
                ("bad-evidence.json", "/schema_version", REASON_TYPE),
                ("bad-evidence.json", "", REASON_ANY_OF),
            },
        )
        self.assertNotIn(marker, stdout)

    def test_missing_or_unsupported_schema_fails_closed(self) -> None:
        path = Path("a.json")
        document = {"schema_version": "1.0", "validated_on": "2026-12-18"}
        for content in (None, '{"format": "date"}'):
            with self.subTest(content=content):
                schemas = self.dir / f"schemas-{content is None}"
                schemas.mkdir()
                if content is not None:
                    (schemas / "evidence.schema.json").write_text(content, encoding="utf-8")
                with (
                    mock.patch.object(check_inventories, "SCHEMA_DIR", schemas),
                    mock.patch.dict(check_inventories._SCHEMA_CACHE, clear=True),
                ):
                    self.assertEqual(
                        check_inventories.schema_findings(path, document), [((), check_inventories.REASON_SCHEMA_UNAVAILABLE)]
                    )

    def test_validation_error_is_reported_not_raised(self) -> None:
        with mock.patch.object(check_inventories, "validate", side_effect=RecursionError):
            self.assertEqual(
                check_inventories.schema_findings(Path("a.json"), {}), [((), check_inventories.REASON_SCHEMA_FAILED)]
            )


if __name__ == "__main__":
    unittest.main()
