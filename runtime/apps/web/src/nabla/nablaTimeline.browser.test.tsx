import "~/index.css";

import { createMemoryHistory } from "@tanstack/react-router";
import {
  EnvironmentId,
  NablaInstanceId,
  ProviderDriverKind,
  ProviderInstanceId,
  ProviderTurnId,
  RunId,
  RuntimeRequestId,
  ScheduledTaskId,
  ThreadId,
  WS_METHODS,
  type NablaAgentsSnapshot,
  type NablaEngineAgent,
  type OrchestrationV2TurnItem,
  type ServerProvider,
} from "@nabla-engine/contracts";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import type * as Context from "effect/Context";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as Stream from "effect/Stream";
import { describe, expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { AppRoot } from "~/AppRoot";
import "~/components/ChatView";
import { ThreadHoverCard } from "~/components/ThreadHoverCard";
import { ComposerBannerStack } from "~/components/chat/ComposerBannerStack";
import { ProposedPlanCard } from "~/components/chat/ProposedPlanCard";
import { ProviderStatusBanner } from "~/components/chat/ProviderStatusBanner";
import { TimelinePendingApprovalRow } from "~/components/chat/TimelinePendingApprovalRow";
import {
  LiveWorkEntryTimelineRow,
  WorkGroupSection,
  WorkGroupToggleTimelineRow,
} from "~/components/chat/TimelineWorkGroupRows";
import {
  TimelineRowActivityCtx,
  TimelineRowCtx,
  type TimelineRowActivityState,
  type TimelineRowSharedState,
  type TimelineWorkEntry,
} from "~/components/chat/timelineRowContext";
import { usageLimitRecoveryBannerItem } from "~/components/chat/UsageLimitRecoveryBanner";
import { WorkLogBlock } from "~/components/chat/WorkLog";
import { __setClientSettingsForTests, getClientSettings } from "~/hooks/useSettings";
import { getRouter } from "~/router";
import { appAtomRegistry, AppAtomRegistryProvider } from "~/rpc/atomRegistry";
import { serverEnvironment } from "~/state/server";
import {
  answerRpc,
  assistantItem,
  CLAUDE_PROVIDER,
  CODEX_PROVIDER,
  dispatchedCommands,
  emitThreadEvent,
  ENVIRONMENT_ID,
  installFakeEnvironment,
  runningRun,
  threadWithHistory,
  type FakeDriver,
  type FakeThread,
} from "../../test/fakeEnvironment";
import { render } from "../../test/render";
import { AgentModelLine } from "./AgentFace";
import { setNablaEmbedded } from "./nablaEmbedded";
import { setNablaViews } from "./nablaViews";
import { NablaWorkText } from "./NablaWorkLine";
import { setNablaHost } from "./native/host";
import { makeTestFolderTrust, makeTestNablaHost } from "../../test/nablaHost";

// The socket is the only fake layer; see test/appScenarios.renders.tsx.
vi.mock("../../../../packages/client-runtime/src/connection/driver.ts", async (importOriginal) => {
  const [actual, { fakeDriver }, Layer] = await Promise.all([
    importOriginal<{ readonly ConnectionDriver: Context.Key<unknown, FakeDriver> }>(),
    import("../../test/fakeEnvironment"),
    import("effect/Layer"),
  ]);
  return { ...actual, layer: Layer.succeed(actual.ConnectionDriver, fakeDriver) };
});

vi.mock(import("~/rpc/requestLatencyState"), async (original) => ({
  ...(await original()),
  trackRpcRequestSent: () => {},
}));

const CLAUDE = ProviderInstanceId.make("claudeAgent");
const DEL = NablaInstanceId.make("nabla-del");
const DEL_PROVIDER = {
  ...CODEX_PROVIDER,
  instanceId: DEL,
  displayName: "Del",
};
const DEL_AGENT: NablaEngineAgent = {
  agentId: "del",
  instanceId: DEL,
  name: "Del",
  description: "Design assistant",
  accentColor: null,
  baseDriver: "codex",
  homePath: null,
  model: "openrouter-luna",
  allowedModels: ["openrouter-luna"],
  effort: null,
  runtimeModeCeiling: null,
  delegatable: false,
  enabled: true,
  builtIn: true,
  revision: 1,
  refusal: null,
};
const LONG_TURN_NAME =
  "Cross Regional Logistics Compliance Audit And Quality Assurance Verification Reviewer";
const LONG_TURN = NablaInstanceId.make("nabla-long-turn");
const LONG_TURN_PROVIDER = {
  ...CLAUDE_PROVIDER,
  instanceId: LONG_TURN,
  displayName: LONG_TURN_NAME,
};
const LONG_TURN_AGENT: NablaEngineAgent = {
  ...DEL_AGENT,
  agentId: "long-turn",
  instanceId: LONG_TURN,
  name: LONG_TURN_NAME,
  baseDriver: "claudeAgent",
  model: "claude-opus-4-6",
  allowedModels: ["claude-opus-4-6"],
};
const AGENTS: NablaAgentsSnapshot = {
  revision: "agents-de4",
  agents: [DEL_AGENT, LONG_TURN_AGENT],
  installed: [],
};

function setupEmbedded(stack: DisposableStack, insideNabla: boolean) {
  const previousSettings = getClientSettings();
  stack.defer(() => __setClientSettingsForTests(previousSettings));
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    onboardingCompletedAt: "2026-01-01T00:00:00.000Z",
  });
  const reset = () => {
    setNablaViews(null);
    setNablaHost(null);
    setNablaEmbedded(false);
  };
  reset();
  stack.defer(reset);
  const host = makeTestNablaHost();
  if (insideNabla) {
    setNablaHost(host);
    setNablaEmbedded(true);
  }
  return host;
}

function buildConversationThread(): FakeThread {
  const onClaude = { instanceId: CLAUDE, model: "claude-opus-4-6" };
  const onDel = { instanceId: DEL, model: "gpt-5.5" };
  const thread = threadWithHistory("de4-thread", 2, onDel);
  const [firstRun, secondRun] = thread.runs;
  const runStart = DateTime.makeUnsafe("2026-03-17T19:12:20.000Z");
  const runEnd = DateTime.makeUnsafe("2026-03-17T19:12:29.500Z");
  return {
    ...thread,
    title: "Timeline check",
    runs: [
      {
        ...firstRun!,
        providerInstanceId: CLAUDE,
        modelSelection: onClaude,
        requestedAt: runStart,
        startedAt: runStart,
        completedAt: runEnd,
      },
      {
        ...secondRun!,
        providerInstanceId: DEL,
        modelSelection: onDel,
        requestedAt: runStart,
        startedAt: runStart,
        completedAt: runEnd,
      },
    ],
  };
}

