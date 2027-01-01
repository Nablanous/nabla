import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import {
  MessageId,
  type NablaAdmissionDecision,
  type NablaAdmissionRequest,
  type NablaEngineAgent,
  NablaInstanceId,
  type NablaOverlay,
  type OrchestrationV2AppThread,
  type OrchestrationV2ConversationMessage,
  type OrchestrationV2Run,
  ProviderDriverKind,
  ProviderInstanceId,
  ProviderThreadId,
  RunAttemptId,
  RunId,
  ThreadId,
} from "@nabla-engine/contracts";
import * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import * as Queue from "effect/Queue";
import * as TestClock from "effect/testing/TestClock";
import { HttpClient } from "effect/http";
import { describe } from "vite-plus/test";

import * as ServerConfig from "../config.ts";
import * as ServerSettings from "../serverSettings.ts";
import * as NablaAdmission from "./NablaAdmission.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import * as NablaAgentOverlayResolver from "./NablaAgentOverlayResolver.ts";
import * as NablaConfig from "./NablaConfig.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";
import * as NablaFolderTrust from "./NablaFolderTrust.ts";
import * as NablaThreadLaunches from "./NablaThreadLaunches.ts";
import type { NablaLineageThread } from "./nablaAdmissionLineage.ts";

const threadId = ThreadId.make("thread-admission");
const runId = RunId.make("run-admission");
const attemptId = RunAttemptId.make("attempt-admission");
const messageId = MessageId.make("message-admission");
const claude = ProviderInstanceId.make("claude_work");
const reviewer = NablaInstanceId.make("nabla-code_reviewer");

const thread = {
  id: threadId,
  createdBy: "user",
  creationSource: "web",
  runtimeMode: "auto-accept-edits",
  lineage: { parentThreadId: null, relationshipToParent: null, rootThreadId: threadId },
} as unknown as OrchestrationV2AppThread;
const message = {
  id: messageId,
  createdBy: "agent",
  creationSource: "mcp",
} as unknown as OrchestrationV2ConversationMessage;
const runOn = (instanceId: ProviderInstanceId, model = "claude-sonnet-5-5") =>
  ({
    id: runId,
    activeAttemptId: attemptId,
    modelSelection: { instanceId, model },
  }) as unknown as OrchestrationV2Run;
const runtimePolicy = ProviderAdapter.ProviderAdapterV2RuntimePolicy.make({
  runtimeMode: "auto-accept-edits",
  interactionMode: "default",
  cwd: "/workspace",
});

const agent: NablaEngineAgent = {
  agentId: "code_reviewer",
  instanceId: reviewer,
  name: "Code reviewer",
  description: "Reviews diffs",
  accentColor: null,
  baseDriver: "claudeAgent",
  homePath: null,
  model: "claude-sonnet-5-5",
  allowedModels: [],
  effort: null,
  runtimeModeCeiling: null,
  delegatable: false,
  enabled: true,
  builtIn: false,
  revision: 3,
  refusal: null,
};
const overlay: NablaOverlay = {
  agentId: "code_reviewer",
  revision: 3,
  instructions: "Review carefully.",
  mcpServers: {},
  allowedTools: [],
  disallowedTools: [],
  additionalDirectories: [],
  model: null,
  effort: null,
  runtimeModeCeiling: null,
  refusal: null,
};

const allow: NablaAdmissionDecision = {
  decision: "allow",
  ticket: "ticket-1",
  billingClass: "subscription",
  reason: null,
};

/** The real door over a stub control plane that answers `admit` and records each request. */
const makeAdmission = (
  answer: (
    request: NablaAdmissionRequest,
  ) => Effect.Effect<NablaAdmissionDecision, NablaControlPlane.NablaControlPlaneError>,
  options: {
    readonly overlay?: () => Effect.Effect<NablaOverlay, NablaControlPlane.NablaControlPlaneError>;
    readonly settings?: Parameters<typeof ServerSettings.layerTest>[0];
    /** Launch records: a thread and the thread whose agent launched it. */
    readonly launched?: ReadonlyArray<readonly [ThreadId, ThreadId]>;
    readonly folderTrust?: NablaControlPlane.NablaControlPlane["Service"]["folderTrust"];
  } = {},
) => {
  const requests: Array<NablaAdmissionRequest> = [];
  const controlPlane = Layer.mock(NablaControlPlane.NablaControlPlane)({
    admit: (request) => Effect.suspend(() => (requests.push(request), answer(request))),
    listAgents: () => Effect.succeed({ revision: "agents-1", agents: [agent], installed: [] }),
    overlay: () => options.overlay?.() ?? Effect.succeed(overlay),
    ...(options.folderTrust === undefined ? {} : { folderTrust: options.folderTrust }),
  });
  const launches = Layer.mock(NablaThreadLaunches.NablaThreadLaunches)({
    lookup: (threadId) =>
      Effect.succeed(
        ((launch) =>
          launch === undefined
            ? { _tag: "none" as const }
            : { _tag: "launched" as const, launchedByThreadId: launch[1] })(
          options.launched?.find(([launchedThread]) => launchedThread === threadId),
        ),
      ),
  });
  const layer = NablaAdmission.layer.pipe(
    Layer.provideMerge(
      options.folderTrust === undefined
        ? NablaAgentOverlayResolver.layer
        : Layer.merge(NablaAgentOverlayResolver.layer, NablaFolderTrust.layer),
    ),
    Layer.provideMerge(
      Layer.mergeAll(
        controlPlane,
        launches,
        NablaAgentDirectory.layer,
        ServerSettings.layerTest(options.settings ?? {}),
      ),
    ),
  );
  return { requests, layer };
};

