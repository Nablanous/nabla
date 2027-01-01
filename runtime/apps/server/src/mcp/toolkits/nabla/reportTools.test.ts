import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import {
  EnvironmentId,
  MessageId,
  NablaInstanceId,
  type NablaReportRequest,
  ProviderDriverKind,
  RunId,
  ThreadId,
  TurnItemId,
} from "@nabla-engine/contracts";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import * as Context from "effect/Context";
import * as DateTime from "effect/DateTime";
import * as Deferred from "effect/Deferred";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Logger from "effect/Logger";
import * as Path from "effect/Path";
import * as Stream from "effect/Stream";
import * as TestClock from "effect/testing/TestClock";

import * as ServerConfig from "../../../config.ts";
import * as NablaAgentDirectory from "../../../nabla/NablaAgentDirectory.ts";
import * as NablaConfig from "../../../nabla/NablaConfig.ts";
import * as NablaControlPlane from "../../../nabla/NablaControlPlane.ts";
import * as NablaOrgDirectory from "../../../nabla/NablaOrgDirectory.ts";
import * as NablaToolFiles from "../../../nabla/NablaToolFiles.ts";
import * as NablaReports from "../../../nabla/reports/NablaReports.ts";
import * as ThreadManagement from "../../../orchestration-v2/ThreadManagementService.ts";
import * as ProjectService from "../../../project/ProjectService.ts";
import * as RepositoryIdentityResolver from "../../../project/RepositoryIdentityResolver.ts";
import * as ProviderRegistry from "../../../provider/ProviderRegistry.ts";
import * as McpInvocationContext from "../../McpInvocationContext.ts";
import * as McpToolAccess from "../../McpToolAccess.ts";
import { liveThreadShell } from "../../McpToolAccess.testkit.ts";
import * as McpToolExposure from "../../McpToolExposure.ts";
import * as NablaHandlers from "./handlers.ts";
import { NablaToolkit } from "./tools.ts";

const problem = {
  kind: "bug",
  area: "chat",
  severity: "slows",
  title: "The tab froze",
  happened: "Clicking did nothing.",
} as const;
const tool = "nabla_report_problem";
const thread = liveThreadShell(ThreadId.make("chat-one"), {
  interactionMode: "plan",
  runtimeMode: "approval-required",
});

