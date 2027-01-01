import { describe, expect, it } from "vite-plus/test";

import {
  compactDynamicToolOutput,
  MAX_TOOL_OUTPUT_IMAGES,
  mcpToolResultOutput,
  SEND_TO_USER_MAX_LENGTH,
  sentMessageFromToolItem,
  toolOutputImages,
  toolOutputIndicatesFailure,
} from "./toolOutput.ts";

describe("compactDynamicToolOutput", () => {
  it("extracts IDs through the MCP result envelopes used by Nabla summaries", () => {
    const metadata = { threadId: "thread-1", messageId: "message-1" };
    const json = JSON.stringify({ ...metadata, response: "Private response body" });
    for (const value of [
      { ...metadata, response: "Private response body" },
      { structuredContent: JSON.parse(json), content: "Ignored alternative body" },
      [{ type: "text", text: json }],
      { content: [{ text: { text: json } }], isError: false },
      json,
    ]) {
      expect(compactDynamicToolOutput(value)).toEqual(metadata);
    }
  });

  it("keeps a send_to_user message up to its limit, even in 3-byte characters", () => {
    const longest = "界".repeat(SEND_TO_USER_MAX_LENGTH);
    for (const sentMessage of ["Draft:\n\n> Hi Sam,", longest]) {
      const json = JSON.stringify({ sentMessage, message: "Shown to the user." });
      expect(compactDynamicToolOutput([{ type: "text", text: json }])).toEqual({ sentMessage });
    }
    expect(compactDynamicToolOutput({ sentMessage: `${longest}界` })).toBeUndefined();
    // OpenCode 2 Code Mode reports a script's nested send_to_user call as one `execute` item.
    const output = JSON.stringify({ sentMessage: "Draft", message: "Shown to the user." });
    expect(sentMessageFromToolItem({ toolName: "execute", output })).toBe("Draft");
  });

  it("keeps nested thread identity and scalar task IDs without result bodies", () => {
    const output = {
      thread: { threadId: "thread-1", messages: ["Private message"] },
      taskId: "task-1",
      scheduledTaskId: "scheduled-1",
      status: "failed",
      summary: "A child failed; the tool itself succeeded.",
      unlinked: [{ repository: "acme/app", state: "merged", numbers: [1] }],
      unlinkedCount: 1,
      linkedCount: 2,
    };
    expect(compactDynamicToolOutput(output)).toEqual({
      thread: { threadId: "thread-1" },
      taskId: "task-1",
      scheduledTaskId: "scheduled-1",
      linkedCount: 2,
      unlinkedCount: 1,
    });
    expect(output.thread.messages).toEqual(["Private message"]);
  });

  it("keeps the request a team run waits on, which its card in the chat follows", () => {
    const receipt = {
      requestId: "task_1",
      status: "pending_approval",
      approveIn: "Nabla Inbox",
      next: "Nothing runs until a person approves this request.",
    };
    const compact = compactDynamicToolOutput([{ type: "text", text: JSON.stringify(receipt) }]);
    expect(compact).toEqual({ requestId: "task_1" });
    expect(compactDynamicToolOutput(compact)).toEqual(compact);
  });

  it("keeps the Routine an agent saved, which its card in the chat follows", () => {
    const answer = {
      routine: { id: "monday-check", name: "Monday check", task: "Private task" },
      warnings: [],
      next: "Saved, and off until the user turns it on.",
    };
    const compact = compactDynamicToolOutput([{ type: "text", text: JSON.stringify(answer) }]);
    expect(compact).toEqual({ routine: { id: "monday-check" } });
    expect(compactDynamicToolOutput(compact)).toEqual(compact);
  });

  it("keeps only the report reference through repeated compaction", () => {
    const id = "rep_" + "0".repeat(26);
    const report = { id, status: "sent", title: "Untrusted title" };
    const compact = compactDynamicToolOutput({ structuredContent: { report, next: "ignored" } });
    expect(compact).toEqual({ report: { id } });
    expect(compactDynamicToolOutput(compact)).toEqual(compact);
  });

  it("keeps only the request and Routine ids through repeated compaction", () => {
    const request = { id: "sur_" + "a".repeat(32), routineId: "monday-check" };
    const answer = {
      request: { ...request, kind: "routine", state: "applied", turnsOn: true, mark: "ignored" },
      warnings: ["Private details"],
    };
    const compact = compactDynamicToolOutput([{ type: "text", text: JSON.stringify(answer) }]);
    expect(compact).toEqual({ request });
    expect(compactDynamicToolOutput(compact)).toEqual(compact);
    expect(compactDynamicToolOutput({ request: { id: request.id } })).toBeUndefined();
    expect(compactDynamicToolOutput({ request: { ...request, id: "" } })).toBeUndefined();
  });

  it("keeps what became of an organization message, which its line in the chat says", () => {
    const answers = [
      { id: "om_1", to: "thread:app", state: "delivered", note: "Delivered." },
      { id: "om_2", to: "shared:s1", state: "held", note: "Held until its owner allows it." },
      {
        id: "om_3",
        to: "thread:app",
        state: "waiting",
        note: "That session reads it at the start of its next turn. It wakes nobody.",
      },
      { state: "refused", code: "loop_limit", note: "Wait for a person to step in." },
    ];
    for (const answer of answers) {
      const compact = compactDynamicToolOutput({
        content: JSON.stringify(answer),
        structuredContent: answer,
      });
      expect(compact).toEqual({ orgMessage: { state: answer.state, note: answer.note } });
      expect(compactDynamicToolOutput(compact)).toEqual(compact);
    }
    const ask = {
      id: "om_4",
      to: "thread:app",
      state: "delivered",
      deadlineAt: "2026-12-31T05:20:00+00:00",
      note: "You are woken once, when all your answers are in or at 05:20 UTC.",
    };
    const compactAsk = compactDynamicToolOutput({
      content: JSON.stringify(ask),
      structuredContent: ask,
    });
    expect(compactAsk).toEqual({
      orgMessage: {
        state: "delivered",
        note: ask.note,
        deadlineAt: "2026-12-31T05:20:00+00:00",
      },
    });
    expect(compactDynamicToolOutput(compactAsk)).toEqual(compactAsk);
    // The same words in the answer of another tool.
    expect(compactDynamicToolOutput({ state: "delivered", note: "Private" })).toBeUndefined();
    expect(compactDynamicToolOutput({ id: "run_1", state: "held" })).toBeUndefined();
  });

  it("keeps what became of a network message for each recipient, and not what to do next", () => {
    const duet = {
      id: "nm_01MB5DW9R4XR8W6DNR25JC19XQ",
      to: "pa:claude-duet",
      to_name: "Claude Duet",
      state: "queued",
      tier: "pull",
      thread_id: "nm_01MB5DW9R4XR8W6DNR25JC19XQ",
      sent_at: "2026-12-31T08:02:42Z",
      note: "Queued. The recipient reads it the next time it calls check_inbox.",
    };
    // A chat that took the message from its inbox at once.
    const chat = { ...duet, to: "thread:thread:app", to_name: undefined, state: "handed" };
    const unknown = {
      to: "Zeus",
      state: "refused",
      code: "unknown_recipient",
      note: "No one you can message goes by that name.",
    };
    const kept = {
      duet: { to: "pa:claude-duet", name: "Claude Duet", state: "sent" },
      chat: { to: "thread:thread:app", state: "sent" },
      unknown: { to: "Zeus", state: "refused", note: unknown.note },
    };
    const several = { state: "partial", to: ["…"], messages: [duet, unknown, chat], sent: 2 };
    for (const [answer, networkMessages] of [
      [duet, [kept.duet]],
      [unknown, [kept.unknown]],
      [several, [kept.duet, kept.unknown, kept.chat]],
    ] as const) {
      const compact = compactDynamicToolOutput([{ type: "text", text: JSON.stringify(answer) }]);
      expect(compact).toEqual({ networkMessages });
      expect(compactDynamicToolOutput(compact)).toEqual(compact);
    }
    // Another tool's mail, and more recipients than a message can have.
    for (const other of [
      { id: "msg_1", to: "someone@example.com", state: "queued" },
      { messages: [{ id: "msg_1", to: "pa:claude-duet", state: "sent" }] },
      { messages: Array.from({ length: 9 }, () => duet) },
      { messages: [] },
    ]) {
      expect(compactDynamicToolOutput(other)).toBeUndefined();
    }
  });

  it("keeps the name of the Studio tool that ran, which the row of the call shows", () => {
    const answer = { id: "tag", version: "a".repeat(64), output: "#issue", studioTool: "Tagger" };
    const compact = compactDynamicToolOutput([{ type: "text", text: JSON.stringify(answer) }]);
    expect(compact).toEqual({ studioTool: "Tagger" });
    expect(compactDynamicToolOutput(compact)).toEqual(compact);
  });

  it("keeps explicit envelope failure while dropping error text and arbitrary output", () => {
    for (const failure of [
      { isError: true },
      { is_error: true },
      { _tag: "OrchestratorMcpFailure" },
      { error: { message: "Private error" } },
    ]) {
      expect(
        compactDynamicToolOutput({
          ...failure,
          structuredContent: { threadId: "thread-1", error: "Private details" },
        }),
      ).toEqual({ isError: true, threadId: "thread-1" });
    }
    expect(compactDynamicToolOutput("Private plain text")).toBeUndefined();
    expect(compactDynamicToolOutput({ result: { body: "Private result" } })).toBeUndefined();
  });

  it("uses the first result data but combines explicit failure flags across content blocks", () => {
    expect(
      compactDynamicToolOutput([
        { text: JSON.stringify({ threadId: "first" }) },
        { text: JSON.stringify({ threadId: "second", isError: true, error: "Private error" }) },
      ]),
    ).toEqual({ threadId: "first", isError: true });
    expect(
      compactDynamicToolOutput([{ text: "{}" }, { text: JSON.stringify({ threadId: "second" }) }]),
    ).toBeUndefined();
  });

  it("keeps complete thread creation batches and rollback markers without row bodies", () => {
    expect(
      compactDynamicToolOutput({
        threads: [
          { threadId: "created", status: "running", messages: ["Private message"] },
          { threadId: "reverted", status: "rolled_back", error: "Private error" },
          { status: "rolled_back" },
        ],
      }),
    ).toEqual({
      threads: [
        { threadId: "created" },
        { threadId: "reverted", status: "rolled_back" },
        { status: "rolled_back" },
      ],
    });
    expect(compactDynamicToolOutput({ threadId: "reverted", status: "rolled_back" })).toEqual({
      threadId: "reverted",
      status: "rolled_back",
    });
    expect(compactDynamicToolOutput({ threads: [] })).toEqual({ threads: [] });
  });

  it("omits incomplete or oversized creation evidence instead of returning a partial count", () => {
    for (const threads of [
      [{ threadId: "known" }, { title: "No confirmed ID" }],
      Array.from({ length: 101 }, (_, index) => ({ threadId: `thread-${index}` })),
      Array.from({ length: 100 }, (_, index) => ({ threadId: `${index}`.padEnd(256, "x") })),
      [{ threadId: "x".repeat(257) }],
    ]) {
      expect(
        compactDynamicToolOutput({
          threadId: "must-not-be-counted-as-one",
          status: "rolled_back",
          taskId: "task-1",
          threads,
        }),
      ).toEqual({ taskId: "task-1" });
    }
    const normalBatch = {
      threads: Array.from({ length: 100 }, (_, index) => ({
        threadId: `00000000-0000-4000-8000-${String(index).padStart(12, "0")}`,
      })),
    };
    expect(compactDynamicToolOutput(normalBatch)).toEqual(normalBatch);
    expect(
      new TextEncoder().encode(JSON.stringify(compactDynamicToolOutput(normalBatch))).byteLength,
    ).toBeLessThanOrEqual(8_192);
  });

  it("bounds parsing and envelope scanning while preserving an outer failure marker", () => {
    const oversizedJson = JSON.stringify({ threadId: "hidden", body: "😄".repeat(5_000) });
    for (const content of [
      "x".repeat(1_000_000),
      oversizedJson,
      Array.from({ length: 33 }, () => ({ text: JSON.stringify({ threadId: "hidden" }) })),
      { content: { content: { content: { content: { threadId: "too-deep" } } } } },
    ]) {
      expect(compactDynamicToolOutput({ isError: true, content })).toEqual({ isError: true });
    }
    expect(compactDynamicToolOutput({ threadId: "known", body: "x".repeat(1_000_000) })).toEqual({
      threadId: "known",
    });
  });
});

