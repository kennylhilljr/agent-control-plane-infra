# Migration TODO Ledger

Legend:

- `[ ]` not started
- `[~]` in progress
- `[x]` verified complete
- `[!]` blocked; record the blocker immediately below the item
- **AUTO** fully automatable
- **APPROVAL** automated after an operator confirmation
- **MANUAL** requires operator action

Open items in phases 0-8 link their GitHub issues; the roadmap tracker is
#98. Issues labelled `bot:needs-kenny` are operator decisions or actions.

## Phase 0 — Preserve and inventory

- [x] **AUTO** Create sanitized host, runner, provider, plugin, and model inventory.
- [x] **AUTO** Capture OpenClaw agents, bindings, jobs, plugins, devices, and version.
- [x] **AUTO** Capture ECC installation state for Claude, Codex, and Kimi.
- [x] **AUTO** Capture Git state for Agent-Engineers and pilot repositories.
- [x] **APPROVAL** Checkpoint partial `my-research-mcp-server` modernization work. Issues #55, #56, #100.
  2026-12-18: pushed, unmerged branch `migration/checkpoint-2026-10-19` (`16b70f0`):
  `52fa968` README rewrite, then `16b70f0` `docs/assets/*.svg` (architecture, banner,
  workflow); `.harnesskit/` left out. Every blob hash matched the local file before
  cleanup; the local checkout is now `main...origin/main` with only untracked
  `.harnesskit/`. Evidence in #56.
- [x] **AUTO** Back up OpenClaw configuration, state databases, and job definitions.
  Verified checkpoint: `/Users/bkh223/AgentPlatformBackups/openclaw-20260924T052012.596577Z`.
- [x] **AUTO** Validate backup checksums and disposable restore.
- [x] **AUTO** Refuse destinations overlapping the source, exclude tmp/, and detect mid-backup source changes.
  Issue #25: the error tells the operator to stop the Gateway and retry.
- [x] **AUTO** Restore-check inside the checkpoint, write a `.sha256` file, and record file size and mode in the manifest.
  Issue #26: manifest `schema_version` is `1.1`; nothing is written under the system temp directory.
- [x] **AUTO** Encrypt checkpoints with age on request and refuse unencrypted backups into synchronized folders.
  Issue #39: `--encrypt-to`, `--allow-unencrypted`; manifest `schema_version` is `1.2`.
- [x] **AUTO** Refuse unencrypted backups to network or unidentified mounts.
  Issue #44: the destination must match a local mount point by device; `--allow-unencrypted` overrides.
- [x] **AUTO** Check committed inventory evidence for leaks and over-redaction.
  `python3 scripts/check_inventories.py` (run by `scripts/check.sh`) passes on
  every committed `inventories/**/*.json`; `redact` now covers private keys,
  passphrases, cookies, bearer values and plural/camelCase secret names while
  keeping secret counts and token usage. Does not resolve the Agent-Engineers
  credential triage below.
- [!] **AUTO** Scan reports and repositories for committed secrets. Issue #57.
  Triaged in `inventories/agent-engineers-secret-triage-2026-12.json`: the
  three new/current repositories pass; Agent-Engineers has 23 working-tree and
  26 history occurrences, 21 unique findings. Six (documentation curl examples
  and a public Supabase demo JWT) are verified placeholders. Fifteen stay
  `possibly_live` and need Kenny's rotation in Phase 7 issue #79: `api_token`
  (finding-0021, an Atlassian token in the public Git history of
  `slack-jira-bridge/config.yaml`, rotate first), the ignored `.env` keys
  `ANTHROPIC_API_KEY`, `ARCADE_API_KEY`, `ASSISTANTS_API_KEY`,
  `GEMINI_API_KEY`, `GROQ_API_KEY`, `JIRA_API_TOKEN`, `JIRA_OAUTH_CLIENT_ID`,
  `JIRA_OAUTH_CLIENT_SECRET`, `LINEAR_API_KEY`, `OPENAI_API_KEY`,
  `OPENROUTER_API_KEY`, `SLACK_BOT_TOKEN`, `ALEXA_CLIENT_SECRET` (HomeSentinel
  `.env`) and the untracked HomeSentinel TLS private key (finding-0020). The
  separate nested repositories under `generations/` were scanned in the working
  tree only, not their own histories.

## Phase 1 — OpenClaw 2.0 upgrade

- [x] **AUTO** Run current-version doctor and upgrade preflight.
  Report: `inventories/openclaw-upgrade-preflight.json`; gateway reachable,
  zero critical security findings, one pre-existing missing transcript.
- [x] **APPROVAL** Upgrade from `2026.2.3-1` to pinned `2026.8.1`.
- [x] **AUTO** Validate configuration migrations and Gateway startup.
- [x] **AUTO** Verify Control UI, sessions, devices, jobs, and plugins.
  Validation: `inventories/openclaw-2026.8.1-validation.json`.
