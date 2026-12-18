# Restore runbook

Restore an `agent-platform backup` checkpoint into a new, empty state directory, check it with an isolated Gateway, and only then, with separate approval, promote it. This follows [`MIGRATION_SPEC.md`](../../MIGRATION_SPEC.md) section 10 ("Restore copies into a new empty state directory; it never overlays a live state directory. Promotion of a restored directory requires a separate approval.") and the rollback rules in section 14.

Part A (steps 1 to 6) is a rehearsal: it reads the checkpoint, writes only to a new folder, and never touches `~/.openclaw` or the running Gateway. Run it whenever you need to show that a checkpoint is good. Part B (step 7) replaces live state and needs the operator's approval every time.

The checkpoint was made with [`backup.md`](backup.md). A rollback after an upgrade starts in [`upgrade.md`](upgrade.md#rollback).

## Prerequisites

- The checkpoint folder, for example `~/AgentPlatformBackups/openclaw-20261218T051500.000000Z`, containing `manifest.json` and either `openclaw-state.tar.gz` or `openclaw-state.tar.gz.age`, each with its `.sha256` file.
- For an encrypted checkpoint: `age` and the private identity file for one of the recipients listed under `encryption.recipients` in `manifest.json`.
- Python 3.11.4 or newer and `shasum` (both ship with macOS; on Linux, `sha256sum -c` reads the same file).
- Free space for the uncompressed state, beside the live state, which stays in place.
- For the isolated Gateway check in step 5: the same OpenClaw version that wrote the state (`openclaw --version`; the checkpoint's version is in your backup notes or the phase evidence file), and a free loopback port. The examples use `18999`; the production Gateway's port is `gateway.port` in its config (default `18789`).

Set these once per shell. Use a new folder name each time; nothing in this runbook reuses or empties an existing folder:

```bash
CHECKPOINT=~/AgentPlatformBackups/openclaw-<UTC timestamp>
WORK=$(mktemp -d ~/AgentPlatformBackups/restore-XXXXXX)   # new, mode 0700
chmod 700 "$WORK"
```

Keep `WORK` on the same kind of local, non-synchronized, access-controlled volume as the backups: the restored tree holds credentials and transcripts in plain form.

## 1. Dry run: check the checkpoint without extracting

```bash
cd "$CHECKPOINT"
ls -l
```

Unencrypted checkpoint:

```bash
shasum -a 256 -c openclaw-state.tar.gz.sha256
ARCHIVE="$CHECKPOINT/openclaw-state.tar.gz"
```

Encrypted checkpoint:

```bash
shasum -a 256 -c openclaw-state.tar.gz.age.sha256
```

Expect `OK`. A mismatch means the archive changed after it was written: stop and pick another checkpoint.

For an encrypted checkpoint, decrypt into the work folder, then check the plaintext against the hash the backup recorded:

```bash
age --decrypt -i /path/to/identity.txt -o "$WORK/openclaw-state.tar.gz" openclaw-state.tar.gz.age
python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["encryption"]["plaintext_archive_sha256"])' manifest.json
shasum -a 256 "$WORK/openclaw-state.tar.gz"
```

The two hashes must match. Then use the plaintext archive from here on:

```bash
ARCHIVE="$WORK/openclaw-state.tar.gz"
```

The `.sha256` file sits beside the archive, so a match proves the archive is intact, not that it is trustworthy; only restore checkpoints you made. List the members without extracting. Every name must start with `openclaw/`, none may be absolute or contain a `..` part, and there must be no links or devices (the backup refuses to write them, so any such entry means the archive is not one of ours). Each `grep` must find nothing, which it reports as exit status 1:

```bash
tar -tzvf "$ARCHIVE" | head -20
tar -tzf "$ARCHIVE" | grep -v '^openclaw/' ; echo "names outside openclaw/: exit $?"
tar -tzf "$ARCHIVE" | grep -E '(^/|(^|/)\.\.(/|$))' ; echo "absolute or .. names: exit $?"
tar -tzvf "$ARCHIVE" | grep -v '^[-d]' ; echo "non-file entries: exit $?"
```

## 2. Extract into a new, empty folder

```bash
mkdir -m 700 "$WORK/state"
tar -xpzf "$ARCHIVE" -C "$WORK/state"
ls -la "$WORK/state/openclaw"
```

The restored state directory is `$WORK/state/openclaw`. `tar` writes only under `$WORK/state`; `-p` keeps the recorded file modes instead of applying your umask, so step 3 can compare them.

## 3. Compare every file with the manifest

This reads the manifest and the restored files and prints counts only, never file contents:

```bash
python3 -I - "$CHECKPOINT/manifest.json" "$WORK/state/openclaw" <<'EOF'
import hashlib, json, os, stat, sys
from pathlib import Path
manifest = json.load(open(sys.argv[1]))
root = Path(sys.argv[2])
bad = []
for name, digest in manifest["files"].items():
    path = root / name
    if not path.is_file() or path.is_symlink():
        bad.append(("missing", name)); continue
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        bad.append(("checksum", name))
    meta = manifest["file_metadata"][name]
    st = path.lstat()
    if st.st_size != meta["size"] or f"{stat.S_IMODE(st.st_mode):04o}" != meta["mode"]:
        bad.append(("size-or-mode", name))
recorded_links = manifest.get("symlinks", {})
extra = sorted(str(p.relative_to(root)) for p in root.rglob("*")
               if p.is_file() and not p.is_symlink()
               and str(p.relative_to(root)) not in manifest["files"])
links = [p for p in root.rglob("*") if p.is_symlink()]
unexpected_links = [p for p in links
                    if str(p.relative_to(root)) not in recorded_links
                    or os.readlink(p) != recorded_links[str(p.relative_to(root))]]
print(json.dumps({"files": len(manifest["files"]), "problems": len(bad),
                  "problem_kinds": sorted({k for k, _ in bad}), "extra_files": len(extra),
                  "symlinks_left_out": len(recorded_links) - len(links) + len(unexpected_links),
                  "unexpected_symlinks": len(unexpected_links)}, indent=2, sort_keys=True))
sys.exit(1 if bad or extra or unexpected_links else 0)
EOF
```

Expect `"problems": 0`, `"extra_files": 0`, `"unexpected_symlinks": 0` and exit 0. On a failure, the script prints only counts and problem kinds on purpose; rerun it with a `print(bad)` added if you need the file names, in a terminal that is not logged.

`symlinks_left_out` counts the symbolic links recorded under `symlinks` in the manifest that are not in the restored tree yet. The backup does not archive links; recreate any you need by hand (`ln -s <target> <name>`) after reading the targets in the manifest. A recreated link counts as restored when it sits at the same relative path and its target matches the manifest, and any other link is reported under `unexpected_symlinks` and fails the check.

## 4. Check that the restored state is readable

Point OpenClaw at the restored copy with environment variables. Both are set explicitly so nothing falls back to `~/.openclaw`, and a Gateway URL left over in the shell is cleared so no call goes to another Gateway:

```bash
unset OPENCLAW_GATEWAY_URL
export OPENCLAW_STATE_DIR="$WORK/state/openclaw"
export OPENCLAW_CONFIG_PATH="$WORK/state/openclaw/openclaw.json"
openclaw doctor --lint
openclaw agents list
openclaw sessions
```

`doctor --lint` does not change anything. Look for findings with `error` or `critical` severity; warnings (and an overall `"ok": false` caused only by warnings) are expected and should match the ones the live state had. The output names paths under `$WORK`, which shows it read the restored copy. `agents list` and `sessions` may create OpenClaw's database files (`state/openclaw.sqlite`) inside the restored copy; that is why the file comparison in step 3 comes first. Compare the agent and session counts with the pre-backup notes (backup runbook step 1) or the phase evidence file. Do not run `openclaw doctor --fix` here: it rewrites the restored state.

Scheduled jobs are listed through a running Gateway, so they are counted in step 5.

## 5. Start an isolated Gateway on a non-production port

Unlike step 4, a running Gateway writes to its state and workspace. First check that the restored configuration does not point at the live state, for example an absolute workspace or `agentDir` path under the live `~/.openclaw`; the command prints only a count:

```bash
grep -c -e "$HOME/.openclaw" -e '~/.openclaw' "$OPENCLAW_CONFIG_PATH"
```

It must print `0`. Then check that the restored configuration is a local Gateway, not a client of a remote one; a remote-mode configuration would send CLI calls such as `cron list` to the Gateway it names, which can be production:

```bash
openclaw config get gateway.mode
```

It must print `local`. If either check fails, do not start the Gateway: record that step 5 was skipped and why, and rely on steps 1 to 4.

The restored configuration still holds real credentials. Turning off channel transports and scheduled jobs (below) removes the main paths that act on their own. Hooks, MCP servers and plugin services stay enabled; most act only when a message, a prompt or a job triggers them, and with `--bind loopback` nothing outside this machine can reach the Gateway. A plugin with its own background service can still make outbound calls with the restored credentials, so check the enabled plugins in the `doctor --lint` output, keep the isolated Gateway up only for the checks below, and do not send it prompts that use tools with outside effects.

Section 10 asks for an isolated Gateway on a port the production Gateway does not use. Start it in the foreground, in the same shell (so the two variables above still apply), with channel transports off so it cannot answer or duplicate messages on the real channels, and scheduled jobs off so it cannot run them twice:

```bash
OPENCLAW_SKIP_CHANNELS=1 OPENCLAW_SKIP_CRON=1 \
  openclaw gateway run --port 18999 --bind loopback
```

In a second terminal, export the same two `OPENCLAW_*` variables plus the port, so that commands without a `--port` option (such as `cron list`) reach the isolated Gateway and never the production one:

```bash
unset OPENCLAW_GATEWAY_URL
export OPENCLAW_STATE_DIR="$WORK/state/openclaw"
export OPENCLAW_CONFIG_PATH="$WORK/state/openclaw/openclaw.json"
export OPENCLAW_GATEWAY_PORT=18999
openclaw gateway call health --port 18999 --timeout 3000
openclaw gateway health --port 18999
openclaw cron list --all
```

All three should succeed, and the job list should match the recorded scheduled jobs. (A Gateway may add a job of its own at startup, such as an agent heartbeat that `doctor --lint` reported as a pending migration.) Section 14's full "passes doctor" bar (a disposable session created and reopened, inventory reconciliation of agents, jobs, plugins and historical sessions) applies before promotion in step 7; for a rehearsal, the health call and the counts from step 4 are enough. Stop the isolated Gateway with Ctrl-C.

Then clear the overrides in both terminals, so later commands talk to the real state again:

```bash
unset OPENCLAW_STATE_DIR OPENCLAW_CONFIG_PATH OPENCLAW_GATEWAY_PORT
```

The isolated Gateway changed the restored copy (database files, generated `plugin-skills/` links, possibly new jobs). It has served its purpose as a test copy; do not promote it.

## 6. Record the result and clean up

Note the checkpoint name, the date, the file count and the outcome of steps 1 to 5 in the issue, PR or phase evidence file (no paths with a user name, no file contents). Then clear the overrides in every terminal you used (again, in case step 5 was skipped) and remove the work folder, which holds plain credentials:

```bash
unset OPENCLAW_STATE_DIR OPENCLAW_CONFIG_PATH OPENCLAW_GATEWAY_PORT
case "$(basename -- "$WORK")" in restore-??????) rm -rf -- "$WORK" ;; *) echo "refusing: WORK=$WORK" ;; esac
```

The `case` guard only removes a `restore-XXXXXX` folder made by `mktemp` above. Never remove the checkpoint itself here.

## 7. Promote a restored state directory (operator approval required)

Only with the operator's explicit approval for this checkpoint, and only after steps 1 to 5 passed for it. Promotion never deletes the current state; it moves it aside so it can be put back. It uses a fresh extraction, not the tree the isolated Gateway ran on:

0. Repeat steps 1 to 3 into a new work folder (`WORK=$(mktemp -d ~/AgentPlatformBackups/restore-XXXXXX)`), and skip steps 4 and 5 so nothing writes to the new tree. The tree has no `logs/` or `tmp/` folders, because the backup leaves them out (the rehearsal Gateway started without them). If step 3 reported `symlinks_left_out` above 0, recreate those links in `$WORK/state/openclaw` now from the targets under `symlinks` in the manifest (`mkdir -p` a parent folder first when the archive had no files in it), then run step 3 once more, right before the move in item 3: it must report `"symlinks_left_out": 0` and `"unexpected_symlinks": 0`.

1. Stop the Gateway and anything else using the state (node hosts, foreground `gateway run` processes), and leave them stopped until step 4, so nothing changes between the backup and the move:

   ```bash
   openclaw gateway stop
   openclaw gateway status
   ```

2. Take a fresh backup of the current state, even if it is broken, so the promotion itself can be rolled back: [`backup.md`](backup.md) steps 2 and 4. In its step 1, skip `openclaw gateway status --deep` and `openclaw status`, which need a running Gateway, but record the rest; skip its step 5 restart. The Gateway stays stopped on purpose. First run `unset OPENCLAW_STATE_DIR OPENCLAW_CONFIG_PATH OPENCLAW_GATEWAY_PORT OPENCLAW_GATEWAY_URL`, so no override from part A is still set in this shell.

3. Move the live state aside and the restored state into place. Both stay on disk:

   ```bash
   mv ~/.openclaw ~/.openclaw.before-restore-$(date -u +%Y%m%dT%H%M%SZ)
   mv "$WORK/state/openclaw" ~/.openclaw
   ```

   Keep `WORK` on the same volume as the home folder (as `~/AgentPlatformBackups` is), so the `mv` is a rename and cannot be left half done.

4. Check, then start:

   ```bash
   openclaw doctor --lint
   openclaw gateway start
   openclaw gateway status --deep
   openclaw doctor
   ```

5. Apply section 14's bar: `openclaw doctor` and `openclaw gateway status` exit 0, no critical configuration finding, a disposable session can be created and reopened, and the agents, jobs, plugins and sessions match the checkpoint's recorded state. Any warning must be one the checkpoint allowlists.

OpenClaw's restore notes apply here too: a restore is time travel. Channels with ratchet state (WhatsApp in particular) may need relinking, pending approvals and delivery state roll back, and plugin `node_modules` trees may need `openclaw plugins update <id>`.

### Rollback: undo a promotion

If step 7.5 fails, stop the Gateway, move the restored tree aside and the original back, and start again:

```bash
openclaw gateway stop
mv ~/.openclaw ~/.openclaw.failed-restore-$(date -u +%Y%m%dT%H%M%SZ)
mv ~/.openclaw.before-restore-<timestamp> ~/.openclaw
openclaw gateway start
openclaw gateway status --deep
```

Section 14: never delete the newer state until the restored state passes doctor. Remove the `~/.openclaw.before-restore-*` or `~/.openclaw.failed-restore-*` folders only as a separate, deliberate cleanup step once the outcome is settled.

## Restoring an OpenClaw-native archive

`openclaw update` and `openclaw backup create` write a different format (`<timestamp>-openclaw-backup.tar.gz`). Restore those with OpenClaw's own command, which verifies the archive and refuses a non-empty target:

```bash
openclaw backup verify <archive.tar.gz>
openclaw backup restore <archive.tar.gz> --target "$WORK/native"
```

The restored layout keeps the archive's `manifest.json` and `payload/` tree; use the manifest's asset paths to find the state directory, then continue at step 4 with `OPENCLAW_STATE_DIR` pointing at it. See [OpenClaw: restore a full archive](https://docs.openclaw.ai/install/backups#restore-a-full-archive).
