import { describe, expect, it } from "vitest";
import type { RelayConfig } from "../src/config.js";
import { agentSlackText, deliverReply, replyJob } from "../src/worker-reply.js";
import { digest, type SlackThreadEvent } from "../src/thread-router.js";
import { createHmac } from "node:crypto";
import { agentBody } from "../src/slack-message-text.js";

const config = {
  teamId: "T1",
  slackContextToken:"user-test",
  allowedChannelIds: new Set(["D1"]),
  allowedSenderIds: new Set(["U1"]),
  targetUserIds: new Set(["U1"]),
  blockedSenderIds: new Set(),
  blockedChannelIds: new Set(),
  multicaWorkspaceId: "workspace",
  multicaProjectId: "project",
  multicaAgentId: "agent",
  kvRestApiUrl: "https://kv.test",
  multicaApiBaseUrl: "https://tasks.test",
  queueUrl: "https://queue.test",
  consumerUrl: "https://relay.test/api/queue/consume",
} as RelayConfig;
const event = {
  teamId: "T1",
  channelId: "D1",
  senderUserId: "U1",
  messageTs: "10.001",
  threadTs: "10.001",
  text: "<@U1> test",
  mention: { type: "user" as const, id: "U1" },
};
const issueId = "00000000-0000-0000-0000-000000000001";

it("does not wrap Slack inline code in unsupported bold markers",()=>{
  expect(agentSlackText('新增模型放在 **`dbt`**。\n- **`flow` 负责调度**。\n**Done**'))
    .toBe('新增模型放在 `dbt`。\n- `flow` 负责调度。\n*Done*');
});

it("delivers a valid Chinese answer whose signed transport exceeds the display limit",async()=>{
  const f=fixture(event,"user-test","intent1.fixture");
  const packet={text:"已核查。".repeat(2500),seconds:42,tools:[],reviews:[]};
  const body=Buffer.from(JSON.stringify(packet)).toString("base64url");
  f.state.output="relay-agent/1 "+body+"."+createHmac("sha256","key").update("agent-result/1:intent1.fixture:"+body).digest("hex");
  expect(f.state.output.length).toBeGreaterThan(32000);
  expect(await deliverReply(f.job,config,f.send,undefined,undefined,"key")).toBe("sent");
  expect(f.posted()?.text).toContain(packet.text);
});
function fixture(source: SlackThreadEvent = event, readIdentity = source.channelId.startsWith("D") ? "user-test" : "bot-test", ticket="ticket", replyContext?: unknown) {
  const event = source;
  const job = replyJob(event, issueId),
    scope = digest("workspace:project:agent");
  const values = new Map([
    ["relay:" + scope + ":thread:" + job.thread, JSON.stringify({ issueId })],
    [
      "relay:" + scope + ":message:" + job.message + ":envelope",
      JSON.stringify({ eventPayload: event, context:{githubReviewTicket:ticket}, replyContext }),
    ],
  ]);
  let posted: Record<string, unknown> | undefined;
  const state = {
    posts: 0,
    sourceText: event.text,
    sourceAppId: event.sourceAppId,
    sourceBotId: event.sourceBotId,
    sourceProfile: undefined as unknown,
    runStatus: "completed",
    previousOutputs: [] as string[],
    loseResponse: false,
    queued: 0,
    output: "test reply",
    run: {} as Record<string, unknown>,
  };
  const send: typeof fetch = async (url, init) => {
    const endpoint = String(url);
    if (endpoint === config.kvRestApiUrl) {
      const [cmd, key, value, ...args] = JSON.parse(String(init?.body));
      if (cmd === "GET")
        return Response.json({ result: values.get(key) ?? null });
      if (cmd === "SET") {
        if (args.includes("NX") && values.has(key))
          return Response.json({ result: null });
        values.set(key, value);
        return Response.json({ result: "OK" });
      }
    }
    if (endpoint.endsWith("/task-runs"))
      return Response.json([
        ...state.previousOutputs.map(output=>({id:"previous",workspace_id:"workspace",issue_id:issueId,agent_id:"agent",status:"completed",result:{output}})),
        {
          id: "run",
          workspace_id: "workspace",
          issue_id: issueId,
          agent_id: "agent",
          status: state.runStatus,
          result: { output: state.output },
          usage: [{model:"test-model"}],
          ...state.run,
        },
      ]);
    if (endpoint.endsWith("/issues/" + issueId))
      return Response.json({
        id: issueId,
        title: "request",
        identifier: "TASK-6",
        project_id: "project",
        assignee_type: "agent",
        assignee_id: "agent",
        description:
          "<!-- relay-thread:" +
          scope +
          ":" +
          job.thread +
          " -->\n" +
          JSON.stringify({ eventPayload: event }),
      });
    if (endpoint.includes("/conversations.replies?")) {
      expect(new Headers(init?.headers).get("authorization")).toBe("Bearer " + readIdentity);
      return Response.json({
        ok: true,
        messages: [
          { ts: event.threadTs, user: event.senderUserId, text: state.sourceText, app_id:state.sourceAppId, bot_id:state.sourceBotId,bot_profile:state.sourceProfile },
          ...(event.messageTs!==event.threadTs ? [{ts:event.messageTs,thread_ts:event.threadTs,user:event.senderUserId,text:state.sourceText,app_id:state.sourceAppId,bot_id:state.sourceBotId,bot_profile:state.sourceProfile}] : []),
          ...(posted ? [posted] : []),
        ],
      });
    }
    if (endpoint.endsWith("/chat.postMessage")) {
      expect(new Headers(init?.headers).get("authorization")).toBe("Bearer user-test");
      const body = JSON.parse(String(init?.body));
      expect(body.channel).toBe(event.channelId);
      expect(body.thread_ts).toBe(event.threadTs);
      state.posts++;
      posted = { ...body, ts: "11.001", user: "U1" };
      if (state.loseResponse) throw new Error("timeout");
      return Response.json({ ok: true, channel: event.channelId, ts: "11.001" });
    }
    if (endpoint.startsWith(config.queueUrl + "/")) {
      state.queued++;
      return Response.json({ messageId: "message" });
    }
    throw new Error("unexpected request");
  };
  return { state, job, send, posted:()=>posted };
}

