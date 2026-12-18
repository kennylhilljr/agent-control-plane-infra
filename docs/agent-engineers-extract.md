# Agent-Engineers concept extract

`MIGRATION_SPEC.md` Phase 7 keeps only five kinds of idea from the legacy
Agent-Engineers platform before it is archived: routing decision concepts,
provider fallback intent, audit record fields, useful role prompts after
review, and budget-policy ideas. This page lists each concept found, in our
own words, and records what happens to it.

## Sources and method

- Agent-Engineers was read at commit `84b111e` (its `HEAD`;
  uncommitted changes in the working tree were ignored), without changing it. No `.env` file and
  none of the files with gitleaks findings were opened.
- Files read: `agents/model_routing.py`, `agents/routing_metadata.py`,
  `agents/definitions.py` (cost-cap section), `daemon/ticket_router.py`,
  `bridges/multi_provider.py`, `dashboard/provider_bridge.py`,
  `audit/models.py`, `audit/events.py`, `audit/integration.py`, `audit/routes.py`,
  `analytics/cost_optimizer.py` and the role prompts under `prompts/`.
- "Covered" paths point into `openclaw-ecc-orchestrator` at commit `d8a542e`
  (its `main` when this page was written).
- Prompts are described by role and idea only; no prompt text is quoted.
  The pull request review of this page is the review that
  `MIGRATION_SPEC.md` asks for before prompts are extracted.

## Status values

- **adopted**: worth keeping and not yet in the orchestrator. The row is a
  proposal for `openclaw-ecc-orchestrator`; nothing in this repository
  implements it.
- **covered**: the orchestrator already does this; the last column names the
  file.
- **dropped**: not carried forward; the last column gives the reason.

## 1. Routing decision concepts

| Concept | Agent-Engineers source | Summary | Status | Orchestrator file or reason |
| --- | --- | --- | --- | --- |
| Complexity score | `agents/model_routing.py` | Score a task 1 to 10 from keyword hits, modules touched, lines and files changed, and a planner hint. | covered | `src/openclaw_ecc_orchestrator/routing/classify.py` (signal points and tier thresholds) |
| Sensitive-area signals | `agents/model_routing.py`, `daemon/ticket_router.py` | Work touching auth, security or database code raises the model tier. | covered | `src/openclaw_ecc_orchestrator/routing/classify.py` (security and database signals from declared traits and path tokens; an architecture signal from declared traits and contract, interface or protocol paths). Agent-Engineers also matched words in the free-text task description and treated the generic `architecture/`, `core/` and `billing/` directories as sensitive; those parts are dropped as too generic, and a repository lists such paths in `policy.high_risk_paths` when they matter. |
| Migration paths listed as high risk force the strong tier | `agents/model_routing.py` | A diff that touches migration files goes to the top model. | covered | `src/openclaw_ecc_orchestrator/routing/classify.py`: a path matching `policy.high_risk_paths` (the example policy lists `migrations/**`) forces risk high, which sets a Tier 2 floor. |
| Schema or migration paths get the strong reviewer | `agents/model_routing.py` | Any PR touching migration, schema, alembic or flyway paths is reviewed by the top model. | covered | `src/openclaw_ecc_orchestrator/routing/classify.py`: such paths fire the database signal, which sets `review_tier` to Tier 2. The author tier stays at the score (Tier 1) unless the path is also in `policy.high_risk_paths`. |
| Cheapest tier that fits | `daemon/ticket_router.py` | Default to the mid tier and escalate only on signals. | covered | `src/openclaw_ecc_orchestrator/routing/selection.py` (cheapest eligible certified runner per tier) |
| Declarative routing rules | `daemon/ticket_router.py` | Rules match labels, priority, status or a title pattern and pick a worker pool and model. | dropped | The orchestrator routes on work-unit traits, scope and risk, not on tracker labels; free-form title regexes are hard to audit. |
| Manual override label | `agents/model_routing.py` | A PR label forces the strongest reviewer. | adopted | Proposal: an operator-set routing override recorded as a reason in the routing decision. `routing.initial_tier` raises the floor per unit, but there is no per-review override today. |
| High change-ratio files | `agents/model_routing.py` | More than three files rewritten by over half count as a large change. | adopted | Proposal: add a change-ratio signal beside `large_diff` in `classify.py`; line counts alone miss rewrites of small files. |
| Reasons and score on every decision | `agents/routing_metadata.py` | Every choice stores the reason, the score and the tier chosen. | covered | `schemas/routing_decision.schema.json` (`reasons`, `signals`, `score`, `chosen_tier`, `runner`) |
| Alternatives considered | `agents/routing_metadata.py` | The record also lists the candidates that were evaluated and not chosen. | adopted | Proposal: persist the `rejected` candidates and reasons that `src/openclaw_ecc_orchestrator/routing/selection.py` already computes; the routing record written by `runs/manager.py` drops them today. |
| Process-local routing log | `agents/routing_metadata.py` | Decisions kept in an in-memory dict per session. | dropped | Lost on restart; the orchestrator persists decisions in its run store. |

