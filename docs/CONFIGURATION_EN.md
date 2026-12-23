# Configuration

**English** | [简体中文](CONFIGURATION.md)

The Relay and the Multica Agent Runtime are separate trust domains. Relay variables belong to Vercel, EdgeOne, or Cloudflare Workers. Agent Runtime variables belong to the machine or Pod that executes the selected Multica Agent. Do not copy one environment wholesale into the other.

## Relay deployment environment

### Standards required before Agent approval

The native host reads private `.private/runtime/review/standards.json`, containing
`default` and lowercase `owner/repository` entries in `repositories`. Each policy
defines required `documents`, `manual_rules`, and an optional `checker: {file,
sha256}`. A checker is a reviewed copy inside the private review directory, taking
pinned base/head file contents as data. Never load executable code from the PR.
Missing configuration, dependencies, documents, complete trees or a matching
checker digest leaves the check incomplete and prevents approval.

`review_context` includes rule documents, static findings and mandatory assessments
in material coverage. `review_standards` checks readiness without voting, including
closed-PR retrospectives. Each assessment supplies `rule_id`, `status`, a concrete
`reason` and `evidence: [{path, quote}]` matching pinned-head rules and implementation.
Per-file requirements must cite every specified file. Manual statements cannot override confirmed violations. A trusted checker may mark a known template limitation with `rule=static-analysis`, `incomplete=true`, and `code=unsupported_template`. The host creates a mandatory `static_resolution:*` assessment for each limitation. Each must affirmatively explain how pinned-head rules and implementation, plus necessary macro, schema, compiled, CI or data evidence, establish the original check. `not_applicable` cannot resolve it. Ordinary parse errors, missing inputs, digest mismatches and unknown exceptions remain blocking, as do confirmed violations. Static status remains incomplete and the published approval discloses the evidence-based review. `submit_review` rechecks these conditions and the revision;
the legacy publication entry also rejects approval without host verification.

Naming, materialization and column-registration checks follow repository rules. The private host checker may classify capability limitations without weakening confirmed violations; differences from the CI version require replay verification. The Agent must separately evidence grain, test
sufficiency, CTE responsibilities, layering and deployment requirements. CI success
does not replace these assessments. Validate negative and positive cases before
updating a private checker copy and digest. Do not publish private configuration or
repository contents in this repository.

When decisive evidence remains unavailable, native `submit_review(decision="COMMENT")` publishes completed checks, the specific gap and continuation conditions. Its GitHub receipt is verified, uses a separate per-task/per-head write identity, and leaves the assignment pending for a later verdict. Slack links it as a review comment, never an approval. Internal network errors must not generate PR comments.

Configure these variables on the deployment platform. Credentials and tokens belong in its secret store. Slack IDs and service URLs are ordinary configuration values, although storing them as secrets is acceptable.

Slack IDs are comma-separated uppercase identifiers. `SLACK_TARGET_USER_IDS` and `SLACK_TARGET_SUBTEAM_IDS` may each be empty, but at least one must contain a target. Blocklists always take precedence over allowlists.

| Variable | Required | Value and source |
| --- | --- | --- |
| `SLACK_SIGNING_SECRET` | Yes | Slack App → Basic Information → App Credentials → Signing Secret. |
| `SLACK_TEAM_ID` | Yes | Slack Workspace ID, normally beginning with `T`. |
| `SLACK_TARGET_USER_IDS` | Conditional | User IDs whose explicit mention triggers the Relay. |
| `SLACK_TARGET_SUBTEAM_IDS` | Conditional | User Group IDs whose explicit mention triggers the Relay. |
| `SLACK_ALLOWED_CHANNEL_IDS` | Yes | Comma-separated Channel IDs. Use `all` only when every channel is intentionally allowed; missing or empty values prevent startup. |
| `SLACK_BLOCKED_CHANNEL_IDS` | No | Channel IDs that must never trigger, including when the allowlist is `all`. |
| `SLACK_ALLOWED_SENDER_IDS` | No | User IDs allowed to trigger. Missing or empty values mean `all`; an owner-only deployment should set the exact owner ID. |
| `SLACK_ALLOWED_USER_APP_IDS` | No | Comma-separated IDs of apps posting as users without bot identity. Empty or absent rejects these app messages. |
| `SLACK_ALLOWED_USER_BOT_GRANTS` | No | Comma-separated `USER_ID:APP_ID:BOT_ID` triples, e.g. `U2:ABOTAPP:BBOTID`. Empty or absent denies all user-bots. Each ID starts with U, A or B respectively, followed by one or more uppercase letters or digits. Malformed or empty list entries invalidate the configuration. |
| `SLACK_USER_BOT_MAX_TURNS_PER_THREAD` | No | Maximum bot-triggered turns per thread. Defaults to `2`. If set, use a positive decimal safe integer. |
| `SLACK_BLOCKED_SENDER_IDS` | No | User IDs that must never trigger. |
| `SLACK_BOT_TOKEN` | Conditional | Preferred identity for reaction add/read/remove; requires reactions:read and reactions:write. |
| `SLACK_USER_TOKEN` | Conditional | Used for reactions when Bot is not configured. |
| `SLACK_CANCEL_KEYWORDS` | No | Comma-separated whole-command words; defaults to cancel,取消. |
| `SLACK_CONTEXT_TOKEN` | Yes | User token with history scopes for the selected conversation types. The consumer uses it for bounded history/reply reads; `users:read` enables optional participant names through `users.info`. It may contain the same authorized token as the reaction credential, but configure it explicitly. |
| `SLACK_REACTION_NAME` | Yes | Slack emoji shortcode without colons, such as `eyes`. The reaction confirms Relay persistence, not Agent completion. |

