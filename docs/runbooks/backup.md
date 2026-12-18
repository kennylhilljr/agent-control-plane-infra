# Backup runbook

Create a verified checkpoint of the OpenClaw state directory (default `~/.openclaw`) before any change to live OpenClaw state: an upgrade, a configuration migration, a credential move or a rollback. This follows the backup and restore procedure in [`MIGRATION_SPEC.md`](../../MIGRATION_SPEC.md) section 10 (Phase 0) and the checkpoint contents in section 14.

Restoring a checkpoint is covered in [`restore.md`](restore.md), and upgrades in [`upgrade.md`](upgrade.md).

## Prerequisites

- Python 3.11.4 or newer (`python3 --version`), and this repository checked out. Run `sh scripts/check.sh` once on a new machine or after pulling, so you know the backup code passes its tests.
- A backup root outside this repository and outside `~/.openclaw`, on a local, access-controlled volume that is not synchronized (not iCloud Drive, Dropbox, OneDrive or Google Drive). The examples use `~/AgentPlatformBackups`.
- For a backup that is synchronized or leaves the host: [age](https://age-encryption.org) (`brew install age`) and a recipient public key. Keep the matching private identity off the backup volume, and record where it is kept: without it the checkpoint cannot be restored.
- Enough free space for one compressed copy of the state directory, plus the same again for the restore check (it extracts inside the checkpoint, or under `TMPDIR` with `--encrypt-to`).
- A terminal on the Gateway host. Nothing here needs a secret pasted anywhere; the backup never prints file contents.

```bash
mkdir -p ~/AgentPlatformBackups
chmod 700 ~/AgentPlatformBackups
```

## 1. Record the pre-backup state

These are read-only. Keep the output beside your change notes (not in Git unless it is redacted the way `inventories/` is) so you can compare after the change:

```bash
openclaw --version
openclaw gateway status --deep
openclaw status
openclaw agents list
openclaw sessions
openclaw cron list --all
openclaw devices list
openclaw plugins list
openclaw doctor --lint
```

Optionally refresh the sanitized repository inventory into a file that is not tracked:

```bash
./bin/agent-platform inventory --output ~/AgentPlatformBackups/inventory-before.json --json
```

Without `--output`, `inventory` overwrites the tracked `inventories/latest.json`. Only do that when you mean to commit new evidence.

## 2. Dry run

```bash
./bin/agent-platform backup \
  --source ~/.openclaw \
  --backup-dir ~/AgentPlatformBackups \
  --dry-run \
  --json
```

With `--encrypt-to`, add the same recipients you will use for the real run, so the dry run also checks the age setup and the staging folder:

```bash
./bin/agent-platform backup \
  --source ~/.openclaw \
  --backup-dir ~/AgentPlatformBackups \
  --encrypt-to age1... \
  --dry-run \
  --json
```

Expect `"ok": true` and `"changed": false`. The dry run writes nothing. It still refuses a backup root that overlaps the source, grants group or other access, looks synchronized, or is not confirmed to be on a local file system (unless the run is encrypted or `--allow-unencrypted` is given). Fix what it reports before going on; the troubleshooting section of the [README](../../README.md#troubleshooting) covers the common errors.

## 3. Quiesce the Gateway

Section 10 asks for SQLite and JSON state to be quiescent while it is copied. Stop the Gateway service:

```bash
openclaw gateway stop
openclaw gateway status
```

`status` should report the service as stopped. If a foreground `openclaw gateway run` is in use instead of the service, stop it with Ctrl-C. The backup also refuses to finish when a file changes while it is being archived (`SourceChangedDuringBackup`), so a writer that is still running makes the run fail instead of producing a torn checkpoint.

## 4. Create the checkpoint

Unencrypted, for a local non-synchronized volume:

```bash
./bin/agent-platform backup \
  --source ~/.openclaw \
  --backup-dir ~/AgentPlatformBackups \
  --json
```

Encrypted (required when the destination is synchronized or leaves the host; repeat `--encrypt-to` for more recipients):

```bash
./bin/agent-platform backup \
  --source ~/.openclaw \
  --backup-dir ~/AgentPlatformBackups \
  --encrypt-to age1... \
  --json
```

Write down `rollback_checkpoint` from the envelope: that folder (`~/AgentPlatformBackups/openclaw-<UTC timestamp>`) is the checkpoint you will restore from.

## 5. Restart the Gateway

```bash
openclaw gateway start
openclaw gateway status --deep
openclaw doctor --lint
```

Compare with step 1: the same version, a running Gateway, no new critical finding.

## 6. Checks

- The envelope says `"ok": true`, the `file-enumeration`, `symlinks-recorded-not-followed` and `disposable-restore` checks say `"status": "passed"` (`age-encryption` says `passed` with `--encrypt-to` and `skipped` without it), and `warnings` holds only the expected notes: live logs and `tmp/` are excluded, and an unencrypted archive is not encrypted.
- The checkpoint holds `manifest.json`, the archive and its `.sha256` file, all mode `0600`, in a `0700` folder:

  ```bash
  CHECKPOINT=~/AgentPlatformBackups/openclaw-<UTC timestamp>
  ls -l "$CHECKPOINT"
  cd "$CHECKPOINT" && shasum -a 256 -c openclaw-state.tar.gz.sha256
  ```

  For an encrypted checkpoint the files are `openclaw-state.tar.gz.age` and `openclaw-state.tar.gz.age.sha256`.

- The backup command has already restored the archive once into a disposable folder and compared every file checksum. Section 10 also asks for a restore into a separate state directory with an isolated Gateway; do that with [`restore.md`](restore.md) before you rely on the checkpoint for a risky change.

## 7. Record the checkpoint

Section 14 asks each phase checkpoint to record its versions, a sanitized configuration snapshot, the backup location and checksum, the completed checks, the restore command and the expected post-restore state. For a migration phase, put these in the phase's evidence file under `inventories/` (see `inventories/openclaw-2026.9.6-validation.json` for the shape) with `~/...` paths only, then run:

```bash
python3 scripts/check_inventories.py
```

## Rollback

A backup does not change OpenClaw state, so there is nothing to roll back other than the Gateway stop:

- If the backup fails, restart the Gateway (`openclaw gateway start`) and read the one-line error. The failure envelope's `changed` flag and `warnings` say whether the run left a new checkpoint folder behind. Such a folder is incomplete; you may delete that one folder by hand after checking that its timestamp matches this run.
- The tool never deletes the source or older checkpoints, and you should not delete either as part of this runbook. Retention is a separate, deliberate step.

## Related

- OpenClaw's own archive format, `openclaw backup create --verify`, is used by `openclaw update` and described in the [OpenClaw backup docs](https://docs.openclaw.ai/cli/backup). The upgrade runbook takes both kinds of backup.
- README: [Preview and create a rollback checkpoint](../../README.md#preview-and-create-a-rollback-checkpoint) and [Encrypt the checkpoint](../../README.md#encrypt-the-checkpoint) describe every flag and the manifest format.
