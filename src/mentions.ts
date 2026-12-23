import type { RelayConfig } from './config.js';
import type { SlackThreadEvent } from './thread-router.js';

export type MentionType = 'user' | 'subteam';

export interface MentionMatch {
  type: MentionType;
  id: string;
}

const USER_MENTION = /<@([A-Z0-9]+)(?:\|[^>]+)?>/gu;
const SUBTEAM_MENTION = /<!subteam\^([A-Z0-9]+)(?:\|[^>]+)?>/gu;

export function findTargetMention(
  text: string,
  targetUserIds: ReadonlySet<string>,
  targetSubteamIds: ReadonlySet<string>,
): MentionMatch | undefined {
  for (const match of text.matchAll(USER_MENTION)) {
    if (targetUserIds.has(match[1]!)) return { type: 'user', id: match[1]! };
  }
  for (const match of text.matchAll(SUBTEAM_MENTION)) {
    if (targetSubteamIds.has(match[1]!)) return { type: 'subteam', id: match[1]! };
  }
  return undefined;
}

export function allowedSourceApp(appId: unknown, allowedAppIds?: ReadonlySet<string>): boolean {
  return appId === undefined || (typeof appId === 'string' && /^A[A-Z0-9]+$/u.test(appId) && !!allowedAppIds?.has(appId));
}

function isAllowedUserBot(event: SlackMessageEvent, grants?: ReadonlySet<string>): boolean {
  const { user, app_id, bot_id, bot_profile } = event;
  if (typeof user !== 'string' || typeof app_id !== 'string' || typeof bot_id !== 'string'
    || !grants?.has(`${user}:${app_id}:${bot_id}`)) return false;
  if (bot_profile === undefined) return true;
  return !!bot_profile && typeof bot_profile === 'object' && !Array.isArray(bot_profile)
    && (!('id' in bot_profile) || bot_profile.id === bot_id)
    && (!('app_id' in bot_profile) || bot_profile.app_id === app_id);
}

export function allowedEventSource(event: SlackThreadEvent, config: RelayConfig): boolean {
  if (event.sourceBotId === undefined) return allowedSourceApp(event.sourceAppId, config.allowedUserAppIds);
  return !config.targetUserIds.has(event.senderUserId) && isAllowedUserBot({
    user: event.senderUserId, app_id: event.sourceAppId, bot_id: event.sourceBotId,
  }, config.allowedUserBotGrants);
}

const IGNORED_SUBTYPES = new Set([
  'bot_message',
  'message_changed',
  'message_deleted',
  'channel_join',
  'channel_leave',
  'channel_topic',
  'channel_purpose',
  'channel_name',
  'channel_archive',
  'channel_unarchive',
  'group_join',
  'group_leave',
  'group_topic',
  'group_purpose',
  'group_name',
  'group_archive',
  'group_unarchive',
]);

export function isSupportedMessage(
  event: SlackMessageEvent, allowedAppIds?: ReadonlySet<string>, allowedUserBotGrants?: ReadonlySet<string>,
): boolean {
  const subtype = typeof event.subtype === 'string' ? event.subtype : undefined;
  return event.type === 'message'
    && typeof event.channel === 'string'
    && typeof event.ts === 'string'
    && typeof event.text === 'string'
    && ((!event.bot_profile && !event.bot_id && allowedSourceApp(event.app_id, allowedAppIds))
      || isAllowedUserBot(event, allowedUserBotGrants))
    && !(Array.isArray(event.blocks) && event.blocks.some(block => block && typeof block === 'object'
      && 'block_id' in block && typeof block.block_id === 'string' && block.block_id.startsWith('relay-delivery-')))
    && !IGNORED_SUBTYPES.has(subtype ?? '');
}

export interface SlackMessageEvent {
  type?: unknown;
  team?: unknown;
  channel?: unknown;
  channel_type?: unknown;
  ts?: unknown;
  thread_ts?: unknown;
  user?: unknown;
  text?: unknown;
  subtype?: unknown;
  bot_id?: unknown;
  app_id?: unknown;
  bot_profile?: unknown;
  files?: unknown;
  blocks?: unknown;
}

export function isCancelCommand(
  text: string,
  targetUserIds: ReadonlySet<string>,
  targetSubteamIds: ReadonlySet<string>,
  cancelKeywords: ReadonlySet<string>,
): boolean {
  if (!findTargetMention(text, targetUserIds, targetSubteamIds)) return false;
  const command = text
    .replace(USER_MENTION, (mention, id: string) => targetUserIds.has(id) ? '' : mention)
    .replace(SUBTEAM_MENTION, (mention, id: string) => targetSubteamIds.has(id) ? '' : mention)
    .trim()
    .toLowerCase();
  return cancelKeywords.has(command);
}

export function canCancelTask(senderUserId: string | undefined, targetUserIds: ReadonlySet<string>): boolean {
  return senderUserId !== undefined && targetUserIds.has(senderUserId);
}
