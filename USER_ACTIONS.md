# Operator Actions

This file contains only the actions that cannot or should not be completed
without the operator. Automation must perform all surrounding discovery,
validation, and verification.

## Before migration

1. Review the sanitized preflight report.
2. Choose how to preserve current uncommitted work in
   `my-research-mcp-server`. Recommended: a dedicated migration checkpoint
   branch with separate commits for specification and partial implementation.
   **Done 2026-12-17:** approved (#55); the checkpoint itself is #56.
3. Confirm the local backup destination. **Confirmed 2026-09-24:**
   `/Users/bkh223/AgentPlatformBackups`, outside Git and protected with
   owner-only permissions.
4. Confirm that Agent-Engineers remains read-only until the pilot succeeds.

## OpenClaw upgrade

1. Approve the pinned upgrade to OpenClaw `2026.8.1` after the dry-run report.
2. Respond to any macOS security, service, or keychain prompts.
3. Confirm that critical historical sessions and scheduled jobs are visible
   after upgrade.
4. Approve or reject the later move from `2026.8.1` to the selected current
   stable release after its release-channel review. **Approved and completed
   2026-09-24:** OpenClaw `2026.9.6`.

## ECC choices

1. Choose Claude installation scope:
   - `user` — recommended when ECC should apply across your repositories;
   - `project` — committed for one repository;
   - `local` — private to one repository.
2. Choose the Claude ECC hook profile after reviewing exactly what it runs.
3. Approve Claude and Codex plugin trust prompts.
4. Do not install ECC through a second method after native installation.
5. **Decided 2026-09-24:** archive the 14 per-skill manual Skillfish ECC copies
   that duplicate native ECC 2.2.2 in `~/.claude/skills` and `~/.codex/skills`;
   keep `claude-api`, which native ECC does not provide. Archived to
   `/Users/bkh223/AgentPlatformBackups/skillfish-ecc-per-skill-20260924T115032Z`.

**Approved and installed 2026-09-24:** Claude `user` scope with the `standard`
hook profile, the native Codex plugin, and Kimi managed project files in
`openclaw-ecc-orchestrator/.kimi-code` (profile `core`; hooks skipped because
the Kimi adapter does not support them). Evidence:
`inventories/ecc-2.2.2-verification.json`. The standard Claude hook profile may
modify source files, manage processes, send transcript-derived text to an
external LLM, probe MCP services, enforce operation policy, and persist
governance/cost records. Kimi was retired (#59, #60): `.kimi-code` was moved to
the backup root on 2026-12-19, and revoking its key is Kenny's pending action
under Provider retention decisions item 3.

## Credentials

Enter credentials only through the designated secret manager or local protected
prompt. Never paste them into a model conversation, task file, Git issue, or
handoff.

Required decisions/actions:

1. Done 2026-10-18: Kimi/Moonshot key stored in the macOS Keychain and the
   account recharged; Kimi certified on `kimi-k2.7-code`.
2. Approve the OpenClaw credential scopes for each provider.
3. Decided 2026-10-18: OpenRouter is parked (no approved models, no data
   policy, key removed from the Keychain). Reopen only with pinned models and a
   written data policy.
4. After migration, rotate all provider credentials formerly stored in
   Agent-Engineers `.env`.
5. Revoke credentials for retired integrations.
6. Done: Claude Code usage restored on 2026-09-24 by signing in with the Max
   subscription (subscription sign-in). Claude certified on 2026-09-25 (expires
   2026-10-02), all 7 checks pass; evidence
   `inventories/runner-certification-2026-09-25.json`. No action left.
7. Done 2026-10-18: `GEMINI_API_KEY`, `GROQ_API_KEY` (free tier) and
   `MOONSHOT_API_KEY` were stored in the macOS login Keychain and loaded only
   into the orchestrator command by `bin/with-keychain-secrets`. Phase 3 gate
   met; evidence `inventories/runner-certification-2026-10-18.json`. Since
   Kimi's retirement (#60) the wrapper no longer loads `MOONSHOT_API_KEY`
   (of these three it loads `GEMINI_API_KEY` and `GROQ_API_KEY`); the
   `MOONSHOT_API_KEY` Keychain item remains until Kenny revokes it (Provider
   retention decisions item 3).
8. Certifications expire after 7 days; the weekly launchd job reruns them
   (Claude Code 2.1.281 or newer must be first on PATH). To run by hand:
   `PYTHONPATH=src bin/with-keychain-secrets python3 -m openclaw_ecc_orchestrator.runners.certify --runners claude,codex,gemini,groq --out <dir>`
   Since #60 `bin/with-keychain-secrets` no longer loads `MOONSHOT_API_KEY`.
9. Three Claude Code installs exist: `~/.local/bin/claude` (2.1.112, first on
   PATH), the nvm copy (2.1.281, certified) and a broken `/usr/local/bin/claude`
   (native binary missing). Keep one, current, first on PATH.
10. Clear the audit findings that block #66 (evidence
    `inventories/openclaw-agent-roster-2026-12-18.json`): move
    `gateway.auth.password` and the `anthropic:manual` auth-profile key to
    SecretRefs; for the two skills flagged critical by
    `openclaw security audit --deep`, suppress `security-and-hardening` (a
    prose false positive) and review, pin or remove `gpt-image-2` (it sends its
    API key to an endpoint an environment variable can override).

## Multiplayer policy

1. List the trusted human operators.
2. Assign OpenClaw roles and ownership rights.
3. Decide who may approve:
   - secret access;
   - dependency installation;
   - network access;
   - destructive filesystem operations;
   - database migrations;
   - force pushes;
   - pull-request merges;
   - deployments.

   **Decided 2026-12-17** (owner decision relayed on issue #64): the owner
   alone may approve secret access, network access, destructive filesystem
   operations, database migrations, force pushes and deployments.
   The bot may approve two things: merging low-risk pull requests whose CI is
   green, and dependency installation. Every other approval, including any
   pull-request merge that is not low risk with green CI, needs the owner.
4. Decide whether remote access is required. If yes, choose an approved
   Tailscale/TLS topology; do not expose the Gateway directly to the public
   internet.
5. Done 2026-12-17: approved the conductor and specialist agent roster as
   recommended (#62), with each agent's spending limit set to last month's
   actual spend plus 100 percent, reviewed after a month. #66 and #67
   implement it.

## Provider retention decisions

1. Retain Claude and Codex as primary coding harnesses.
2. Retain Gemini and Groq as economical workers.
3. Done 2026-12-17: retire Kimi, without the benchmark (#59). Applied
   2026-12-19 (#60): removed from routing, author and reviewer sets,
   certification and credential loading (https://github.com/kennylhilljr/openclaw-ecc-orchestrator/pull/91); `.kimi-code` archived to the
   backup root; recertification without Kimi met the gate. **Pending, Kenny
   only:** revoke `MOONSHOT_API_KEY` at Moonshot and delete its Keychain item.
   The orchestrator only stopped loading it; the key itself is still valid and
   no bot touches it.
4. Approve OpenRouter only as a pinned-model fallback/reviewer with an explicit
   data policy.
5. Confirm retirement of Windsurf and Pi.
6. Confirm that direct OpenAI API coding is disabled unless an API-only use case
   is documented.
7. OpenRouter: parked by operator decision 2026-10-18 (mostly Claude and Codex
   in use; Gemini, Groq and Kimi cover economical work; Kimi was retired
   2026-12-17). The adapter remains,
   gated off by policy (`policy_not_approved`).
8. Codex: the ChatGPT plan hit its usage limit during certification
   (2026-09-24, reset within minutes). Decide whether the plan's limits suit
   routine coding volume before Phase 6.

## TEAM-DELIVERY v8

1. Review `docs/TEAM-DELIVERY-v8.md` and its run-guide template.
2. Done: the owner approved TEAM-DELIVERY v8 on 2026-10-29, against
   `docs/TEAM-DELIVERY-v8.md` blob `f25f665b1e4d` and the run-guide template blob
   `d41f4c443065` at commit `a09a637`.

## Pilot and retirement

1. Approve the initial three-unit research MCP pilot.
2. Review the pilot's cost, quality, escalation, and intervention report.
3. Approve wider rollout or require corrections.
4. Approve Agent-Engineers service shutdown only after the pilot passes.
5. Approve archival retention and the future deletion date. Done 2026-12-17
   (#82): keep the archived Agent-Engineers repository and the local backup
   read-only for 12 months and never delete them automatically; after 12
   months the operator decides.

## Normal ongoing operation

You should not need to select cheap models. Automatic routing is the default.
Intervene only when:

- a task requests a capability or cost above policy;
- all allowed runners fail;
- a high-risk operation needs approval;
- a merge conflict requires product judgment;
- a provider requires new credentials or terms acceptance;
- the system proposes enabling a beta or experimental feature.

Decided 2026-12-17: remote/cloud workers (#94) and experimental Swarm (#96)
stay off. Revisit them together only after the DAG reliability target holds
for two consecutive milestones, starting with one repository.
