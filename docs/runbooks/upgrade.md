# OpenClaw upgrade runbook

Upgrade OpenClaw to a chosen version with a checkpoint taken first, verify it against the Phase 1 gate in [`MIGRATION_SPEC.md`](../../MIGRATION_SPEC.md) section 10, record the evidence, and roll back if it fails (section 14). The same steps produced the recorded upgrades `2026.2.3-1` → `2026.8.1` (`inventories/openclaw-2026.8.1-validation.json`) and `2026.8.1` → `2026.9.6` (`inventories/openclaw-2026.9.6-validation.json`), with `inventories/openclaw-upgrade-preflight.json` as the first preflight.

Installing a new version changes live state and needs the operator's approval for the target version (in `TODO.md` this is an **APPROVAL** item). Everything before step 4 is read-only or writes only a backup.

## Prerequisites

- An approved target version. Pick it from the official release notes (`https://docs.openclaw.ai/releases/<version>`), check its runtime requirements (Node version), and do not follow a beta tag without an explicit decision (section 10, Phase 1).
- The [backup runbook](backup.md) prerequisites: a `0700` backup root such as `~/AgentPlatformBackups`, and `age` with a recipient if the backup leaves the host.
- A terminal on the Gateway host, as the account that owns the Gateway service.
- The previous known-good version written down (from `openclaw --version`), so you can roll back to it.

## 1. Preflight (read-only)

Record the current state. These are the numbers the post-upgrade checks are compared with:

```bash
openclaw --version
openclaw status
openclaw gateway status --deep
openclaw doctor --lint
openclaw security audit
openclaw agents list
openclaw sessions
openclaw cron list --all
openclaw devices list
openclaw plugins list
type -a openclaw node
```

Check that the CLI and the Gateway service run the same installation: `openclaw status --json` reports the service's package root under `gatewayService.layout` and the CLI's under `update.root`. If they differ, align them before upgrading (OpenClaw's rollback-and-recovery docs cover this).

Write down the session count, scheduled-job count, paired-device count, plugin and enabled-plugin counts, plugin errors, and every security warning title. Note findings that already exist (such as a session whose transcript is already missing) so they are not later mistaken for upgrade damage. For a migration phase, save these in a preflight file shaped like `inventories/openclaw-upgrade-preflight.json`, with `~/...` paths only.

## 2. Dry run

```bash
openclaw update --tag <target-version> --dry-run
```

It reports what the update would do without installing, writing config or restarting. Resolve every named preflight check it reports. A refusal over service-manager ownership means running the update as the owning account, not forcing it.

## 3. Back up

Take both kinds of backup. The `agent-platform` checkpoint is the rollback point this repository verifies; the OpenClaw-native archive is the format OpenClaw's own restore and update recovery use.

```bash
./bin/agent-platform backup --source ~/.openclaw --backup-dir ~/AgentPlatformBackups --dry-run --json
openclaw gateway stop
./bin/agent-platform backup --source ~/.openclaw --backup-dir ~/AgentPlatformBackups --json
openclaw gateway start
openclaw backup create --output ~/AgentPlatformBackups --verify
```

Follow [`backup.md`](backup.md) for the details, including `--encrypt-to`. Record both archive paths. Before an upgrade that a migration gate depends on, also rehearse a restore of the checkpoint with [`restore.md`](restore.md) part A; the recorded upgrades restored the native archive into a fresh staging folder (344 entries for `2026.8.1`, 353 for `2026.9.6`).

## 4. Upgrade (approval required)

```bash
openclaw update --tag <target-version>
```

`openclaw update` validates the target, installs it, migrates configuration, restarts the Gateway and verifies it. If the new package fails verification it can roll back on its own to the previous package when the state schema allows; read its output and `openclaw update status` either way. Do not approve OS prompts or destructive recovery on autopilot (section 10).

## 5. Checks (the Phase 1 gate)

Each must hold before the upgrade counts as done:

```bash
openclaw --version                 # the target version
openclaw gateway status --deep     # running, reachable, serving the target version, no fatal errors
openclaw doctor                    # exits 0, no critical finding
openclaw doctor --lint             # compare findings with the preflight
openclaw security audit            # critical 0; warnings match the preflight or are explained
openclaw update status             # no pending repair
```

Then compare with step 1:

- `openclaw sessions`, `openclaw cron list --all`, `openclaw devices list` and `openclaw plugins list` show the same session, job, paired-device and plugin counts (plugins may grow when the release bundles new ones; plugin errors must stay at 0);
- the Control UI loads from its configured trusted endpoint (`openclaw dashboard` opens it; the recorded upgrades checked for HTTP 200);
- a disposable session accepts a prompt, persists and reopens;
- a disposable scheduled job runs once and records success, then is removed;
- the configuration and state migrations that the release notes and the `openclaw update` output list were applied, and `openclaw doctor --lint` reports no new migration finding compared with the preflight.

## 6. Record the evidence

Write `inventories/openclaw-<version>-validation.json` in the shape of the existing two files: version and build, runtime, configuration and migration results, Gateway status, state counts, security summary, backup paths (`~/...` only), rollback rehearsal result and an overall `result`. `scripts/check_inventories.py` also validates it against `schemas/evidence.schema.json`, which needs a `schema_version` string and a date member such as `validated_on`. Then:

```bash
python3 scripts/check_inventories.py
sh scripts/check.sh
```

Update the Phase 1 lines in `TODO.md` and open a PR.

## Rollback

Roll back when a step 5 check fails and cannot be fixed forward with a non-destructive repair (`openclaw doctor --fix` only applies the repairs it lists; review them first).

1. Package only, when the state was not migrated to a newer schema: reinstall the previous version and recheck.

   ```bash
   openclaw update --tag <previous-version> --dry-run
   openclaw update --tag <previous-version>
   openclaw gateway status --deep
   openclaw doctor
   ```

   A package downgrade does not undo configuration or database migrations (OpenClaw's rollback and recovery docs). If `update` refuses the downgrade, or the previous version fails `openclaw doctor` on the migrated state, go to 2.

2. Package and state: stop the Gateway first, so the previous version is not started on the migrated state, then install it without the updater's restart. `--no-restart` skips only the updater's restart; per the `--no-restart` entry in the OpenClaw `update` docs, a package Gateway that is still running restarts itself when it detects the replaced installation, which is why it is stopped first. Then restore the pre-upgrade checkpoint and promote it with [`restore.md`](restore.md) (part A, then part B with approval). That runbook moves the upgraded state aside instead of deleting it:

   ```bash
   openclaw gateway stop
   openclaw update --tag <previous-version> --no-restart
   openclaw gateway status      # still stopped
   ```

   Section 14: the newer state stays on disk until the restored state passes doctor.

3. Re-run step 5 against the previous version's numbers, record the failed attempt and the rollback in the issue, and leave the `TODO.md` item open.

If you are stuck at any point, `openclaw triage` on the Gateway host collects diagnostics and suggests the next step. See also the OpenClaw docs on [updating](https://docs.openclaw.ai/cli/update) and [rollback and recovery](https://docs.openclaw.ai/install/updating/rollback-and-recovery).
