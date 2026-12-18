# Incident runbook

What to do when something goes wrong on the agent platform. Each incident
lists how it is detected, the first action, who approves the fix and how to
roll back. Roles and approval rights are defined in
[`operator.md`](operator.md) (decided in #63 and #64); this file names roles,
never people or contact details.

General rules for every incident:

- Contain first, diagnose second, fix third. Prefer the reversible step.
- Never paste a secret into a chat, issue, pull request, log or handoff
  (`USER_ACTIONS.md`, Credentials). Refer to a credential by its name only.
- Use `--dry-run` or a preflight before any change, and keep the newer state
  until the restored state passes doctor (`MIGRATION_SPEC.md` section 14).
- Record the incident in a GitHub issue: what happened, the first action, the
  fix and the rollback used. No secret values, home paths or personal details.

## Leaked secret

A credential value appeared where it must not: a commit, pull request,
issue, log, transcript, inventory or model prompt.

- **Detection:** the gitleaks stage of `scripts/check.sh` (the `check`
  status on a pull request or `main`); `python3 scripts/check_inventories.py`
  flagging a credential-shaped value; GitHub secret scanning; a provider's
  own leak notice; a person spotting it.
- **First action:** the owner revokes or rotates the credential at the
  provider, recommended before cleaning up the copy, because a published
  value may already be cached. Then stores the replacement only in the macOS
  Keychain (loaded through `bin/with-keychain-secrets`) or the OpenClaw
  secret store, never in a file in Git. Anyone who finds a leak tells the
  owner by naming the credential and the location, not the value.
  `MIGRATION_SPEC.md` section 14 says credentials are not revoked until
  replacement runners pass live certification, for migration-phase
  revocation; for a leak the owner decides the order, and revoking before
  recertifying is the recommended choice.
- **Who approves:** owner (secret access). Removing the value from Git
  history needs a force push, which is also owner only; a revoked credential
  makes the old copy useless, so history rewriting is optional.
- **Rollback:** none for the credential: a revoked key stays revoked. Service
  is restored by loading the replacement; rerun `bin/recertify-weekly` so
  every runner is certified on the new key. If a pull request carried the
  value, close it without merging and delete its branch.

## Runaway cost

Provider spend is rising faster than expected: a looping run, a runner
retrying, or a model routed above its tier.

- **Detection:** provider usage pages or billing alerts; daily check 9 in
  `operator.md` (spend above an agent's limit); `bin/ecc status` budget use
  per unit; `ecc drive` stopping at `--max-cost-usd` or `--max-hours`; many
  retries or escalations in `bin/ecc events tail --config <config>`.
- **First action:** stop the spending process without deleting anything.
  Interrupt the `ecc drive` (or `dispatch`) process that is running; its run
  state is durable and the same command continues it later. If the spend
  comes from an OpenClaw agent rather than a run, tell the owner, who stops
  that agent's work in OpenClaw. Then find the unit or agent with
  `bin/ecc status --config <config> --run-id <run>`.
- **Who approves:** any operator may stop a run; the owner stops an agent.
  Raising a budget, a spending limit or a unit's tier, or changing routing,
  is an owner decision.
- **Rollback:** resume the stopped work with the same `ecc drive` command
  (or `bin/ecc resume --config <config> --run-id <run> --unit <unit>` for one
  unit in `needs_user` or `failed`) once the cause is fixed. Lower budgets
  stay in place until the owner raises them.

## Gateway down

The OpenClaw Gateway is not running or not answering: the Control UI does
not connect, channels go quiet, approvals stop arriving.

- **Detection:** `openclaw gateway status` or `openclaw health` fails; daily
  checks 1 and 2 in `operator.md`; `bin/ecc-decide list` cannot reach the
  Gateway; the Control UI stops connecting.
- **First action:** read before changing anything: `openclaw gateway status`,
  `openclaw logs`, `openclaw doctor --lint`. Look for a configuration error,
  a port already in use, an expired credential or a failed upgrade. Then
  the owner restarts the service once with `openclaw gateway restart` and
  checks `openclaw health` again.
- **Who approves:** any operator may run the read-only checks. The owner
  approves the restart, any configuration change, `openclaw doctor --fix`,
  and any upgrade, downgrade or checkpoint restore (deployment and
  destructive operations).
- **Rollback:** a bad configuration change is reverted to the previous
  value. A failed upgrade or damaged state is restored from the latest
  verified checkpoint with the backup, restore and upgrade runbooks (#90),
  keeping the newer state until the restored Gateway passes doctor:
  `openclaw doctor` and `openclaw gateway status` exit zero and a disposable
  session can be created and reopened.

## Bad merge

A merged pull request broke `main`: `check` fails, behavior regressed, or a
change landed that needed the owner.

- **Detection:** the `check` status on `main` turns red; a later pull request
  fails on code it did not touch; a review bot or a person reports a
  regression; a change that `AGENTS.md` reserves to the owner merged
  without the owner.
- **First action:** open a revert pull request for the squash commit
  (`git revert <sha>` on a new branch). Do not force-push `main` and do not
  push to `main` directly. Pause further merges to the affected repository
  until the revert lands.
- **Who approves:** the revert is a merge. When it is low risk and its CI is
  green the bot may merge it; otherwise the owner. A force push or history
  rewrite is owner only.
- **Rollback:** revert the revert (or reopen the original change as a new
  pull request with the fix) once the cause is understood and the tests that
  would have caught it are added.

## Stuck run

An orchestrator run or unit stops making progress: a unit sits in
`needs_user`, `failed` or `reviewing`, an approval waits, or a worker hangs.

- **Detection:** `bin/ecc status --config <config>` (unit state, attempts,
  last runner health, pending approvals, `required_user_actions`);
  `long_running` attention and `unit.health` events in `bin/ecc events tail
  --config <config> --run-id <run>`; a unit cancelled with reason `hung`
  (5 flat health checks); `ecc drive` stopping because no step makes
  progress or a unit needs the owner.
- **First action:** read the unit's state, last failure and
  `required_user_actions`. If it waits on an approval, decide it
  (`bin/ecc-decide list`). If it failed or needs a person, fix the stated
  cause, then `bin/ecc resume --config <config> --run-id <run> --unit <unit>
  --dry-run` and run it again without `--dry-run`; the worktree, attempt
  history and last failure are kept.
- **Who approves:** an operator may triage and resume (assigning work). The
  approval a unit waits on follows "Approvals by role" in `operator.md`.
  Granting a unit more attempts (`--extra-attempts`) is an owner decision.
  Removing a unit's worktree with `cleanup` when it would archive unique
  work is a destructive operation: owner only.
- **Rollback:** a resumed unit that fails again returns to `failed` with its
  history; nothing is lost. Never delete a worktree by hand: `cleanup`
  refuses to remove unique uncommitted work (`MIGRATION_SPEC.md` section 6,
  invariant 8).
