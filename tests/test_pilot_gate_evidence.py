"""Committed research-mcp pilot gate evidence (issue #70).

The evidence file records the openclaw-ecc-orchestrator runs of the research-mcp
pilot (rm-m0*, rm-m1*) against the Phase 6 gate: per dispatched unit its
worktree, scope, required tests, reviewer family, merge order, approval and
handoff, plus four checklist assessments that must agree with TODO.md. These
tests read only the committed evidence, TODO.md and in-memory copies; they
check internal consistency, not the authenticity of the external records, and
never touch the orchestrator state, the real home folder or the network.
Under owner decision #126, merge-sequentially accepts agent merge approvals
only in rm-m0b, rm-m0f and rm-m1f, and only once the agent-merge-approval gap
is resolved and the assessment cites #126.
"""

from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import re
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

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
MERGE_DECISION_ISSUE = "https://github.com/kennylhilljr/agent-control-plane-infra/issues/126"
AGENT_APPROVAL_GAP = "agent-merge-approval"
# Owner decision #126: agent merge approvals in these runs count toward the Phase 6 merge gate, whatever their risk.
PILOT_MERGE_RUNS = frozenset({"rm-m0b", "rm-m0f", "rm-m1f"})

# Different-family review supplement for the blocked review assessment (issue #125).
SUPPLEMENT_NAME = "inventories/pilot-independent-reviews-research-mcp-2026-12-18.json"
SUPPLEMENT = REPO_ROOT / SUPPLEMENT_NAME
SUPPLEMENT_ASSESSMENT = "tests-and-independent-reviews"
# SHA-256 of the supplement's canonical JSON. The record copies the ops comments on #125 and is
# immutable evidence: any change to its free text (method, rule, finding or result summaries) fails
# validation, so it cannot be rewritten to claim approval or contradict the record. A deliberate
# correction updates this digest in the same reviewed commit.
SUPPLEMENT_SHA256 = "0e55e79d92e94910dffa5c938f0440f49fd7fb7d5b3d44f516e0a0dc23a65d5d"
SUPPLEMENT_ISSUE = "https://github.com/kennylhilljr/agent-control-plane-infra/issues/125"
COMMENT_URL = re.compile(r"^" + re.escape(SUPPLEMENT_ISSUE) + r"#issuecomment-\d+$")
RESEARCH_ISSUE = re.compile(r"^https://github\.com/kennylhilljr/research-mcp/issues/(\d+)$")
SUPPLEMENT_UNITS = {
    "rm-m0f/M0-08": (["PLAT-50", "PLAT-51", "PLAT-52", "PLAT-53"], "FAIL"),
    "rm-m0f/M0-17": (["SRCH-38"], "PASS"),
    "rm-m0f/M0-18": (["PLAT-30"], "FAIL"),
}
DISPOSITIONS = {"confirmed", "refuted", "downgraded"}
SEVERITIES = {"P0", "P1", "P2", "P3"}
# Pinned to the ops comments on #125: the review run and the two comments it came from.
SUPPLEMENT_REVIEWER = {
    "tool": "Codex CLI",
    "version": "0.178.0",
    "model": "gpt-5.6-sol",
    "provider": "OpenAI",
    "family": "openai",
}
SUPPLEMENT_COMMENTS = {
    ("disposition", "2026-12-18T14:41:27Z", SUPPLEMENT_ISSUE + "#issuecomment-7843719799"),
    ("evidence", "2026-12-18T14:49:23Z", SUPPLEMENT_ISSUE + "#issuecomment-7843921413"),
}
SUPPLEMENT_METHOD = {
    "review_date": "2026-12-18",
    "plan_revision": "79a1416",
    "verdict_format": "VERDICT: PASS or VERDICT: FAIL as the reviewer's last line",
    "verdict_source": "codex stdout",
    "masked_log_used": False,
    "exit_code": 0,
}
# Free-text method and result members: phrases each must contain.
SUPPLEMENT_METHOD_PHRASES = {
    "mode": ("codex exec -s read-only", "clean clone", "merged head"),
    "scope": ("Full merged unit diff", "previous_commit..merged_commit", "acceptance criteria"),
}
SUPPLEMENT_RESULT_PHRASES = ("not approvals", "does not fix the findings", "rm-m1f", "#126")
_RM = "https://github.com/kennylhilljr/research-mcp/issues/"
# Per unit: (disposition, reported severity, final severity, location, follow-up), as recorded by ops.
SUPPLEMENT_FINDINGS = {
    "rm-m0f/M0-08": {
        ("confirmed", "P2", "P2", "src/research_mcp/platform/stores.py:195", _RM + "97"),
        ("refuted", "P2", None, "tests/unit/platform/test_stores.py:174", None),
        ("downgraded", "P2", "P3", "src/research_mcp/platform/stores.py:27", None),
    },
    "rm-m0f/M0-17": {("confirmed", "P3", "P3", "tests/unit/core/test_ids.py:370", None)},
    "rm-m0f/M0-18": {("confirmed", "P2", "P2", "tests/unit/core/test_envelope.py:42", _RM + "98")},
}
# Location -> phrases the finding summary must keep (the substance of each finding).
SUPPLEMENT_SUMMARY_PHRASES = {
    "src/research_mcp/platform/stores.py:195": ("BEGIN IMMEDIATE", "outside the rollback try", "PLAT-52"),
    "tests/unit/platform/test_stores.py:174": ("complete_statement", "does prove the rollback"),
    "src/research_mcp/platform/stores.py:27": ("PLAT-53", "not a defect"),
    "tests/unit/core/test_ids.py:370": ("SRCH-11", "SRCH-15"),
    "tests/unit/core/test_envelope.py:42": ("skipped_budget is absent", "Test-only gap"),
}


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


