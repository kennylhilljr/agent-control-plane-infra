# CI

`scripts/check.sh` is the single check command for this repository. It runs the unit tests, then a coverage report with `fail_under = 80` from `pyproject.toml`, the coverage gates described below, a ruff lint (`python3 -m ruff check .`), a formatter check (`python3 -m ruff format --check .`; run `python3 -m ruff format .` to fix it) and a strict mypy type check of `src/` and `scripts/` (`python3 -m mypy`), an SBOM stage and a dependency vulnerability scan (`python3 -m pip_audit --skip-editable`), then a `sh -n` syntax check on the shell scripts. The coverage, ruff lint and format, mypy, SBOM and dependency audit stages use the modules installed for the same `python3` (`python3 -m pip install -e ".[dev]"`). A missing module fails the check, like a missing gitleaks, unless `ALLOW_NO_DEV_TOOLS=1` is set; then the stage prints, for example, "ruff not installed; skipped by ALLOW_NO_DEV_TOOLS=1" and continues. When coverage is installed the unit tests run under it, and the tests' subprocesses are measured too. ShellCheck also runs when `shellcheck` is installed; without it the script prints "shellcheck not installed; skipping" and continues, so install ShellCheck to get that check locally. Next it runs the inventory validator `scripts/check_inventories.py` only when that script exists, and skips the step otherwise. Last comes a gitleaks secret scan, which fails when gitleaks is missing unless `ALLOW_NO_GITLEAKS=1` is set. Local runs and CI call the same script, so a green local check should mean a green CI run.

## SBOM

The SBOM stage generates a CycloneDX 1.6 SBOM of the `python3` environment with `cyclonedx-py` from the `cyclonedx-bom` package in the `dev` extra: `python3 -m cyclonedx_py environment --pyproject pyproject.toml --output-reproducible -o build/sbom.cdx.json`. `pyproject.toml` supplies the root component, so the SBOM covers this package and every installed requirement, including the extras. The stage removes an old `build/sbom.cdx.json` first, so a generator that writes nothing cannot pass on a stale file, and then runs `scripts/check_sbom.py build/sbom.cdx.json`. That checker fails unless the file is strict JSON with `bomFormat` `CycloneDX`, a `specVersion`, a `metadata.component` naming the project, and a `components` list that names the project and every requirement of every extra in `pyproject.toml` (names compared after PEP 503 normalization). The package itself is listed only when it is installed, so install with `python3 -m pip install -e ".[dev]"`. Like the other dev tool stages, a missing `cyclonedx_py` module fails the stage unless `ALLOW_NO_DEV_TOOLS=1` is set. `build/` is in `.gitignore`: the SBOM records the local checkout path, so it is never committed. CI does not upload it as an artifact yet; that needs a workflow change by the owner (see the next section).

## SBOM upload preparation

`python3 scripts/prepare_sbom_artifact.py --log FILE [--sbom build/sbom.cdx.json] [--output build/upload/sbom.cdx.json]` turns the SBOM into a file that is safe to upload. `FILE` is the captured output of `scripts/check.sh`. The workflow does not call the script yet. The exact lines for the owner to apply are in `HANDOFF_TO_CLAUDE.md` under "Workflow lines for the SBOM upload".

The script works in this order and stops at the first step that fails:

1. It refuses an output path that is the same file as the SBOM or the log, then removes an old output file, so a failed run leaves nothing to upload.
2. It reads the log and the SBOM. A missing, unreadable or empty file fails.
3. It makes a cleaned copy in memory: `externalReferences` entries and package URL qualifiers that hold a `file:` URL or a local absolute path are dropped, and the repository root and the home folder become `<local-path>` in every other string. Equal strings are rewritten equally, so `bom-ref` values and dependency references still match; two different `bom-ref` values that would become equal fail.
4. It fails when a string or member name of the copy, also after percent-decoding, still holds a `file:` URL, the repository root, the home folder or a home folder path that names a user. Member names are checked but not rewritten.
5. It validates the copy with the functions in `scripts/check_sbom.py`.
6. It scans the log, the original SBOM and the copy with built-in patterns for private keys and common API tokens.
7. It runs `gitleaks dir` on the log and the copy in a private temporary folder, with a timeout, and always removes the folder. A missing gitleaks fails unless `ALLOW_NO_GITLEAKS=1` is set.
8. It writes the output atomically.

It exits 0 on success and 1 on any failure, usage errors included. A finding is printed as an input label, a line number and a fixed rule name, for example `log line 12: github-token`; matched text, file contents, gitleaks output and exception text are never printed. Line numbers for `cleaned SBOM` refer to the copy, which is not kept on failure.

The scan has two limits. It runs after the log was already shown in the job, so it blocks the upload but cannot hide a secret that was printed: revoke that secret and delete the run's log. It also does not run when the checks fail, because the job stops before it, so the log of a failed run is not scanned.

## Coverage gates

MIGRATION_SPEC section 12 asks for 80% diff coverage on the lines a pull request adds or changes, and for full-suite coverage that never decreases. The "coverage gates" stage of `scripts/check.sh` writes the coverage data to a temporary `coverage json` report and runs `scripts/coverage_gate.py` on it, which checks both:

