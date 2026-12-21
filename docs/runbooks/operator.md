# Operator runbook

Day-to-day operation of the agent platform: OpenClaw (Gateway, Control UI,
agents), the ECC orchestrator (`openclaw-ecc-orchestrator`) and the GitHub
repositories the bots work in. Incidents are in [`incident.md`](incident.md).

This repository is public: this runbook names roles, never people, handles or
contact details. The people who hold each role are recorded in issue #63.

Commands below run on the Gateway host. `bin/ecc`, `bin/ecc-decide`,
`bin/recertify-weekly` and `bin/with-keychain-secrets` are in the
`openclaw-ecc-orchestrator` checkout;
`<config>` is the repository's `.orchestration/ecc.json`. Every orchestrator
subcommand that changes state accepts `--dry-run`; use it first.

## Roles

| Role | Who | May do |
| --- | --- | --- |
| owner | the platform owner (#63) | everything below, and every approval reserved to the owner |
| operator | trusted humans listed in #63 | observe runs, assign and reassign work, stop a run (interrupt `ecc drive` or `dispatch`), run the read-only checks in this runbook, raise approval requests; decides nothing reserved to the owner |
| viewer | humans listed in #63 | observe sessions and run status only |
| bot | the GitHub App and the issue-worker bots | the two approvals in the next table, plus work that needs no approval |

Until #63 names a second human operator, the owner is the only human role
holder. OpenClaw ownership is coordination, not a security boundary
(`MIGRATION_SPEC.md` section 6, invariant 9): separate agents keep separate
credentials. Where `AGENTS.md`, `MIGRATION_SPEC.md` or `USER_ACTIONS.md`
reserve a decision to "the operator", this runbook gives it to the owner
role.

## Approvals by role

Decided by the owner on 2026-12-17 (#64):

| Approval | Who approves |
| --- | --- |
| secret access (reading, adding, rotating or revoking a credential) | owner |
| network access | owner |
| destructive filesystem operations (deleting data, restoring over live state, `cleanup` that archives unique work) | owner |
| database migrations | owner |
| force pushes | owner |
| deployments, including OpenClaw upgrades and rollbacks | owner |
| merging a low-risk pull request whose CI is green | bot (or owner) |
| dependency installation | bot (or owner) |
| any other merge, and anything not listed | owner |

Restarting the Gateway and stopping an OpenClaw agent fall under the last
row (owner). Stopping an orchestrator run is containment, not an approval:
any operator may do it (see Roles).

"Low risk" follows each repository's `AGENTS.md`. In this repository that is
a documentation-only change or a low-risk change covered by passing tests;
changes to `MIGRATION_SPEC.md`, the safety invariants or anything in
`USER_ACTIONS.md` wait for the owner.

Orchestrator merge-queue merges follow this same table (owner decision of
2026-12-19, #126). In a repository whose `team.json` sets
`merge_approval: agents`, agents may approve only a low-risk merge whose CI
is green. Every other merge needs an owner approval. Where the per-repository
setting in `docs/specs/TEAM-DELIVERY-v7.md` would allow more, this table
takes precedence. For the Phase 6 pilot merge gate, agent merge approval
counts only with the owner's plan approval and milestone acceptance; the
agent approvals of the pilot merges in rm-m0b, rm-m0f and rm-m1f count,
whatever their risk; the low-risk/green-CI limit applies to later merges.

How to decide an orchestrator approval:

```bash
bin/ecc-decide list               # pending requests: run, unit, head, plan, expiry
bin/ecc-decide approve <request>  # asks to confirm
bin/ecc-decide reject <request>
```

`bin/ecc-decide` records the decision through the OpenClaw Gateway, so
OpenClaw attests who decided (`decided_by`). The standing inbox processor
(launchd agent `local.openclaw-ecc-orchestrator.inbox-processor`) applies
decisions made in the Control UI. Each approval is single use and bound to
one run, unit, plan hash and verified head; a replayed or mismatched decision
is refused and audited.

## Daily checks

Read-only; any operator may run them. Stop and open the matching incident
when a check fails.

1. Gateway up: `openclaw gateway status` and `openclaw health` exit 0.
2. Channels and sessions: `openclaw status` shows the expected channels
   connected.
3. Configuration: `openclaw doctor --lint` reports no critical finding.
   Do not run `openclaw doctor --fix` without the owner.
4. Security: `openclaw security audit` reports no critical finding.
5. Runs: `bin/ecc status --config <config>` lists each run's units, pending
   approvals and `required_user_actions`. A unit in `needs_user` or
   `failed`, or a run with no progress since yesterday, goes to "Stuck run".
6. Inbox processor: `bin/ecc doctor --config <config>` reports the
   `inbox_processor` lock held (the processor is running).
7. Approvals: `bin/ecc-decide list`. Decide or reject; do not let requests
   expire unnoticed.
8. GitHub: open issues with the owner-decision label named in `TODO.md` are
   owner decisions; open issues labelled `bot:blocked` and red `check` runs
   on `main` need triage.
9. Cost: compare the day's provider spend with each agent's spending limit
   (Phase 5 roster: last month's actual spend plus 100 percent). Spend above
   the limit is "Runaway cost".

## Weekly recertification

Runner certifications last 7 days. The launchd agent
`local.openclaw-ecc-orchestrator.recertify` runs `bin/recertify-weekly`
every Sunday at 09:00 local time. It certifies the coding runners (Claude,
Codex) and the economical API runners, refreshes the live model catalogs and
writes the summary to `.orchestration/runtime/cert-latest.json` in the
orchestrator checkout. Provider keys come from the macOS Keychain through
`bin/with-keychain-secrets`, only for the certification command.

On Monday the owner or an operator:

1. Reads the notification or `cert-latest.json`: "ECC recertification
   passed" means every runner certified; "gate met" with a "Not certified"
   list means routing continues without the listed runners; "failed" means
   the gate is not met and dispatch must wait.
2. For a failed runner, runs `bin/recertify-weekly check` (no model calls, no
   keys read) to separate setup problems from provider problems.
3. Records a provider that stays uncertified for a second week as an issue.
   Retiring or adding a provider is an owner decision (`USER_ACTIONS.md`,
   Provider retention decisions).

To recertify by hand, run `bin/recertify-weekly` from the orchestrator
checkout; it exits 0 when the gate is met and 1 otherwise.

## Where alerts arrive

| Source | Arrives at | Who acts |
| --- | --- | --- |
| weekly recertification outcome | macOS notification on the Gateway host, plus `cert-latest.json` | owner or operator |
| pending orchestrator approvals | ECC tab in the OpenClaw Control UI, `bin/ecc-decide list` | role in "Approvals by role" |
| run attention (`needs_user`, `long_running`, `hung` cancellations, `unit.health`) | ECC tab, `bin/ecc status`, `bin/ecc events tail` | operator triages, owner decides |
| owner decisions from bots | GitHub issues with the owner-decision label named in `TODO.md` (notifications from the repository) | owner |
| failed checks and secret scans | the `check` status on the pull request or `main` | bot fixes; owner for what `AGENTS.md` reserves to the operator (the owner role) |
| Gateway and channel problems | `openclaw status`, `openclaw logs`, a Control UI that stops connecting | operator triages, owner restarts |

No alert goes to email, chat or phone outside these surfaces. Adding one is a
network access decision for the owner.