const setup = Effect.fn("reportTools.test.setup")(function* (poll: boolean = false) {
  const reads: ThreadId[] = [];
  const sent: NablaReportRequest[] = [];
  const patches: Array<{ readonly id: string; readonly body: unknown }> = [];
  const server: {
    settings: "ask" | "auto" | "off" | "lost" | "missing";
    review?: boolean | undefined;
    status: "waiting" | "sent" | "queued" | "not_sent" | "fail" | "off" | "full";
    timeline?: "empty" | "lost";
    said: string;
    threadState: {
      interactionMode: "plan" | "default";
      runtimeMode: "approval-required" | "auto-accept-edits" | "auto" | "full-access";
      missing?: boolean;
      linkOrigin?: {
        readonly sessionId: string;
        readonly label: string;
        readonly access: "approval-required" | "full-access";
      };
    };
    driver: string;
    /** Each fork's id, and the chat it came from. */
    readonly forks: Map<string, ThreadId>;
    readGate?: Deferred.Deferred<void>;
    readStarted?: Deferred.Deferred<void>;
    serviceError?: { readonly status: number; readonly code: string; readonly message: string };
  } = {
    settings: "ask",
    review: undefined,
    status: "waiting",
    said: "River Atlas froze on FrostDesk with Snow Fox",
    threadState: {
      interactionMode: thread.interactionMode,
      runtimeMode: thread.runtimeMode,
    },
    driver: "codex",
    forks: new Map(),
  };
  const reportId = "rep_" + "0".repeat(26);
  const receipt = "a".repeat(32);
  const sampleTriage = {
    area: "chat" as const,
    severity: "slows" as const,
    summary: "Tab stops responding",
    steps: ["Open chat"],
    same_as: null,
    suspicious: false,
  };
  const sampleReview = {
    verdict: "accept" as const,
    why: "reproduced",
    by: "agent" as const,
    at: "2026-12-30T00:00:00Z",
    version: "0.7.12",
    note: "Confirmed",
  };
  const failService = (operation: "reportsQueue" | "reportRead" | "reportUpdate") =>
    server.serviceError
      ? Effect.fail(
          new NablaControlPlane.NablaControlPlaneHttpError({
            operation,
            status: server.serviceError.status,
            code: server.serviceError.code,
            message: server.serviceError.message,
          }),
        )
      : undefined;
  const fake = Layer.mergeAll(
    Layer.succeed(NablaConfig.NablaConfig, {
      configured: poll,
      controlPlaneUrl: undefined,
      connectionId: "fake",
      connectionKeyFile: undefined,
      agentPollInterval: Duration.seconds(10),
      embedSecretFile: undefined,
      frameAncestors: [],
      engineInstance: undefined,
    }),
    Layer.mock(NablaControlPlane.NablaControlPlane)({
      reportSettings: () => {
        if (server.settings === "lost")
          return Effect.fail(
            new NablaControlPlane.NablaControlPlaneUnreachableError({
              operation: "reportSettings",
              reason: "transport",
            }),
          );
        if (server.settings === "missing")
          return Effect.fail(
            new NablaControlPlane.NablaControlPlaneHttpError({
              operation: "reportSettings",
              status: 404,
              code: "http_error",
              message: "Missing",
            }),
          );
        return Effect.succeed({
          reports: server.settings,
          ...(server.review === undefined ? {} : { review: server.review }),
        });
      },
      reportsQueue: () =>
        Effect.suspend(() => {
          const failure = failService("reportsQueue");
          if (failure) return failure;
          return Effect.succeed({
            review: [
              {
                id: reportId,
                receipt,
                version: "0.7.11",
                accounts: 3,
                received_at: "2026-12-30T00:00:00Z",
              },
            ],
            accepted: [],
            planned: [{ id: reportId, receipt, issue: 1743 }],
          });
        }),
      reportRead: (id) =>
        Effect.gen(function* () {
          if (server.readStarted) yield* Deferred.succeed(server.readStarted, undefined);
          if (server.readGate) yield* Deferred.await(server.readGate);
          const failure = failService("reportRead");
          if (failure) return yield* failure;
          return {
            id,
            receipt,
            received_at: "2026-12-30T00:00:00Z",
            state: "new" as const,
            kind: "bug" as const,
            by: "agent" as const,
            os: "windows" as const,
            area: "chat" as const,
            severity: "slows" as const,
            version: "0.7.11",
            fixed_in: null,
            issue: null,
            computers: 1,
            accounts: 3,
            triage: sampleTriage,
            review: null,
          };
        }),
      reportUpdate: ({ id, body }) =>
        Effect.suspend(() => {
          const failure = failService("reportUpdate");
          if (failure) return failure;
          patches.push({ id, body });
          return Effect.succeed({
            id,
            receipt,
            state: "state" in body && body.state !== undefined ? body.state : ("new" as const),
            issue: "issue" in body ? (body.issue ?? null) : null,
            fixed_in: "fixed_in" in body ? (body.fixed_in ?? null) : null,
            review: "review" in body ? sampleReview : null,
          });
        }),
      reportProblem: (body) =>
        Effect.suspend(() => {
          const refused = { fail: 503, off: 409, full: 429 };
          if (server.status === "fail" || server.status === "off" || server.status === "full")
            return Effect.fail(
              new NablaControlPlane.NablaControlPlaneHttpError({
                operation: "reportProblem",
                status: refused[server.status],
                code: server.status,
                message: body.excerpt ?? "Unavailable",
              }),
            );
          sent.push(body);
          return Effect.succeed({ id: "rep_" + sent.length, status: server.status });
        }),
    }),
    Layer.mock(ProjectService.ProjectService)({
      getById: (id) =>
        Effect.succeedSome({
          id,
          title: "River Atlas",
          workspaceRoot: "C:\\vault\\glass-tree",
          defaultModelSelection: null,
          scripts: [],
          createdAt: "2026-11-02T00:00:00.000Z",
          updatedAt: "2026-11-02T00:00:00.000Z",
          deletedAt: null,
        }),
    }),
    Layer.mock(RepositoryIdentityResolver.RepositoryIdentityResolver)({
      resolve: () =>
        Effect.succeed({
          owner: "StarCrew",
          name: "willow-book",
          canonicalKey: "example.invalid/StarCrew/willow-book",
          locator: {
            source: "git-remote",
            remoteName: "origin",
            remoteUrl: "example.invalid:StarCrew/willow-book.git",
          },
        }),
    }),
    Layer.mock(ProviderRegistry.ProviderRegistry)({
      getProviders: Effect.sync(() => [
        {
          instanceId: thread.providerInstanceId,
          driver: ProviderDriverKind.make(server.driver),
          enabled: true,
          installed: true,
          version: null,
          status: "ready",
          auth: { status: "unknown" },
          checkedAt: "2026-11-02T00:00:00.000Z",
          models: [],
          slashCommands: [],
          skills: [],
        },
      ]),
    }),
    Layer.mock(NablaAgentDirectory.NablaAgentDirectory)({
      snapshot: Effect.succeed({
        revision: "1",
        installed: [
          { name: "Meadow Finch", agentId: "finch", instanceId: null, driver: null, refusal: null },
        ],
        agents: [
          {
            agentId: "snow_fox",
            instanceId: NablaInstanceId.make("nabla-snow_fox"),
            name: "Snow Fox",
            description: "",
            accentColor: null,
            baseDriver: "codex",
            homePath: null,
            model: "demo",
            allowedModels: [],
            effort: null,
            runtimeModeCeiling: null,
            delegatable: false,
            enabled: true,
            builtIn: false,
            revision: 1,
            refusal: null,
          },
        ],
      }),
    }),
    Layer.mock(ThreadManagement.ThreadManagementService)({
      getTimelinePage: (id, options) => {
        reads.push(id);
        if (server.timeline === "lost") return Effect.die("private timeline failure");
        const itemId = TurnItemId.make("recent");
        const items =
          server.timeline === "empty"
            ? []
            : [
                {
                  sourceThreadId: id,
                  sourceItemId: itemId,
                  position: 0,
                  visibility: "local" as const,
                  item: {
                    id: itemId,
                    threadId: id,
                    runId: thread.activeRunId,
                    nodeId: null,
                    providerThreadId: null,
                    providerTurnId: null,
                    nativeItemRef: null,
                    parentItemId: null,
                    ordinal: 0,
                    status: "completed" as const,
                    title: null,
                    startedAt: null,
                    completedAt: null,
                    updatedAt: DateTime.makeUnsafe("2026-11-02T00:00:00.000Z"),
                    messageId: MessageId.make("recent"),
                    type: "user_message" as const,
                    createdBy: "user" as const,
                    creationSource: "web" as const,
                    inputIntent: "turn_start" as const,
                    attachments: [],
                    text: server.said,
                  },
                },
              ];
        return Effect.succeed({
          items:
            options.view === "messages" &&
            options.beforePosition === Infinity &&
            options.limit <= 32
              ? items
              : [],
          totalItems: items.length,
          hasEarlier: false,
          hasMore: false,
        });
      },
      getThreadShell: (id) =>
        Effect.sync(() => {
          if (server.threadState.missing) return null;
          const source = server.forks.get(id);
          return {
            ...thread,
            id,
            interactionMode: server.threadState.interactionMode,
            runtimeMode: server.threadState.runtimeMode,
            ...(server.threadState.linkOrigin ? { linkOrigin: server.threadState.linkOrigin } : {}),
            ...(source
              ? {
                  lineage: {
                    ...thread.lineage,
                    parentThreadId: source,
                    relationshipToParent: "fork" as const,
                  },
                }
              : {}),
          };
        }),
    }),
    Layer.mock(NablaToolFiles.NablaToolFiles)({}),
    NablaOrgDirectory.layerStatic(),
  );
  const state = yield* Layer.build(
    ServerConfig.layerTest(process.cwd(), { prefix: "nabla-engine-report-readers-" }).pipe(
      Layer.provideMerge(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)),
    ),
  );
  // Built again over the same state folder, it is the service after an engine restart.
  const start = Layer.build(NablaReports.layer).pipe(
    Effect.map((ctx) => Context.get(ctx, NablaReports.NablaReports)),
    Effect.provide(fake),
    Effect.provide(state),
    Effect.provideService(HostProcess.Username, "민하"),
    Effect.provideService(HostProcess.HomeDirectory, "C:\\Users\\Mira"),
    Effect.provideService(HostProcess.Hostname, "FrostDesk"),
    Effect.provideService(HostProcess.Environment, {}),
  );
  const reports = yield* start;
  const layer = McpToolAccess.HandlersLayer.layer(NablaHandlers.layer).pipe(
    Layer.provideMerge(fake),
  );
  const scope = {
    environmentId: EnvironmentId.make("env-one"),
    requestNamespace: "chat",
    issuedAt: 0,
    capabilities: new Set(["nabla"] as const),
    client: undefined,
    thread: {
      threadId: thread.id,
      providerSessionId: "session",
      providerInstanceId: thread.providerInstanceId,
      nablaMemoryReadOnly: true,
    },
    reports,
  };
  const exposure = McpToolExposure.make(
    () => [],
    () => Effect.void,
    true,
  );
  const listed = Effect.sync(() =>
    exposure.isListed("session", tool, scope.capabilities, true),
  ).pipe(Effect.provideService(McpInvocationContext.McpInvocationContext, scope));
  const callTool = <Name extends keyof typeof NablaToolkit.tools>(
    name: Name,
    args: unknown,
    overrideScope?: McpInvocationContext.McpInvocationScope,
  ) =>
    Effect.gen(function* () {
      const toolkit = yield* NablaToolkit;
      const parts = yield* toolkit
        .handle(name, args as never)
        .pipe(Stream.unwrap, Stream.runCollect);
      return parts.at(-1)?.result;
    }).pipe(
      Effect.provideService(McpInvocationContext.McpInvocationContext, overrideScope ?? scope),
      Effect.provide(layer),
    );
  const call = callTool(tool, {
    ...problem,
    title: "민하가 opened River Atlas",
    happened: "FrostDesk and Snow Fox saw glass-tree",
    expected: "Mira at example.invalid:StarCrew/willow-book.git with Meadow Finch",
    steps: ["C:\\vault\\내부 자료\\notes.md", "StarCrew willow-book", "src/plan/비밀.ts"],
    workaround: "demo@example.invalid https://example.invalid/people/민하",
    tool: "mcp__nabla-engine__nabla_inbox_submit",
    code: "bad_limit",
  });
  return {
    reports,
    start,
    state,
    sent,
    patches,
    server,
    listed,
    exposure,
    scope,
    call,
    callTool,
    reads,
    reportId,
    receipt,
  };
});

