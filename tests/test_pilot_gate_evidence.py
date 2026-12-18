"""Committed research-mcp pilot gate evidence (issue #70).

The evidence file records the openclaw-ecc-orchestrator runs of the research-mcp
pilot (rm-m0*, rm-m1*) against the Phase 6 gate: per dispatched unit its
worktree, scope, required tests, reviewer family, merge order, approval and
handoff, plus four checklist assessments that must agree with TODO.md. These
tests read only the committed evidence, TODO.md and in-memory copies; they
check internal consistency, not the authenticity of the external records, and
never touch the orchestrator state, the real home folder or the network.
"""

from __future__ import annotations

import copy
import datetime as dt
import json
import re
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
EVIDENCE_NAME = "inventories/pilot-gate-research-mcp-2026-12-18.json"
EVIDENCE = REPO_ROOT / EVIDENCE_NAME
TODO = REPO_ROOT / "TODO.md"

TOP_LEVEL = {
    "assessments",
    "collected_at",
    "collected_on",
    "discovery",
    "gaps",
    "issue",
    "method",
    "runs",
    "schema_version",
    "sources",
    "units",
}
UNIT_FIELDS = {
    "approval",
    "approval_reason",
    "attempts",
    "author",
    "branch",
    "changed_outside_scope",
    "declared_scope",
    "depends_on",
    "handoff",
    "handoff_reason",
    "merge",
    "merge_reason",
    "observation_id",
    "observed_changed_paths",
    "observed_changed_paths_reason",
    "required_tests",
    "required_tests_reason",
    "review_reason",
    "review_verdict",
    "reviewed_head",
    "reviewer_family",
    "reviews",
    "run_id",
    "sources",
    "state",
    "unit_id",
    "worktree",
}
# Nullable observation -> the member that must explain a null.
REASONS = {
    "observed_changed_paths": "observed_changed_paths_reason",
    "required_tests": "required_tests_reason",
    "reviewer_family": "review_reason",
    "approval": "approval_reason",
    "handoff": "handoff_reason",
}
ASSESSMENTS = {
    "dispatch-three-independent-units": "Dispatch three independent pilot work units.",
    "isolated-worktrees-and-scope": "Verify isolated worktrees and non-overlapping scope.",
    "tests-and-independent-reviews": "Run required tests and independent reviews.",
    "merge-sequentially": "Merge pilot units sequentially.",
}
ISSUE_URL = re.compile(r"^https://github\.com/kennylhilljr/agent-control-plane-infra/issues/(\d+)$")
TODO_MARK = {"pass": "x", "blocked": "!"}


def load() -> dict[str, Any]:
    with EVIDENCE.open(encoding="utf-8") as fh:
        doc: dict[str, Any] = json.load(fh)
    return doc


def todo_items() -> dict[str, tuple[str, str]]:
    """Map each assessed TODO item text to (marker, the item's block text)."""
    lines = TODO.read_text(encoding="utf-8").splitlines()
    found: dict[str, tuple[str, str]] = {}
    for index, line in enumerate(lines):
        for text in ASSESSMENTS.values():
            match = re.match(r"^- \[(.)\] \*\*[A-Z]+\*\* " + re.escape(text), line)
            if match:
                block = [line]
                for follow in lines[index + 1 :]:
                    if not follow.startswith("  "):
                        break
                    block.append(follow)
                found[text] = (match.group(1), "\n".join(block))
    return found


def ancestors(uid: str, deps: dict[str, list[str]]) -> set[str]:
    seen: set[str] = set()
    stack = list(deps.get(uid, []))
    while stack:
        dep = stack.pop()
        if dep not in seen:
            seen.add(dep)
            stack.extend(deps.get(dep, []))
    return seen


def in_scope(path: str, scope: list[str]) -> bool:
    return any(path == entry or (entry.endswith("/") and path.startswith(entry)) for entry in scope)