- [x] **AUTO** Execute and verify rollback rehearsal.
  Native archive restored to a fresh staging directory: 344 entries, 232 files.
- [x] **APPROVAL** Select later stable version after release-channel review.
  Selected `2026.9.6` after reviewing the official release notes and runtime requirements.
- [x] **AUTO** Upgrade to selected current stable and repeat verification.
  Validation: `inventories/openclaw-2026.9.6-validation.json`; native rollback
  rehearsal restored 353 entries successfully.
  2026-12-18: the Gateway now runs `2026.11.3`; its validation is recorded in
  the two `2026.11.3` items below. Issue #117.
- [!] **APPROVAL** Accept `2026.11.3`, which was installed outside `openclaw update`. Issue #117.
  No approval or release-channel review is recorded. The last updater run
  (2026-11-05) went from `2026.9.6` to `2026.11.1`; `2026.11.3` runs from the
  npx cache. Acceptance after the fact waits on a passing validation (next item).
- [!] **AUTO** Validate `2026.11.3` and rehearse native rollback. Issue #117.
  Validation: `inventories/openclaw-2026.11.3-validation.json`, result `fail`.
  The native rollback rehearsal passed: the archive restored to a fresh staging
  directory with 1747 entries and 1318 files. Blocked on the failing checks: the
  CLI and service layouts differ (service on npx-cache `2026.11.3`, login shell
  on nvm `2026.11.1`); `openclaw doctor --lint` exits 1 (8 warnings, unfinished
  codex plugin migration, 3 plugins with version drift); security audit
  warnings grew from 1 to 6 with Node 24.16.0 below the security patch level;
  the disposable session, disposable job, fresh agent-platform checkpoint and
  preflight checks were not run.

## Phase 2 — ECC installation

- [x] **MANUAL** Choose Claude ECC scope and hook profile.
  Chosen 2026-09-24: `user` scope, `standard` hook profile.
- [x] **APPROVAL** Install ECC once in Claude Code.
  2026-09-24: native `ecc@ecc` 2.2.2, user scope, enabled; the only installed
  Claude plugin. 2026-12-18 re-check (issue #118,
  `inventories/ecc-2.2.2-verification-2026-12-18.json`): `claude plugin list`
  shows `ecc@ecc` 2.2.2 at both `project` scope (projectPath `~`, the original
  2026-09-24 install) and `user` scope (the 2026-10-24 reinstall), sharing one
  install path, one commit and one `enabledPlugins` entry.
- [x] **AUTO** Verify Claude plugin inventory and ECC doctor.
  Evidence (2026-09-24): `inventories/ecc-2.2.2-verification.json`. Plugin list and
  `claude plugin validate` pass; ECC doctor finds no install-state because it
  does not cover native plugins, so no doctor pass is claimed.
- [x] **APPROVAL** Install ECC once in Codex.
  Native `ecc@ecc` 2.2.2 from the `ecc` marketplace, installed and enabled.
- [x] **AUTO** Verify Codex plugin inventory and ECC audit.
  Plugin list shows exactly one enabled `ecc@ecc` 2.2.2. Codex has no plugin
  audit command and ECC doctor does not cover native plugins; no audit pass claimed.
- [x] **MANUAL** Add Kimi credential to approved secret storage.
  Done 2026-10-18 under Phase 3 ("Configure Kimi credential"): stored in the
  macOS Keychain and loaded only through `bin/with-keychain-secrets`.
- [x] **APPROVAL** Install ECC project surface for Kimi if retained.
  `openclaw-ecc-orchestrator/.kimi-code`, `ecc-universal` 2.2.1, profile `core`;
  hooks skipped by the adapter. ECC doctor for the kimi target: 1 ok, 0 issues.
- [x] **AUTO** Verify no duplicate/manual/legacy ECC installations.
  Native installs are unique and both legacy Skillfish `everything-claude-code`
  directories were archived to
  `/Users/bkh223/AgentPlatformBackups/skillfish-ecc-legacy-20260924T072733Z`.
  Operator approved 2026-09-24: 14 per-skill manual Skillfish ECC copies that
  duplicate native ECC 2.2.2 were archived from each of `~/.claude/skills` and
  `~/.codex/skills` to
  `/Users/bkh223/AgentPlatformBackups/skillfish-ecc-per-skill-20260924T115032Z`
  (checksummed tarballs, MANIFEST.md with rollback). `claude-api` was kept
  because native ECC does not provide it, so it is not a duplicate.
  2026-12-18 re-check (issue #118,
  `inventories/ecc-2.2.2-verification-2026-12-18.json`): the `project` and
  `user` registrations of `ecc@ecc` 2.2.2 are one installation listed twice.
  The project is rooted at `~`, so its settings file is the user settings
  file. Kept as is, no removal. The ops report infers ECC loads once (plugins
  are keyed by id); the runtime load count was not observed.

## Phase 3 — Runner certification