it.effect(
  "scrubs the entire request from a read-only Plan tool call and returns only the receipt and clean title",
  () =>
    Effect.gen(function* () {
      const { reports, sent, call } = yield* setup();
      yield* reports.sync;
      const logged: unknown[] = [];
      const logger = Logger.make(({ message, cause }) => {
        logged.push(message, cause);
      });
      expect(yield* call.pipe(Effect.withLogger(logger))).toEqual({
        report: { id: "rep_1", status: "waiting", title: "<user>가 opened <project>" },
        next: "The person decides on the card. Continue your work without waiting.",
      });
      expect(sent).toEqual([
        {
          ...problem,
          by: "agent",
          excerpt: "User: <project> froze on <computer> with <agent>",
          thread_id: thread.id,
          agent: { provider: "codex", model: "gpt-5" },
          title: "<user>가 opened <project>",
          happened: "<computer> and <agent> saw <project>",
          expected: "<user> at <url> with <agent>",
          steps: ["<path>", "<project> <project>", "<path>"],
          workaround: "<email> <url>",
          tool: "nabla_inbox_submit",
          code: "bad_limit",
        },
      ]);
      expect(JSON.stringify(logged)).not.toContain("froze on");
      expect(JSON.stringify(sent)).not.toMatch(
        /민하|Mira|FrostDesk|River Atlas|glass-tree|Snow Fox|Meadow Finch|StarCrew|willow-book|vault|내부|notes|비밀|example\.invalid|[\\/@]/iu,
      );
    }),
);

