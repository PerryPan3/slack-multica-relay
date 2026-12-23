export interface RelayConfig {
  signingSecret: string;
  teamId: string;
  durableScheduler?: boolean;
  nativeMulticaReplies?: boolean;
  targetUserIds: Set<string>;
  targetSubteamIds: Set<string>;
  allowedUserAppIds?: Set<string>;
  allowedUserBotGrants?: ReadonlySet<string>;
  maxUserBotTurnsPerThread?: number;
  cancelKeywords: Set<string>;
  allowedChannelIds: Set<string>;
  allowAllChannels: boolean;
  selfAssignScope?: "dm" | "all";
  blockedChannelIds: Set<string>;
  allowedSenderIds: Set<string>;
  allowAllSenders: boolean;
  blockedSenderIds: Set<string>;
  multicaApiBaseUrl: string;
  multicaApiToken: string;
  multicaWorkspaceId: string;
  multicaProjectId: string;
  multicaAgentId: string;
  multicaOperatorAgentId?: string;
  relayOwnerSlackUserId?: string;
  slackReactionToken: string;
  slackContextToken: string;
  slackReactionName: string;
  kvRestApiUrl: string;
  kvRestApiToken: string;
  queueUrl: string;
  queueToken: string;
  queueCurrentSigningKey: string;
  queueNextSigningKey: string;
  consumerUrl: string;
}
export function loadRelayConfig(
  env: NodeJS.ProcessEnv = process.env,
): RelayConfig {
  const allowedChannels = policyIds(required(env, "SLACK_ALLOWED_CHANNEL_IDS"));
  const blockedChannelIds = ids(env.SLACK_BLOCKED_CHANNEL_IDS);
  const allowedSenders = policyIds(env.SLACK_ALLOWED_SENDER_IDS || "all");
  const blockedSenderIds = ids(env.SLACK_BLOCKED_SENDER_IDS);
  const targetUserIds = ids(env.SLACK_TARGET_USER_IDS);
  const targetSubteamIds = ids(env.SLACK_TARGET_SUBTEAM_IDS);
  if (!targetUserIds.size && !targetSubteamIds.size)
    throw new Error("missing_mention_target");
  return {
    signingSecret: required(env, "SLACK_SIGNING_SECRET"),
    nativeMulticaReplies: env.NATIVE_MULTICA_REPLIES === "true",
    durableScheduler: env.RELAY_DURABLE_SCHEDULER === "true",
    teamId: required(env, "SLACK_TEAM_ID"),
    allowedChannelIds: allowedChannels.ids,
    allowAllChannels: allowedChannels.all,
    selfAssignScope: env.SLACK_SELF_ASSIGN_SCOPE === "all" || env.SLACK_SELF_ASSIGN_SCOPE === "dm" ? env.SLACK_SELF_ASSIGN_SCOPE : undefined,
    blockedChannelIds,
    allowedSenderIds: allowedSenders.ids,
    allowAllSenders: allowedSenders.all,
    blockedSenderIds,
    targetUserIds,
    targetSubteamIds,
    allowedUserAppIds: ids(env.SLACK_ALLOWED_USER_APP_IDS),
    allowedUserBotGrants: userBotGrants(env.SLACK_ALLOWED_USER_BOT_GRANTS),
    maxUserBotTurnsPerThread: userBotTurnLimit(env.SLACK_USER_BOT_MAX_TURNS_PER_THREAD),
    cancelKeywords: cancelKeywords(env.SLACK_CANCEL_KEYWORDS),
    multicaApiBaseUrl: https(required(env, "MULTICA_API_BASE_URL")),
    multicaApiToken: required(env, "MULTICA_API_TOKEN"),
    multicaWorkspaceId: required(env, "MULTICA_WORKSPACE_ID"),
    multicaProjectId: required(env, "MULTICA_PROJECT_ID"),
    multicaAgentId: env.MULTICA_REVIEWER_AGENT_ID?.trim() || required(env, "MULTICA_AGENT_ID"),
    ...(() => {
      const reviewerId = env.MULTICA_REVIEWER_AGENT_ID?.trim() || required(env, "MULTICA_AGENT_ID");
      const operatorId = env.MULTICA_OPERATOR_AGENT_ID?.trim() || undefined;
      const explicitOwner = env.RELAY_OWNER_SLACK_USER_ID?.trim() ? singleId(env.RELAY_OWNER_SLACK_USER_ID.trim()) : undefined;
      const singleAllowed = !allowedSenders.all && allowedSenders.ids.size === 1 ? [...allowedSenders.ids][0] : undefined;
      if (explicitOwner && singleAllowed && explicitOwner !== singleAllowed) {
        throw new Error("invalid_configuration");
      }
      const ownerId = explicitOwner ?? singleAllowed;
      if (operatorId) {
        if (operatorId === reviewerId) throw new Error("invalid_configuration");
        // Dual-role mode requires the same single-owner invariant enforced by worker-reply & failure-notification.
        if (allowedSenders.all || allowedSenders.ids.size !== 1 || !singleAllowed) {
          throw new Error("invalid_configuration");
        }
        if (explicitOwner && explicitOwner !== singleAllowed) {
          throw new Error("invalid_configuration");
        }
        if (!targetUserIds.has(singleAllowed)) throw new Error("invalid_configuration");
      }
      return {
        ...(operatorId ? { multicaOperatorAgentId: operatorId } : {}),
        ...(ownerId ? { relayOwnerSlackUserId: ownerId } : {}),
      };
    })(),
    slackReactionToken:
      env.SLACK_BOT_TOKEN?.trim() || required(env, "SLACK_USER_TOKEN"),
    slackContextToken: required(env, "SLACK_CONTEXT_TOKEN"),
    slackReactionName: required(env, "SLACK_REACTION_NAME").replace(
      /^:+|:+$/gu,
      "",
    ),
    kvRestApiUrl: https(required(env, "KV_REST_API_URL")),
    kvRestApiToken: required(env, "KV_REST_API_TOKEN"),
    queueUrl: https(env.QSTASH_URL?.trim() || "https://qstash.upstash.io"),
    queueToken: required(env, "QSTASH_TOKEN"),
    queueCurrentSigningKey: required(env, "QSTASH_CURRENT_SIGNING_KEY"),
    queueNextSigningKey: required(env, "QSTASH_NEXT_SIGNING_KEY"),
    consumerUrl: https(required(env, "RELAY_CONSUMER_URL")),
  };
}
function required(env: NodeJS.ProcessEnv, key: string): string {
  const value = env[key]?.trim();
  if (!value) throw new Error("relay_not_configured");
  return value;
}
function ids(value: string | undefined): Set<string> {
  const values = (value ?? "")
    .split(",")
    .map((x) => x.trim())
    .filter(Boolean);
  if (values.some((x) => !/^[A-Z][A-Z0-9]+$/u.test(x)))
    throw new Error("invalid_identifier");
  return new Set(values);
}
function userBotGrants(value?: string): ReadonlySet<string> {
  if (!value?.trim()) return new Set();
  const grants = value.split(",").map(entry => entry.trim());
  if (grants.some(entry => !/^U[A-Z0-9]+:A[A-Z0-9]+:B[A-Z0-9]+$/u.test(entry)))
    throw new Error("invalid_identifier");
  return new Set(grants);
}
export const DEFAULT_USER_BOT_TURNS = 2;
function userBotTurnLimit(value?: string): number {
  if (value === undefined) return DEFAULT_USER_BOT_TURNS;
  const limit = Number(value);
  if (!/^\d+$/u.test(value.trim()) || !Number.isSafeInteger(limit) || limit < 1)
    throw new Error("invalid_configuration");
  return limit;
}
function policyIds(value: string): { ids: Set<string>; all: boolean } {
  const normalized = value.trim();
  if (normalized.toLowerCase() === "all") return { ids: new Set(), all: true };
  const parsed = ids(normalized);
  if (!parsed.size) throw new Error("invalid_allowlist");
  return { ids: parsed, all: false };
}
function https(value: string): string {
  const url = new URL(value);
  if (
    url.protocol !== "https:" ||
    url.username ||
    url.password ||
    url.hash ||
    url.search
  )
    throw new Error("invalid_service_url");
  return value.replace(/\/+$/u, "");
}