describe("review footer on the real Worker delivery path", () => {
  function receipt(status:string) {
    const payload=Buffer.from(JSON.stringify({repo:"team/repo",number:19,review:status==="INCOMPLETE"?null:123,
      sha:"a".repeat(40),seconds:145,text:status==="INCOMPLETE"?"暂缓审批\n字段查询未完成":"已 Approve\n上轮问题已修复",
      status,branch:"fix/review",tools:[{name:"GitHub",count:12,failed:0},{name:"Redshift",count:3,failed:status==="INCOMPLETE"?1:0}]})).toString("base64url");
    return "relay-review/2 "+payload+"."+createHmac("sha256","key").update("receipt:ticket:"+payload).digest("hex");
  }
  it.each(["APPROVE","INCOMPLETE"])("keeps %s evidence counts in context blocks with truthful links", async status=>{
    const f=fixture(); f.state.output=receipt(status);
    expect(await deliverReply(f.job,config,f.send,undefined,undefined,"key","perry")).toBe("sent");
    const message=f.posted() as {blocks:{type:string;text?:{text:string};elements?:{text:string}[]}[];text:string};
    const body=message.blocks.filter(b=>b.type==="section").map(b=>b.text!.text).join("");
    const footer=message.blocks.filter(b=>b.type==="context").map(b=>b.elements![0].text).join("\n");
    expect(body).not.toContain("Redshift");
    expect(footer).toContain("⏱ 2m 25s · 🤖 test-model");
    expect(footer).toContain("Redshift ×3");
    expect(footer).toContain("TASK-6");
    expect(footer).toContain("`fix/review`");
    expect(footer.includes("pullrequestreview-123")).toBe(status!=="INCOMPLETE");
    expect(footer.includes("1 次未取得结果")).toBe(status==="INCOMPLETE");
    expect(message.text).toContain("Redshift ×3");
    expect(agentBody({...message,app_id:"A1"})).toBe(body);
    expect(await deliverReply(f.job,config,f.send,undefined,undefined,"key","perry")).toBe("already_sent");
    expect(f.state.posts).toBe(1);
  });
  it("does not send an unverifiable review receipt",async()=>{
    const f=fixture(); f.state.output=receipt("APPROVE");
    expect(await deliverReply(f.job,config,f.send,undefined,undefined,"wrong","perry")).toBe("invalid_review_receipt");
    expect(f.state.posts).toBe(0);
  });
});
describe("Worker self-DM replies", () => {
  it("checks delivery in the original thread and deduplicates repeated jobs", async () => {
    const { state, job, send } = fixture();
    expect(await deliverReply(job, config, send)).toBe("sent");
    expect(await deliverReply(job, config, send)).toBe("already_sent");
    expect(state.posts).toBe(1);
  });
  it("rechecks user-bot grants and the exact frozen bot and app before sending", async () => {
    const settings = { ...config, allowedUserAppIds: new Set(["ABOTAPP"]),
      allowedUserBotGrants: new Set(["U2:ABOTAPP:BBOTID", "U2:ABOTAPP:BOTHER", "U2:AOTHER:BBOTID"]) };
    const source = { ...event, senderUserId: "U2", sourceAppId: "ABOTAPP", sourceBotId: "BBOTID", messageTs: "10.002" };
    const good = fixture(source);
    good.state.sourceProfile = { id: "BBOTID", app_id: "ABOTAPP" };
    expect(await deliverReply(good.job, settings, good.send, undefined, "D1:U2")).toBe("sent");
    expect(good.state.posts).toBe(1);
    for (const change of [{ sourceBotId: "BOTHER" }, { sourceAppId: "AOTHER" }, { sourceBotId: undefined },
      { sourceAppId: undefined }, { sourceProfile: { id: "BOTHER" } }]) {
      const f = fixture(source);
      Object.assign(f.state, change);
      expect(await deliverReply(f.job, settings, f.send, undefined, "D1:U2")).toBe("source_changed");
      expect(f.state.posts).toBe(0);
    }
    const revoked = fixture(source);
    expect(await deliverReply(revoked.job, { ...settings, allowedUserBotGrants: new Set() },
      revoked.send, undefined, "D1:U2")).toBe("reply_scope_rejected");
    expect(await deliverReply(revoked.job, settings, revoked.send)).toBe("reply_scope_rejected");
    expect(revoked.state.posts).toBe(0);
  });
  it("replies once to a trusted delegated request and rechecks its exact source",async()=>{
    const settings={...config,allowedUserAppIds:new Set(['ATRUSTED','AOTHER'])};
    const source={...event,sourceAppId:'ATRUSTED',messageTs:'11.001'};
    const success=fixture(source);
    expect(await deliverReply(success.job,settings,success.send)).toBe('sent');
    expect(await deliverReply(success.job,settings,success.send)).toBe('already_sent');
    expect(success.state.posts).toBe(1);
    for(const change of [{sourceAppId:'AOTHER'},{sourceAppId:undefined},{sourceBotId:'BAGENT'}]){
      const f=fixture(source);Object.assign(f.state,change);
      expect(await deliverReply(f.job,settings,f.send)).toBe('source_changed');
      expect(f.state.posts).toBe(0);
    }
    const revoked=fixture(source);
    expect(await deliverReply(revoked.job,config,revoked.send)).toBe('reply_scope_rejected');
    expect(revoked.state.posts).toBe(0);
    const human=fixture();human.state.sourceAppId='ATRUSTED';
    expect(await deliverReply(human.job,settings,human.send)).toBe('source_changed');
  });
  it("recovers a lost response by reading the thread", async () => {
    const { state, job, send } = fixture();
    state.loseResponse = true;
    await expect(deliverReply(job, config, send)).rejects.toThrow("timeout");
    expect(await deliverReply(job, config, send)).toBe("sent");
    expect(state.posts).toBe(1);
  });
  it("rejects a changed source and a changed channel policy", async () => {
    const { state, job, send } = fixture();
    state.sourceText = "edited";
    expect(await deliverReply(job, config, send)).toBe("source_changed");
    expect(
      await deliverReply(
        job,
        { ...config, allowedChannelIds: new Set(["D2"]) },
        send,
      ),
    ).toBe("reply_scope_rejected");
    expect(state.posts).toBe(0);
  });
  it("defers a running task and bounds attempts", async () => {
    const { state, job, send } = fixture();
    state.runStatus = "running";
    expect(await deliverReply(job, config, send)).toBe("waiting");
    expect(await deliverReply({ ...job, attempt: 180 }, config, send)).toBe(
      "reply_wait_expired",
    );
    expect(state.posts).toBe(0);
    expect(state.queued).toBe(1);
    expect(await deliverReply({ ...job, attempt: 90 }, config, send)).toBe("waiting");
  });
});