it.effect("removes a secret from the fields and the recent messages when either labels it", () =>
  Effect.gen(function* () {
    const { reports, sent, server } = yield* setup();
    yield* reports.sync;
    const [first, second] = ["maple-river-42", "stone-lake-17"];
    server.said = `My password is ${first} and I typed ${second}`;
    const { report } = yield* reports.submit(thread, {
      ...problem,
      title: `Sign-in with ${first} fails`,
      happened: `The password ${second} is refused.`,
    });
    expect(report.title).toBe("Sign-in with <secret> fails");
    expect(sent[0]).toMatchObject({
      title: "Sign-in with <secret> fails",
      happened: "The password <secret> is refused.",
      excerpt: "User: My password is <secret> and I typed <secret>",
    });
  }),
);

it.effect("still reports when recent messages are absent or fail to load", () =>
  Effect.gen(function* () {
    const { reports, sent, server, reads } = yield* setup();
    yield* reports.sync;
    for (const timeline of ["empty", "lost"] as const) {
      server.timeline = timeline;
      const result = yield* reports.submit(thread, { ...problem, code: timeline });
      expect(result.report.status).toBe("waiting");
      expect(sent.at(-1)).not.toHaveProperty("excerpt");
    }
    expect(reads).toEqual([thread.id, thread.id]);
  }),
);

it.effect("refreshes visibility once a minute using the scoped control-plane poll", () =>
  Effect.gen(function* () {
    const { listed, server } = yield* setup(true);
    yield* TestClock.adjust("1 second");
    expect(yield* listed).toBe(true);
    server.settings = "off";
    yield* TestClock.adjust("58 seconds");
    expect(yield* listed).toBe(true);
    yield* TestClock.adjust("1 second");
    expect(yield* listed).toBe(false);
    server.settings = "ask";
    yield* TestClock.adjust("1 minute");
    expect(yield* listed).toBe(true);
  }),
);