def cites_merge_decision(assessment: dict[str, Any]) -> bool:
    """True when the assessment points at owner decision #126 by follow-up URL or evidence text."""
    if assessment.get("follow_up") == MERGE_DECISION_ISSUE:
        return True
    return any(isinstance(e, str) and "#126" in e for e in assessment.get("evidence") or [])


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
            decision_applies = gaps.get(AGENT_APPROVAL_GAP, {}).get("resolved") is True and cites_merge_decision(a)
            for s in support:
                approval = s["approval"] or {}
                by_agents = str(approval.get("decided_by", "agents:")).startswith("agents:")
                accepted_agent = by_agents and decision_applies and s["run_id"] in PILOT_MERGE_RUNS
                if s["merge"]["status"] != "merged" or (by_agents and not accepted_agent):
                    problems.append(f"{aid}: {s['observation_id']} lacks an owner merge approval")
                if not (approval.get("plan_sha256_matches_run") and approval.get("head_matches_review")):
                    problems.append(f"{aid}: {s['observation_id']} approval not bound to plan and head")
    return problems


def canonical(doc: dict[str, Any]) -> str:
    return json.dumps(doc, indent=2, sort_keys=True) + "\n"


def load_supplement() -> dict[str, Any]:
    with SUPPLEMENT.open(encoding="utf-8") as fh:
        doc: dict[str, Any] = json.load(fh)
    return doc


