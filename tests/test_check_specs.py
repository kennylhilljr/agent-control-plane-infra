from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import check_specs  # noqa: E402

SCRIPT = REPO_ROOT / "scripts" / "check_specs.py"

SPEC_OK = """# Spec

## 4. Target

### 4.1 Layout

```text
repo/
  SPEC.md
  here/
  later/            # (target)
    inner/
```

## 8. Contracts

### 8.1 Unit

```yaml
schema_version: "1.0"
id: X-01
scope:
  files:
    - a.py
```

### Phase 1: One
"""

TODO_OK = """# TODO

- [x] **AUTO** Plain item.
- [!] **MANUAL** Blocked item.
  Blocked on a thing.
"""


def run_cli(*args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    full_env = dict(os.environ)
    full_env.pop("ECC_ORCHESTRATOR_SRC", None)
    full_env.update(env or {})
    return subprocess.run(
        [sys.executable, "-I", str(SCRIPT), *args],
        capture_output=True,
        text=True,
        env=full_env,
        timeout=60,
    )


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "repo"
        self.root.mkdir()

    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def checks(self, name: str | None = None) -> list[str]:
        found = check_specs.run(self.root)
        return [f["message"] for f in found if name is None or f["check"] == name]


class TodoGrammarTests(Base):
    def test_clean_todo_has_no_findings(self) -> None:
        self.write("TODO.md", TODO_OK)
        self.assertEqual(self.checks(), [])

    def test_item_without_class_is_flagged(self) -> None:
        self.write("TODO.md", "- [x] Missing the class tag.\n")
        self.assertEqual(len(self.checks("todo-grammar")), 1)

    def test_bad_checkbox_state_is_flagged(self) -> None:
        self.write("TODO.md", "- [y] **AUTO** Odd state.\n")
        self.assertIn("line 1: bad checkbox state", self.checks("todo-grammar"))

    def test_duplicate_ids_are_flagged(self) -> None:
        self.write("SPEC.md", "x\n")
        self.write(
            "TODO.md",
            "- [x] **P1-01** **AUTO** A.\n  Spec: none\n  Issue: none\n"
            "- [x] **P1-01** **AUTO** B.\n  Spec: none\n  Issue: none\n",
        )
        self.assertTrue(
            any("duplicate id P1-01" in m for m in self.checks("todo-grammar"))
        )

    def test_id_required_on_every_item_once_any_has_one(self) -> None:
        self.write(
            "TODO.md",
            "- [x] **P1-01** **AUTO** A.\n  Spec: none\n  Issue: none\n- [x] **AUTO** B.\n",
        )
        self.assertTrue(
            any("no id but others do" in m for m in self.checks("todo-grammar"))
        )

    def test_missing_spec_and_issue_lines_are_flagged(self) -> None:
        self.write("TODO.md", "- [x] **P1-01** **AUTO** A.\n")
        messages = self.checks("todo-grammar")
        self.assertTrue(any("no Spec line" in m for m in messages))
        self.assertTrue(any("no Issue line" in m for m in messages))

    def test_unknown_spec_reference_is_flagged(self) -> None:
        self.write("SPEC.md", "x\n")
        self.write("MIGRATION_SPEC.md", SPEC_OK)
        self.write(
            "TODO.md",
            "- [x] **P1-01** **AUTO** A.\n  Spec: DOD-09, Phase 9, Phase 1\n  Issue: none\n",
        )
        messages = self.checks("todo-grammar")
        self.assertIn("line 1: unknown DOD-09", messages)
        self.assertIn("line 1: unknown Phase 9", messages)
        self.assertEqual(len(messages), 2)

    def test_blocked_item_without_note_is_flagged(self) -> None:
        self.write(
            "TODO.md",
            "- [!] **AUTO** Blocked.\n- [x] **AUTO** Next.\n  note of the next item\n",
        )
        self.assertEqual(len(self.checks("todo-blocked")), 1)

    def test_spec_line_alone_is_not_a_blocker_note(self) -> None:
        self.write(
            "TODO.md",
            "- [!] **P1-01** **AUTO** Blocked.\n  Spec: none\n  Issue: none\n",
        )
        self.assertEqual(len(self.checks("todo-blocked")), 1)

    def test_indented_text_after_a_heading_does_not_attach_to_the_previous_item(
        self,
    ) -> None:
        self.write(
            "TODO.md", "- [!] **AUTO** Blocked.\n\n## Heading\n  stray indented text\n"
        )
        self.assertEqual(len(self.checks("todo-blocked")), 1)


class SpecIdTests(Base):
    def test_numbering_gap_and_duplicates_are_flagged(self) -> None:
        self.write(
            "MIGRATION_SPEC.md",
            "## 16. Done\n\n- DOD-01: a\n- DOD-01: b\n- DOD-03: c\n",
        )
        messages = self.checks("spec-ids")
        self.assertIn("duplicate id DOD-01", messages)
        self.assertIn("DOD ids are not numbered 1..n in order", messages)

    def test_every_dod_needs_a_row_with_a_command_and_existing_evidence(self) -> None:
        self.write(
            "MIGRATION_SPEC.md",
            "## 16. Done\n\n- DOD-01: a\n- DOD-02: b\n- DOD-03: c\n\n"
            "| DOD-01 | `inventories/x.json` | cmd |\n"
            "| DOD-03 | pending | |\n",
        )
        self.assertEqual(
            sorted(self.checks("spec-ids")),
            [
                "DOD-02 has no row in the evidence table",
                "DOD-03 has no verifying command",
            ],
        )
        self.assertEqual(
            self.checks("evidence-file"),
            ["evidence file does not exist: inventories/x.json"],
        )

    def test_external_and_pending_evidence_are_accepted(self) -> None:
        self.write(
            "MIGRATION_SPEC.md",
            "## 16. Done\n\n- DOD-01: a\n- DOD-02: b\n\n"
            "| DOD-01 | external: other repo file | cmd |\n"
            "| DOD-02 | pending | cmd |\n",
        )
        self.assertEqual(self.checks(), [])


class EvidenceTests(Base):
    def test_missing_inventory_file_named_in_todo_is_flagged(self) -> None:
        self.write(
            "TODO.md",
            "- [x] **AUTO** A.\n  See `inventories/gone.json` and `inventories/**/*.json`.\n",
        )
        self.assertEqual(
            self.checks("evidence-file"),
            ["evidence file does not exist: inventories/gone.json"],
        )

    def test_existing_inventory_file_passes(self) -> None:
        self.write("inventories/here.json", "{}")
        self.write("TODO.md", "- [x] **AUTO** A.\n  See `inventories/here.json`.\n")
        self.assertEqual(self.checks(), [])

    def test_broken_relative_link_in_a_delivery_spec_is_flagged(self) -> None:
        self.write(
            "docs/specs/TEAM-DELIVERY-v1.md",
            "# v1\n\n- **Status:** Approved.\n\nSee [x](nope.md) and [web](https://example.com/a).\n",
        )
        self.assertEqual(
            self.checks("evidence-file"), ["link target does not exist: nope.md"]
        )


class LayoutTests(Base):
    def test_layout_clean_when_missing_entries_are_marked_target(self) -> None:
        self.write("MIGRATION_SPEC.md", SPEC_OK)
        self.write("SPEC.md", "")
        (self.root / "here").mkdir()
        self.assertEqual(self.checks("spec-layout"), [])

    def test_unmarked_missing_directory_is_flagged(self) -> None:
        self.write("MIGRATION_SPEC.md", SPEC_OK)
        self.assertEqual(
            sorted(self.checks("spec-layout")),
            [
                "SPEC.md is not on disk and is not marked (target)",
                "here/ is not on disk and is not marked (target)",
            ],
        )

    def test_real_spec_marks_every_absent_directory(self) -> None:
        self.assertEqual(
            check_specs.check_layout(
                REPO_ROOT, (REPO_ROOT / "MIGRATION_SPEC.md").read_text()
            ),
            [],
        )


def delivery(status: str, extra: str = "") -> str:
    return f"# T\n\n- **Status:** {status}\n{extra}\nBody.\n"


class ChainTests(Base):
    def chain(self, **docs: str) -> list[str]:
        for name, text in docs.items():
            self.write(f"docs/specs/TEAM-DELIVERY-{name}.md", text)
        return self.checks("supersedes-chain")

    def test_linear_chain_with_approved_head_passes(self) -> None:
        self.assertEqual(
            self.chain(
                v1=delivery("Approved."),
                v2=delivery("Approved. Supersedes [v1](TEAM-DELIVERY-v1.md)."),
            ),
            [],
        )

    def test_two_heads_are_flagged(self) -> None:
        self.assertTrue(
            any(
                "expected one head, found 2" in m
                for m in self.chain(v1=delivery("Approved."), v2=delivery("Approved."))
            )
        )

    def test_unapproved_head_is_flagged(self) -> None:
        self.assertEqual(
            self.chain(
                v1=delivery("Approved."),
                v2=delivery("Draft. Supersedes [v1](TEAM-DELIVERY-v1.md)."),
            ),
            ["the head of the chain is not Approved"],
        )

    def test_cycle_is_flagged(self) -> None:
        messages = self.chain(
            v1=delivery("Approved. Supersedes [v2](TEAM-DELIVERY-v2.md)."),
            v2=delivery("Approved. Supersedes [v1](TEAM-DELIVERY-v1.md)."),
        )
        self.assertIn("the Supersedes chain has a cycle", messages)

    def test_dangling_target_is_flagged(self) -> None:
        messages = self.chain(
            v1=delivery("Approved. Supersedes [v0](TEAM-DELIVERY-v0.md).")
        )
        self.assertTrue(any("not a delivery spec" in m for m in messages))

    def test_superseded_by_must_be_mirrored(self) -> None:
        messages = self.chain(
            v1=delivery("Approved. Superseded by [v2](TEAM-DELIVERY-v2.md)."),
            v2=delivery("Approved."),
        )
        self.assertTrue(any("does not supersede it" in m for m in messages))


class PinTests(Base):
    def git(self, *args: str) -> str:
        done = subprocess.run(
            [
                "git",
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@example.invalid",
                "-C",
                str(self.root),
                *args,
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        return done.stdout.strip()

    def commit_doc(self, body: str) -> str:
        self.write(
            "docs/TEAM-DELIVERY-v8.md", f"# V8\n\n- **Status:** Draft\n\n{body}\n"
        )
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "doc")
        return self.git("rev-parse", "--short", "HEAD")

    def pinned(self, commit: str, digest: str, current: str) -> None:
        self.write(
            "docs/TEAM-DELIVERY-v8.md",
            "# V8\n\n"
            "- **Status:** Approved by the owner.\n"
            f"- **Approval pin:** commit `{commit}`, normalized sha256 `{digest}`\n"
            f"- **Approval pin, current:** normalized sha256 `{current}`\n\n"
            "Body one.\n",
        )

    def test_normalized_hash_ignores_status_and_pin_lines(self) -> None:
        a = b"# T\n- **Status:** Draft\nbody\n"
        b = b"# T\n- **Status:** Approved\n- **Approval pin:** x\nbody\n"
        self.assertEqual(check_specs.normalized_hash(a), check_specs.normalized_hash(b))
        self.assertNotEqual(
            check_specs.normalized_hash(a), check_specs.normalized_hash(a + b"x")
        )

    def test_matching_pins_pass(self) -> None:
        commit = self.commit_doc("Body one.")
        digest = check_specs.normalized_hash(
            self.git("show", f"{commit}:docs/TEAM-DELIVERY-v8.md").encode() + b"\n"
        )
        self.pinned(commit, digest, digest)
        self.assertEqual(self.checks("approval-pin"), [])

    def test_unknown_commit_is_flagged(self) -> None:
        self.commit_doc("Body one.")
        self.pinned("deadbee", "0" * 64, "0" * 64)
        self.assertIn(
            "pinned commit deadbee does not resolve", self.checks("approval-pin")
        )

    def test_wrong_hash_at_pinned_commit_is_flagged(self) -> None:
        commit = self.commit_doc("Body one.")
        self.pinned(commit, "0" * 64, "0" * 64)
        messages = self.checks("approval-pin")
        self.assertIn(f"normalized hash does not match the file at {commit}", messages)

    def test_stale_current_pin_is_flagged(self) -> None:
        commit = self.commit_doc("Body one.")
        digest = check_specs.normalized_hash(
            self.git("show", f"{commit}:docs/TEAM-DELIVERY-v8.md").encode() + b"\n"
        )
        self.pinned(commit, digest, "1" * 64)
        self.assertEqual(
            self.checks("approval-pin"),
            [
                "current pin does not match the file; re-pin after the owner confirms the change"
            ],
        )


class YamlSubsetTests(unittest.TestCase):
    def test_parses_maps_lists_and_scalars(self) -> None:
        doc = check_specs.parse_yaml_subset(
            'a: "1.0"\nb: 3\nc: 2.50\nd: true\ne: []\nf:\n  - x\n  - "y z"\ng:\n  h: plain text\n'
        )
        self.assertEqual(
            doc,
            {
                "a": "1.0",
                "b": 3,
                "c": 2.5,
                "d": True,
                "e": [],
                "f": ["x", "y z"],
                "g": {"h": "plain text"},
            },
        )

    def test_duplicate_keys_and_flow_syntax_are_rejected(self) -> None:
        for text in ("a: 1\na: 2\n", "a: [1, 2]\n", "a: 1\n  b: 2\n"):
            with self.assertRaises(check_specs.YamlError):
                check_specs.parse_yaml_subset(text)


FAKE_SCHEMAS = """
class Report:
    def __init__(self, errors):
        self.errors = errors
        self.violations = []
        self.ok = not errors

def validate_work_unit(doc):
    return Report([] if doc.get("id") == "X-01" else ["bad id"])
"""


class ExampleTests(Base):
    def fake_orchestrator(self, schemas: str = FAKE_SCHEMAS) -> Path:
        src = Path(self._tmp.name) / "orch" / "src"
        pkg = src / "openclaw_ecc_orchestrator"
        pkg.mkdir(parents=True)
        (pkg / "__init__.py").write_text("")
        (pkg / "schemas.py").write_text(schemas)
        return src

    def run_cli_on_root(self, src: Path | None) -> tuple[int, list[dict]]:
        env = {"ECC_ORCHESTRATOR_SRC": str(src)} if src else {}
        done = run_cli("--root", str(self.root), env=env)
        return done.returncode, json.loads(done.stdout)

    def test_valid_example_passes_with_orchestrator(self) -> None:
        self.write(
            "MIGRATION_SPEC.md",
            SPEC_OK.replace("```text\nrepo/", "```text\nrepo/").replace(
                "  SPEC.md\n  here/\n", ""
            ),
        )
        code, found = self.run_cli_on_root(self.fake_orchestrator())
        self.assertEqual(found, [])
        self.assertEqual(code, 0)

    def test_invalid_example_is_reported(self) -> None:
        text = SPEC_OK.replace("id: X-01", "id: wrong").replace(
            "  SPEC.md\n  here/\n", ""
        )
        self.write("MIGRATION_SPEC.md", text)
        code, found = self.run_cli_on_root(self.fake_orchestrator())
        self.assertEqual(code, 1)
        self.assertEqual([f["check"] for f in found], ["spec-example"])
        self.assertIn("bad id", found[0]["message"])

    def test_unparseable_example_is_reported_without_orchestrator(self) -> None:
        text = SPEC_OK.replace("  files:\n    - a.py", "  files: [a.py]").replace(
            "  SPEC.md\n  here/\n", ""
        )
        self.write("MIGRATION_SPEC.md", text)
        code, found = self.run_cli_on_root(None)
        self.assertEqual(code, 1)
        self.assertIn("does not parse", found[0]["message"])

    def test_missing_orchestrator_skips_schema_validation(self) -> None:
        text = SPEC_OK.replace("id: X-01", "id: wrong").replace(
            "  SPEC.md\n  here/\n", ""
        )
        self.write("MIGRATION_SPEC.md", text)
        done = run_cli("--root", str(self.root))
        self.assertEqual(json.loads(done.stdout), [])
        self.assertIn("skipped", done.stderr)

    @unittest.skipUnless(
        check_specs.find_orchestrator_src(REPO_ROOT),
        "openclaw-ecc-orchestrator checkout not found",
    )
    def test_real_section_8_work_unit_validates_against_real_schemas(self) -> None:
        spec = (REPO_ROOT / "MIGRATION_SPEC.md").read_text()
        self.assertEqual(check_specs.check_examples(REPO_ROOT, spec), [])


class RepositoryTests(unittest.TestCase):
    def test_repository_specs_have_no_findings(self) -> None:
        """The committed TODO ledger and specs satisfy their own lint."""
        self.assertEqual(check_specs.run(REPO_ROOT), [])

    def test_check_script_runs_the_lint_after_the_inventory_validator(self) -> None:
        text = (REPO_ROOT / "scripts" / "check.sh").read_text()
        self.assertLess(text.index("check_inventories.py"), text.index("check_specs.py"))
        self.assertLess(text.index("check_specs.py"), text.index("==> secret scan"))


class CliTests(Base):
    def test_print_hash_matches_function(self) -> None:
        path = self.write("a.md", "- **Status:** x\nbody\n")
        done = run_cli("--print-hash", str(path))
        self.assertEqual(
            done.stdout.strip(), check_specs.normalized_hash(path.read_bytes())
        )

    def test_exit_codes_and_json_output(self) -> None:
        self.write("TODO.md", TODO_OK)
        done = run_cli("--root", str(self.root))
        self.assertEqual((done.returncode, json.loads(done.stdout)), (0, []))
        self.write("TODO.md", "- [!] **AUTO** Blocked.\n")
        done = run_cli("--root", str(self.root))
        self.assertEqual(done.returncode, 1)
        self.assertEqual(json.loads(done.stdout)[0]["check"], "todo-blocked")


if __name__ == "__main__":
    unittest.main()