it("reads the approved channel with the app identity and replies as the owner", async () => {
  const scoped = {...config, allowedChannelIds: new Set(["D1","C2"])};
  const {job,send,state} = fixture({...event,channelId:"C2"});
  expect(await deliverReply(job,scoped,send)).toBe("reply_scope_rejected");
  expect(await deliverReply(job,scoped,send,"bot-test")).toBe("sent");
  expect(state.posts).toBe(1);
  const foreign = fixture({...event,channelId:"C3"});
  expect(await deliverReply(foreign.job,scoped,foreign.send,"bot-test")).toBe("reply_scope_rejected");
  const colleague = fixture({...event,channelId:"C2",senderUserId:"U2"});
  expect(await deliverReply(colleague.job,scoped,colleague.send,"bot-test")).toBe("reply_scope_rejected");
});

describe("channel-specific trigger permissions", () => {
  const scoped = {...config, allowedChannelIds:new Set(["D1","C2","C3"])};
  const grants = "C2:U2,C2:U3";
  it.each([
    ["C2","U2","sent"], ["C2","U3","sent"], ["C2","U4","reply_scope_rejected"],
    ["C3","U2","reply_scope_rejected"], ["D1","U3","reply_scope_rejected"], ["D1","U1","sent"],
  ])("checks the trigger and verifies the owner's reply for %s / %s",async (channelId,senderUserId,want) => {
    const f = fixture({...event,channelId,senderUserId});
    expect(await deliverReply(f.job,scoped,f.send,"bot-test",grants)).toBe(want);
    expect(f.state.posts).toBe(want === "sent" ? 1 : 0);
  });
  it("honors a sender block even with a channel grant",async () => {
    const f = fixture({...event,channelId:"C2",senderUserId:"U2"});
    expect(await deliverReply(f.job,{...scoped,blockedSenderIds:new Set(["U2"])},f.send,"bot-test",grants)).toBe("reply_scope_rejected");
  });
});

