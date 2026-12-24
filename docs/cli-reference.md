# Command reference

The command line tool is `bin/agent-platform`. It is a POSIX shell wrapper that puts `src/` on `PYTHONPATH` and runs `python3 -m agent_platform.cli`, so nothing needs to be installed. Run every command from the repository root.

| Command | What it does | Who runs it |
| --- | --- | --- |
| [`inventory`](#inventory) | Writes a sanitized report of local tools, providers and repositories. | Anyone, on the host being described. |
| [`backup`](#backup) | Creates and verifies a checkpoint of OpenClaw state. | The operator, after a dry run. |
| [`retire-agent-engineers verify`](#retire-agent-engineers-verify) | Checks that retired Agent-Engineers credentials are rejected and their replacements work. | The operator only, on the operator's host. |

Each command prints a JSON result envelope with the keys `ok`, `operation`, `changed`, `checks`, `warnings`, `required_user_actions` and `rollback_checkpoint`. `inventory` prints the inventory itself unless you pass `--json`. A handled failure (a file system error, a refused input, or a source that changed during a backup) exits 1 with a one-line message and no traceback.

## inventory

Run with the default repository list and write `inventories/latest.json`:

```bash
./bin/agent-platform inventory --json
```

To scan only repositories you select, repeat `--repository`. Supplying any repository replaces the built-in list:

```bash
./bin/agent-platform inventory \
  --repository "$PWD" \
  --repository "$HOME/Documents/GitHub/openclaw-ecc-orchestrator" \
  --output inventories/local.json \
  --json
```

The report includes executable paths, version strings, host details, configuration-directory paths, repository paths, branch and commit IDs, and changed filenames. It does not include diffs or file contents. Review a generated report before committing it because sanitized operational metadata can still reveal local paths and machine topology.

```text
./bin/agent-platform inventory [--json] [--output PATH] [--repository PATH ...]
                     [--dry-run] [--verbose]
```

| Option | Behavior |
| --- | --- |
| `--json` | Prints a stable operation envelope instead of the raw inventory. |
| `--output PATH` | Writes the inventory to `PATH`; defaults to `inventories/latest.json`, resolved against the current working directory. Run from the repository root, the default overwrites the tracked `inventories/latest.json`. |
| `--repository PATH` | Adds a repository to inspect. Repeat as needed. Any supplied value replaces the built-in defaults. |
| `--dry-run` | Runs the same discovery but creates no folder and writes no file. With `--json`, the envelope has `changed: false` and the planned path in `output`; without it, the inventory is printed as usual. |
| `--verbose` | Prints one line per stage to stderr: collection started, runner counts by status, configured provider count, ECC plugin status per harness, repository count, and whether the output was written. Only fixed words and counts appear. A failed run prints just the start line before the error. Stdout does not change. |

A dry run still executes the external read-only commands (runner version checks, `openclaw` and plugin listings, `git`), and those tools may maintain their own caches.

Without `--repository`, the command checks the default paths declared in `src/agent_platform/cli.py`. Missing tools and non-repository paths are reported as status values rather than treated as fatal errors.

### ECC plugin installs (`ecc_plugins`)

Since `schema_version` `1.1` the report has a top-level `ecc_plugins` member with the keys `claude` and `codex`. When the CLI is found, the command runs `claude plugin list --json` or `codex plugin list --json` with a 15 second timeout. Each value has:

| Member | Meaning |
| --- | --- |
| `status` | `detected`, `absent` or `unknown`. `unknown` means the listing could not be read, so ECC may or may not be installed. It is not the same as `absent`. |
| `reason` | `null` unless `status` is `unknown`; then `cli-missing`, `timeout`, `command-failed` or `unreadable-output`. |
| `count` | The number of ECC entries listed: `0` for `absent`, `null` for `unknown`. It counts listings, not distinct installs, so one Claude install registered at both `user` and `project` scope counts as 2. Disabled entries count too. |
| `plugins` | One object per counted entry with `id`, `version`, `scope` and `enabled`. |

An entry is ECC when the id text before the first `@` is exactly `ecc` or `everything-claude-code`. The id comes from `id`, or from `pluginId` when `id` is missing. Entries with `installed` set to `false` are skipped. The listing may be a JSON list, or an object with an `installed` list (checked first) or a `plugins` list. Any other shape, or any entry that is not an object with a non-empty string id, makes the whole result `unreadable-output`, so a partly understood list is never reported as `absent`.

`version` and `scope` are kept only when they are strings, and `enabled` only when it is a boolean; otherwise they are `null`. `version` and `scope` are at most 200 characters, cut after redaction; a URL cut inside a parameter is shortened further.

The marketplace part of an id (after the first `@`), `version` and `scope` are each redacted on their own. A value that is a single URL loses its userinfo and sensitive parameters. Any other value that contains `://`, `@` or `=` becomes `<redacted>`. So does a URL that could hide a nested credential: one with an `@` anywhere after its host, before or after decoding (for example `?next=//user:password@host`), one with a decoded part that still contains `=` after redaction, or one that is percent-encoded more than once. No scope is guessed for Codex. No other fields, standard output or standard error from the listing are copied into the report.

The real output shape of `codex plugin list --json` has not been verified on the host; Codex detection has only been tested with fake output.

The `ecc` member is a separate, legacy report: it only says whether the old `skills/everything-claude-code` folder exists for Claude and Codex. A native plugin install does not change it.

## backup

Choose a backup root outside the repository. Preview the operation first:

```bash
mkdir -p "$HOME/AgentPlatformBackups"
chmod 700 "$HOME/AgentPlatformBackups"

./bin/agent-platform backup \
  --source "$HOME/.openclaw" \
  --backup-dir "$HOME/AgentPlatformBackups" \
  --dry-run \
  --json
```

Create and verify the checkpoint:

```bash
./bin/agent-platform backup \
  --source "$HOME/.openclaw" \
  --backup-dir "$HOME/AgentPlatformBackups" \
  --json
```

Each checkpoint contains:

```text
openclaw-<UTC timestamp>/
├── manifest.json
├── openclaw-state.tar.gz
└── openclaw-state.tar.gz.sha256
```

The backup root and checkpoint directory must not grant group or other access. Archives and manifests are written with mode `0600`; checkpoint directories use `0700`. The command rejects symbolic links and unsafe archive members, excludes the top-level `logs/` and `tmp/` directories, restores the archive into a `0700` folder inside the checkpoint (removed when the check ends, pass or fail, unless the process is killed mid-check; without `--encrypt-to` nothing is written under the system temporary directory), and compares every restored file checksum with the source. `openclaw-state.tar.gz.sha256` (mode `0600`) holds the archive checksum in the format `shasum -a 256 -c openclaw-state.tar.gz.sha256` reads from inside the checkpoint folder. The manifest (`schema_version` `1.2`) maps each file to its SHA-256 under `files` and to its `size` in bytes and permission `mode` (4-digit octal string) under `file_metadata`, and records the encryption settings under `encryption` (`null` for an unencrypted archive).

OpenClaw state can contain credentials and private session data. Without `--encrypt-to` the archive is compressed, not encrypted, and the result envelope carries a warning saying so; keep such checkpoints outside Git on an encrypted, access-controlled volume that is not synchronized. Never attach checkpoints to issues or pull requests.

### Encrypt the checkpoint

`--encrypt-to RECIPIENT` encrypts the archive with [age](https://age-encryption.org) (install it first, for example `brew install age`). `RECIPIENT` is a public key: an `age1...` recipient (from `age-keygen`, `age-keygen -pq`, or an age plugin such as `age-plugin-yubikey`), or an `ssh-ed25519`/`ssh-rsa` public key line. Repeat the option to add recipients. Keep the matching private identity off the backup volume.

```bash
./bin/agent-platform backup \
  --source "$HOME/.openclaw" \
  --backup-dir "$HOME/AgentPlatformBackups" \
  --encrypt-to "age1<your public key>" \
  --json
```

The plaintext archive is built in a new `0700` folder under the system temporary directory (`TMPDIR`), restore-checked there, encrypted, and then removed, pass or fail (a successful run fails instead when the staging folder cannot be removed); the staging folder may not overlap the backup root or look synchronized (checked by `--dry-run` too), and a failed run that cannot remove it reports that instead of its first error, and inside the source it may only sit under the excluded `tmp/` or `logs/` folders. The checkpoint then holds `openclaw-state.tar.gz.age`, `openclaw-state.tar.gz.age.sha256` (the ciphertext checksum) and `manifest.json`, whose `encryption` object lists the tool, the recipients and the SHA-256 of the plaintext archive. The command checks that age wrote an age header, but it cannot decrypt, so the disposable restore check runs on the plaintext before encryption. To restore, decrypt with the private identity first: `age --decrypt -i key.txt -o openclaw-state.tar.gz openclaw-state.tar.gz.age`.

An unencrypted backup into a folder whose path looks synchronized (iCloud Drive's `Mobile Documents`, `Library/CloudStorage`, Dropbox, OneDrive, Google Drive and similar client folders) is refused unless `--allow-unencrypted` is passed. The check matches folder names only, so it does not catch every synchronized folder, such as Desktop and Documents synced by iCloud.

An unencrypted backup is also refused unless `--allow-unencrypted` is passed when the destination is not confirmed to be on a local file system, because a network mount (SMB, NFS, AFP, WebDAV, sshfs) leaves the host. The command runs `mount` (5 second timeout) and accepts the destination, or its nearest existing folder when it does not exist yet, only when its device matches a mount point listed as local: on macOS an entry with the `local` option, on Linux an entry whose type is a known local file system such as `apfs`, `ext4`, `xfs`, `btrfs`, `zfs`, `tmpfs` or `overlay`. Anything else fails closed: another platform, a `mount` that fails or times out, an unlisted file system type, or a destination that matches no local entry. `--dry-run` runs the same check. The check is skipped with `--encrypt-to` or `--allow-unencrypted`.

### Backup options

```text
./bin/agent-platform backup --backup-dir PATH [--source PATH] [--encrypt-to RECIPIENT ...]
                     [--allow-unencrypted] [--dry-run] [--json] [--verbose]
```

| Option | Behavior |
| --- | --- |
| `--backup-dir PATH` | Required destination for timestamped checkpoints. |
| `--source PATH` | OpenClaw state to back up; defaults to `~/.openclaw`. |
| `--encrypt-to RECIPIENT` | Encrypts the archive with age to this public recipient. Repeat for more recipients. See [Encrypt the checkpoint](#encrypt-the-checkpoint). |
| `--allow-unencrypted` | Allows an unencrypted archive in a folder whose path looks synchronized or that is not confirmed to be on a local file system. |
| `--dry-run` | Enumerates eligible files and reports planned paths without creating the destination. Encryption options are checked too. |
| `--json` | Requests the JSON result envelope. The current implementation emits the envelope for backup operations in both modes. |
| `--verbose` | Prints one line per stage to stderr: started, file and link counts, restore check status, encryption status, finished. Only fixed words and counts appear, and the lines after the first are printed once the backup has succeeded. A failed run prints just the start line before the error. Stdout does not change. |

A dry run still executes the external read-only `mount` command when the destination check applies, and external tools may maintain their own caches.

## retire-agent-engineers verify

This command is Phase 7 of the migration (issue #80). It proves, on the operator's host, that the old Agent-Engineers credentials no longer work, that their replacements do, and that nothing still depends on the old ones. It makes live provider calls and runs `scripts/scan_agent_engineers_deps.py`, so only the operator runs it, under the orchestrator's `bin/with-keychain-secrets` wrapper. Tests use fakes for the network and the scanner.

```text
./bin/agent-platform retire-agent-engineers verify --manifest PATH --old-env-file PATH
                     [--certification PATH] [--output PATH] [--accept-permitted-gaps]
                     [--dry-run] [--json] [--verbose]
```

| Option | Behavior |
| --- | --- |
| `--manifest PATH` | Required. A names-only JSON file listing each credential: `name`, `provider`, `kind`, `runner` (runners only) and `rotated_at`. It is copied from the #79 checklist and holds no values. |
| `--old-env-file PATH` | Required. The Agent-Engineers dotenv file that still holds the old values. |
| `--certification PATH` | The runner certification JSON from the orchestrator. Required when the manifest lists runners. A runner replacement also needs a passing certification made after its `rotated_at`. |
| `--output PATH` | Where to write the evidence. Defaults to `inventories/agent-engineers-retirement-<date>.json`. |
| `--accept-permitted-gaps` | Lets the dependency scan pass when only its permitted root or admin gaps remain. |
| `--dry-run` | Preflight only. Reads and checks every input, then stops: no network call, no scan, no write. Run it first. |
| `--json` | Requests the JSON envelope. The command prints it either way. |
| `--verbose` | Prints one line per stage to stderr, with credential names only. |

How it decides:

- It probes each provider twice, once with the old value and once with the replacement. Only a 401 or 403 (and Google's 400 `API_KEY_INVALID`) counts as rejected. Timeouts, 429, 5xx and redirects are recorded as `unknown`, which does not pass.
- The dependency scan passes only when the scanner exits 0 with complete coverage and no shell startup file names Agent-Engineers.
- It refuses values shorter than 16 characters and refuses to write any output that contains a loaded value.
- Refusals are `ValueError` messages that start with `Retirement verification refused: `.

It creates one new file, the evidence JSON, by exclusive link after `scripts/check_inventories.py` passes on it. It never changes or deletes existing state, so rollback is removing that file.

## Provider detection

The inventory command checks whether provider environment variables are set. It records only a boolean named `credential_configured`; it never copies the value into the report.

| Provider | Variables checked |
| --- | --- |
| Anthropic | `ANTHROPIC_API_KEY` |
| OpenAI | `OPENAI_API_KEY` |
| Gemini | `GEMINI_API_KEY`, `GOOGLE_API_KEY` |
| Groq | `GROQ_API_KEY` |
| OpenRouter | `OPENROUTER_API_KEY` |

Do not add these values to `.env` files in this repository. Supply them to the calling process through the approved local secret manager. The `.gitignore` excludes common secret-bearing and operational paths, but ignore rules are not a substitute for secret scanning.
