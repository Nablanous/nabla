import {
  EnvironmentId,
  NABLA_NETWORK_ENVIRONMENT_ID,
  NABLA_ORG_NOTICES_ROW,
  nablaNetworkMessageText,
  type OrchestrationV2TurnItem,
  ThreadId,
} from "@nabla-engine/contracts";
import { afterEach, beforeEach, describe, expect, it } from "vite-plus/test";

import { setNablaEmbedded } from "./nablaEmbedded";
import {
  assistantNameFrom,
  orgMessageAssistant,
  orgMessageSession,
  orgMessageThread,
  receivedOrgMessageOf,
  receivedOrgNoticesOf,
  sentOrgMessagesOf,
} from "./orgMessage.logic";

const call = (over: object = {}) =>
  ({
    type: "dynamic_tool",
    status: "completed",
    toolName: "mcp__nabla-engine__nabla_org_message_send",
    input: { to: " thread:quality ", text: "Is #1714 ready?\n", requestId: "r1" },
    output: { id: "om_1", to: "thread:quality", state: "delivered", note: "Delivered." },
    ...over,
  }) as unknown as OrchestrationV2TurnItem;

/** What Nabla answers for one recipient of a network message. */
const landed = (to: string, over: object = {}) => ({
  id: "nm_01MB5DW9R4XR8W6DNR25JC19XQ",
  to,
  state: "queued",
  note: "Queued.",
  ...over,
});
const networkCall = (to: string, output: unknown, message = "Is the deck ready?") =>
  call({
    toolName: "mcp__nabla-engine__nabla_network_send",
    input: { to, message, requestId: "r1" },
    output,
  });

describe("a message an agent sent to another agent", () => {
  beforeEach(() => setNablaEmbedded(true));
  afterEach(() => setNablaEmbedded(false));

  it("reads who it went to, its words and what became of it", () => {
    expect(sentOrgMessagesOf(call())).toEqual([
      { to: "thread:quality", words: "Is #1714 ready?", state: "delivered", note: "Delivered." },
    ]);
    const waiting = {
      id: "om_2",
      to: "thread:quality",
      state: "waiting",
      note: "That session reads it at the start of its next turn. It wakes nobody.",
    };
    expect(sentOrgMessagesOf(call({ output: waiting }))).toEqual([
      {
        to: "thread:quality",
        words: "Is #1714 ready?",
        state: "waiting",
        note: waiting.note,
      },
    ]);
    const ask = {
      id: "om_3",
      to: "thread:quality",
      state: "delivered",
      deadlineAt: "2026-12-31T05:20:00+00:00",
      note: "You are woken once, when all your answers are in or at 05:20 UTC. End your turn if nothing else is left to do.",
    };
    expect(sentOrgMessagesOf(call({ output: ask }))).toEqual([
      {
        to: "thread:quality",
        words: "Is #1714 ready?",
        state: "delivered",
        deadlineAt: "2026-12-31T05:20:00+00:00",
        note: ask.note,
      },
    ]);
    const output = { state: "refused", code: "loop_limit", note: "Wait for a person." };
    expect(sentOrgMessagesOf(call({ output }))).toMatchObject([
      { state: "refused", note: "Wait for a person." },
    ]);
  });

  it("reads one to an assistant, by the name Nabla or the sender gave it", () => {
    const words = "Is the deck ready?";
    const sent = { to: "pa:claude-duet", words, state: "delivered", note: "" };
    const named = landed("pa:claude-duet", { to_name: "Claude Duet" });
    expect(sentOrgMessagesOf(networkCall("pa:claude-duet", named))).toEqual([
      { ...sent, called: "Claude Duet" },
    ]);
    // An answer from before Nabla gave the name.
    expect(sentOrgMessagesOf(networkCall("@Duet", landed("pa:claude-duet")))).toEqual([
      { ...sent, called: "Duet" },
    ]);
    expect(sentOrgMessagesOf(networkCall("pa:claude-duet", landed("pa:claude-duet")))).toEqual([
      sent,
    ]);
  });

  it("reads one to several as a message to each", () => {
    const note = "No one you can message goes by that name.";
    const messages = [
      landed("pa:dot", { to_name: "Dots" }),
      { to: "Zeus", state: "refused", code: "unknown_recipient", note },
      landed("thread:thread:app", { state: "handed", delivery: "steered" }),
    ];
    const several = networkCall("Dots, Zeus, thread:thread:app", { state: "partial", messages });
    expect(sentOrgMessagesOf(several)).toMatchObject([
      { to: "pa:dot", called: "Dots", state: "delivered" },
      { to: "Zeus", called: "Zeus", state: "refused", note },
      { to: "thread:thread:app", state: "delivered" },
    ]);
  });

  it("leaves any other call a step of the work", () => {
    for (const over of [
      { type: "command_execution" },
      { status: "running" },
      { status: "failed" },
      { toolName: "mcp__nabla-engine__nabla_network_inbox" },
      { toolName: "mcp__other__nabla_org_message_send" },
      // The call failed on the way, or its input was too long to come to the page.
      { output: { error: "Nabla is not running." } },
      { output: undefined },
      { input: undefined },
      { input: { to: "thread:quality" } },
      { input: { to: "thread:quality", text: "  " } },
      // Each tool's answer counts for that tool alone.
      { output: landed("pa:claude-duet") },
      { toolName: "mcp__nabla-engine__nabla_network_send" },
    ]) {
      expect(sentOrgMessagesOf(call(over)), JSON.stringify(over)).toBeUndefined();
    }
    setNablaEmbedded(false);
    expect(sentOrgMessagesOf(call())).toBeUndefined();
  });
});

