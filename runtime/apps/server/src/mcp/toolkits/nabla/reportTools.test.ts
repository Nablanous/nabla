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
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Logger from "effect/Logger";
import * as Stream from "effect/Stream";
import * as TestClock from "effect/testing/TestClock";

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
  const server: {
    settings: "ask" | "auto" | "off" | "lost" | "missing";
    status: "waiting" | "sent" | "queued" | "not_sent" | "fail" | "off" | "full";
    timeline?: "empty" | "lost";
    said: string;
  } = {
    settings: "ask",
    status: "waiting",
    said: "River Atlas froze on FrostDesk with Snow Fox",
  };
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
        return Effect.succeed({ reports: server.settings });
      },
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
      getProviders: Effect.succeed([
        {
          instanceId: thread.providerInstanceId,
          driver: ProviderDriverKind.make("codex"),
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
      getThreadShell: (id) => Effect.succeed({ ...thread, id }),
    }),
    Layer.mock(NablaToolFiles.NablaToolFiles)({}),
    NablaOrgDirectory.layerStatic(),
  );
  const reports = yield* Layer.build(NablaReports.layer).pipe(
    Effect.map((ctx) => Context.get(ctx, NablaReports.NablaReports)),
    Effect.provide(fake),
    Effect.provideService(HostProcess.Username, "민하"),
    Effect.provideService(HostProcess.HomeDirectory, "C:\\Users\\Mira"),
    Effect.provideService(HostProcess.Hostname, "FrostDesk"),
    Effect.provideService(HostProcess.Environment, {}),
  );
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
  const call = Effect.gen(function* () {
    const toolkit = yield* NablaToolkit;
    const parts = yield* toolkit
      .handle(tool, {
        ...problem,
        title: "민하가 opened River Atlas",
        happened: "FrostDesk and Snow Fox saw glass-tree",
        expected: "Mira at example.invalid:StarCrew/willow-book.git with Meadow Finch",
        steps: ["C:\\vault\\내부 자료\\notes.md", "StarCrew willow-book", "src/plan/비밀.ts"],
        workaround: "demo@example.invalid https://example.invalid/people/민하",
        tool: "mcp__nabla-engine__nabla_inbox_submit",
        code: "bad_limit",
      })
      .pipe(Stream.unwrap, Stream.runCollect);
    return parts.at(-1)?.result;
  }).pipe(
    Effect.provideService(McpInvocationContext.McpInvocationContext, scope),
    Effect.provide(layer),
  );
  return { reports, sent, server, listed, call, reads };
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