## 2. Provider fallback intent

| Concept | Agent-Engineers source | Summary | Status | Orchestrator file or reason |
| --- | --- | --- | --- | --- |
| Reviewer fallback | `bridges/multi_provider.py` | Try providers in order until one answers. | covered | `src/openclaw_ecc_orchestrator/team/review.py` (tries another eligible reviewer after a provider error) and `routing/selection.py` (ordered `candidates`) |
| Implementation fallback | `bridges/multi_provider.py` | Move an author attempt to the next provider on a provider error, and record which one answered and how many attempts it took. | adopted | Proposal: when an author attempt fails for a provider reason, retry the same tier on the next eligible runner and record a fallback flag and attempt count; implementation attempts have no equivalent of the reviewer fallback today. |
| Pause before the next provider | `bridges/multi_provider.py` | Wait briefly after a rate limit before trying the next provider in the same request. | dropped | A fixed one-second pause has no effect on provider quotas; the orchestrator relies on runner eligibility instead. |
| Remember failing providers across requests | `bridges/multi_provider.py` (intent) | Stop sending work to a provider that keeps failing. | adopted | Proposal: pass the breaker into the conductor's `EscalationController` and have reviewer fallback record failures. `src/openclaw_ecc_orchestrator/routing/breaker.py` exists and `routing/selection.py` skips an open breaker, but run failures do not open it today. |
| Rate-limit detection by message text | `bridges/multi_provider.py` | Classify an error as a rate limit by searching its text for words such as quota or 429. | dropped | Brittle; the breaker counts failures without parsing provider error text. |
| Availability from configured credentials | `dashboard/provider_bridge.py` | A provider is offered only when its credential or local tool is present. | covered | `src/openclaw_ecc_orchestrator/runners/discovery.py` and `src/openclaw_ecc_orchestrator/runners/certify.py` (only certified runners are eligible) |
| Mock reply when a provider is missing | `dashboard/provider_bridge.py` | An unavailable provider returns a labelled placeholder instead of failing. | dropped | A placeholder can pass for real output; the orchestrator fails closed. |
| Free-tier-first ordering | `bridges/multi_provider.py` | Prefer free hosted tiers before paid ones. | dropped | The orchestrator orders by estimated cost per certified runner and policy-allowed providers; OpenRouter is parked. |

## 3. Audit record fields