The Slack App Request URL is `https://<deployment-host>/api/slack/events`. Subscribe only to message events required by the selected conversation types. Install the App in private channels when needed.

Delegated messages must retain the sender’s `user`. The app allowlist applies only when both `bot_id` and `bot_profile` are absent. A user-bot must match the exact `user`, `app_id` and `bot_id` in a single independent grant. If supplied, `bot_profile` must be an object and any `id` and `app_id` fields must match the top-level IDs. All sources reject `bot_message`, `message_changed`, `message_deleted` and any block ID beginning with `relay-delivery-`.

Existing workspace, mention, channel, sender, blocklist and task restrictions still apply. Bots cannot trigger as any target user or cancel tasks. Ingress, consumption, network recovery and Worker replies recheck current grants. Before posting, the Worker rereads the original thread and checks the author, app ID, bot ID and text. Revocation or a changed source prevents delivery.

All granted bots share one limit per Multica workspace, project, agent and Slack team, channel and thread. Redis retains thread state for 90 days from the latest save. Durable ingress skips known excess messages. The consumer enforces the limit under the thread lock, deduplicating by Slack message timestamp. It reserves a slot before writing and counts the turn once the Issue or comment is confirmed. A definite rejection releases the slot. An unknown outcome holds it until a retry verifies the original marker. Excess new bot messages stop with `bot_turn_limit_reached` and no retry. Retries of the same timestamp do not consume another turn. Humans and apps without bot identity bypass this limit.

| Variable | Required | Value and source |
| --- | --- | --- |
| `MULTICA_API_BASE_URL` | Yes | HTTPS base URL of the target Multica Server, without a path suffix, query, or fragment. |
| `MULTICA_API_TOKEN` | Yes | Dedicated Multica PAT with access to the target Workspace, Project, and Agent. |
| `MULTICA_WORKSPACE_ID` | Yes | UUID of the Workspace that owns the Relay Project. |
| `MULTICA_PROJECT_ID` | Yes | UUID of the dedicated Project in which Relay Issues are created. |
| `MULTICA_AGENT_ID` | Yes | UUID of the Agent assigned to Relay Issues. The Agent must belong to the same Workspace and be bound to a Runtime. |

The Relay calls ordinary Issue and Comment APIs. It does not require a Multica Autopilot or webhook URL.

| Variable | Required | Value and source |
| --- | --- | --- |
| `KV_REST_API_URL` | Yes | HTTPS REST URL of a Redis database dedicated to this Relay. |
| `KV_REST_API_TOKEN` | Yes | REST token for the same Redis database. |
| `QSTASH_URL` | No | QStash API base URL. Defaults to `https://qstash.upstash.io`. |
| `QSTASH_TOKEN` | Yes | QStash publish token. |
| `QSTASH_CURRENT_SIGNING_KEY` | Yes | Current signing key used to verify QStash delivery. |
| `QSTASH_NEXT_SIGNING_KEY` | Yes | Next key used for verification during rotation. |
| `RELAY_CONSUMER_URL` | Yes | Exact public URL `https://<deployment-host>/api/queue/consume`. It must match the consumer URL used for QStash delivery and signature verification. |

The Redis database must be dedicated to this Relay. It stores thread mappings, locks, and write-confirmation state. QStash stores queued Slack payloads and retries failed consumers; configure its access and retention for the sensitivity of Slack content.

Redis caches the v3 persisted boundary, latest request, and initial nearby background for 24 hours. It contains minimal delivered message text and attachment references, never attachment content or private URLs. Advance only after confirmed Multica persistence; recover expired or out-of-order state from the scoped Issue/comments. Prepared envelopes are also frozen for 24 hours. New mentions read the complete same-thread interval and retain initial background; retries reuse frozen input. Historical bodies are not rewritten, and Multica retention is independent of Redis TTL.

Context limits and presentation versions are code-owned, not new environment variables: initial nearby discussion uses 12 roots from 30 minutes, with 5 replies from each of 2 active threads; follow-ups retain the complete current-thread interval since the previous persisted mention. Upgrades require no Redis migration or Agent configuration changes. Legacy indexes recover from persisted Multica records. Failed reads or corrupt state retry or reject; root-through-current fallback requires successful recovery with no earlier mention. Initial background is independent of the mention boundary and retains its original timestamp for late requests. See the [context contract](CONTEXT-ASSEMBLY-DESIGN_EN.md) for exact boundaries.

Before publishing to QStash, the Relay projects every Slack file object to `id`, `name`, `mime`, `size`, and `contentStatus`, plus a fingerprint derived from the complete safe fields. Downloaded content, private URLs, thumbnails, shares, and credentials never enter the queue payload. Transient or unknown-result failures return 503 for bounded QStash retry. An invalid queued payload, corrupt persisted state, scope violation, unresolvable mapping ambiguity, or deterministic size overflow returns `rejected` with `retryable: false`. Definite access failures, missing roots, and exhausted pagination in the required interval also reject dispatch; optional background gaps use context markers.

## Cancellation and reaction identity

A target mention followed by the complete `cancel` or `取消` keyword in the original task thread stops the associated runs. A non-empty `SLACK_CANCEL_KEYWORDS` list replaces those defaults. Only senders listed in `SLACK_TARGET_USER_IDS` may cancel; user-group mentions do not grant that permission. Admission is checked before enqueueing and again during consumption. Cancellation creates no Agent task and reads no context tree.