const withAgents = (agents: ReadonlyArray<NablaEngineAgent>) =>
  Effect.gen(function* () {
    const directory = yield* NablaAgentDirectory.NablaAgentDirectory;
    yield* directory.replace({ revision: "agents-1", agents, installed: [] });
  });

const fakeSession = (calls: Array<string>) =>
  ({
    driver: ProviderDriverKind.make("claudeAgent"),
    startTurn: () => Effect.sync(() => void calls.push("startTurn")),
    compactThread: () => Effect.sync(() => void calls.push("compactThread")),
    resumeTurn: () => Effect.sync(() => void calls.push("resumeTurn")),
    steerTurn: () => Effect.sync(() => void calls.push("steerTurn")),
    get providerSession() {
      return calls.length;
    },
  }) as unknown as ProviderAdapter.ProviderAdapterV2SessionRuntime;

const turnInput = (attempt: RunAttemptId) =>
  ({
    threadId,
    runId,
    attemptId: attempt,
    providerThread: { id: ProviderThreadId.make("provider-thread-admission") },
  }) as unknown as ProviderAdapter.ProviderAdapterV2TurnInput;

const startEntrance = (instanceId: ProviderInstanceId): NablaAdmission.NablaAdmissionEntrance => ({
  phase: "turn.start",
  transport: "cli",
  instanceId,
  model: "claude-sonnet-5-5",
  runtimeMode: thread.runtimeMode,
  thread,
  runId,
  attemptId,
  message,
});

const requireAgent = (request: NablaAdmissionRequest) =>
  Effect.succeed<NablaAdmissionDecision>(
    request.agentId === null
      ? {
          decision: "refuse",
          ticket: null,
          billingClass: "subscription",
          reason: {
            code: "unknown_agent",
            message: "A specialized agent's chat instance must name its agent.",
          },
        }
      : allow,
  );