function makeTimelineRowContext(
  overrides: Partial<TimelineRowSharedState> = {},
): TimelineRowSharedState {
  const environmentId = EnvironmentId.make("env-de4");
  const threadId = ThreadId.make("thread-de4");
  return {
    pendingApprovals: new Map(),
    respondingRequestIds: [],
    canOperateThread: true,
    onRespondToApproval: vi.fn(async () => undefined),
    citationRequest: null,
    onReplyToResponse: vi.fn(() => true),
    listRef: { current: null },
    timestampFormat: "12-hour",
    routeThreadKey: `${environmentId}:${threadId}`,
    threadRef: { environmentId, threadId },
    markdownCwd: "C:/Users/example/AppData/Local/Temp/proj-alpha",
    resolvedTheme: "light",
    workspaceRoot: "C:/Users/example/AppData/Local/Temp/proj-alpha",
    skills: [],
    runs: [],
    activeThreadEnvironmentId: environmentId,
    onRevertToTurnCount: vi.fn(),
    onUseArtifactTemplate: vi.fn(),
    onSendAppMessage: undefined,
    onAppFullscreenChange: vi.fn(),
    onRunShellCommand: undefined,
    findActive: false,
    onImageExpand: vi.fn(),
    onOpenToolDiff: undefined,
    onOpenTurnDiff: undefined,
    renderHtmlRender: undefined,
    turnItemSource: undefined,
    onOpenThread: vi.fn(),
    workflowOpening: null,
    onForkFromRun: undefined,
    onToggleTurnFold: vi.fn(),
    onToggleAttemptFold: vi.fn(),
    onFileOpen: vi.fn(),
    onFileDownload: vi.fn(),
    openPullRequest: vi.fn(),
    onToggleWorkGroup: vi.fn(),
    onToggleWorkEntry: vi.fn(),
    onCancelWorktreeSetup: null,
    retryableWorkspacePreparationRunIds: new Set(),
    onRetryWorkspacePreparation: null,
    onWorktreeSetupWorkLocally: null,
    onOpenWorktreeSetupTerminal: null,
    workGroupViewState: { scrollPositions: new Map(), expandedEntries: new Set() },
    ...overrides,
  };
}

const IDLE_ACTIVITY: TimelineRowActivityState = {
  isWorking: false,
  isCompacting: false,
  isRevertingCheckpoint: false,
  awaitingUser: false,
  isPreparingWorktree: false,
  providerStartingLabel: null,
  latestRunId: null,
  backgroundWorktreeSetup: null,
  liveAnswerPreview: null,
};

