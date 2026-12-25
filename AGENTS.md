# Agent guide

This repository holds the migration plan and a small standard-library Python CLI for an ECC + OpenClaw agent platform. The CLI has three subcommands: `inventory` writes a sanitized report of local tools, providers and repositories, `backup` creates and verifies an OpenClaw state checkpoint, and `retire-agent-engineers verify` checks on the operator's host that the retired Agent-Engineers credentials are rejected, their replacements work and no active consumer remains (Phase 7, issue #80). Runtime orchestration lives in a separate repository, `openclaw-ecc-orchestrator`.

Before changing code, the CLI, `MIGRATION_SPEC.md` or the safety rules below, read `MIGRATION_SPEC.md` (target design and section 6 safety invariants), `TODO.md` (the status ledger) and `USER_ACTIONS.md` (decisions reserved for the operator). Documentation-only changes (README text and diagrams, typo fixes, `docs/` prose, this file) need no such review: make the change, check it renders, and open the PR. `HANDOFF_TO_CLAUDE.md` has the current handoff: where to start, what is done, open owner decisions and what is unverified without the host.

## Layout

- `bin/agent-platform` is a POSIX shell wrapper that puts `src/` on `PYTHONPATH` and runs `python3 -m agent_platform.cli`.
- `src/agent_platform/cli.py` parses arguments and prints the JSON result envelope.
- `src/agent_platform/inventory.py` holds `InventoryCollector` and the `redact` function.
- `src/agent_platform/backup.py` holds `BackupManager`.
- `src/agent_platform/retirement.py` holds the `retire-agent-engineers verify` command: the names-only manifest and dotenv parsers, the provider probes, the runner certification check, the dependency scan wrapper and the evidence validator.
- `src/agent_platform/schema.py` is a standard-library validator for the JSON Schema subset used by `schemas/`.
- `schemas/` holds the JSON Schemas for inventory output, backup manifests and other committed evidence.
- `tests/` has `unittest` test cases for inventory and backup; `tests/adversarial/` holds the table-driven dry-run no-mutation and adversarial tests (MIGRATION_SPEC section 12). The `test_property_*.py` modules there are seeded property tests for redaction, archive paths and subprocess arguments; `tests/adversarial/_properties.py` generates the cases from a fixed default seed, `AGENT_PLATFORM_PROPERTY_SEED` overrides it, and a failure prints the seed and a rerun command.
- `inventories/` stores sanitized evidence JSON that is committed to Git.
- `scripts/scan_agent_engineers_deps.py` is the read-only Agent-Engineers dependency scan (Phase 7). It writes sanitized evidence with `--output`, never loads, unloads, edits or kills anything, and never uses sudo. With `--expect-none` it exits 4 when coverage is incomplete, 3 when active or possibly active consumers remain, and 5 when only the permitted root or admin gaps remain (0 with `--accept-permitted-gaps`). Its tests use fakes for every command and temporary folders for every path.
- `scripts/prepare_sbom_artifact.py` makes a copy of the SBOM without local paths, validates it, scans it, the original and the `scripts/check.sh` log for secrets, and writes the output only when all of that passes (see `docs/ci.md`). The workflow does not run it yet; the owner applies the lines in `HANDOFF_TO_CLAUDE.md`.

## Setup

Nothing to install. `pyproject.toml` requires Python 3.11.4 or newer, because the backup restore check calls `tarfile` with `filter="data"`. There are no third-party runtime dependencies.

```bash
python3 --version
./bin/agent-platform --help
```

`inventory --dry-run` runs the same discovery but creates no folder and writes no file. `--verbose` on `inventory` and `backup` prints one line per stage to stderr and leaves stdout unchanged. `docs/cli-reference.md` lists every option.

## Tests and checks

`scripts/check.sh` is the single check command. Run it before opening a PR; it changes to the repository root itself, so it works from any directory when given its path:

```bash
sh scripts/check.sh
```

