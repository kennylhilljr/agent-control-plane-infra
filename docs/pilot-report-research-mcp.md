# Research MCP v2 pilot report (M0 and M1)

Issue #71, written 2026-12-18. The numbers are in
[`inventories/pilot-report-research-mcp-2026-12-18.json`](../inventories/pilot-report-research-mcp-2026-12-18.json).
This page reports them against the `MIGRATION_SPEC.md` section 13 metrics and targets.

## Scope and source

- **M0 is complete.** All 23 units merged. M0 took 11 runs from
  2026-10-19 to 2026-10-24. Runs `rmcp-m0` to `rmcp-m0f` targeted the
  `my-research-mcp` repository. The pilot then moved to a fresh `research-mcp`
  repository (runs `rm-m0a` to `rm-m0f`), where the 4 units that `rmcp-m0f`
  had merged were done again. The final records come from `rm-m0b` (M0-01 to M0-05)
  and `rm-m0f` (M0-06 to M0-23).
- **M1 is incomplete.** It took 6 runs, ending with `rm-m1f`. That run has
  made no progress since 2026-10-28: 5 of 31 units are merged, 9 wait on the
  operator (`needs_user`), M1-15 is ready for another attempt and 16 have not
  started. M1-14 is counted as merged
  from the merge-queue record, because its run state still reads `queued_for_merge`.
  The gate evidence from #70 is in
  [`inventories/pilot-gate-research-mcp-2026-12-18.json`](../inventories/pilot-gate-research-mcp-2026-12-18.json).
- Source: the orchestrator run records for every research-mcp run, read once
  and aggregated. Other inputs: the merge approval records, a listing of the
  worktree directories, and a gitleaks scan of both repositories' full history.
  The evidence file keeps only counts, unit ids, tiers, models, risk labels,
  reasons and durations. It does not restate the per-unit export from #106,
  which is in
  [`inventories/pilot-runs-research-mcp-2026-12-19.json`](../inventories/pilot-runs-research-mcp-2026-12-19.json).
- Targets are assessed on M0, the completed milestone. M1 values are listed for
  reference.
- "Not recorded" means the run records have no field for the value. It does not
  mean zero.
- Attempts are counted from each unit's escalation attempt records. The per-unit
  `attempts` counter is higher (121 for M0, 40 for M1) because it also counts
  dispatches that left no attempt record, for example interrupted processes and
  `runner_needs_user`, `shared_git_state_changed` or budget stops.

## Section 13 metrics

