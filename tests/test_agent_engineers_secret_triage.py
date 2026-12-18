"""Committed Agent-Engineers secret-scan triage evidence (issue #57).

The evidence file records every gitleaks occurrence from a full-history scan
and a working-tree scan of the read-only Agent-Engineers checkout, grouped
into one finding per unique secret. It holds no values, hashes of values,
source lines or commit authors. These tests read only the committed evidence,
TODO.md and synthetic copies; they never touch Agent-Engineers, the real home
folder or the network.
"""

from __future__ import annotations

import copy
import json
import sys
import unittest
from collections import Counter
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from agent_platform.inventory import redact  # noqa: E402

EVIDENCE_NAME = "inventories/agent-engineers-secret-triage-2026-12.json"
EVIDENCE = REPO_ROOT / EVIDENCE_NAME

TOP_LEVEL = {
    "baseline",
    "checkout_preservation",
    "collected_on",
    "counts",
    "findings",
    "issue",
    "rotation_inputs",
    "schema_version",
    "source_repository",
}
FINDING_FIELDS = {
    "group_id",
    "history_only",
    "nested_repository",
    "occurrences",
    "path",
    "reason",
    "rule_id",
    "tracked",
    "tracked_in_nested_repository",
    "variable_names",
    "verdict",
}
OCCURRENCE_FIELDS = {"path", "scan", "start_line"}
HISTORY_OCCURRENCE_FIELDS = OCCURRENCE_FIELDS | {"commit"}
REASONS = {
    "false_positive": {"verified_placeholder", "verified_noncredential_match"},
    "possibly_live": {"credential_validity_unverified", "insufficient_context"},
}

# Rule, verdict and variable names per finding, pinned so flipping a possibly_live finding to
# false_positive (and adjusting the counts) does not pass.
VERDICTS = {
    "finding-0001": ("anthropic-api-key", "possibly_live", ('ANTHROPIC_API_KEY',)),
    "finding-0002": ("atlassian-api-token", "possibly_live", ('JIRA_API_TOKEN',)),
    "finding-0003": ("gcp-api-key", "possibly_live", ('GEMINI_API_KEY',)),
    "finding-0004": ("generic-api-key", "possibly_live", ('ARCADE_API_KEY',)),
    "finding-0005": ("generic-api-key", "possibly_live", ('GROQ_API_KEY',)),
    "finding-0006": ("generic-api-key", "possibly_live", ('JIRA_OAUTH_CLIENT_ID',)),
    "finding-0007": ("generic-api-key", "possibly_live", ('JIRA_OAUTH_CLIENT_SECRET',)),
    "finding-0008": ("generic-api-key", "possibly_live", ('OPENROUTER_API_KEY',)),
    "finding-0009": ("generic-api-key", "possibly_live", ('SLACK_BOT_TOKEN',)),
    "finding-0010": ("linear-api-key", "possibly_live", ('LINEAR_API_KEY',)),
    "finding-0011": ("openai-api-key", "possibly_live", ('OPENAI_API_KEY',)),
    "finding-0012": ("openai-api-key", "possibly_live", ('ASSISTANTS_API_KEY',)),
    "finding-0013": ("curl-auth-header", "false_positive", ()),
    "finding-0014": ("curl-auth-header", "false_positive", ()),
    "finding-0015": ("curl-auth-header", "false_positive", ()),
    "finding-0016": ("curl-auth-header", "false_positive", ()),
    "finding-0017": ("curl-auth-header", "false_positive", ()),
    "finding-0018": ("generic-api-key", "possibly_live", ('ALEXA_CLIENT_SECRET',)),
    "finding-0019": ("jwt", "false_positive", ('SUPABASE_SERVICE_KEY',)),
    "finding-0020": ("private-key", "possibly_live", ()),
    "finding-0021": ("atlassian-api-token", "possibly_live", ('api_token',)),
}