it.each(["D9","G9","C9"])("uses the owner's identity for a self-assignment in %s",async(channelId)=>{
  const scoped = {...config,selfAssignScope:"all" as const};
  const owner = fixture({...event,channelId},"user-test");
  expect(await deliverReply(owner.job,scoped,owner.send,"bot-test","C1:U2")).toBe("sent");
  const other = fixture({...event,channelId,senderUserId:"U2"});
  expect(await deliverReply(other.job,scoped,other.send,"bot-test","C1:U2")).toBe("reply_scope_rejected");
});

it("replies to a colleague's granted DM thread and rejects revoked or mismatched grants",async()=>{
  const scoped={...config,allowedChannelIds:new Set(["D1","D2","D3"])};
  const grants="D2:U2,D3:U3";
  const source={...event,channelId:"D2",senderUserId:"U2",threadTs:"9.001"};
  const packet={text:"已核实",seconds:1,tools:[{name:"Jira",count:1,failed:0}],reviews:[]};
  const body=Buffer.from(JSON.stringify(packet)).toString("base64url");
  for(const [change,policy,want] of [
    [{},grants,"sent"], [{senderUserId:"U3"},grants,"reply_scope_rejected"],
    [{channelId:"D3"},grants,"reply_scope_rejected"], [{},"D3:U3","reply_scope_rejected"],
  ] as const){
    const f=fixture({...source,...change},"user-test","intent1.fixture");
    f.state.output="relay-agent/1 "+body+"."+createHmac("sha256","key").update("agent-result/1:intent1.fixture:"+body).digest("hex");
    expect(await deliverReply(f.job,scoped,f.send,"bot-test",policy,"key")).toBe(want);
    expect(f.state.posts).toBe(want==="sent"?1:0);
    if(want==="sent") expect(f.posted()).toMatchObject({channel:"D2",thread_ts:"9.001"});
  }
  const blocked=fixture(source);
  expect(await deliverReply(blocked.job,{...scoped,blockedChannelIds:new Set(["D2"])},blocked.send,"bot-test",grants))
    .toBe("reply_scope_rejected");
});