def recomputed_isolation_problems(units: list[dict[str, Any]]) -> list[str]:
    """Recompute worktree, branch and scope isolation from the unit records, not the stored flags."""
    problems: list[str] = []
    for rid in sorted({u["run_id"] for u in units}):
        run_units = [u for u in units if u["run_id"] == rid]
        for key in ("worktree", "branch"):
            values = [u[key] for u in run_units]
            if len(values) != len(set(values)):
                problems.append(f"{rid} shares a {key}")
        deps = {u["unit_id"]: u["depends_on"] for u in run_units}
        for i, a in enumerate(run_units):
            for b in run_units[i + 1 :]:
                ordered = a["unit_id"] in ancestors(b["unit_id"], deps) or b["unit_id"] in ancestors(a["unit_id"], deps)
                if not ordered and set(a["declared_scope"]) & set(b["declared_scope"]):
                    problems.append(f"{rid}: unordered {a['unit_id']} and {b['unit_id']} share scope")
    for u in units:
        if any(not in_scope(p, u["declared_scope"]) for p in u["observed_changed_paths"] or []):
            problems.append(f"{u['observation_id']} changed a path outside its declared scope")
    return problems


def assessment_problems(doc: dict[str, Any]) -> list[str]:
    """Reasons the four assessments are unsupported by the document's own records."""
    problems: list[str] = []
    obs = {u["observation_id"]: u for u in doc["units"]}
    runs = {r["run_id"]: r for r in doc["runs"]}
    gaps = {g["id"]: g for g in doc["gaps"]}
    by_id = {a["id"]: a for a in doc["assessments"]}
    if set(by_id) != set(ASSESSMENTS) or len(doc["assessments"]) != len(ASSESSMENTS):
        problems.append("assessments must be exactly the four Phase 6 items")
    for aid, a in by_id.items():
        if a.get("todo_item") != ASSESSMENTS.get(aid):
            problems.append(f"{aid}: todo_item text")
        support = [obs.get(o) for o in a.get("supporting_observations", [])]
        if any(s is None for s in support):
            problems.append(f"{aid}: cites an unknown observation")
            continue
        for gid in a.get("relevant_gaps", []):
            if gid not in gaps or gaps[gid]["assessment"] != aid:
                problems.append(f"{aid}: unknown or mismatched gap {gid}")
        open_gaps = [gid for gid in a.get("relevant_gaps", []) if gid in gaps and not gaps[gid]["resolved"]]
        if a["status"] == "blocked":
            if not ISSUE_URL.match(a.get("follow_up") or ""):
                problems.append(f"{aid}: blocked without a follow-up issue URL")
            if not open_gaps:
                problems.append(f"{aid}: blocked without an unresolved gap")
            if any(gaps[g]["follow_up"] != a.get("follow_up") for g in open_gaps):
                problems.append(f"{aid}: gap follow-up differs from the assessment's")
            continue
        if a["status"] != "pass":
            problems.append(f"{aid}: unknown status {a['status']!r}")
            continue
        if open_gaps:
            problems.append(f"{aid}: pass with unresolved gap {open_gaps}")
        if not support:
            problems.append(f"{aid}: pass without supporting observations")
            continue
        if aid == "dispatch-three-independent-units":
            if len({s["run_id"] for s in support}) != 1 or len(support) < 3:
                problems.append(f"{aid}: needs three or more units from one run")
            run_units = [u for u in doc["units"] if u["run_id"] == support[0]["run_id"]]
            deps = {u["unit_id"]: u["depends_on"] for u in run_units}
            ids = [s["unit_id"] for s in support]
            if any(x in ancestors(y, deps) for x in ids for y in ids if x != y):
                problems.append(f"{aid}: supporting units depend on each other")
            if any(s["merge"]["status"] != "merged" or not s["worktree"] for s in support):
                problems.append(f"{aid}: a supporting unit has no worktree or was not merged")
        elif aid == "isolated-worktrees-and-scope":
            for rid in {s["run_id"] for s in support}:
                r = runs[rid]
                if not (r["worktrees_unique"] and r["branches_unique"]) or r["scope_overlaps_among_unordered"]:
                    problems.append(f"{aid}: {rid} shares a worktree, branch or unordered scope")
            if any(s["changed_outside_scope"] for s in support):
                problems.append(f"{aid}: a unit changed files outside its scope")
            problems.extend(f"{aid}: {p}" for p in recomputed_isolation_problems(support))
        elif aid == "tests-and-independent-reviews":
            for s in support:
                tests = s["required_tests"] or []
                if not tests or any(t["required"] and t["status"] != "passed" for t in tests):
                    problems.append(f"{aid}: {s['observation_id']} required tests not passed")
                if s["review_verdict"] != "approved" or s["reviewer_family"] in (None, s["author"]["family"]):
                    problems.append(f"{aid}: {s['observation_id']} lacks an approving different-family review")
        elif aid == "merge-sequentially":
            for rid in {s["run_id"] for s in support}:
                if runs[rid]["merge_history_linear"] is not True:
                    problems.append(f"{aid}: {rid} merge history not linear")
            for s in support:
                approval = s["approval"] or {}
                if s["merge"]["status"] != "merged" or str(approval.get("decided_by", "agents:")).startswith("agents:"):
                    problems.append(f"{aid}: {s['observation_id']} lacks an owner merge approval")
                if not (approval.get("plan_sha256_matches_run") and approval.get("head_matches_review")):
                    problems.append(f"{aid}: {s['observation_id']} approval not bound to plan and head")
    return problems


class PilotGateEvidenceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.doc = load()

    def test_file_is_canonical_json_with_expected_members(self) -> None:
        text = EVIDENCE.read_text(encoding="utf-8")
        self.assertEqual(text, json.dumps(self.doc, indent=2, sort_keys=True) + "\n")
        self.assertEqual(set(self.doc), TOP_LEVEL)

    def test_collection_date_matches_file_name(self) -> None:
        collected = dt.datetime.fromisoformat(self.doc["collected_at"].replace("Z", "+00:00"))
        self.assertIsNotNone(collected.tzinfo)
        day = collected.astimezone(dt.timezone.utc).date().isoformat()
        self.assertEqual(day, self.doc["collected_on"])
        self.assertIn(day, EVIDENCE_NAME)

    def test_runs_cover_discovery_and_committed_plans(self) -> None:
        run_ids = [r["run_id"] for r in self.doc["runs"]]
        self.assertEqual(len(run_ids), len(set(run_ids)))
        self.assertEqual(run_ids, self.doc["discovery"]["run_ids"])
        self.assertTrue(all(re.match(r"^rm-m[01][a-z]$", rid) for rid in run_ids))
        for r in self.doc["runs"]:
            with self.subTest(run=r["run_id"]):
                planned, done, rest = r["planned_unit_ids"], r["dispatched_unit_ids"], r["undispatched_unit_ids"]
                self.assertEqual(sorted(planned), sorted(done + rest))
                self.assertFalse(set(done) & set(rest))
                self.assertEqual(r["undispatched_reason"] is None, not rest)
                self.assertEqual(r["kind"], "implementation" if done else "plan-check-only")
                self.assertRegex(
                    r["plan"]["committed_revision"], r"^https://github\.com/kennylhilljr/research-mcp/commit/[0-9a-f]{40}$"
                )
                self.assertTrue(r["source"]["run"].startswith("~/") and r["source"]["run"].endswith(f"/{r['run_id']}/run.json"))

    def test_every_dispatched_unit_has_one_complete_observation(self) -> None:
        ids = [u["observation_id"] for u in self.doc["units"]]
        self.assertEqual(len(ids), len(set(ids)))
        expected = sorted(f"{r['run_id']}/{uid}" for r in self.doc["runs"] for uid in r["dispatched_unit_ids"])
        self.assertEqual(sorted(ids), expected)
        for u in self.doc["units"]:
            with self.subTest(unit=u["observation_id"]):
                self.assertTrue(UNIT_FIELDS <= set(u), UNIT_FIELDS - set(u))
                self.assertEqual(u["observation_id"], f"{u['run_id']}/{u['unit_id']}")
                for field, reason in REASONS.items():
                    self.assertEqual(u[field] is None, bool(u[reason]), f"{field} null needs {reason}")
                self.assertEqual(u["merge"]["merged_commit"] is None, bool(u["merge_reason"]))
                self.assertTrue(u["worktree"].startswith("~/") and u["worktree"].endswith(f"/{u['run_id']}/{u['unit_id']}"))
                self.assertEqual(u["branch"], f"ecc/{u['run_id']}/{u['unit_id']}")
                self.assertTrue(u["sources"]["unit"].startswith("~/") and f"#/units/{u['unit_id']}" in u["sources"]["unit"])
                if u["merge"]["status"] == "merged":
                    self.assertTrue(u["merge"]["on_research_mcp_main"])
                    self.assertTrue(
                        u["merge"]["source"].startswith("~/") and "merge-queue.json#/history/" in u["merge"]["source"]
                    )

    def test_assessments_are_supported(self) -> None:
        self.assertEqual(assessment_problems(self.doc), [])

    def test_assessments_agree_with_todo(self) -> None:
        items = todo_items()
        self.assertEqual(set(items), set(ASSESSMENTS.values()))
        for a in self.doc["assessments"]:
            with self.subTest(assessment=a["id"]):
                marker, block = items[a["todo_item"]]
                self.assertEqual(marker, TODO_MARK[a["status"]])
                if a["status"] == "blocked":
                    number = ISSUE_URL.match(a["follow_up"]).group(1)  # type: ignore[union-attr]
                    self.assertIn(f"Follow-up: #{number}", block)
                else:
                    self.assertIn(a["id"], block)
                    for rid in a["supporting_runs"]:
                        self.assertIn(rid, block)

    def test_import_note_names_committed_research_mcp_plans(self) -> None:
        text = TODO.read_text(encoding="utf-8")
        section = text[text.index("## Phase 6") : text.index("## Phase 7")]
        self.assertNotIn("Not yet committed", section)
        for needle in ("`research-mcp`", "plan-m0.json", "plan-m1.json", "`79a1416`", "`935b6ba`", EVIDENCE_NAME):
            self.assertIn(needle, section)
        revisions = {r["plan"]["committed_revision"][-40:] for r in self.doc["runs"] if r["run_id"] in ("rm-m0f", "rm-m1f")}
        self.assertTrue(any(rev.startswith("79a1416") for rev in revisions))
        self.assertTrue(any(rev.startswith("935b6ba") for rev in revisions))