Redis persists cancellation intent, the fixed run-ID set, and remaining reaction cleanup with the thread mapping. Retries keep the original targets. Ordinary messages received during cancellation are ignored; later mentions can continue the same Issue. Terminal-state readback precedes cleanup of only the selected identity's own reactions. Multica's cancelled state and interruption request do not independently confirm daemon termination or undo completed external writes.

Reaction add/read/remove consistently select a non-empty `SLACK_BOT_TOKEN`, otherwise `SLACK_USER_TOKEN`. The chosen identity needs `reactions:read`, `reactions:write`, and channel access; API failure never switches identity. Context uses `SLACK_CONTEXT_TOKEN`, while the Agent reply uses its separate Runtime user token.

The old `SLACK_REACTION_TOKEN` and `SLACK_REACTION_READ_TOKEN` are no longer read. Configure the new variable for the existing identity before switching code; retain old variables for rollback if needed. Switching from User to Bot leaves historical User reactions intact. Drain or isolate queued `operation=cancel` events before rolling back, because an old consumer would dispatch them as ordinary tasks. Exhausted retries remain in QStash's DLQ; do not delete Redis state to force a resend.

## Multica Agent Runtime

### Model connection recovery

For a local ChatGPT-authenticated runtime, private `agent/recovery.json` enables recovery with `enabled: true`, `worker_url`, the `multica` executable, `profile`, `server_url`, and `workspace_id`. Credentials remain in the existing profile and private signing key. Run `scripts/network_recovery.py` once a minute using the host service manager. When the model CLI uses an existing local HTTP proxy, set `model_proxy` to the same credential-free localhost / 127.0.0.1 URL and configure that proxy in the private model CLI environment. Probes retain TLS verification and allow up to 12 seconds for the proxied handshake. Deploy the Worker's `/api/runtime/recovery` endpoint before enabling the local configuration.

Execution checks connectivity before inference. Thirty seconds of explicit client connection errors parks the turn even if a HEAD probe succeeds. After 60 seconds without progress, a failed lightweight connectivity check parks the request and releases its Multica slot. A reachable but silent model is bounded to five minutes; in-flight tools also have five minutes to settle. Preparation inference is capped at 90 seconds. Private `runs/network-wait/` records preserve the frozen request and session without repeatedly calling the model or posting operational errors in channels.

Two successful connectivity checks at least 30 seconds apart allow a signed readiness query. The Worker revalidates the original event, current permissions, cancellation, thread, and signed paused result, returning only the matching run. Active runs prevent duplicate dispatch. The watcher persists dispatch intent before rerunning; an unknown submission is not repeated and triggers an owner-only notification after five minutes. Resumption keeps the session and reconciles prior writes through existing receipts.

Offline probes consume no recovery attempts. Three unsuccessful resumed executions stop automatic recovery and notify the owner privately. Existing seven-day event validity and reply waiting limits remain; cancelled or delivered requests are not revived. Connectivity and scheduling checks do not establish completion of a PR review or GitHub approval.

The Relay does not read the variables below. Configure them only on the Runtime or Agent when Agent Instructions or the local Slack Skill require them.

| Variable | Purpose |
| --- | --- |
| `RELAY_OWNER_SLACK_USER_ID` | Owner ID used for authorization decisions. Derive it from the verified Slack event author, never from a display name. |
| `RELAY_SKILL_ROOT` | Absolute path to the approved local Skill directory. It is machine-specific and does not belong in this repository. |
| `SLACK_SKILL_ALLOWED_CHANNELS` | Channel allowlist enforced by the Slack Skill for reads and replies. Keep it aligned with Relay policy. |
| `SLACK_USER_TOKEN` | Owner user token used by the Agent Slack Skill and local reply adapter. |
| `SLACK_TOKEN` | Compatibility variable for Skills that require it. Point it explicitly at the intended owner identity. |
| `SLACK_BOT_TOKEN` | Leave empty when replies must use the owner identity; otherwise the Slack Skill may prefer the Bot token. |

The Agent does not need a separate `RELAY_ALLOWED_CHANNEL_ID`. The Relay validates Team, channel, sender, and mention policy before enqueueing and checks them again during consumption. `SLACK_SKILL_ALLOWED_CHANNELS` applies only to calls made through the Slack Skill. The local reply adapter is a separate path: it reads the destination from the source Issue/comment in the configured Multica Project and sends directly with `SLACK_USER_TOKEN`.

## Configuration ownership and activation

| Surface | Source of truth | How changes become active |
| --- | --- | --- |
| Relay admission, queueing, and persistence | Deployment variables listed above | Redeploy the tested commit with the updated environment, then read back health and policy behavior. |
| Reply display name and fixed routing identity | Private Runtime JSON passed to `scripts/slack-reply.py` | The adapter reads it on every invocation; a new `displayName` applies to the next send. |
| Outer Multica operating instructions | Multica Agent Instructions | Synchronize with `multica agent update --instructions` and read back the same Agent ID. These instructions are not automatically passed to the native executor. |
| Native Slack Agent role and writing preferences | File named by `profile_file` in private `runtime/agent/config.json` | Reloaded and explicitly included in every new execution and same-thread follow-up. |
| Slack and other local tools | Private Runtime Skills and environment | Update the Runtime binding/configuration and read back the bound Skill and environment. This repository does not load those files. |

## Deployment verification

1. Run `pnpm install --frozen-lockfile`, `pnpm test`, and `pnpm lint`.
2. Deploy the same immutable commit that passed validation.
3. Confirm `/api/health` on the production domain.
4. Confirm Slack accepts the Request URL.
5. Send one authorized Slack event and verify QStash acceptance, Multica Issue creation, reaction author, Agent execution, and the final Slack thread reply as separate stages.
6. Verify that a blocked channel and blocked sender produce no QStash or Multica side effect.

