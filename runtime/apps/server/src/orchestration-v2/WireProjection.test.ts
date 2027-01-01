import {
  CheckpointId,
  CheckpointRef,
  CheckpointScopeId,
  MessageId,
  ContextHandoffId,
  ProviderSessionId,
  ProviderThreadId,
  NodeId,
  EventId,
  ProjectId,
  ProviderDriverKind,
  ProviderInstanceId,
  ThreadId,
  TurnItemId,
  type OrchestrationV2DomainEvent,
  type OrchestrationV2ProviderFailure,
  type OrchestrationV2StoredEvent,
  type OrchestrationV2ThreadProjection,
  type OrchestrationV2ThreadStreamItem,
  OrchestrationV2TurnItem,
  OrchestrationV2TurnItemJson,
} from "@nabla-engine/contracts";
import * as EffectAcpErrors from "@nabla-engine/effect-acp/errors";
import { acpUnfinishedStopMessage } from "@nabla-engine/provider-acp/server/adapter";
import { deepSeekPromptFailure } from "@nabla-engine/provider-acp-registry/testing";
import { makeProviderFailure } from "@nabla-engine/provider-core/server/failure";
import { describe, expect, it } from "@effect/vitest";
import * as DateTime from "effect/DateTime";
import * as Schema from "effect/Schema";

import { LOCAL_MODEL_REASONS } from "../provider/Drivers/LocalModelFailure.ts";
import {
  ClaudeAppendSystemPromptFileError,
  ClaudeAppendSystemPromptMissingValueError,
  ClaudeCodeRootRefusalError,
  ClaudeConversationNotFoundError,
  ClaudeSettingsLaunchArgError,
} from "./Adapters/ClaudeAdapterV2.ts";
import {
  CodexAppServerRetiredError,
  CodexAppServerUnresponsiveError,
} from "./Adapters/CodexAdapterV2.ts";
import { coalesceLiveUpdatedEvents } from "./ThreadLiveEventCoalescer.ts";
import {
  boundFileChangeForStorage,
  makeLiveBodyDeduper,
  projectTurnItemForWire,
  projectTurnItemForDetail,
  projectDomainEventForWire,
  projectStoredEventForWire,
  sanitizeWireThreadErrorSummary,
} from "./WireProjection.ts";
import { threadShellFromProjection } from "./ProjectionStore.ts";
import { MAX_TOOL_OUTPUT_IMAGES, toolOutputImages } from "@nabla-engine/shared/toolOutput";

const decodeTurnItem = Schema.decodeUnknownSync(OrchestrationV2TurnItem);
const encodeTurnItemJson = Schema.encodeSync(OrchestrationV2TurnItemJson);
const decodeTurnItemJson = Schema.decodeUnknownSync(OrchestrationV2TurnItemJson);

const base = {
  id: TurnItemId.make("tool-1"),
  type: "dynamic_tool" as const,
  threadId: ThreadId.make("thread-1"),
  runId: null,
  nodeId: null,
  providerThreadId: null,
  providerTurnId: null,
  nativeItemRef: null,
  parentItemId: null,
  ordinal: 1,
  status: "completed" as const,
  title: "MCP tool",
  toolName: "mcp__github__fetch_pr",
  input: { pr: 42 },
  startedAt: DateTime.makeUnsafe("2026-08-13T00:00:00.000Z"),
  completedAt: DateTime.makeUnsafe("2026-08-13T00:00:01.000Z"),
  updatedAt: DateTime.makeUnsafe("2026-08-13T00:00:01.000Z"),
};

