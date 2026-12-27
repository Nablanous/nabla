import * as Schema from "effect/Schema";
import { describe, expect, it } from "vite-plus/test";

import {
  nablaNetworkMessageText,
  nablaNetworkMessageWords,
  nablaRoutineOf,
  nablaRoutineTaskId,
  NablaThreadCreateRequest,
  NablaThreadInterruptRequest,
  NablaThreadRequestAnswer,
  NablaThreadSendRequest,
  NablaThreadStatusRequest,
  NablaThreadTargetsRequest,
  NablaThreadView,
} from "./nablaThreads.ts";

const strict = { onExcessProperty: "error" } as const;
const decodeCreate = Schema.decodeUnknownSync(NablaThreadCreateRequest, strict);
const decodeSend = Schema.decodeUnknownSync(NablaThreadSendRequest, strict);
const decodeView = Schema.decodeUnknownSync(NablaThreadView, strict);

// The examples in docs/nabla/interface.md section 6a, which Nabla implements against.
const create = {
  commandId: `nabla:${"3f1c".repeat(10)}`,
  threadId: "0d6c2a8e-1b2c-4d3e-8f4a-5b6c7d8e9f01",
  sender: "person",
  target: { agentId: "code_reviewer" },
  workspace: { path: "C:/work/repo" },
  workspaceStrategy: "root",
  title: "Fix the login redirect",
  runtimeMode: "approval-required",
  interactionMode: "plan",
  model: null,
  effort: null,
  message: { messageId: "a2b9c0d4-5e6f-4a1b-8c2d-3e4f5a6b7c8d", text: "Fix it.", attachments: [] },
};