it("posts one truthful notice if a semantic task exhausts the wait window",async()=>{
  const f=fixture(event,"user-test","intent1.test");
  f.state.runStatus="running";
  const job={...f.job,attempt:180};
  expect(await deliverReply(job,config,f.send)).toBe("sent");
  expect(f.posted()?.text).toContain("尚未收到完成回执");
  expect(await deliverReply(job,config,f.send)).toBe("already_sent");
});

it("binds a business result to its request, original self-thread and currently granted channel",async()=>{
  const f=fixture(event,"user-test","intent1.fixture");
  const body=Buffer.from(JSON.stringify({text:"只读排查：已核实",seconds:12,tools:[{name:"Jira",count:1,failed:0}]})).toString("base64url");
  f.state.output="relay-business/1 "+body+"."+createHmac("sha256","key").update("business-result/1:intent1.fixture:"+body).digest("hex");
  expect(await deliverReply(f.job,config,f.send,undefined,undefined,"key","perry",{})).toBe("reply_scope_rejected");
  expect(f.state.posts).toBe(0);
  expect(await deliverReply(f.job,config,f.send,undefined,undefined,"wrong","perry",{businessChannel:"C2",businessTestDm:"D1"})).toBe("invalid_business_receipt");
  expect(await deliverReply(f.job,config,f.send,undefined,undefined,"key","perry",{businessChannel:"C2",businessTestDm:"D1"})).toBe("sent");
  expect(f.posted()?.text).toContain("Jira ×1");
  expect(f.posted()?.text).not.toContain("GitHub 审批");
});

it("delivers an additional channel's business result only while its exact sender grant remains active",async()=>{
  const scoped={...config,allowedChannelIds:new Set(["D1","C2","C3"])};
  const grants="C2:U2,C2:U3,C3:U3";
  const body=Buffer.from(JSON.stringify({text:"已核实业务问题",seconds:12,tools:[{name:"Jira",count:1,failed:0}]})).toString("base64url");
  for(const sender of ["U2","U3"]){
    const f=fixture({...event,channelId:"C3",senderUserId:sender},"bot-test","intent1.fixture");
    f.state.output="relay-business/1 "+body+"."+createHmac("sha256","key").update("business-result/1:intent1.fixture:"+body).digest("hex");
    expect(await deliverReply(f.job,scoped,f.send,"bot-test",grants,"key","perry",{businessGrants:grants}))
      .toBe(sender==="U3"?"sent":"reply_scope_rejected");
    if(sender==="U3") expect(f.posted()?.thread_ts).toBe(event.threadTs);
  }
  const revoked=fixture({...event,channelId:"C3",senderUserId:"U3"},"bot-test","intent1.fixture");
  revoked.state.output="relay-business/1 "+body+"."+createHmac("sha256","key").update("business-result/1:intent1.fixture:"+body).digest("hex");
  expect(await deliverReply(revoked.job,scoped,revoked.send,"bot-test",grants,"key","perry",{businessGrants:"C2:U3"})).toBe("reply_scope_rejected");
  expect(revoked.state.posts).toBe(0);
});


it("renders native tools and model in the footer without activating injected mentions",async()=>{
  const f=fixture(event,"user-test","intent1.fixture");
  const packet={text:"**Done** [review](https://github.com/team/repo/pull/1) <@U2> <!channel>",seconds:42,
    tools:[{name:"Redshift",count:2,failed:0}],models:["host-model"],reviews:[]};
  const body=Buffer.from(JSON.stringify(packet)).toString("base64url");
  f.state.output="relay-agent/1 "+body+"."+createHmac("sha256","key").update("agent-result/1:intent1.fixture:"+body).digest("hex");
  expect(await deliverReply(f.job,config,f.send,undefined,undefined,"key","test",{})).toBe("sent");
  const message=f.posted() as {blocks:Array<{type:string;text?:{type:string;text:string};elements?:unknown[]}>};
  expect(message.blocks[0].text?.type).toBe("mrkdwn");
  expect(message.blocks[0].text?.text).toContain("*Done*");
  expect(message.blocks[0].text?.text).toContain("&lt;@U2&gt;");
  expect(message.blocks[0].text?.text).toContain("&lt;!channel&gt;");
  expect(JSON.stringify(message.blocks.filter(x=>x.type==="context"))).toContain("host-model");
  expect(agentSlackText("[PR](https://github.com/t/r/pull/1)")).toBe("<https://github.com/t/r/pull/1|PR>");
});