describe("orchestration V2 wire projection", () => {
  it("keeps copied handoff transcripts out of activity items and live events", () => {
    const item = {
      ...base,
      type: "handoff" as const,
      contextHandoffId: ContextHandoffId.make("handoff:wire"),
      fromProviderThreadIds: [],
      toProviderThreadId: ProviderThreadId.make("target"),
      fromProviderInstanceIds: [],
      toProviderInstanceId: ProviderInstanceId.make("codex"),
      strategy: "full_thread_summary" as const,
      summary: "PRIVATE_HANDOFF_TRANSCRIPT",
    };
    const projected = projectTurnItemForWire(item);
    expect(projected).not.toHaveProperty("summary");
    expect(decodeTurnItem(projected)).toMatchObject({ contextHandoffId: item.contextHandoffId });
    const event = {
      id: EventId.make("handoff:wire"),
      type: "turn-item.updated" as const,
      threadId: base.threadId,
      occurredAt: base.updatedAt,
      payload: item,
    };
    expect(JSON.stringify(projectDomainEventForWire(event))).not.toContain(item.summary);
    expect(item.summary).toBe("PRIVATE_HANDOFF_TRANSCRIPT");
  });

  it("preserves image metadata through wire and JSON contracts while redacting output", () => {
    const item = {
      ...base,
      toolName: "Read",
      input: { file_path: "/workspace/reference.png" },
      viewedImagePath: "/workspace/reference.png",
      output: { data: "private-image-data" },
    } satisfies OrchestrationV2TurnItem;
    const projected = projectTurnItemForWire(item);
    const live = decodeTurnItem(projected);
    const encoded = encodeTurnItemJson(live);
    const json = decodeTurnItemJson(encoded);
    const decoded = decodeTurnItem(json);
    expect(decoded).toMatchObject({ viewedImagePath: "/workspace/reference.png" });
    expect(decoded).not.toHaveProperty("output");
    expect(item.output.data).toBe("private-image-data");
  });

  it("keeps transcript bodies out of shell rows", () => {
    const now = DateTime.makeUnsafe("2026-08-13T00:00:00.000Z");
    const threadId = ThreadId.make("thread-shell-budget");
    const projection = {
      thread: {
        createdBy: "user",
        creationSource: "web",
        id: threadId,
        projectId: ProjectId.make("project-shell-budget"),
        title: "Shell payload budget",
        providerInstanceId: ProviderInstanceId.make("codex"),
        modelSelection: null,
        runtimeMode: "full-access",
        interactionMode: "default",
        branch: null,
        worktreePath: null,
        lineage: {
          parentThreadId: null,
          relationshipToParent: null,
          rootThreadId: threadId,
        },
        forkedFrom: null,
        activeProviderThreadId: null,
        createdAt: now,
        updatedAt: now,
        archivedAt: null,
        settledOverride: null,
        settledAt: null,
        deletedAt: null,
      },
      runs: [],
      attempts: [],
      runtimeRequests: [],
      messages: [
        {
          id: MessageId.make("message-shell-budget"),
          role: "assistant",
          text: "x".repeat(1_000_000),
          updatedAt: now,
        },
      ],
      providerSessions: [],
      providerThreads: [],
      turnItems: [],
      visibleTurnItems: [],
      plans: [],
      updatedAt: now,
    } as unknown as OrchestrationV2ThreadProjection;

    const shell = threadShellFromProjection(projection);

    expect(shell.latestVisibleMessage).toBeNull();
    expect(JSON.stringify(shell).length).toBeLessThan(2_000);
  });

  it("omits even small dynamic tool results while retaining input", () => {
    const item = { ...base, output: { ok: true } } satisfies OrchestrationV2TurnItem;
    expect(projectTurnItemForWire(item)).toEqual({ ...base, outputOmitted: true });
    expect(item.output).toEqual({ ok: true });
  });

  it("uses encoded JSON bytes for strings near the dynamic-value limit", () => {
    const small = '"'.repeat(8_191);
    const large = '"'.repeat(8_192);
    const smallItem = { ...base, input: small };
    expect(projectTurnItemForWire(smallItem)).toEqual(smallItem);
    const projected = projectTurnItemForWire({ ...base, input: large });
    expect(projected.type === "dynamic_tool" ? projected.input : null).toEqual({
      summary: '"'.repeat(159) + "…",
      truncated: true,
    });

    const boundary = projectTurnItemForWire({
      ...base,
      input: { text: "a".repeat(149) + "😀" + "b".repeat(17_000) },
    });
    expect(boundary.type === "dynamic_tool" ? boundary.input : null).toEqual({
      summary: '{"text":"' + "a".repeat(149) + "…",
      truncated: true,
    });
  });

  it("truncates detail at a UTF-8 boundary without changing the source", () => {
    const marker = "\n… output truncated for transport";
    const prefixBytes = 32_768 - Buffer.byteLength(marker);
    const progress = "a".repeat(prefixBytes - 1) + "😀" + "x".repeat(100_000);
    const item = {
      ...base,
      type: "subagent" as const,
      subagentId: NodeId.make("child-agent"),
      origin: "app_owned" as const,
      driver: ProviderDriverKind.make("codex"),
      providerInstanceId: ProviderInstanceId.make("codex"),
      childThreadId: null,
      prompt: "漢".repeat(12_000),
      result: null,
      progress,
    };
    const projected = projectTurnItemForWire(item);
    expect(projectTurnItemForWire(projected)).toEqual(projected);
    expect(
      Buffer.byteLength(projected.type === "subagent" ? projected.prompt : ""),
    ).toBeLessThanOrEqual(32_768);
    expect(projected.type === "subagent" ? projected.progress : null).toBe(
      "a".repeat(prefixBytes - 1) + marker,
    );
    expect(item.progress).toBe(progress);
  });

  it("leaves a screenshot's bytes out of the fetched tool output", () => {
    const data = "A".repeat(600_000);
    const item = {
      ...base,
      type: "dynamic_tool" as const,
      toolName: "mcp__nabla-engine__device_screenshot",
      input: { deviceId: "phone" },
      output: {
        content: [{ type: "image", source: { type: "base64", media_type: "image/png", data } }],
      },
    };
    expect(projectTurnItemForDetail(item)).toMatchObject({
      output: { content: [{ type: "image", mimeType: "image/png" }] },
    });
    expect(item.output.content[0]?.source.data).toBe(data);

    const engineMcpApp = {
      attachmentId: "app-html",
      server: "repro",
      tool: "chart",
      resourceUri: "ui://repro/chart",
    };
    const text = { type: "text", text: "Rendered chart" };
    const appItem = {
      ...item,
      toolName: "repro.chart",
      output: {
        engineMcpApp,
        result: { content: [text, { type: "image", mimeType: "image/png", data }] },
      },
    };
    expect(projectTurnItemForDetail(appItem)).toMatchObject({
      output: {
        engineMcpApp,
        result: { content: [text, { type: "image", mimeType: "image/png" }] },
      },
    });
    const largeOutput = projectTurnItemForDetail(appItem);
    expect(
      JSON.stringify(largeOutput.type === "dynamic_tool" ? largeOutput.output : null),
    ).not.toContain(data);

    const smallApp = {
      engineMcpApp,
      result: { content: [text, { type: "image", mimeType: "image/png", data: "iVBORw0KGgo=" }] },
    };
    expect(projectTurnItemForDetail({ ...appItem, output: smallApp })).toMatchObject({
      output: smallApp,
    });

    const forged = projectTurnItemForDetail({
      ...appItem,
      output: { engineMcpApp: { ...engineMcpApp, resourceUri: data }, result: { content: [text] } },
    });
    expect(
      JSON.stringify(forged.type === "dynamic_tool" ? forged.output : null).length,
    ).toBeLessThan(270_000);
  });

  it("keeps image markers when the rest of a tool output is too large to send", () => {
    const image = {
      type: "image",
      source: { type: "base64", media_type: "image/png", data: "AAAA" },
    };
    const item = {
      ...base,
      type: "dynamic_tool" as const,
      output: { content: [{ type: "text", text: "x".repeat(300_000) }, image] },
    };
    const projected = projectTurnItemForDetail(item);
    const output = projected.type === "dynamic_tool" ? projected.output : null;
    expect(Array.isArray(output) ? output.slice(1) : null).toEqual([
      { type: "image", mimeType: "image/png" },
    ]);
    expect(JSON.stringify(output).length).toBeLessThan(270_000);
  });

  it("bounds a tool output made of many images", () => {
    const image = { type: "image", data: "AAAA", mimeType: "image/png" };
    const item = {
      ...base,
      type: "dynamic_tool" as const,
      output: Array.from({ length: 10_000 }, () => image),
    };
    const projected = projectTurnItemForDetail(item);
    const output = projected.type === "dynamic_tool" ? projected.output : null;
    expect(Array.isArray(output) ? output.length : null).toBe(1 + MAX_TOOL_OUTPUT_IMAGES);
    expect(Array.isArray(output) ? String(output[0]?.text).length : null).toBeLessThan(263_000);
    expect(toolOutputImages(output)).toHaveLength(MAX_TOOL_OUTPUT_IMAGES);
  });

  it("keeps failure evidence without retaining command output", () => {
    const item = {
      ...base,
      type: "command_execution" as const,
      input: "cat missing-file",
      output: "cat: missing-file: No such file or directory",
    };
    const projected = projectTurnItemForWire(item);
    expect(projected).not.toHaveProperty("output");
    expect(projected).toMatchObject({ outputIndicatesFailure: true });
    expect(projectTurnItemForWire(projected)).toEqual(projected);
    expect(projectTurnItemForWire({ ...item, output: "", exitCode: 2 })).toMatchObject({
      outputIndicatesFailure: true,
      exitCode: 2,
    });
  });

  it.each([
    "logs/app.log:12: Error: ENOENT: no such file or directory",
    "fixtures/ci.txt:3: Process exited with exit code 2",
  ])("trusts a zero exit code over failure text in the output: %s", (output) => {
    const projected = projectTurnItemForWire({
      ...base,
      type: "command_execution" as const,
      input: "rg -n error logs fixtures",
      output,
      exitCode: 0,
    });
    expect(projected).not.toHaveProperty("outputIndicatesFailure");
    expect(projected).toMatchObject({ exitCode: 0, outputOmitted: true });
  });

  it("omits inline file bodies but preserves file identity and change counts", () => {
    const item = {
      ...base,
      type: "file_change" as const,
      fileName: "src/main.ts",
      additions: 3,
      deletions: 1,
      diffStr: "+new code",
      oldStr: "old code",
      newStr: "new code",
    };
    const projected = projectTurnItemForWire(item);
    expect(projected).not.toHaveProperty("diffStr");
    expect(projected).not.toHaveProperty("oldStr");
    expect(projected).not.toHaveProperty("newStr");
    expect(projected).toMatchObject({ fileName: "src/main.ts", additions: 3, deletions: 1 });
    expect(item.diffStr).toBe("+new code");
    expect(projectTurnItemForDetail(item)).toMatchObject({ diffStr: "+new code" });
    expect(projectTurnItemForDetail(item)).not.toHaveProperty("oldStr");
    expect(projectTurnItemForDetail(item)).not.toHaveProperty("newStr");
    const { diffStr: _diff, ...contentOnly } = item;
    expect(projectTurnItemForDetail(contentOnly)).toMatchObject({
      oldStr: "old code",
      newStr: "new code",
    });
    expect(projectTurnItemForWire(contentOnly)).not.toHaveProperty("newStr");
    const failed = projectTurnItemForWire({
      ...item,
      status: "failed",
      diffStr: "String to replace not found",
    });
    expect(failed).toMatchObject({ diffStr: "String to replace not found" });
    expect(failed).not.toHaveProperty("newStr");
  });

  it("counts an edit's lines before it leaves the patch out, unless the patch was cut", () => {
    const item = {
      ...base,
      type: "file_change" as const,
      fileName: "src/main.ts",
      diffStr: "@@ -1,2 +1,3 @@\n one\n-two\n+2\n+3",
    };
    const projected = projectTurnItemForWire(item);
    expect(projected).toMatchObject({ additions: 2, deletions: 1 });
    expect(projected).not.toHaveProperty("diffStr");
    expect(projectTurnItemForWire(projected)).toEqual(projected);
    const long = { ...item, diffStr: `@@ -1 +1,9999 @@\n${"+line\n".repeat(9999)}` };
    expect(projectTurnItemForWire(boundFileChangeForStorage(long))).not.toHaveProperty("additions");
  });

  it("retains only result identities and failure metadata in live tool events", () => {
    const output = {
      isError: true,
      structuredContent: { threadId: "child-thread", messageId: "message", text: "PRIVATE_BODY" },
      content: [{ type: "text", text: "PRIVATE_BODY" }],
    };
    const event = {
      id: EventId.make("result-event"),
      type: "turn-item.updated" as const,
      threadId: base.threadId,
      occurredAt: base.updatedAt,
      payload: { ...base, output },
    };
    const projected = projectDomainEventForWire(event);
    expect(projected.payload).toMatchObject({
      output: { isError: true, threadId: "child-thread", messageId: "message" },
    });
    expect(JSON.stringify(projected)).not.toContain("PRIVATE_BODY");
    expect(event.payload.output).toBe(output);
    expect(projectDomainEventForWire(projected)).toEqual(projected);
  });

  it("shares one wire projection per stored event", () => {
    const tool: OrchestrationV2StoredEvent = {
      sequence: 1,
      commandId: null,
      event: {
        id: EventId.make("shared-tool-event"),
        type: "turn-item.updated",
        threadId: base.threadId,
        occurredAt: base.updatedAt,
        payload: { ...base, output: { content: [{ type: "text", text: "PRIVATE_BODY" }] } },
      },
    };
    const projected = projectStoredEventForWire(tool);
    expect(projected).toEqual({ ...tool, event: projectDomainEventForWire(tool.event) });
    expect(projectStoredEventForWire(tool)).toBe(projected);
    const detached: OrchestrationV2StoredEvent = {
      sequence: 2,
      commandId: null,
      event: {
        id: EventId.make("detached-event"),
        type: "provider-session.detached",
        threadId: base.threadId,
        occurredAt: base.updatedAt,
        payload: {
          providerSessionId: ProviderSessionId.make("session"),
          detachedAt: base.updatedAt,
        },
      },
    };
    expect(projectStoredEventForWire(detached)).toBe(detached);
  });
});