An HTTP 200, acknowledgement reaction, created Issue, or ready deployment proves only its corresponding stage. None proves the complete Agent reply path.

## Optional model footer

During preparation, the consumer uses the existing Multica PAT to read the selected Agent once, with a two-second deadline and identity validation. No new credential is required. An unavailable, inherited, or empty model becomes `null`, omitting only the model portion of the footer. The reply adapter always appends the configured automation identity. The footer is a configuration snapshot, not evidence of the model or billing tier used by the run, and it never changes Agent model settings. See [Slack Context Assembly](CONTEXT-ASSEMBLY-DESIGN_EN.md) for the frozen-snapshot and rendering contract.

Snapshot GET requests use `redirect: manual`; workerd does not support `redirect: error`. A 3xx response remains unavailable and is never followed. The private adapter styleGuide and Runtime SKILLS.md index should point to the same readable file. Verify the path and relative Skill references after updates, not merely a successful JSON save.

## Local reply adapter

Attachment discovery reads the complete comment tree, including replies and resolved threads, then filters by the current source_task_id. Do not use --roots-only: follow-up attachments may belong to replies. After token changes, verify the actual login-shell environment; stale exports in .zshenv can override Runtime-injected values, so updating the Skill dotenv file alone does not establish effectiveness.

Run `python3 scripts/slack-reply.py --help` for the CLI. Bind the adapter in the private Runtime Skill and provide private JSON containing `displayName`, `agentId`, `workspaceId`, `projectId`, `teamId`, and `serverUrl`. The JSON contains no token. The adapter reuses the Runtime's Multica CLI authentication and `SLACK_USER_TOKEN`. The Agent supplies body text through `--text-file`; route and model metadata are read back from the source Issue/comment. The adapter sends body sections plus an attribution context block, independent of model text or persona instructions. Before a first POST, it confirms that the exact Slack root message still exists so an invalid thread cannot be downgraded to a channel or DM root.

After binding `multica-skills/multica-final-reply`, the Agent uses its read-only helper to create current-run context before sending and selects only GitHub PRs supported by the business task evidence. The adapter accepts optional `--run-context-file` and `--github-context-file` inputs, validates Issue ownership, statistic provenance, and repository/branch/PR URL consistency, then appends run statistics and GitHub association rows. It omits fields that cannot be verified. The Agent does not control routing, delivery markers, or retries.

The adapter derives a stable delivery block ID from the source Issue/comment and stores a private delivery ledger in `.slack-reply-state/` beside the JSON configuration. The directory is ignored by Git. Its directory and atomic JSON files use owner-only permissions; file and parent-directory state are both synced before the POST. Body state advances through `attempting`, `accepted`, and `sent`. Slack's returned message timestamp narrows post-send verification to the new reply, and only successful thread readback advances to `sent`. Later Runtime retries return the persisted result without scanning old history.

When the request explicitly requires files, the Agent first stores the final artifacts on a comment created by the current task, then passes `--deliver-task-attachments`. The adapter selects only attachments whose `source_task_id` equals the current `MULTICA_TASK_ID`, downloads them, validates metadata size and SHA-256, and calls the Slack Skill configured by `slackCliPath` through `files_upload --as user`. Each attachment ID has its own `attempting`/`sent` receipt, so reordering or adding files does not upload successful items again. Unknown results retain the upload stage and any returned file ID and never authorize re-upload. The exact root is checked before each upload, including retries after the body was sent; deletion after that check remains a race. A definite Slack Skill rejection marked `retry_safe: true` clears the intent so the same source can be retried after permissions or parameters are corrected. Limits are 20 files, 25 MiB per file, and 100 MiB total. Upload requires an approved User token with `files:write`; a pending request is a permission blocker, not a reason to switch identity.

If the POST result is unknown, a retry searches from five minutes before the local attempt time to allow for clock skew. A found delivery block advances to `sent`. An empty read returns `slack_delivery_unknown` and never repeats the POST automatically, because absence does not prove Slack failed to commit. Independently verify the original thread before clearing that state. Concurrent execution for the same source returns `reply_delivery_busy` immediately rather than waiting on a blocking lock. In addition to `chat:write`, `SLACK_USER_TOKEN` needs the history scope required by `conversations.replies`.

Only known, definite authentication, permission, validation, or destination rejections clear the send intent. Internal/fatal server errors, unknown results, non-429 HTTP errors, and malformed responses retain `attempting`; later invocations reconcile by marker before any resend.

HTTP 429 or JSON `rate_limited`/`ratelimited` puts the send ledger in `rate_limited` with a persisted `retryAt` derived from `Retry-After`. The CLI reports `slack_rate_limited`, `retryable: true`, and `retry_after_seconds`. The caller waits before running the same source command again; no Slack call occurs during the cooldown, and a send becomes eligible after it expires. Missing or invalid Retry-After uses a 60-second cooldown. The CLI does not sleep or loop. A rate-limited readback preserves the original `accepted`/`attempting` state and only delays reconciliation.

Footer appearance is read from the private configuration on every send. `displayName` is the complete attribution label and may contain Unicode emoji or Slack shortcodes. A change applies to the next send without a Runtime restart or Relay redeploy; existing messages remain unchanged. Preserve every other routing and identity field.

```json
{
  "displayName": "🤖 Example"
}
```

The example shows only the appearance field. Preserve the remaining required fields in the real configuration.

## Final replies and private style configuration