it("suppresses signed internal failures in channels but keeps private diagnostics and real answers",async()=>{
  const packet={text:"任务暂时未完成，内部诊断已保留。",seconds:0,tools:[],reviews:[],internalFailure:true};
  const body=Buffer.from(JSON.stringify(packet)).toString('base64url');
  const output='relay-agent/1 '+body+'.'+createHmac('sha256','key').update('agent-result/1:ticket:'+body).digest('hex');
  const group={...event,channelId:'C1'};
  const settings={...config,allowedChannelIds:new Set(['D1','C1'])};
  for(const text of [output,'本次未启动执行：请求校验、语义判断或读取任务状态未能完成。请在原线程重试。']){
    const f=fixture(group); f.state.output=text;
    expect(await deliverReply(f.job,settings,f.send,'bot-test',undefined,'key')).toBe('internal_failure_suppressed');
    expect(f.state.posts).toBe(0);
  }
  const dm=fixture();dm.state.output=output;
  expect(await deliverReply(dm.job,config,dm.send,undefined,undefined,'key')).toBe('sent');
  const normal=fixture(group);normal.state.output='需要确认业务所说的活跃用户是否包含试用账号。';
  expect(await deliverReply(normal.job,settings,normal.send,'bot-test')).toBe('sent');
});

it('routes an authenticated failed run to the owner DM, never to its source group',async()=>{
  const group={...event,channelId:'C1'};
  const f=fixture(group);
  const packet={text:'internal diagnostic',seconds:0,tools:[],reviews:[],internalFailure:true,failureCode:'model_not_found'};
  const body=Buffer.from(JSON.stringify(packet)).toString('base64url');
  f.state.output='relay-agent/1 '+body+'.'+createHmac('sha256','key').update('agent-result/1:ticket:'+body).digest('hex');
  const posts:any[]=[];
  const send:typeof fetch=async(url,init)=>{
    const path=String(url);
    if(path.includes('/auth.test'))return Response.json({ok:true,user_id:'U1',team_id:'T1'});
    if(path.includes('/conversations.history'))return Response.json({ok:true,messages:posts});
    if(path.endsWith('/chat.postMessage')) {
      const message=JSON.parse(String(init?.body));expect(message.channel).toBe('DOWNER');
      posts.push({...message,user:'U1',ts:'20.001'});
      return Response.json({ok:true,channel:'DOWNER',ts:'20.001'});
    }
    return f.send(url,init);
  };
  const settings={...config,allowedChannelIds:new Set(['D1','C1','DOWNER'])};
  for(let i=0;i<2;i++)expect(await deliverReply(f.job,settings,send,'bot-test',undefined,'key',undefined,{},'DOWNER')).toBe('failure_owner_notified');
  expect(posts).toHaveLength(1);expect(f.state.posts).toBe(0);
});

it('delivers the unique recovered result after a signed internal failure, without accepting two successful runs',async()=>{
  const f=fixture();
  const body=Buffer.from(JSON.stringify({text:'failed',seconds:0,tools:[],reviews:[],internalFailure:true})).toString('base64url');
  f.state.previousOutputs=['relay-agent/1 '+body+'.'+createHmac('sha256','key').update('agent-result/1:ticket:'+body).digest('hex')];
  f.state.runStatus='running';
  expect(await deliverReply(f.job,config,f.send,undefined,undefined,'key')).toBe('waiting');
  expect(f.state.posts).toBe(0);
  f.state.runStatus='completed';
  expect(await deliverReply(f.job,config,f.send,undefined,undefined,'key')).toBe('sent');
  const ambiguous=fixture();ambiguous.state.previousOutputs=['another successful result'];
  expect(await deliverReply(ambiguous.job,config,ambiguous.send,undefined,undefined,'key')).toBe('ambiguous_run');
  expect(ambiguous.state.posts).toBe(0);
});