# Independently derived from the scanner reports at triage time:
# (group_id, scan, path, commit or "", start_line). Deleting a finding or an
# occurrence from the evidence and adjusting its totals does not pass.
BASELINE = [
    ('finding-0001', 'working_tree', '.env', '', 79),
    ('finding-0002', 'working_tree', '.env', '', 105),
    ('finding-0003', 'working_tree', '.env', '', 84),
    ('finding-0004', 'working_tree', '.env', '', 10),
    ('finding-0005', 'working_tree', '.env', '', 100),
    ('finding-0006', 'working_tree', '.env', '', 108),
    ('finding-0007', 'working_tree', '.env', '', 109),
    ('finding-0008', 'working_tree', '.env', '', 114),
    ('finding-0009', 'working_tree', '.env', '', 126),
    ('finding-0010', 'working_tree', '.env', '', 6),
    ('finding-0011', 'working_tree', '.env', '', 91),
    ('finding-0012', 'working_tree', '.env', '', 97),
    ('finding-0013', 'history', 'AI-105_IMPLEMENTATION_REPORT.md', '2a637996927806a2861e176d793cc0e0d766e401', 149),
    ('finding-0013', 'history', 'AI-105_IMPLEMENTATION_REPORT.md', 'f0785329ee2b42f060310eefc2c3c704ee9e967b', 149),
    ('finding-0013', 'history', 'docs/reports/AI-105_IMPLEMENTATION_REPORT.md', '66ce568c16694d161ec2434eb67a8f807053fe50', 149),
    ('finding-0013', 'history', 'docs/reports/AI-105_IMPLEMENTATION_REPORT.md', '7f6e2a8e9c4f2bb8632a07722862945e2f7741bb', 149),
    ('finding-0013', 'working_tree', 'docs/reports/AI-105_IMPLEMENTATION_REPORT.md', '', 149),
    ('finding-0014', 'history', 'AI-105_IMPLEMENTATION_REPORT.md', '2a637996927806a2861e176d793cc0e0d766e401', 277),
    ('finding-0014', 'history', 'AI-105_IMPLEMENTATION_REPORT.md', 'f0785329ee2b42f060310eefc2c3c704ee9e967b', 277),
    ('finding-0014', 'history', 'docs/reports/AI-105_IMPLEMENTATION_REPORT.md', '66ce568c16694d161ec2434eb67a8f807053fe50', 277),
    ('finding-0014', 'history', 'docs/reports/AI-105_IMPLEMENTATION_REPORT.md', '7f6e2a8e9c4f2bb8632a07722862945e2f7741bb', 277),
    ('finding-0014', 'working_tree', 'docs/reports/AI-105_IMPLEMENTATION_REPORT.md', '', 277),
    ('finding-0015', 'history', 'AI-105_IMPLEMENTATION_REPORT.md', '2a637996927806a2861e176d793cc0e0d766e401', 375),
    ('finding-0015', 'history', 'AI-105_IMPLEMENTATION_REPORT.md', 'f0785329ee2b42f060310eefc2c3c704ee9e967b', 375),
    ('finding-0015', 'history', 'docs/reports/AI-105_IMPLEMENTATION_REPORT.md', '66ce568c16694d161ec2434eb67a8f807053fe50', 375),
    ('finding-0015', 'history', 'docs/reports/AI-105_IMPLEMENTATION_REPORT.md', '7f6e2a8e9c4f2bb8632a07722862945e2f7741bb', 375),
    ('finding-0015', 'working_tree', 'docs/reports/AI-105_IMPLEMENTATION_REPORT.md', '', 375),
    ('finding-0016', 'history', 'AI-112_IMPLEMENTATION_SUMMARY.md', '16b6835b93ce59567a0bd83de36ff1845f213c55', 93),
    ('finding-0016', 'history', 'AI-112_IMPLEMENTATION_SUMMARY.md', '1f5bf95af3c85a091c10edf6806421662c7a374b', 93),
    ('finding-0016', 'history', 'AI-112_IMPLEMENTATION_SUMMARY.md', '74c80c24a746020ca2787f9a6f3a4aa2da30c83a', 93),
    ('finding-0016', 'history', 'AI-112_TEST_REPORT.md', '16b6835b93ce59567a0bd83de36ff1845f213c55', 243),
    ('finding-0016', 'history', 'AI-112_TEST_REPORT.md', '1f5bf95af3c85a091c10edf6806421662c7a374b', 243),
    ('finding-0016', 'history', 'AI-112_TEST_REPORT.md', '74c80c24a746020ca2787f9a6f3a4aa2da30c83a', 243),
    ('finding-0016', 'history', 'docs/reports/AI-112_IMPLEMENTATION_SUMMARY.md', '66ce568c16694d161ec2434eb67a8f807053fe50', 93),
    ('finding-0016', 'history', 'docs/reports/AI-112_IMPLEMENTATION_SUMMARY.md', '7f6e2a8e9c4f2bb8632a07722862945e2f7741bb', 93),
    ('finding-0016', 'history', 'docs/reports/AI-112_TEST_REPORT.md', '66ce568c16694d161ec2434eb67a8f807053fe50', 243),
    ('finding-0016', 'history', 'docs/reports/AI-112_TEST_REPORT.md', '7f6e2a8e9c4f2bb8632a07722862945e2f7741bb', 243),
    ('finding-0016', 'working_tree', 'docs/reports/AI-112_IMPLEMENTATION_SUMMARY.md', '', 93),
    ('finding-0016', 'working_tree', 'docs/reports/AI-112_TEST_REPORT.md', '', 243),
    ('finding-0017', 'history', 'docs/ENVIRONMENT_CONFIGURATION.md', '1991b44c0be52bafa65939e2966b606d7d5f75cb', 67),
    ('finding-0017', 'history', 'docs/ENVIRONMENT_CONFIGURATION.md', '2daef94040a55b01bc647967a4d9766182a36a67', 67),
    ('finding-0017', 'working_tree', 'docs/ENVIRONMENT_CONFIGURATION.md', '', 67),
    ('finding-0017', 'working_tree', 'generations/Agent-Engineers/docs/ENVIRONMENT_CONFIGURATION.md', '', 67),
    ('finding-0017', 'working_tree', 'generations/agent-dashboard/docs/ENVIRONMENT_CONFIGURATION.md', '', 67),
    ('finding-0018', 'working_tree', 'generations/homesentinel/.env', '', 8),
    ('finding-0019', 'working_tree', 'generations/homesentinel/backend/backend/Archon/.github/workflows/ci.yml', '', 14),
    ('finding-0020', 'working_tree', 'generations/homesentinel/backend/certs/key.pem', '', 1),
    ('finding-0021', 'history', 'slack-jira-bridge/config.yaml', '64e86d51d7266fa97ba5fe7a0697336279c94262', 4),
    ('finding-0021', 'history', 'slack-jira-bridge/config.yaml', '91096303ff4925ab2f62de4be4861641b1674ea2', 4),
]