**Gate met 2026-10-18:** Claude and Codex (coding) plus Gemini, Groq and Kimi (economical) certified in one run, `inventories/runner-certification-2026-10-18.json`. Certifications expire after 7 days (next: 2026-10-25); keys come from the macOS Keychain through `bin/with-keychain-secrets`.

- [x] **AUTO** Diagnose Claude Code non-interactive hang.
  Not reproduced: after the subscription sign-in (2026-09-24) full turns complete (inference 5.5 s, repo exercise 28.8 s) with stdin closed and `--permission-prompts none`; unit runners are now guarded by health monitoring instead of a wall clock kill; evidence `inventories/runner-certification-2026-09-25.json`.
- [x] **AUTO** Certify Claude read/edit/test/commit/cancel workflow.
  Certified 2026-09-25 (expires 2026-10-02): Claude Code 2.1.281, `haiku` (claude-haiku-4-5), all 7 checks pass; the cancel check is now event triggered (probe prompt in `stream-json` mode, which needs `--verbose`; group cancelled on the first stream event and proven gone). Codex recertified the same way (expires 2026-10-02). Recertified 2026-10-18 (expires 2026-10-25) with Claude Code 2.1.281 first on PATH; a stale `~/.local/bin/claude` 2.1.112 failed with an unknown option until then, and the adapter now enforces a 2.1.281 minimum.
- [x] **AUTO** Repair global Codex CLI or install stable wrapper.
  Installed official `@openai/codex@alpha` (`0.158.0-alpha.7`) in the default
  Node 24 prefix; ChatGPT login and native plugin discovery verified.
