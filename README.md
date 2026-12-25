![Agent Control Plane Infrastructure: three repository commands write sanitized evidence that the operator reviews, inside a set of safety gates](docs/assets/readme-header.svg)

<p align="center">
  <a href="https://github.com/kennylhilljr/agent-control-plane-infra/actions/workflows/check.yml"><img alt="check workflow" src="https://github.com/kennylhilljr/agent-control-plane-infra/actions/workflows/check.yml/badge.svg"></a>
  <a href="pyproject.toml"><img alt="Python 3.11.4+" src="https://img.shields.io/badge/Python-3.11.4%2B-3776AB?style=flat-square&logo=python&logoColor=white"></a>
  <img alt="Runtime dependencies: Python standard library" src="https://img.shields.io/badge/runtime%20dependencies-standard%20library-0F172A?style=flat-square">
  <img alt="Bots: claude-dev-gh, codex-dev-gh, claude-pr-gh, codex-pr-gh and openclaw-ops-assist" src="https://img.shields.io/badge/bots-claude--dev--gh%20%C2%B7%20codex--dev--gh%20%C2%B7%20claude--pr--gh%20%C2%B7%20codex--pr--gh%20%C2%B7%20openclaw--ops--assist-5F72F6?style=flat-square">
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/github/license/kennylhilljr/agent-control-plane-infra?style=flat-square"></a>
</p>

# Agent Control Plane Infrastructure

AI coding agents change a lot of code quickly, which is useful until one of them changes the wrong thing. This repository holds the plan for running a team of agents safely, plus the tools that make each risky step checkable and reversible.

The platform it supports is the successor to Agent-Engineers, a large custom system whose integrations had gone stale and which is now archived. The replacement uses maintained parts. OpenClaw handles sessions, approvals and the operator UI. ECC supplies shared skills, roles and review rules. Native coding tools such as Claude Code and Codex edit the repositories. Cheaper models such as Gemini Flash and Groq take small, low-risk jobs, and the router picks the cheapest model that can do each one. Every change lands through a Git branch, its own worktree and a pull request.