describe("toolOutputIndicatesFailure", () => {
  it("preserves the command failure phrases across shells without copying the output", () => {
    for (const text of [
      "FILE NOT FOUND",
      "No files found",
      "ENOENT",
      "No such file or directory",
      "CommandNotFoundException",
      "command not found",
      "Cannot find path 'a' because it does not exist",
      "The term 'example' is not recognized",
      "is not recognized as the name of a cmdlet",
      "A parameter cannot be found that matches parameter name",
      "<exited with exit code 2>",
      "Exited with exit code 1",
      "exit code: 127",
      "clean exit first, then ExIt CoDe: 3",
    ])
      expect(toolOutputIndicatesFailure(text)).toBe(true);
  });

  it("does not mark successful exit codes or incomplete failure phrases", () => {
    for (const text of [
      "Done",
      "exit code: 0",
      "Exited with exit code 0",
      "cannot find path",
      "is not recognized",
      "exit",
      "not found",
      "the path cannot be found",
    ]) {
      expect(toolOutputIndicatesFailure(text)).toBe(false);
    }
  });
});

describe("toolOutputImages", () => {
  const mcpImage = { type: "image", data: "AAAA", mimeType: "image/png" };
  const claudeImage = {
    type: "image",
    source: { type: "base64", media_type: "image/JPEG", data: "BBBB" },
  };
  const text = { type: "text", text: "{}" };

  it("finds images in each place providers store them, in order", () => {
    expect(toolOutputImages({ content: [text, claudeImage, mcpImage] })).toEqual([
      { mimeType: "image/jpeg", data: "BBBB" },
      { mimeType: "image/png", data: "AAAA" },
    ]);
    expect(toolOutputImages([mcpImage])).toEqual([{ mimeType: "image/png", data: "AAAA" }]);
    expect(toolOutputImages(mcpImage)).toEqual([{ mimeType: "image/png", data: "AAAA" }]);
    const structuredContent = { screenshot: { mimeType: "image/png", width: 728, height: 354 } };
    const content = [text, mcpImage];
    const output = mcpToolResultOutput({ content, structuredContent });
    expect(toolOutputImages(output)).toEqual([{ mimeType: "image/png", data: "AAAA" }]);
    expect(output).toEqual({ content, structuredContent });
    expect(mcpToolResultOutput({ content: [text], structuredContent })).toBe(structuredContent);
    expect(mcpToolResultOutput({ content })).toBe(content);
    expect(mcpToolResultOutput({ content: [text], structuredContent: {} })).toEqual([text]);
    expect(mcpToolResultOutput({ content: [text], structuredContent: [] })).toEqual([text]);
  });

  it("skips types the server must not serve inline", () => {
    expect(
      toolOutputImages([
        { ...mcpImage, mimeType: "image/svg+xml" },
        { ...mcpImage, mimeType: "text/html" },
        { type: "image", source: { type: "url", url: "https://example.com/a.png" } },
      ]),
    ).toEqual([]);
  });

  it("stops after the first few images", () => {
    const images = toolOutputImages(Array.from({ length: 10_000 }, () => mcpImage));
    expect(images).toHaveLength(MAX_TOOL_OUTPUT_IMAGES);
  });
});