def supplement_problems(supp: dict[str, Any], audit: dict[str, Any]) -> list[str]:
    """Reasons the supplement cannot justify the review assessment as passed.

    Checks the records against the historical audit: three distinct independent
    units of one run, a reviewer family different from the author's, conclusive
    verdicts, full merge-queue ranges, passing required tests, and an issue link
    for every confirmed P0-P2 finding.
    """
    problems: list[str] = []
    obs = {u["observation_id"]: u for u in audit["units"]}
    if supp.get("assessment") != SUPPLEMENT_ASSESSMENT or supp.get("issue") != SUPPLEMENT_ISSUE:
        problems.append("supplement: wrong assessment or issue")
    if supp.get("historical_audit") != EVIDENCE_NAME:
        problems.append("supplement: historical audit reference")
    disposition = supp.get("disposition") or {}
    if disposition.get("route") != "evidence" or disposition.get("owner_exception") is not False:
        problems.append("supplement: disposition is not the evidence route")
    prov = supp.get("provenance") or {}
    comments = prov.get("comments") or []
    authenticity = prov.get("authenticity") or ""
    if prov.get("supplied_by") != "openclaw-ops-assist[bot]" or "cannot establish the authenticity" not in authenticity:
        problems.append("supplement: provenance")
    seen = [(c.get("role"), c.get("created_at"), c.get("url")) for c in comments]
    if len(seen) != len(SUPPLEMENT_COMMENTS) or set(seen) != SUPPLEMENT_COMMENTS:
        problems.append("supplement: provenance comments")
    if not all(COMMENT_URL.match(c.get("url") or "") for c in comments):
        problems.append("supplement: provenance comment URL")
    if disposition.get("source") not in {c.get("url") for c in comments if c.get("role") == "disposition"}:
        problems.append("supplement: disposition source is not the disposition comment")
    reviewer = supp.get("reviewer") or {}
    if reviewer != SUPPLEMENT_REVIEWER:
        problems.append("supplement: reviewer metadata differs from the recorded run")
    method = supp.get("method") or {}
    if any(method.get(k) != v or type(method.get(k)) is not type(v) for k, v in SUPPLEMENT_METHOD.items()):
        problems.append("supplement: verdict provenance or method differs from the recorded run")
    for key, phrases in SUPPLEMENT_METHOD_PHRASES.items():
        if not all(p in str(method.get(key) or "") for p in phrases):
            problems.append(f"supplement: method {key} differs from the recorded run")
    reviews = supp.get("reviews") or []
    ids = [r.get("observation_id") for r in reviews]
    if len(ids) != len(set(ids)):
        problems.append("supplement: duplicate unit")
    if set(ids) != set(SUPPLEMENT_UNITS) or len(ids) != 3:
        problems.append("supplement: must review exactly the three rm-m0f units")
    known = [r for r in reviews if r.get("observation_id") in obs]
    runs = {obs[r["observation_id"]]["run_id"] for r in known}
    if len(runs) > 1:
        problems.append("supplement: units come from more than one run")
    for rid in runs:
        deps = {u["unit_id"]: u["depends_on"] for u in audit["units"] if u["run_id"] == rid}
        uids = [obs[r["observation_id"]]["unit_id"] for r in known]
        if any(x in ancestors(y, deps) for x in uids for y in uids if x != y):
            problems.append("supplement: reviewed units depend on each other")
    for r in reviews:
        oid = r.get("observation_id")
        u = obs.get(oid)
        if u is None:
            problems.append(f"supplement: {oid} not in the audit")
            continue
        if r.get("run_id") != u["run_id"] or r.get("unit_id") != u["unit_id"]:
            problems.append(f"supplement: {oid} run or unit id")
        if u["merge"]["status"] != "merged":
            problems.append(f"supplement: {oid} was not merged")
        rng = r.get("range") or {}
        if (
            rng.get("previous_commit") != u["merge"]["previous_commit"]
            or rng.get("merged_commit") != u["merge"]["merged_commit"]
            or not re.fullmatch(r"[0-9a-f]{40}", rng.get("merged_commit") or "")
        ):
            problems.append(f"supplement: {oid} range endpoints differ from the audit")
        author = u["author"]["family"]
        if (r.get("original_review") or {}).get("author_family") != author or reviewer.get("family") in (None, author):
            problems.append(f"supplement: {oid} review is not different-family")
        if (r.get("original_review") or {}).get("reviewer_family") != u["reviewer_family"]:
            problems.append(f"supplement: {oid} original reviewer family differs from the audit")
        criteria, verdict = SUPPLEMENT_UNITS.get(oid, (None, None))
        if r.get("verdict") not in ("PASS", "FAIL") or r.get("conclusive") is not True:
            problems.append(f"supplement: {oid} verdict is inconclusive")
        elif r.get("verdict") != verdict or r.get("criteria") != criteria:
            problems.append(f"supplement: {oid} verdict or criteria differ from the record")
        tests = (r.get("historical_required_tests") or {}).get("tests") or []
        if not tests or tests != u["required_tests"] or any(t["required"] and t["status"] != "passed" for t in tests):
            problems.append(f"supplement: {oid} required tests missing or not passed")
        findings = r.get("findings") or []
        for f in findings:
            if f.get("disposition") not in DISPOSITIONS or f.get("reported_severity") not in SEVERITIES:
                problems.append(f"supplement: {oid} finding disposition or severity")
                continue
            final = f.get("final_severity")
            if final is not None and final not in SEVERITIES:
                problems.append(f"supplement: {oid} finding final severity")
                continue
            summary = str(f.get("summary") or "")
            if not all(p in summary for p in SUPPLEMENT_SUMMARY_PHRASES.get(f.get("location") or "", ("\0",))):
                problems.append(f"supplement: {oid} finding summary lost its substance")
            if (f["disposition"] == "refuted") != (final is None):
                problems.append(f"supplement: {oid} refuted findings have no final severity")
            if f["disposition"] == "confirmed" and final != f["reported_severity"]:
                problems.append(f"supplement: {oid} confirmed finding changed severity")
            serious = final in ("P0", "P1", "P2")
            if serious and not RESEARCH_ISSUE.match(f.get("follow_up") or ""):
                problems.append(f"supplement: {oid} confirmed P0-P2 finding without an issue link")
        recorded = {
            (f.get("disposition"), f.get("reported_severity"), f.get("final_severity"), f.get("location"), f.get("follow_up"))
            for f in findings
        }
        if len(findings) != len(recorded) or recorded != SUPPLEMENT_FINDINGS.get(oid):
            problems.append(f"supplement: {oid} findings differ from the ops record")
        serious_found = any(f.get("final_severity") in ("P0", "P1", "P2") for f in findings)
        if (r.get("verdict") == "FAIL") != serious_found:
            problems.append(f"supplement: {oid} FAIL verdict must match a confirmed P0-P2 finding")
    if hashlib.sha256(canonical(supp).encode("utf-8")).hexdigest() != SUPPLEMENT_SHA256:
        problems.append("supplement: content differs from the pinned ops record")
    result = supp.get("result") or {}
    if result.get("status") != "pass":
        problems.append("supplement: result is not pass")
    if not all(p in str(result.get("summary") or "") for p in SUPPLEMENT_RESULT_PHRASES):
        problems.append("supplement: result summary must keep the FAILs as non-approvals and name the limits")
    return problems