It stops at the first failing stage: the unit tests, a coverage report (80 percent floor, `fail_under` in `pyproject.toml`), the coverage gates in `scripts/coverage_gate.py` (80 percent diff coverage on lines changed against `origin/main`, or `DIFF_COVERAGE_BASE`, and full-suite coverage not below `coverage-baseline.json`; see `docs/ci.md`), a ruff lint, a `ruff format --check` formatter check, a strict mypy type check of `src/` and `scripts/`, a CycloneDX SBOM written to the ignored `build/sbom.cdx.json` and checked by `scripts/check_sbom.py` (see `docs/ci.md`), a pip-audit dependency vulnerability scan of the installed packages, a `sh -n` syntax check of `bin/agent-platform` and `scripts/*.sh` (plus ShellCheck when it is installed), the inventory validator `scripts/check_inventories.py`, and a gitleaks secret scan. The scan fails when gitleaks is not installed unless `ALLOW_NO_GITLEAKS=1` is set. The coverage, lint, format, type, SBOM and dependency audit stages use the `coverage`, `ruff`, `mypy`, `cyclonedx_py` and `pip_audit` modules of the same `python3`; install them with `python3 -m pip install -e ".[dev]"` (in a virtual environment). A missing module fails its stage unless `ALLOW_NO_DEV_TOOLS=1` is set, which skips it with a "skipped by ALLOW_NO_DEV_TOOLS=1" line. An opt-in pre-push hook runs the same script; enable it in a clone with `git config core.hooksPath githooks`. `.github/workflows/check.yml` installs the dev tools and runs the same script in GitHub Actions on pushes and pull requests to `main`, and `docs/ci.md` describes the stages and the workflow.

To run only the unit tests, from the repository root:

```bash
python3 -m unittest discover -s tests -v
```

Each test module puts the repository `src/` directory on `sys.path` itself, so bare discovery and direct runs such as `python3 tests/test_inventory.py` work without a `PYTHONPATH` prefix (the older `PYTHONPATH=src` form still works). The tests are standard library `unittest` cases, so the command above needs no packages. `tests/test_tmpdirs.py` reruns the full suite in fresh subprocesses with `TMPDIR=/tmp` and with `TMPDIR` under a disposable home's `.openclaw/tmp`, so both temporary-directory setups are covered by the suite itself; it never touches real OpenClaw state. pytest also runs them, using the settings in `pyproject.toml`, once the optional `test` extra is installed (`python3 -m pip install -e ".[test]"`). `__pycache__/` and `*.pyc` are ignored by Git.

ruff (lint rules `E`, `F`, `W`, `B`, `I`, and the formatter with `line-length = 130`), mypy (`strict = true`) and coverage are configured in `pyproject.toml`. Format code with `python3 -m ruff format .` before committing; `scripts/check.sh` fails on unformatted files. `scripts/check.sh` runs the secret scan, and it also runs on its own:

```bash
gitleaks dir . --no-banner --redact --exit-code 1
```

Check the committed evidence under `inventories/` (standard library only, read-only):

```bash
python3 scripts/check_inventories.py                            # every inventories/**/*.json
python3 scripts/check_inventories.py inventories/latest.json    # only the named files
```

With no arguments it checks every `inventories/**/*.json` in the repository; file arguments (relative to the working directory) limit it to those files, for example the changed ones. It fails a file that cannot be read, is not UTF-8 or is not strict JSON (`NaN`/`Infinity` constants and duplicate member names are rejected, so a credential cannot hide behind a later duplicate), that `redact` would change, that holds a string value or member name with an absolute home folder path (`/Users/<name>` or `/home/<name>`, which names a user), or that holds a string value or member name shaped like a credential (`sk-` or `ghp_` keys that start at a token boundary, meaning the start of the string or a character that is not a letter or digit, and have at least 20 key characters, so `task-list` is not flagged; PEM private key blocks; `Bearer <value>`). It also validates each file against its JSON Schema in `schemas/` (inventory output, backup manifest, or other evidence, chosen by file name and top-level members; see `docs/ci.md`) and reports a mismatch with a fixed `schema: ...` reason (or `schema unavailable` when the schema file is missing or invalid). A file named `agent-engineers-retirement-<date>.json`, or any file whose `source` is the retirement verifier, also gets the full `validate_retirement_evidence` consistency rules from `retirement.py`, reported with a fixed `retirement: ...` reason, so a hand edit such as `gate_met` true over unrejected items fails. It exits 0 when every file is clean and 1 otherwise, and prints a JSON array of `{"file", "pointer", "reason"}` objects, where `pointer` is an RFC 6901 JSON Pointer and `reason` is a fixed string. Values, exception text and file excerpts are never printed, and a file name, directory name or pointer component that looks like a credential or holds a home folder path, and the user name after a `Users` or `home` directory in a file argument, is shown as `<redacted>`. `scripts/check.sh` runs it. If it flags committed evidence, report the file and pointer for operator review rather than editing the evidence. The one exception is an absolute home folder path, which may be rewritten to the same `~/...` path the collector now writes, changing nothing else.