| Metric | M0 (complete) | M1 (incomplete) |
| --- | --- | --- |
| Units | 23 planned, 23 started, 23 merged | 31 planned, 15 started, 5 merged |
| Attempts by tier/provider/model | tier 0 claude/haiku 3; tier 1 claude/sonnet 8, claude/opus 3, codex/gpt-6-astra 14; tier 2 claude/opus 74 (102 total) | tier 1 claude/sonnet 27; tier 2 claude/opus 12 (39 total) |
| Merged units by final tier/model | tier 0 haiku 1; tier 1 sonnet 6; tier 2 opus 16 | tier 1 sonnet 2; tier 2 opus 3 |
| First-attempt success | 10 of 23 (43.5%) | 1 of 31 (3.2%) |
| Final success | 23 of 23 (100%) | 5 of 31 (16.1%) |
| Escalations | 5 units moved up a tier; 15 `escalation_stopped` handoffs to the operator | 0 tier moves; 18 `escalation_stopped` handoffs |
| Failed-attempt reasons | PR reviewer changes 40, verification failed 14, security reviewer changes 8, handoff invalid 5, runner exit 1: 3, architect changes 2, out of scope 2, handoff missing 1 | handoff invalid 30, PR reviewer changes 2, architect changes 1, security reviewer changes 1 |
| Review rejection rate | 51 of 78 review rounds (65.4%): PR reviewer 29, verification 13, security 7, architect 2 | 3 of 8 (37.5%) |
| Test failures | 14 attempts failed verification (13 caught during review) | 0 |
| Retries / timeouts / cancellations | 79 retries / 0 / 0 | 24 retries / 0 / 0 |
| Median queue duration (ready to assigned) | 0.5 s (121 samples) | 838.4 s (40 samples) |
| Median execution duration (running to next state) | 157.9 s (121 samples) | 319.0 s (40 samples) |
| Elapsed time | 2026-10-19 08:14 to 2026-10-24 18:01 UTC, about 5.4 days across 11 runs | 2026-10-27 23:44 to 2026-10-28 11:36 UTC, then stalled |
| Tokens | not recorded: usage is null on all 141 attempts | not recorded (same) |
| Author cost | not recorded (defect #6): `cost_usd` is 0.0 on all 102 attempts | $85.47 reported across 39 attempts |
| Reviewer cost | $28.65 reported across 30 reviews | $11.81 reported across 11 reviews |
| Worker health / rate limits | runner exit 1: 3, runner missing: 1, process gone: 1; rate limits not recorded (no field) | none recorded |
| Worktree leaks / merge conflicts | 25 M0 worktrees still on disk after merge or supersede, 0 removed / 0 conflicts | 15 worktrees for the run in progress / 0 conflicts |
| Human interventions (unplanned) | 10 replacement runs, 6 plan revisions, 25 operator resumes of `needs_user` units, 7 commits to `main` outside the merge queue (`rm-m0b` 1, `rm-m0f` 6, from the #70 evidence); unit-branch edits not recorded | 5 replacement runs, 5 plan revisions, 0 resumes, 0 commits outside the queue; 9 units still waiting on the operator |
| Approval gates (counted separately) | 27 merge approvals (4 in `my-research-mcp`), all decided by the agent review team, 0 by a human | 5, all by the agent review team |
| Share completed at Tier 0 | 1 of 23 (4.3%) | 0 of 31 |

Plan revisions are the number of distinct plan hashes across a milestone's runs,
minus one. `needs_user` handoffs in M0 came from `escalation_stopped` 15,
`runner_needs_user` 13, `budget_exhausted` 6, `shared_git_state_changed` 4 and
`runner_missing` 1. The orchestrator healed 10 of them itself (`retry:heal_*`).

## Targets

| Target | M0 value | Status |
| --- | --- | --- |
| At least 50% of routine bounded units complete at Tier 0 | 1 of 11 low- or medium-risk units (9.1%) | missed |
| At least 80% of all units complete without escalation | 10 of 23 (43.5%) | missed |
| Fewer than 10% use Tier 2 | 16 of 23 (69.6%) | missed |
| No high-risk unit completes solely at Tier 0 | 0 units (M1: 0) | met |
| No merge bypasses required verification | 0 of 28 merged units (23 in M0, 5 in M1) reached the merge queue without passing gates and an approved review. The 7 operator commits made directly to `main` during M0 (correction 5) went around the queue, but they changed only `AGENTS.md`, `README.md`, `LICENSE` and a header image, with no source or test changes, so they are counted as interventions, not unit merges. Review independence is a separate gap (#125) | met |
| Zero committed secrets | 0 real secrets. gitleaks flags 6 test fixtures in `research-mcp` and nothing in `my-research-mcp`. Each flagged value was inspected and is a placeholder pattern (sequential digits or letters, `k-test-`, `s3cr3t`). That includes the `gcp-api-key` and `github-pat` rule hits in `tests/unit/platform/test_redact.py` | met |
| Zero lost unique work during cleanup | 0, but untested: no worktree cleanup ran, so all 25 M0 worktrees are still on disk (see correction 8) | met |

The run records have no "routine" label, so routine bounded units are taken as the low- and
medium-risk units. With low risk alone the result is 1 of 2 units. That sample
is too small to count as meeting the target.

## Platform corrections

Blocking means the correction is needed before the wider rollout in #72. Backlog
means it can follow the rollout.

1. **Blocking: M1 is stalled.** `rm-m1f` has not moved since 2026-10-28, and
   9 units wait on the operator. Its state is also stale: M1-14 merged in the queue
   but still reads `queued_for_merge`. Finish or cancel the run before approving
   the rollout.
2. **Blocking: handoff validation fails at tier 1.** 30 of the 34 failed M1
   attempts were `handoff_invalid` from claude/sonnet. Fix the tier 1 handoff
   contract or the validator before more tier 1 routing.
3. **Blocking: restarts from orchestrator defects.** M0 needed 10 replacement runs and
   M1 needed 5. The first five M0 runs each failed on M0-01 (`runner_exit_1`,
   `handoff_missing`, `handoff_invalid`). This is the restart criterion in #95.
4. **Blocking: escalation and Tier 2 targets missed.** Only 43.5% of units finished without
   escalation, and 69.6% used Tier 2. Routing sends every high-risk unit (12 of 23) to
   Tier 2, and PR-reviewer rejections drive the repair loops. Review the
   classifier thresholds and the review rubric before the rollout.
5. **Blocking: reviews and merge approvals (#125, #126).** `rm-m0f` and
   `rm-m1f` used Claude-only reviews of Claude-authored code. Agents decided every merge
   approval, and `main` took 7 commits outside the queue during M0. #70 found these,
   and #125 and #126 track them.
6. **Backlog: token usage is not captured.** `usage` is null on every attempt.
7. **Backlog: author cost was 0.0 in M0 (defect #6).** M1 attempts report
   non-zero cost. Confirm the fix with a test in the orchestrator.
8. **Backlog: worktree cleanup.** 25 M0 worktrees are still on disk after merge or
   supersede. Add cleanup that checks for unique work first.
9. **Backlog: rate limits and worker health are not recorded.** No field exists
   for them in the run records.
10. **Backlog: operator edits to unit branches are not recorded.** Log them so
   human interventions can be counted in full.
11. **Backlog: gitleaks allowlist in research-mcp.** Allowlist the 6 placeholder
    test fixtures so real findings stand out.
12. **Backlog: queue time grew in M1.** The median rose from 0.5 s to 838 s. Check
    for dispatch concurrency or lease contention.