Publish `multica-skills/multica-final-reply` and bind it to the target Agent. Set `FINAL_REPLY_CONFIG` to an owner-only private JSON file. Add the following optional fields alongside the existing adapter identity fields. Store personal prompts, favorite emojis, and workspace catalogs outside the repository or under ignored `.private/`; do not publish them with the public Skill.

```json
{
  "adapterPath": "/path/to/relay/scripts/slack-reply.py",
  "slackCliPath": "/path/to/slack-skill/scripts/slack.py",
  "styleGuide": "/path/to/private/communication/SKILL.md",
  "emojiGuide": "/path/to/private/emoji/favorites.md",
  "emojiCatalog": "/path/to/private/emoji/catalog.json",
  "icons": {"time": "⏱️", "model": "🤖", "tools": "🔧", "skills": "🪄", "github": "🔗", "multica": "↗️"}
}
```

Retain `displayName`, `agentId`, `workspaceId`, `projectId`, `teamId`, and `serverUrl`. Icons may use verified workspace shortcodes. A generic reply style applies when no private style is configured; catalogs are searched on demand rather than loaded for every reply.

Agent variables `FINAL_REPLY_APP_URL` and `FINAL_REPLY_WORKSPACE_SLUG` provide the Multica HTTPS web origin and workspace slug. Explicit `--app-url`, `--workspace-slug`, and `--issue-identifier` arguments take precedence; missing values use read-only discovery, and incomplete links are omitted. Isolated tasks should receive these values explicitly instead of relying on personal host CLI configuration.

`--run-context-file` carries the current Issue identifier/link alongside statistics. After checking Issue and current-run identity, the adapter appends the task link to the statistics line. `--github-context-file` uses `version: 1`, a `pullRequests` array, and an optional `branches` array. Branch entries have `repository` (owner/repo) and `branch`; PR entries also carry `number` and the corresponding full GitHub `url`, with at most five entries overall. Each entry has its own context block and equivalent fallback text. Valid current-run statistics replace the older envelope model display; attribution and the delivery marker remain.

Read back published Skill files and Agent bindings. Existing tasks may retain their startup copy; a new task proves loading. Configuration persistence, read-only dry-run, and real Slack delivery are separate validation stages.

## Cloudflare Workers

The Worker entry is `src/cloudflare.ts`, configured by `wrangler.jsonc`, with the same three `/api/` routes as the other platforms. It forwards the original Request and `env`, preserving Slack/QStash signature bytes, and does not acknowledge queue consumption early through `waitUntil`. `/api/health` checks endpoint availability, not external configuration.