def occurrence_rows(document: dict[str, Any]) -> list[tuple[str, str, str, str, int]]:
    return sorted(
        (f["group_id"], o["scan"], o["path"], o.get("commit", ""), o["start_line"])
        for f in document["findings"]
        for o in f["occurrences"]
    )


def _relative(path: object) -> bool:
    return (
        isinstance(path, str)
        and bool(path)
        and not path.startswith(("/", "~"))
        and ".." not in path.split("/")
    )


def problems(document: dict[str, Any]) -> list[str]:
    """Fixed-string problems with an evidence document; never echoes values."""
    found: list[str] = []
    if set(document) != TOP_LEVEL:
        found.append("top-level members differ from the allowlist")
        return found
    findings = document["findings"]
    ids = [f.get("group_id") for f in findings]
    if ids != [f"finding-{index:04d}" for index in range(1, len(findings) + 1)]:
        found.append("group ids are not sequential and unique")
    for f in findings:
        if set(f) != FINDING_FIELDS:
            found.append("finding members differ from the allowlist")
            continue
        if f["reason"] not in REASONS.get(f["verdict"], set()):
            found.append("verdict and reason do not match")
        if not _relative(f["path"]):
            found.append("finding path is not repository-relative")
        if not isinstance(f["variable_names"], list) or not all(
            isinstance(name, str) and name for name in f["variable_names"]
        ):
            found.append("variable names are not a list of names")
        occurrences = f["occurrences"]
        if not occurrences:
            found.append("finding has no occurrences")
            continue
        for o in occurrences:
            expected = HISTORY_OCCURRENCE_FIELDS if o.get("scan") == "history" else OCCURRENCE_FIELDS
            if o.get("scan") not in ("history", "working_tree") or set(o) != expected:
                found.append("occurrence members differ from the allowlist")
            elif not _relative(o["path"]):
                found.append("occurrence path is not repository-relative")
        if f["path"] != sorted(o["path"] for o in occurrences)[0]:
            found.append("representative path is not the first sorted occurrence path")
        if f["history_only"] != all(o["scan"] == "history" for o in occurrences):
            found.append("history_only does not match the occurrences")
        if any(o["scan"] == "history" for o in occurrences) and not f["tracked"]:
            found.append("a finding with history occurrences is not tracked")
    if found:
        return found
    if {f["group_id"]: (f["rule_id"], f["verdict"], tuple(f["variable_names"])) for f in findings} != VERDICTS:
        found.append("verdicts, rules or names differ from the pinned triage")
    rows = occurrence_rows(document)
    counts = Counter(rows)
    if any(n > 1 for n in counts.values()):
        found.append("an occurrence appears more than once")
    if rows != sorted(BASELINE):
        found.append("occurrences do not reconcile with the baseline")
    totals = document["counts"]
    history = sum(1 for row in rows if row[1] == "history")
    live = [f for f in findings if f["verdict"] == "possibly_live"]
    if totals != {
        "false_positive_findings": len(findings) - len(live),
        "findings": len(findings),
        "history_occurrences": history,
        "possibly_live_findings": len(live),
        "total_occurrences": len(rows),
        "working_tree_occurrences": len(rows) - history,
    }:
        found.append("counts do not match the findings")
    rotation = document["rotation_inputs"]
    if rotation != {
        "issue": 79,
        "tracked_in_public_history_group_ids": [f["group_id"] for f in live if f["tracked"]],
        "unnamed_group_ids": [f["group_id"] for f in live if not f["variable_names"]],
        "variable_names": sorted({name for f in live for name in f["variable_names"]}),
    }:
        found.append("rotation inputs are not derived from the possibly_live findings")
    return found


class AgentEngineersSecretTriageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.text = EVIDENCE.read_text(encoding="utf-8")
        cls.document = json.loads(cls.text)

    def test_committed_evidence_has_no_problems(self) -> None:
        self.assertEqual(problems(self.document), [])

    def test_written_with_sorted_keys_and_indent(self) -> None:
        self.assertEqual(
            self.text, json.dumps(self.document, indent=2, sort_keys=True) + "\n", "evidence formatting differs"
        )

    def test_redaction_leaves_evidence_unchanged(self) -> None:
        self.assertTrue(redact(self.document) == self.document, "redact changes the evidence")

    def test_provenance_and_preservation(self) -> None:
        baseline = self.document["baseline"]
        self.assertEqual(baseline["scanner"], "gitleaks")
        self.assertEqual(baseline["earlier_reported_total"], 23)
        self.assertRegex(baseline["head_commit"], r"^[0-9a-f]{40}$")
        self.assertIn("--redact", baseline["history_scan"])
        self.assertIn("--all", baseline["history_scan"])
        self.assertIn("--redact", baseline["working_tree_scan"])
        self.assertEqual(
            self.document["checkout_preservation"],
            {"git_status_short_unchanged": True, "head_unchanged": True},
        )

    def test_no_value_derived_members(self) -> None:
        def names(value: Any) -> list[str]:
            if isinstance(value, dict):
                return [str(k) for k in value] + [n for v in value.values() for n in names(v)]
            if isinstance(value, list):
                return [n for v in value for n in names(v)]
            return []

        banned = ("sha256", "hash", "fingerprint", "secret", "match", "line_content", "author", "value")
        for name in names(self.document):
            self.assertFalse(any(word in name.lower() for word in banned), "value-derived member name present")

    def test_todo_entry_matches_evidence(self) -> None:
        todo = (REPO_ROOT / "TODO.md").read_text(encoding="utf-8")
        entry = next(block for block in todo.split("\n- ") if "Issue #57." in block)
        self.assertIn(EVIDENCE_NAME, entry, "TODO entry does not link the evidence")
        counts = self.document["counts"]
        prose = " ".join(entry.split())
        self.assertIn(
            f"{counts['working_tree_occurrences']} working-tree and {counts['history_occurrences']} history"
            f" occurrences, {counts['findings']} unique findings",
            prose,
            "TODO counts differ from the evidence",
        )
        live = [f for f in self.document["findings"] if f["verdict"] == "possibly_live"]
        if live:
            self.assertTrue(entry.startswith("[!]"), "TODO entry must stay blocked while findings need Kenny")
            self.assertIn("#79", entry, "TODO entry does not point at the rotation issue")
            for name in self.document["rotation_inputs"]["variable_names"]:
                self.assertIn(f"`{name}`", entry, "TODO entry misses a rotation variable name")
            for group_id in self.document["rotation_inputs"]["unnamed_group_ids"]:
                self.assertIn(group_id, entry, "TODO entry misses an unnamed finding")
        else:
            self.assertTrue(entry.startswith("[x]"), "TODO entry should be done when nothing needs Kenny")

    def _mutated(self) -> dict[str, Any]:
        return copy.deepcopy(self.document)

    def test_rejects_a_missing_occurrence_even_with_adjusted_counts(self) -> None:
        document = self._mutated()
        finding = next(
            f for f in document["findings"] if sum(o["scan"] == "history" for o in f["occurrences"]) > 1
        )
        index = next(i for i, o in enumerate(finding["occurrences"]) if o["scan"] == "history")
        finding["occurrences"].pop(index)
        document["counts"]["total_occurrences"] -= 1
        document["counts"]["history_occurrences"] -= 1
        self.assertIn("occurrences do not reconcile with the baseline", problems(document))

    def test_rejects_a_duplicate_occurrence(self) -> None:
        document = self._mutated()
        finding = document["findings"][0]
        finding["occurrences"].append(copy.deepcopy(finding["occurrences"][0]))
        self.assertIn("an occurrence appears more than once", problems(document))

    def test_rejects_a_flipped_verdict_with_adjusted_counts(self) -> None:
        document = self._mutated()
        live = next(f for f in document["findings"] if f["verdict"] == "possibly_live" and f["variable_names"])
        live["verdict"], live["reason"] = "false_positive", "verified_placeholder"
        document["counts"]["possibly_live_findings"] -= 1
        document["counts"]["false_positive_findings"] += 1
        names = {n for f in document["findings"] if f["verdict"] == "possibly_live" for n in f["variable_names"]}
        document["rotation_inputs"]["variable_names"] = sorted(names)
        self.assertIn("verdicts, rules or names differ from the pinned triage", problems(document))

    def test_rejects_a_dropped_rotation_name(self) -> None:
        document = self._mutated()
        live = next(f for f in document["findings"] if f["verdict"] == "possibly_live" and f["variable_names"])
        name = live["variable_names"].pop()
        document["rotation_inputs"]["variable_names"].remove(name)
        self.assertIn("verdicts, rules or names differ from the pinned triage", problems(document))

    def test_rejects_a_missing_finding(self) -> None:
        document = self._mutated()
        document["findings"].pop()
        self.assertTrue(problems(document), "a dropped finding passed")

    def test_rejects_duplicate_group_ids(self) -> None:
        document = self._mutated()
        document["findings"][1]["group_id"] = document["findings"][0]["group_id"]
        self.assertIn("group ids are not sequential and unique", problems(document))

    def test_rejects_value_hash_and_unexpected_members(self) -> None:
        for member in ("content_sha256", "secret", "line", "author"):
            document = self._mutated()
            document["findings"][0][member] = "synthetic"
            self.assertIn("finding members differ from the allowlist", problems(document))
            document = self._mutated()
            document["findings"][0]["occurrences"][0][member] = "synthetic"
            self.assertIn("occurrence members differ from the allowlist", problems(document))

    def test_rejects_verdict_reason_mismatch_and_unknown_verdict(self) -> None:
        document = self._mutated()
        live = next(f for f in document["findings"] if f["verdict"] == "possibly_live")
        live["reason"] = "verified_placeholder"
        self.assertIn("verdict and reason do not match", problems(document))
        document = self._mutated()
        document["findings"][0]["verdict"] = "confirmed_live"
        self.assertIn("verdict and reason do not match", problems(document))

    def test_rejects_absolute_and_home_paths(self) -> None:
        for path in ("/tmp/x/.env", "~/x/.env", "../.env"):
            document = self._mutated()
            document["findings"][0]["occurrences"][0]["path"] = path
            self.assertTrue(problems(document), "a non-relative path passed")

    def test_rejects_wrong_history_only_and_rotation_inputs(self) -> None:
        document = self._mutated()
        document["findings"][0]["history_only"] = not document["findings"][0]["history_only"]
        self.assertIn("history_only does not match the occurrences", problems(document))
        document = self._mutated()
        document["rotation_inputs"]["variable_names"].pop()
        self.assertIn("rotation inputs are not derived from the possibly_live findings", problems(document))


if __name__ == "__main__":
    unittest.main()