function singleId(value: string): string {
  if (!/^[A-Z][A-Z0-9]+$/u.test(value)) throw new Error("invalid_identifier");
  return value;
}
export function resolveOwnerId(config: {
  relayOwnerSlackUserId?: string;
  allowedSenderIds?: ReadonlySet<string>;
  allowAllSenders?: boolean;
}): string | undefined {
  if (config.relayOwnerSlackUserId) return config.relayOwnerSlackUserId;
  if (!config.allowAllSenders && config.allowedSenderIds?.size === 1) {
    return [...config.allowedSenderIds][0];
  }
  return undefined;
}
export function resolveTargetAgent(
  event: { senderUserId: string; sourceAppId?: string; sourceBotId?: string },
  config: {
    multicaAgentId: string;
    multicaOperatorAgentId?: string;
    relayOwnerSlackUserId?: string;
    allowedSenderIds?: ReadonlySet<string>;
    allowAllSenders?: boolean;
  },
): { agentId: string; role: "reviewer" | "operator" } {
  const owner = resolveOwnerId(config);
  if (
    config.multicaOperatorAgentId &&
    owner &&
    event.senderUserId === owner &&
    !event.sourceAppId &&
    !event.sourceBotId
  ) {
    return { agentId: config.multicaOperatorAgentId, role: "operator" };
  }
  return { agentId: config.multicaAgentId, role: "reviewer" };
}
function cancelKeywords(value: string | undefined): Set<string> {
  const keywords = (value ?? "")
    .split(",")
    .map((x) => x.trim().toLowerCase())
    .filter(Boolean);
  return new Set(keywords.length ? keywords : ["cancel", "取消"]);
}