it.effect(
  "hides reports until known, on off or 404 and after five minutes without a successful read",
  () =>
    Effect.gen(function* () {
      const { reports, listed, server } = yield* setup();
      expect(yield* listed).toBe(false);
      for (const setting of ["lost", "off", "ask", "missing", "auto", "off", "ask"] as const) {
        server.settings = setting;
        yield* reports.sync;
        expect(yield* listed).toBe(setting === "ask" || setting === "auto");
      }
      server.settings = "lost";
      yield* TestClock.adjust("1 minute");
      yield* reports.sync;
      expect(yield* listed).toBe(true);
      yield* TestClock.adjust("4 minutes");
      expect(yield* listed).toBe(false);
    }),
);

it.effect("does not remember failures and immediately hides the tool on a 409 during a call", () =>
  Effect.gen(function* () {
    const { reports, server, sent, call, listed } = yield* setup();
    yield* reports.sync;
    server.status = "off";
    expect(yield* call).toMatchObject({ message: "Problem reporting is off." });
    expect(yield* listed).toBe(false);
    yield* reports.sync;
    server.status = "fail";
    const failure = yield* call;
    expect(failure).toMatchObject({ code: "nabla_unavailable" });
    expect(JSON.stringify(failure)).not.toContain("froze on");
    server.status = "full";
    expect(yield* call).toMatchObject({
      message:
        "Too many reports are waiting for the person. Do not report again; continue your work.",
    });
    expect(yield* listed).toBe(true);
    server.status = "queued";
    expect(yield* call).toMatchObject({
      next: "Nabla will send this report. Continue your work without waiting.",
    });
    expect(sent).toHaveLength(1);
  }),
);

it.effect(
  "coalesces concurrent and repeated reports per thread, including the clean title fallback",
  () =>
    Effect.gen(function* () {
      const { reports, server, sent, call, reads } = yield* setup();
      yield* reports.sync;
      server.status = "sent";
      const results = yield* Effect.all([call, call], { concurrency: "unbounded" });
      expect(results).toContainEqual(
        expect.objectContaining({
          next: "Already reported in this chat. Nabla sent this report. Continue your work without waiting.",
        }),
      );
      const duplicate = yield* reports.submit(thread, {
        ...problem,
        tool: "nabla_inbox_submit",
        code: "bad_limit",
      });
      expect(duplicate.report.id).toBe("rep_1");
      expect(reads).toEqual([thread.id]);
      expect(sent).toHaveLength(1);
      yield* reports.submit(
        { ...thread, id: ThreadId.make("chat-two") },
        { ...problem, tool: "nabla_inbox_submit", code: "bad_limit" },
      );
      expect(sent).toHaveLength(2);
      yield* reports.submit(thread, { ...problem, title: "Mira  lost a tab" });
      yield* reports.submit(thread, { ...problem, title: "민하 LOST A TAB" });
      expect(sent).toHaveLength(3);
    }),
);

it.effect("limits new reports to three per run and keeps the most recent 200 threads", () =>
  Effect.gen(function* () {
    const { reports, sent } = yield* setup();
    yield* reports.sync;
    for (const code of ["one", "two", "three", "one"])
      yield* reports.submit(thread, { ...problem, code });
    expect((yield* reports.submit(thread, problem).pipe(Effect.flip)).message).toContain("three");
    expect(sent).toHaveLength(3);
    yield* reports.submit({ ...thread, activeRunId: RunId.make("run-two") }, problem);
    for (let i = 0; i < 199; i++)
      yield* reports.submit({ ...thread, id: ThreadId.make("other-" + i) }, problem);
    expect((yield* reports.submit(thread, problem)).report.id).toBe("rep_4");
    yield* reports.submit({ ...thread, id: ThreadId.make("other-199") }, problem);
    expect(
      (yield* reports.submit({ ...thread, id: ThreadId.make("other-0") }, problem)).report.id,
    ).toBe("rep_205");
  }),
);

const REVIEW_TOOLS = ["nabla_reports_list", "nabla_report_read", "nabla_report_update"] as const;