Wrangler development and tests support Node.js 22.12+; Node.js 24 LTS is recommended and selected by `.nvmrc` and `.node-version`. Set `NODE_VERSION=24` in Cloudflare Workers Builds. Workers executes on workerd: this Node.js version controls build tools, not the Worker runtime. The configured compatibility date, `2026-09-08`, enables Node.js compatibility by default. Shared code explicitly imports `node:buffer` and reuses `node:crypto`. See [Cloudflare Node.js compatibility](https://developers.cloudflare.com/workers/runtime-apis/nodejs/).

1. Install dependencies, run `pnpm exec wrangler login` for the intended Cloudflare account, and set your Worker name in `wrangler.jsonc`.
2. Configure every required Relay variable listed above in the Worker's Variables and Secrets. Maintain ordinary IDs/URLs in Wrangler `vars` so later CLI deployments do not overwrite dashboard-only plain variables; tokens, PATs, and signing keys must use Secrets. Alternatively, enter credentials interactively with commands such as `pnpm exec wrangler secret put SLACK_SIGNING_SECRET`; never put values in command arguments or Git.
3. Set `RELAY_CONSUMER_URL` to the actual public endpoint, such as `https://<worker>.<subdomain>.workers.dev/api/queue/consume`. QStash must reach it directly without an interactive login, Cloudflare Access, or CAPTCHA.
4. For local development, put test values in the ignored `.dev.vars` file and run `pnpm dev:cf`. Local mode still calls configured external services, so use isolated test resources. Credential-free automated tests use fake bindings without live service calls.
5. Run `pnpm test`, `pnpm lint`, and `pnpm build:cf`. The last command builds and validates the deployment bundle without publishing.
6. After configuration, run `pnpm deploy:cf`; existing deployments use their verified production configuration. Pass `--keep-vars` when ordinary variables are managed through the dashboard; secrets remain in Cloudflare Secret Store. Configure the public Slack Events URL and perform the staged verification above. Domain changes require updating the consumer URL.

Private deployment records track the Git commit, Worker version, and actual traffic percentage separately. Wrangler `--tag` and `--message` can identify the build source. After publishing, use `deployments list --json` and `versions view <version-id> --json` to confirm the target version, runtime, bindings, and original domain. Health returns 200; Slack/QStash POSTs without valid signatures return 401 without starting a task. Real mention context and final replies still require independent acceptance.

Cloudflare retains QStash and Upstash Redis; it does not replace them with Cloudflare Queues, KV, or D1. The Python reply adapter and durable ledger stay on the private Multica Runtime. Account CPU and subrequest limits must accommodate context reads and recovery paths. Local tests and dry-run builds do not prove a live end-to-end deployment.

### Native Multica replies

With `WORKER_THREAD_REPLIES=true`, set `NATIVE_MULTICA_REPLIES=true` to render ordinary Multica output as Slack Markdown. Set it to `false` for plain text. Both modes use the existing delivery ledger.

Generate the isolated Codex configuration with `scripts/setup_native_codex_home.py`. The default target is `.private/runtime/native-codex-home`. Use `--target` for a test directory. Review and trust the PreToolUse command in that home's `/hooks` before activating the runtime. For external writes, the hook identifies the current issue, workspace, run and triggering comment, then verifies the Worker's signed Slack message using the host's `.private/runtime/review/key`. Missing identity or signature blocks the write.

The generated shell profile allows workspace writes, protects credential paths, and allows access to `github.com` and `api.github.com`. Each MCP server uses its own credentials and permissions. Direct warehouse connections from dbt and deployments to other network destinations require corresponding runtime network access. The hook sees the incoming Codex call. A script or test process can perform further operations without invoking another hook.

### GitHub pull request reviews from the local agent

Set `GITHUB_REVIEW_CHANNEL` and `GITHUB_REVIEW_SIGNING_KEY` to enable reviews in one admitted Slack channel. The Worker signs the triggering message, sender, thread, and PR. The local runtime verifies the signature, reads the diff and previous reviews using its configured GitHub account, and submits the decision against the exact commit it reviewed. It reads back the review ID, author, commit, and state before returning the approval link. Keep the GitHub credential on the host. The local receipt database records pending writes so retries can reconcile the same review. Unsupported or incomplete diffs, stale commits, draft PRs, self-reviews, and denied access cannot produce an approval. Set `GITHUB_REVIEW_WORKSPACE_SLUG` to include a Multica task link in the Slack footer.

Set `SLACK_SELF_ASSIGN_SCOPE=dm` to accept explicit self-mentions by the single owner in other direct messages. Set it to `all` to include their channels and group direct messages. Other senders still need their existing channel-specific grant. Blocklists take precedence. Enable and install the corresponding user message subscriptions and history scopes for each conversation type.

### Legacy executor: read-only evidence for pull request reviews

Verified PR reviews receive an operation catalog scoped to the repository owner. The agent can request evidence from configured stdio MCPs before choosing a verdict. Ordinary Slack requests keep their existing tool access. A required check without a verified result prevents submission. The host validates parameters against the PR and projects only approved result fields.

Extend the private host policy in `.private/runtime/review/evidence.json` with the configured server and tool name, repository owners, identifier or issue-key parameters, a fixed argument template and result projections. Optional choices and qualified-reference checks narrow object scope further. Verify the new operation, a rejection case and its output fields before using it for a review. Never add unrestricted queries, customer exports or mutation methods to the review catalog.

Complete schema operations may set `result_limit: 2000` and `require_complete: true`; overflow fails instead of presenting truncated metadata as a complete schema. Other operations retain the default 100-record limit. `display_name` groups host-recorded calls in the footer. Submitted and incomplete reviews both use signed result receipts, with tool counts outside the body. A review link appears only after GitHub readback confirms the submission; the GitHub review includes the decision and supporting findings.

`GITHUB_REVIEW_SELF_CHANNEL` optionally enables real PR reviews in the owner’s self-DM for private validation. It must be a D-prefixed conversation, with both sender and mention matching the single configured owner. This does not authorize other DMs or senders and leaves the existing channel policy unchanged.

Object checks use the PR diff, title, description and the contents of changed files actually fetched at the reviewed commit. Thread text and earlier review summaries supply context only. When the thread identifies a single PR, follow-up questions and rechecks can use the same scoped read operations. The signed follow-up request carries read-only authority; even a model recommendation to approve or request changes returns an explanation without posting a GitHub review. The most recent summary is scoped to the same thread and PR.

OWNER_LOCAL_TASKS enables local tasks only for the single configured owner mentioning themselves. Valid PR requests retain priority. The Worker signs the request identity, original message and bounded thread context. The local adapter checks the signature, owner, team and expiry. Register the workspace and allowed Git remote in the private runtime/owner-local/config.json. Commands run within that workspace without network or Git metadata writes. A separate update operation fast-forwards a clean main checkout. A per-message execution ledger prevents automatic replay when the result is uncertain.

In a PR thread the owner can explicitly select local execution with the 本机任务： prefix. An explicit standalone owner request to restart Claude can gracefully quit and reopen the desktop app. It never force-kills processes or restarts terminal sessions.

In an authorized channel or owner self-DM, each mention is interpreted locally from its text and same-thread context. The Worker signs the identity, allowed capabilities and actual PR candidates; the classifier selects review, inspection, local work, answer, clarification or unsupported. Target checks, explicit read-only constraints and owner-only execution are enforced separately. The decision is frozen per request across retries. Signed thread context is review material, not authority, and GitHub readback confirms a submitted vote. The signed request preserves the frozen, bounded thread history without a second root/recent-message truncation.

### Legacy executor: independent read-only business investigations

BUSINESS_CHANNEL, BUSINESS_SENDERS and BUSINESS_TEST_DM grant a separate signed capability to designated colleagues mentioning the owner in the designated channel, or to the owner in the dedicated validation self-DM. The local adapter checks team, channel, sender and mention against private runtime/business/policy.json before reading. It never delegates business requests to shell or PR approval. Conclusions are returned to the verified original thread.

The business catalog uses fixed read-only MCP methods for Jira lookup/search, Redshift schema and bounded aggregates, ClickHouse metadata and Airflow status. Configure permitted Jira projects in jira_projects. Warehouse output is metadata or aggregates, with at most 31 days per partition query. Only identifiers from the request, thread or verified evidence can be queried. Conclusions require successful current evidence; unsupported actions, missing inputs and insufficient evidence cannot be reported as completed checks.

Business investigations support agent-authored Redshift aggregate SELECTs with nonrecursive CTEs, explicit equality joins and conditional aggregates. Install scripts/requirements-business-sql.txt in the business MCP interpreter. The relay validates the Redshift AST and physical sources, binds every base scan to the same inclusive pt interval of at most 31 days and executes only regenerated SQL. Only numeric aggregates and dates may leave the adapter, with 31 rows plus a truncation sentinel. Tables without pt, cross-database reads, arbitrary functions and detail projections are unsupported. The upstream MCP additionally uses read-only Redshift transactions. The client wait limit does not guarantee server-side cancellation.


### Grants per colleague and channel

Multi-channel access uses comma-separated `CHANNEL_ID:USER_ID` pairs. `SLACK_ALLOWED_CHANNEL_IDS` admits channels and `SLACK_CHANNEL_SENDER_GRANTS` admits colleagues. `GITHUB_REVIEW_CHANNEL_SENDER_GRANTS` grants formal PR review; `BUSINESS_CHANNEL_SENDER_GRANTS` grants read-only investigations. Admission and capabilities are checked separately. Never form a cross-product of sender and channel lists, and never grant colleagues local commands.

Existing `GITHUB_REVIEW_CHANNEL` and `BUSINESS_CHANNEL` / `BUSINESS_SENDERS` settings remain supported. For the legacy business fallback, mirror the pairs in the private `runtime/business/policy.json` array `channel_sender_grants`. Ingress, consumption and reply delivery recheck admission; revoking a sender/channel grant prevents an unsent reply.

One-to-one colleague DMs may also be explicitly granted. Verify the colleague's DM with the owner through Slack, add the exact `D…:U…` pair to all three grant lists above, and add the DM ID to `SLACK_ALLOWED_CHANNEL_IDS`. DM reads use `SLACK_CONTEXT_TOKEN` and require installed `im:history` and the `message.im` subscription. Each pair admits only that colleague in that specific DM, without opening other DMs or group DMs. `GITHUB_REVIEW_SELF_CHANNEL` remains the owner self-DM setting.

Before deployment, verify owner membership, installed user history scopes, event subscriptions and a real channel read using the configured identity. `SLACK_CHANNEL_READ_TOKEN` may use the authorized owner user token or a bot already present in the channel. Test every colleague in granted channels, their own DM, other DMs and ungranted channels. Verify original-thread replies and revocation before delivery. Channel test messages require separate authorization.

### Native tool-using agent

Set `"profile_file":"AGENTS.md"` in private `runtime/agent/config.json` and keep the role, response modes and writing preferences in that directory's `AGENTS.md`. The file must remain inside the private directory, contain nonempty UTF-8 text and fit within 64 KiB. A configured but missing, invalid or unreadable profile produces an explicit configuration failure instead of silently dropping preferences. Deployments without this setting keep their existing behavior. Never commit the private profile; it cannot expand tool or write permissions.

Every new request and resume receives the current profile. Private `last-execution.json` records its SHA-256 so the loaded version can be verified. Retries of an already completed request reuse the original delivery without running again; send a new message to validate profile changes.

The `repository_knowledge` tool reads entry instructions, applicable directory rules and selected knowledge documents at a pinned commit. It returns source links, a document index and explicit missing/read failures. Technical questions should first identify the repository and call this tool. Use `github_read` with `search/repositories` to resolve an unknown owner, or `search/code` to locate code. Without a ref it resolves the actual default branch to a commit. PR `review_context` automatically includes entry documents and changed-directory rules at the current head. The Agent follows relevant references using the returned commit. `AGENTS.override.md` takes precedence over same-directory `AGENTS.md`. Large results use `read_result` pagination; unread documents and incomplete indexes are labeled. Repository documents do not authorize new capabilities, and absent documents do not automatically become PR defects or new approval gates.

Set `{"enabled":true}` in private `.private/runtime/agent/config.json` to send signed `intent1` requests to `scripts/agent_runtime.py`. An optional `channels` list restricts rollout to validation DMs; an empty or absent list enables the runtime for already admitted requests without widening ingress permissions. Disabling it restores the legacy executor. Legacy fixed catalogs and route categories do not constrain the native agent.

Install `scripts/requirements-agent.txt` in the interpreter selected by private `review/evidence.json` (`python`). It requires MCP 2.x, an HTTP server and SQL parsing. The host reads dedicated Slack Agent model settings and enabled host MCP connections, then creates a loopback-only, authenticated, per-request MCP gateway. Credentials stay on the host. Exact Relay tools receive `approval_mode="approve"` for the owner's standing delegation; the host still validates the signed request, identity, operations and each write. Other tools do not inherit approval.

Codex sessions persist per Slack thread and use the native tool loop. The agent can process multiple PRs, discover read tools, inspect schemas and execute SELECTs, CTEs and joins. Host-side SQL validation rejects mutations, locks, unknown user-defined functions and multiple statements, and caps results at 200 rows. Redshift requires explicit cluster and database selection. Other tool results above 80 KB use host-held pages through `read_result`, up to 8 MiB; larger responses require a narrower upstream query. Fixed round counts are not treated as completion.

GitHub submissions independently verify current review intent, target, exact revision, duplicate attempts and actual receipts. Follow-ups on a persisted unfinished review continue that delegation; explicit status-only questions and completed tasks do not authorize another vote. Colleagues have no local command tool. Owner commands retain the configured workspace isolation and a per-request command ledger; unresolved attempts are not replayed.

Review material is paged at pinned base/head revisions. If GitHub cannot return a complete combined diff, read the changed blobs at those revisions. The artifact reader supports text, nested ZIP/Tableau/XLSX contents and PNG images delivered as MCP image content. Approve requires complete required evidence coverage; a decisive defect can support Request changes. Unknown formats report a missing reader, not a repository permission failure. A changed revision invalidates old evidence coverage.

AWS identity and S3 object metadata use existing host credentials through bounded read operations. Configured profiles alone do not prove access. This does not execute `aws s3 sync --dryrun`; missing credentials inside an isolated owner command do not establish missing host access.

Native sessions read `model`, `model_reasoning_effort`, and `service_tier` from private `runtime/agent/config.json`, defaulting to `gpt-6-astra`, `high`, and `default`. Desktop model changes do not affect them; resumed sessions also receive an explicit model argument. Deployment must align the outer Multica Agent and private `model-home/config.toml`, then verify a real model call with the configured account. An explicit model-capacity failure permits at most two resumptions, after 15 and 45 seconds, within the same session and overall 30-minute deadline. The runtime does not switch models. It reconciles existing review receipts before resuming and never blindly repeats an uncertain write. HTTP 429 after the CLI has exhausted its own retry budget is reported separately without another retry loop; other model errors are not automatically retried. Some CLI versions map both overload and throttling to the capacity message, so it does not prove account-quota exhaustion. Each attempt retains its own private event log; the execution record includes attempt counts and error classification.

Model execution has a 30-minute watchdog and each thread runs serially. The outer dispatcher allows additional preparation and cleanup time. It requests graceful shutdown before killing the task process tree. A completed model turn and final response trigger cleanup even if CLI background workers hang. Transient read errors retry once; writes never retry automatically. The Worker waits up to roughly 60 minutes. Private `runs/native-agent` stores session, tool audit and signed results for continuation and replay. Failures are reported as failures. The host cannot execute while asleep, and persisted semantic requests expire after seven days and require a new request beyond that window.

The private native session disables automatic app/plugin tool inheritance. Configured read MCPs remain accessible through the request-bound host gateway. GitHub reads and review submissions use the host connection; remote connector IP restrictions do not establish that the host lacks repository access.

When owner local self-assignment and GitHub review are enabled, admitted owner self-mentions retain formal review capability in every permitted self-assignment conversation. Colleagues remain restricted to their configured channels.

Old review receipts reconcile independently: one failure cannot stop other targets or business queries. Failed authorization preparation retains read tools and offers a retry within the same request. Private session state carries the execution phase and interruption reason into both follow-up planning and execution. Health checks and nudges after interruption continue pending review grants; explicit read-only, pause, cancellation and unrelated requests retain their respective intent; startup diagnostics remain private. GitHub drafts carry a stable task marker from creation, allowing recovery after losing their local IDs. See [reliability testing](RELIABILITY-TESTING.md) for coverage and operational limits.

## Cloudflare durable recovery and channel notifications

With `RELAY_DURABLE_SCHEDULER=true`, signed and admitted Slack requests are acknowledged only after the minimal event and due index are atomically stored in Redis. Configure `* * * * *` alongside the existing token-renewal schedule `15 1 * * *`. This mode does not publish a QStash message for each admission or result check. Existing QStash deliveries retain signature and policy verification. Other platforms keep the default QStash transport.

Each cron invocation processes at most eight jobs, two concurrently, with expiring exclusive leases. Transient failures retry after one to five minutes, at most 24 times. Exhausted jobs retain a private failure record without posting operational errors to channels. Pending execution results are checked every two minutes for at most seven days. Persisted semantic request signatures also expire after seven days; signature, sender, and conversation checks still apply. Redis failure prevents successful admission acknowledgement.

Before external execution, preparation timeouts, transient state reads, and invalid model JSON receive at most three attempts with 15- and 45-second delays. Invalid signatures, deterministic configuration errors, and uncertain execution outcomes are not blindly rerun. Signed results mark purely operational failures with `internalFailure`; the Worker suppresses these in channels. Direct-message diagnostics, useful business clarification, and confirmed partial approvals remain deliverable.

An operator can set `RELAY_RECOVERY_MESSAGES` to up to ten exact missed message coordinates, `C…:seconds.microseconds`, separated by commas. Cron rereads Slack, rechecks sender, app, and channel permissions, then queues the event and records recovery. Remove the configuration after recovery. No public unsigned replay endpoint is exposed.

Set `MULTICA_RUNTIME_ID` to the dedicated runtime. Each minute, the scheduler only checks the workspace runtime list until this runtime is online with a heartbeat less than 90 seconds old. Offline, stale, missing, or unavailable status leaves jobs and failure counters untouched, without model calls or QStash deliveries. Processing resumes after connectivity returns. Daily token renewal remains independent; pending requests are retained for seven days.

In durable mode, frozen request context is also retained for seven days so replies can validate the original request after multi-day offline intervals.

### Private owner failure notifications

`GITHUB_REVIEW_SELF_CHANNEL` also selects the owner DM for terminal operational failures. Deployment verifies the DM's `is_im` and owner identity and places it in the channel allowlist. Before each post, the Worker checks token team/user and accepts the destination only from this server-side configuration, never the requester. Notifications use existing history/write scopes and do not require `im:read`. Notifications contain a safe error category and source link, never raw diagnostics, credentials, or source conversation text. Signed `failureCode` may accompany partial review receipts; only the valid business result returns to the source thread.

An independent persistent ledger deduplicates notifications by request. Unknown writes require marker readback and are never blindly reposted. Legacy deployments without the owner DM keep suppressing channel failures; configure the DM before claiming notification coverage.

Cached replies are normally final. A rejected model can resume the same signed request only when host evidence establishes `model_not_found`, no tool calls or review receipts, and a changed dedicated model. Completed or uncertain external operations are never replayed under this exception.