| Concept | Agent-Engineers source | Summary | Status | Orchestrator file or reason |
| --- | --- | --- | --- | --- |
| Append-only log | `audit/models.py` | Entries are frozen; modify and delete raise an error. | covered | `src/openclaw_ecc_orchestrator/runs/store.py` (append-only `events.jsonl` with monotonic `seq`) and `src/openclaw_ecc_orchestrator/plugin/events.py` |
| Core entry fields | `audit/models.py` | Entry id, event type, affected resource, structured details and a UTC timestamp. | covered | `src/openclaw_ecc_orchestrator/runs/store.py` (`append_event`: monotonic `seq` as the id, `type`, timestamp and a `data` object; the run id is the resource). The actor field is the separate row below. |
| Actor on every entry | `audit/models.py` | Each entry names who or what caused it. | adopted | Proposal: record the acting runner or operator on every run event, so approvals and merges can be traced to a person or bot. |
| Dotted event categories | `audit/events.py` | A fixed set of event names grouped by prefix (auth, team, agent, billing), validated on write. | adopted | Proposal: a closed list of run event types validated by the store, so a typo cannot create a new event kind. |
| Spend per attempt | `agents/model_routing.py` (cost tracker) | Track spend per run and per model tier. | covered | `src/openclaw_ecc_orchestrator/routing/escalation.py` (history entry per attempt with tier, runner, model, cost and elapsed time) persisted by `runs/conductor.py` |
| Organisation id and plan-based retention | `audit/models.py` | 90 or 365 days of retention depending on the customer plan. | dropped | Multi-tenant SaaS concern; retention of the archive is decided in issue #82. |
| CSV export and cursor paging | `audit/models.py`, `audit/routes.py` | Dashboard export and pagination of entries. | dropped | Dashboard feature; the orchestrator's JSONL log is read directly. |

## 4. Useful role prompts (after review)