it('keeps a signed disconnected task quiet and delivers the recovered result once',async()=>{
  const f=fixture(event,'user-test','intent1.fixture');
  const body=Buffer.from(JSON.stringify({text:'saved',seconds:61,tools:[],reviews:[],internalFailure:true,failureCode:'model_network_wait'})).toString('base64url');
  const paused='relay-agent/1 '+body+'.'+createHmac('sha256','key').update('agent-result/1:intent1.fixture:'+body).digest('hex');
  f.state.output=paused;
  expect(await deliverReply(f.job,config,f.send,undefined,undefined,'key')).toBe('waiting');
  expect(f.state.posts).toBe(0);
  f.state.previousOutputs=[paused];f.state.output='已核查并完成。';
  expect(await deliverReply(f.job,config,f.send,undefined,undefined,'key')).toBe('sent');
  expect(await deliverReply(f.job,config,f.send,undefined,undefined,'key')).toBe('already_sent');
  expect(f.state.posts).toBe(1);
});

describe("native Multica Markdown", () => {
  const native = {...config, nativeMulticaReplies: true};
  it("keeps a link intact across the section limit and attaches stats to the verified delivery", async () => {
    const f = fixture(event, "user-test", "", {status: "available", model: "configured"});
    const prefix = "🙂".repeat(2990);
    f.state.output = prefix + "[review](https://github.com/team/repo/pull/19) **done** <!channel>";
    f.state.run = {started_at: "2026-01-01T00:00:00Z", completed_at: "2026-01-01T01:02:25+01:00"};
    expect(await deliverReply(f.job, native, f.send, undefined, undefined, undefined, "perry-slack")).toBe("sent");
    expect(f.posted()?.blocks).toEqual([
      {type: "section", text: {type: "mrkdwn", text: prefix, verbatim: true}},
      {type: "section", text: {type: "mrkdwn", text: "<https://github.com/team/repo/pull/19|review> *done* &lt;!channel&gt;", verbatim: true}},
      {type: "context", elements: [{type: "mrkdwn", text: "⏱ 2m 25s · 🤖 test-model"}]},
      {type: "context", elements: [{type: "mrkdwn", text: `<https://tasks.test/perry-slack/issues/${issueId}|TASK-6>`}]},
      {type: "context", block_id: expect.stringMatching(/^relay-delivery-/), elements: [{type: "plain_text", text: "Sent by 🤖 Perry’s Agent"}]},
    ]);
    expect(await deliverReply(f.job, native, f.send)).toBe("already_sent");
  });
  it.each([
    [null, null, "available", "🤖 configured"],
    ["nonsense", "2026-01-01T01:00:00Z", "available", "🤖 configured"],
    ["2026-02-30T01:00:00Z", "2026-03-10T01:00:00Z", "available", "🤖 configured"],
    ["2026-01-01T01:00:00Z", "2026-01-01T00:00:00Z", "unavailable", ""],
    ["2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z", "available", "⏱ 0s · 🤖 configured"],
  ])("renders only known run metadata (%s, %s, %s)", async (started_at, completed_at, status, stats) => {
    const f = fixture(event, "user-test", "ticket", {status, model: "configured"});
    f.state.run = {usage: [], started_at, completed_at};
    await deliverReply(f.job, native, f.send, undefined, undefined, undefined, "/invalid");
    expect(f.posted()?.text).toBe("test reply\n\n" + (stats ? stats + "\n" : "") + "Sent by 🤖 Perry’s Agent");
  });
  it.each([undefined, false])("preserves plain replies with flag %s", async flag => {
    const f = fixture();
    f.state.output = "**done**";
    await deliverReply(f.job, {...config, nativeMulticaReplies: flag}, f.send, undefined, undefined, undefined, "perry");
    expect(f.posted()?.blocks).toMatchObject([
      {type: "section", text: {type: "plain_text", text: "**done**"}}, {type: "context", block_id: expect.any(String)},
    ]);
  });
  it("preserves the short review acknowledgement check and signed protocol checks", async () => {
    const setup = () => fixture({...event, text: "<@U1> review"}, "user-test", "");
    for (const output of ["收到", "收到。以下是审查结果。".repeat(20)]) {
      const f = setup();
      f.state.output = output;
      await deliverReply(f.job, native, f.send);
      expect(f.posted()?.text).toContain(output.length < 100 ? "没有启动 GitHub 审查" : output);
    }
    for (const output of ["relay-business/1 bad", "relay-agent/1 bad", "relay-review/2 bad"]) {
      const f = setup();
      f.state.output = output;
      expect(await deliverReply(f.job, native, f.send)).toMatch(/^invalid_/);
      expect(f.state.posts).toBe(0);
    }
  });
});
