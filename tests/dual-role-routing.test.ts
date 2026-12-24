import { describe, expect, it } from "vitest";
import { loadRelayConfig, resolveTargetAgent, type RelayConfig } from "../src/config.js";
import { buildEnvelope, type ThreadContext } from "../src/context-envelope.js";
import { DurableOutbox } from "../src/durable-outbox.js";
import { isSupportedMessage } from "../src/mentions.js";
import { routeTicket } from "../src/semantic-route.js";
import { digest, routeSlackThreadEvent, type SlackThreadEvent } from "../src/thread-router.js";
import { deliverReply, replyJob } from "../src/worker-reply.js";
import type { ThreadStore } from "../src/thread-store.js";

class MemoryStore implements ThreadStore {
  readonly data = new Map<string, string>();
  async get(key: string) { return this.data.get(key) ?? null; }
  async set(key: string, value: string) { this.data.set(key, value); }
  async setIfAbsent(key: string, value: string) {
    if (this.data.has(key)) return false;
    this.data.set(key, value);
    return true;
  }
  async releaseIfOwner(key: string, value: string) {
    if (this.data.get(key) === value) this.data.delete(key);
  }
}

const baseEnv = {
  SLACK_SIGNING_SECRET: "test",
  SLACK_TEAM_ID: "T1",
  SLACK_TARGET_USER_IDS: "UOWNER",
  SLACK_ALLOWED_CHANNEL_IDS: "C1",
  SLACK_ALLOWED_SENDER_IDS: "UOWNER",
  MULTICA_API_BASE_URL: "https://multica.test",
  MULTICA_API_TOKEN: "test",
  MULTICA_WORKSPACE_ID: "ws",
  MULTICA_PROJECT_ID: "proj",
  MULTICA_AGENT_ID: "reviewer-agent",
  SLACK_USER_TOKEN: "test",
  SLACK_CONTEXT_TOKEN: "test",
  SLACK_REACTION_NAME: "eyes",
  KV_REST_API_URL: "https://kv.test",
  KV_REST_API_TOKEN: "test",
  QSTASH_TOKEN: "test",
  QSTASH_CURRENT_SIGNING_KEY: "test",
  QSTASH_NEXT_SIGNING_KEY: "test",
  RELAY_CONSUMER_URL: "https://relay.test/api/queue/consume",
};

const emptyContext = (event: SlackThreadEvent): ThreadContext => ({
  anchorTs: event.threadTs,
  cutoffTs: event.messageTs,
  capturedAt: "2026-12-23T00:00:00Z",
  timeline: { status: "complete", messages: [{ ts: event.threadTs, authorId: event.senderUserId, origin: "unknown", text: event.text, files: [] }] },
});