describe("NablaAdmission", () => {
  it.effect("waits for the first list and admits a saved team with its listed identity once", () => {
    const { requests, layer } = makeAdmission(requireAgent);
    return Effect.gen(function* () {
      const admission = yield* NablaAdmission.NablaAdmission;
      const pending = yield* admission
        .admit(startEntrance(NablaInstanceId.make("nabla-squad--review")))
        .pipe(Effect.forkChild);
      yield* TestClock.adjust("2400 millis");
      yield* withAgents([
        {
          ...agent,
          kind: "team",
          agentId: "team--review",
          instanceId: NablaInstanceId.make("nabla-team--review"),
        },
      ]);
      yield* Fiber.join(pending);
      expect(requests).toMatchObject([
        { phase: "turn.start", instanceId: "nabla-team--review", agentId: "team--review" },
      ]);
    }).pipe(Effect.provide(layer));
  });

  it.effect("refuses after 30 seconds without a first list and never calls admit", () => {
    const { requests, layer } = makeAdmission(requireAgent);
    return Effect.gen(function* () {
      const admission = yield* NablaAdmission.NablaAdmission;
      const pending = yield* admission
        .admit(startEntrance(reviewer))
        .pipe(Effect.flip, Effect.forkChild);
      yield* TestClock.adjust("29999 millis");
      expect(pending.pollUnsafe()).toBeUndefined();
      yield* TestClock.adjust("1 millis");
      expect(yield* Fiber.join(pending)).toMatchObject({
        phase: "turn.start",
        code: "nabla_unreachable",
        message: "Nabla is not reachable, so this turn was not started.",
      });
      expect(requests).toEqual([]);
    }).pipe(Effect.provide(layer));
  });

  it.effect("asks immediately for basic instances before the first list", () => {
    const { requests, layer } = makeAdmission(() => Effect.succeed(allow));
    return Effect.gen(function* () {
      const admission = yield* NablaAdmission.NablaAdmission;
      const ids = ["claudeAgent", "codex", "hub-claude-2"];
      for (const id of ids) {
        yield* admission.admit(startEntrance(ProviderInstanceId.make(id)));
      }
      expect(requests.map((request) => request.instanceId)).toEqual(ids);
    }).pipe(Effect.provide(layer));
  });

  it.effect.each(["agents-1", "none"])(
    "passes an absent agent straight to the existing refusal after list %s",
    (revision) => {
      const { requests, layer } = makeAdmission(requireAgent);
      return Effect.gen(function* () {
        const admission = yield* NablaAdmission.NablaAdmission;
        const directory = yield* NablaAgentDirectory.NablaAgentDirectory;
        yield* directory.replace({ revision, agents: [], installed: [] });
        const refusal = yield* admission.admit(startEntrance(reviewer)).pipe(Effect.flip);
        expect(refusal.code).toBe("unknown_agent");
        expect(requests).toMatchObject([{ instanceId: reviewer, agentId: null }]);
      }).pipe(Effect.provide(layer));
    },
  );

  it.effect("waits for the same list for titles, steering and model switches", () => {
    const { requests, layer } = makeAdmission(requireAgent);
    return Effect.gen(function* () {
      const admission = yield* NablaAdmission.NablaAdmission;
      const run = runOn(reviewer);
      const input = {
        loadThread: Effect.succeed({ thread }),
        instanceId: reviewer,
        run,
        modelSelection: run.modelSelection,
      };
      const pending = yield* Effect.all(
        [
          admission.admitTextGeneration({
            operation: "generateThreadTitle",
            selection: run.modelSelection,
            transport: "cli",
          }),
          admission.admitSteer({ ...input, message }),
          admission.admitModelSwitch(input),
        ],
        { concurrency: "unbounded" },
      ).pipe(Effect.forkChild);
      yield* TestClock.adjust("2 seconds");
      expect(requests).toEqual([]);
      yield* withAgents([agent]);
      expect((yield* Fiber.join(pending))[2]).toBe(true);
      expect(requests.map((request) => request.phase).sort()).toEqual([
        "model.switch",
        "text.generate",
        "turn.steer",
      ]);
      expect(requests.every((request) => request.agentId === agent.agentId)).toBe(true);
    }).pipe(Effect.provide(layer));
  });

  it.effect("asks Nabla with every contract field and keeps a ticket for the attempt", () => {
    const { requests, layer } = makeAdmission(() => Effect.succeed(allow), {
      settings: {
        providerInstances: {
          [claude]: {
            driver: ProviderDriverKind.make("claudeAgent"),
            environment: [
              { name: "ANTHROPIC_BASE_URL", value: "https://proxy.invalid", sensitive: false },
            ],
            config: { homePath: " ~/.claude-work " },
          },
        },
      },
    });
    return Effect.gen(function* () {
      const admission = yield* NablaAdmission.NablaAdmission;
      const policy = yield* admission.admitTurnStart({
        thread,
        run: runOn(claude),
        attemptId,
        message,
        runtimePolicy,
      });

      expect(policy).toEqual(runtimePolicy);
      expect(requests).toEqual([
        {
          phase: "turn.start",
          threadId,
          runId,
          attemptId,
          instanceId: claude,
          driver: "claudeAgent",
          agentId: null,
          model: "claude-sonnet-5-5",
          homePath: "~/.claude-work",
          envNames: ["ANTHROPIC_BASE_URL"],
          transport: "cli",
          endpoint: null,
          runtimeMode: "auto-accept-edits",
          threadCreatedBy: "user",
          threadCreationSource: "web",
          messageId,
          messageCreatedBy: "agent",
          messageCreationSource: "mcp",
          subagent: false,
          parentThreadId: null,
          lineage: {
            rootThreadId: threadId,
            ancestors: [],
            truncated: false,
            launchedByThreadId: null,
          },
          delegatedFromThreadId: null,
          interactionMode: "default",
          effort: null,
        },
      ]);
      expect(yield* admission.hasTicket({ runId, attemptId })).toBe(true);
      expect(
        yield* admission.hasTicket({ runId, attemptId: RunAttemptId.make("attempt-other") }),
      ).toBe(false);
    }).pipe(Effect.provide(layer));
  });

  it.effect("names the agent of a nabla instance and marks its policy with the revision", () => {
    const { requests, layer } = makeAdmission(() => Effect.succeed(allow), {
      settings: {
        providerInstances: { [reviewer]: { driver: ProviderDriverKind.make("claudeAgent") } },
      },
    });
    return Effect.gen(function* () {
      yield* withAgents([agent]);
      const admission = yield* NablaAdmission.NablaAdmission;
      const subagentThread = {
        ...thread,
        createdBy: "agent",
        creationSource: "mcp",
        lineage: {
          parentThreadId: ThreadId.make("thread-parent"),
          relationshipToParent: "subagent",
          rootThreadId: ThreadId.make("thread-parent"),
        },
      } as OrchestrationV2AppThread;
      const policy = yield* admission.admitTurnStart({
        thread: subagentThread,
        run: runOn(reviewer),
        attemptId,
        message,
        runtimePolicy,
      });

      expect(requests[0]).toMatchObject({
        instanceId: reviewer,
        driver: "claudeAgent",
        agentId: "code_reviewer",
        threadCreatedBy: "agent",
        threadCreationSource: "mcp",
        subagent: true,
        parentThreadId: "thread-parent",
      });
      expect(policy.agentProfile).toEqual({ id: "code_reviewer", revision: 3 });
    }).pipe(Effect.provide(layer));
  });

  // Interface 4.15: the answer is read for every turn, so one given just now already counts.
  it.effect("puts what the folder may start onto each turn's policy, and no answer as none", () => {
    const asked: Array<unknown> = [];
    const roots = ["/workspace"];
    const answers = [
      Effect.succeed({ agents: { claude: "ask" }, roots }),
      Effect.succeed({ agents: { claude: "trusted" }, roots }),
      Effect.fail(
        new NablaControlPlane.NablaControlPlaneUnreachableError({
          operation: "folderTrust",
          reason: "timeout",
        }),
      ),
    ];
    const { layer } = makeAdmission(() => Effect.succeed(allow), {
      folderTrust: (request) => Effect.suspend(() => (asked.push(request), answers.shift()!)),
    });
    return Effect.gen(function* () {
      const admission = yield* NablaAdmission.NablaAdmission;
      const start = (policy = runtimePolicy) =>
        admission
          .admitTurnStart({
            thread,
            run: runOn(claude),
            attemptId,
            message,
            runtimePolicy: policy,
          })
          .pipe(Effect.map(({ folderTrust }) => folderTrust));

      expect(yield* start()).toEqual({ agents: { claude: "ask" }, roots });
      expect(yield* start()).toEqual({ agents: { claude: "trusted" }, roots });
      // Nabla did not answer; and a thread without a folder has nothing to ask about.
      expect(yield* start()).toEqual({ agents: {}, roots: [] });
      expect(yield* start({ ...runtimePolicy, cwd: null })).toEqual({ agents: {}, roots: [] });
      expect(asked).toEqual(
        Array.from({ length: 3 }, () => ({ threadId, folder: runtimePolicy.cwd })),
      );
    }).pipe(Effect.provide(layer));
  });

  // Nabla ties an agent-made thread to the Task it came from by these fields (Nabla D658 3b).
  it.effect("sends the lineage, interaction mode and effort of every turn as it will run", () => {
    const taskThreadId = ThreadId.make("0d6c2a8e-1b2c-4d3e-8f4a-5b6c7d8e9f01");
    const launchedId = ThreadId.make("mcp:launch:feed");
    const { requests, layer } = makeAdmission(() => Effect.succeed(allow), {
      launched: [[launchedId, taskThreadId]],
    });
    const shells: ReadonlyArray<NablaLineageThread> = [
      {
        id: taskThreadId,
        createdBy: "system",
        lineage: { parentThreadId: null, relationshipToParent: null, rootThreadId: taskThreadId },
      },
    ];
    const threads = {
      getThreadShell: (id: ThreadId) =>
        Effect.succeed(shells.find((shell) => shell.id === id) ?? null),
    };
    // As the orchestrator stores a thread an MCP tool launched: a root of its own.
    const launchedThread = {
      ...thread,
      id: launchedId,
      createdBy: "agent",
      creationSource: "mcp",
      interactionMode: "plan",
      lineage: { parentThreadId: null, relationshipToParent: null, rootThreadId: launchedId },
    } as OrchestrationV2AppThread;
    const selection = {
      instanceId: claude,
      model: "claude-sonnet-5-5",
      options: [{ id: "effort", value: "xhigh" }],
    };
    const run = { ...runOn(claude), modelSelection: selection } as OrchestrationV2Run;
    return Effect.gen(function* () {
      const admission = yield* NablaAdmission.NablaAdmission;
      yield* admission.admitTurnStart({
        thread: launchedThread,
        run,
        attemptId,
        message,
        runtimePolicy: { ...runtimePolicy, interactionMode: "plan" },
        threads,
      });
      yield* admission.admitSteer({
        loadThread: Effect.succeed({ thread: launchedThread }),
        threads,
        run,
        message,
        instanceId: claude,
        modelSelection: { ...selection, options: [{ id: "effort", value: "low" }] },
      });
      yield* admission.admitModelSwitch({
        loadThread: Effect.succeed({ thread: launchedThread }),
        threads,
        run,
        instanceId: claude,
        modelSelection: { instanceId: claude, model: "claude-opus-5-5" },
      });
      yield* admission.admitTextGeneration({
        operation: "commit message",
        selection: { instanceId: claude, model: "claude-haiku-5-5" },
        transport: "cli",
      });

      const lineage = {
        rootThreadId: taskThreadId,
        ancestors: [taskThreadId],
        truncated: false,
        launchedByThreadId: taskThreadId,
      };
      expect(
        requests.map(({ phase, lineage, delegatedFromThreadId, interactionMode, effort }) => ({
          phase,
          lineage,
          delegatedFromThreadId,
          interactionMode,
          effort,
        })),
      ).toEqual([
        {
          phase: "turn.start",
          lineage,
          delegatedFromThreadId: taskThreadId,
          interactionMode: "plan",
          effort: "xhigh",
        },
        {
          phase: "turn.steer",
          lineage,
          delegatedFromThreadId: taskThreadId,
          interactionMode: "plan",
          effort: "low",
        },
        {
          phase: "model.switch",
          lineage,
          delegatedFromThreadId: taskThreadId,
          interactionMode: "plan",
          effort: null,
        },
        {
          phase: "text.generate",
          lineage: null,
          delegatedFromThreadId: null,
          interactionMode: null,
          effort: null,
        },
      ]);
      // The existing fields keep their meaning: an MCP launch has no lineage parent.
      expect(requests[0]).toMatchObject({ subagent: false, parentThreadId: null });
    }).pipe(Effect.provide(layer));
  });

  // Nabla reads a turn entrance without a mode as full access, above this agent's ceiling.
  it.effect("sends the thread's own mode and provenance on every turn entrance", () => {
    const { requests, layer } = makeAdmission(() => Effect.succeed(allow), {
      settings: {
        providerInstances: { [reviewer]: { driver: ProviderDriverKind.make("claudeAgent") } },
      },
    });
    // A thread the engine made itself, such as an imported session, and a person's message in it.
    const engineThread = {
      ...thread,
      createdBy: "system",
      creationSource: "server",
      runtimeMode: "approval-required",
    } as OrchestrationV2AppThread;
    const personMessage = {
      ...message,
      id: MessageId.make("message-person"),
      createdBy: "user",
      creationSource: "web",
    } as OrchestrationV2ConversationMessage;
    const modelSelection = { instanceId: reviewer, model: "claude-sonnet-5-5" };
    return Effect.gen(function* () {
      yield* withAgents([{ ...agent, runtimeModeCeiling: "approval-required" }]);
      const admission = yield* NablaAdmission.NablaAdmission;
      yield* admission.admitTurnStart({
        thread: engineThread,
        run: runOn(reviewer),
        attemptId,
        message: personMessage,
        runtimePolicy: { ...runtimePolicy, runtimeMode: "approval-required" },
      });
      yield* admission.admitSteer({
        loadThread: Effect.succeed({ thread: engineThread }),
        run: runOn(reviewer),
        message: personMessage,
        instanceId: reviewer,
        modelSelection,
      });
      expect(
        yield* admission.admitModelSwitch({
          loadThread: Effect.succeed({ thread: engineThread }),
          run: runOn(reviewer),
          instanceId: reviewer,
          modelSelection,
        }),
      ).toBe(true);

      // Nabla matches `messageId` against the messages it sent (interface 4.3).
      const sent = (
        phase: string,
        messagePair: readonly [string | null, string | null, string | null],
      ) => ({
        phase,
        agentId: "code_reviewer",
        runtimeMode: "approval-required",
        thread: ["system", "server"],
        message: messagePair,
      });
      expect(
        requests.map((request) => ({
          phase: request.phase,
          agentId: request.agentId,
          runtimeMode: request.runtimeMode,
          thread: [request.threadCreatedBy, request.threadCreationSource],
          message: [request.messageId, request.messageCreatedBy, request.messageCreationSource],
        })),
      ).toEqual([
        sent("turn.start", ["message-person", "user", "web"]),
        sent("turn.steer", ["message-person", "user", "web"]),
        sent("model.switch", [null, null, null]),
      ]);
    }).pipe(Effect.provide(layer));
  });

  it.effect.each([
    {
      name: "Nabla refuses",
      answer: Effect.succeed<NablaAdmissionDecision>({
        decision: "refuse",
        ticket: null,
        billingClass: "metered",
        reason: {
          code: "cost_bound_unavailable",
          message: "This instance bills by API key.",
          hint: "Declare its billing in Nabla.",
        },
      }),
      code: "cost_bound_unavailable",
      message: "This instance bills by API key. Declare its billing in Nabla.",
    },
    {
      name: "Nabla is not configured",
      answer: Effect.fail(
        new NablaControlPlane.NablaControlPlaneNotConfiguredError({ reason: "url_unset" }),
      ),
      code: "nabla_not_configured",
      message: NablaAgentOverlayResolver.NABLA_UNREACHABLE_MESSAGE,
    },
    {
      name: "Nabla is unreachable",
      answer: Effect.fail(
        new NablaControlPlane.NablaControlPlaneUnreachableError({
          operation: "admit",
          reason: "transport",
        }),
      ),
      code: "nabla_unreachable",
      message: NablaAgentOverlayResolver.NABLA_UNREACHABLE_MESSAGE,
    },
    {
      name: "Nabla answers with an error",
      answer: Effect.fail(
        new NablaControlPlane.NablaControlPlaneHttpError({
          operation: "admit",
          status: 403,
          code: "capability_missing",
          message: "This connection may not use the chat engine.",
        }),
      ),
      code: "capability_missing",
      message: "This connection may not use the chat engine.",
    },
    {
      name: "Nabla answers in another shape",
      answer: Effect.fail(
        new NablaControlPlane.NablaControlPlaneDecodeError({
          operation: "admit",
          status: 200,
          cause: "allow without a ticket",
        }),
      ),
      code: "nabla_bad_answer",
      message: "Nabla answered admit in a shape this engine does not understand.",
    },
  ])("refuses the turn and keeps no ticket when $name", ({ answer, code, message: text }) => {
    const { layer } = makeAdmission(() => answer);
    return Effect.gen(function* () {
      const admission = yield* NablaAdmission.NablaAdmission;
      const refusal = yield* admission
        .admitTurnStart({ thread, run: runOn(claude), attemptId, message, runtimePolicy })
        .pipe(Effect.flip);

      expect(refusal).toMatchObject({
        _tag: "NablaAdmissionRefusedError",
        phase: "turn.start",
        code,
        message: text,
      });
      expect(NablaAdmission.turnStartRefusal(refusal)).toMatchObject({
        signal: "nabla-cost-door",
        message: text,
      });
      expect(yield* admission.hasTicket({ runId, attemptId })).toBe(false);
    }).pipe(Effect.provide(layer));
  });

  it.effect("refuses when Nabla does not answer within the control plane's timeout", () =>
    Effect.gen(function* () {
      const fileSystem = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const directory = yield* fileSystem.makeTempDirectoryScoped({
        prefix: "nabla-engine-nabla-admit-",
      });
      const keyFile = path.join(directory, "engine.key");
      yield* fileSystem.writeFileString(keyFile, "key-fixture");
      const arrived = yield* Queue.unbounded<void>();
      const controlPlane = NablaControlPlane.layer.pipe(
        Layer.provide(
          Layer.succeed(
            HttpClient.HttpClient,
            HttpClient.make(() =>
              Queue.offer(arrived, undefined).pipe(Effect.andThen(Effect.never)),
            ),
          ),
        ),
        Layer.provide(
          Layer.succeed(
            NablaConfig.NablaConfig,
            NablaConfig.NablaConfig.of({
              configured: true,
              controlPlaneUrl: "http://127.0.0.1:8100",
              connectionId: "chat-engine",
              connectionKeyFile: keyFile,
              agentPollInterval: Duration.seconds(10),
              embedSecretFile: undefined,
              frameAncestors: [],
              engineInstance: undefined,
            }),
          ),
        ),
      );
      const layer = NablaAdmission.layer.pipe(
        Layer.provideMerge(
          Layer.mergeAll(controlPlane, NablaAgentDirectory.layer, ServerSettings.layerTest()),
        ),
      );
      const refusal = yield* Effect.gen(function* () {
        const admission = yield* NablaAdmission.NablaAdmission;
        const call = yield* admission
          .admitTurnStart({ thread, run: runOn(claude), attemptId, message, runtimePolicy })
          .pipe(Effect.flip, Effect.forkScoped);
        yield* Queue.take(arrived);
        yield* TestClock.adjust(Duration.seconds(5));
        return yield* Fiber.join(call);
      }).pipe(Effect.provide(layer));

      expect(refusal).toMatchObject({
        _tag: "NablaAdmissionRefusedError",
        code: "nabla_timeout",
        message: NablaAgentOverlayResolver.NABLA_UNREACHABLE_MESSAGE,
      });
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("releases the ticket when the agent's overlay refuses after Nabla admitted", () => {
    const { layer } = makeAdmission(() => Effect.succeed(allow), {
      overlay: () =>
        Effect.succeed({
          ...overlay,
          refusal: { code: "isolated_harness", message: "This agent runs isolated." },
        }),
    });
    return Effect.gen(function* () {
      yield* withAgents([agent]);
      const admission = yield* NablaAdmission.NablaAdmission;
      const refusal = yield* admission
        .admitTurnStart({ thread, run: runOn(reviewer), attemptId, message, runtimePolicy })
        .pipe(Effect.flip);

      expect(NablaAdmission.turnStartRefusal(refusal)).toMatchObject({
        signal: "nabla-agent-refused",
        message: "This agent runs isolated.",
      });
      expect(yield* admission.hasTicket({ runId, attemptId })).toBe(false);
    }).pipe(Effect.provide(layer));
  });

  it.effect("lets a session send only what the door admitted", () => {
    const { requests, layer } = makeAdmission(() => Effect.succeed(allow));
    return Effect.gen(function* () {
      const admission = yield* NablaAdmission.NablaAdmission;
      const calls: Array<string> = [];
      const session = admission.withTicketBackstop(fakeSession(calls));
      const refused = (effect: Effect.Effect<void, ProviderAdapter.ProviderAdapterV2Error>) =>
        effect.pipe(
          Effect.flip,
          Effect.map((error) => ({
            tag: error._tag,
            cause: "cause" in error ? (error.cause as { _tag?: string })._tag : undefined,
          })),
        );
      const missing = {
        tag: "ProviderAdapterTurnStartError",
        cause: "NablaAdmissionTicketMissingError",
      };

      expect(yield* refused(session.startTurn(turnInput(attemptId)))).toEqual(missing);
      expect(yield* refused(session.compactThread!(turnInput(attemptId)))).toEqual(missing);
      expect(
        yield* refused(session.resumeTurn!({ ...turnInput(attemptId), messageId } as never)),
      ).toEqual(missing);
      const steer = {
        ...turnInput(attemptId),
        providerTurnId: "provider-turn",
        message: { messageId },
      } as unknown as ProviderAdapter.ProviderAdapterV2SteerInput;
      expect(yield* refused(session.steerTurn(steer))).toEqual(missing);
      expect(calls).toEqual([]);

      yield* admission.admitTurnStart({
        thread,
        run: runOn(claude),
        attemptId,
        message,
        runtimePolicy,
      });
      yield* admission.admitSteer({
        loadThread: Effect.succeed({ thread }),
        run: runOn(claude),
        message,
        instanceId: claude,
        modelSelection: { instanceId: claude, model: "claude-opus-5-5" },
      });
      yield* session.startTurn(turnInput(attemptId));
      yield* session.compactThread!(turnInput(attemptId));
      yield* session.resumeTurn!({ ...turnInput(attemptId), messageId } as never);
      yield* session.steerTurn(steer);

      expect(calls).toEqual(["startTurn", "compactThread", "resumeTurn", "steerTurn"]);
      // The wrapped session keeps the manager's live accessors.
      expect(session.providerSession).toBe(4);
      expect(requests.map((request) => [request.phase, request.model])).toEqual([
        ["turn.start", "claude-sonnet-5-5"],
        ["turn.steer", "claude-opus-5-5"],
      ]);
      expect(
        yield* refused(session.startTurn(turnInput(RunAttemptId.make("attempt-unadmitted")))),
      ).toEqual(missing);
    }).pipe(Effect.provide(layer));
  });

  it.effect("skips a model switch Nabla refuses and applies one it admits", () => {
    let decision: NablaAdmissionDecision = {
      decision: "refuse",
      ticket: null,
      billingClass: "subscription",
      reason: { code: "model_not_allowed", message: "Not this model." },
    };
    const { requests, layer } = makeAdmission(() => Effect.succeed(decision));
    return Effect.gen(function* () {
      const admission = yield* NablaAdmission.NablaAdmission;
      const switchTo = admission.admitModelSwitch({
        loadThread: Effect.succeed({ thread }),
        run: runOn(claude),
        instanceId: claude,
        modelSelection: { instanceId: claude, model: "claude-haiku-5-5" },
      });

      expect(yield* switchTo).toBe(false);
      decision = allow;
      expect(yield* switchTo).toBe(true);
      expect(requests[0]).toMatchObject({
        phase: "model.switch",
        model: "claude-haiku-5-5",
        runId,
        attemptId,
        messageId: null,
        messageCreatedBy: null,
      });
    }).pipe(Effect.provide(layer));
  });

  it.effect("asks for text generation without a run, naming a text generator's API", () => {
    const generator = ProviderInstanceId.make("openrouter");
    const { requests, layer } = makeAdmission(
      () =>
        Effect.succeed({
          decision: "refuse",
          ticket: null,
          billingClass: "metered",
          reason: { code: "metered_api_unbounded", message: "API calls are metered." },
        }),
      {
        settings: {
          textGenerators: {
            [generator]: { kind: "openaiCompatible", baseUrl: "https://openrouter.invalid/api" },
          },
        },
      },
    );
    return Effect.gen(function* () {
      const admission = yield* NablaAdmission.NablaAdmission;
      const error = yield* admission
        .admitTextGeneration({
          operation: "generateCommitMessage",
          selection: { instanceId: generator, model: "gpt-5" },
          transport: "api",
        })
        .pipe(Effect.flip);

      expect(error).toMatchObject({
        _tag: "TextGenerationError",
        operation: "generateCommitMessage",
        detail: "API calls are metered.",
      });
      expect(requests).toEqual([
        expect.objectContaining({
          phase: "text.generate",
          threadId: null,
          runId: null,
          attemptId: null,
          runtimeMode: null,
          driver: "openaiCompatible",
          transport: "api",
          endpoint: null,
          threadCreatedBy: null,
          messageId: null,
          messageCreatedBy: null,
          subagent: false,
        }),
      ]);
    }).pipe(Effect.provide(layer));
  });
});

describe("NablaAdmission local transport", () => {
  it.effect("sends Local Models and loopback text generators as local calls with their URL", () => {
    const local = ProviderInstanceId.make("localModel");
    const auto = ProviderInstanceId.make("localModel-auto");
    const ollama = ProviderInstanceId.make("ollama");
    const remote = ProviderInstanceId.make("openrouter");
    const { requests, layer } = makeAdmission(() => Effect.succeed(allow), {
      settings: {
        providerInstances: {
          [local]: {
            driver: ProviderDriverKind.make("localModel"),
            config: { baseUrl: "http://127.0.0.1:1234/v1" },
          },
          [auto]: { driver: ProviderDriverKind.make("localModel") },
        },
        textGenerators: {
          [ollama]: { kind: "openaiCompatible", baseUrl: "http://127.0.0.1:11434/v1" },
          [remote]: { kind: "openaiCompatible", baseUrl: "https://openrouter.invalid/api" },
        },
      },
    });
    return Effect.gen(function* () {
      const admission = yield* NablaAdmission.NablaAdmission;
      yield* admission.admitTurnStart({
        thread,
        run: runOn(local),
        attemptId,
        message,
        runtimePolicy,
      });
      yield* admission.admitTurnStart({
        thread,
        run: runOn(auto),
        attemptId,
        message,
        runtimePolicy,
      });
      const text = (instanceId: ProviderInstanceId, endpoint?: string) =>
        admission.admitTextGeneration({
          operation: "testTextGenerator",
          selection: { instanceId, model: "qwen3:4b" },
          transport: "api",
          ...(endpoint === undefined ? {} : { endpoint }),
        });
      yield* text(ollama);
      yield* text(remote);
      // The add dialog tests a URL that is not saved yet: the URL it names decides.
      yield* text(ProviderInstanceId.make("draft"), "http://localhost:1234/v1");
      yield* text(ollama, "https://api.example.invalid/v1");

      expect(requests.map((request) => [request.transport, request.endpoint])).toEqual([
        ["local", "http://127.0.0.1:1234/v1"],
        ["local", null],
        ["local", "http://127.0.0.1:11434/v1"],
        ["api", null],
        ["local", "http://localhost:1234/v1"],
        ["api", null],
      ]);
    }).pipe(Effect.provide(layer));
  });

  it.effect("sends an Antigravity turn on a sign-in that bills usage as metered (D320)", () => {
    const instance = (authMethod?: unknown) => ({
      driver: ProviderDriverKind.make("antigravity"),
      config: {
        ...(authMethod === undefined ? {} : { authMethod }),
        gcpProject: "billing-project",
        gcpLocation: "us-central1",
      },
    });
    const methods = {
      "agy-default": undefined,
      "agy-personal": "oauth-personal",
      "agy-business": "oauth-business",
      "agy-key": "gemini-api-key",
      "agy-platform": "agent-platform",
      "agy-unknown": "vertex-express",
    } as const;
    const ids = Object.keys(methods).map((id) => ProviderInstanceId.make(id));
    const { requests, layer } = makeAdmission(
      (request) =>
        Effect.succeed(
          request.transport === "api"
            ? {
                decision: "refuse",
                ticket: null,
                billingClass: "metered",
                reason: { code: "metered_api_unbounded", message: "API calls are metered." },
              }
            : allow,
        ),
      {
        settings: {
          providerInstances: Object.fromEntries(
            Object.entries(methods).map(([id, method]) => [id, instance(method)]),
          ),
        },
      },
    );
    return Effect.gen(function* () {
      const admission = yield* NablaAdmission.NablaAdmission;
      const refused = [];
      for (const id of ids) {
        const outcome = yield* admission
          .admitTurnStart({ thread, run: runOn(id), attemptId, message, runtimePolicy })
          .pipe(Effect.flip, Effect.option);
        if (outcome._tag === "Some") refused.push(id);
      }
      expect(requests.map((request) => [request.instanceId, request.transport])).toEqual([
        ["agy-default", "cli"],
        ["agy-personal", "cli"],
        ["agy-business", "cli"],
        ["agy-key", "api"],
        ["agy-platform", "api"],
        ["agy-unknown", "api"],
      ]);
      expect(refused).toEqual(["agy-key", "agy-platform", "agy-unknown"]);
    }).pipe(Effect.provide(layer));
  });
});

describe("NablaRuntime.layerAdmission", () => {
  it.effect("is the real door, which refuses while Nabla is not configured", () =>
    Effect.gen(function* () {
      const { layerAdmission, layerServices } = yield* Effect.promise(() => import("./runtime.ts"));
      const refusal = yield* Effect.gen(function* () {
        const admission = yield* NablaAdmission.NablaAdmission;
        // The same services hold the real look at a folder: without Nabla's word nothing is trusted.
        const folders = yield* NablaFolderTrust.NablaFolderTrust;
        expect(yield* folders.answerFor("/workspace")).toEqual({ agents: {}, roots: [] });
        expect(folders.unread(runtimePolicy).folderTrust).toEqual({ agents: {}, roots: [] });
        return yield* admission
          .admitTurnStart({ thread, run: runOn(claude), attemptId, message, runtimePolicy })
          .pipe(Effect.flip);
      }).pipe(
        Effect.provide(
          layerAdmission.pipe(
            Layer.provideMerge(layerServices),
            Layer.provide(ServerSettings.layerTest()),
            Layer.provide(
              Layer.succeed(
                HttpClient.HttpClient,
                HttpClient.make(() => Effect.never),
              ),
            ),
            Layer.provide(
              ServerConfig.layerTest(process.cwd(), { prefix: "nabla-engine-nabla-door-" }),
            ),
          ),
        ),
      );
      expect(refusal).toMatchObject({ code: "nabla_not_configured" });
    }).pipe(Effect.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer))),
  );
});
