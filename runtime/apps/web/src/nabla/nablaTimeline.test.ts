import {
  ProviderDriverKind,
  ProviderInstanceId,
  RunId,
  RuntimeRequestId,
  type OrchestrationV2ProviderTurn,
  type OrchestrationV2TurnItem,
} from "@nabla-engine/contracts";
import * as DateTime from "effect/DateTime";
import { describe, expect, it, vi } from "vite-plus/test";

import { deriveMessagesTimelineRows } from "../components/chat/MessagesTimeline.logic";
import { usageLimitRecoveryBannerItem } from "../components/chat/UsageLimitRecoveryBanner";
import { deriveTimelineEntriesFromVisibleTurnItems } from "../session-logic";
import { makeStreamingTimelineFixture } from "../test-fixtures";
import {
  formatChatTimestampTooltip,
  formatDayAwareTimestamp,
  formatShortTimestamp,
  formatUpcomingTimestamp,
} from "../timestampFormat";
import { setNablaEmbedded } from "./nablaEmbedded";
import {
  compactNablaWorkLabel,
  computeNablaRunDurationMs,
  formatNablaProviderName,
  formatNablaTurnTokens,
  isNablaDelAgent,
  turnModelLabel,
  withoutInnerSteps,
  withoutRepeatedRequests,
} from "./nablaTimeline.logic";