This repository does not run agents, dispatch work or hold credentials. The runtime lives in [openclaw-ecc-orchestrator](https://github.com/kennylhilljr/openclaw-ecc-orchestrator). What you find here:

- the migration plan ([`MIGRATION_SPEC.md`](MIGRATION_SPEC.md)) and the ledger that tracks it ([`TODO.md`](TODO.md));
- runbooks for daily operation, incidents, backup, restore and upgrade;
- three commands: a sanitized inventory, a verified backup of OpenClaw state, and a check that retired credentials stopped working;
- committed evidence (validation reports, runner certifications, pilot results) under [`inventories/`](inventories/), with a checker that blocks leaks.

[Status](#where-the-project-stands) · [Versions](#versions) · [How the pieces fit](#how-the-pieces-fit) · [Try it](#try-it) · [Safety rules](#safety-rules) · [Runbooks](#runbooks) · [Contributing](#contributing-and-checks)

## Who should read what

| You are | Start with |
| --- | --- |
| The owner or an operator | [`USER_ACTIONS.md`](USER_ACTIONS.md) for decisions waiting on you, then the [runbooks](#runbooks). |
| A reviewer or stakeholder | [Where the project stands](#where-the-project-stands), then [`docs/definition-of-done.md`](docs/definition-of-done.md). |
| A contributor or coding agent | [`AGENTS.md`](AGENTS.md), then [Contributing and checks](#contributing-and-checks). |
| Looking for the design | [`MIGRATION_SPEC.md`](MIGRATION_SPEC.md) and [`docs/TEAM-DELIVERY-v8.md`](docs/TEAM-DELIVERY-v8.md). |

## Where the project stands

As of 2026-12-24, the migration is not finished. The plan has 15 completion conditions. The last check, on 2026-12-24, found 5 met, 6 partly met and 4 not met ([`docs/definition-of-done.md`](docs/definition-of-done.md)). It used committed evidence only and made no live checks.

The spec ([`MIGRATION_SPEC.md`](MIGRATION_SPEC.md), created 2026-09-23) still carries the status line "Draft for implementation". The owner approved it for implementation, and the delivery rules in [TEAM-DELIVERY v8](docs/TEAM-DELIVERY-v8.md) were approved on 2026-10-29, so treat the spec as the working plan. Two parts are out of date: the section 3 table of installed versions, which dates from the start of the migration, and its references to Kimi, which was retired on 2026-12-17. Changes to the spec wait for the owner, so the status line has not been updated.

| Phase | State |
| --- | --- |
| 0. Preserve and inventory | Done, except the secret scan of the legacy repository, which waits on credential rotation (#57, #79). |
| 1. OpenClaw 2.0 upgrade | 2026.9.6 is validated. The Gateway now runs 2026.11.3, which failed validation and is not accepted (#117). |
| 2. ECC installation | Installed through the native plugin path for Claude and Codex, version 2.2.2. |
| 3. Runner certification | Done. Claude, Codex, Gemini and Groq are certified and recertified weekly. Kimi is retired. |
| 4. Orchestrator runtime | Built in [openclaw-ecc-orchestrator](https://github.com/kennylhilljr/openclaw-ecc-orchestrator). A few items are still in progress. |
| 5. Agents and multiplayer | Roster and approval rights are decided. Operator identities, spending limits, fallbacks, audit checks and remote access are open. |
| 6. Pilot (Research MCP v2) | The first milestone is complete (23 of 23 units merged). The second has stalled at 5 of 31. The report of 2026-12-18 shows 3 of 7 targets missed. Rollout approval is open (#72). |
| 7. Retire Agent-Engineers | GitHub shows the repository archived. The dependency report is done (#74). Daemon shutdown (#77, #78), credential rotation (#79) and removal from routing and documentation (#81) are open. |
| 8. Production readiness | Runbooks, weekly recertification, the CI gates and property-based tests are done. The SBOM preparation script exists, and the upload waits for the owner's workflow change. Adding application repositories (#92) is open. |

The ledger counts 67 items done, 10 in progress, 4 blocked and 19 not started, with 14 open issues. Decisions waiting on the owner include rotating the credentials found in the legacy repository (#79), accepting or rolling back OpenClaw 2026.11.3 (#117), approving the pilot corrections (#72) and revoking the retired Kimi key at the provider. [`USER_ACTIONS.md`](USER_ACTIONS.md) has the full list.

## Versions

| Item | Version | Where to confirm |
| --- | --- | --- |
| This package | 0.1.0 | [`pyproject.toml`](pyproject.toml) |
| Python | 3.11.4 or newer. CI runs 3.11 and 3.13. | [`pyproject.toml`](pyproject.toml), [`.github/workflows/check.yml`](.github/workflows/check.yml) |
| OpenClaw | 2026.9.6 accepted. 2026.11.3 is running and not accepted. | [`inventories/openclaw-2026.9.6-validation.json`](inventories/openclaw-2026.9.6-validation.json), [`inventories/openclaw-2026.11.3-validation.json`](inventories/openclaw-2026.11.3-validation.json) |
| ECC | 2.2.2 | [`inventories/ecc-2.2.2-verification-2026-12-18.json`](inventories/ecc-2.2.2-verification-2026-12-18.json) |
| Claude Code | 2.1.322, certified 2026-12-19 | [`inventories/runner-certification-2026-12-19.json`](inventories/runner-certification-2026-12-19.json) |
| Codex | codex-cli 0.169.1, certified 2026-12-19 | same file |
| Delivery rules | TEAM-DELIVERY v8, approved 2026-10-29 | [`docs/TEAM-DELIVERY-v8.md`](docs/TEAM-DELIVERY-v8.md) |
| Evidence formats | Backup manifest 1.2, inventory 1.1, retirement evidence 1.0 | [`schemas/`](schemas/) |

Runner versions change as the tools update. The weekly recertification writes the current ones to a new file in [`inventories/`](inventories/).

## How the pieces fit

```mermaid
flowchart LR
    subgraph infra["This repository"]
        SPEC["Spec, ledger, runbooks"]
        TOOLS["inventory, backup, retirement check"]
    end
    subgraph runtime["Agent runtime"]
        IWB["issue-worker-bots"] --> ORCH["openclaw-ecc-orchestrator"]
        ORCH --> GATES["Worktrees, gates, merge queue"]
        GATES --> PR["GitHub pull requests"]
        PRB["pr-review-bots"] --> PR
    end
    OC["OpenClaw Gateway and Control UI"] <-->|events and approvals| ORCH
    SKILLS["skills-catalog"] --> IWB
    ECC["ECC rules and skills"] --> ORCH
    SPEC -. defines .-> runtime
    TOOLS -->|backs up state| OC
```

| Repository | Role | State |
| --- | --- | --- |
| [agent-control-plane-infra](https://github.com/kennylhilljr/agent-control-plane-infra) | This repository: plan, runbooks, evidence and three commands | In use |
| [openclaw-ecc-orchestrator](https://github.com/kennylhilljr/openclaw-ecc-orchestrator) | Runs plans in isolated worktrees with gates, approvals and a merge queue, and ships the OpenClaw plugin | In use |
| [ecc-customization](https://github.com/kennylhilljr/ecc-customization) | Local setup, project templates and the `bin/ecc` wrapper | In use |
| [issue-worker-bots](https://github.com/kennylhilljr/issue-worker-bots) | GitHub App bots that pick up issues, plan the work and open pull requests | In use |
| [pr-review-bots](https://github.com/kennylhilljr/pr-review-bots) | Two-model pull request review with P0 to P3 findings and merge gating | In use |
| [skills-catalog](https://github.com/kennylhilljr/skills-catalog) | Shared, de-duplicated agent skills | In use |
| [research-mcp](https://github.com/kennylhilljr/research-mcp) | Research MCP v2, the pilot project | Pilot, first milestone complete |
| [my-research-mcp-server](https://github.com/kennylhilljr/my-research-mcp-server) | Research MCP v1 | Legacy, read-only |

The earlier platform, [Agent-Engineers](https://github.com/kennylhilljr/Agent-Engineers), is archived on GitHub, and some of its shutdown steps are still open.

## Try it

You need Python 3.11.4 or newer. Nothing else is required to run the commands.

```bash
git clone https://github.com/kennylhilljr/agent-control-plane-infra.git
cd agent-control-plane-infra
python3 --version              # 3.11.4 or newer
./bin/agent-platform --help    # lists inventory, backup and retire-agent-engineers
python3 -m unittest discover -s tests
```

Preview a backup of a throwaway folder. A dry run lists what would be archived and creates nothing:

```bash
demo="$(mktemp -d)"
mkdir "$demo/state" "$demo/backups"
chmod 700 "$demo/backups"
echo hello > "$demo/state/example.txt"

./bin/agent-platform backup --source "$demo/state" --backup-dir "$demo/backups" --dry-run --json
```

The result shows `"ok": true` and `"changed": false`, and the `backups` folder is still empty afterward.

Run `inventory` and the real `backup` only on the host they describe, and send the inventory to a file outside the repository (`--output "$HOME/inventory.json"`). With no `--output`, `inventory` overwrites the tracked `inventories/latest.json`. To see the report without writing any file, use `inventory --dry-run`.

## The three commands

| Command | What it does | Full details |
| --- | --- | --- |
| `inventory` | Records host, runner, provider, OpenClaw, ECC and Git metadata. It never reads credential values, prompts, messages or file contents. Providers show only a yes or no for `credential_configured`. | [Inventory](docs/cli-reference.md#inventory) |
| `backup` | Creates an owner-only checkpoint of OpenClaw state with SHA-256 checksums, restores it into a disposable folder to prove it works, and can encrypt it with age (`--encrypt-to`). | [Backup](docs/cli-reference.md#backup) |
| `retire-agent-engineers verify` | Operator host only. Checks that each retired credential is rejected, its replacement works, and no active consumer remains. | [Retirement check](docs/cli-reference.md#retire-agent-engineers-verify) |

Every command prints a JSON result envelope (`ok`, `operation`, `changed`, `checks`, `warnings`, `required_user_actions`, `rollback_checkpoint`). The [command reference](docs/cli-reference.md) lists every option.

## Safety rules

- No tool here prints, logs or commits a credential value. A report that would contain one is refused.
- Dry run first. Every command that changes anything has a dry run or preflight and a rollback path, and nothing here restores, upgrades or deletes data by itself.
- Backups are owner-only, skip symbolic links, and are checked by a real restore before success is reported. An unencrypted backup into a synchronized or network folder is refused unless you pass `--allow-unencrypted`.
- The owner approves secret access, network access, destructive file operations, database migrations, force pushes and deployments. A bot may merge a low-risk change whose CI is green. The [operator runbook](docs/runbooks/operator.md) has the full table.
- The legacy Agent-Engineers repository is read-only.
- Inventory output is redacted, and a committed-evidence checker blocks credential shapes and home-folder paths. Treat a generated report as sensitive until you have read it, because paths and machine layout can still show.

The invariants behind these rules are in section 6 of [`MIGRATION_SPEC.md`](MIGRATION_SPEC.md).

## Runbooks

- [`docs/runbooks/operator.md`](docs/runbooks/operator.md): roles, approvals by role, daily checks, the weekly runner recertification and where alerts arrive.
- [`docs/runbooks/incident.md`](docs/runbooks/incident.md): leaked secret, runaway cost, Gateway down, bad merge and stuck run, each with detection, first action, who approves and rollback.
- [`docs/runbooks/backup.md`](docs/runbooks/backup.md): quiesce the Gateway, create and check a checkpoint, and record it.
- [`docs/runbooks/restore.md`](docs/runbooks/restore.md): verify a checkpoint, restore it into a new empty folder, check it with an isolated Gateway, and promote it with operator approval.
- [`docs/runbooks/upgrade.md`](docs/runbooks/upgrade.md): OpenClaw upgrade with preflight, backup, an approved version, the Phase 1 gate checks, evidence and rollback.

## Repository layout

```text
.
├── bin/agent-platform              # Wrapper that runs the CLI from src/
├── src/agent_platform/
│   ├── cli.py                      # Argument parsing and JSON envelopes
│   ├── inventory.py                # Sanitized host and tool discovery, redaction
│   ├── backup.py                   # Checkpoint creation and restore verification
│   ├── retirement.py               # retire-agent-engineers verify
│   └── schema.py                   # JSON Schema subset validator (standard library)
├── schemas/                        # JSON Schemas for inventory, backup manifest and other evidence
├── scripts/
│   ├── check.sh                    # The single check command
│   ├── check_inventories.py        # Leak and schema checker for inventories/
│   ├── check_sbom.py               # SBOM validator
│   ├── coverage_gate.py            # Diff coverage and non-decreasing coverage gates
│   ├── prepare_sbom_artifact.py    # Cleans, scans and copies the SBOM for upload
│   └── scan_agent_engineers_deps.py  # Read-only dependency scan for Phase 7
├── tests/                          # unittest suite, including tests/adversarial/
├── inventories/                    # Sanitized evidence committed to Git
├── docs/
│   ├── cli-reference.md            # Every command and option
│   ├── ci.md                       # What scripts/check.sh and CI run
│   ├── definition-of-done.md       # The 15 completion conditions against evidence
│   ├── TEAM-DELIVERY-v8.md         # Delivery rules (v1 to v7 are in docs/specs/)
│   ├── pilot-report-research-mcp.md  # Pilot results
│   ├── agent-engineers-extract.md  # Concepts kept from Agent-Engineers
│   ├── runbooks/                   # Operator, incident, backup, restore, upgrade
│   ├── security/                   # Remote worker security notes
│   ├── templates/                  # Run-guide template
│   └── assets/                     # README header
├── .github/                        # CI workflow, backup PR review workflow, Dependabot
├── githooks/pre-push               # Optional hook that runs scripts/check.sh
├── AGENTS.md                       # Rules for coding agents (CLAUDE.md imports it)
├── MIGRATION_SPEC.md               # Target design and safety invariants
├── TODO.md                         # Phase ledger
├── USER_ACTIONS.md                 # Decisions that need the operator
├── HANDOFF_TO_CLAUDE.md            # Short current handoff for the next agent
└── pyproject.toml                  # Python floor, dev extra, ruff, mypy and coverage settings
```

## Contributing and checks

Read [`AGENTS.md`](AGENTS.md) first. It lists the review rules that bots apply to every pull request. Work on a branch and open a pull request, never push to `main`. Changes to the spec, the safety invariants or `USER_ACTIONS.md` wait for the owner.

Run the single check command before you open a pull request:

```bash
python3 -m venv .venv && . .venv/bin/activate
python3 -m pip install -e ".[dev]"
sh scripts/check.sh
```

It runs the unit tests, coverage gates (80 percent floor, 80 percent diff coverage, no drop from the baseline), ruff lint and format, strict mypy, an SBOM check, a dependency audit, shell syntax checks, the inventory checker and a gitleaks secret scan. The gitleaks stage fails when gitleaks is not installed, unless you set `ALLOW_NO_GITLEAKS=1`. [`docs/ci.md`](docs/ci.md) describes each stage. To run it before every push, enable the hook with `git config core.hooksPath githooks`.

Add a regression test for every new inventory field, redaction case, archive rule and file system behavior. A change to the inventory output or the backup manifest updates its schema in `schemas/` in the same pull request. Do not commit backups, `.env` files, OpenClaw state or unsanitized machine state.

## Troubleshooting

### `PermissionError: Backup root must not grant group/other access`

Restrict the backup folder, then retry:

```bash
chmod 700 "$HOME/AgentPlatformBackups"
```

### `OpenClaw state directory not found`

Pass the state folder explicitly:

```bash
./bin/agent-platform backup --source /path/to/.openclaw --backup-dir /secure/backups --dry-run --json
```

### A runner shows `missing`, `timeout` or `error` in the inventory

The collector runs each discovered tool with `--version` and a five-second timeout. Confirm the tool is on `PATH` and that its version command finishes without a prompt. A missing optional runner does not stop the inventory.

## License

Released under the [MIT License](LICENSE).