describe("Nabla thread API contract", () => {
  it("decodes the documented create request and its variants", () => {
    expect(decodeCreate(create)).toEqual(create);
    expect(
      decodeCreate({
        ...create,
        sender: "nabla",
        target: { driver: "claudeAgent", homePath: null },
        workspace: { scratch: true },
        workspaceStrategy: "worktree",
        generateTitle: true,
        message: null,
      }).target,
    ).toEqual({ driver: "claudeAgent", homePath: null });
  });

  it("takes only Nabla's own ids and words", () => {
    const refused = [
      { commandId: "nabla:3f1c" },
      { commandId: `nabla:${"A".repeat(40)}` },
      { commandId: `nabla-engine:${"a".repeat(40)}` },
      { threadId: "thread:project:a:b" },
      // Version 1, not 4.
      { threadId: "0d6c2a8e-1b2c-1d3e-8f4a-5b6c7d8e9f01" },
      { threadId: "0D6C2A8E-1B2C-4D3E-8F4A-5B6C7D8E9F01" },
      { sender: "agent" },
      { workspace: { scratch: false } },
      { workspace: { path: "C:/work", scratch: true } },
      { workspaceStrategy: "existing_worktree" },
      { title: "  " },
      { title: "한".repeat(201) },
      { runtimeMode: "yolo" },
      { message: { messageId: "m-1", text: "Fix it." } },
      { message: { ...create.message, text: "x".repeat(120_001) } },
      { model: undefined },
      { extra: true },
    ];
    for (const change of refused) {
      expect(() => decodeCreate({ ...create, ...change }), JSON.stringify(change)).toThrow();
    }
    expect(decodeCreate({ ...create, title: "한".repeat(200) }).title).toHaveLength(200);
  });

  it("names the agent whose words a message carries, and nobody else's", () => {
    const send = {
      commandId: `nabla:${"3f1c".repeat(10)}`,
      messageId: "a2b9c0d4-5e6f-4a1b-8c2d-3e4f5a6b7c8d",
      sender: "agent",
      from: { threadId: "thread:project:a:b" },
      networkMessageId: "nm_01KD3H6Q2V7W8X9Y0Z1A2B3C4D",
      text: "The redirect drops the query string.",
      mode: "auto",
    };
    const assistant = {
      address: "pa:claude-duet",
      name: "Claude Duet",
      runtimeMode: "full-access",
      interactionMode: "default",
    };
    expect(decodeSend(send)).toEqual(send);
    const answer = { answer: true, inReplyTo: "nm_01KD3H6Q2V7W8X9Y0Z1A2B3C4E" };
    expect(decodeSend({ ...send, ...answer, from: assistant })).toMatchObject({
      ...answer,
      from: assistant,
    });
    const { from: _from, ...unnamed } = send;
    const { networkMessageId: _id, ...unanswerable } = send;
    const refused = [
      unnamed,
      unanswerable,
      { ...send, networkMessageId: "nm_1" },
      { ...send, inReplyTo: "the last one" },
      { ...unnamed, from: null },
      { ...send, sender: "person" },
      { ...send, attachments: [] },
      { ...send, from: { ...assistant, address: "thread:project:a:b" } },
      { ...send, from: { ...assistant, name: " Claude Duet" } },
      { ...send, from: { ...assistant, name: "Claude\nDuet" } },
      { ...send, from: { ...assistant, name: "x".repeat(81) } },
      { ...send, from: { address: "pa:claude-duet", name: "Claude Duet" } },
      { ...send, from: { ...assistant, threadId: "thread:project:a:b" } },
    ];
    for (const body of refused) {
      expect(() => decodeSend(body), JSON.stringify(body)).toThrow();
    }
  });

  it("takes a run's result with the one line the person sees of it", () => {
    const send = {
      commandId: `nabla:${"3f1c".repeat(10)}`,
      messageId: "a2b9c0d4-5e6f-4a1b-8c2d-3e4f5a6b7c8d",
      sender: "run",
      text: "The swarm finished. 40 of 40 lemmas are proved.",
      notice: { outcome: "completed", summary: "Lean proofs · finished" },
    };
    expect(decodeSend(send)).toEqual(send);
    const long = { ...send.notice, summary: "한".repeat(300) };
    expect(decodeSend({ ...send, notice: long })).toMatchObject({ notice: long });
    const { notice: _notice, ...unseen } = send;
    for (const body of [
      unseen,
      { ...send, mode: "auto" },
      { ...send, sender: "nabla" },
      { ...send, notice: { outcome: "updated", summary: "Half done" } },
      { ...send, notice: { ...send.notice, summary: " " } },
      { ...send, notice: { ...send.notice, summary: "한".repeat(301) } },
    ]) {
      expect(() => decodeSend(body), JSON.stringify(body)).toThrow();
    }
  });

  it("names the Routine a message comes from, and finds it again on the stored one", () => {
    const routine = { id: "morning-check" };
    const opening = { ...create, message: { ...create.message, routine } };
    expect(decodeCreate(opening)).toEqual(opening);
    const send = {
      commandId: create.commandId,
      messageId: create.message.messageId,
      sender: "person",
      text: "Check the build.",
      mode: "queue",
      routine: { ...routine, freshSession: true },
    };
    expect(decodeSend(send)).toEqual(send);
    for (const id of ["", "Morning", "9am", "../x", "a".repeat(65)]) {
      const message = { ...create.message, routine: { id } };
      expect(() => decodeCreate({ ...create, message }), id).toThrow();
      expect(() => decodeSend({ ...send, routine: { id } }), id).toThrow();
    }
    // A thread's first message starts a session anyway.
    expect(() =>
      decodeCreate({ ...create, message: { ...create.message, routine: send.routine } }),
    ).toThrow();

    expect(nablaRoutineOf(nablaRoutineTaskId("morning-check"))).toBe("morning-check");
    for (const id of ["scheduled-task:1", "nabla-routine:", "nabla-routine:../x", undefined]) {
      expect(nablaRoutineOf(id), id).toBeNull();
    }
  });

  it("says where the sender reads the answer", () => {
    const message = { id: "nm_01KD3H6Q2V7W8X9Y0Z1A2B3C4D", words: "Run the tests." };
    const lastLine = (from: string, inReplyTo?: string) => {
      const text = nablaNetworkMessageText({ ...message, from, inReplyTo });
      expect(nablaNetworkMessageWords(text, from)).toBe(message.words);
      return text.split("\n").at(-1);
    };
    expect(lastLine("thread:project:a:b")).toContain(
      `nabla_network_send (to "thread:project:a:b", replyTo "${message.id}")`,
    );
    // An assistant outside the engine has no thread to send to; Nabla lets it read this one.
    expect(lastLine("pa:claude-duet")).toMatch(/It reads your reply in this thread/u);
    expect(lastLine("pa:claude-duet")).not.toContain("nabla_network_send");
    // It answers this thread's own message by mail, and reads mail back.
    expect(lastLine("pa:claude-duet", "nm_01KD3H6Q2V7W8X9Y0Z1A2B3C4E")).toContain(
      `nabla_network_send (to "pa:claude-duet", replyTo "${message.id}")`,
    );
  });

  it("bounds the batches and the answers a request takes", () => {
    const targets = Schema.decodeUnknownSync(NablaThreadTargetsRequest, strict);
    const status = Schema.decodeUnknownSync(NablaThreadStatusRequest, strict);
    const answer = Schema.decodeUnknownSync(NablaThreadRequestAnswer, strict);
    const interrupt = Schema.decodeUnknownSync(NablaThreadInterruptRequest, strict);
    expect(() => targets({ targets: [] })).toThrow();
    expect(() =>
      targets({ targets: Array.from({ length: 51 }, () => ({ agentId: "a" })) }),
    ).toThrow();
    expect(
      targets({ targets: Array.from({ length: 50 }, () => ({ agentId: "a" })) }).targets,
    ).toHaveLength(50);
    expect(() => status({ threadIds: Array(51).fill("t") })).toThrow();
    expect(() => status({ threadIds: ["x".repeat(513)] })).toThrow();
    expect(
      answer({ commandId: create.commandId, decision: "decline", feedback: "Not now." }),
    ).toMatchObject({ decision: "decline" });
    for (const decision of ["acceptForSession", "acceptAlways"]) {
      expect(() => answer({ commandId: create.commandId, decision }), decision).toThrow();
    }
    expect(
      interrupt({ commandId: create.commandId, stop: true, reason: "Stopped in Nabla" }),
    ).toMatchObject({ stop: true });
    expect(
      decodeSend({
        commandId: create.commandId,
        messageId: create.message.messageId,
        sender: "nabla",
        text: "Next step.",
        mode: "queue",
      }),
    ).toMatchObject({ mode: "queue" });
    expect(() =>
      decodeSend({
        commandId: create.commandId,
        messageId: create.message.messageId,
        sender: "nabla",
        text: "Next step.",
        mode: "now",
      }),
    ).toThrow();
  });

  it("takes an agent's opening words only in their own shape", () => {
    const opening = {
      messageId: create.message.messageId,
      from: {
        address: "pa:dot",
        name: "Dots",
        runtimeMode: "auto-accept-edits",
        interactionMode: "default",
      },
      networkMessageId: "nm_01KD3H6Q2V7W8X9Y0Z1A2B3C4D",
      words: "Fix it.",
    };
    expect(decodeCreate({ ...create, message: opening }).message).toEqual(opening);
    const { words, ...rest } = opening;
    for (const message of [
      // Named `text`, an older engine would run the agent's words as the owner's own.
      { ...rest, text: words },
      { ...opening, from: { threadId: "thread-1" } },
      { ...opening, networkMessageId: "nm_1" },
    ]) {
      expect(() => decodeCreate({ ...create, message })).toThrow();
    }
  });

  it("decodes the documented thread view", () => {
    const view = decodeView({
      thread: {
        threadId: create.threadId,
        projectId: "project-1",
        title: "Fix the login redirect",
        workspacePath: "C:/work/repo",
        instanceId: "nabla-code_reviewer",
        model: "claude-sonnet-5-5",
        effort: "high",
        runtimeMode: "approval-required",
        interactionMode: "plan",
        status: "waiting",
        latestRunId: "run:thread:x:ordinal:1",
        activeRunId: "run:thread:x:ordinal:1",
        pendingRequestCount: 1,
        archived: false,
        updatedAt: "2026-11-18T01:02:03.000Z",
      },
      runs: [
        {
          runId: "run:thread:x:ordinal:1",
          ordinal: 1,
          status: "waiting",
          userMessageId: create.message.messageId,
          createdBy: "user",
          startedAt: "2026-11-18T01:02:03.000Z",
          completedAt: null,
          finalText: null,
          finalTextTruncated: false,
          problem: null,
        },
      ],
      items: [
        {
          position: 0,
          runId: "run:thread:x:ordinal:1",
          messageId: create.message.messageId,
          type: "user_message",
          createdBy: "user",
          creationSource: "server",
          status: "completed",
          text: "Fix it.",
          textTruncated: false,
        },
      ],
      nextPosition: 0,
      hasMore: false,
      pendingRequests: [
        {
          requestId: "request-1",
          runId: "run:thread:x:ordinal:1",
          kind: "command",
          status: "pending",
          title: "Command approval",
          detail: "pnpm build",
          createdAt: "2026-11-18T01:02:04.000Z",
          answer: "approve",
          questions: [],
        },
      ],
      undeliveredAnswers: [],
    });
    expect(view.pendingRequests[0]?.answer).toBe("approve");
    expect(() => decodeView({ ...view, thread: { ...view.thread, status: "done" } })).toThrow();
    const card = {
      id: "notes",
      title: "Notes",
      icon: "book",
      kind: "skill_add",
      mode: "attach",
      status: "pending",
      action: "capability",
    };
    const withCard = (value: unknown) =>
      decodeView({
        ...view,
        items: [
          {
            ...view.items[0],
            type: "assistant_message",
            createdBy: "agent",
            creationSource: "provider",
            capabilityCards: [value],
          },
        ],
      });
    expect(withCard(card).items[0]?.capabilityCards).toEqual([card]);
    for (const change of [
      { action: "run_command" },
      { action: "connect_app" },
      { status: "applied" },
      { url: "https://example.invalid" },
      { body: {} },
      { requires: { token: "omitted" } },
      { title: "Authorization: omitted" },
    ])
      expect(() => withCard({ ...card, ...change })).toThrow();
  });
});
