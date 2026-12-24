# Remote and cloud worker security review

Reviewed 2026-12-18 for issue #93. Provider and GitHub policy pages cited below were read on 2026-12-18.

## Scope

A remote or cloud worker, in this review, is a work unit executed somewhere other than the operator's Mac: the runner CLI, the unit worktree, the tests and the quality gates run on another machine. Today every orchestrator worker runs locally on the operator's Mac, and dispatch launches only the Claude and Codex coding CLIs as authors (TODO.md Backlog, "API worker"). Two things already leave the host even so. Model inference happens at the provider APIs, so prompts and file content reach Anthropic, OpenAI, Google and Groq. And two GitHub Actions workflows in this repository run on GitHub-hosted runners (see below).

This is the security review for the TODO.md Phase 8 **APPROVAL** item "Enable remote/cloud workers after security review". It enables nothing. The operator already decided on 2026-12-17 to keep remote and cloud workers off and to revisit together with Swarm (#94, #96); this review is the input for that revisit.

The orchestrator runtime lives in the separate `openclaw-ecc-orchestrator` repository, which is not part of this checkout. Everything said here about it comes from what this repository records in `MIGRATION_SPEC.md`, `TODO.md` and `USER_ACTIONS.md`, not from reading its code.

## What would run off this host

Finding: Provider-hosted cloud coding agents, such as Claude Code cloud sessions and Codex cloud tasks, would run the runner CLI, a full clone of the repository, the tests and any gates inside the provider's sandbox. The orchestrator would see only what the provider's API or CLI reports back; it could not inspect the worktree, the process set or the environment the way its local health monitor does.

Mitigation: Use a provider-hosted agent only for repositories whose full contents the operator accepts sending to that provider (see the data policy section), and only through a dispatch path that returns a branch or PR the local orchestrator then gates with its own tests and an independent reviewer. The remote result is untrusted input until those local gates pass.

Finding: GitHub-hosted Actions runners are already in use. `.github/workflows/check.yml` runs `scripts/check.sh` with a read-only token (`permissions: contents: read`), no secrets and `persist-credentials: false`. `.github/workflows/backup-review.yml` runs Claude on GitHub's runners every 30 minutes for stale PRs: it uses `secrets.CLAUDE_CODE_OAUTH_TOKEN`, its review job grants `pull-requests: write`, `issues: write` and `id-token: write`, and it limits Claude to `Read`, `Grep` and `Glob` (with `Bash`, `Edit`, `Write`, `WebFetch` and `WebSearch` disallowed). It checks out the PR head with `fetch-depth: 0`, so the whole repository history is on the runner, not just the files a unit touches. A unit's `scope.files` does not limit what a remote checkout holds.

Mitigation: Keep CI jobs secret-free and read-only, as `check.yml` is (`tests/test_docs_ci.py` enforces it). Any Actions job that runs a model keeps the backup-review pattern: pinned action SHAs, a read-only tool allowlist, no shell tool, fork PRs skipped, a job `timeout-minutes`, and only the posting step holding the token that writes. One gap: `backup-review.yml` sets `pull-requests: write`, `issues: write` and `id-token: write` at job level, so the checkout, diff and Claude steps run with them too. The diff step calls `gh pr view` and `gh pr diff` with `github.token`, which carries those scopes, though it only reads; only the posting step uses the App token Claude's action returns. Splitting the posting step into its own job would narrow that. A job that would author code on a runner needs its own review before it is added.

Finding: A second self-managed machine would run the full stack. The TODO.md Backlog names a Mac Studio only as a future Ollama-backed local runner for tier 0 and 1 units; using it, or any other machine, as a remote worker is this review's hypothetical, not a recorded plan. Such a machine would run the orchestrator or a runner agent, worktrees, tests and gates. It would need its own provider credentials and Git credentials, and it would be reached over the network.

Mitigation: Treat a second machine as a separate trust domain (MIGRATION_SPEC section 6 invariant 9): its own OpenClaw agent or gateway, its own credentials, no shared Keychain export, disk encryption, and access only over the remote-access topology the operator approves (Phase 5). Until that topology exists, it stays off.

## Credentials and scoping

Finding: Credentials today stay on the operator's Mac. `GEMINI_API_KEY` and `GROQ_API_KEY` are in the macOS login Keychain and are loaded only into the orchestrator command by `bin/with-keychain-secrets`, a script in the orchestrator repository rather than this one (USER_ACTIONS Credentials item 7). The Moonshot key was stored the same way; Kimi was retired on 2026-12-17 (#59), and removing it is #60. Claude Code uses a Max subscription sign-in and Codex uses a ChatGPT login, both interactive sign-ins tied to the operator's account. The OpenRouter key was removed from the Keychain when OpenRouter was parked. The one credential already used off this host is the `CLAUDE_CODE_OAUTH_TOKEN` Actions secret in `backup-review.yml`, passed to the action's `claude_code_oauth_token` input. That input takes a Claude subscription OAuth token rather than an API key, so PR diffs reviewed there are likely processed under the consumer terms described in the data policy section; how this particular token was issued is unverified.

Finding: A remote worker would need a provider credential for its runner, a Git credential to clone and push its branch, and possibly a GitHub token to open a PR. Copying the current credentials would break MIGRATION_SPEC section 6 invariant 4 (no secret value in prompts, logs or model-visible configuration) on any host the operator does not control, and invariant 5 (credentials scoped to their provider and agent) if one key served several workers. Section 11 also requires exact provider scope, separate production and test credentials, least privilege, no inheritance of unrelated credentials by worker processes, and rotation.

Mitigation: Issue a separate credential per provider and per remote worker, so one can be revoked without touching the others. Use short-lived, repository-scoped GitHub tokens (a GitHub App installation token or a fine-grained token limited to the one repository) that can push only unit branches and never `main`; the existing ruleset that requires `check` on `main` stays in force. Never copy an interactive subscription sign-in (the Claude Max session or the ChatGPT login) to a shared or remote host; a remote worker uses a credential issued for it. Work units keep `capabilities.secrets: []` unless the operator approves a named secret for that unit, and only the operator enters, rotates or revokes credentials (section 11).

Mitigation: Keep the `CLAUDE_CODE_OAUTH_TOKEN` secret limited to `backup-review.yml`, reachable only from the `claude` step, and rotate it whenever the subscription sign-in changes. It is a token issued for that workflow, not a copied interactive session, so it is the one recorded exception to the rule above. Operator action: confirm which account issued it, and either accept the consumer terms for reviewed PR diffs or replace it with a commercial credential.

## Network egress

Finding: A local worker reaches the provider APIs, GitHub and package indexes from the operator's network. A remote worker would make the same calls from someone else's network: provider-hosted agents from the provider's sandbox, Actions jobs from GitHub's runners (`check.yml` already downloads gitleaks and installs pip packages), and a second machine from wherever it sits. The work unit's `capabilities.network` flag records whether a unit needs the network, but on a local runner it is a policy flag the orchestrator checks; nothing on a remote host enforces it unless that host is configured to.

Mitigation: Map `capabilities.network: false` to a remote placement that actually blocks egress (a provider sandbox with network disabled, or a host firewall), and refuse to place a unit remotely when that cannot be enforced. For units that need the network, use an allowlist: the one provider API the runner uses, `github.com` and its API, and the package index, with downloads pinned by checksum or version as `check.yml` does for gitleaks.

## Repository content and provider data policies

Finding: Content leaves the host in two different ways. Content sent to model providers is what the runner puts in prompts: unit-scoped files, diffs, test output, `AGENTS.md` and other instruction files, and in `backup-review.yml` the full PR diff and any file Claude chooses to read from the checkout. Content present on a remote checkout is wider: a provider-hosted agent or an Actions runner holds the whole repository, and `backup-review.yml` fetches the full history (`fetch-depth: 0`). This repository is public on GitHub (although MIGRATION_SPEC section 4.1 still describes it as private), so its contents are already visible; the risk is larger for private application repositories added in Phase 8 (#92).

Mitigation: Before a repository may use any remote placement, record whether its full history may reside with GitHub's runners and with the chosen model provider. Keep secrets, `.env` files and private evidence out of every repository (AGENTS.md Safety rules, gitleaks in `scripts/check.sh`), because a remote checkout includes everything committed.

Finding: GitHub Actions stores what jobs produce. Workflow logs and artifacts are kept 90 days by default, adjustable to 1 to 90 days for public repositories and up to 400 days for private ones (https://docs.github.com/en/organizations/managing-organization-settings/configuring-the-retention-period-for-github-actions-artifacts-and-logs-in-your-organization, read 2026-12-18). Caches are readable by anyone who can open a pull request, including from a fork targeting the base branch, and GitHub advises against storing access tokens or login credentials in cache paths (https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching, read 2026-12-18). Neither workflow here uses a cache, and `backup-review.yml` uploads no artifact. `check.yml` uploads none until the owner applies the lines in `HANDOFF_TO_CLAUDE.md`; after that it uploads only the SBOM that `scripts/prepare_sbom_artifact.py` cleaned of local paths and scanned for secrets. Retention of repository content held on GitHub-hosted runner disks after a job ends is unverified.

Mitigation: Keep model output, prompts and diffs out of Actions logs except the posted review, upload no artifacts that hold repository content or credentials, and use no cache in a job that holds a secret. Operator action: set the repository's Actions log and artifact retention to the shortest period that still allows debugging, and confirm GitHub's runner data handling if a private repository is added.

Finding: Anthropic (Claude). For commercial products, including the Anthropic API, inputs and outputs are not used for training by default (https://privacy.claude.com/en/articles/7996868-is-my-data-used-for-model-training, read 2026-12-18), and API inputs and outputs are deleted from the backend within 30 days, with exceptions for zero data retention agreements, Usage Policy enforcement and legal requirements (https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data, read 2026-12-18). Claude Code here runs on a consumer Max subscription, and consumer chats and coding sessions are used for training when the user allows it in settings or a session is flagged for safety review (https://privacy.claude.com/en/articles/10023580-is-my-data-used-for-model-training, read 2026-12-18). The default retention for consumer sessions the user does not delete is unverified: the retention page read on 2026-12-18 did not state it (https://privacy.claude.com/en/articles/10023548-how-long-do-you-store-my-data).

Mitigation: Operator action: confirm the Max account's model-improvement setting is off and confirm the consumer retention period. Run any remote Claude worker under a commercial or API credential issued for it, not the consumer sign-in.

Finding: OpenAI (Codex). Data sent to the OpenAI API is not used for training unless the customer opts in, and abuse monitoring logs that can include prompts and responses are kept up to 30 days by default (https://platform.openai.com/docs/guides/your-data, read 2026-12-18). Codex here runs on a personal ChatGPT plan: for Free, Plus and Pro, OpenAI may use content to train its models unless the user opts out, the ChatGPT training preference applies to Codex tasks, and feedback such as a thumbs rating can still send the conversation for training after an opt-out (https://help.openai.com/en/articles/5722486-how-your-data-is-used-to-improve-model-performance, read 2026-12-18). The retention period for Codex cloud tasks on a personal plan is unverified.

Mitigation: Operator action: confirm "Improve the model for everyone" is off for the ChatGPT account used by Codex, and confirm Codex cloud task retention before any Codex cloud placement. Direct OpenAI API coding stays disabled unless an API-only use is documented (MIGRATION_SPEC 9.5).

Finding: Google (Gemini API). On paid services, including the paid quota of the Gemini API reached through a Cloud project with active billing, Google does not use prompts or responses to improve its products, but logs them for a limited period for abuse detection and legal disclosures; free use of the Gemini API is not a paid service under these terms (https://ai.google.dev/gemini-api/terms, read 2026-12-18). Whether the stored `GEMINI_API_KEY` belongs to a billed Cloud project, and so which terms apply, is unverified.

Mitigation: Operator action: confirm the Gemini key's project has active billing. Until that is confirmed, treat Gemini as free tier and send it only content the operator would accept being used to improve Google's products.

Finding: Groq. Groq does not retain inference inputs and outputs by default; it may log them for up to 30 days for reliability troubleshooting or abuse investigation, and every customer may enable zero data retention in its data controls; stored data is in US GCP buckets (https://console.groq.com/docs/your-data, read 2026-12-18). Groq's training use of customer data is not stated on that page and is unverified. The key in use is on the free tier.

Mitigation: Operator action: enable zero data retention in Groq's data controls and confirm the training policy. Groq stays limited to low-risk work and never alone on high-risk code (MIGRATION_SPEC 9.5).

Finding: Moonshot (Kimi). Moonshot states that it does not use enterprise customer data to train models by default and offers zero data retention to enterprise customers on request (https://platform.kimi.ai/docs/guide/zero-data-retention, read 2026-12-18). Whether the account used here is an enterprise account, and the policy for a non-enterprise account, is unverified. Kimi was retired on 2026-12-17 (#59).

Mitigation: Do not place any remote worker on Kimi. Operator action: finish removing the Moonshot key (#60).

Finding: OpenRouter (parked). OpenRouter routes to many providers, each with its own data policy; account settings can refuse providers that may train on prompts and can enforce zero data retention routing, but that setting "has no bearing on OpenRouter's own policies" (https://openrouter.ai/docs/guides/privacy/provider-logging, read 2026-12-18). OpenRouter's own handling of source code is unverified here, and AGENTS.md forbids guessing it.

Mitigation: OpenRouter stays parked with its adapter gated off (`policy_not_approved`). Never route sensitive code to arbitrary or free models (MIGRATION_SPEC 9.5). Reopening it needs operator-approved pinned models and a written data policy (USER_ACTIONS Credentials item 3) before any remote use is considered.

## Cancellation and cleanup

Finding: The local cancellation model is recorded in TODO.md Phase 4. Runners and gates run in their own process group with a minimal environment allowlist; health monitoring checks group CPU, output, stream events, the worktree and the process set every 120 seconds and cancels only after 5 flat checks, with reason `hung`, by killing the process group; `budget.minutes` is advisory and raises `long_running` attention. Worktree cleanup refuses to remove unique work unless it is bundled (MIGRATION_SPEC section 6 invariant 8).

Finding: None of this reaches a remote worker. A process-group kill signals local processes only; the orchestrator cannot see a provider sandbox's CPU or process set, so the `hung` check has nothing to measure, and an advisory budget has no effect on a job it does not host. A remote worker that is lost or ignored keeps running, keeps spending and may keep pushing.

Mitigation: Require a cancel path the orchestrator can call and then verify for each placement before enabling it: the provider's task cancel control for provider-hosted agents, Actions run cancellation through the API (with `timeout-minutes` on every job and a `concurrency` group, as `backup-review.yml` has) for GitHub runners, and a remote process-group kill over the approved channel for a second machine. The orchestrator must confirm the cancel took effect (the task or run reports stopped) before it marks the unit cancelled. Every remote placement also gets a hard timeout enforced by the remote side, not only the advisory budget.

Mitigation: Clean up remotely after every unit, without deleting unique work: delete or archive the remote unit branch only after its commits are merged or bundled locally (invariant 8), end provider environments and sessions, revoke or let expire the unit's short-lived tokens, and remove cached checkouts on a second machine. Record each cleanup step in the unit's handoff so a reassigned unit does not inherit a live remote job.

## Recommendation

Recommendation: Keep remote and cloud workers off, as the operator decided on 2026-12-17 (#94). The existing GitHub Actions use may continue: `check.yml` (no secrets, read-only token) unchanged, and `backup-review.yml` (read-only Claude review with pinned actions and a timeout) once the operator confirms its token and accepts the terms its PR diffs fall under. In this review's judgment, when the revisit comes, the lowest-risk first step is a second self-managed machine under the credential, egress, cancellation and cleanup mitigations above, because it keeps repository content off third-party sandboxes. Provider-hosted cloud agents come after that, only for repositories whose full contents the operator accepts sending to that provider, and only after the matching data policy items below are confirmed. Code-authoring Actions jobs need their own review.

Enabling any placement stays an operator **APPROVAL** in TODO.md Phase 8. The remote-access topology is an operator decision this review does not make: MIGRATION_SPEC Phase 5 keeps remote access loopback-only until a separate Tailscale/TLS review passes, and USER_ACTIONS Multiplayer policy item 4 asks the operator whether remote access is required and which topology to approve. The pilot approval (#72) comes first: issue #93 lists it as a dependency.

Operator actions:

- [ ] Approve the pilot and wider rollout (#72) before revisiting remote workers.
- [ ] Decide whether remote access is required and, if so, approve a Tailscale/TLS topology (USER_ACTIONS Multiplayer policy item 4, #65).
- [ ] Confirm the Claude Max model-improvement setting is off and the consumer retention period.
- [ ] Confirm the ChatGPT training opt-out for Codex and the Codex cloud task retention period.
- [ ] Confirm whether the Gemini key's project has active billing.
- [ ] Enable Groq zero data retention and confirm Groq's training policy.
- [ ] Finish removing the Moonshot key (#60).
- [ ] Confirm which account issued the `CLAUDE_CODE_OAUTH_TOKEN` secret and accept or replace it.
- [ ] Set Actions log and artifact retention for this repository to the shortest useful period.
- [ ] For each placement you later enable, issue per-worker credentials and short-lived repository-scoped GitHub tokens, and record the approval in TODO.md Phase 8.