describe("nablaTimeline.logic", () => {
  it("strips Windows and POSIX workspace root prefixes from work labels", () => {
    const winRoot = "C:\\Users\\example\\AppData\\Local\\Temp\\proj-alpha";
    expect(
      compactNablaWorkLabel(
        "Read C:/Users/example/AppData/Local/Temp/proj-alpha/src/math.ts",
        winRoot,
      ),
    ).toBe("Read src/math.ts");
    expect(
      compactNablaWorkLabel(
        "Read C:\\Users\\example\\AppData\\Local\\Temp\\proj-alpha\\src\\math.ts",
        winRoot,
      ),
    ).toBe("Read src/math.ts");
    expect(compactNablaWorkLabel("Read proj-alpha/src/math.ts", winRoot)).toBe("Read src/math.ts");
    expect(
      compactNablaWorkLabel("Edit /home/user/proj-alpha/README.md", "/home/user/proj-alpha"),
    ).toBe("Edit README.md");
    expect(compactNablaWorkLabel("Ran git status", winRoot)).toBe("Ran git status");
    expect(compactNablaWorkLabel("Read /other/path.ts", undefined)).toBe("Read /other/path.ts");
  });

  it("names the model an answer ran on, also after its agent was given another one", () => {
    const codex = ProviderDriverKind.make("codex");
    const local = ProviderDriverKind.make("localModel");
    const labs = "ep_1111111111111111";
    const agent = { modelLabel: "Tickets", allowedModels: [labs] };
    for (const ran of [null, labs, `labs:${labs}@r3`]) {
      const label = turnModelLabel({ ran, listedName: "tickets (Labs)", driverKind: local, agent });
      expect(label, String(ran)).toBe("Tickets");
    }
    // The agent had another model then.
    const onLocal = { driverKind: local, agent };
    expect(turnModelLabel({ ran: "qwen3:8b", listedName: null, ...onLocal })).toBe("qwen3:8b");
    expect(turnModelLabel({ ran: "qwen3:8b", listedName: "Qwen3 8B", ...onLocal })).toBe(
      "Qwen3 8B",
    );
    const other = "labs:ep_2222222222222222@r1";
    expect(turnModelLabel({ ran: other, listedName: null, ...onLocal })).toBe("Nabla Labs model");

    // An agent without a name for its model, and a basic provider.
    const plain = { allowedModels: ["gpt-5.5"] };
    const ran = (model: string | null, listedName: string | null, planned: typeof plain | null) =>
      turnModelLabel({ ran: model, listedName, driverKind: codex, agent: planned });
    expect(ran("gpt-5.5", "GPT-5.5", plain)).toBe("GPT-5.5");
    // A signed-out program lists no model; its answers keep the name its list showed.
    expect(ran("gpt-6.3-astra", null, null)).toBe("6.3 Astra");
    expect(ran("gpt-5.5", null, null)).toBe("GPT-5.5");
    expect(ran(null, null, null)).toBeNull();
  });

  it("resolves Nabla provider and agent display names", () => {
    expect(
      formatNablaProviderName({
        instanceId: ProviderInstanceId.make("claudeAgent"),
        driverKind: ProviderDriverKind.make("claudeAgent"),
        registeredName: "Claude",
        nablaAgentName: null,
      }),
    ).toBe("Claude Code");
    expect(
      formatNablaProviderName({
        instanceId: ProviderInstanceId.make("claude-work"),
        driverKind: ProviderDriverKind.make("claudeAgent"),
        registeredName: "Work Claude",
        nablaAgentName: null,
      }),
    ).toBe("Work Claude");
    expect(
      formatNablaProviderName({
        instanceId: ProviderInstanceId.make("codex"),
        driverKind: ProviderDriverKind.make("codex"),
        registeredName: "Codex",
        nablaAgentName: null,
      }),
    ).toBe("Codex");
    expect(
      formatNablaProviderName({
        instanceId: ProviderInstanceId.make("nabla-del"),
        driverKind: ProviderDriverKind.make("codex"),
        registeredName: "Del",
        nablaAgentName: "Del",
      }),
    ).toBe("Del");
    expect(isNablaDelAgent("nabla-del")).toBe(true);
    expect(isNablaDelAgent("nabla-custom", { agentId: "del", builtIn: true })).toBe(true);
    expect(isNablaDelAgent("claudeAgent")).toBe(false);
  });

  it("shows what asked the person once: an allowed step, and the question with its answer", () => {
    const { base, runId, threadId } = makeStreamingTimelineFixture();
    const at = (id: string, nativeId: string | null) => ({
      ...base(id, runId, 1),
      nativeItemRef:
        nativeId === null
          ? null
          : {
              driver: ProviderDriverKind.make("claudeAgent"),
              nativeId,
              strength: "strong" as const,
            },
    });
    const step = (id: string, nativeId: string): OrchestrationV2TurnItem => ({
      ...at(id, nativeId),
      type: "command_execution",
      input: "npm test",
      output: "",
    });
    const request = (id: string, nativeId: string | null): OrchestrationV2TurnItem => ({
      ...at(id, nativeId),
      type: "approval_request",
      requestId: RuntimeRequestId.make(id),
      requestKind: "command",
      prompt: "npm test",
    });
    const asking = (id: string, nativeId: string): OrchestrationV2TurnItem => ({
      ...at(id, nativeId),
      type: "dynamic_tool",
      toolName: "AskUserQuestion",
      input: {},
      output: null,
    });
    const question = (id: string, nativeId: string): OrchestrationV2TurnItem => ({
      ...at(id, nativeId),
      type: "user_input_request",
      requestId: RuntimeRequestId.make(id),
      questions: [],
    });
    const entries = (items: OrchestrationV2TurnItem[]) =>
      deriveTimelineEntriesFromVisibleTurnItems({
        visibleTurnItems: items.map((item, position) => ({
          position,
          visibility: "local",
          sourceThreadId: threadId,
          sourceItemId: item.id,
          item,
        })),
        optimisticMessages: [],
      });
    const kept = (items: OrchestrationV2TurnItem[], waiting: string[] = []) =>
      withoutRepeatedRequests(
        entries(items),
        new Set(waiting.map((id) => RuntimeRequestId.make(id))),
      ).map((entry) => (entry.kind === "work" ? entry.entry.projectedItem?.item.id : entry.kind));

    expect(kept([step("test", "call-1"), request("allowed", "call-1")])).toEqual(["test"]);
    expect(kept([request("allowed", "call-1"), step("test", "call-1")])).toEqual(["test"]);
    // One that waits is what the person answers. A step elsewhere, such as in an agent's own chat,
    // leaves its request as the only sign of it here.
    const waits = [step("test", "call-1"), request("asks", "call-1")];
    expect(kept(waits, ["asks"])).toEqual(["test", "asks"]);
    expect(kept([step("test", "call-1"), request("other", "call-2")])).toEqual(["test", "other"]);
    expect(kept([step("test", "call-1"), request("unnamed", null)])).toEqual(["test", "unnamed"]);
    // The question's own row holds what was asked and answered, also while it waits.
    expect(kept([asking("tool", "call-3"), question("which", "call-3")])).toEqual(["which"]);
    expect(kept([asking("tool", "call-3"), question("which", "call-4")])).toEqual([
      "tool",
      "which",
    ]);

    const rows = deriveMessagesTimelineRows({
      timelineEntries: entries([step("test", "call-1"), request("allowed", "call-1")]),
      expandedRunIds: new Set([runId]),
      isWorking: false,
      turnDiffSummaries: [],
      supportsConversationRollback: false,
    });
    expect(rows.flatMap((row) => ("groupedEntries" in row ? row.groupedEntries : [])).length).toBe(
      1,
    );
  });

  it("leaves out how an agent looks its tools up, and a card it sent again", () => {
    const { base, runId, threadId } = makeStreamingTimelineFixture();
    const call = (
      id: string,
      toolName: string,
      status: "completed" | "failed" = "completed",
    ): OrchestrationV2TurnItem => ({
      ...base(id, runId, 1),
      status,
      type: "dynamic_tool",
      toolName,
      input: {},
      output: null,
    });
    const kept = (items: OrchestrationV2TurnItem[], live = false) =>
      withoutInnerSteps(
        deriveTimelineEntriesFromVisibleTurnItems({
          visibleTurnItems: items.map((item, position) => ({
            position,
            visibility: "local",
            sourceThreadId: threadId,
            sourceItemId: item.id,
            item,
          })),
          optimisticMessages: [],
        }),
        live ? runId : null,
      ).map((entry) =>
        entry.kind === "work"
          ? entry.entry.projectedItem?.item.id
          : entry.kind === "event" && entry.projectedItem.item.id,
      );
    const swarm = "mcp__nabla-engine__nabla_build_swarm";
    const agent = "nabla-engine.nabla_build_agent";

    expect(kept([call("find", "ToolSearch"), call("read", "Read")])).toEqual(["read"]);
    expect(kept([call("refused", swarm, "failed"), call("card", swarm)])).toEqual(["card"]);
    // While the turn goes on the agent may still send it again; one that never came has failed.
    expect(kept([call("refused", swarm, "failed")], true)).toEqual([]);
    expect(kept([call("refused", swarm, "failed")])).toEqual(["refused"]);
    expect(kept([call("refused", agent, "failed"), call("card", swarm)])).toEqual([
      "refused",
      "card",
    ]);
    expect(kept([call("wrong", "Read", "failed"), call("right", "Read")], true)).toEqual([
      "wrong",
      "right",
    ]);
  });

  it("computes settled run durations and formats aggregated token usage", () => {
    const start = DateTime.makeUnsafe("2026-11-20T08:00:00.000Z");
    const end = DateTime.makeUnsafe("2026-11-20T08:00:09.500Z");
    expect(
      computeNablaRunDurationMs({
        requestedAt: start,
        startedAt: start,
        completedAt: end,
      }),
    ).toBe(9_500);
    expect(
      computeNablaRunDurationMs({
        requestedAt: start,
        startedAt: start,
        completedAt: null,
      }),
    ).toBeNull();

    const turns: ReadonlyArray<Pick<OrchestrationV2ProviderTurn, "tokenUsage" | "turnTokenUsage">> =
      [
        {
          turnTokenUsage: {
            usageScope: "main_agent",
            usageStatus: "complete",
            hasSubagents: false,
            inputTokens: 1_000,
            outputTokens: 250,
            cachedInputTokens: 600,
          },
        },
        {
          turnTokenUsage: {
            usageScope: "main_agent",
            usageStatus: "complete",
            hasSubagents: false,
            inputTokens: 240,
            outputTokens: 130,
          },
        },
      ];
    expect(formatNablaTurnTokens(turns)).toBe("1,240 in · 380 out · 600 cached");
    expect(
      formatNablaTurnTokens([
        { tokenUsage: { usedTokens: 1_620, updatedAt: "2026-11-20T08:00:09.500Z" } },
      ]),
    ).toBe("1,620 tokens");
    expect(formatNablaTurnTokens([])).toBeNull();
  });

  it("forces en-US timeline timestamps inside Nabla without altering standalone formatting", () => {
    using stack = new DisposableStack();
    stack.defer(() => setNablaEmbedded(false));

    setNablaEmbedded(true);
    const now = Date.parse("2026-11-20T12:00:00.000Z");
    const sameDayIso = "2026-11-20T17:38:00.000Z";
    const olderIso = "2026-11-18T17:38:00.000Z";

    expect(formatDayAwareTimestamp(sameDayIso, "locale", now, "UTC")).toBe("5:38 PM");
    expect(formatDayAwareTimestamp(sameDayIso, "12-hour", now, "UTC")).toBe("5:38 PM");
    expect(formatDayAwareTimestamp(sameDayIso, "24-hour", now, "UTC")).toBe("17:38");
    expect(formatDayAwareTimestamp(olderIso, "12-hour", now, "UTC")).toBe("11/18 5:38 PM");
    expect(formatUpcomingTimestamp("2026-11-20T17:30:00.000Z", "12-hour", now, "UTC")).toBe(
      "5:30 PM",
    );
    expect(formatShortTimestamp(sameDayIso, "locale")).not.toMatch(/[가-힣]/u);
    expect(formatChatTimestampTooltip(sameDayIso, "locale")).not.toMatch(/[가-힣]/u);

    const stoppedAt = new Date(2026, 10, 20, 12, 0);
    const resetAt = new Date(2026, 10, 20, 17, 30);
    using _now = vi.spyOn(Date, "now").mockReturnValue(stoppedAt.getTime());

    const embeddedBanner = usageLimitRecoveryBannerItem({
      runId: RunId.make("run-1"),
      errorCode: null,
      resetAt: resetAt.toISOString(),
      stoppedAt: stoppedAt.toISOString(),
      settled: false,
      requestPending: false,
      snoozedUntil: null,
      recovery: null,
      timestampFormat: "12-hour",
      onChange: async () => {},
    });
    expect(typeof embeddedBanner.description).toBe("string");
    expect(embeddedBanner.description).toBe("Resets 5:30 PM");
    expect(embeddedBanner.title).toBe("Usage limit reached");

    setNablaEmbedded(false);
    const standaloneBanner = usageLimitRecoveryBannerItem({
      runId: RunId.make("run-1"),
      errorCode: null,
      resetAt: resetAt.toISOString(),
      stoppedAt: stoppedAt.toISOString(),
      settled: false,
      requestPending: false,
      snoozedUntil: null,
      recovery: null,
      timestampFormat: "24-hour",
      onChange: async () => {},
    });
    expect(standaloneBanner.title).toBe("Usage limit reached");
    expect(standaloneBanner.description).toBe("Resets 17:30");
  });
});