`retire-agent-engineers verify` makes live provider calls and runs `scripts/scan_agent_engineers_deps.py`, so only the operator runs it, on the host, under `bin/with-keychain-secrets`; tests inject a fake fetch and a fake scanner through `RetirementDeps`. Its inputs are a names-only manifest (`{"items": [{"name", "provider", "kind", "runner" (runners only), "rotated_at"}]}`, copied from the #79 checklist), the Agent-Engineers dotenv file holding the old values (`--old-env-file`) and, for runners, the orchestrator runner certification JSON (`--certification`). It probes each provider once with the old value and once with the replacement: only 401 or 403 (and Google's 400 `API_KEY_INVALID`) counts as rejected, and timeouts, 429, 5xx and redirects are recorded as `unknown`. A runner replacement also needs a passing certification made after `rotated_at`. The dependency scan passes only when the scanner exits 0 with complete coverage and no shell startup file names Agent-Engineers. `--dry-run` is the preflight: it reads and checks every input and makes no network call, scan or write. The command has no `--backup-dir` or `--yes` because it only creates one new evidence file, `inventories/agent-engineers-retirement-<date>.json`, by exclusive link after `scripts/check_inventories.py` passes on it, and never changes or deletes existing state, so rollback is removing that file. It refuses values shorter than 16 characters and refuses to write any output that contains a loaded value.

This standalone checker, with its diagnostic array instead of the result envelope, is a deliberate exception to the single-command automation interface in `MIGRATION_SPEC.md` section 7: it is a read-only repository check, not an operational subcommand.

`redact` rules fail closed on key names: a key is lowercased, `_`, `-` and `.` are removed, and it is sensitive when the result contains `apikey`, `privatekey`, `token`, `secret`, `password`, `passphrase`, `cookie`, `bearer`, `credential` or `authorization` anywhere, so `PRIVATEKEYPRESENT` matches and so do `tokenizer`, `secretary` and `credentials`; `monkey` or `public_key_id` do not. Values under sensitive keys become `<redacted>`, with these metadata exceptions:

- keys ending in `_count` or `_tokens` (`plaintext_secret_count`, `input_tokens`) keep int and float values only; bools, strings and containers are redacted;
- keys ending in `_status`, `_configured` or `_present` (`credential_configured`) keep bool and null only;
- the one allowlisted string is `secrets_audit_status` = `clean`, exactly; other strings, case or whitespace variants and other key spellings are redacted;
- a compact name such as `PRIVATEKEYPRESENT` or `secretcount` uses the same suffixes when the part before the suffix is itself sensitive, so `maxtokens` stays redacted;
- any other sensitive key keeps bool values only. URL query parameters get no metadata exceptions.

In a URL string, `redact` drops userinfo and replaces the value of every query parameter whose name is sensitive. A fragment that contains `=` (an OAuth-style `#access_token=...`) is parsed as parameters and gets the same rules, also with no metadata exceptions, and is re-serialised like the query. A fragment without `=` (`#section`) is kept exactly. Path segments are not redacted, so a token embedded in a path (`/bot<token>/getMe`) survives `redact`; the checker's credential-shape rules are the only guard for those.

## Code conventions

- Modules start with `from __future__ import annotations` and use type hints.
- Results are frozen dataclasses (`BackupResult`, `CommandResult`).
- Add regression tests for new inventory fields, redaction cases, archive validation and filesystem behavior.
- A change to the inventory output or the backup manifest updates `schemas/inventory.schema.json` or `schemas/backup-manifest.schema.json` in the same PR; `tests/test_schema.py` validates real collector and backup output against them.

## Review rules

Review bots read this file on every PR and treat a broken rule as a defect. Each rule below is true of the code on `main`; a change that breaks one must fix the code or update the rule in the same PR.

- Subprocesses in `src/agent_platform/` run through `run_command` in `inventory.py`, with an argument tuple and a timeout (5 seconds by default). Never build shell command strings or pass `shell=True`. Tests may call `subprocess.run` directly with an argument list or tuple; give every new call a timeout.
- Collectors take their dependencies as arguments: `InventoryCollector` takes `locate`, `run` and `home` (plus `repositories`), and tests pass fakes for them instead of searching the real `PATH` or running real tools. Provider detection reads `os.environ` directly and records only `credential_configured` booleans.
- Tests work in `tempfile` folders and never touch the real home folder, the real `~/.openclaw` or the network. A test that needs a home folder or a `TMPDIR` points `HOME` or `TMPDIR` at a temporary folder. Tests never write to `inventories/latest.json`; they may only read the committed evidence under `inventories/`, as the redaction stability and validator tests do.
- Inventory output passes through `home_relative`, then `redact`, then `shorten_file_urls`. `home_relative` rewrites the home folder (as given and resolved, any case, also after a URL authority; percent-encoded paths are not decoded or rewritten, and the checker flags them) to `~` at path boundaries before `redact` percent-encodes URL query values; a home `file://` URL keeps its scheme through `redact`, so its query values are still redacted, and `shorten_file_urls` then turns it into a plain `~/...` path. Committed evidence holds `~/...` paths. A new collector returns the smallest useful metadata, and every new inventory field has a redaction test.
- With `--json`, every result of a completed `inventory` or `backup` run and every handled failure is built by `build_envelope` in `cli.py` and carries the envelope keys from `MIGRATION_SPEC.md` section 7: `ok`, `operation`, `changed`, `checks`, `warnings`, `required_user_actions` and `rollback_checkpoint`. Extra keys such as `archive`, `manifest`, `output` or `error` are added beside them. `backup` and `retire-agent-engineers verify` print the envelope even without `--json`, and `inventory` without `--json` prints the inventory itself. `retire-agent-engineers verify` refusals are `ValueError`s starting with `Retirement verification refused: ` and go through the same `safe_error_message` path. The handled failures are `OSError`, `ValueError` and `SourceChangedDuringBackup`: each exits 1 with a one-line message from `safe_error_message` and no traceback or file contents, put in the envelope's `error` key with `--json` and on stderr without it. Other exceptions propagate as a traceback on purpose (`test_unexpected_exceptions_propagate`), and argparse usage errors exit 2 with argparse's own text.
- Backups do not follow symlinks during traversal. The supplied source root itself is resolved first; inside it, a symlink is recorded in the manifest's `symlinks` map with its target and left out of the archive, and symlinked folders are not entered. The top-level `logs/` and `tmp/` folders are skipped, and a backup folder that overlaps the source is refused. The overlap check compares file identity (`st_dev`/`st_ino` of each existing ancestor), not path text, so a case-variant spelling on a case-insensitive volume is caught.
- `verify_archive` first checks that the archive is one strict gzip member (gzip magic, deflate method, no reserved FLG bits, a matching header CRC when FHCRC is set, no bytes after the trailer) and decompresses the whole stream so the gzip CRC and length trailer are checked, and raises a `ValueError` starting with `Archive compressed stream is corrupt` when that fails. It then rejects absolute member names, names with a `..` part, and symlink, hard link and device members before it extracts anything, then restores into a new folder beside the archive (or under `restore_root` when given), removes that folder after extraction and hashing (best effort when either raises) and then compares checksums.
- With `--encrypt-to`, `BackupManager` builds and restore-checks the plaintext archive in a new 0700 staging folder that does not overlap the backup root or look synchronized (inside the source only under an excluded top-level folder), runs age through its injected `run` callable with a recipient-validated argument tuple, copies only the age-headed ciphertext into the checkpoint and removes the staging folder pass or fail; a success whose staging folder cannot be removed raises `OSError` instead. Without it, a destination whose path looks synchronized, or that `is_on_local_filesystem` cannot confirm is on a local mount (it runs `mount` through the same injected `run` and matches the destination's `st_dev` against mount points listed as local, failing closed on any error or unsupported platform), is refused unless `--allow-unencrypted` is given. Tests answer `mount` with a fake, never the real tool.
- A `claude` or `codex` plugin list that is missing, fails, times out or cannot be read is reported as `unknown`, never `absent`.
- `--verbose` lines from `inventory` and `backup` hold only fixed text, statuses and counts, never collected strings or paths.
- JSON is written with `indent=2` and `sort_keys=True`: inventory files, backup manifests, CLI envelopes and the `scripts/check_inventories.py` findings.

## Safety rules

- Never print, log, commit or copy credential values. Provider detection records only `credential_configured` booleans.
- Do not commit `.env` files, backups, OpenClaw state, transcripts or worktrees. Check `.gitignore` before adding new output paths.
- Do not run `backup` against the real `~/.openclaw` or run `inventory` against the real machine unless the operator asks. With no `--output`, `inventory` overwrites the tracked `inventories/latest.json`.
- Use `backup --dry-run` before any real backup. Do not add restores, upgrades or cleanup that delete data; every mutation needs a dry run or preflight and a rollback path.
- Treat the legacy Agent-Engineers repository as read-only.
- Do not guess operator identities, approval roles, OpenRouter source-code policy or remote-access topology. Kimi is retired (#59, #60): do not add it back to any route or load its key.
- Commit and push on a branch and open a PR as your bot. Merge it yourself when it is documentation-only or a low-risk change covered by passing tests; changes to `MIGRATION_SPEC.md`, the safety invariants or anything in `USER_ACTIONS.md` wait for the operator. Never push to `main` directly.
- Keep `TODO.md` current when work changes migration status.
