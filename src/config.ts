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
const OWNER_NEGATED_WRITE =
  /(?:不要|别|不用|无需|不需|不必|禁止|先不|暂不|切勿)\s*(?:修改|改[一]?下|改掉|改|合并|合入|提交|推送|发布|上线|部署|执行|写入|写|删除|删掉|删|移除|更新|重跑|授权|merge|push|deploy|fix|edit|update|delete|remove)/giu;

const OWNER_DIAGNOSTIC_NOUN =
  /(?:部署|上线|发布|同步|执行|运行|推送|合并|更新|写入)(?:失败|报错|挂了|异常|问题|原因|日志|超时|卡住)/giu;

const OWNER_EXPLICIT_WRITE =
  /(?:\b(?:merge|push|deploy|rerun|clear|grant|revoke|fix|edit|apply|create|delete|remove|update|send|post|close|ready|operator|dbt\s+(?:run|build))\b|合并|合入|合进|推[送上]|发布|上线|部署|切流|重跑|补[数跑]|清[理除]|授权|开权限|加权限|给[^\s]{0,12}权限|修复|修[一]?下|改[一]?下|修改|改掉|删除|删掉|移除|更新|新建|创建|写[入进]|提\s*pr|开\s*pr|建\s*pr|关[闭掉]\s*pr|转正|建[一]?个?(?:单|jira|issue|任务)|发(?:消息|邮件|slack|飞书)|执行|回滚|撤销)/iu;

const OWNER_PURE_REVIEW_OR_READ =
  /^\s*(?:<@[A-Z0-9]+>\s*)*(?:hi|hello|hey|请|麻烦|帮忙|帮我|辛苦)?\s*(?:再|重新|再帮忙|帮我再|帮忙再|顺便|也)?\s*(?:(?:ai\s*)?(?:cr|review|code\s*review)|审[查核阅批]|复[审核查]|看[一]?下|检查[一]?下|查[一]?下|核[对查实][一]?下|分析[一]?下|排查[一]?下|诊断[一]?下|问[一]?下|了解[一]?下)/iu;

export function isOwnerPureReviewOrRead(text?: string): boolean {
  if (!text) return false;
  if (!OWNER_PURE_REVIEW_OR_READ.test(text)) return false;
  const normalized = text.replace(OWNER_NEGATED_WRITE, " ").replace(OWNER_DIAGNOSTIC_NOUN, " ");
  return !OWNER_EXPLICIT_WRITE.test(normalized);
}

export function resolveTargetAgent(
  event: { senderUserId: string; sourceAppId?: string; sourceBotId?: string; text?: string },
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
    !event.sourceBotId &&
    !isOwnerPureReviewOrRead(event.text)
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