class AssessmentRejectionTest(unittest.TestCase):
    """In-memory copies show that unsupported passing assessments are rejected."""

    def setUp(self) -> None:
        self.doc = load()

    def assessment(self, doc: dict[str, Any], aid: str) -> dict[str, Any]:
        return next(a for a in doc["assessments"] if a["id"] == aid)

    def test_pass_with_missing_support_is_rejected(self) -> None:
        doc = copy.deepcopy(self.doc)
        a = self.assessment(doc, "dispatch-three-independent-units")
        a["supporting_observations"] = a["supporting_observations"][:2]
        self.assertTrue(any("three or more" in p for p in assessment_problems(doc)))

    def test_pass_with_unresolved_gap_is_rejected(self) -> None:
        doc = copy.deepcopy(self.doc)
        a = self.assessment(doc, "tests-and-independent-reviews")
        a["status"] = "pass"
        problems = assessment_problems(doc)
        self.assertTrue(any("unresolved gap" in p for p in problems))
        self.assertTrue(any("different-family" in p for p in problems))

    def test_shared_scope_is_rejected_even_with_clean_flags(self) -> None:
        doc = copy.deepcopy(self.doc)
        roots = {f"rm-m0f/M0-{n}" for n in ("08", "17")}
        units = [u for u in doc["units"] if u["observation_id"] in roots]
        units[1]["declared_scope"] = units[1]["declared_scope"] + [units[0]["declared_scope"][0]]
        self.assertTrue(any("share scope" in p for p in assessment_problems(doc)))

    def test_blocked_without_follow_up_is_rejected(self) -> None:
        doc = copy.deepcopy(self.doc)
        self.assessment(doc, "merge-sequentially")["follow_up"] = None
        self.assertTrue(any("without a follow-up" in p for p in assessment_problems(doc)))


if __name__ == "__main__":
    unittest.main()