describe("a message another agent wrote into a chat", () => {
  const words = "The deck is **ready**.";
  const wrote = (over: object = {}) =>
    ({ role: "user", createdBy: "agent", creationSource: "mcp", text: words, ...over }) as const;
  const sender = (environmentId: string, threadId: string, title: string) => ({
    linkedSender: {
      environmentId: EnvironmentId.make(environmentId),
      threadId: ThreadId.make(threadId),
      title,
    },
  });
  const duet = sender(NABLA_NETWORK_ENVIRONMENT_ID, "pa:claude-duet", "Claude Duet");

  it("names an assistant and keeps only its words", () => {
    const text = nablaNetworkMessageText({
      from: "pa:claude-duet",
      id: "nm_01MB5DW9R4XR8W6DNR25JC19XQ",
      words,
    });
    expect(receivedOrgMessageOf(wrote({ ...duet, text }))).toEqual({
      from: "pa:claude-duet",
      called: "Claude Duet",
      words,
    });
  });

  it("tells a chat of this computer from one of another", () => {
    expect(receivedOrgMessageOf(wrote({ senderThreadId: "thread:app" }))).toEqual({
      from: "thread:thread:app",
      called: null,
      words,
    });
    expect(receivedOrgMessageOf(wrote(sender("studio", "app", "Check the deck")))).toEqual({
      from: "thread:app",
      environmentId: "studio",
      called: "Check the deck",
      words,
    });
  });

  it("leaves the person's own words, and what only a bubble shows", () => {
    for (const message of [
      wrote({ createdBy: "user", creationSource: "web" }),
      // Nabla's own note, and a message that does not say who wrote it.
      wrote({ creationSource: "server", senderThreadId: "app" }),
      wrote(),
      wrote({ ...duet, attachments: [{ id: "a1" }] }),
      wrote({ ...duet, context: { records: [{ contextId: "c1" }] } }),
      wrote({ ...duet, scheduledTaskId: "daily" }),
      wrote({ ...duet, text: " " }),
    ]) {
      expect(receivedOrgMessageOf(message as never), JSON.stringify(message)).toBeNull();
    }
  });
});

it("tells a chat of this computer, a member's session and an assistant apart", () => {
  const read = (address: string | null) => [
    orgMessageThread(address),
    orgMessageSession(address),
    orgMessageAssistant(address),
  ];
  expect(read("thread:q1")).toEqual(["q1", null, null]);
  expect(read("shared:s1")).toEqual([null, "s1", null]);
  expect(read("pa:claude-duet")).toEqual([null, null, "pa:claude-duet"]);
  expect(read("chat:c1")).toEqual([null, null, "chat:c1"]);
  for (const address of [null, "thread:", "shared:", "pa:", "q1"]) {
    expect(read(address)).toEqual([null, null, null]);
  }
  expect(assistantNameFrom("pa:claude-duet")).toBe("Claude duet");
});

describe("notices prepended to a turn in an organization chat", () => {
  beforeEach(() => setNablaEmbedded(true));
  afterEach(() => setNablaEmbedded(false));

  const noticeCall = (over: object = {}) =>
    call({
      toolName: NABLA_ORG_NOTICES_ROW,
      input: { count: 2 },
      output: {
        text: "## Notices from other sessions\n...",
        notices: [
          {
            id: "om_1",
            kind: "tell",
            from: { address: "thread:quality", agent: "Nabla Quality" },
            sentAt: "2026-12-31T04:00:00+00:00",
            text: "Rebased dev.",
          },
          {
            id: "om_2",
            kind: "answer",
            from: { address: "shared:sess-1", agent: "Codex" },
            sentAt: "2026-12-31T04:05:00+00:00",
            text: "Green on CI.",
          },
        ],
      },
      ...over,
    });

  it("reads each notice as a mail row inside Nabla", () => {
    expect(receivedOrgNoticesOf(noticeCall())).toEqual([
      {
        id: "om_1",
        kind: "tell",
        from: "thread:quality",
        called: "Nabla Quality",
        sentAt: "2026-12-31T04:00:00+00:00",
        words: "Rebased dev.",
        read: "## Notices from other sessions\n...",
      },
      {
        id: "om_2",
        kind: "answer",
        from: "shared:sess-1",
        called: "Codex",
        sentAt: "2026-12-31T04:05:00+00:00",
        words: "Green on CI.",
        read: "## Notices from other sessions\n...",
      },
    ]);
  });

  it("leaves it as a normal work row outside Nabla or when empty", () => {
    expect(receivedOrgNoticesOf(noticeCall({ output: { notices: [], text: "" } }))).toBeUndefined();
    expect(receivedOrgNoticesOf(noticeCall({ status: "running" }))).toBeUndefined();
    setNablaEmbedded(false);
    expect(receivedOrgNoticesOf(noticeCall())).toBeUndefined();
  });
});