describe("why a turn failed, as clients see it", () => {
  const seen = (
    failure: Partial<OrchestrationV2ProviderFailure> & { readonly message: string },
  ) => {
    const { toolName: _toolName, input: _input, ...item } = base;
    const stored = { class: "provider_error" as const, code: null, retryable: null, ...failure };
    const wired = projectTurnItemForWire({
      ...item,
      type: "error",
      status: "failed",
      failure: stored,
    });
    // The thread's list row and the turn's own row never disagree.
    expect(sanitizeWireThreadErrorSummary(stored, null).lastError).toBe(
      wired.type === "error" ? wired.failure.message : undefined,
    );
    return wired.type === "error" ? wired.failure.message : undefined;
  };
  const general = "Something went wrong. Try again.";

  it.each(["refusal", "max_tokens", "max_turn_requests"] as const)(
    "keeps the ACP stop reason %s on the wire",
    (code) => {
      const message = acpUnfinishedStopMessage(code)!;
      expect(seen({ code, message })).toBe(
        code === "refusal"
          ? "The provider stopped this reply for safety. Another agent can continue."
          : message,
      );
    },
  );

  it("reads a safety stop stored by 0.7.9 without changing the record", () => {
    const stored = { code: "cyberPolicy", message: general, retryable: null };
    expect(seen(stored)).toBe("OpenAI stopped this reply for safety. Another agent can continue.");
    expect(stored).toEqual({ code: "cyberPolicy", message: general, retryable: null });
  });

  it("is the reason itself when a model of this computer can't answer", () => {
    for (const reason of Object.values(LOCAL_MODEL_REASONS)) {
      expect(seen({ message: reason })).toBe(reason);
    }
  });

  it("is Nabla's reason when Nabla refused the turn, and never a provider's words", () => {
    const reason =
      "Desk helper runs only on Ticket sorter. Choose the model again in Agent Hub to use it in chat.";
    expect(seen({ message: reason, code: "model_not_allowed", fromNabla: true })).toBe(reason);
    expect(seen({ message: reason, code: "model_not_allowed" })).toBe(general);
    for (const message of [
      "Nabla answered admission with HTTP 500.",
      "Could not read C:\\Users\\someone\\agent.json",
      "Authorization: Bearer abcdefghijklmnop",
      "Two lines\nof a log",
    ]) {
      expect(seen({ message, fromNabla: true })).toBe(general);
    }
  });

  it("is what a person can do when an agent that Nabla starts did not start or answer", () => {
    // `backend/harness_acp.py`, `backend/harness_launch.py` and `backend/harness_patches/dsh-access.mjs`
    for (const message of [
      "DeepSeek isn't installed on this computer. Install it in Agent Hub › Providers.",
      "The dsh command on this computer isn't the @deepseek-ai/dsh package. Install DeepSeek with npm.",
      "DeepSeek needs Node.js 26.13.1 or later. This computer has 22.20.0. Get it from nodejs.org.",
      "Nabla could not read your DeepSeek API key from secure storage. Try again.",
      "Nabla can't turn off chat uploads in this version of DeepSeek. Update both, then try again.",
      "DeepSeek isn't using its sandbox here, so Nabla did not start it. Check your own dsh settings.",
    ]) {
      expect(seen({ message, fromNabla: true })).toBe(message);
    }
    const ended = (said: string) =>
      deepSeekPromptFailure(
        new EffectAcpErrors.AcpRequestError({
          code: -32603,
          errorMessage: `Internal error: turn failed: ${said}`,
        }),
      );
    for (const said of [
      "llm-deepseek: no API key for provider route",
      "Authentication Fails, Your api key is invalid",
      "Insufficient Balance",
      "Rate Limit Reached",
      "Server Overloaded",
      "DeepSeek Messages transport failed",
    ]) {
      const failure = ended(said);
      expect(failure.fromNabla).toBe(true);
      expect(seen(failure)).toBe(failure.message);
    }
    expect(seen(ended("a tool of C:\\Users\\someone\\project failed"))).toBe(general);
  });

  it("tells Antigravity's busy model, ended sign-in and lost network apart", () => {
    for (const [failure, words] of [
      [
        { code: "UNAVAILABLE", message: "The model is overloaded. Please try again later." },
        "Model is busy. Try again.",
      ],
      [
        {
          code: "UNAUTHENTICATED",
          message: "Request had invalid authentication credentials.",
        },
        "Sign in and try again.",
      ],
      [
        {
          class: "transport_error",
          code: "NETWORK_ERROR",
          message: "There was a network issue connecting to Antigravity. Retry this turn.",
        },
        "Connection lost. Try again.",
      ],
      [{ code: "INVALID_ARGUMENT", message: "Request contains an invalid argument." }, general],
    ] as const) {
      expect(seen(failure)).toBe(words);
    }
  });

  it("says that a chat is too long for its model, in the thread's list too", () => {
    const words =
      "This chat is too long for this model. Start a new one or choose a model with a longer context.";
    for (const message of [
      "request (14942 tokens) exceeds the available context size (8192 tokens), try increasing it",
      "400 This model's maximum context length is 8192 tokens. However, you requested 9000 tokens.",
      "prompt is too long: 208310 tokens > 200000 maximum",
    ]) {
      expect(seen({ message, code: "provider.invalid-request" })).toBe(words);
      expect(sanitizeWireThreadErrorSummary(null, message).lastError).toBe(words);
    }
    expect(seen({ message: "Input is too long.", code: "ContextOverflowError" })).toBe(words);
    // What OpenCode's adapter says itself, once compacting does not help.
    const tooShort =
      "This model's context window is too short for this chat. Choose a model with a longer one.";
    expect(seen({ message: tooShort, code: "ContextOverflowError" })).toBe(tooShort);
    expect(sanitizeWireThreadErrorSummary(null, tooShort).lastError).toBe(tooShort);
  });

  // The failures are made from the real errors, so a sentence that changes upstream fails here.
  it("says a known reason in the words the screen already has", () => {
    const signInRequired = { _tag: "AcpRequestError", code: -32000 };
    for (const [cause, words] of [
      [signInRequired, "Sign in to the provider and try again."],
      [
        new ClaudeConversationNotFoundError({ cause: "gone" }),
        "Cannot resume this turn. Send a new message.",
      ],
      [
        new CodexAppServerUnresponsiveError({ method: "turn/start" }),
        "Connection lost. Try again.",
      ],
      [new CodexAppServerRetiredError(), "Connection lost. Try again."],
      [
        { _tag: "ProviderAdapterOpenSessionError" },
        "Could not open the provider session. Try again.",
      ],
      [
        {
          _tag: "ProviderAdapterOpenSessionError",
          cause: { _tag: "AcpProcessExitedError", code: 1 },
        },
        "Could not open the provider session. Try again.",
      ],
      [{ _tag: "ProviderAdapterTurnStartError" }, "Could not start the turn. Try again."],
      [
        { _tag: "ProviderAdapterResumeThreadError" },
        "Cannot resume this turn. Send a new message.",
      ],
      [{ _tag: "ProviderAdapterEventStreamError" }, "Connection lost. Try again."],
      [{ _tag: "AcpProcessExitedError", code: 1 }, "Provider session stopped."],
      // What the person has to do first: trying again gives the same answer.
      [
        new ClaudeSettingsLaunchArgError({ path: "C:/somewhere/settings.json" }),
        "Claude Code cannot read its launch arguments. Fix them and try again.",
      ],
      [
        new ClaudeAppendSystemPromptFileError({ path: "C:/somewhere/prompt.md" }),
        "Claude Code cannot read its launch arguments. Fix them and try again.",
      ],
      [
        new ClaudeAppendSystemPromptMissingValueError({ flag: "--append-system-prompt" }),
        "Claude Code cannot read its launch arguments. Fix them and try again.",
      ],
      [
        new ClaudeCodeRootRefusalError({ cause: "root" }),
        "Claude Code does not run with Full access as root. Choose another permission.",
      ],
      [
        {
          _tag: "ProviderAdapterThreadInUseError",
          message: "This conversation is open in another Codex client, such as the Codex app.",
        },
        "This chat is open in another Codex app. Close it there and try again.",
      ],
      [
        {
          _tag: "AcpModelSelectionError",
          message: 'The agent did not accept the model "x". Choose another model, then retry.',
        },
        "Model unavailable. Choose another model.",
      ],
      [
        {
          _tag: "CodexGoalObjectiveTooLongError",
          message: "The goal objective is 4001 characters; Codex supports at most 4000.",
        },
        "This goal is too long. Shorten it and send it again.",
      ],
      [
        {
          _tag: "CodexAppServerRequestError",
          method: "thread/goal/set",
          message: "goal objective must be at most 4000 characters",
        },
        "This goal is too long. Shorten it and send it again.",
      ],
      [
        {
          _tag: "CodexAppServerRequestError",
          message:
            "invalid value for `sandbox_mode`: `DangerFullAccess` is not in the allowed set [ReadOnly]",
        },
        "Your organization does not allow this permission. Choose another one.",
      ],
      // The closest reason wins over the step it was found in.
      [
        { _tag: "ProviderAdapterOpenSessionError", cause: signInRequired },
        "Sign in to the provider and try again.",
      ],
    ] as const) {
      const failure = makeProviderFailure({ cause, class: "provider_error" });
      expect(seen(failure)).toBe(words);
      // The session's own copy of the reason, when no failed turn stands next to it.
      expect(sanitizeWireThreadErrorSummary(null, failure.message).lastError).toBe(words);
    }
    const claudeAccountRefusals = [
      [
        {
          code: "api_error_403",
          message:
            "Claude Code can't use your Claude subscription, usually because your plan has ended or a payment is past due · Pay or renew at claude.ai/settings/billing",
        },
        "Your Claude plan may have ended, or a payment is past due. Check Billing on claude.ai, then try again.",
      ],
      [
        {
          code: "api_error_403",
          message: "Claude Code isn't included in your plan · Upgrade to Pro to keep going",
        },
        "Claude Code is not part of this account's plan. Upgrade the plan on claude.ai, or choose another account.",
      ],
      [
        { code: "api_error_400", message: "Credit balance is too low" },
        "This account's credit balance is too low. Add credit, then try again.",
      ],
    ] as const;
    expect(claudeAccountRefusals.map(([failure]) => seen(failure))).toEqual(
      claudeAccountRefusals.map(([, words]) => words),
    );
    expect(
      claudeAccountRefusals.map(
        ([failure]) => sanitizeWireThreadErrorSummary(null, failure.message).lastError,
      ),
    ).toEqual(claudeAccountRefusals.map(([, words]) => words));
    for (const failure of [
      { code: "api_error_401", message: "Not logged in · Please run /login" },
      { code: "api_error_403", message: "Request rejected." },
      { code: "api_error_401", message: "Request rejected." },
    ] as const) {
      expect(seen(failure)).toBe("Sign in and try again.");
    }
  });
});