def effective_status(audit: dict[str, Any], assessment: dict[str, Any]) -> str:
    """The assessment's current status: only the review item may be lifted, by a valid supplement."""
    if assessment["id"] == SUPPLEMENT_ASSESSMENT and assessment["status"] == "blocked" and SUPPLEMENT.exists():
        if not supplement_problems(load_supplement(), audit):
            return "pass"
    status: str = assessment["status"]
    return status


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
                status = effective_status(self.doc, a)
                self.assertEqual(marker, TODO_MARK[status])
                if status != a["status"]:
                    # Lifted by the #125 supplement: the item must cite it and its outcome.
                    for needle in (SUPPLEMENT_NAME, a["id"], "rm-m0f", "#125", "research-mcp#97", "research-mcp#98"):
                        self.assertIn(needle, block)
                    for oid, (_, verdict) in SUPPLEMENT_UNITS.items():
                        self.assertIn(f"{oid.split('/')[1]} {verdict}", block)
                elif a["status"] == "blocked":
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


class SupplementTest(unittest.TestCase):
    """The #125 different-family review supplement and in-memory rejection cases."""

    def setUp(self) -> None:
        self.audit = load()
        self.supp = load_supplement()

    def problems(self, mutate: Any) -> list[str]:
        supp = copy.deepcopy(self.supp)
        audit = copy.deepcopy(self.audit)
        mutate(supp, audit)
        return supplement_problems(supp, audit)

    def review(self, supp: dict[str, Any], oid: str) -> dict[str, Any]:
        return next(r for r in supp["reviews"] if r["observation_id"] == oid)

    def test_file_is_canonical_json(self) -> None:
        text = SUPPLEMENT.read_text(encoding="utf-8")
        self.assertEqual(text, json.dumps(self.supp, indent=2, sort_keys=True) + "\n")
        self.assertIn(self.supp["collected_on"], SUPPLEMENT_NAME)

    def test_supplement_is_valid(self) -> None:
        self.assertEqual(supplement_problems(self.supp, self.audit), [])

    def test_historical_audit_stays_blocked(self) -> None:
        a = next(a for a in self.audit["assessments"] if a["id"] == SUPPLEMENT_ASSESSMENT)
        self.assertEqual(a["status"], "blocked")
        self.assertEqual(effective_status(self.audit, a), "pass")
        others = [a for a in self.audit["assessments"] if a["id"] != SUPPLEMENT_ASSESSMENT]
        self.assertTrue(all(effective_status(self.audit, a) == a["status"] for a in others))

    def test_findings_and_links(self) -> None:
        links = sorted(f["follow_up"] for r in self.supp["reviews"] for f in r["findings"] if f["follow_up"])
        self.assertEqual(
            links,
            ["https://github.com/kennylhilljr/research-mcp/issues/97", "https://github.com/kennylhilljr/research-mcp/issues/98"],
        )
        m008 = [f["disposition"] for f in self.review(self.supp, "rm-m0f/M0-08")["findings"]]
        self.assertEqual(sorted(m008), ["confirmed", "downgraded", "refuted"])

    def test_missing_unit_is_rejected(self) -> None:
        problems = self.problems(lambda s, a: s["reviews"].pop())
        self.assertTrue(any("exactly the three" in p for p in problems))

    def test_duplicate_unit_is_rejected(self) -> None:
        problems = self.problems(lambda s, a: s["reviews"].append(copy.deepcopy(s["reviews"][0])))
        self.assertTrue(any("duplicate unit" in p for p in problems))

    def test_dependent_units_are_rejected(self) -> None:
        def mutate(s: dict[str, Any], a: dict[str, Any]) -> None:
            next(u for u in a["units"] if u["observation_id"] == "rm-m0f/M0-18")["depends_on"] = ["M0-17"]

        self.assertTrue(any("depend on each other" in p for p in self.problems(mutate)))

    def test_same_family_review_is_rejected(self) -> None:
        problems = self.problems(lambda s, a: s["reviewer"].update(family="anthropic"))
        self.assertTrue(any("not different-family" in p for p in problems))

    def test_inconclusive_verdict_is_rejected(self) -> None:
        def mutate(s: dict[str, Any], a: dict[str, Any]) -> None:
            self.review(s, "rm-m0f/M0-17").update(verdict="INCONCLUSIVE", conclusive=False)

        self.assertTrue(any("inconclusive" in p for p in self.problems(mutate)))

    def test_incorrect_range_endpoint_is_rejected(self) -> None:
        def mutate(s: dict[str, Any], a: dict[str, Any]) -> None:
            r = self.review(s, "rm-m0f/M0-17")
            r["range"]["previous_commit"] = self.review(s, "rm-m0f/M0-18")["range"]["previous_commit"]

        self.assertTrue(any("range endpoints" in p for p in self.problems(mutate)))

    def test_failed_or_missing_required_tests_are_rejected(self) -> None:
        def failed(s: dict[str, Any], a: dict[str, Any]) -> None:
            for u in a["units"]:
                if u["observation_id"] == "rm-m0f/M0-08":
                    u["required_tests"][0]["status"] = "failed"
            self.review(s, "rm-m0f/M0-08")["historical_required_tests"]["tests"][0]["status"] = "failed"

        def missing(s: dict[str, Any], a: dict[str, Any]) -> None:
            self.review(s, "rm-m0f/M0-08")["historical_required_tests"]["tests"] = []

        for mutate in (failed, missing):
            self.assertTrue(any("required tests" in p for p in self.problems(mutate)))

    def test_confirmed_finding_without_issue_link_is_rejected(self) -> None:
        def mutate(s: dict[str, Any], a: dict[str, Any]) -> None:
            self.review(s, "rm-m0f/M0-18")["findings"][0]["follow_up"] = None

        self.assertTrue(any("without an issue link" in p for p in self.problems(mutate)))

    def test_unknown_reviewer_family_is_rejected(self) -> None:
        problems = self.problems(lambda s, a: s["reviewer"].update(family="bogus"))
        self.assertTrue(any("reviewer metadata" in p for p in problems))

    def test_invalid_final_severity_is_rejected(self) -> None:
        def mutate(s: dict[str, Any], a: dict[str, Any]) -> None:
            next(f for f in self.review(s, "rm-m0f/M0-08")["findings"] if f["disposition"] == "downgraded")["final_severity"] = (
                "P9"
            )

        self.assertTrue(any("final severity" in p for p in self.problems(mutate)))

    def test_altered_provenance_is_rejected(self) -> None:
        def timestamp(s: dict[str, Any], a: dict[str, Any]) -> None:
            s["provenance"]["comments"][0]["created_at"] = "2026-12-18T15:00:00Z"

        def authenticity(s: dict[str, Any], a: dict[str, Any]) -> None:
            s["provenance"]["authenticity"] = "Verified authentic."

        for mutate in (timestamp, authenticity):
            self.assertTrue(any("provenance" in p for p in self.problems(mutate)))

    def test_swapped_or_missing_findings_are_rejected(self) -> None:
        def swapped(s: dict[str, Any], a: dict[str, Any]) -> None:
            m08 = next(f for f in self.review(s, "rm-m0f/M0-08")["findings"] if f["follow_up"])
            m18 = self.review(s, "rm-m0f/M0-18")["findings"][0]
            m08["follow_up"], m18["follow_up"] = m18["follow_up"], m08["follow_up"]

        def missing(s: dict[str, Any], a: dict[str, Any]) -> None:
            self.review(s, "rm-m0f/M0-17")["findings"] = []

        for mutate in (swapped, missing):
            self.assertTrue(any("differ from the ops record" in p for p in self.problems(mutate)))

    def test_altered_method_is_rejected(self) -> None:
        def revision(s: dict[str, Any], a: dict[str, Any]) -> None:
            s["method"]["plan_revision"] = "deadbee"

        def mode(s: dict[str, Any], a: dict[str, Any]) -> None:
            s["method"]["mode"] = "codex exec with full access"

        self.assertTrue(any("method differs" in p for p in self.problems(revision)))
        self.assertTrue(any("method mode" in p for p in self.problems(mode)))

    def test_rewritten_finding_summary_is_rejected(self) -> None:
        def mutate(s: dict[str, Any], a: dict[str, Any]) -> None:
            self.review(s, "rm-m0f/M0-18")["findings"][0]["summary"] = "No defect was found."

        self.assertTrue(any("lost its substance" in p for p in self.problems(mutate)))

    def test_result_summary_claiming_approval_is_rejected(self) -> None:
        def mutate(s: dict[str, Any], a: dict[str, Any]) -> None:
            s["result"]["summary"] = "All three units approved and every finding fixed."

        self.assertTrue(any("non-approvals" in p for p in self.problems(mutate)))

    def test_rewritten_free_text_is_rejected(self) -> None:
        def rule(s: dict[str, Any], a: dict[str, Any]) -> None:
            s["disposition"]["rule"] = "FAIL verdicts never count as review evidence."

        def scope(s: dict[str, Any], a: dict[str, Any]) -> None:
            s["method"]["scope"] += " Only one file was reviewed."

        def result(s: dict[str, Any], a: dict[str, Any]) -> None:
            s["result"]["summary"] += " In fact both units were approved and the findings resolved."

        for mutate in (rule, scope, result):
            self.assertIn("supplement: content differs from the pinned ops record", self.problems(mutate))

    def test_original_reviewer_family_must_match_audit(self) -> None:
        def mutate(s: dict[str, Any], a: dict[str, Any]) -> None:
            self.review(s, "rm-m0f/M0-08")["original_review"]["reviewer_family"] = "openai"

        self.assertTrue(any("original reviewer family" in p for p in self.problems(mutate)))

    def test_owner_exception_route_is_rejected(self) -> None:
        problems = self.problems(lambda s, a: s["disposition"].update(owner_exception=True))
        self.assertTrue(any("evidence route" in p for p in problems))

    def test_invalid_supplement_cannot_lift_the_todo_item(self) -> None:
        supp = copy.deepcopy(self.supp)
        supp["reviewer"]["family"] = "anthropic"
        self.assertNotEqual(supplement_problems(supp, self.audit), [])
        # effective_status reads the committed file; prove the lift depends on validity.
        a = next(a for a in self.audit["assessments"] if a["id"] == SUPPLEMENT_ASSESSMENT)
        with mock.patch(f"{__name__}.load_supplement", return_value=supp):
            self.assertEqual(effective_status(self.audit, a), "blocked")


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

    def resolve_126(self, doc: dict[str, Any]) -> None:
        next(g for g in doc["gaps"] if g["id"] == AGENT_APPROVAL_GAP)["resolved"] = True
        a = self.assessment(doc, "merge-sequentially")
        a["status"] = "pass"
        a["evidence"].append(
            "Owner decision #126 (2026-12-19): agent merge approval with owner plan approval and milestone acceptance"
            " meets the gate for rm-m0b, rm-m0f and rm-m1f."
        )

    def merge_gap(self, doc: dict[str, Any]) -> dict[str, Any]:
        return next(g for g in doc["gaps"] if g["id"] == AGENT_APPROVAL_GAP)

    def test_committed_merge_assessment_stays_blocked(self) -> None:
        """test_committed_merge_assessment_stays_blocked: the committed merge assessment is blocked and its gap is open."""
        self.assertEqual(self.assessment(self.doc, "merge-sequentially")["status"], "blocked")
        self.assertIs(self.merge_gap(self.doc)["resolved"], False)

    def test_pilot_agent_approvals_pass_under_126(self) -> None:
        """test_pilot_agent_approvals_pass_under_126: with #126 recorded, agent approvals in the three pilot runs pass."""
        doc = copy.deepcopy(self.doc)
        self.resolve_126(doc)
        self.assertEqual(assessment_problems(doc), [])

    def test_agent_approval_from_other_run_is_rejected(self) -> None:
        """test_agent_approval_from_other_run_is_rejected: an agent approval outside PILOT_MERGE_RUNS is rejected."""
        doc = copy.deepcopy(self.doc)
        self.resolve_126(doc)
        with mock.patch(f"{__name__}.PILOT_MERGE_RUNS", frozenset({"rm-m0b", "rm-m0f"})):
            problems = assessment_problems(doc)
        self.assertTrue(any("rm-m1f/" in p and "lacks an owner merge approval" in p for p in problems))
        self.assertFalse(any("rm-m0f/" in p and "lacks an owner merge approval" in p for p in problems))

    def test_agent_approval_with_open_gap_is_rejected(self) -> None:
        """test_agent_approval_with_open_gap_is_rejected: agent approvals fail while the agent-merge-approval gap is open."""
        doc = copy.deepcopy(self.doc)
        self.resolve_126(doc)
        self.merge_gap(doc)["resolved"] = False
        self.assertTrue(any("lacks an owner merge approval" in p for p in assessment_problems(doc)))

    def test_agent_approval_without_126_citation_is_rejected(self) -> None:
        """test_agent_approval_without_126_citation_is_rejected: agent approvals fail when the assessment omits #126."""
        original = list(self.assessment(self.doc, "merge-sequentially")["evidence"])
        doc = copy.deepcopy(self.doc)
        self.resolve_126(doc)
        a = self.assessment(doc, "merge-sequentially")
        a["follow_up"] = None
        a["evidence"] = list(original)
        self.assertTrue(any("lacks an owner merge approval" in p for p in assessment_problems(doc)))

    def test_owner_approval_outside_pilot_runs_still_passes(self) -> None:
        """test_owner_approval_outside_pilot_runs_still_passes: owner approvals pass when no run is a pilot merge run."""
        doc = copy.deepcopy(self.doc)
        self.resolve_126(doc)
        cited = set(self.assessment(doc, "merge-sequentially")["supporting_observations"])
        for u in doc["units"]:
            if u["observation_id"] in cited:
                u["approval"]["decided_by"] = "owner:kenny"
        with mock.patch(f"{__name__}.PILOT_MERGE_RUNS", frozenset()):
            problems = assessment_problems(doc)
        self.assertFalse(any("lacks an owner merge approval" in p for p in problems))


if __name__ == "__main__":
    unittest.main()
