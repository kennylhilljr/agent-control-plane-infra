# Definition of done: verification

This page checks each condition in `MIGRATION_SPEC.md` section 16 against its
evidence and against the live system. It is the deliverable of issue #97.

**Result on 2026-12-18: the migration is not done.** 4 of 15 conditions are
met, 3 are partly met, and 8 are not met (row 5 rechecked on 2026-12-19). The table names the open issue that
blocks each unmet condition. Issue #97 stays open until every row reads met;
rerun this check and update this page when a blocking issue closes.

Status values: **met** (evidence exists and still holds today), **partly**
(some of the condition holds, the rest has an open issue), **not met** (the
work has not been done or cannot be shown).

| # | Condition (section 16) | Status | Evidence checked on 2026-12-18 (row 5 on 2026-12-19) | Blocking issues |
|---|---|---|---|---|
| 1 | OpenClaw runs a verified OpenClaw 2.0+ release with tested rollback | partly | The Gateway reports `OpenClaw 2026.11.3`. Its validation (`inventories/openclaw-2026.11.3-validation.json`, 2026-12-18) records result `fail`: the native rollback rehearsal passed (1747 entries restored to a fresh staging directory), but the CLI and service layouts differ, `openclaw doctor --lint` exits 1, security audit warnings grew from 1 to 6, and some step 5 checks were not run. The last passing validation is for `2026.9.6` (`inventories/openclaw-2026.9.6-validation.json`). | #117 |
| 2 | ECC is installed exactly once in each selected native harness | partly | `inventories/ecc-2.2.2-verification.json`: Codex has one enabled `ecc@ecc` 2.2.2; Kimi was retired (#59). Today `claude plugin list` shows `ecc@ecc` 2.2.2 enabled at both `user` and `project` scope, which contradicts the Phase 2 record in `TODO.md` (one install, `user` scope) and needs a check that it is one install and not two. | #118 |
| 3 | Claude and Codex pass coding-runner certification | met | The weekly launchd recertification (`local.openclaw-ecc-orchestrator.recertify`) passed on 2026-12-13: Claude (Claude Code 2.1.322, `claude-haiku-5-5`) and Codex certified, all checks pass, valid until 2026-12-20. The host's recertification log shows earlier runs failed on 2026-11-01, 2026-11-15, 2026-11-22 and 2026-12-06 and passed the following week, so the gate holds week to week but is not stable. Codex's review role is now exercised: the 2026-12-19 run (`inventories/runner-certification-2026-12-19.json`, orchestrator `bee4298`) certified Codex (codex-cli 0.169.1, `gpt-6-luna`) with all 8 checks passing, including the planted-defect `review` check (#61). | none |
| 4 | At least Gemini and Groq pass economical-worker certification | met | The same 2026-12-13 run certified Gemini and Groq as economical workers (`gate_met: true`). Groq's review role passed the planted-defect `review` check on 2026-12-18 and 2026-12-19 within the free tier's 8K tokens per minute (`inventories/runner-certification-2026-12-18.json`, `inventories/runner-certification-2026-12-19.json`, #61). | none |
| 5 | Kimi is either certified with a documented role or formally retired | met | Retirement decided 2026-12-17 (#59) and applied 2026-12-19 (#60): the orchestrator rejects `kimi` in routing, author and reviewer sets and certification, and no longer loads `MOONSHOT_API_KEY` (openclaw-ecc-orchestrator#91, `bee4298`); `.kimi-code` was moved to the backup root (#101); the first recertification without Kimi met the gate with `claude,codex,gemini,groq` (`inventories/runner-certification-2026-12-19.json`, #102). Revoking `MOONSHOT_API_KEY` at the provider is an operator action in `USER_ACTIONS.md` and does not block this condition. | none |
| 6 | The orchestrator resumes runs after restart and after changing conductors | met | `openclaw-ecc-orchestrator` `tests/test_resume_integration.py` covers restart and conductor change (Phase 4 in `TODO.md`); the live OpenClaw round trip passed 2026-10-18 (`bin/roundtrip-smoke`). | none |
| 7 | Every implementation unit uses an isolated branch/worktree | partly | The orchestrator's `worktrees/` module creates and owns one worktree per unit (Phase 4). The pilot check that real units ran in isolated, non-overlapping worktrees has not run. | #70 |
| 8 | Cost-aware routing and evidence-based escalation occur automatically | not met | Implemented and unit-tested in the orchestrator (Phase 4). Not yet shown on real work: the pilot has not run, and per-agent spending limits are recorded but not enforced, with fallback chains configured but untested (`inventories/openclaw-agent-limits-2026-12-19.json`, #67; row text updated 2026-12-21). | openclaw-ecc-orchestrator#92, #70, #71 |
| 9 | Independent review and repository gates block unsafe merges | not met | This repository: `scripts/check.sh` runs in CI and both `check` jobs are required on `main` (#89). Dry-run no-mutation and adversarial tests run in the unit test stage (#87). The formatter (#83), dependency-vulnerability (#84) and coverage gates (#86, 80 percent diff coverage and non-decreasing full-suite coverage) run in `scripts/check.sh`. Pilot reviews have not run. | #70 |
| 10 | Multiplayer ownership and approvals are visible and auditable | not met | Approvals go through the broker and the OpenClaw plugin, but `decided_by` records the shared owner profile. Operator identities, approval rights and the audit and access checks are open. | #63, #64, #66, #68, #69 |
| 11 | The research MCP pilot succeeds | not met | Research MCP v2 M0 plan imported (Phase 6); the pilot has not been dispatched and no report exists. | #56, #70, #71, #72 |
| 12 | Agent-Engineers is archived and disabled | not met | `gh repo view` shows the repository is not archived. The dependency report, archive and disable steps are open. Retention is decided (#82). | #74, #75, #76, #77, #78, #81 |
| 13 | Migrated credentials are rotated | not met | Rotation and the revocation check are open; the Agent-Engineers secret-scan triage is blocked. | #57, #79, #80 |
| 14 | All infrastructure and runtime code lives in the two new repositories | not met | `agent-control-plane-infra` and `openclaw-ecc-orchestrator` hold the new code, but Agent-Engineers is still active and the dependency report that would show nothing else is needed has not been produced. | #74, #81 |
| 15 | All TODOs are complete or moved to a post-migration backlog | not met | `TODO.md` still has open items in phases 0, 3, 4, 5, 6, 7 and 8, and they block conditions 1 to 14, so they cannot honestly move to the Backlog. Swarm and remote/cloud workers were decided off (#96, #94) and moved to the Backlog. | every open item in `TODO.md` phases 0 and 3 to 8, including all issues above |

## How the live checks were made

- OpenClaw version: `openclaw --version` on the Gateway host.
- Runner certification: the `summary.json` of the latest weekly
  recertification run in the orchestrator's runtime state folder, and the
  recertification log written by the launchd agent.
- ECC: `claude plugin list`.
- Agent-Engineers: `gh repo view kennylhilljr/Agent-Engineers --json isArchived`.
- Issue status: `gh issue view` for every issue in the table.

No inventory or backup was run against the real machine for this check, and
no evidence file was added. Row 1 was updated on 2026-12-18 from the #117
validation evidence, which ops collected on the Gateway host. Rows 3 and 4 were
updated on 2026-12-19 from the committed #61 review certification evidence.
