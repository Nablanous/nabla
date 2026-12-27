import { describe, expect, it } from "@effect/vitest";

import { NABLA_MEMORY_CHECKPOINT_REMINDER } from "@nabla-engine/provider-core/server/runtimeInstructions";
import {
  classifyTurnItemEvidence,
  isNonSubstantiveDynamicTool,
  isSubstantiveTurnItem,
  isSuccessfulMemoryWriteOutput,
  isValidExactWorkspaceProof,
  issueExactWorkspaceProofForTests,
  NablaMemoryLifecycleTracker,
  normalizeDynamicToolIdentity,
} from "./NablaMemoryLifecycle.ts";

describe("NablaMemoryLifecycleTracker", () => {
  it("keeps pre-turn recall prompt_only without a sealed proof and binds guideMode to readOnly", () => {
    const tracker = new NablaMemoryLifecycleTracker();
    const key = "project:0123456789abcdef";

    expect(
      tracker.evaluatePreTurn({
        nablaLinked: false,
        taskThread: false,
        readOnly: false,
        workspaceProof: issueExactWorkspaceProofForTests(key),
      }),
    ).toEqual({ mode: "skip", guideMode: "none", reason: "not_nabla_linked" });

    expect(
      tracker.evaluatePreTurn({
        nablaLinked: true,
        taskThread: true,
        readOnly: false,
        workspaceProof: issueExactWorkspaceProofForTests(key),
      }),
    ).toEqual({ mode: "skip", guideMode: "none", reason: "task_thread_uses_team_runner" });

    expect(
      tracker.evaluatePreTurn({
        nablaLinked: true,
        taskThread: false,
        readOnly: false,
        workspaceProof: null,
      }),
    ).toEqual({
      mode: "prompt_only",
      guideMode: "writable",
      reason: "workspace_scope_unverified",
    });

    expect(
      tracker.evaluatePreTurn({
        nablaLinked: true,
        taskThread: false,
        readOnly: true,
        workspaceProof: null,
      }),
    ).toEqual({
      mode: "prompt_only",
      guideMode: "read_only",
      reason: "workspace_scope_unverified",
    });

    const spoofed = { workspaceKey: key, issuer: "spoof" } as unknown as ReturnType<
      typeof issueExactWorkspaceProofForTests
    >;
    expect(isValidExactWorkspaceProof(spoofed)).toBe(false);
    expect(isValidExactWorkspaceProof(true)).toBe(false);
    expect(
      tracker.evaluatePreTurn({
        nablaLinked: true,
        taskThread: false,
        readOnly: false,
        workspaceProof: spoofed,
      }),
    ).toEqual({
      mode: "prompt_only",
      guideMode: "writable",
      reason: "workspace_scope_unverified",
    });

    const sealed = issueExactWorkspaceProofForTests(key);
    expect(isValidExactWorkspaceProof(sealed)).toBe(true);
    expect(
      tracker.evaluatePreTurn({
        nablaLinked: true,
        taskThread: false,
        readOnly: true,
        workspaceProof: sealed,
      }),
    ).toEqual({
      mode: "workspace_pack_eligible",
      guideMode: "read_only",
      reason: "verified_exact_workspace",
    });
  });

  it("classifies positive non-memory tools while rejecting placeholders, incomplete qualifiers, discovery, control, and non-completed items", () => {
    expect(normalizeDynamicToolIdentity("mcp__nabla-engine__nabla_memory_search")).toBe(
      "nabla_memory_search",
    );
    expect(normalizeDynamicToolIdentity("nabla-engine.nabla_memory_read")).toBe(
      "nabla_memory_read",
    );
    expect(normalizeDynamicToolIdentity("nabla-engine-direct.nabla_memory_core")).toBe(
      "nabla_memory_core",
    );
    expect(normalizeDynamicToolIdentity("nabla-engine-t1_nabla_memory_search")).toBe(
      "nabla_memory_search",
    );
    expect(normalizeDynamicToolIdentity("nabla_engine:nabla_memory_forget")).toBe(
      "nabla_memory_forget",
    );
    expect(normalizeDynamicToolIdentity("nabla-engine.")).toBeNull();
    expect(normalizeDynamicToolIdentity(".")).toBeNull();
    expect(normalizeDynamicToolIdentity("mcp__nabla-engine__")).toBeNull();
    expect(normalizeDynamicToolIdentity("Action required")).toBeNull();
    expect(normalizeDynamicToolIdentity("Unsupported ACP update: custom_event")).toBeNull();
    expect(normalizeDynamicToolIdentity(null)).toBeNull();
    expect(normalizeDynamicToolIdentity("   ")).toBeNull();

    // Non-substantive: memory ops, discovery, control, placeholders, incomplete qualifiers, prose titles
    for (const toolName of [
      "nabla_memory_search",
      "nabla_memory_read",
      "nabla_memory_core",
      "nabla_memory_write",
      "nabla_memory_forget",
      "mcp__nabla-engine__nabla_memory_search",
      "mcp__nabla-engine-direct__nabla_memory_read",
      "nabla-engine.nabla_memory_search",
      "nabla-engine-direct.nabla_memory_core",
      "nabla-engine-t1_nabla_memory_search",
      "nabla_engine:nabla_memory_read",
      "ToolSearch",
      "tool_search",
      "mcp__nabla-engine__tool_search",
      "nabla-engine.tool_search",
      "omp_schema_read",
      "tool",
      "mcp_tool",
      "Tool",
      "other",
      "unknown",
      "think",
      "AskUserQuestion",
      "ExitPlanMode",
      "TodoWrite",
      "Action required",
      "Unsupported ACP update: foo",
      "nabla-engine.",
      "mcp__nabla-engine__",
      ".",
      null,
      undefined,
      "",
      "   ",
    ]) {
      expect(isNonSubstantiveDynamicTool(toolName)).toBe(true);
      expect(isSubstantiveTurnItem({ type: "dynamic_tool", status: "completed", toolName })).toBe(
        false,
      );
    }

    // Preliminary/pending/running/cancelled/failed items do NOT count without execution proof
    for (const status of ["pending", "running", "waiting", "cancelled", "interrupted", "failed"]) {
      expect(isSubstantiveTurnItem({ type: "file_change", status })).toBe(false);
      expect(isSubstantiveTurnItem({ type: "command_execution", status })).toBe(false);
      expect(isSubstantiveTurnItem({ type: "file_search", status })).toBe(false);
      expect(isSubstantiveTurnItem({ type: "web_search", status })).toBe(false);
      expect(isSubstantiveTurnItem({ type: "subagent", status })).toBe(false);
      expect(
        isSubstantiveTurnItem({
          type: "dynamic_tool",
          status,
          toolName: "nabla-engine.nabla_skills_search",
        }),
      ).toBe(false);
    }

    // Positive completed execution of genuine structured items and named non-memory tools
    expect(isSubstantiveTurnItem({ type: "file_change", status: "completed" })).toBe(true);
    expect(isSubstantiveTurnItem({ type: "command_execution", status: "completed" })).toBe(true);
    expect(isSubstantiveTurnItem({ type: "file_search", status: "completed" })).toBe(true);
    expect(isSubstantiveTurnItem({ type: "web_search", status: "completed" })).toBe(true);
    expect(isSubstantiveTurnItem({ type: "subagent", status: "completed" })).toBe(true);
    expect(
      isSubstantiveTurnItem({
        type: "dynamic_tool",
        status: "completed",
        toolName: "nabla-engine.nabla_skills_search",
      }),
    ).toBe(true);
    expect(
      isSubstantiveTurnItem({
        type: "dynamic_tool",
        status: "completed",
        toolName: "mcp__nabla-engine__nabla_skills_read",
      }),
    ).toBe(true);
    expect(
      isSubstantiveTurnItem({
        type: "dynamic_tool",
        status: "completed",
        toolName: "Read",
      }),
    ).toBe(true);
    expect(isSubstantiveTurnItem({ type: "compaction", status: "completed" })).toBe(false);
    expect(isSubstantiveTurnItem({ type: "assistant_message", status: "completed" })).toBe(false);

    // Run-attributed nabla_memory_write output validation
    expect(isSuccessfulMemoryWriteOutput({ entry: { id: "mem_1" } })).toBe(true);
    expect(isSuccessfulMemoryWriteOutput('{"entry":{"id":"mem_1"}}')).toBe(true);
    expect(isSuccessfulMemoryWriteOutput(undefined)).toBe(false);
    expect(isSuccessfulMemoryWriteOutput(null)).toBe(false);
    expect(isSuccessfulMemoryWriteOutput("")).toBe(false);
    expect(isSuccessfulMemoryWriteOutput({ isError: true, content: "denied" })).toBe(false);
    expect(isSuccessfulMemoryWriteOutput({ _tag: "NablaMcpFailure", code: "forbidden" })).toBe(
      false,
    );
    expect(isSuccessfulMemoryWriteOutput("Error: forbidden")).toBe(false);
    expect(
      classifyTurnItemEvidence({
        type: "dynamic_tool",
        status: "completed",
        toolName: "mcp__nabla-engine__nabla_memory_write",
        output: { entry: { id: "mem_1" } },
      }),
    ).toBe("memory_write_succeeded");
    expect(
      classifyTurnItemEvidence({
        type: "dynamic_tool",
        status: "completed",
        toolName: "mcp__nabla-engine__nabla_memory_write",
        output: { isError: true },
      }),
    ).toBe("non_substantive");
  });

  it("enforces same-run-ID generation/attempt isolation, revisable item evidence, and session-scoped rejection", () => {
    const tracker = new NablaMemoryLifecycleTracker();

    // 1. Same logical runId reused across generation 1 (attempt-1) and generation 2 (attempt-2)
    const g1 = tracker.beginTurn({
      threadId: "thread-reuse",
      runId: "run-shared",
      attemptId: "attempt-1",
      providerSessionId: "session-1",
      nablaLinked: true,
      taskThread: false,
      readOnly: false,
    });
    const g2 = tracker.beginTurn({
      threadId: "thread-reuse",
      runId: "run-shared",
      attemptId: "attempt-2",
      providerSessionId: "session-2",
      nablaLinked: true,
      taskThread: false,
      readOnly: false,
    });
    expect(g1.token).not.toBeNull();
    expect(g2.token).not.toBeNull();
    expect(g2.token!.generation).toBeGreaterThan(g1.token!.generation);

    // Stale g1 observation, stale g1 write token, stale g1 terminal, stale g1 clearTurn/clearSession all ignored
    tracker.observeTurnItem(
      "thread-reuse",
      {
        id: "item-stale",
        type: "file_change",
        status: "completed",
        runId: "run-shared",
        attemptId: "attempt-1",
        providerSessionId: "session-1",
      },
      g1.token,
    );
    expect(tracker.recordMemoryWrite(g1.token)).toBe(false);
    expect(
      tracker.completeTurn(
        "thread-reuse",
        {
          completed: true,
          runId: "run-shared",
          attemptId: "attempt-1",
          providerSessionId: "session-1",
        },
        g1.token,
      ),
    ).toBeNull();
    tracker.clearTurn(g1.token);
    tracker.clearSession("session-1");
    expect(tracker.getTurnState("thread-reuse")?.generation).toBe(g2.token!.generation);
    expect(tracker.getTurnState("thread-reuse")?.substantiveWork).toBe(false);

    tracker.observeTurnItem(
      "thread-reuse",
      {
        id: "before-bind",
        type: "file_change",
        status: "completed",
        runId: "run-shared",
        attemptId: "attempt-2",
        providerSessionId: "session-2",
        providerTurnId: "pturn-2",
      },
      g2.token,
    );
    expect(tracker.getTurnState("thread-reuse")?.providerTurnId).toBeNull();
    expect(tracker.getTurnState("thread-reuse")?.substantiveWork).toBe(false);
    expect(
      tracker.bindProviderTurn(
        "thread-reuse",
        {
          runId: "run-shared",
          attemptId: "attempt-2",
          providerSessionId: "session-2",
          providerTurnId: "pturn-2",
        },
        g2.token,
      ),
    ).toBe(true);

    // Session-scoped recovered item with MATCHING runId & attemptId is still ignored
    tracker.observeTurnItem(
      "thread-reuse",
      {
        id: "item-recovered",
        type: "command_execution",
        status: "completed",
        runId: "run-shared",
        attemptId: "attempt-2",
        providerSessionId: "session-2",
        sessionScoped: true,
        providerTurnId: "pturn-2",
      },
      g2.token,
    );
    expect(tracker.getTurnState("thread-reuse")?.substantiveWork).toBe(false);

    // Revisable item evidence: item-rev starts preliminary, then resolves to memory lookup -> non-substantive
    tracker.observeTurnItem(
      "thread-reuse",
      {
        id: "item-rev",
        type: "dynamic_tool",
        status: "running",
        runId: "run-shared",
        attemptId: "attempt-2",
        providerSessionId: "session-2",
        providerTurnId: "pturn-2",
        toolName: "other",
      },
      g2.token,
    );
    tracker.observeTurnItem(
      "thread-reuse",
      {
        id: "item-rev",
        type: "dynamic_tool",
        status: "completed",
        runId: "run-shared",
        attemptId: "attempt-2",
        providerSessionId: "session-2",
        providerTurnId: "pturn-2",
        toolName: "nabla-engine.nabla_memory_search",
      },
      g2.token,
    );
    expect(tracker.getTurnState("thread-reuse")?.substantiveWork).toBe(false);

    // Genuine g2 substantive work -> previewTurnSettlement does NOT consume state, commitTurnSettlement does once
    tracker.observeTurnItem(
      "thread-reuse",
      {
        id: "item-real",
        type: "file_change",
        status: "completed",
        runId: "run-shared",
        attemptId: "attempt-2",
        providerSessionId: "session-2",
        providerTurnId: "pturn-2",
      },
      g2.token,
    );
    const preview = tracker.previewTurnSettlement(
      "thread-reuse",
      {
        completed: true,
        runId: "run-shared",
        attemptId: "attempt-2",
        providerSessionId: "session-2",
        providerTurnId: "pturn-2",
      },
      g2.token,
    );
    expect(preview?.decision.emitReminder).toBe(true);
    expect(tracker.getTurnState("thread-reuse")).toBeDefined();

    // Missing providerTurnId or attemptId is rejected once active turn has them
    expect(
      tracker.previewTurnSettlement(
        "thread-reuse",
        {
          completed: true,
          runId: "run-shared",
          attemptId: "attempt-2",
          providerSessionId: "session-2",
        },
        g2.token,
      ),
    ).toBeNull();
    expect(
      tracker.previewTurnSettlement(
        "thread-reuse",
        {
          completed: true,
          runId: "run-shared",
          providerSessionId: "session-2",
          providerTurnId: "pturn-2",
        },
        g2.token,
      ),
    ).toBeNull();

    // Stale providerTurnId terminal cannot consume g2
    expect(
      tracker.commitTurnSettlement(
        "thread-reuse",
        {
          completed: true,
          runId: "run-shared",
          attemptId: "attempt-2",
          providerSessionId: "session-2",
          providerTurnId: "pturn-1",
        },
        null,
      ),
    ).toBeNull();
    expect(tracker.getTurnState("thread-reuse")).toBeDefined();

    const committed = tracker.commitTurnSettlement(
      "thread-reuse",
      {
        completed: true,
        runId: "run-shared",
        attemptId: "attempt-2",
        providerSessionId: "session-2",
        providerTurnId: "pturn-2",
      },
      preview,
    );
    expect(committed).toEqual({
      emitReminder: true,
      reason: "emit_checkpoint",
      reminder: NABLA_MEMORY_CHECKPOINT_REMINDER,
    });
    // Replay is idempotent
    expect(
      tracker.commitTurnSettlement(
        "thread-reuse",
        {
          completed: true,
          runId: "run-shared",
          attemptId: "attempt-2",
          providerSessionId: "session-2",
          providerTurnId: "pturn-2",
        },
        preview,
      ),
    ).toBeNull();
  });

  it("enforces affirmative memory-write entry persistence, session-instance isolation, and bindProviderTurn", () => {
    const tracker = new NablaMemoryLifecycleTracker();

    // Affirmative memory_write output validation
    const invalidOutputs: ReadonlyArray<unknown> = [
      undefined,
      null,
      {},
      { entry: {} },
      { entry: { id: "   " } },
      "Saved memory successfully.",
      "true",
      '"ok"',
      "123",
      { isError: true, entry: { id: "mem_err" } },
      { ok: false, entry: { id: "mem_err" } },
      { error: "refused", entry: { id: "mem_err" } },
      { structuredContent: { entry: { id: "mem_err" } }, isError: true },
      { structuredContent: { entry: { id: "mem_err" } }, result: { ok: false } },
      { result: { entry: { id: "mem_err" } }, content: [{ text: '{"error":"denied"}' }] },
      [{ text: '{"error":"denied"}' }, { text: '{"entry":{"id":"mem_err"}}' }],
      { entry: { id: "mem_err" }, status: " Canceled " },
      { entry: { id: "mem_err" }, status: "forbidden" },
      { entry: { id: "mem_err" }, status: "declined" },
      { entry: { id: "mem_err" }, executed: false },
    ];
    for (const output of invalidOutputs) {
      expect(
        classifyTurnItemEvidence({
          type: "dynamic_tool",
          status: "completed",
          toolName: "nabla-engine.nabla_memory_write",
          output,
        }),
      ).toBe("non_substantive");
      // Even explicit adapter classification cannot bypass affirmative output validation
      expect(
        classifyTurnItemEvidence({
          type: "dynamic_tool",
          status: "completed",
          toolName: "nabla-engine.nabla_memory_write",
          output,
          lifecycle: { classification: "memory_write_succeeded", executed: true },
        }),
      ).toBe("non_substantive");
    }

    for (const toolName of [
      "nabla_memory_write",
      "mcp__other_service__nabla_memory_write",
      "other-service.nabla_memory_write",
      "nabla-engine-unregistered_nabla_memory_write",
    ]) {
      for (const lifecycle of [
        undefined,
        { classification: "memory_write_succeeded" as const, executed: true },
      ]) {
        expect(
          classifyTurnItemEvidence({
            type: "dynamic_tool",
            status: "completed",
            toolName,
            output: { entry: { id: "not-nabla" } },
            lifecycle,
          }),
        ).toBe("non_substantive");
      }
    }

    const validOutputs: ReadonlyArray<unknown> = [
      { entry: { id: "mem_1" } },
      { structuredContent: { entry: { id: "mem_2" } } },
      { result: { entry: { id: "mem_3" } } },
      [{ type: "text", text: JSON.stringify({ entry: { id: "mem_4" } }) }],
      JSON.stringify({ entry: { id: "mem_5" } }),
    ];
    for (const output of validOutputs) {
      expect(
        classifyTurnItemEvidence({
          type: "dynamic_tool",
          status: "completed",
          toolName: "nabla-engine.nabla_memory_write",
          output,
        }),
      ).toBe("memory_write_succeeded");
    }

    // Same-ID session replacement teardown must NOT clear replacement session
    const oldSessionInstance = { id: "runtime-old" };
    const newSessionInstance = { id: "runtime-new" };
    tracker.beginTurn({
      threadId: "thread-same-session-id",
      runId: "run-1",
      attemptId: "att-1",
      providerSessionId: "shared-session-id",
      sessionInstance: oldSessionInstance,
      nablaLinked: true,
      taskThread: false,
      readOnly: false,
    });
    const replaced = tracker.beginTurn({
      threadId: "thread-same-session-id",
      runId: "run-2",
      attemptId: "att-2",
      providerSessionId: "shared-session-id",
      sessionInstance: newSessionInstance,
      nablaLinked: true,
      taskThread: false,
      readOnly: false,
    });
    tracker.clearSession("shared-session-id", oldSessionInstance);
    expect(tracker.getTurnState("thread-same-session-id")?.generation).toBe(
      replaced.token!.generation,
    );

    // bindProviderTurn locks providerTurnId early so stray earlier-turn items are rejected
    expect(
      tracker.bindProviderTurn(
        "thread-same-session-id",
        {
          runId: "run-2",
          attemptId: "att-2",
          providerSessionId: "shared-session-id",
          providerTurnId: "pt-new",
        },
        replaced.token,
      ),
    ).toBe(true);
    tracker.observeTurnItem(
      "thread-same-session-id",
      {
        id: "stray-item",
        type: "file_change",
        status: "completed",
        runId: "run-2",
        attemptId: "att-2",
        providerSessionId: "shared-session-id",
        providerTurnId: "pt-old",
      },
      replaced.token,
    );
    expect(tracker.getTurnState("thread-same-session-id")?.substantiveWork).toBe(false);

    // Clear with matching newSessionInstance succeeds
    tracker.clearSession("shared-session-id", newSessionInstance);
    expect(tracker.getTurnState("thread-same-session-id")).toBeUndefined();
  });
});