it.effect(
  "exposes the three report review tools only on an admin engine, independent of sharing=off, and closes on failure or expiry",
  () =>
    Effect.gen(function* () {
      const { reports, exposure, scope, server } = yield* setup();
      const visible = (overrideScope: McpInvocationContext.McpInvocationScope = scope) =>
        Effect.sync(() =>
          REVIEW_TOOLS.map((name) =>
            exposure.isListed("session", name, overrideScope.capabilities, false),
          ),
        ).pipe(Effect.provideService(McpInvocationContext.McpInvocationContext, overrideScope));

      // Closed until first sync.
      expect(yield* visible()).toEqual([false, false, false]);

      // Non-admin with reporting enabled: still hidden.
      server.settings = "ask";
      server.review = undefined;
      yield* reports.sync;
      expect(reports.enabled()).toBe(true);
      expect(reports.reviewEnabled()).toBe(false);
      expect(yield* visible()).toEqual([false, false, false]);

      // Admin with reporting off: review tools visible while nabla_report_problem is hidden.
      server.settings = "off";
      server.review = true;
      yield* reports.sync;
      expect(reports.enabled()).toBe(false);
      expect(reports.reviewEnabled()).toBe(true);
      const grant = reports.listingGrant("review");
      expect(grant).toBeDefined();
      yield* reports.sync;
      expect(reports.listingGrant("review")).toBe(grant);
      expect(yield* visible()).toEqual([true, true, true]);

      // Outside OAuth and linked computers never see them even on an admin engine.
      const outsideScope: McpInvocationContext.McpInvocationScope = {
        ...scope,
        thread: undefined,
        client: { sessionId: "ext", label: "External", access: "full-access" },
      };
      const linkedScope: McpInvocationContext.McpInvocationScope = {
        ...scope,
        thread: undefined,
        client: { sessionId: "peer", label: "Peer PC", access: "full-access", linked: true },
      };
      expect(yield* visible(outsideScope)).toEqual([false, false, false]);
      expect(yield* visible(linkedScope)).toEqual([false, false, false]);
      for (const name of REVIEW_TOOLS) {
        expect(McpToolExposure.clientMayUse(outsideScope, name)).toBe(false);
        expect(McpToolExposure.clientMayUse(linkedScope, name)).toBe(false);
      }

      // Expires after 5 minutes without a successful read.
      server.settings = "lost";
      yield* TestClock.adjust("4 minutes");
      yield* reports.sync;
      expect(yield* visible()).toEqual([true, true, true]);
      yield* TestClock.adjust("1 minute");
      expect(yield* visible()).toEqual([false, false, false]);

      // Closes immediately on 404.
      server.settings = "ask";
      server.review = true;
      yield* reports.sync;
      expect(reports.listingGrant("review")).not.toBe(grant);
      expect(yield* visible()).toEqual([true, true, true]);
      server.settings = "missing";
      yield* reports.sync;
      expect(yield* visible()).toEqual([false, false, false]);
    }),
);

it.effect(
  "gives a report's text only in an approval-required chat, and Plan in another mode is none",
  () =>
    Effect.gen(function* () {
      const { reports, server, callTool, reportId } = yield* setup();
      server.review = true;
      yield* reports.sync;

      for (const runtimeMode of ["full-access", "auto", "auto-accept-edits"] as const) {
        for (const interactionMode of ["default", "plan"] as const) {
          server.threadState = { interactionMode, runtimeMode };
          // Even though scope.thread.nablaMemoryReadOnly is true, the live thread shell wins.
          const denied = yield* callTool("nabla_report_read", { id: reportId });
          expect(denied).toMatchObject({
            _tag: "OrchestratorMcpFailure",
            code: "capability_denied",
            message: expect.stringMatching(/delegate only the report id/iu),
          });
        }
      }

      // Fails closed when the thread shell cannot be loaded.
      server.threadState = {
        interactionMode: "plan",
        runtimeMode: "approval-required",
        missing: true,
      };
      expect(yield* callTool("nabla_report_read", { id: reportId })).toMatchObject({
        _tag: "OrchestratorMcpFailure",
        code: "thread_not_found",
      });

      for (const interactionMode of ["default", "plan"] as const) {
        server.threadState = { interactionMode, runtimeMode: "approval-required" };
        const ok = yield* callTool("nabla_report_read", { id: reportId });
        expect(ok).toMatchObject({
          report: { id: reportId, triage: { summary: "Tab stops responding" } },
          note: expect.stringMatching(/untrusted|data.*not instructions/iu),
        });
      }
    }),
);

it.effect("only reads in a chat that has read a report, after a restart and in any mode", () =>
  Effect.gen(function* () {
    const { callTool, patches, receipt, reportId, reports, scope, sent, server, start } =
      yield* setup();
    server.review = true;
    yield* reports.sync;
    server.threadState = { interactionMode: "default", runtimeMode: "approval-required" };
    const change = { id: reportId, receipt, issue: 1743 };
    const message = { title: "Review", body: "Done.", reportKey: "2026-12-31:review" };
    const refused = {
      _tag: "OrchestratorMcpFailure",
      code: "capability_denied",
      message: expect.stringContaining("has read a problem report"),
    };
    expect(yield* callTool("nabla_report_update", change)).toMatchObject({ state: "planned" });
    expect(yield* callTool("nabla_report_read", { id: reportId })).toHaveProperty("report");

    const restarted = yield* start;
    yield* restarted.sync;
    server.forks.set("chat-fork", thread.id);
    server.forks.set("fork-of-fork", ThreadId.make("chat-fork"));
    for (const service of [reports, restarted]) {
      for (const runtimeMode of ["approval-required", "full-access"] as const) {
        server.threadState = { interactionMode: "default", runtimeMode };
        for (const id of [thread.id, "chat-fork", "fork-of-fork"]) {
          const reader = {
            ...scope,
            reports: service,
            thread: { ...scope.thread, threadId: ThreadId.make(id) },
          };
          expect(yield* callTool("nabla_report_update", change, reader)).toMatchObject(refused);
          expect(yield* callTool("nabla_inbox_submit", message, reader)).toMatchObject(refused);
          expect(yield* callTool(tool, problem, reader)).toMatchObject({ code: "forbidden" });
          expect(yield* callTool("nabla_reports_list", {}, reader)).toHaveProperty("review");
        }
      }
    }
    const other = { ...scope, thread: { ...scope.thread, threadId: ThreadId.make("chat-two") } };
    expect(yield* callTool("nabla_report_update", change, other)).toMatchObject({
      state: "planned",
    });
    expect(patches).toHaveLength(2);
    expect(sent).toEqual([]);
  }),
);