- [x] **AUTO** Certify Codex read/edit/test/commit/review/cancel workflow. Issue #61.
  Certified 2026-09-24 (expires 2026-10-01): codex-cli 0.158.0-alpha.7, `gpt-6-luna` from the live catalog, all 7 checks pass incl. failing-unittest fix, commit and process-group cancel; the review role is not yet exercised. Recertified 2026-09-25 (expires 2026-10-02) with the event triggered cancel check (`inventories/runner-certification-2026-09-25.json`). Recertified 2026-10-18 (expires 2026-10-25), `inventories/runner-certification-2026-10-18.json`. Review check added 2026-12-18 (openclaw-ecc-orchestrator#87); the live run that day could not exercise it because the Codex account hit its usage limit (resets 2026-12-21), `inventories/runner-certification-2026-12-18.json`. The earlier seven-check runs did not include review. Review role certified 2026-12-19 (expires 2026-12-26T05:09:44Z): codex-cli 0.169.1, `gpt-6-luna`, all 8 checks pass including `review`, which named the planted `discount.py` defect, on orchestrator `bee4298f7437391f023f99224a6131656d7abc62` (the weekly recertification run, https://github.com/kennylhilljr/agent-control-plane-infra/issues/60#issuecomment-7861363732), `inventories/runner-certification-2026-12-19.json`. The post-reset rerun is no longer needed.
- [x] **AUTO** Certify Gemini API worker; decide whether CLI auth adds value.
  Certified 2026-10-18 on `gemini-3.5-flash-lite` (live catalog, 46 models), `inventories/runner-certification-2026-10-18.json`. Needed a log inspection fix: Gemini's opaque `thoughtSignature` no longer counts as a leaked secret. CLI auth not pursued; the API worker is sufficient.
- [x] **AUTO** Replace retired Groq model with dynamic discovery.
  2026-10-18: live selection picked `openai/gpt-oss-20b` from 11 listed models by pattern (patterns updated; the old `instant`/8b models are gone). Groq's edge required a named User-Agent (HTTP 403, error 1010, before the fix).
- [x] **AUTO** Certify Groq low-cost task and review roles. Issue #61.
  Low-cost task certified 2026-10-18 on `openai/gpt-oss-20b` (free tier; probe budget raised to 512 tokens for this reasoning model), `inventories/runner-certification-2026-10-18.json`. Review role certified 2026-12-18 (expires 2026-12-25) with the planted-defect `review` check (openclaw-ecc-orchestrator#87): `openai/gpt-oss-20b` named the defect within the free tier's 8K tokens per minute (277 input, 410 output tokens), `inventories/runner-certification-2026-12-18.json`.
- [x] **AUTO** Certify OpenRouter approved fallback models and data policy.
  Resolved by operator decision 2026-10-18: OpenRouter is parked, not certified. The adapter stays in the code, gated off by policy (`policy_not_approved`); the key was removed from the Keychain. Reopen by approving pinned models and a data policy.
- [x] **MANUAL** Configure Kimi credential.
  Stored in the macOS Keychain 2026-10-18 (account recharged by the operator). Certified on `kimi-k2.7-code`; the probe sends no temperature (`kimi-k3` accepts only 1).
- [x] **AUTO** Benchmark Kimi against Gemini on long-context tasks. Issue #58.
  2026-12-17: not run and no longer needed; Kimi was retired without a benchmark (#59), so #58 closed as not planned. Marked complete because nothing remains to do.
- [x] **APPROVAL** Retain or retire Kimi based on benchmark. Issues #59, #60.
  2026-12-17: decided, retire Kimi without waiting for the benchmark (https://github.com/kennylhilljr/agent-control-plane-infra/issues/59#issuecomment-7825985082).
  Applied 2026-12-19 (#60): the orchestrator rejects `kimi` in routing, author and reviewer sets, certification and
  probes, and `bin/with-keychain-secrets` no longer loads `MOONSHOT_API_KEY` (https://github.com/kennylhilljr/openclaw-ecc-orchestrator/pull/91, `bee4298`, closes
  openclaw-ecc-orchestrator#84); `.kimi-code` was moved, not deleted, to the backup root (https://github.com/kennylhilljr/agent-control-plane-infra/issues/60#issuecomment-7861361704, #101); the first
  recertification without Kimi met the gate on claude, codex, gemini and groq (https://github.com/kennylhilljr/agent-control-plane-infra/issues/60#issuecomment-7861363732, #102,
  `inventories/runner-certification-2026-12-19.json`). Kenny still revokes the key (USER_ACTIONS.md).
- [x] **AUTO** Remove Windsurf and Pi from all active inventories and routes.
  Runtime registry, adapters, catalog and certified-record filter reject both in any case; this repo has no routes and its inventory runner list excludes them (Agent-Engineers is legacy, not edited).
- [x] **AUTO** Disable routine direct OpenAI API coding route.
  Runtime rejects `openai`, `openai-api`, `openai_api`, `openai-api-coding` everywhere; this repo has no routes, `openai` appears only as a credential presence field for rotation.

## Phase 4 — Orchestrator runtime

Runtime lives in `openclaw-ecc-orchestrator` (Python 3.11+, standard library
only, uncommitted as of 2026-09-24). Suite: 527 unittest tests, run on this
Mac and in a Linux sandbox. An independent review found 2 critical, 4 high,
4 medium, and 4 low issues; all were fixed with regression tests before sync.

- [x] **AUTO** Define and test task, handoff, routing, status, and budget schemas.
  `schemas.py` (authoritative) plus 8 JSON Schema files in `schemas/`.
- [x] **AUTO** Implement DAG validation and durable run state.
  `runs/`: atomic snapshot, flock, append-only JSONL log, lease renewal.
- [x] **AUTO** Implement worktree creation, ownership, and safe cleanup.
  `worktrees/`: refuses unique work unless bundled; shared git state guard.
- [~] **AUTO** Implement native runner adapters.
  Probe adapters exist for Claude, Codex, Gemini, Groq, OpenRouter (Kimi's was removed when it was retired, #60);
  live invocation flags are unconfirmed until Phase 3 certification runs.
- [~] **AUTO** Implement dynamic model discovery and readiness probes.
  Implemented and tested with fakes; no live catalog refresh has run yet.
- [x] **AUTO** Implement cost-aware task classification.
- [x] **AUTO** Implement evidence-based escalation and circuit breakers.
- [x] **AUTO** Implement process streaming, timeout, and cancellation.
  Minimal env allowlist, process-group kill, single redaction engine.
  2026-09-25: health monitoring replaced wall clock kills for runners and gates
  (checks every 120 s of group CPU, output, stream events, worktree and process
  set; cancel only after 5 flat checks, reason `hung`); `budget.minutes` is
  advisory (`long_running` attention); `unit.completed` and `unit.health` events.
- [x] **AUTO** Implement quality gates and structured verification results.
  Allowlist-first command policy; shell wrappers refused.
- [x] **AUTO** Implement independent reviewer assignment.
- [x] **AUTO** Implement conflict prediction and merge queue.
  Approvals via broker only, bound to plan hash and verified head SHA.
- [~] **AUTO** Implement OpenClaw progress, approval, and attention events.
  JSONL event contract and decision inbox done (`docs/openclaw-events.md`).
  Operator CLI done (`docs/cli.md`). OpenClaw plugin built in
  `openclaw-ecc-orchestrator/integrations/openclaw-plugin/` (plain JS, no
  dependencies): 28 unit tests, a Python contract test, and an isolated
  gateway end-to-end approval all pass. Installed in the production gateway
  2026-10-18 after an operator-approved backup
  (`~/AgentPlatformBackups/openclaw-20261018T194641.749713Z`; the backup tool
  now records symlinks without following them). `openclaw plugins inspect`
  shows it loaded with `/ecc`, `/ecc-decide`, both gateway methods, the panel
  route and the tail service; only warning is the expected unverified origin
  (`plugins.allow` intentionally unset). Rollback: unset
  `plugins.entries.ecc-orchestrator`, then `plugins.load.paths`.
  Standing inbox processor done 2026-10-18 (`approvals process-inbox
  --watch`, launchd agent `local.openclaw-ecc-orchestrator.inbox-processor`,
  running), so OpenClaw approvals apply without a CLI command.
  Open: the runtime needs a standing inbox processor so plugin decisions
  apply without running `approvals approve`; `decided_by` records the shared
  owner profile until per-person OpenClaw sign-in exists (Phase 5).
- [x] **AUTO** Test restart/resume and conductor handoff.
  `tests/test_resume_integration.py` covers success, failure, cancellation,
  reassignment, conflict, budget exhaustion, restart, and conductor change.
- [x] **AUTO** Verify the OpenClaw round trip end to end.
  2026-10-18 (orchestrator `6d1ecde`): `tests/test_roundtrip_openclaw.py`
  runs the CLI, the plugin engine and the standing inbox processor as
  separate processes (approve to merge, reject, queued decision, refusals,
  forged decision, plugin restart, secret hygiene). Live on the Mac,
  `bin/roundtrip-smoke` passed: run in the live event log, pending in the ECC
  tab, approved through `ecc-orchestrator.decide` (`decided_by`
  `gateway-owner`), applied by the launchd processor, merged into a throwaway
  repository. `/ecc-decide` in the Control UI chat is refused (no sender
  identity in OpenClaw 2026.9.6); `bin/ecc-decide` is the operator path.
  The live run found and fixed a redaction false positive on time-stamped
  branch names.

### TEAM-DELIVERY v8 documentation (issues #4, #5, and #6)

- [x] **AUTO** Draft the authoritative TEAM-DELIVERY v8 guide.
  `docs/TEAM-DELIVERY-v8.md` defines the post-LLD plan readiness gate,
  deterministic lint, standalone architect check, owner approval boundary,
  Provides/Requires declarations, contract-first milestone units, composition
  ownership, active-run hygiene, milestone close, and evidence requirements.
- [x] **AUTO** Add a reusable run-guide template.
  `docs/templates/TEAM-DELIVERY-v8-run-guide.md` separates automated evidence,
  delivery-lead duties, architect review, and operator-only checks and approval.
- [x] **MANUAL** Review and approve TEAM-DELIVERY v8 as owner (approved 2026-10-29).
  The owner-approval gate for TEAM-DELIVERY v8 is satisfied for the reviewed
  revision recorded in `USER_ACTIONS.md` (guide blob `f25f665b1e4d`, run-guide
  template blob `d41f4c443065`). A later change to either file needs a new
  approval. Other `create-run` prerequisites still apply.
- [~] **AUTO** Track cross-repository adoption under issue #6.
  Issue #6 is a tracking issue. Linked runtime and application issues keep
  their own implementation, test, review, and acceptance status; none is
  marked complete by these documentation changes.

## Phase 5 — OpenClaw agents and multiplayer

- [~] **APPROVAL** Create conductor and specialist agent roster. Issue #62.
  2026-12-17: roster approved as recommended (#62), with each agent's spending
  limit set to last month's actual spend plus 100 percent, reviewed after a
  month. Implementation is #66 and #67.
- [~] **AUTO** Assign isolated state, workspaces, models, and tool scopes. Issue #66.
  2026-12-18: roster applied on the Gateway (#104); evidence in
  `inventories/openclaw-agent-roster-2026-12-18.json`. `config validate` exits 0
  and every approved role has an agent (new `reviewer` and `worker` agents on
  Gemini); the pre-existing `coder` and `researcher` agents stay outside the
  roster. Each agent's models are limited to one provider; provider
  credentials stay Gateway-level, with no per-agent credential store. Still
  open: `security audit --deep` reports two pre-existing critical skill
  code-safety findings, and `secrets audit --check` reports two pre-existing
  plaintext credentials (Gateway password, Anthropic auth profile). Both need
  operator decisions (`USER_ACTIONS.md` Credentials item 10) before this item
  can be checked.
- [~] **AUTO** Configure model fallbacks and spending limits. Issue #67.
  2026-12-19: limits and fallback chains recorded in
  `inventories/openclaw-agent-limits-2026-12-19.json` (host run #105; config
  backed up, `config validate` exits 0, no live config edit needed). OpenClaw
  2026.11.3 has no native per-agent spend cap, so numeric limits are approved
  but not enforced until openclaw-ecc-orchestrator#92. Fallbacks stay on each
  agent's own provider, so a whole-provider outage is not covered.
  2026-12-21: the disposable-Gateway fallback test (#105) was skipped and never
  ran, so fallback is **untested** and this item stays unchecked. Still open:
  that test and enforcement of the limits. Limits are reviewed on 2027-01-19.
- [ ] **MANUAL** Define human operator identities and roles. Issue #63.
- [x] **MANUAL** Assign approval rights for secrets, destructive operations, and merges. Issue #64.
  Decided 2026-12-17; recorded in `USER_ACTIONS.md` under Multiplayer policy.
- [ ] **AUTO** Verify ownership, presence, assignment, and audit events. Issue #68.
- [ ] **AUTO** Verify users cannot access unintended agents or credentials. Issue #69.
- [ ] **APPROVAL** Configure secure remote access if needed. Issue #65.

## Phase 6 — Pilot

- [x] **AUTO** Import the pilot plan.
  2026-10-18: pilot changed by the operator from `my-research-mcp-server` to
  HomeSentinel v2 milestone M0 (17 units). Plan, policy and operator config
  in `~/Documents/GitHub/homesentinel-v2/.orchestration/` (commit `c4776e1`),
  validated with the orchestrator's schemas and a `create-run` dry run;
  runbook `.orchestration/PILOT-M0.md`. Authors: Claude and Codex (API
  runners cannot author yet; see Backlog).
  2026-10-19: pilot changed back by the operator to the research MCP
  rebuild: Research MCP v2 milestone M0 (16 units), first drafted in
  `~/Documents/GitHub/my-research-mcp/.orchestration/` (plan validated
  with the orchestrator's schemas and classifier; runbook
  `.orchestration/PILOT-M0.md`). HomeSentinel v2 M0 stays ready to run next.
  2026-12-18: the pilot repository is `research-mcp`
  (`~/Documents/GitHub/research-mcp`). Its committed
  `.orchestration/plan-m0.json` (M0 plan v4, research-mcp commit `79a1416`)
  and `.orchestration/plan-m1.json` (M1 plan v6, commit `935b6ba`) are on
  `main`, and every `rm-m0*`/`rm-m1*` run's plan hash matches a committed
  revision. Evidence: `inventories/pilot-gate-research-mcp-2026-12-18.json`.
- [x] **APPROVAL** Dispatch three independent pilot work units. Issue #70.
  Run `rm-m0f` (owner-approved M0 plan v4) dispatched and merged five units
  with no dependencies among them: M0-08, M0-17, M0-18, M0-19, M0-20. They ran
  one at a time, not concurrently. Evidence: `assessments` id
  `dispatch-three-independent-units`.
- [x] **AUTO** Verify isolated worktrees and non-overlapping scope. Issue #70.
  In `rm-m0b`, `rm-m0f` and `rm-m1f` every dispatched unit had its own
  worktree and branch, no unordered units shared a scope path, and no unit
  changed a file outside its scope. Evidence: `assessments` id
  `isolated-worktrees-and-scope`.
- [x] **AUTO** Run required tests and independent reviews. Issue #70.
  Required tests passed for every merged unit, but only `rm-m0b` had
  different-family reviews. `rm-m0f` and `rm-m1f` used Claude-only persona
  reviews of Claude-authored code. Follow-up: #125.
  2026-12-18 (#125, evidence route, no owner exception): fresh conclusive
  Codex (openai) reviews of three independent `rm-m0f` units: M0-08 FAIL
  (P2 tracked in research-mcp#97), M0-17 PASS, M0-18 FAIL (test-only P2
  tracked in research-mcp#98). The FAILs are not approvals, and this record
  fixes neither finding; required tests had passed on each merged head. `rm-m1f`
  stays same-family reviewed. The audit's `tests-and-independent-reviews`
  assessment stays blocked as collected. Evidence:
  `inventories/pilot-independent-reviews-research-mcp-2026-12-18.json`.
- [!] **APPROVAL** Merge pilot units sequentially. Issue #70.
  The merge queue merged one unit at a time with linear history
  (`rm-m0b`, `rm-m0f`, `rm-m1f`), but agents decided every merge approval,
  with no owner approval record, and `main` took commits outside the queue
  during `rm-m0b` (1) and `rm-m0f` (6). Follow-up: #126.
  2026-12-19, owner decision (#126): agent merge approval, together with
  owner plan approval and milestone acceptance, meets this gate for
  low-risk merges with green CI, as #64 allows, and the decision
  counts retroactively for `rm-m0b`, `rm-m0f` and `rm-m1f`. None of the
  out-of-queue commits is a pilot unit (one `AGENTS.md` edit in `rm-m0b`;
  README, license and merge commits in `rm-m0f`). Before `[x]`, still to do:
  correct the stale `rm-m1f` M1-14 run state, then re-collect the evidence
  so `merge-sequentially` passes.
- [x] **AUTO** Publish time, cost, quality, escalation, and intervention report. Issue #71.
  2026-12-18: `docs/pilot-report-research-mcp.md`, numbers in
  `inventories/pilot-report-research-mcp-2026-12-18.json`. M0 is complete (23 of 23
  merged). M1 has stalled since 2026-10-28 (5 of 31 merged). Assessed on M0, three
  of the seven section 13 targets were missed: Tier 0 share, completion without escalation,
  and Tier 2 use. Five platform corrections are marked blocking for #72.
- [ ] **APPROVAL** Approve platform corrections and wider rollout. Issue #72.

## Phase 7 — Retire Agent-Engineers

- [x] **AUTO** Export routing, audit, budget, and useful prompt concepts. Issue #73. Result: `docs/agent-engineers-extract.md`.
- [x] **AUTO** Produce active-dependency report. Issue #74. Result:
  `inventories/agent-engineers-dependencies-2026-12-20.json` from
  `python3 scripts/scan_agent_engineers_deps.py --output <file>`: coverage complete
  (permitted gaps: root crontab needs root, GitHub Apps needs admin), 25 active and
  27 possibly active consumers. Agent-Engineers is archived with no tags; its final
  reference is `main` head `84b111e5957711f4988277f435f9f22d7c04b919`.
  Re-run after #78; absence is checked by #80.
- [x] **APPROVAL** Archive Agent-Engineers and record final head (tag waived). Issues #75, #76.
  2026-12-19: Kenny archived the repository; ops verified `isArchived=true`.
  Final `main` head: `84b111e5957711f4988277f435f9f22d7c04b919`. The planned
  `final-pre-archive` tag was never created and the repository has no tags; per
  the ops decision in #76 the frozen SHA replaces the tag, without unarchiving.
- [ ] **APPROVAL** Disable daemons, startup items, schedules, and integrations. Issues #77, #78.
- [ ] **MANUAL** Rotate migrated credentials. Issue #79.
- [~] **AUTO** Verify revoked credentials and absence of active consumers. Issue #80.
  `./bin/agent-platform retire-agent-engineers verify` reads a names-only
  manifest copied from the #79 checklist, probes each old value once (only
  401/403 counts as rejected; timeouts, 429 and 5xx are recorded as
  `unknown`), certifies each replacement with an authenticated read (plus
  fresh runner certification for runners), reruns
  `scripts/scan_agent_engineers_deps.py` and checks shell startup files for
  `Agent-Engineers`. Waiting on #78 and #79; the operator runs it on the host
  under `bin/with-keychain-secrets` and commits
  `inventories/agent-engineers-retirement-<date>.json` (#107).
- [~] **AUTO** Remove Agent-Engineers from routing and documentation. Issue #81.
  2026-12-24: in this repository, `README.md`, `AGENTS.md` and
  `HANDOFF_TO_CLAUDE.md` no longer present it as active or a work target, and
  `tests/test_agent_engineers_docs.py` checks this. The retirement command,
  scripts, evidence and read-only rule stay. Remaining: the runtime repository
  and host work.
- [x] **APPROVAL** Decide archival retention and eventual deletion date. Issue #82.
  2026-12-17: keep the archived repository and the local backup read-only for
  12 months, never delete them automatically; after 12 months the operator
  decides.

## Phase 8 — Production readiness

- [ ] **AUTO** Add CI, coverage, lint, type, security, secret, and SBOM gates. Issues #83, #84, #85, #86, #87, #88, #89.
  2026-11-12: the local check script `scripts/check.sh` (unit tests, shell
  syntax, inventory validator, gitleaks) and the opt-in pre-push hook in
  `githooks/` landed, and `AGENTS.md` names the script as the single check
  command. 2026-11-24: `scripts/check.sh` gained a coverage floor of 80
  percent, a ruff lint and a strict mypy type check (a missing tool fails
  unless `ALLOW_NO_DEV_TOOLS=1`), and `.github/dependabot.yml` covers GitHub Actions
  and pip. 2026-11-24: `.github/workflows/check.yml` runs that script on
  pushes and pull requests to `main`. 2026-12-17: a repository ruleset makes
  both `check` jobs required status checks on `main` (#89). 2026-12-18:
  `scripts/check.sh` generates a CycloneDX SBOM to the ignored
  `build/sbom.cdx.json` and checks it lists the package and its extras (#85).
  `scripts/check_inventories.py` validates committed evidence against JSON
  Schemas in `schemas/` for inventory output, backup manifests and other
  evidence (#88). 2026-12-18: dry-run no-mutation and adversarial tests under
  `tests/adversarial/` run in the unit test stage (#87). `scripts/check.sh`
  runs `ruff format --check` (#83). `scripts/check.sh` runs a pip-audit
  dependency vulnerability scan of the installed dev and test extras (#84).
  `scripts/check.sh` gained an 80 percent diff coverage gate against
  `origin/main` and a non-decreasing full-suite coverage gate against
  `coverage-baseline.json` (#86).
  2026-12-24: seeded property-based tests landed under `tests/adversarial/`,
  and the SBOM preparation and log scan script
  `scripts/prepare_sbom_artifact.py` landed. Still open (see `docs/ci.md`):
  only the owner's workflow change that uploads the SBOM as a CI artifact
  (lines in `HANDOFF_TO_CLAUDE.md`).
- [x] **AUTO** Publish operator, incident, backup, restore, and upgrade runbooks. Issues #90, #91.
  2026-12-18: all five are in `docs/runbooks/` and linked from `README.md`.
  Operator and incident (#91); backup, restore and upgrade (#90), where the
  restore runbook was rehearsed against a disposable checkpoint (results in
  the #90 pull request).
- [x] **AUTO** Schedule recurring runner doctor and model-catalog refresh.
  2026-10-18: launchd agent `local.openclaw-ecc-orchestrator.recertify` runs
  `bin/recertify-weekly` Sundays 09:00 (certification lasts 7 days; each run
  refreshes the live model catalogs) and notifies the outcome. First launchd
  run passed with the gate met. Jobs run from a git worktree at
  `~/.local/share/openclaw-ecc-orchestrator/runtime`, because macOS privacy
  protection blocks launchd jobs from `~/Documents`.
- [ ] **AUTO** Add one application repository at a time. Issue #92.
- [~] **AUTO** Verify all definition-of-done conditions. Issue #97.
  2026-12-18: checked in `docs/definition-of-done.md`: 3 of 15 conditions
  met, 4 partly, 8 not met, each with its blocking issues. Recheck as those
  issues close; remote/cloud workers and Swarm moved to the Backlog.
  2026-12-19: row 5 (Kimi) is met after #60; now 4 met, 3 partly, 8 not met.
  2026-12-24: all 15 rows rechecked against the ledger and committed evidence
  only, with no live checks (#160); now 5 met, 6 partly, 4 not met.

## Backlog (useful, not blocking)

Recorded 2026-10-18. Each item has value but none blocks the pilot;
`bin/ecc-decide` covers approvals until the first two land.

- [ ] **AUTO** ECC tab: Approve and Reject buttons that call
  `ecc-orchestrator.decide` from the logged-in Control UI (no copying ids or
  plan prefixes). Value grows with the number of approvals a pilot produces.
- [ ] **AUTO** Plugin option `uiOperatorIdentity` (opt in) so `/ecc-decide`
  typed in an authorized Control UI session records that handle instead of
  failing closed; update the isolated gateway test, which expects the refusal.
- [ ] **AUTO** ECC tab: a Runners section showing certification status,
  expiry and model per runner from the latest recertification summary.
- [ ] **AUTO** API worker so Gemini and Groq can author units: turn the
  model's output into a scoped commit in the unit worktree (today dispatch
  launches only the Claude and Codex coding CLIs).
- [x] **AUTO** Agent team delivery loop, built 2026-10-19 in openclaw-ecc-orchestrator
  (`2f41d67` repair loop and preflight, `21499c0` team review and agent
  merges, `6a65f4e` author_providers, `61377f4` catalog-refresh, `f5bc55b`
  `ecc drive`). Specified in
  `docs/specs/TEAM-DELIVERY-v2.md` (approved 2026-10-19; v2 rotates roles across all five providers), which covers the next
  two items plus repair loops, agent merge approval, QA verification,
  security, architect, designer, delivery-lead and product personas, and a
  preflight round trip. Build after owner approval.
- [ ] **AUTO** Team delivery v3 (spec revision first): delivery lead may
  re-queue a unit once past its budget; product report merged as a reviewed
  branch instead of the state dir; parallel dispatch of non-overlapping
  units; designer screenshots from a headless browser.
- [ ] **AUTO** Plan driver: dispatch ready units, run gates and request
  approvals without a CLI command per unit.
- [ ] **AUTO** OpenClaw cost routing: the five scoped agents (Sun_Bot router on
  API Haiku; coder on Codex; researcher and ops on Gemini Flash-Lite;
  architect on Opus) are live as of 2026-10-19. Groq is out of the agent set
  until a paid tier (free tier allows 8K tokens per minute; one call is 10.8K).
- [ ] **AUTO** Local runner for the ECC router once the Mac Studio arrives:
  an Ollama-backed runner with cost 0 for tier 0 and 1 units, still reviewed
  by a cloud family; also a candidate for OpenClaw heartbeats and the ops agent.
- [ ] **APPROVAL** Enable remote/cloud workers after security review. Issues #93, #94.
  Post-migration: decided off 2026-12-17 (#94); revisit together with Swarm,
  under the same conditions as the next item. The security review is in
  `docs/security/remote-workers.md` (#93); enabling any placement still needs
  operator approval.
- [ ] **APPROVAL** Enable experimental Swarm only after DAG reliability target is met. Issues #95, #96.
  Post-migration: decided off 2026-12-17 (#96); revisit only after the
  reliability target holds for two consecutive milestones, starting with one
  repository.
  DAG reliability target (proposed 2026-12-18, #95): a milestone meets it
  when at least 80% of its units complete without escalation, no merge
  bypasses required verification and no unique work is lost during cleanup
  (`MIGRATION_SPEC.md` section 13), and no run is restarted because of an
  orchestrator defect (added by #95; not in section 13). The target is met
  when two consecutive milestones meet it (#96), measured from the run logs
  of the research-mcp pilot and then the next repository (#92). Measurement in
  `inventories/dag-reliability-2026-12-18.json`: incomplete, 0 of 2 milestones
  measured, recorded before the pilot run records were exported. The
  sanitized per-unit research-mcp records (#106) are now in
  `inventories/pilot-runs-research-mcp-2026-12-19.json` for the M0 and M1
  measurement; the final assessment waits for #92.