- **Diff coverage.** It takes the merge base of `HEAD` and `DIFF_COVERAGE_BASE` (default `origin/main`) and diffs it against the working tree, so committed, uncommitted and untracked (not ignored) changes all count. Of the changed lines that coverage counts as statements in a measured file (`src/` and `scripts/`), at least 80 percent must have run. A changed continuation line of a multi-line Python statement counts as that statement. Comments, blank lines, tests and docs are not counted, and a change with no such lines passes. The output names each uncovered line range, for example `not covered: scripts/coverage_gate.py: 120-122`.
- **Non-decreasing coverage.** The full-suite `percent_covered` (statements and branches, rounded down to two decimals) must not be below `percent_covered` in the committed `coverage-baseline.json`. After a change that raises coverage, `python3 scripts/coverage_gate.py <report> --update-baseline` raises the baseline to the current total (it never lowers it). The gate also fails when the pull request lowers `coverage-baseline.json` below the value committed at the merge base, and then checks against that committed value, so a change cannot lower the baseline to let a drop through; lowering it needs an admin merge. The baseline is the total the CI legs (Ubuntu, Python 3.11 and 3.13) report; it is set with no headroom, so a change that skips tests on a runner and lowers the total fails the gate. A local run that reports a different total, for example on another platform or with a tool missing so tests skip, points at a skipped test to investigate rather than a reason to lower the baseline.

The stage fails when the base ref is missing, for example in a shallow clone; fetch it (`git fetch origin main`) or point `DIFF_COVERAGE_BASE` at another ref. Without the coverage module it is skipped under `ALLOW_NO_DEV_TOOLS=1` like the other dev tool stages, and it is skipped when `scripts/coverage_gate.py` does not exist.

The pre-push hook is opt-in. Enable it in a clone with:

```sh
git config core.hooksPath githooks
```

`.github/dependabot.yml` asks Dependabot for weekly update PRs for the pinned GitHub Actions and for the pip extras in `pyproject.toml`.

## Dependency audit

The dependency audit stage runs `python3 -m pip_audit --skip-editable` from the `pip-audit` package in the `dev` extra. It audits every package installed for the same `python3`, which after `python3 -m pip install -e ".[dev]"` means the dev and test extras and their dependencies; the runtime has no third-party dependencies. `--skip-editable` skips this project, which is not on PyPI. A known vulnerability makes pip-audit exit nonzero, and the stage fails with "dependency audit failed". pip-audit queries a vulnerability service over the network, so the stage needs network access. Like the other dev tool stages, a missing `pip_audit` module fails the stage unless `ALLOW_NO_DEV_TOOLS=1` is set. `pip` and `setuptools` are in the `dev` extra, so installing the extra upgrades the older copies a Python install ships (the Python 3.11 runner image has a vulnerable setuptools) instead of failing on them. An unreachable vulnerability service or a new advisory against an installed package fails the stage, and so a push through the pre-push hook, until the service answers or the package is upgraded; `ALLOW_NO_DEV_TOOLS=1` only skips a missing module. The unit tests in `tests/test_check_script.py` use a fake `pip_audit` module and never the network.

## Dry-run and adversarial tests

The unit test stage also runs the MIGRATION_SPEC section 12 safety tests in `tests/adversarial/`, so `python3 -m unittest discover -s tests` and `scripts/check.sh` include them. They are table-driven and work only in temporary folders:

- `test_dry_run_no_mutation.py` hashes a temporary source tree, destination, staging folder and `TMPDIR` before and after `backup --dry-run` (through `BackupManager` and through the CLI, encrypted and unencrypted, including refused runs) and asserts that no entry was created, deleted, written, chmodded or touched.
- `test_archive_members.py` feeds `verify_archive` archives with absolute and `..` member names and with symlink, hard link, device and FIFO members, and asserts each is rejected before anything is extracted.
- `test_command_injection.py` passes shell metacharacters, substitutions, redirects and option-shaped strings through `run_command` and asserts they reach the child verbatim and never reach a shell.
- `test_secret_leakage.py` asserts that credential values under sensitive keys, metadata-suffix bypass attempts and URL userinfo or query values do not survive `redact`, and that `scripts/check_inventories.py` flags credential values and masks credential-shaped file, folder and member names without printing them.

Section 12 also asks for property-based generation next to those tables. `tests/adversarial/_properties.py` is a small standard-library generator (no Hypothesis or other dependency), tested by `test_properties_helper.py`, with three suites:

- `test_property_archive_paths.py` gives `verify_archive` generated absolute names, names with a `..` part at any depth, and link and device members, and asserts each is rejected with nothing in the temporary tree created or changed. Generated safe names (ASCII, unique ignoring case, with spaces, leading dashes and shell characters) must verify and leave no restore folder.
- `test_property_subprocess_args.py` passes generated arguments through `run_command`, many per process, and asserts a Python child receives them exactly and that no injected command creates its marker file. NUL and lone surrogates are left out because the operating system cannot pass them.
- `test_property_redaction.py` gives `redact` generated keys, nested values and URLs, with fake secrets built at run time. It asserts that no string survives under a sensitive key at any depth (except `secrets_audit_status` = `clean`), that no secret survives in the userinfo or in a sensitive query or fragment parameter of a whole-URL string (including invalid ports and IPv6 hosts), that documented count and status metadata is kept, and that `redact` never raises, never changes its input and gives the same result when applied twice. Its failure messages never contain the generated secret.