describe("DE4 Nabla timeline invariants (embedded vs standalone)", () => {
  it.each([false, true])(
    "inside Nabla %s: visible 24px agent header, pl-8 indent, and hover tail actions + TurnDetails popover",
    async (insideNabla) => {
      using stack = new DisposableStack();
      setupEmbedded(stack, insideNabla);
      const thread = buildConversationThread();
      stack.use(
        installFakeEnvironment([thread], {
          providers: [CLAUDE_PROVIDER, CODEX_PROVIDER, DEL_PROVIDER],
          settings: {
            providerInstances: {
              [DEL]: { driver: "codex", displayName: "Del", enabled: true },
            },
          },
        }),
      );
      stack.use(
        answerRpc(WS_METHODS.nablaSubscribeAgents, () =>
          Stream.concat(Stream.make(AGENTS), Stream.never),
        ),
      );
      await page.viewport(1400, 900);
      const router = getRouter(
        createMemoryHistory({ initialEntries: [`/${ENVIRONMENT_ID}/${thread.id}`] }),
      );
      await router.load();
      // AppRoot brings its own router.
      await using _app = await render(<AppRoot router={router} />, { router: false });

      await expect.element(page.getByText("Answer 0 for de4-thread.")).toBeVisible();
      await expect.element(page.getByText("Answer 1 for de4-thread.")).toBeVisible();

      if (insideNabla) {
        const headers = [...document.querySelectorAll<HTMLElement>("[data-nabla-turn-header]")];
        expect(headers.length).toBe(2);
        expect(headers[0]!.querySelector("h3")?.textContent).toBe("Claude Code");
        expect(headers[1]!.querySelector("h3")?.textContent).toBe("Del");
        // A 24px slot: a default agent's bare 20px logo, with no circle and no harness logo.
        const avatar = headers[0]!.querySelector<HTMLElement>("[data-nabla-turn-avatar]");
        expect(avatar).not.toBeNull();
        expect(avatar!.getBoundingClientRect().width).toBe(24);
        expect(avatar!.getBoundingClientRect().height).toBe(24);
        const logo = avatar!.querySelector("svg")!.getBoundingClientRect();
        expect([logo.width, logo.height]).toEqual([20, 20]);
        expect(getComputedStyle(avatar!).borderTopWidth).toBe("0px");
        expect(getComputedStyle(avatar!).backgroundColor).toBe("rgba(0, 0, 0, 0)");
        expect(headers[0]!.querySelector("[data-nabla-harness]")).toBeNull();
        // Del has a mark of its own, which names no harness either.
        expect(headers[1]!.querySelector('[data-nabla-face="del"]')).not.toBeNull();
        expect(headers[1]!.querySelector("[data-nabla-harness]")).toBeNull();
        // Answer body indented pl-8 (32px)
        const bodies = [...document.querySelectorAll<HTMLElement>("[data-nabla-turn-body]")];
        expect(bodies.length).toBe(2);
        expect(getComputedStyle(bodies[0]!).paddingLeft).toBe("32px");

        // Hover .tail-action strip with duration, Details, Copy, Reply
        const tails = [...document.querySelectorAll<HTMLElement>("[data-nabla-turn-tail]")];
        expect(tails.length).toBe(2);
        expect(tails[0]!.querySelector("[data-nabla-turn-duration]")?.textContent).toBe("9.5s");
        const timeText = tails[0]!.querySelector("[data-nabla-turn-time]")?.textContent ?? "";
        // The 24-hour clock of every other page, whatever language the browser has.
        expect(timeText).toMatch(/\b\d{2}:\d{2}$/u);
        expect(timeText).not.toMatch(/[가-힣]/u);

        const detailsTrigger = tails[0]!.querySelector<HTMLButtonElement>(
          "[data-nabla-tail-action='details']",
        );
        expect(detailsTrigger).not.toBeNull();
        expect(tails[0]!.querySelector("[data-nabla-tail-action='copy']")).not.toBeNull();
        expect(tails[0]!.querySelector("[data-nabla-tail-action='reply']")).not.toBeNull();

        await userEvent.click(detailsTrigger!);
        const details = page.getByRole("dialog", { name: "Turn details" });
        await expect.element(details).toBeVisible();
        await expect.element(details.getByText("Claude Code")).toBeVisible();
        await expect.element(details.getByText("Opus 4.6")).toBeVisible();
        await expect.element(details.getByText("9.5s")).toBeVisible();
        await expect.element(details.getByText("completed")).toBeVisible();
        expect(details.element().textContent ?? "").not.toMatch(/[가-힣]/u);
      } else {
        expect(document.querySelectorAll("[data-nabla-turn-header]")).toHaveLength(0);
        expect(document.querySelectorAll("[data-nabla-turn-body]")).toHaveLength(0);
        expect(document.querySelectorAll("[data-nabla-turn-tail]")).toHaveLength(0);
        const srAuthors = [...document.querySelectorAll("h3.sr-only")]
          .map((el) => el.textContent)
          .filter((name) => name !== "You");
        expect(srAuthors).toEqual(["Nabla", "Del"]);
      }
    },
  );

  it.each([false, true])(
    "inside Nabla %s: each step of a turn is a plain line with what it did and how it ended",
    async (insideNabla) => {
      using stack = new DisposableStack();
      setupEmbedded(stack, insideNabla);
      const root = "C:/Users/example/AppData/Local/Temp/proj-alpha";
      const start = Date.parse("2026-03-17T19:12:25.000Z");
      const step = (
        id: string,
        item: Record<string, unknown>,
        toolLifecycleStatus: "completed" | "failed" | "inProgress" = "completed",
      ): TimelineWorkEntry => {
        const structuredPayload = {
          title: null,
          startedAt: DateTime.makeUnsafe(start),
          completedAt:
            toolLifecycleStatus === "inProgress" ? null : DateTime.makeUnsafe(start + 4_000),
          ...item,
        } as unknown as OrchestrationV2TurnItem;
        return {
          id,
          createdAt: "2026-03-17T19:12:25.000Z",
          runId: RunId.make("run-1"),
          label: "Step",
          tone: "tool",
          itemType: structuredPayload.type,
          toolLifecycleStatus,
          structuredPayload,
          ...(structuredPayload.type === "command_execution"
            ? { command: structuredPayload.input }
            : {}),
        };
      };
      const entries = [
        step("s1", {
          type: "dynamic_tool",
          toolName: "Read",
          input: { file_path: `${root}/a.ts` },
        }),
        step("s2", {
          type: "dynamic_tool",
          toolName: "Read",
          input: { file_path: `${root}/b.ts` },
        }),
        step("s3", { type: "command_execution", input: "npm run build" }),
        step("s4", {
          type: "file_change",
          fileName: `${root}/src/math.ts`,
          additions: 12,
          deletions: 3,
        }),
        step("s5", { type: "command_execution", input: "npm test", exitCode: 1 }, "failed"),
        step("s6", { type: "command_execution", input: "npm test" }, "inProgress"),
      ];
      const ctx = makeTimelineRowContext({ workspaceRoot: root });

      await using screen = await render(
        <AppAtomRegistryProvider>
          <TimelineRowCtx value={ctx}>
            <TimelineRowActivityCtx value={IDLE_ACTIVITY}>
              <WorkLogBlock layout="group-header">
                <WorkGroupToggleTimelineRow
                  row={{
                    kind: "work-toggle",
                    id: "toggle-1",
                    createdAt: "2026-03-17T19:12:25.000Z",
                    groupId: "group-1",
                    hiddenCount: 2,
                    expanded: true,
                    summary: "Read 2 files",
                    summaryKind: "read",
                    hasFailure: false,
                  }}
                />
              </WorkLogBlock>
              <WorkLogBlock layout="group-content">
                <WorkGroupSection
                  anchorKey="group-1:details"
                  groupedEntries={entries.slice(0, 2)}
                  isExpandedToolGroup
                />
              </WorkLogBlock>
              <WorkLogBlock>
                <LiveWorkEntryTimelineRow
                  row={{
                    kind: "work-live",
                    id: "live-1",
                    createdAt: "2026-03-17T19:12:26.000Z",
                    entry: entries.at(-1)!,
                    groupedEntries: entries,
                    groupId: "group-live",
                    expanded: false,
                    active: true,
                  }}
                />
              </WorkLogBlock>
            </TimelineRowActivityCtx>
          </TimelineRowCtx>
        </AppAtomRegistryProvider>,
        // Work group rows read timeline context directly without a router.
        { router: false },
      );

      if (!insideNabla) {
        expect(screen.container.querySelector("[data-nabla-work-block]")).toBeNull();
        expect(screen.container.querySelector("[data-nabla-work-card]")).toBeNull();
        expect(screen.container.querySelector("[data-nabla-work-toggle]")).toBeNull();
        expect(screen.container.querySelector("[data-nabla-live-work]")).toBeNull();
        return;
      }

      // The steps stand in the column of the agent's words.
      const block = screen.container.querySelector<HTMLElement>("[data-nabla-work-block]")!;
      expect(getComputedStyle(block).paddingLeft).toBe("36px");
      const toggle = screen.container.querySelector<HTMLElement>("[data-nabla-work-toggle]")!;
      expect(toggle.textContent).toContain("Read 2 files");

      // No rail, no plate, no tick, no spinner: a picture, words and a right end.
      const list = screen.container.querySelector<HTMLElement>("[data-nabla-work-card]")!;
      expect(getComputedStyle(list).borderLeftWidth).toBe("0px");
      const live = screen.container.querySelector<HTMLElement>("[data-nabla-live-work]")!;
      expect(live.querySelector(".text-success, .animate-spin, [role=status]")).toBeNull();
      const rows = [...live.querySelectorAll<HTMLElement>("[data-work-entry-id]")];
      const words = (row: HTMLElement) =>
        row.querySelector("[data-nabla-work-text]")!.textContent.replace(/\s+/gu, " ").trim();
      const ending = (row: HTMLElement) =>
        row.querySelector("[data-nabla-work-result]")?.textContent;
      expect(rows.map(words)).toEqual([
        "Rannpm run build",
        "Editedmath.ts",
        "Rannpm test",
        "Runningnpm test",
      ]);
      expect(rows.slice(0, 3).map(ending)).toEqual(["4s", "+12 \u22123", "Failed"]);
      const line = rows[0]!.querySelector<HTMLElement>("[data-nabla-work-row]")!;
      expect(getComputedStyle(line).fontSize).toBe("14px");
      expect(rows.map((row) => row.getAttribute("aria-label")).at(2)).toBe("Ran npm test (Failed)");

      // Only the step that runs now moves.
      const moving = [...live.querySelectorAll(".live-tool-shine")];
      expect(moving.map((one) => one.textContent)).toEqual(["Running"]);

      // The steps before the last four wait behind one line.
      const earlier = live.querySelector<HTMLElement>("[data-nabla-work-earlier]")!;
      expect(earlier.textContent).toBe("2 earlier steps");
      await userEvent.click(earlier);
      expect(ctx.onToggleWorkGroup).toHaveBeenCalledWith("group-live", "live-1");
    },
  );

  it("cuts a long command, not the words before it", async () => {
    using stack = new DisposableStack();
    setupEmbedded(stack, true);
    const command = "cd /work/shop && grep -rn price . ".repeat(12);
    await using screen = await render(
      <div style={{ width: 640 }}>
        <NablaWorkText line={{ verb: "Ran", code: command }} moving={false} />
        <NablaWorkText line={{ verb: "Used ".repeat(60), code: "npm test" }} moving={false} />
      </div>,
      { router: false },
    );
    const parts = [...screen.container.querySelectorAll<HTMLElement>("[data-nabla-work-text] > *")];
    expect(parts.map((part) => part.scrollWidth > part.clientWidth)).toEqual([
      false,
      true,
      true,
      false,
    ]);
  });

  it.each([false, true])(
    "inside Nabla %s: elevated .card-raised approval card with its question and button hierarchy",
    async (insideNabla) => {
      using stack = new DisposableStack();
      setupEmbedded(stack, insideNabla);
      const onRespondToApproval = vi.fn(async () => undefined);
      const ctx = makeTimelineRowContext({ onRespondToApproval });
      const subfolder = "packages/customer-notification-delivery-service/database-migrations";
      const cwd = `${ctx.workspaceRoot}/${subfolder}`;
      const requestId = RuntimeRequestId.make("approval-req-1");

      await using screen = await render(
        <AppAtomRegistryProvider>
          <TimelineRowCtx value={ctx}>
            <TimelinePendingApprovalRow
              approval={{
                requestId,
                requestKind: "command",
                createdAt: "2026-03-17T19:12:25.000Z",
                detail: "rm -rf dist",
                reason: "Clean build output before rebuild",
                cwd,
                responseCapability: "live",
              }}
            />
          </TimelineRowCtx>
        </AppAtomRegistryProvider>,
        // Approval row reads timeline context directly without a router.
        { router: false },
      );

      if (insideNabla) {
        const card = screen.container.querySelector<HTMLElement>("[data-nabla-approval-card]");
        expect(card).not.toBeNull();
        expect(getComputedStyle(card!).borderRadius).toBe("10px");
        expect(getComputedStyle(card!).boxShadow).not.toBe("none");

        await expect.element(screen.getByText("Run this?")).toBeVisible();
        await expect.element(screen.getByText("Clean build output before rebuild")).toBeVisible();
        expect(card!.textContent).not.toContain("Folder:");
        await expect.element(screen.getByText("rm -rf dist")).toBeVisible();
        const path = screen.getByText(cwd, { exact: true });
        await expect.element(path).not.toBeVisible();
        await userEvent.click(screen.getByText("Details", { exact: true }));
        await expect.element(path).toBeVisible();

        const allowOnce = screen.getByRole("button", { name: "Allow once" });
        const alwaysAllow = screen.getByRole("button", { name: "Always allow" });
        const deny = screen.getByRole("button", { name: "Deny" });
        await expect.element(allowOnce).toBeVisible();
        await expect.element(alwaysAllow).toBeVisible();
        await expect.element(deny).toBeVisible();
        // Nabla D742: the label carries the hierarchy, not a fill - Allow once is the head ink at 600.
        const look = (button: typeof deny) => getComputedStyle(button.element());
        expect(look(allowOnce).fontWeight).toBe("600");
        expect(look(deny).fontWeight).not.toBe("600");
        expect(look(allowOnce).color).not.toBe(look(deny).color);
        expect(look(deny).backgroundColor).toBe("rgba(0, 0, 0, 0)");

        await userEvent.click(allowOnce);
        expect(onRespondToApproval).toHaveBeenCalledWith(requestId, "accept");
      } else {
        expect(screen.container.querySelector("[data-nabla-approval-card]")).toBeNull();
        await expect.element(screen.getByText("Waiting for approval")).toBeVisible();
      }
    },
  );

  it("asks about the command and keeps the shell that runs it in Details", async () => {
    using stack = new DisposableStack();
    setupEmbedded(stack, true);
    const line = `/bin/zsh -lc 'npm test'`;
    await using screen = await render(
      <AppAtomRegistryProvider>
        <TimelineRowCtx value={makeTimelineRowContext()}>
          <TimelinePendingApprovalRow
            approval={{
              requestId: RuntimeRequestId.make("approval-shell"),
              requestKind: "command",
              createdAt: "2026-03-17T19:12:25.000Z",
              detail: line,
              responseCapability: "live",
            }}
          />
        </TimelineRowCtx>
      </AppAtomRegistryProvider>,
      { router: false },
    );

    const command = screen.getByLabelText("Command");
    await expect.element(command).toBeVisible();
    expect(command.element().textContent).toBe("npm test");
    const whole = screen.getByText(line, { exact: true });
    await expect.element(whole).not.toBeVisible();
    await userEvent.click(screen.getByText("Details", { exact: true }));
    await expect.element(whole).toBeVisible();
  });

  it("folds a Routine's words under its name and opens the Routine that sent them", async () => {
    using stack = new DisposableStack();
    const host = setupEmbedded(stack, true);
    const thread = threadWithHistory("routine-thread", 1);
    const scheduledTaskId = ScheduledTaskId.make("nabla-routine:morning-check");
    const items = thread.items.map((item) =>
      item.type === "user_message" ? { ...item, scheduledTaskId } : item,
    );
    stack.use(installFakeEnvironment([{ ...thread, items }], { providers: [CODEX_PROVIDER] }));
    await page.viewport(1400, 900);
    const router = getRouter(
      createMemoryHistory({ initialEntries: [`/${ENVIRONMENT_ID}/${thread.id}`] }),
    );
    await router.load();
    await using _app = await render(<AppRoot router={router} />, { router: false });

    const message = page.getByRole("button", { name: /^Routine/ });
    await expect.element(message).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(message);
    await userEvent.click(page.getByRole("button", { name: "Open routine" }));
    expect(host.openPlace).toHaveBeenCalledExactlyOnceWith({
      place: "routines",
      routineId: "morning-check",
    });
    expect(document.body.textContent).not.toContain("Open automation");
  });

  it("asks about a web page in plain words, with the choice that covers every page", async () => {
    using stack = new DisposableStack();
    setupEmbedded(stack, true);
    const onRespondToApproval = vi.fn(async () => undefined);
    const requestId = RuntimeRequestId.make("approval-req-page");
    await using screen = await render(
      <AppAtomRegistryProvider>
        <TimelineRowCtx value={makeTimelineRowContext({ onRespondToApproval })}>
          <TimelinePendingApprovalRow
            approval={{
              requestId,
              requestKind: "command",
              createdAt: "2026-03-17T19:12:25.000Z",
              detail: "https://a.example/study?id=1",
              options: [
                { decision: "accept", label: "Allow once" },
                { decision: "acceptForSession", label: "Always allow web pages" },
                { decision: "decline", label: "Deny" },
              ],
              responseCapability: "live",
            }}
          />
        </TimelineRowCtx>
      </AppAtomRegistryProvider>,
      { router: false },
    );
    await expect.element(screen.getByText("Open this page?")).toBeVisible();
    await expect.element(screen.getByText("https://a.example/study?id=1")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Always allow web pages" }));
    expect(onRespondToApproval).toHaveBeenCalledWith(requestId, "acceptForSession");
  });

  it("calls the engine's own answers by the words of every other request", async () => {
    using stack = new DisposableStack();
    setupEmbedded(stack, true);
    const onRespondToApproval = vi.fn(async () => undefined);
    const requestId = RuntimeRequestId.make("approval-req-once-only");
    await using screen = await render(
      <AppAtomRegistryProvider>
        <TimelineRowCtx value={makeTimelineRowContext({ onRespondToApproval })}>
          <TimelinePendingApprovalRow
            approval={{
              requestId,
              requestKind: "command",
              createdAt: "2026-03-17T19:12:25.000Z",
              detail: 'rm -f "$OUT"/*',
              options: [
                { decision: "decline", label: "Decline" },
                { decision: "accept", label: "Approve" },
              ],
              responseCapability: "live",
            }}
          />
        </TimelineRowCtx>
      </AppAtomRegistryProvider>,
      { router: false },
    );
    const buttons = screen.getByRole("group").getByRole("button");
    await expect.element(buttons.first()).toHaveTextContent("Allow once");
    expect(buttons.elements().map((button) => button.textContent)).toEqual(["Allow once", "Deny"]);
    await userEvent.click(buttons.first());
    expect(onRespondToApproval).toHaveBeenCalledWith(requestId, "accept");
  });

  it("names the app and shows what a standing approval allows", async () => {
    using stack = new DisposableStack();
    setupEmbedded(stack, true);
    const warning = "Untrusted files could re-run this action without asking.";
    await using screen = await render(
      <AppAtomRegistryProvider>
        <TimelineRowCtx value={makeTimelineRowContext()}>
          <TimelinePendingApprovalRow
            approval={{
              requestId: RuntimeRequestId.make("approval-req-app"),
              requestKind: "permission",
              createdAt: "2026-03-17T19:12:25.000Z",
              detail: "create_event",
              appName: "Google Calendar",
              options: [
                { decision: "accept", label: "Allow once" },
                { decision: "acceptForSession", label: "Allow for this thread", warning },
              ],
              responseCapability: "live",
            }}
          />
        </TimelineRowCtx>
      </AppAtomRegistryProvider>,
      { router: false },
    );
    await expect.element(screen.getByText("Use Google Calendar?")).toBeVisible();
    await expect.element(screen.getByText(`Allow for this thread: ${warning}`)).toBeVisible();
  });

  it("asks for a tool of Nabla itself by what the tool does", async () => {
    using stack = new DisposableStack();
    setupEmbedded(stack, true);
    await using screen = await render(
      <AppAtomRegistryProvider>
        <TimelineRowCtx value={makeTimelineRowContext()}>
          <TimelinePendingApprovalRow
            approval={{
              requestId: RuntimeRequestId.make("approval-req-memory"),
              requestKind: "permission",
              createdAt: "2026-03-17T19:12:25.000Z",
              detail: "Save a Nabla memory\ntitle: Commits\nbody: Split refactors.",
              appName: "Nabla",
              responseCapability: "live",
            }}
          />
        </TimelineRowCtx>
      </AppAtomRegistryProvider>,
      { router: false },
    );
    await expect.element(screen.getByText("Save a Nabla memory?")).toBeVisible();
    expect(screen.container.querySelector("[data-approval-detail]")?.textContent).toBe(
      "title: Commits\nbody: Split refactors.",
    );
  });

  it.each([false, true])(
    "inside Nabla %s: plan card, provider status banner, and usage limit recovery banner",
    async (insideNabla) => {
      using stack = new DisposableStack();
      setupEmbedded(stack, insideNabla);
      const environmentId = EnvironmentId.make("env-banners");
      const status: ServerProvider = {
        instanceId: ProviderInstanceId.make("claudeAgent"),
        driver: ProviderDriverKind.make("claudeAgent"),
        displayName: "Claude",
        enabled: true,
        installed: true,
        version: "1.0.0",
        status: "error",
        auth: { status: "unauthenticated" },
        checkedAt: "2026-03-17T19:12:28.000Z",
        models: [],
        skills: [],
        slashCommands: [],
        setup: { canAuthenticate: true, canInstall: false },
      };
      const stoppedAt = new Date(2026, 10, 20, 12, 0);
      const resetAt = new Date(2026, 10, 20, 17, 30);
      using _now = vi.spyOn(Date, "now").mockReturnValue(stoppedAt.getTime());
      const limitBannerItem = usageLimitRecoveryBannerItem({
        runId: RunId.make("run-limit"),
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

      await using screen = await render(
        <AppAtomRegistryProvider>
          <ProposedPlanCard
            planMarkdown={"# Rollout plan\n\n1. Ship timeline updates."}
            environmentId={environmentId}
            cwd={undefined}
            workspaceRoot={undefined}
          />
          <ProviderStatusBanner
            environmentId={environmentId}
            status={status}
            onDismiss={vi.fn()}
            onOpenProviderSetup={vi.fn()}
          />
          <ComposerBannerStack items={[limitBannerItem]} detached />
        </AppAtomRegistryProvider>,
        // Plan card and status banners do not require router navigation in this test.
        { router: false },
      );

      if (insideNabla) {
        const planCard = screen.container.querySelector<HTMLElement>("[data-nabla-plan-card]");
        expect(planCard).not.toBeNull();
        expect(getComputedStyle(planCard!).borderRadius).toBe("10px");

        const providerBanner = screen.container.querySelector<HTMLElement>(
          "[data-nabla-provider-banner]",
        );
        expect(providerBanner).not.toBeNull();
        expect(getComputedStyle(providerBanner!).backdropFilter).toBe("none");
        await expect.element(screen.getByText("Claude Code is signed out")).toBeVisible();
        await expect.element(screen.getByRole("button", { name: "Sign in" })).toBeVisible();

        await expect.element(screen.getByText("Usage limit reached")).toBeVisible();
        await expect.element(screen.getByText("Resets 5:30 PM")).toBeVisible();
        await expect.element(screen.getByRole("button", { name: "Resume at reset" })).toBeVisible();
        expect(screen.container.querySelector("[data-slot='badge']")).toBeNull();
      } else {
        expect(screen.container.querySelector("[data-nabla-plan-card]")).toBeNull();
        expect(screen.container.querySelector("[data-nabla-provider-banner]")).toBeNull();
        expect(screen.container.querySelector("[data-slot='badge']")).not.toBeNull();
        await expect
          .element(screen.getByRole("button", { name: "Open provider setup" }))
          .toBeVisible();
      }
    },
  );

  it.each([false, true])(
    "inside Nabla %s: Antigravity without a sign-in, which it reports as a warning",
    async (insideNabla) => {
      using stack = new DisposableStack();
      setupEmbedded(stack, insideNabla);
      const onOpenProviderSetup = vi.fn();
      await using screen = await render(
        <AppAtomRegistryProvider>
          <ProviderStatusBanner
            environmentId={EnvironmentId.make("env-antigravity")}
            status={{
              instanceId: ProviderInstanceId.make("antigravity"),
              driver: ProviderDriverKind.make("antigravity"),
              enabled: true,
              installed: true,
              version: "1.6.4",
              status: "warning",
              auth: { status: "unauthenticated" },
              message: "Antigravity needs a Google sign-in.",
              checkedAt: "2026-03-17T19:12:28.000Z",
              models: [],
              skills: [],
              slashCommands: [],
              setup: { canAuthenticate: true, canInstall: false },
            }}
            onDismiss={vi.fn()}
            onOpenProviderSetup={onOpenProviderSetup}
          />
        </AppAtomRegistryProvider>,
        { router: false },
      );

      if (insideNabla) {
        await expect.element(screen.getByText("Antigravity is signed out")).toBeVisible();
        await userEvent.click(screen.getByRole("button", { name: "Sign in", exact: true }));
        expect(onOpenProviderSetup).toHaveBeenCalledWith("antigravity");
        expect(screen.container.querySelector(".lucide-triangle-alert")).toBeNull();
      } else {
        await expect.element(screen.getByText("Antigravity provider status")).toBeVisible();
      }
    },
  );

  it("a version that is not supported leads to Agent Hub, where it is updated", async () => {
    using stack = new DisposableStack();
    setupEmbedded(stack, true);
    const onOpenProviderSetup = vi.fn();
    await using screen = await render(
      <AppAtomRegistryProvider>
        <ProviderStatusBanner
          environmentId={EnvironmentId.make("env-old-claude")}
          status={{
            instanceId: ProviderInstanceId.make("claudeAgent"),
            driver: ProviderDriverKind.make("claudeAgent"),
            enabled: true,
            installed: true,
            version: "1.0.30",
            status: "ready",
            auth: { status: "authenticated" },
            checkedAt: "2026-03-17T19:12:28.000Z",
            models: [],
            skills: [],
            slashCommands: [],
            compatibilityAdvisory: {
              status: "unsupported",
              message: "This provider version is outside the supported range.",
              recommendedVersion: null,
              recommendedRange: ">=2.1.301",
            },
          }}
          onDismiss={vi.fn()}
          onOpenProviderSetup={onOpenProviderSetup}
        />
      </AppAtomRegistryProvider>,
      { router: false },
    );

    await expect.element(screen.getByText("Claude Code 1.0.30 is not supported")).toBeVisible();
    await expect.element(screen.getByText("Update it to 2.1.301 or later.")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Update" }));
    expect(onOpenProviderSetup).toHaveBeenCalledWith("claudeAgent");
  });

  it("names the failed account before the time for both refusals and limits", async () => {
    using stack = new DisposableStack();
    setupEmbedded(stack, true);
    const second = ProviderInstanceId.make("hub-claude-2");
    const name = "Claude Code (Regional Planning and International Research Collaboration)";
    const refusal =
      "This account cannot use the selected model. Ask your organization to check your plan.";
    const history = threadWithHistory("Accounts", 3, {
      instanceId: CLAUDE,
      model: "claude-opus-4-6",
    });
    const failures = [
      { class: "usage_limit", message: "Limit reached.", code: "api_error_429" },
      {
        class: "provider_error",
        message: refusal,
        code: "api_error_403",
        accountInstanceId: second,
      },
      { class: "provider_error", message: "Sign in and try again.", code: "api_error_401" },
    ] as const;
    const thread: FakeThread = {
      ...history,
      runs: history.runs.map((run, index) => ({
        ...run,
        status: "failed",
        ...(index === 1
          ? {
              providerInstanceId: LONG_TURN,
              modelSelection: { ...run.modelSelection, instanceId: LONG_TURN },
            }
          : {}),
      })),
      items: history.items.map((item, index) =>
        item.type !== "assistant_message"
          ? item
          : {
              ...item,
              type: "error",
              status: "failed",
              providerTurnId: ProviderTurnId.make(`failed-${index}`),
              failure: { ...failures[Math.floor(index / 2)]!, retryable: false },
            },
      ),
    };
    stack.use(
      installFakeEnvironment([thread], {
        providers: [
          { ...CLAUDE_PROVIDER, auth: { status: "unauthenticated" } },
          { ...CLAUDE_PROVIDER, instanceId: second, displayName: name },
          LONG_TURN_PROVIDER,
        ],
      }),
    );
    appAtomRegistry.refresh(
      serverEnvironment.configProjection({ environmentId: ENVIRONMENT_ID, input: {} }),
    );
    await page.viewport(1280, 900);
    const router = getRouter(
      createMemoryHistory({ initialEntries: [`/${ENVIRONMENT_ID}/${thread.id}`] }),
    );
    await router.load();
    await using _app = await render(<AppRoot router={router} />, { router: false });
    const refused = page.getByRole("group", { name: refusal });
    await expect.element(refused).toBeVisible();
    await expect.element(refused.getByText(name)).toBeVisible();
    await expect.element(refused.getByRole("button", { name: "Sign in" })).not.toBeInTheDocument();
    const limit = page.getByRole("group", { name: "Usage limit reached." });
    await expect.element(limit.getByText("Claude Code (Account 1)")).toBeVisible();
    const expired = page.getByRole("group", { name: "Sign in and try again." });
    await expect.element(expired.getByRole("button", { name: "Sign in" })).toBeVisible();
    for (const width of [1280, 375]) {
      await page.viewport(width, 900);
      await expect.element(refused.getByText(name)).toBeVisible();
      await document.fonts.ready;
      for (const row of [limit, refused, expired]) {
        const element = row.element();
        const account = element.querySelector("[data-nabla-failure-account]")!;
        const time = account.nextElementSibling!;
        const reason = element.querySelector("[data-nabla-work-what]")!;
        const bounds = element.getBoundingClientRect();
        for (const part of [reason, account, time]) {
          const rect = part.getBoundingClientRect();
          expect(rect.left).toBeGreaterThanOrEqual(bounds.left);
          expect(rect.right).toBeLessThanOrEqual(bounds.right);
          expect(part.scrollWidth).toBeLessThanOrEqual(part.clientWidth);
        }
        const label = account.getBoundingClientRect();
        const text = reason.getBoundingClientRect();
        expect(label.right).toBeLessThanOrEqual(time.getBoundingClientRect().left);
        expect(text.right <= label.left || text.bottom <= label.top).toBe(true);
      }
    }
  });

  it("a failed turn's message shows once, and a notice leads back to it from off screen", async () => {
    using stack = new DisposableStack();
    setupEmbedded(stack, true);
    const history = threadWithHistory("failed-turn", 40);
    const run = history.runs.at(-1)!;
    const message = "The model provider stopped the response.\nstderr: overloaded\nexit code: 1";
    const thread: FakeThread = {
      ...history,
      runs: [...history.runs.slice(0, -1), { ...run, status: "failed" }],
      // The turn failed before it wrote anything, so its error is the timeline's last row.
      items: [
        ...history.items.slice(0, -1),
        {
          ...assistantItem(history.id, run.id, "failed-turn-error", history.items.length, ""),
          type: "error",
          status: "failed",
          providerTurnId: ProviderTurnId.make("failed-turn"),
          failure: { class: "provider_error", message, code: null, retryable: false },
        },
      ],
    };
    stack.use(installFakeEnvironment([thread], { threadFind: true }));
    appAtomRegistry.refresh(
      serverEnvironment.configProjection({ environmentId: ENVIRONMENT_ID, input: {} }),
    );
    await page.viewport(1400, 900);
    const router = getRouter(
      createMemoryHistory({ initialEntries: [`/${ENVIRONMENT_ID}/${thread.id}`] }),
    );
    await router.load();
    // AppRoot brings its own router.
    await using _app = await render(<AppRoot router={router} />, { router: false });
    const row = page.getByRole("group", { name: "The model provider stopped the response." });
    const notice = page.getByRole("group", { name: "Response failed" });
    await expect.element(row).toBeInViewport();
    await expect.element(notice).not.toBeInTheDocument();

    await userEvent.wheel(row, { delta: { y: -20_000 } });
    await expect.element(notice).toBeVisible();
    await userEvent.keyboard("{ControlOrMeta>}f{/ControlOrMeta}");
    const findBar = page.getByRole("search", { name: "Find in thread" });
    await expect.element(findBar).toBeVisible();
    await vi.waitFor(() =>
      expect(notice.element().getBoundingClientRect().top).toBeGreaterThanOrEqual(
        findBar.element().getBoundingClientRect().bottom,
      ),
    );

    await userEvent.click(notice.getByRole("button", { name: "Show" }));
    await expect.element(row).toBeInViewport();
    await expect.element(notice).not.toBeInTheDocument();
    await expect.element(row).toHaveFocus();
    const fullError = page.getByText(/stderr: overloaded/);
    await expect.element(fullError).not.toBeInTheDocument();
    await userEvent.keyboard("{Tab}{Enter}");
    await expect.element(fullError).toBeInViewport();

    const reply = "A reply that the provider had already written.\n\n".repeat(60);
    await emitThreadEvent(thread.id, {
      type: "turn-item.updated",
      payload: assistantItem(thread.id, run.id, "late-reply", history.items.length + 1, reply),
    });
    const belowFindBar =
      row.element().getBoundingClientRect().bottom -
      findBar.element().getBoundingClientRect().bottom;
    await userEvent.wheel(row, { delta: { y: belowFindBar + 16 } });
    await expect.element(notice).toBeVisible();
    await expect.element(row).toBeInViewport();

    await userEvent.click(notice.getByRole("button", { name: "Dismiss" }));
    await expect.element(notice).not.toBeInTheDocument();
  });

  it("waits for the answer about a project's own programs, and leads back to it", async () => {
    using stack = new DisposableStack();
    setupEmbedded(stack, true);
    const folder = "/workspace/render";
    const found = (state: string, trust: boolean | null) => ({
      folder,
      agents: { codex: state },
      things: [
        {
          key: "server-1",
          kind: "server",
          file: ".codex/config.toml",
          name: "notes",
          what: "npx notes-mcp",
          known: true,
          agents: ["codex"],
          trust,
        },
      ],
    });
    const folderTrust = makeTestFolderTrust(found("ask", null));
    folderTrust.answer.mockImplementation(async (_folder, _keys, trust) =>
      folderTrust.say(found(trust ? "trusted" : "without", trust)),
    );
    setNablaHost(makeTestNablaHost({ folderTrust }));
    const history = threadWithHistory("own-programs", 2);
    const run = history.runs.at(-1)!;
    const message =
      "This agent can't leave out this project's programs. Trust the project or pick another agent.";
    const thread: FakeThread = {
      ...history,
      runs: [...history.runs.slice(0, -1), { ...run, status: "failed" }],
      items: [
        ...history.items.slice(0, -1),
        {
          ...assistantItem(history.id, run.id, "own-programs-error", history.items.length, ""),
          type: "error",
          status: "failed",
          providerTurnId: ProviderTurnId.make("own-programs"),
          failure: { class: "provider_error", message, code: null, retryable: false },
        },
      ],
    };
    stack.use(
      installFakeEnvironment([thread], {
        acceptCommands: true,
        providers: [{ ...CODEX_PROVIDER, folderAgent: "codex" }],
      }),
    );
    // The app keeps the providers of the test before until it is told to read them again.
    appAtomRegistry.refresh(
      serverEnvironment.configProjection({ environmentId: ENVIRONMENT_ID, input: {} }),
    );
    const refreshed: Array<unknown> = [];
    stack.use(
      answerRpc(WS_METHODS.serverRefreshProviders, (input: { readonly fresh?: boolean }) => {
        if (input.fresh) refreshed.push(input);
        return Effect.succeed({ providers: [] });
      }),
    );
    await page.viewport(1400, 900);
    const router = getRouter(
      createMemoryHistory({ initialEntries: [`/${ENVIRONMENT_ID}/${thread.id}`] }),
    );
    await router.load();
    // AppRoot brings its own router.
    await using _app = await render(<AppRoot router={router} />, { router: false });
    const card = page.getByRole("group", { name: "This project starts programs by itself" });
    const sent = () =>
      dispatchedCommands().filter((command) => command.type === "message.dispatch").length;

    await expect.element(card).toBeVisible();
    expect(folderTrust.follow).toHaveBeenCalledWith(folder);
    await userEvent.click(page.getByTestId("composer-editor"));
    await userEvent.keyboard("Read the notes{Enter}");
    await expect
      .element(page.getByRole("button", { name: "Answer the question above first" }))
      .toBeVisible();
    // Nothing to look up in the menu yet: the question itself is open.
    await userEvent.click(page.getByRole("button", { name: "Permissions: Full access" }));
    await expect.element(page.getByRole("menuitemradio", { name: "Full access" })).toBeVisible();
    const row = page.getByRole("menuitem", { name: /^This project's programs/ });
    await expect.element(row).not.toBeInTheDocument();
    await userEvent.keyboard("{Escape}");
    expect(sent()).toBe(0);

    await userEvent.click(card.getByRole("button", { name: "Use without them" }));
    await expect.element(card).not.toBeInTheDocument();
    expect(folderTrust.answer.mock.calls).toEqual([[folder, ["server-1"], false]]);
    // The commands and skills of the composer are read again for this folder.
    await vi.waitFor(() =>
      expect(refreshed).toEqual([
        expect.objectContaining({ instanceId: "codex", cwd: folder, fresh: true }),
      ]),
    );
    await userEvent.click(page.getByRole("button", { name: "Submit message" }));
    await vi.waitFor(() => expect(sent()).toBe(1));

    await userEvent.click(page.getByRole("button", { name: "Permissions: Full access" }));
    await expect.element(row.getByText("Left out")).toBeVisible();
    await userEvent.click(row);
    await expect.element(card.getByRole("button", { name: "Trust and use" })).toBeVisible();
    await userEvent.click(card.getByRole("button", { name: "Close" }));
    await expect.element(card).not.toBeInTheDocument();

    // The turn that would not start without them says so, and opens the question beside it.
    await userEvent.click(page.getByRole("button", { name: "Review this project's programs" }));
    await userEvent.click(card.getByRole("button", { name: "Trust and use" }));
    await expect.element(card).not.toBeInTheDocument();
    expect(folderTrust.answer).toHaveBeenLastCalledWith(folder, ["server-1"], true);

    // Something was added while an agent works: it can still be told more, and its end is looked at.
    const live = runningRun(thread.id, "own-programs-live", 3, "own-programs-user-2");
    await emitThreadEvent(thread.id, { type: "run.created", payload: live });
    folderTrust.say(found("ask", null));
    await expect.element(card).toBeVisible();
    await userEvent.click(page.getByTestId("composer-editor"));
    await userEvent.keyboard("And the index");
    await expect.element(page.getByRole("button", { name: "Steer message" })).toBeEnabled();
    expect(folderTrust.refresh).not.toHaveBeenCalled();
    await emitThreadEvent(thread.id, {
      type: "run.updated",
      payload: { ...live, status: "completed", completedAt: live.startedAt },
    });
    await vi.waitFor(() => expect(folderTrust.refresh).toHaveBeenCalledTimes(1));
    await expect
      .element(page.getByRole("button", { name: "Answer the question above first" }))
      .toBeVisible();
  });

  it("keeps the turn author model unclipped and reveals a truncated agent name on hover", async () => {
    using stack = new DisposableStack();
    setupEmbedded(stack, true);
    const selection = { instanceId: LONG_TURN, model: "claude-opus-4-6" };
    const thread = threadWithHistory("long-turn-author", 1, selection);
    stack.use(
      installFakeEnvironment([thread], {
        providers: [CLAUDE_PROVIDER, LONG_TURN_PROVIDER],
        settings: {
          providerInstances: {
            [LONG_TURN]: { driver: "claudeAgent", displayName: LONG_TURN_NAME, enabled: true },
          },
        },
        nablaAgents: AGENTS,
      }),
    );
    stack.use(
      answerRpc(WS_METHODS.nablaSubscribeAgents, () =>
        Stream.concat(Stream.make(AGENTS), Stream.never),
      ),
    );

    await page.viewport(900, 600);
    const router = getRouter(
      createMemoryHistory({ initialEntries: [`/${ENVIRONMENT_ID}/${thread.id}`] }),
    );
    await router.load();
    await using _app = await render(<AppRoot router={router} />, { router: false });

    await expect.element(page.getByText("Answer 0 for long-turn-author.")).toBeVisible();
    const header = document.querySelector<HTMLElement>("[data-nabla-turn-header]")!;
    expect(header).not.toBeNull();
    const heading = header.querySelector<HTMLElement>("h3")!;
    expect(heading).not.toBeNull();
    await vi.waitFor(() => expect(heading.textContent).toBe(LONG_TURN_NAME));
    expect(heading.scrollWidth).toBeGreaterThan(heading.clientWidth);
    const modelBadge = [...header.querySelectorAll<HTMLElement>("span")].find((el) =>
      el.textContent?.includes("Opus 4.6"),
    )!;
    expect(modelBadge).not.toBeNull();
    expect(modelBadge.scrollWidth).toBeLessThanOrEqual(modelBadge.clientWidth);

    await userEvent.hover(heading);
    await vi.waitFor(() => {
      expect(document.querySelector('[data-slot="tooltip-popup"]')?.textContent).toContain(
        LONG_TURN_NAME,
      );
    });
  });

  it("wraps long thread titles and agent names inside ThreadHoverCard without clipping", async () => {
    const longTitle = "Proposed Release Verification Plan Card For Harbor Operations";
    const longAgentName =
      "Cross Regional Logistics Compliance Audit And Quality Assurance Reviewer";
    await using screen = await render(
      <ThreadHoverCard title={longTitle}>
        <div className="flex min-w-0 items-start gap-2">
          <AgentModelLine
            agent={{
              agentId: "long-hover",
              name: longAgentName,
              driverKind: ProviderDriverKind.make("claudeAgent"),
            }}
            model="Opus 5.6"
          />
        </div>
      </ThreadHoverCard>,
      // Pure hover card layout test needs no router.
      { router: false },
    );
    const titleEl = screen.getByText(longTitle).element() as HTMLElement;
    expect(titleEl.scrollWidth).toBeLessThanOrEqual(titleEl.clientWidth + 1);
    const agentEl = screen.getByText(longAgentName, { exact: false }).element() as HTMLElement;
    expect(agentEl.scrollWidth).toBeLessThanOrEqual(agentEl.clientWidth + 1);
  });
});