describe("dual-role routing & reliability upgrades", () => {
  it("ignores channel_join and other Slack system subtypes", () => {
    for (const subtype of ["channel_join", "channel_leave", "channel_topic", "group_join", "group_leave"]) {
      expect(isSupportedMessage({ type: "message", channel: "C1", ts: "1.1", text: "<@U1> has joined the channel", subtype })).toBe(false);
    }
    expect(isSupportedMessage({ type: "message", channel: "C1", ts: "1.1", text: "<@U1> review PR" })).toBe(true);
  });

  it("validates dual-role owner identity and distinct agent IDs at config load (M2)", () => {
    expect(loadRelayConfig({ ...baseEnv, MULTICA_OPERATOR_AGENT_ID: "operator-agent" })).toMatchObject({
      multicaAgentId: "reviewer-agent",
      multicaOperatorAgentId: "operator-agent",
      relayOwnerSlackUserId: "UOWNER",
    });
    // Same agent ID for reviewer and operator rejected
    expect(() => loadRelayConfig({ ...baseEnv, MULTICA_OPERATOR_AGENT_ID: "reviewer-agent" })).toThrow("invalid_configuration");
    // Conflicting explicit owner vs single allowed sender rejected
    expect(() => loadRelayConfig({ ...baseEnv, MULTICA_OPERATOR_AGENT_ID: "operator-agent", RELAY_OWNER_SLACK_USER_ID: "UOTHER" })).toThrow("invalid_configuration");
    // Multi-sender / allowAllSenders rejected in dual-role mode (M2 parity with worker-reply)
    expect(() => loadRelayConfig({ ...baseEnv, SLACK_ALLOWED_SENDER_IDS: "all", MULTICA_OPERATOR_AGENT_ID: "operator-agent", RELAY_OWNER_SLACK_USER_ID: "UOWNER" })).toThrow("invalid_configuration");
    expect(() => loadRelayConfig({ ...baseEnv, SLACK_ALLOWED_SENDER_IDS: "UOWNER,U2", MULTICA_OPERATOR_AGENT_ID: "operator-agent", RELAY_OWNER_SLACK_USER_ID: "UOWNER" })).toThrow("invalid_configuration");
  });

  it("resolves Reviewer vs Operator by authenticated owner identity and intent", () => {
    const cfg = { multicaAgentId: "rev", multicaOperatorAgentId: "op", relayOwnerSlackUserId: "UOWNER" };
    expect(resolveTargetAgent({ senderUserId: "UOWNER" }, cfg)).toEqual({ agentId: "op", role: "operator" });
    expect(resolveTargetAgent({ senderUserId: "UOWNER", text: "<@UOWNER> 修复一下这个问题" }, cfg)).toEqual({ agentId: "op", role: "operator" });
    expect(resolveTargetAgent({ senderUserId: "UOWNER", text: "<@UOWNER> 帮我 review 一下，没问题就 merge 了" }, cfg)).toEqual({ agentId: "op", role: "operator" });
    expect(resolveTargetAgent({ senderUserId: "UOWNER", text: "<@UOWNER> 好的，继续" }, cfg)).toEqual({ agentId: "op", role: "operator" });
    // Pure review / read-only requests from owner stay on Reviewer (no needless subtask)
    expect(resolveTargetAgent({ senderUserId: "UOWNER", text: "<@UOWNER> 再review一下" }, cfg)).toEqual({ agentId: "rev", role: "reviewer" });
    expect(resolveTargetAgent({ senderUserId: "UOWNER", text: "<@UOWNER> CR一下 https://github.com/org/repo/pull/1" }, cfg)).toEqual({ agentId: "rev", role: "reviewer" });
    expect(resolveTargetAgent({ senderUserId: "UOWNER", text: "<@UOWNER> 帮忙看一下这个数为什么偏高" }, cfg)).toEqual({ agentId: "rev", role: "reviewer" });
    expect(resolveTargetAgent({ senderUserId: "UOWNER", text: "<@UOWNER> review 一下，不要修改" }, cfg)).toEqual({ agentId: "rev", role: "reviewer" });
    expect(resolveTargetAgent({ senderUserId: "UOWNER", text: "<@UOWNER> 帮忙看一下为什么部署失败" }, cfg)).toEqual({ agentId: "rev", role: "reviewer" });
    // Review + explicit write verbs route to Operator
    expect(resolveTargetAgent({ senderUserId: "UOWNER", text: "<@UOWNER> review 后删除旧分支" }, cfg)).toEqual({ agentId: "op", role: "operator" });
    expect(resolveTargetAgent({ senderUserId: "UOWNER", text: "<@UOWNER> 查一下然后更新配置" }, cfg)).toEqual({ agentId: "op", role: "operator" });
    expect(resolveTargetAgent({ senderUserId: "UCOLLEAGUE", text: "<@UOWNER> 帮我 merge" }, cfg)).toEqual({ agentId: "rev", role: "reviewer" });
    expect(resolveTargetAgent({ senderUserId: "UOWNER", sourceAppId: "A1" }, cfg)).toEqual({ agentId: "rev", role: "reviewer" });
    expect(resolveTargetAgent({ senderUserId: "UOWNER", sourceBotId: "B1" }, cfg)).toEqual({ agentId: "rev", role: "reviewer" });
    expect(resolveTargetAgent({ senderUserId: "UOWNER" }, { multicaAgentId: "rev" })).toEqual({ agentId: "rev", role: "reviewer" });
  });

  it("handles parent/sub-issue routing, B3 cancel-recovery isolation, M4 409 follow-up, M5 duplicate recovery, and M6 history merge", async () => {
    const store = new MemoryStore();
    const createdIssues: Record<string, unknown>[] = [];
    const commentsByIssue = new Map<string, { id: string; content: string }[]>();
    const issueById = new Map<string, Record<string, unknown>>();
    const runsByIssue = new Map<string, Record<string, unknown>[]>();
    const observedSinceTs: (string | undefined)[] = [];
    let seq = 1;
    let simulate409ForThread: string | undefined;

    const fetchImpl: typeof fetch = async (url, init) => {
      const endpoint = String(url);
      if (endpoint.includes("/api/issues/search")) {
        const q = new URL(endpoint).searchParams.get("q") || "";
        const matches = [...issueById.values()].filter((it) => String(it.description || "").includes(q));
        return Response.json({ issues: matches });
      }
      if (endpoint.endsWith("/api/issues") && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        if (simulate409ForThread && String(body.description).includes(simulate409ForThread)) {
          const existing = [...issueById.values()].find((it) => String(it.description).startsWith(String(body.description).split("\n")[0] + "\n"));
          simulate409ForThread = undefined;
          return Response.json({ code: "active_duplicate_issue", issue: existing }, { status: 409 });
        }
        const id = `00000000-0000-0000-0000-00000000000${seq++}`;
        const rec = { id, identifier: `PRLY-${seq}`, ...body };
        createdIssues.push(rec);
        issueById.set(id, rec);
        commentsByIssue.set(id, []);
        runsByIssue.set(id, [{ id: `run-${id}`, issue_id: id, workspace_id: "ws", agent_id: body.assignee_id, status: "completed" }]);
        return Response.json(rec);
      }
      if (endpoint.includes("/comments") && init?.method === "POST") {
        const issueId = endpoint.split("/api/issues/")[1]!.split("/")[0]!;
        const list = commentsByIssue.get(issueId) ?? [];
        const rec = { id: "c-" + (list.length + 1), content: JSON.parse(String(init.body)).content };
        list.push(rec);
        commentsByIssue.set(issueId, list);
        return Response.json(rec);
      }
      if (endpoint.includes("/comments")) {
        const issueId = endpoint.split("/api/issues/")[1]!.split("/")[0]!;
        return Response.json(commentsByIssue.get(issueId) ?? []);
      }
      if (endpoint.endsWith("/task-runs")) {
        const issueId = endpoint.split("/api/issues/")[1]!.split("/")[0]!;
        return Response.json(runsByIssue.get(issueId) ?? []);
      }
      if (endpoint.includes("/tasks/") && endpoint.endsWith("/cancel")) {
        const issueId = endpoint.split("/api/issues/")[1]!.split("/")[0]!;
        const runId = endpoint.split("/tasks/")[1]!.split("/cancel")[0]!;
        for (const r of runsByIssue.get(issueId) ?? []) {
          if (r.id === runId) r.status = "cancelled";
        }
        return Response.json({ ok: true });
      }
      if (endpoint.includes("/api/agents/")) {
        const id = endpoint.split("/api/agents/")[1]!;
        return Response.json({ id, workspace_id: "ws", model: "gpt-6.3-astra", service_tier: "default" });
      }
      if (endpoint.includes("/api/issues/")) {
        const id = endpoint.split("/api/issues/")[1]!;
        return Response.json(issueById.get(id) ?? {});
      }
      if (endpoint.includes("auth.test")) {
        return Response.json({ ok: true, user_id: "UOWNER" });
      }
      if (endpoint.includes("reactions.get")) {
        return Response.json({ ok: true, message: { reactions: [] } });
      }
      if (endpoint.includes("reactions.remove") || endpoint.includes("reactions.add")) {
        return Response.json({ ok: true });
      }
      throw new Error("unexpected fetch: " + endpoint);
    };

    const routerConfig = {
      multicaApiBaseUrl: "https://multica.test",
      multicaApiToken: "tok",
      multicaWorkspaceId: "ws",
      multicaProjectId: "proj",
      multicaAgentId: "reviewer-agent",
      multicaOperatorAgentId: "operator-agent",
      relayOwnerSlackUserId: "UOWNER",
      nativeMulticaReplies: true,
      slackReactionToken: "tok",
      store,
      readContext: async (e: SlackThreadEvent, opts?: { sinceTs?: string }) => {
        observedSinceTs.push(opts?.sinceTs);
        return emptyContext(e);
      },
    };

    // 1. Colleague opens thread -> Reviewer parent
    const e1: SlackThreadEvent = {
      teamId: "T1", channelId: "C1", threadTs: "100.001", messageTs: "100.001",
      senderUserId: "UCOLLEAGUE", text: "<@UOWNER> 请帮我给张三开 Redshift 权限",
      mention: { type: "user", id: "UOWNER" },
    };
    const r1 = await routeSlackThreadEvent(e1, routerConfig, fetchImpl);
    expect(r1.action).toBe("created");
    expect(createdIssues[0]).toMatchObject({ assignee_id: "reviewer-agent" });

    // 2. Perry replies -> Operator child sub-issue linked via parent_issue_id
    const e2: SlackThreadEvent = {
      teamId: "T1", channelId: "C1", threadTs: "100.001", messageTs: "100.002",
      senderUserId: "UOWNER", text: "<@UOWNER> 没问题，帮他开吧",
      mention: { type: "user", id: "UOWNER" },
    };
    const r2 = await routeSlackThreadEvent(e2, routerConfig, fetchImpl);
    expect(r2.action).toBe("created");
    expect(createdIssues[1]).toMatchObject({ assignee_id: "operator-agent", parent_issue_id: r1.issueId });

    // 3. Perry follows up -> comment on Operator child sub-issue
    const e3: SlackThreadEvent = {
      teamId: "T1", channelId: "C1", threadTs: "100.001", messageTs: "100.003",
      senderUserId: "UOWNER", text: "<@UOWNER> 顺便确认下 schema 权限",
      mention: { type: "user", id: "UOWNER" },
    };
    const r3 = await routeSlackThreadEvent(e3, routerConfig, fetchImpl);
    expect(r3).toEqual({ action: "comment_persisted", issueId: r2.issueId });

    // M5: Delete thread KV state while keeping message done key -> duplicate recovers & persists subtask r2.issueId into state
    const scope = digest("ws:proj:reviewer-agent");
    store.data.delete(`relay:${scope}:thread:${digest("T1:C1:100.001")}`);
    const dup = await routeSlackThreadEvent(e3, routerConfig, fetchImpl);
    expect(dup).toEqual({ action: "duplicate", issueId: r2.issueId });
    const recoveredState = JSON.parse(store.data.get(`relay:${scope}:thread:${digest("T1:C1:100.001")}`)!);
    expect(recoveredState.operatorIssueId).toBe(r2.issueId);

    // M6: Delete sent-context-index -> next message recovers history across BOTH parent & Operator subtask (sinceTs = 100.003)
    store.data.delete(`relay:${scope}:thread:${digest("T1:C1:100.001")}:sent-context-index`);
    observedSinceTs.length = 0;
    const e4: SlackThreadEvent = {
      teamId: "T1", channelId: "C1", threadTs: "100.001", messageTs: "100.004",
      senderUserId: "UOWNER", text: "<@UOWNER> 好了吗",
      mention: { type: "user", id: "UOWNER" },
    };
    await routeSlackThreadEvent(e4, routerConfig, fetchImpl);
    expect(observedSinceTs[0]).toBe("100.003");

    // M7: Parent completed, Operator subtask running -> clear KV and cancel MUST find & cancel subtask run!
    runsByIssue.get(r2.issueId!)![0]!.status = "running";
    store.data.clear();
    const cancelRes = await routeSlackThreadEvent(
      { ...e4, messageTs: "100.005", text: "<@UOWNER> cancel", operation: "cancel" },
      routerConfig,
      fetchImpl,
    );
    expect(cancelRes.action).toBe("cancelled");
    expect(runsByIssue.get(r2.issueId!)![0]!.status).toBe("cancelled");

    // B3: Perry opens Operator root thread -> clear KV -> cancel -> colleague posts new message -> MUST NOT enter Operator root!
    const opRootEv: SlackThreadEvent = {
      teamId: "T1", channelId: "C1", threadTs: "200.001", messageTs: "200.001",
      senderUserId: "UOWNER", text: "<@UOWNER> 帮我给张三开 Redshift 权限",
      mention: { type: "user", id: "UOWNER" },
    };
    const opRootRes = await routeSlackThreadEvent(opRootEv, routerConfig, fetchImpl);
    expect(issueById.get(opRootRes.issueId!)?.assignee_id).toBe("operator-agent");
    store.data.clear();
    // Cancel after KV loss
    await routeSlackThreadEvent(
      { ...opRootEv, messageTs: "200.002", text: "<@UOWNER> cancel", operation: "cancel" },
      routerConfig,
      fetchImpl,
    );
    // Colleague posts after cancellation ignoredThrough window
    const futureTs = String(Math.floor(Date.now() / 1000) + 10) + ".001";
    const colRes = await routeSlackThreadEvent(
      { ...opRootEv, messageTs: futureTs, senderUserId: "UCOLLEAGUE", text: "<@UOWNER> 帮我 merge #99" },
      routerConfig,
      fetchImpl,
    );
    expect(colRes.issueId).not.toBe(opRootRes.issueId);
    expect(issueById.get(colRes.issueId!)?.assignee_id).toBe("reviewer-agent");
    expect(issueById.get(colRes.issueId!)?.parent_issue_id).toBe(opRootRes.issueId);
    expect(commentsByIssue.get(opRootRes.issueId!)?.length).toBe(0);

    // M4: 409 returning existing earlier issue does NOT swallow follow-up message
    const m4Root: SlackThreadEvent = {
      teamId: "T1", channelId: "C1", threadTs: "300.001", messageTs: "300.001",
      senderUserId: "UCOLLEAGUE", text: "<@UOWNER> first",
      mention: { type: "user", id: "UOWNER" },
    };
    const m4Res1 = await routeSlackThreadEvent(m4Root, routerConfig, fetchImpl);
    store.data.clear();
    // Make search miss once so createIssue hits 409 with existing issue
    const savedSearch = fetchImpl;
    simulate409ForThread = digest("T1:C1:300.001");
    let missedOnce = false;
    const fetch409: typeof fetch = async (url, init) => {
      if (String(url).includes("/api/issues/search") && !missedOnce) {
        missedOnce = true;
        return Response.json({ issues: [] });
      }
      return savedSearch(url, init);
    };
    const m4Follow = await routeSlackThreadEvent(
      { ...m4Root, messageTs: "300.002", text: "<@UOWNER> second follow-up" },
      routerConfig,
      fetch409,
    );
    expect(m4Follow).toEqual({ action: "comment_persisted", issueId: m4Res1.issueId });
    expect(commentsByIssue.get(m4Res1.issueId!)?.length).toBe(1);

    // B3 live reassignment: Reviewer root reassigned to Operator in Multica while KV still cached -> colleague MUST NOT enter Operator root!
    const reassEv: SlackThreadEvent = {
      teamId: "T1", channelId: "C1", threadTs: "400.001", messageTs: "400.001",
      senderUserId: "UCOLLEAGUE", text: "<@UOWNER> review #1",
      mention: { type: "user", id: "UOWNER" },
    };
    const reassRes1 = await routeSlackThreadEvent(reassEv, routerConfig, fetchImpl);
    expect(issueById.get(reassRes1.issueId!)?.assignee_id).toBe("reviewer-agent");
    // Mutate live assignee to operator-agent while keeping stale KV cache
    issueById.get(reassRes1.issueId!)!.assignee_id = "operator-agent";
    const reassRes2 = await routeSlackThreadEvent(
      { ...reassEv, messageTs: "400.002", text: "<@UOWNER> colleague follow-up" },
      routerConfig,
      fetchImpl,
    );
    expect(reassRes2.issueId).not.toBe(reassRes1.issueId);
    expect(issueById.get(reassRes2.issueId!)?.assignee_id).toBe("reviewer-agent");
    expect(commentsByIssue.get(reassRes1.issueId!)?.length).toBe(0);

    // M7 empty subtask runs: parent completed, subtask has 0 runs yet -> cancel throws cancellation_pending (never premature no_active_run)
    runsByIssue.set(reassRes2.issueId!, []);
    await expect(
      routeSlackThreadEvent({ ...reassEv, messageTs: "400.003", text: "<@UOWNER> cancel", operation: "cancel" }, routerConfig, fetchImpl),
    ).rejects.toThrow("cancellation_pending");
  });

  it("keeps native envelopes slim and binds role into compact signed tickets (B1/M2)", () => {
    const ev: SlackThreadEvent = {
      teamId: "T1", channelId: "C1", threadTs: "10.001", messageTs: "10.002",
      senderUserId: "U1", text: "<@U1> check", mention: { type: "user", id: "U1" },
    };
    const bigCtx: ThreadContext = {
      anchorTs: "10.001", cutoffTs: "10.002", capturedAt: "2026-12-23T00:00:00Z",
      timeline: {
        status: "complete",
        messages: [{
          ts: "10.001", authorId: "U2", origin: "unknown", text: "huge ".repeat(1000), files: [],
          replies: { status: "complete", messages: [{ ts: "10.0015", authorId: "U1", origin: "unknown", text: "reply ".repeat(1000), files: [] }] },
        }],
      },
    };
    const fullTicket = routeTicket(ev, bigCtx, { team: "T1", owner: "U1", reviewChannel: "C1", localEnabled: true, key: "k" })!;
    const compactTicket = routeTicket(ev, bigCtx, { team: "T1", owner: "U1", localEnabled: false, key: "k", compact: true, role: "operator" })!;
    expect(fullTicket.length).toBeGreaterThan(5000);
    expect(compactTicket.length).toBeLessThan(400);
    const decoded = JSON.parse(Buffer.from(compactTicket.split(".")[1]!, "base64url").toString());
    expect(decoded.role).toBe("operator");

    const nativeEnv = buildEnvelope(ev, emptyContext(ev), undefined, { nativeReplies: true, parentIssueId: "p-1" });
    expect(nativeEnv).not.toContain("最终回复 Skill");
    expect(nativeEnv).toContain("由 Relay 自动发送");
    expect(nativeEnv).toContain('"parentIssueId":"p-1"');
  });

  it("verifies parent_issue_id on subtask delivery (M3), avoids blind done overwrite (M9), and propagates source_edited alert errors (N1)", async () => {
    const config = {
      teamId: "T1",
      slackContextToken: "user-test",
      allowedChannelIds: new Set(["C1", "DOWNER"]),
      allowedSenderIds: new Set(["UOWNER"]),
      targetUserIds: new Set(["UOWNER"]),
      blockedSenderIds: new Set(),
      blockedChannelIds: new Set(),
      multicaWorkspaceId: "ws",
      multicaProjectId: "proj",
      multicaAgentId: "reviewer-agent",
      multicaOperatorAgentId: "operator-agent",
      relayOwnerSlackUserId: "UOWNER",
      nativeMulticaReplies: true,
      kvRestApiUrl: "https://kv.test",
      multicaApiBaseUrl: "https://tasks.test",
      queueUrl: "https://queue.test",
      consumerUrl: "https://relay.test/api/queue/consume",
    } as RelayConfig;

    const ev: SlackThreadEvent = {
      teamId: "T1", channelId: "C1", threadTs: "100.001", messageTs: "100.002",
      senderUserId: "UOWNER", text: "<@UOWNER> 帮他开权限",
      mention: { type: "user", id: "UOWNER" },
    };
    const parentId = "00000000-0000-0000-0000-000000000001";
    const subId = "00000000-0000-0000-0000-000000000002";
    const job = replyJob(ev, subId);
    const rootScope = digest("ws:proj:reviewer-agent");
    const subScope = digest("ws:proj:operator-agent");

    const kv = new Map([
      ["relay:" + rootScope + ":thread:" + job.thread, JSON.stringify({ issueId: parentId, operatorIssueId: subId })],
      ["relay:" + rootScope + ":message:" + job.message + ":envelope", JSON.stringify({ eventPayload: ev, context: {} })],
    ]);
    let patchCalls = 0;
    let ownerNotified = false;
    let sourceText = ev.text;
    let subParentId: string | undefined = "wrong-parent";

    const send: typeof fetch = async (url, init) => {
      const endpoint = String(url);
      if (endpoint === config.kvRestApiUrl) {
        const [cmd, key, value, ...args] = JSON.parse(String(init?.body));
        if (cmd === "GET") return Response.json({ result: kv.get(key) ?? null });
        if (cmd === "SET") {
          if (args.includes("NX") && kv.has(key)) return Response.json({ result: null });
          kv.set(key, value);
          return Response.json({ result: "OK" });
        }
      }
      if (endpoint.endsWith("/issues/" + subId) && init?.method === "PATCH") {
        patchCalls++;
        return Response.json({ id: subId });
      }
      if (endpoint.endsWith("/issues/" + subId)) {
        return Response.json({
          id: subId, identifier: "PRLY-2", title: "op", project_id: "proj",
          parent_issue_id: subParentId,
          assignee_type: "agent", assignee_id: "operator-agent",
          description: `<!-- relay-subtask:${subScope}:${job.thread} -->\n` + JSON.stringify({ eventPayload: ev }),
        });
      }
      if (endpoint.endsWith("/task-runs")) {
        return Response.json([{
          id: "run-1", workspace_id: "ws", issue_id: subId, agent_id: "operator-agent",
          status: "completed", result: { output: "已为张三授予只读权限。" },
          usage: [{ model: "gpt-6.3-astra" }],
        }]);
      }
      if (endpoint.includes("/conversations.replies?")) {
        return Response.json({
          ok: true,
          messages: [
            { ts: ev.messageTs, thread_ts: ev.threadTs, user: ev.senderUserId, text: sourceText },
            { ts: "100.009", thread_ts: ev.threadTs, user: "UOWNER", blocks: [{ block_id: "relay-delivery-" + digest("relay:" + rootScope + ":reply:" + job.message) }] },
          ],
        });
      }
      if (endpoint.includes("/auth.test")) {
        return Response.json({ ok: true, user_id: "UOWNER", team_id: "T1" });
      }
      if (endpoint.includes("/conversations.history?")) {
        return Response.json({
          ok: true,
          messages: [{
            ts: "100.010",
            user: "UOWNER",
            blocks: [{ block_id: "relay-delivery-" + digest("relay:" + rootScope + ":failure:" + job.message) }],
          }],
        });
      }
      if (endpoint.endsWith("/chat.postMessage")) {
        const body = JSON.parse(String(init?.body));
        if (body.channel === "DOWNER") {
          ownerNotified = true;
          expect(body.text).toContain("被编辑");
          return Response.json({ ok: true, channel: body.channel, ts: "100.010" });
        }
        return Response.json({ ok: true, channel: body.channel, ts: "100.009" });
      }
      throw new Error("unexpected fetch: " + endpoint);
    };

    // M3: mismatched parent_issue_id rejected
    expect(await deliverReply(job, config, send, "bot-tok", undefined, undefined, "perry-slack", {}, "DOWNER")).toBe("reply_scope_rejected");

    // Valid parent_issue_id + edited source notifies owner before returning source_changed
    subParentId = parentId;
    sourceText = "<@UOWNER> 帮他开权限（已编辑）";
    expect(await deliverReply(job, config, send, "bot-tok", undefined, undefined, "perry-slack", {}, "DOWNER")).toBe("source_changed");
    expect(ownerNotified).toBe(true);

    // Unedited source delivers and does NOT unconditionally overwrite issue status to done (M9)
    sourceText = ev.text;
    expect(await deliverReply(job, config, send, "bot-tok", undefined, undefined, "perry-slack", {}, "DOWNER")).toBe("sent");
    expect(patchCalls).toBe(0);
  });

  it("defers offline-runtime jobs in DurableOutbox without incrementing failure count (M8)", async () => {
    const kv = new Map<string, string>();
    const zset = new Map<string, number>();
    const send: typeof fetch = async (_url, init) => {
      const cmd = JSON.parse(String(init?.body)) as string[];
      if (cmd[0] === "EVAL" && cmd[1]?.includes("redis.call('exists'")) {
        const key = cmd[3]!, entry = cmd[5]!, score = Number(cmd[6]!);
        kv.set(key, entry);
        zset.set(key, score);
        return Response.json({ result: 1 });
      }
      if (cmd[0] === "ZRANGEBYSCORE") {
        return Response.json({ result: [...zset.keys()] });
      }
      if (cmd[0] === "SET") {
        kv.set(cmd[1]!, cmd[2]!);
        return Response.json({ result: "OK" });
      }
      if (cmd[0] === "GET") {
        return Response.json({ result: kv.get(cmd[1]!) ?? null });
      }
      if (cmd[0] === "EVAL" && cmd[1]?.includes("zrem")) {
        const key = cmd[3]!, next = cmd[7]!, score = Number(cmd[8]!);
        if (next) { kv.set(key, next); zset.set(key, score); }
        else { kv.delete(key); zset.delete(key); }
        return Response.json({ result: 1 });
      }
      return Response.json({ result: "OK" });
    };
    const cfg = loadRelayConfig(baseEnv);
    const outbox = new DurableOutbox(cfg, send, () => 1_700_000_000_000);
    await outbox.schedule({ senderUserId: "UOWNER" });
    await outbox.drain(async () => Response.json({ action: "deferred", reason: "operator_runtime_offline" }, { status: 202 }));
    const saved = [...kv.entries()].find(([k]) => k.includes(":job:") && !k.endsWith(":lock"))?.[1];
    expect(JSON.parse(saved!).failures).toBe(0);
  });
});