describe("live body deduper", () => {
  const at = base.updatedAt;
  const messageId = MessageId.make("message-live");
  const event = (
    sequence: number,
    rest: Pick<OrchestrationV2DomainEvent, "type" | "payload">,
  ): Extract<OrchestrationV2ThreadStreamItem, { kind: "event" }> => ({
    kind: "event",
    sequence,
    event: {
      id: EventId.make(`event-${sequence}`),
      threadId: base.threadId,
      occurredAt: at,
      ...rest,
    } as OrchestrationV2DomainEvent,
  });
  const message = (sequence: number, text: string) =>
    event(sequence, {
      type: "message.updated",
      payload: {
        id: messageId,
        threadId: base.threadId,
        runId: null,
        nodeId: null,
        role: "assistant",
        text,
        attachments: [],
        streaming: true,
        createdBy: "agent",
        creationSource: "provider",
        createdAt: at,
        updatedAt: at,
      },
    });
  const reply = (sequence: number, text: string) =>
    event(sequence, {
      type: "turn-item.updated",
      payload: {
        ...base,
        status: "running",
        type: "assistant_message",
        messageId,
        text,
        streaming: true,
      },
    });
  const payloadOf = (item: OrchestrationV2ThreadStreamItem) =>
    item.kind === "event" ? item.event.payload : undefined;

  it("blanks a reply that repeats the message delivered before it, after coalescing", () => {
    const delivered = coalesceLiveUpdatedEvents([
      message(1, "a"),
      reply(2, "a"),
      message(3, "ab"),
      reply(4, "ab"),
    ]).map(makeLiveBodyDeduper());

    expect(
      delivered.map((item) => [item.kind === "event" && item.sequence, payloadOf(item)]),
    ).toEqual([
      [3, message(3, "ab").event.payload],
      [4, { ...reply(4, "ab").event.payload, text: "", textOmitted: true }],
    ]);
  });

  it("caps a large checkpoint's files for the wire and still dedupes its item", () => {
    const files = Array.from({ length: 250 }, (_, index) => ({
      path: `vendor/file-${index}.ts`,
      kind: "modified",
      additions: 2,
      deletions: 1,
    }));
    const checkpointId = CheckpointId.make("checkpoint-large");
    const scopeId = CheckpointScopeId.make("scope-large");
    const captured = event(1, {
      type: "checkpoint.captured",
      payload: {
        id: checkpointId,
        threadId: base.threadId,
        scopeId,
        runId: null,
        nodeId: NodeId.make("node-large"),
        parentCheckpointId: null,
        ordinalWithinScope: 1,
        appRunOrdinal: null,
        ref: CheckpointRef.make("refs/nabla-engine/checkpoints/large"),
        status: "ready",
        files,
        capturedAt: at,
      },
    });
    const item = event(2, {
      type: "turn-item.updated",
      payload: { ...base, type: "checkpoint", checkpointId, scopeId, files },
    });
    const dedupe = makeLiveBodyDeduper();
    const [record, card] = [captured, item].map((streamed) =>
      dedupe({ ...streamed, event: projectDomainEventForWire(streamed.event) }),
    );

    const filesTotal = { count: 250, additions: 500, deletions: 250 };
    expect(payloadOf(record!)).toMatchObject({ files: files.slice(0, 200), filesTotal });
    expect(payloadOf(card!)).toMatchObject({ files: [], filesOmitted: true, filesTotal });
  });

  it("ships a reply whole when its message arrives after it", () => {
    const first = reply(1, "a");
    expect([first, message(2, "a")].map(makeLiveBodyDeduper())[0]).toBe(first);
  });

  it("preserves nabla_org_notices output so the chat renders received notice rows", () => {
    const notices = [
      {
        id: "om_1",
        kind: "tell",
        from: { address: "thread:quality", agent: "Nabla Quality" },
        sentAt: "2026-12-31T04:00:00Z",
        text: "Rebased dev.",
      },
    ];
    const projected = projectTurnItemForWire({
      ...base,
      type: "dynamic_tool",
      toolName: "nabla_org_notices",
      input: { count: 1 },
      output: { notices, text: "## Notices from other sessions\n..." },
    });
    expect(projected).toMatchObject({
      type: "dynamic_tool",
      toolName: "nabla_org_notices",
      output: { notices, text: "## Notices from other sessions\n..." },
    });
  });
});
