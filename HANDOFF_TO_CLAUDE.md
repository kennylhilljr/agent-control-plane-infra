# Handoff to Claude: ECC + OpenClaw Agent Platform Migration

Current as of 2026-12-24. `TODO.md` is the ledger; if it and this page differ, follow the ledger.

## Where to start

Read `AGENTS.md`, then `MIGRATION_SPEC.md`, `TODO.md` and `USER_ACTIONS.md`. Read each repository's `AGENTS.md` before editing it.

## Repositories

- `agent-control-plane-infra` (this repository): plan, ledger, runbooks, evidence and CLI
- `openclaw-ecc-orchestrator`: the runtime
- `research-mcp`: the pilot project

## What is done

- Claude, Codex, Gemini and Groq passed runner certification on 2026-12-19; those certifications expire on 2026-12-26.
- The orchestrator runtime is built and the OpenClaw round trip passed on 2026-10-18. A few Phase 4 items are still in progress.
- The first pilot milestone is complete and its report is published (`docs/pilot-report-research-mcp.md`).
- Agent-Engineers is archived on GitHub (2026-12-19) and its dependency report is committed. Shutdown, rotation and removal work is still open.
- Runbooks, weekly recertification, the CI gates, property-based tests and the SBOM preparation script are in place.
- The last definition-of-done check (`docs/definition-of-done.md`) found the migration not finished.

## Open owner decisions and actions

- #63: name the human operators and their roles.
- #65: decide on remote access.
- #72: approve the pilot's platform corrections and wider rollout.
- #77, #78: disable the Agent-Engineers daemons, startup items, schedules and integrations.
- #79: rotate the migrated credentials; #107 then records the host verification.
- #117: accept or roll back OpenClaw 2026.11.3.
- #66: clear the audit findings (`USER_ACTIONS.md`, Credentials item 10).
- SBOM upload: apply the workflow lines below.
- Retired Kimi key: revoke it at the provider (`USER_ACTIONS.md`, Provider retention decisions item 3).

## Unverified without the host

- Which OpenClaw version the Gateway runs now.
- Current plugin registrations, and the real output shape of `codex plugin list --json`.
- Whether the runners recertify after 2026-12-26.
- Which Agent-Engineers consumers still run (last scanned 2026-12-20) and whether the repository is still archived.
- Whether the second pilot milestone has moved since 2026-12-18.

## Check command

Run `sh scripts/check.sh` before opening a pull request. Commit and pull request rules are in `AGENTS.md`.

## Workflow lines for the SBOM upload

These lines are for the owner to apply; agents do not edit `.github/workflows/`. They replace the last step of `.github/workflows/check.yml` (`Run checks`), and nothing follows them. `docs/ci.md` describes `scripts/prepare_sbom_artifact.py`.

```yaml
      - name: Run checks
        shell: bash
        run: |
          set -o pipefail
          sh scripts/check.sh 2>&1 | tee "$RUNNER_TEMP/check-output.log"
      - name: Prepare the SBOM for upload
        run: python3 scripts/prepare_sbom_artifact.py --log "$RUNNER_TEMP/check-output.log"
      - name: Upload the SBOM
        uses: actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02 # v4.6.2
        with:
          name: sbom-${{ matrix.python-version }}
          path: build/upload/sbom.cdx.json
          if-no-files-found: error
```

Confirm the pinned commit first. It was not checked against GitHub during planning, so do not apply the lines unless this prints the same SHA:

```bash
gh api repos/actions/upload-artifact/git/ref/tags/v4.6.2 --jq .object.sha
```

`set -o pipefail` keeps a failed check failing the job although its output goes through `tee`. `tests/test_docs_ci.py` and `tests/test_docs_remote_workers.py` accept the workflow with or without these lines and reject other steps after the checks and other upload paths. After applying them, update the sentences in `docs/ci.md` and `docs/security/remote-workers.md` that say the upload is waiting.