| Concept | Agent-Engineers source | Summary | Status | Orchestrator file or reason |
| --- | --- | --- | --- | --- |
| PR reviewer checklist | `prompts/pr_reviewer_agent_prompt.md` | Review quality, correctness, tests, architecture and docs, then give one verdict. | covered | `src/openclaw_ecc_orchestrator/team/personas.py` (`pr_reviewer` checklist, parsable verdict line) |
| Stray files block a PR | `prompts/pr_reviewer_agent_prompt.md` | Scratch, debug or generated junk files in the diff are an automatic change request. | adopted | Proposal: add a "no stray or generated files outside scope" item to the `pr_reviewer` checklist in `personas.py`. |
| Security reviewer | `prompts/security_reviewer_agent_prompt.md` | OWASP Top 10, authentication and authorisation checks, secret handling. | covered | `src/openclaw_ecc_orchestrator/team/personas.py` (`security_reviewer` checklist) |
| Audit trail completeness | `prompts/security_reviewer_agent_prompt.md` | Security review checks that sensitive actions write an audit entry. | adopted | Proposal: add an audit-logging item to the `security_reviewer` checklist (OWASP "logging failures" is listed, but not as a check that new sensitive actions are logged). |
| Architect review | `prompts/architect_agent_prompt.md` | Check module boundaries and that recorded design decisions are followed. | covered | `src/openclaw_ecc_orchestrator/team/personas.py` (`architect` checklist) |
| Architect writes ADRs | `prompts/architect_agent_prompt.md` | The architect agent drafts new architecture decision records. | dropped | The orchestrator's architect role is a reviewer that returns one verdict; drafting decision records is design work outside a unit review. |
| Designer | `prompts/designer_agent_prompt.md` | UI states, accessibility and consistency. | covered | `src/openclaw_ecc_orchestrator/team/personas.py` (`designer` checklist) |
| QA verifier | `prompts/qa_agent_prompt.md` | Run the tests and report a pass or fail. | covered | `src/openclaw_ecc_orchestrator/team/review.py` (QA verifier step) and `personas.py` (`ECC_VERIFY` verdicts) |
| QA writes tests and audits coverage | `prompts/qa_agent_prompt.md` | A separate agent writes test suites and audits coverage. | dropped | The coder writes each unit's acceptance tests, and coverage floors belong to each repository's own check script. |
| Regression check before new work | `prompts/coding_agent_prompt.md`, `prompts/orchestrator_prompt.md` | Re-verify the last finished feature before starting the next one. | dropped | Each unit's gates already run the repository's required checks before merge (`src/openclaw_ecc_orchestrator/gates/runner.py`), so a separate run before new work adds cost without new signal. |
| Pass context, do not make agents re-query | `prompts/orchestrator_prompt.md` | The orchestrator hands each agent the facts it already has. | covered | `schemas/work_unit.schema.json` (self-contained unit with scope, acceptance and description) |
| Engineering lead | `prompts/engineering_lead_agent_prompt.md` | Sprint planning, velocity, release risk. | dropped | Planning stays with the operator and the plan linter; no agent role needed. |
| Product manager | `prompts/product_manager_agent_prompt.md` | Turn requests into tickets with a complexity hint. | dropped | Work units are written and linted, not generated by a PM agent. |
| Screenshot evidence gate | `prompts/orchestrator_prompt.md`, `prompts/coding_agent_prompt.md` | No task is done without a screenshot. | dropped | Tied to one web dashboard; objective gates and tests are the evidence. |
| Tracker and chat agents | `prompts/linear_agent_prompt.md`, `prompts/jira_agent_prompt.md`, `prompts/slack_agent_prompt.md`, `prompts/github_agent_prompt.md`, `prompts/gitlab_agent_prompt.md`, `prompts/ops_agent_prompt.md` | One agent per external tool for status changes and notifications. | dropped | Integration plumbing for retired bridges (issue #77), not role knowledge. |
| Per-provider persona prompts | `prompts/chatgpt_agent_prompt.md`, `prompts/gemini_agent_prompt.md`, `prompts/groq_agent_prompt.md`, `prompts/kimi_agent_prompt.md`, `prompts/openrouter_dev_agent_prompt.md`, `prompts/windsurf_agent_prompt.md` | A prompt per model provider describing when to use it. | dropped | Provider choice belongs to routing and certification, not to prompts. |
| Knowledge base agent | `prompts/knowledge_base_agent_prompt.md` | Retrieval over project history. | dropped | Out of scope for the migration. |
| Session start and continuation scripts | `prompts/initializer_task.md`, `prompts/continuation_task.md` | Fixed start-up steps for a long-running session. | dropped | Replaced by the orchestrator's run store and durable handoffs. |

## 5. Budget-policy ideas

| Concept | Agent-Engineers source | Summary | Status | Orchestrator file or reason |
| --- | --- | --- | --- | --- |
| Cost cap per run | `agents/model_routing.py` | A dollar cap on each agent run. | covered | `schemas/work_unit.schema.json` (`budget.maximum_cost_usd`) and `src/openclaw_ecc_orchestrator/routing/escalation.py` (stop when the next attempt does not fit) |
| Early warning before the cap | `agents/model_routing.py` | Raise one alert when spend reaches 80 percent of the cap. | adopted | Proposal: emit one run event when a unit's spend crosses a configurable fraction of `budget.maximum_cost_usd`, so the operator can grant more before the unit stops. |
| Downgrade instead of stop at the cap | `agents/definitions.py` | When the cap is reached, swap the strongest model for the mid tier. | dropped | Silently weaker work; the orchestrator stops and asks for a `budget_grant` instead (`routing/escalation.py`). |
| Escalation that weighs cost | `agents/model_routing.py` | Pay for the strong model only when the task justifies it. | covered | `src/openclaw_ecc_orchestrator/routing/escalation.py` (escalate on objective failure; projected cost rule) |
| Cheap reviewer for small changes | `agents/definitions.py`, `agents/model_routing.py` | A fast, cheap reviewer variant handles small PRs; the strong reviewer is kept for large or sensitive ones. | covered | `src/openclaw_ecc_orchestrator/routing/classify.py` (review tier from size and sensitive signals) and `team/review.py` (reviewer chosen at that tier); `team/rotation.py` adds `cost_cap` and `share_cap` filters |
| Spent and remaining budget in one view | `agents/model_routing.py` (cost tracker) | Report spend, remaining budget and alert state together. | adopted | Proposal: show spend, remaining `budget.maximum_cost_usd` and the warning state in run status; the orchestrator keeps spend in its escalation history but exposes no remaining-budget field. |
| Price table and ROI estimates | `analytics/cost_optimizer.py` | Static per-tier prices, seeded random trends and ROI figures. | dropped | Simulated numbers; the orchestrator uses live catalog pricing or policy `runner_costs`. |