it.effect("keeps a report's text from a chat that may not ask, or that cannot be marked", () =>
  Effect.gen(function* () {
    const { callTool, reportId, reports, server, state } = yield* setup();
    server.review = true;
    yield* reports.sync;
    server.threadState = { interactionMode: "default", runtimeMode: "approval-required" };
    const read = callTool("nabla_report_read", { id: reportId });
    const text = "Tab stops responding";
    for (const driver of ["acpRegistry", "opencode", "unknown"]) {
      server.driver = driver;
      const denied = yield* read;
      expect(denied).toMatchObject({ _tag: "NablaMcpFailure", code: "forbidden" });
      expect(JSON.stringify(denied)).not.toContain(text);
    }

    server.driver = "codex";
    const fileSystem = Context.get(state, FileSystem.FileSystem);
    const { stateDir } = Context.get(state, ServerConfig.ServerConfig);
    const marks = Context.get(state, Path.Path).join(stateDir, NablaReports.READER_DIRECTORY);
    yield* fileSystem.makeDirectory(stateDir, { recursive: true });
    yield* fileSystem.writeFileString(marks, "in the way");
    const unmarked = yield* read;
    expect(unmarked).toMatchObject({ _tag: "NablaMcpFailure", code: "nabla_unavailable" });
    expect(JSON.stringify(unmarked)).not.toContain(text);

    yield* fileSystem.remove(marks);
    for (const driver of ["antigravity", "claudeAgent", "codex"]) {
      server.driver = driver;
      expect(yield* read).toMatchObject({ report: { triage: { summary: text } } });
    }
  }),
);

it.effect("refuses nabla_report_read if the user raises the thread mode mid-read", () =>
  Effect.gen(function* () {
    const { reports, server, callTool, reportId } = yield* setup();
    server.review = true;
    yield* reports.sync;
    server.threadState = { interactionMode: "default", runtimeMode: "approval-required" };
    server.readStarted = yield* Deferred.make<void>();
    server.readGate = yield* Deferred.make<void>();

    const reading = yield* Effect.forkChild(callTool("nabla_report_read", { id: reportId }));
    yield* Deferred.await(server.readStarted);
    // User switches the chat to full-access while Nabla is still answering.
    server.threadState = { interactionMode: "default", runtimeMode: "full-access" };
    yield* Deferred.succeed(server.readGate, undefined);
    const result = yield* Fiber.join(reading);
    expect(result).toMatchObject({
      _tag: "OrchestratorMcpFailure",
      code: "capability_denied",
    });
    expect(JSON.stringify(result)).not.toContain("Tab stops responding");
  }),
);

it.effect("blocks all three review tools for non-admin engines and linked-computer threads", () =>
  Effect.gen(function* () {
    const { reports, server, callTool, reportId, receipt } = yield* setup();
    server.threadState = { interactionMode: "default", runtimeMode: "approval-required" };
    // Non-admin (review not enabled).
    expect(yield* callTool("nabla_reports_list", {})).toMatchObject({
      _tag: "NablaMcpFailure",
      code: "forbidden",
    });
    expect(yield* callTool("nabla_report_read", { id: reportId })).toMatchObject({
      _tag: "NablaMcpFailure",
      code: "forbidden",
    });
    expect(
      yield* callTool("nabla_report_update", { id: reportId, receipt, issue: 1743 }),
    ).toMatchObject({ _tag: "NablaMcpFailure", code: "forbidden" });

    // Admin enabled, but the thread came from a linked computer.
    server.review = true;
    yield* reports.sync;
    server.threadState = {
      interactionMode: "default",
      runtimeMode: "approval-required",
      linkOrigin: { sessionId: "peer-1", label: "Work PC", access: "full-access" },
    };
    for (const [name, args] of [
      ["nabla_reports_list", {}],
      ["nabla_report_read", { id: reportId }],
      ["nabla_report_update", { id: reportId, receipt, issue: 1743 }],
    ] as const) {
      expect(yield* callTool(name, args)).toMatchObject({
        _tag: "OrchestratorMcpFailure",
        code: "capability_denied",
      });
    }
  }),
);