The redaction suite has two limits, because `redact` makes no promise there: it does not test URLs embedded in longer text, and it does not test secrets in URL path segments.

The seed is fixed, so every run generates the same cases; set `AGENT_PLATFORM_PROPERTY_SEED` to any string to try others (empty means the default). Each case has its own `random.Random` built from the seed, the property name and the case index, so it does not depend on `PYTHONHASHSEED` or on the cases before it. A failure keeps the original assertion and adds the seed, property name, index and the command that reruns the test, for example:

```sh
AGENT_PLATFORM_PROPERTY_SEED=12345 python3 -m unittest discover -s tests -k ArchivePathPropertyTests.test_safe_names_verify
```

To repeat only the failing case, call `case_rng(name, index)` under the same seed.

## Workflow

`.github/workflows/check.yml` runs `sh scripts/check.sh` on every push to `main` and every pull request against `main`, on Ubuntu with Python 3.11 and 3.13. It installs the dev tools with `python -m pip install -e ".[dev]"` so the coverage, lint, format, type, SBOM and dependency audit stages run instead of failing on a missing module. Checkout is shallow; when the clone is shallow and has no merge base with the diff base, `scripts/check.sh` fetches the full history of `main` from `origin` (`git fetch --unshallow`) so `origin/main` and the merge base exist for the diff coverage gate. This keeps the workflow file unchanged. The workflow token is read-only (`permissions: contents: read`), checkout does not keep the token in the clone (`persist-credentials: false`), and each action is pinned to a full commit SHA with the release tag in a comment. The workflow downloads gitleaks v8.21.2, checks the archive's SHA-256 before extracting it, and deletes the archive before the scan. `tests/test_docs_ci.py` checks these properties, so a change to the workflow that drops one fails the unit tests.

To bump an action, resolve the new tag to its commit (`gh api repos/actions/checkout/git/ref/tags/v4.4.0 --jq .object.sha`; for an annotated tag, follow `.object.url` to the commit) and update both the SHA and the comment.

The job is named `check` in each matrix leg (`check (3.11)` and `check (3.13)`). Both are required status checks on `main` through the repository ruleset "main: require check" (2026-12-17, #89). The ruleset has no other rules.

## Schema validation

`scripts/check_inventories.py` validates every committed `inventories/**/*.json` against a JSON Schema in `schemas/`, besides its leak and redaction checks. `schemas/inventory.schema.json` describes the collector output (`schema_version` `1.1`, and still accepts `1.0` evidence), `schemas/backup-manifest.schema.json` the backup `manifest.json` (`schema_version` `1.2`), and `schemas/evidence.schema.json` the hand-written validation, preflight and certification records, which only need a non-empty `schema_version` and one date member (`validated_on`, `collected_on`, `collected_at` or `captured`). A file named `manifest.json`, or with a manifest-only top-level member (`archive_sha256`, `checksum_file`, `file_metadata`, `symlink_policy`, `restore_verified`), is checked as a backup manifest; a file named `latest.json`, or with a collector-only member (`providers`, `installations`, `ecc`, `repositories`), as an inventory; anything else as evidence.

The validator is `src/agent_platform/schema.py`, standard library only. It implements the subset of JSON Schema draft 2020-12 that the schemas use (`type`, `properties`, `required`, `additionalProperties`, `items`, `enum`, `const`, `pattern`, `minimum`, `minLength`, `minItems`, `anyOf` and local `$ref`) and refuses a schema with any other keyword, so an unsupported keyword is never ignored. Patterns run with Python's `re.search`; a pattern-final `$` is checked as the end of input, as in ECMA-262, so write character classes such as `[0-9]` rather than `\d` and keep `$` at the end of a pattern. A schema failure is reported like the other findings, with a fixed reason such as `schema: missing required member` or `schema: wrong type` and no value; a schema file that is missing or uses an unsupported keyword fails every file of that kind with `schema unavailable`. Unit tests check that the collector's output and a real backup manifest match their schemas, so a change to either output must update its schema in the same PR.

## Later gates

These gates from MIGRATION_SPEC section 12 are still deferred (lint, type checking and the formatter now run in `scripts/check.sh`). Each one needs its own change once the tooling is chosen.

- uploading the SBOM as a CI artifact (SBOM generation runs in `scripts/check.sh` and the preparation script exists, see above; the upload waits for the owner's workflow change)
- schema validation for handoffs and task files (in `openclaw-ecc-orchestrator`; inventory output and backup manifests are validated here, see above)
- secret scanning of CI logs and artifacts (`scripts/prepare_sbom_artifact.py` does it for the check log and the SBOM once the owner's workflow change calls it)