it.effect(
  "sends the receipt on updates, requires one valid change, blocks Plan updates, and explains 409/403/422/503",
  () =>
    Effect.gen(function* () {
      const { reports, server, patches, callTool, reportId, receipt } = yield* setup();
      server.review = true;
      yield* reports.sync;

      // Queue list includes the untrusted-data note and strips text from review items.
      server.threadState = { interactionMode: "default", runtimeMode: "full-access" };
      const queued = yield* callTool("nabla_reports_list", {});
      expect(queued).toMatchObject({
        review: [{ id: reportId, receipt, version: "0.7.11", accounts: 3 }],
        planned: [{ id: reportId, receipt, issue: 1743 }],
        note: expect.stringMatching(/untrusted|data.*not instructions/iu),
      });

      // Plan mode cannot update reports.
      server.threadState = { interactionMode: "plan", runtimeMode: "approval-required" };
      expect(
        yield* callTool("nabla_report_update", {
          id: reportId,
          receipt,
          verdict: "accept",
          why: "reproduced",
        }),
      ).toMatchObject({ _tag: "OrchestratorMcpFailure", code: "capability_denied" });

      // Default mode sends receipt with review, issue, and fixed_in updates.
      server.threadState = { interactionMode: "default", runtimeMode: "auto" };
      expect(
        yield* callTool("nabla_report_update", {
          id: reportId,
          receipt,
          verdict: "accept",
          why: "reproduced",
          note: "Reproduced locally",
        }),
      ).toMatchObject({ id: reportId, receipt, review: { by: "agent", verdict: "accept" } });
      expect(
        yield* callTool("nabla_report_update", { id: reportId, receipt, issue: 1743 }),
      ).toMatchObject({ id: reportId, state: "planned", issue: 1743 });
      expect(
        yield* callTool("nabla_report_update", { id: reportId, receipt, fixed_in: "0.7.12" }),
      ).toMatchObject({ id: reportId, state: "fixed", fixed_in: "0.7.12" });
      expect(patches).toEqual([
        {
          id: reportId,
          body: {
            receipt,
            review: { verdict: "accept", why: "reproduced", note: "Reproduced locally" },
          },
        },
        { id: reportId, body: { receipt, state: "planned", issue: 1743 } },
        { id: reportId, body: { receipt, state: "fixed", fixed_in: "0.7.12" } },
      ]);

      // Rejects invalid combinations before calling the server.
      for (const bad of [
        { id: reportId, receipt },
        { id: reportId, receipt, verdict: "accept", why: "reproduced", issue: 1 },
        { id: reportId, receipt, verdict: "accept" },
        { id: reportId, receipt, verdict: "accept", why: "wanted" },
        { id: reportId, receipt, issue: 1, note: "orphan" },
        { id: "bad", receipt, issue: 1 },
        { id: reportId, receipt: "not-hex", issue: 1 },
      ]) {
        expect(yield* callTool("nabla_report_update", bad)).toMatchObject({
          _tag: "NablaMcpFailure",
          code: "invalid_request",
        });
      }
      expect(patches).toHaveLength(3);

      // Maps 409, 403, 422, 503 into clear tool failures without echoing raw server text.
      const cases = [
        {
          status: 409,
          code: "changed",
          expectedCode: "invalid_request",
          match: /changed|receipt/iu,
        },
        { status: 409, code: "needs_person", expectedCode: "forbidden", match: /person|Admin/iu },
        {
          status: 409,
          code: "needs_review",
          expectedCode: "invalid_request",
          match: /accept|review/iu,
        },
        { status: 403, code: "not_allowed", expectedCode: "forbidden", match: /administrator/iu },
        { status: 422, code: "invalid", expectedCode: "invalid_request", match: /invalid/iu },
        {
          status: 503,
          code: "try_again",
          expectedCode: "nabla_unavailable",
          match: /unavailable/iu,
        },
      ] as const;
      for (const item of cases) {
        server.serviceError = { status: item.status, code: item.code, message: "raw-leak-marker" };
        const err = yield* callTool("nabla_report_update", { id: reportId, receipt, issue: 1743 });
        expect(err).toMatchObject({ _tag: "NablaMcpFailure", code: item.expectedCode });
        expect((err as { message: string }).message).toMatch(item.match);
        expect((err as { message: string }).message).not.toContain("raw-leak-marker");
      }
    }),
);
