import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import {
  AuthOrchestrationReadScope,
  NablaAgentsSnapshot,
  NablaInstanceId,
  ProviderDriverKind,
  ProviderInstanceId,
  WS_METHODS,
  WsRpcGroup,
  MessageId,
  type NablaAdmissionRequest,
  type NablaAgentsResponse,
  type NablaEngineAgent,
  type OrchestrationV2AppThread,
  type OrchestrationV2ConversationMessage,
  type ProviderInstanceMutation,
  RunAttemptId,
  RunId,
  ServerSettingsError,
  ThreadId,
} from "@nabla-engine/contracts";
import * as Context from "effect/Context";
import * as Deferred from "effect/Deferred";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Path from "effect/Path";
import * as Queue from "effect/Queue";
import * as Schema from "effect/Schema";
import * as Stream from "effect/Stream";
import * as RpcTest from "effect/rpc/RpcTest";
import * as TestClock from "effect/testing/TestClock";
import { describe } from "vite-plus/test";

import * as RpcAuthorization from "../auth/RpcAuthorization.ts";
import { RPC_REQUIRED_SCOPES, requiredScopeForRpcMethod } from "../auth/RpcAuthorization.ts";
import * as ServerConfig from "../config.ts";
import * as CodexInstallation from "../provider/CodexInstallation.ts";
import * as ServerSettings from "../serverSettings.ts";
import * as NablaAdmission from "./NablaAdmission.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import * as NablaAgentOverlayResolver from "./NablaAgentOverlayResolver.ts";
import * as NablaAgentRegistry from "./NablaAgentRegistry.ts";
import * as NablaConfig from "./NablaConfig.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";
import * as NablaThreadLaunches from "./NablaThreadLaunches.ts";

// A fixture, not a real key: no engine write may carry it anywhere.
const ENV_SECRET = "sk-ant-fixture-9c2e";
const claudeAgent = ProviderInstanceId.make("claudeAgent");
const codex = ProviderInstanceId.make("codex");
const reviewerId = NablaInstanceId.make("nabla-code_reviewer");
const writerId = NablaInstanceId.make("nabla-writer");

const agent = (overrides: Partial<NablaEngineAgent> = {}): NablaEngineAgent => ({
  agentId: "code_reviewer",
  instanceId: reviewerId,
  name: "Code reviewer",
  description: "Reviews diffs for correctness",
  accentColor: "#7c5cff",
  baseDriver: "claudeAgent",
  homePath: "C:/Users/me/.claude-work",
  model: "claude-sonnet-5-5",
  allowedModels: ["claude-sonnet-5-5"],
  effort: "high",
  runtimeModeCeiling: "auto-accept-edits",
  delegatable: false,
  enabled: true,
  builtIn: false,
  revision: 3,
  refusal: null,
  ...overrides,
});
const writer = agent({
  agentId: "writer",
  instanceId: writerId,
  name: "Writer",
  accentColor: null,
  homePath: null,
});

/** The user's own instances: a configured Claude default with a secret in its environment. */
const userInstances = {
  [claudeAgent]: {
    driver: ProviderDriverKind.make("claudeAgent"),
    enabled: false,
    environment: [{ name: "ANTHROPIC_API_KEY", value: ENV_SECRET, sensitive: true }],
    config: { binaryPath: "C:/tools/claude.exe", launchArgs: "--chrome" },
  },
  [codex]: { driver: ProviderDriverKind.make("codex"), displayName: "Work Codex" },
};

const configuredNabla = (configured = true) =>
  Layer.succeed(
    NablaConfig.NablaConfig,
    NablaConfig.NablaConfig.of({
      configured,
      controlPlaneUrl: configured ? "http://127.0.0.1:8100" : undefined,
      connectionId: "chat-engine",
      connectionKeyFile: configured ? "C:/nabla/engine.key" : undefined,
      agentPollInterval: Duration.seconds(10),
      embedSecretFile: undefined,
      frameAncestors: [],
      engineInstance: undefined,
    }),
  );

type InstanceOverrides = NonNullable<
  Parameters<typeof ServerSettings.layerTest>[0]
>["providerInstances"];

/** A fake Nabla whose `/agents` answer a test changes between polls; `polls` takes one per call. */
const makeHarness = Effect.fn(function* (providerInstances: InstanceOverrides = userInstances) {
  const state: {
    answer: NablaAgentsResponse | NablaControlPlane.NablaControlPlaneError;
    /** Runs before each write to the settings. */
    beforeWrite: Effect.Effect<void, ServerSettingsError>;
  } = {
    answer: { revision: "r1", agents: [], installed: [] },
    beforeWrite: Effect.void,
  };
  const polls = yield* Queue.unbounded<void>();
  const writes: Array<ProviderInstanceMutation> = [];
  const asked: Array<NablaAdmissionRequest> = [];
  const controlPlane = Layer.mock(NablaControlPlane.NablaControlPlane)({
    admit: (request) =>
      Effect.sync(() => {
        asked.push(request);
        return { decision: "allow", ticket: "t", billingClass: "subscription", reason: null };
      }),
    listAgents: () =>
      Queue.offer(polls, undefined).pipe(
        Effect.andThen(
          Effect.suspend(() => {
            const answer = state.answer;
            return "agents" in answer ? Effect.succeed(answer) : Effect.fail(answer);
          }),
        ),
      ),
  });
  const settings = Layer.effect(
    ServerSettings.ServerSettingsService,
    Effect.gen(function* () {
      const inner = yield* ServerSettings.ServerSettingsService;
      return ServerSettings.ServerSettingsService.of({
        ...inner,
        updateProviderInstance: (mutation, patch) =>
          Effect.sync(() => writes.push(mutation)).pipe(
            Effect.andThen(Effect.suspend(() => state.beforeWrite)),
            Effect.andThen(inner.updateProviderInstance(mutation, patch)),
          ),
      });
    }),
  ).pipe(Layer.provide(ServerSettings.layerTest({ providerInstances })));
  const services = Layer.mergeAll(
    controlPlane,
    settings,
    NablaAgentDirectory.layer,
    ServerConfig.layerTest(process.cwd(), { prefix: "nabla-engine-nabla-registry-" }),
  ).pipe(Layer.provideMerge(NodeServices.layer));
  return { state, polls, writes, asked, services };
});

const reviewerInstance = {
  driver: "claudeAgent",
  displayName: "Code reviewer",
  accentColor: "#7c5cff",
  enabled: true,
  config: {
    binaryPath: "C:/tools/claude.exe",
    launchArgs: "--chrome",
    homePath: "C:/Users/me/.claude-work",
  },
};

const readManifest = Effect.gen(function* () {
  const fileSystem = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const { stateDir } = yield* ServerConfig.ServerConfig;
  return JSON.parse(
    yield* fileSystem.readFileString(path.join(stateDir, "nabla-agent-instances.json")),
  ) as unknown;
});

describe("NablaAgentRegistry", () => {
  it.effect("publishes one team and resolves both conversation ids to the actual Core lead", () =>
    Effect.gen(function* () {
      const { state, services } = yield* makeHarness();
      yield* Effect.gen(function* () {
        const registry = yield* NablaAgentRegistry.make;
        const directory = yield* NablaAgentDirectory.NablaAgentDirectory;
        const current = NablaInstanceId.make("nabla-team--review");
        const legacy = NablaInstanceId.make("nabla-squad--review");
        for (const instanceId of [legacy, current]) {
          const lead = agent({
            kind: "team",
            agentId: instanceId.slice(6),
            instanceId,
            teamId: "review",
            profile_icon: "terminal",
            profile_color: "blue",
            profile_head: "console",
          });
          expect(NablaAgentDirectory.agentInstances(lead)).toEqual([
            { ...lead, instanceId: current, agentId: "team--review" },
            { ...lead, instanceId: legacy, agentId: "squad--review" },
          ]);
          state.answer = { revision: instanceId, agents: [lead], installed: [] };
          yield* registry.sync;
          const settings = yield* (yield* ServerSettings.ServerSettingsService).getSettings;
          expect(settings.providerInstances[current]).toEqual(reviewerInstance);
          expect(settings.providerInstances[legacy]).toEqual(reviewerInstance);
          for (const id of [current, legacy]) {
            expect(Option.getOrNull(yield* directory.lookup(id))).toEqual(lead);
          }
          const shown = yield* Stream.runHead(NablaAgentRegistry.subscribeAgents);
          expect(Option.getOrThrow(shown).agents).toEqual([
            { ...lead, instanceId: current, agentId: "team--review" },
          ]);
        }
        state.answer = { revision: "gone", agents: [], installed: [] };
        yield* registry.sync;
        expect(Option.isNone(yield* directory.lookup(legacy))).toBe(true);
        expect(yield* readManifest).toEqual({ version: 1, instanceIds: [] });
      }).pipe(Effect.provide(services));
    }),
  );

  it.effect("registers enabled agents like Settings does, without the user's environment", () =>
    Effect.gen(function* () {
      const { state, services } = yield* makeHarness();
      yield* Effect.gen(function* () {
        const registry = yield* NablaAgentRegistry.make;
        const listed = { revision: "r1", agents: [agent(), writer], installed: [] };
        state.answer = listed;
        yield* registry.sync;

        const settings = yield* (yield* ServerSettings.ServerSettingsService).getSettings;
        expect(settings.providerInstances[reviewerId]).toEqual(reviewerInstance);
        expect(settings.providerInstances[writerId]).toEqual({
          driver: "claudeAgent",
          displayName: "Writer",
          enabled: true,
          config: { binaryPath: "C:/tools/claude.exe", launchArgs: "--chrome" },
        });
        // Only the nabla-* instances are new; the user's own stay exactly as they were.
        expect(settings.providerInstances[claudeAgent]).toEqual(userInstances[claudeAgent]);
        expect(settings.providerInstances[codex]).toEqual(userInstances[codex]);
        const written = JSON.stringify([
          settings.providerInstances[reviewerId],
          settings.providerInstances[writerId],
        ]);
        expect(written).not.toContain(ENV_SECRET);
        expect(written).not.toContain("environment");
        expect(yield* readManifest).toEqual({ version: 1, instanceIds: [reviewerId, writerId] });
        expect(yield* (yield* NablaAgentDirectory.NablaAgentDirectory).snapshot).toEqual(listed);
      }).pipe(Effect.provide(services));
    }),
  );

  it.effect("publishes Agent Hub's installed agents for the picker and never registers them", () =>
    Effect.gen(function* () {
      const { state, writes, services } = yield* makeHarness();
      yield* Effect.gen(function* () {
        const opencode = ProviderInstanceId.make("opencode");
        const listed = {
          revision: "r1",
          agents: [],
          installed: [
            {
              agentId: "codex",
              name: "Codex",
              instanceId: codex,
              driver: ProviderDriverKind.make("codex"),
              refusal: null,
            },
            {
              agentId: "opencode",
              name: "OpenCode",
              instanceId: opencode,
              driver: ProviderDriverKind.make("opencode"),
              refusal: null,
            },
          ],
        };
        // What can be connected goes to no client: it would send every one a list at each change.
        state.answer = { ...listed, connectable: [] };
        yield* (yield* NablaAgentRegistry.make).sync;

        expect(yield* (yield* NablaAgentDirectory.NablaAgentDirectory).snapshot).toEqual(listed);
        // A pick selects the engine's own instance; the registry neither creates nor changes one.
        expect(writes).toEqual([]);
        const settings = yield* (yield* ServerSettings.ServerSettingsService).getSettings;
        expect(Object.hasOwn(settings.providerInstances, opencode)).toBe(false);
        expect(settings.providerInstances[codex]).toEqual(userInstances[codex]);
      }).pipe(Effect.provide(services));
    }),
  );

  it.effect("drops the user's launch arguments that would override an agent's limits", () =>
    Effect.gen(function* () {
      const { state, services } = yield* makeHarness({
        [claudeAgent]: {
          driver: ProviderDriverKind.make("claudeAgent"),
          config: {
            launchArgs:
              "--chrome --permission-mode bypassPermissions --dangerously-skip-permissions --allowedTools Bash --model opus --settings ./s.json --mcp-config m.json --strict-mcp-config --append-system-prompt hi --add-dir /shared",
          },
        },
        [codex]: {
          driver: ProviderDriverKind.make("codex"),
          config: { homePath: "~/.codex", launchArgs: "-c sandbox_mode=danger-full-access" },
        },
      });
      yield* Effect.gen(function* () {
        const registry = yield* NablaAgentRegistry.make;
        const coder = agent({
          agentId: "coder",
          instanceId: NablaInstanceId.make("nabla-coder"),
          name: "Coder",
          baseDriver: "codex",
          homePath: null,
        });
        state.answer = { revision: "r1", agents: [writer, coder], installed: [] };
        yield* registry.sync;

        const instances = (yield* (yield* ServerSettings.ServerSettingsService).getSettings)
          .providerInstances;
        expect(instances[writerId]?.config).toEqual({ launchArgs: "--chrome" });
        expect(instances[NablaInstanceId.make("nabla-coder")]?.config).toEqual({
          homePath: "~/.codex",
        });
        // The user's own instances keep every argument.
        expect(instances[claudeAgent]?.config).toMatchObject({
          launchArgs: expect.stringContaining("--permission-mode bypassPermissions"),
        });
      }).pipe(Effect.provide(services));
    }),
  );

  it.effect("follows renames and removes what is disabled, refused or gone", () =>
    Effect.gen(function* () {
      const { state, services } = yield* makeHarness();
      yield* Effect.gen(function* () {
        const registry = yield* NablaAgentRegistry.make;
        const serverSettings = yield* ServerSettings.ServerSettingsService;
        const designer = agent({
          agentId: "designer",
          instanceId: NablaInstanceId.make("nabla-designer"),
          name: "Designer",
        });
        state.answer = { revision: "r1", agents: [agent(), writer, designer], installed: [] };
        yield* registry.sync;

        state.answer = {
          revision: "r2",
          agents: [
            agent({ name: "Strict reviewer", revision: 4 }),
            { ...writer, enabled: false },
            { ...designer, refusal: { code: "isolated_harness", message: "Runs isolated." } },
          ],
          installed: [],
        };
        yield* registry.sync;
        const afterChanges = (yield* serverSettings.getSettings).providerInstances;
        expect(afterChanges[reviewerId]?.displayName).toBe("Strict reviewer");
        expect(Object.keys(afterChanges).toSorted()).toEqual([claudeAgent, codex, reviewerId]);

        state.answer = { revision: "r3", agents: [], installed: [] };
        yield* registry.sync;
        expect(Object.keys((yield* serverSettings.getSettings).providerInstances)).toEqual([
          claudeAgent,
          codex,
        ]);
        expect(yield* readManifest).toEqual({ version: 1, instanceIds: [] });
      }).pipe(Effect.provide(services));
    }),
  );

  it.effect("writes nothing again after a restart with the same list", () =>
    Effect.gen(function* () {
      const { state, writes, services } = yield* makeHarness();
      yield* Effect.gen(function* () {
        state.answer = { revision: "r1", agents: [agent(), writer], installed: [] };
        yield* (yield* NablaAgentRegistry.make).sync;
        expect(writes).toHaveLength(2);

        const restarted = yield* NablaAgentRegistry.make;
        yield* restarted.sync;
        yield* restarted.sync;
        expect(writes).toHaveLength(2);
      }).pipe(Effect.provide(services));
    }),
  );

  it.effect("never touches a nabla-* instance it did not create", () =>
    Effect.gen(function* () {
      const { state, writes, services } = yield* makeHarness();
      const own = {
        driver: ProviderDriverKind.make("codex"),
        displayName: "Hand-made",
      };
      yield* Effect.gen(function* () {
        const serverSettings = yield* ServerSettings.ServerSettingsService;
        yield* serverSettings.updateProviderInstance({
          operation: "upsert",
          instanceId: reviewerId,
          instance: own,
        });
        writes.length = 0;
        const registry = yield* NablaAgentRegistry.make;
        state.answer = { revision: "r1", agents: [agent()], installed: [] };
        yield* registry.sync;
        state.answer = { revision: "r2", agents: [], installed: [] };
        yield* registry.sync;

        expect(writes).toEqual([]);
        expect((yield* serverSettings.getSettings).providerInstances[reviewerId]).toEqual(own);
      }).pipe(Effect.provide(services));
    }),
  );

  it.effect("keeps the last good list and instances while Nabla cannot answer", () =>
    Effect.gen(function* () {
      const { state, writes, services } = yield* makeHarness();
      yield* Effect.gen(function* () {
        const registry = yield* NablaAgentRegistry.make;
        const listed = { revision: "r1", agents: [agent()], installed: [] };
        state.answer = listed;
        yield* registry.sync;

        state.answer = new NablaControlPlane.NablaControlPlaneUnreachableError({
          operation: "listAgents",
          reason: "timeout",
        });
        yield* registry.sync;
        state.answer = new NablaControlPlane.NablaControlPlaneHttpError({
          operation: "listAgents",
          status: 503,
          code: "unavailable",
          message: "Nabla is restarting.",
        });
        yield* registry.sync;

        expect(writes).toHaveLength(1);
        expect(yield* (yield* NablaAgentDirectory.NablaAgentDirectory).snapshot).toEqual(listed);
        expect(
          (yield* (yield* ServerSettings.ServerSettingsService).getSettings).providerInstances[
            reviewerId
          ],
        ).toEqual(reviewerInstance);
      }).pipe(Effect.provide(services));
    }),
  );

  it.effect(
    "refuses the listed agents after a long outage and drops them when Nabla turns the engine away",
    () =>
      Effect.gen(function* () {
        const { state, services } = yield* makeHarness();
        yield* Effect.gen(function* () {
          const registry = yield* NablaAgentRegistry.make;
          const directory = yield* NablaAgentDirectory.NablaAgentDirectory;
          const instances = Effect.map(
            (yield* ServerSettings.ServerSettingsService).getSettings,
            (settings) => settings.providerInstances,
          );
          const listed = { revision: "r1", agents: [agent()], installed: [] };
          state.answer = listed;
          yield* registry.sync;

          state.answer = new NablaControlPlane.NablaControlPlaneUnreachableError({
            operation: "listAgents",
            reason: "timeout",
          });
          for (let poll = 1; poll < NablaAgentRegistry.STALE_READ_LIMIT; poll += 1) {
            yield* registry.sync;
          }
          expect(yield* directory.snapshot).toEqual(listed);
          yield* registry.sync;
          const stale = yield* directory.snapshot;
          expect(stale.revision).not.toBe("r1");
          expect(stale.agents.map((entry) => entry.refusal?.code)).toEqual(["nabla_unreachable"]);
          // Still registered: Nabla may answer again on the next poll.
          expect((yield* instances)[reviewerId]).toEqual(reviewerInstance);
          yield* registry.sync;
          expect(yield* directory.snapshot).toEqual(stale);

          state.answer = listed;
          yield* registry.sync;
          expect(yield* directory.snapshot).toEqual(listed);

          state.answer = new NablaControlPlane.NablaControlPlaneHttpError({
            operation: "listAgents",
            status: 403,
            code: "forbidden",
            message: "This engine's access was revoked.",
          });
          yield* registry.sync;
          expect((yield* directory.snapshot).agents.map((entry) => entry.refusal?.code)).toEqual([
            "nabla_refused",
          ]);
          expect(Object.hasOwn(yield* instances, reviewerId)).toBe(false);
        }).pipe(Effect.provide(services));
      }),
  );

  describe("the first list after a start", () => {
    const listed = { revision: "r1", agents: [agent()], installed: [] };
    const isListed = NablaAgentDirectory.NablaAgentDirectory.use((directory) =>
      Effect.map(directory.snapshot, NablaAgentDirectory.hasListed),
    );
    const savedReviewer = ServerSettings.ServerSettingsService.use((settings) =>
      Effect.map(settings.getSettings, ({ providerInstances }) => providerInstances[reviewerId]),
    );
    const threadId = ThreadId.make("thread-first-list");
    const start: NablaAdmission.NablaAdmissionEntrance = {
      phase: "turn.start",
      transport: "cli",
      instanceId: reviewerId,
      model: "claude-sonnet-5-5",
      runtimeMode: "auto-accept-edits",
      thread: {
        id: threadId,
        createdBy: "user",
        creationSource: "web",
        runtimeMode: "auto-accept-edits",
        lineage: { parentThreadId: null, relationshipToParent: null, rootThreadId: threadId },
      } as unknown as OrchestrationV2AppThread,
      runId: RunId.make("run-first-list"),
      attemptId: RunAttemptId.make("attempt-first-list"),
      message: {
        id: MessageId.make("message-first-list"),
        createdBy: "user",
        creationSource: "web",
      } as unknown as OrchestrationV2ConversationMessage,
    };

    it.effect.each([
      { was: "account", driver: "claudeAgent", config: { homePath: "C:/Users/me/.claude-old" } },
      { was: "provider", driver: "codex", config: { homePath: "C:/Users/me/.codex-old" } },
    ])("a turn that waits for it starts on the agent's new $was", ({ driver, config }) =>
      Effect.gen(function* () {
        const { state, asked, services } = yield* makeHarness({
          ...userInstances,
          [reviewerId]: { driver: ProviderDriverKind.make(driver), enabled: true, config },
        });
        const layer = NablaAdmission.layer.pipe(
          Layer.provideMerge(NablaAgentOverlayResolver.layer),
          Layer.provideMerge(
            Layer.mock(NablaThreadLaunches.NablaThreadLaunches)({
              lookup: () => Effect.succeed({ _tag: "none" as const }),
            }),
          ),
          Layer.provideMerge(services),
        );
        yield* Effect.gen(function* () {
          // The registry made this instance the last time the engine ran.
          const fileSystem = yield* FileSystem.FileSystem;
          const path = yield* Path.Path;
          const { stateDir } = yield* ServerConfig.ServerConfig;
          yield* fileSystem.writeFileString(
            path.join(stateDir, "nabla-agent-instances.json"),
            JSON.stringify({ version: 1, instanceIds: [reviewerId] }),
          );
          const registry = yield* NablaAgentRegistry.make;
          const admission = yield* NablaAdmission.NablaAdmission;
          state.answer = listed;
          const pending = yield* admission.admit(start).pipe(Effect.forkChild);
          yield* TestClock.adjust("1 second");
          expect(asked).toEqual([]);
          yield* registry.sync;
          yield* Fiber.join(pending);
          expect(asked).toMatchObject([
            {
              agentId: "code_reviewer",
              driver: "claudeAgent",
              homePath: "C:/Users/me/.claude-work",
            },
          ]);
        }).pipe(Effect.provide(layer));
      }),
    );

    it.effect("comes after 3 seconds while the agents are still being registered", () =>
      Effect.gen(function* () {
        const { state, services } = yield* makeHarness();
        yield* Effect.gen(function* () {
          const registry = yield* NablaAgentRegistry.make;
          const writing = yield* Deferred.make<void>();
          const written = yield* Deferred.make<void>();
          state.answer = listed;
          state.beforeWrite = Deferred.succeed(writing, undefined).pipe(
            Effect.andThen(Deferred.await(written)),
          );
          const syncing = yield* registry.sync.pipe(Effect.forkChild);
          yield* Deferred.await(writing);
          yield* TestClock.adjust("2999 millis");
          expect(yield* isListed).toBe(false);
          yield* TestClock.adjust("1 millis");
          expect(yield* isListed).toBe(true);
          expect(yield* savedReviewer).toBeUndefined();
          yield* Deferred.succeed(written, undefined);
          yield* Fiber.join(syncing);
          expect(yield* savedReviewer).toEqual(reviewerInstance);
        }).pipe(Effect.provide(services));
      }),
    );

    it.effect("comes even if the agents cannot be registered", () =>
      Effect.gen(function* () {
        const { state, services } = yield* makeHarness();
        yield* Effect.gen(function* () {
          const registry = yield* NablaAgentRegistry.make;
          state.answer = listed;
          state.beforeWrite = Effect.fail(
            new ServerSettingsError({ settingsPath: "settings.json", operation: "write-file" }),
          );
          yield* registry.sync;
          expect(yield* isListed).toBe(true);
          expect(yield* savedReviewer).toBeUndefined();
        }).pipe(Effect.provide(services));
      }),
    );

    it.effect("is the only one that waits for the registration", () =>
      Effect.gen(function* () {
        const { state, services } = yield* makeHarness();
        yield* Effect.gen(function* () {
          const registry = yield* NablaAgentRegistry.make;
          const directory = yield* NablaAgentDirectory.NablaAgentDirectory;
          const during: Array<string> = [];
          state.beforeWrite = Effect.map(directory.snapshot, ({ revision }) => {
            during.push(revision);
          });
          state.answer = listed;
          yield* registry.sync;
          state.answer = { revision: "r2", agents: [agent({ name: "Reviewer" })], installed: [] };
          yield* registry.sync;
          expect(during).toEqual(["", "r2"]);
        }).pipe(Effect.provide(services));
      }),
    );
  });

  describe("on a Codex base", () => {
    const codexAgent = (overrides: Partial<NablaEngineAgent> = {}) =>
      agent({
        agentId: "builder",
        instanceId: NablaInstanceId.make("nabla-builder"),
        name: "Builder",
        baseDriver: "codex",
        homePath: null,
        model: "gpt-5.4",
        allowedModels: ["gpt-5.4"],
        ...overrides,
      });
    const builderId = NablaInstanceId.make("nabla-builder");
    const codexDefault = (config: Record<string, unknown>) => ({
      ...userInstances,
      [codex]: {
        driver: ProviderDriverKind.make("codex"),
        environment: [{ name: "OPENAI_API_KEY", value: ENV_SECRET, sensitive: true }],
        config,
      },
    });
    const sharedHome = {
      binaryPath: "C:/tools/codex.exe",
      homePath: "C:/Users/me/.codex",
      shadowHomePath: "C:/Users/me/.codex-personal",
      launchArgs: "-c model_verbosity=low",
    };

    it.effect("shares the default instance's home and account when the agent names none", () =>
      Effect.gen(function* () {
        const { state, services } = yield* makeHarness(codexDefault(sharedHome));
        yield* Effect.gen(function* () {
          state.answer = { revision: "r1", agents: [codexAgent()], installed: [] };
          yield* (yield* NablaAgentRegistry.make).sync;

          const instances = (yield* (yield* ServerSettings.ServerSettingsService).getSettings)
            .providerInstances;
          // Every Codex launch argument is dropped: each one can raise what Nabla allows.
          const { launchArgs: _launchArgs, ...sharedHomeWithoutLaunchArgs } = sharedHome;
          expect(instances[builderId]).toEqual({
            driver: "codex",
            displayName: "Builder",
            accentColor: "#7c5cff",
            enabled: true,
            config: sharedHomeWithoutLaunchArgs,
          });
          expect(JSON.stringify(instances[builderId])).not.toContain(ENV_SECRET);
        }).pipe(Effect.provide(services));
      }),
    );

    it.effect("runs an agent with its own account home directly on it, without a shadow", () =>
      Effect.gen(function* () {
        const { state, services } = yield* makeHarness(codexDefault(sharedHome));
        yield* Effect.gen(function* () {
          state.answer = {
            revision: "r1",
            agents: [codexAgent({ homePath: "C:/Users/me/.codex-work" })],
            installed: [],
          };
          yield* (yield* NablaAgentRegistry.make).sync;

          const instances = (yield* (yield* ServerSettings.ServerSettingsService).getSettings)
            .providerInstances;
          // The default's shadow home would be relinked onto the work home if it were kept.
          expect(instances[builderId]?.config).toEqual({
            binaryPath: "C:/tools/codex.exe",
            homePath: "C:/Users/me/.codex-work",
          });
          expect(instances[codex]).toEqual(codexDefault(sharedHome)[codex]);
        }).pipe(Effect.provide(services));
      }),
    );

    it.effect("lists a built-in agent's bound model among its instance's custom models", () =>
      Effect.gen(function* () {
        // Del's model is a name only Nabla's relay serves, so Codex's own list lacks it.
        const withCustom = {
          ...sharedHome,
          customModels: ["gpt-5.4", { slug: "kept", name: "Kept" }],
        };
        const { state, services } = yield* makeHarness(codexDefault(withCustom));
        const del = codexAgent({
          agentId: "del",
          instanceId: NablaInstanceId.make("nabla-del"),
          builtIn: true,
          homePath: "C:/nabla-data/config/engine/del-codex",
          model: "relay-model",
          allowedModels: ["relay-model"],
          effort: null,
        });
        yield* Effect.gen(function* () {
          state.answer = {
            revision: "r1",
            agents: [del, codexAgent({ allowedModels: ["gpt-5.5"] })],
            installed: [],
          };
          yield* (yield* NablaAgentRegistry.make).sync;

          const instances = (yield* (yield* ServerSettings.ServerSettingsService).getSettings)
            .providerInstances;
          expect(instances[del.instanceId]?.config).toEqual({
            binaryPath: "C:/tools/codex.exe",
            homePath: "C:/nabla-data/config/engine/del-codex",
            customModels: ["gpt-5.4", { slug: "kept", name: "Kept" }, "relay-model"],
          });
          // A roster agent picks among the models Codex lists: nothing is added for it.
          expect(
            (instances[builderId]?.config as { customModels?: unknown } | undefined)?.customModels,
          ).toEqual(["gpt-5.4", { slug: "kept", name: "Kept" }]);
        }).pipe(Effect.provide(services));
      }),
    );

    it.effect("keeps an agent off a managed default, whose sign-in it cannot share", () =>
      Effect.gen(function* () {
        const managed = { setupMode: "managed", homePath: "", shadowHomePath: "" };
        const { state, writes, services } = yield* makeHarness(codexDefault(managed));
        const worker = codexAgent({
          agentId: "worker",
          instanceId: NablaInstanceId.make("nabla-worker"),
          homePath: "C:/Users/me/.codex-work",
        });
        yield* Effect.gen(function* () {
          state.answer = { revision: "r1", agents: [codexAgent(), worker], installed: [] };
          yield* (yield* NablaAgentRegistry.make).sync;

          const instances = (yield* (yield* ServerSettings.ServerSettingsService).getSettings)
            .providerInstances;
          expect(instances[builderId]).toBeUndefined();
          // An agent bound to its own account home runs Codex directly, never managed.
          expect(instances[worker.instanceId]?.config).toEqual({
            setupMode: "existing",
            homePath: "C:/Users/me/.codex-work",
          });
          expect(writes.map((write) => write.instanceId)).toEqual([worker.instanceId]);
          expect(yield* readManifest).toEqual({ version: 1, instanceIds: [worker.instanceId] });
        }).pipe(Effect.provide(services));
      }),
    );

    it.effect("runs an agent over a managed default on the Codex the installation resolves", () =>
      Effect.gen(function* () {
        const managed = { setupMode: "managed", homePath: "", shadowHomePath: "" };
        const { state, services } = yield* makeHarness(codexDefault(managed));
        const managedCodex = "C:/nabla/tools/codex/0.166.0/bin/codex.exe";
        const resolved: Array<number> = [];
        const installation = (found: boolean) =>
          Layer.mock(CodexInstallation.CodexInstallation)({
            managedDirectory: "C:/nabla/tools/codex",
            resolve: () =>
              Effect.sync(() => resolved.push(1)).pipe(
                Effect.andThen(
                  found
                    ? Effect.succeed({
                        executablePath: managedCodex,
                        source: "managed" as const,
                        version: "0.166.0",
                        managedVersionDirectory: "C:/nabla/tools/codex/0.166.0",
                      })
                    : Effect.fail(
                        new CodexInstallation.CodexInstallationError({
                          operation: "resolve",
                          detail: "Codex is not installed in Nabla. Install it to continue.",
                        }),
                      ),
                ),
              ),
          });
        const del = codexAgent({
          agentId: "del",
          instanceId: NablaInstanceId.make("nabla-del"),
          homePath: "C:/nabla/config/engine/del-codex",
          builtIn: true,
          model: "relay-model",
          allowedModels: ["relay-model"],
        });
        const instanceConfig = Effect.gen(function* () {
          yield* (yield* NablaAgentRegistry.make).sync;
          return (yield* (yield* ServerSettings.ServerSettingsService).getSettings)
            .providerInstances[del.instanceId]?.config;
        });
        state.answer = { revision: "r1", agents: [del], installed: [] };
        // Only the sign-in is per instance: a computer with only the managed Codex runs Del on it.
        expect(
          yield* instanceConfig.pipe(Effect.provide(Layer.merge(services, installation(true)))),
        ).toEqual({
          setupMode: "existing",
          binaryPath: managedCodex,
          homePath: "C:/nabla/config/engine/del-codex",
          customModels: ["relay-model"],
        });
        expect(resolved.length).toBe(1);
        // No Codex at all: the agent keeps PATH lookup, where the provider says Codex is missing.
        expect(
          yield* instanceConfig.pipe(Effect.provide(Layer.merge(services, installation(false)))),
        ).toEqual({
          setupMode: "existing",
          homePath: "C:/nabla/config/engine/del-codex",
          customModels: ["relay-model"],
        });
      }),
    );

    it.effect("asks the installation nothing when no agent runs over a managed default", () =>
      Effect.gen(function* () {
        const { state, services } = yield* makeHarness(codexDefault(sharedHome));
        const installation = Layer.mock(CodexInstallation.CodexInstallation)({
          managedDirectory: "C:/nabla/tools/codex",
          resolve: () => Effect.die("resolved without a managed default"),
        });
        state.answer = {
          revision: "r1",
          agents: [codexAgent({ homePath: "C:/Users/me/.codex-work" })],
          installed: [],
        };
        yield* Effect.gen(function* () {
          yield* (yield* NablaAgentRegistry.make).sync;
          const instances = (yield* (yield* ServerSettings.ServerSettingsService).getSettings)
            .providerInstances;
          expect(
            (instances[builderId]?.config as { binaryPath?: unknown } | undefined)?.binaryPath,
          ).toBe("C:/tools/codex.exe");
        }).pipe(Effect.provide(Layer.merge(services, installation)));
      }),
    );

    it.effect("registers no agent on a base the engine cannot run agents on", () =>
      Effect.gen(function* () {
        const { state, writes, services } = yield* makeHarness();
        yield* Effect.gen(function* () {
          // Nabla's row for an agent it cannot place on a driver, beside one naming another base.
          const unplaced = agent({
            agentId: "gemini_helper",
            instanceId: NablaInstanceId.make("nabla-gemini_helper"),
            baseDriver: null,
            refusal: { code: "unsupported_base", message: "This agent runs on Antigravity." },
          });
          const listed = {
            revision: "r1",
            agents: [unplaced, codexAgent({ baseDriver: "cursor" }), writer],
            installed: [],
          };
          state.answer = listed;
          yield* (yield* NablaAgentRegistry.make).sync;

          expect(writes.map((write) => write.instanceId)).toEqual([writerId]);
          expect(yield* (yield* NablaAgentDirectory.NablaAgentDirectory).snapshot).toEqual(listed);
        }).pipe(Effect.provide(services));
      }),
    );
  });

  it.effect("registers an Antigravity agent on the default's config, without its sign-in", () =>
    Effect.gen(function* () {
      const antigravity = ProviderInstanceId.make("antigravity");
      const { state, services } = yield* makeHarness({
        ...userInstances,
        [antigravity]: {
          driver: ProviderDriverKind.make("antigravity"),
          enabled: true,
          config: {
            authMethod: "agent-platform",
            apiKey: ENV_SECRET,
            gcpProject: "billing-project",
            gcpLocation: "us-central1",
            binaryPath: "C:/tools/agy.exe",
          },
        },
      });
      yield* Effect.gen(function* () {
        const geminiId = NablaInstanceId.make("nabla-gemini_helper");
        state.answer = {
          revision: "r1",
          agents: [
            agent({
              agentId: "gemini_helper",
              instanceId: geminiId,
              name: "Gemini helper",
              baseDriver: "antigravity",
              homePath: null,
              model: null,
              allowedModels: [],
              effort: null,
            }),
          ],
          installed: [],
        };
        yield* (yield* NablaAgentRegistry.make).sync;
        const settings = yield* (yield* ServerSettings.ServerSettingsService).getSettings;
        const registered = settings.providerInstances[geminiId];
        expect(registered?.driver).toBe("antigravity");
        // The agent signs in with its own Google account: a sign-in that bills usage never carries over.
        expect(registered?.config).toEqual({ binaryPath: "C:/tools/agy.exe" });
        expect(JSON.stringify(registered)).not.toContain(ENV_SECRET);
      }).pipe(Effect.provide(services));
    }),
  );

  it.effect("registers a local model agent on its own server and model, and on nothing else", () =>
    Effect.gen(function* () {
      const localModel = ProviderInstanceId.make("localModel");
      const { state, services } = yield* makeHarness({
        ...userInstances,
        [localModel]: {
          driver: ProviderDriverKind.make("localModel"),
          enabled: false,
          config: {
            serverKind: "lmstudio",
            baseUrl: "http://127.0.0.1:1234/v1",
            apiKey: ENV_SECRET,
            customModels: ["mine"],
          },
        },
      });
      yield* Effect.gen(function* () {
        const local = (agentId: string, overrides: Partial<NablaEngineAgent> = {}) =>
          agent({
            agentId,
            instanceId: NablaInstanceId.make(`nabla-${agentId}`),
            name: agentId,
            baseDriver: "localModel",
            homePath: null,
            serverUrl: "http://127.0.0.1:47600/published/v1/endpoints",
            model: "ep_5555555555555555",
            allowedModels: ["ep_5555555555555555"],
            effort: null,
            ...overrides,
          });
        const { serverUrl: _serverUrl, ...withoutServer } = local("no_server");
        state.answer = {
          revision: "r1",
          agents: [
            local("tickets"),
            local("no_model", { model: null, allowedModels: [] }),
            withoutServer,
            // A model on another computer is not this computer's.
            local("elsewhere", { serverUrl: "https://models.example/v1" }),
          ],
          installed: [],
        };
        yield* (yield* NablaAgentRegistry.make).sync;
        const instances = (yield* (yield* ServerSettings.ServerSettingsService).getSettings)
          .providerInstances;
        const tickets = instances[ProviderInstanceId.make("nabla-tickets")];
        expect(tickets).toMatchObject({ driver: "localModel", enabled: true });
        expect(tickets?.config).toEqual({
          serverKind: "auto",
          baseUrl: "http://127.0.0.1:47600/published/v1/endpoints",
          boundModel: "ep_5555555555555555",
        });
        expect(JSON.stringify(tickets)).not.toContain(ENV_SECRET);
        expect(Object.keys(instances).filter((id) => id.startsWith("nabla-"))).toEqual([
          "nabla-tickets",
        ]);
      }).pipe(Effect.provide(services));
    }),
  );

  it.effect("registers an agent on DeepSeek as Nabla's launcher, and tells no client of it", () =>
    Effect.gen(function* () {
      const acpRegistry = ProviderDriverKind.make("acpRegistry");
      const launch = { command: "C:/nabla/python.exe", args: ["-I", "launch.py", "dsh"] };
      const { state, services } = yield* makeHarness({
        ...userInstances,
        // What a person set up for an ACP agent of their own stays there.
        [ProviderInstanceId.make("acpRegistry")]: {
          driver: acpRegistry,
          environment: [{ name: "DEEPSEEK_API_KEY", value: ENV_SECRET, sensitive: true }],
          config: { source: "local", commandPath: "C:/tools/other.exe", customModels: ["mine"] },
        },
      });
      yield* Effect.gen(function* () {
        const onDeepSeek = (agentId: string, overrides: Partial<NablaEngineAgent> = {}) =>
          agent({
            agentId,
            instanceId: NablaInstanceId.make(`nabla-${agentId}`),
            name: agentId,
            accentColor: null,
            baseDriver: "acpRegistry",
            homePath: null,
            model: "deepseek-official/deepseek-v4-pro",
            allowedModels: ["deepseek-official/deepseek-v4-pro"],
            harness: "dsh",
            launch,
            ...overrides,
          });
        state.answer = {
          revision: "r1",
          agents: [
            onDeepSeek("bug_hunter"),
            onDeepSeek("no_launch", { launch: null }),
            onDeepSeek("no_harness", { harness: null }),
          ],
          installed: [],
        };
        yield* (yield* NablaAgentRegistry.make).sync;
        const instances = (yield* (yield* ServerSettings.ServerSettingsService).getSettings)
          .providerInstances;
        expect(instances[ProviderInstanceId.make("nabla-bug_hunter")]).toEqual({
          driver: "acpRegistry",
          displayName: "bug_hunter",
          enabled: true,
          config: {
            source: "local",
            harness: "dsh",
            commandPath: launch.command,
            commandArgs: launch.args,
          },
        });
        expect(Object.keys(instances).filter((id) => id.startsWith("nabla-"))).toEqual([
          "nabla-bug_hunter",
        ]);
        const shown = Option.getOrThrow(yield* Stream.runHead(NablaAgentRegistry.subscribeAgents));
        expect(shown.agents[0]).toMatchObject({ agentId: "bug_hunter", harness: "dsh" });
        expect(JSON.stringify(shown)).not.toContain("launch.py");
      }).pipe(Effect.provide(services));
    }),
  );

  it.effect("polls at start and on every interval, and never when Nabla is not configured", () =>
    Effect.gen(function* () {
      const configured = yield* makeHarness();
      // An unreachable Nabla keeps each poll off the disk, so the next sleep starts at once.
      configured.state.answer = new NablaControlPlane.NablaControlPlaneUnreachableError({
        operation: "listAgents",
        reason: "transport",
      });
      yield* Effect.gen(function* () {
        const directory = yield* NablaAgentDirectory.NablaAgentDirectory;
        // Nabla has listed its agents before, so a failed read waits for the next interval.
        yield* directory.replace({ revision: "r0", agents: [agent()], installed: [] });
        yield* Layer.build(NablaAgentRegistry.layer.pipe(Layer.provide(configuredNabla())));
        yield* Queue.take(configured.polls);
        yield* TestClock.adjust(Duration.seconds(9));
        expect(yield* Queue.size(configured.polls)).toBe(0);
        yield* TestClock.adjust(Duration.seconds(1));
        yield* Queue.take(configured.polls);
      }).pipe(Effect.provide(configured.services));

      const unconfigured = yield* makeHarness();
      yield* Effect.gen(function* () {
        yield* Layer.build(NablaAgentRegistry.layer.pipe(Layer.provide(configuredNabla(false))));
        yield* TestClock.adjust(Duration.seconds(30));
        expect(yield* Queue.size(unconfigured.polls)).toBe(0);
        // The clients learn that there are none instead of waiting for a list.
        const shown = yield* Stream.runHead(NablaAgentRegistry.subscribeAgents);
        expect(Option.getOrThrow(shown).agents).toEqual([]);
      }).pipe(Effect.provide(unconfigured.services));
    }),
  );

  it.effect("asks again within seconds while the first read of a busy computer fails", () =>
    Effect.gen(function* () {
      const { state, polls, services } = yield* makeHarness();
      state.answer = new NablaControlPlane.NablaControlPlaneUnreachableError({
        operation: "listAgents",
        reason: "timeout",
      });
      yield* Effect.gen(function* () {
        const directory = yield* NablaAgentDirectory.NablaAgentDirectory;
        const registry = Context.get(
          yield* Layer.build(NablaAgentRegistry.layer.pipe(Layer.provide(configuredNabla()))),
          NablaAgentRegistry.NablaAgentRegistry,
        );
        yield* Queue.take(polls);
        // Past the limit for a stale list: there is none to refuse, so the clients keep waiting.
        for (let read = 0; read < NablaAgentRegistry.STALE_READ_LIMIT; read++) {
          yield* TestClock.adjust(Duration.seconds(2));
          yield* Queue.take(polls);
        }
        expect(NablaAgentDirectory.hasListed(yield* directory.snapshot)).toBe(false);

        state.answer = { revision: "r1", agents: [agent()], installed: [] };
        yield* TestClock.adjust(Duration.seconds(2));
        yield* Queue.take(polls);
        const shown = yield* Stream.runHead(NablaAgentRegistry.subscribeAgents);
        expect(Option.getOrThrow(shown).revision).toBe("r1");
        // One poll at a time: this one waits until the poll above has written its files.
        yield* registry.sync;
      }).pipe(Effect.provide(services));
    }),
  );
});

describe("nabla.subscribeAgents", () => {
  const group = WsRpcGroup.omit(
    ...[...WsRpcGroup.requests.keys()].filter(
      (
        tag,
      ): tag is Exclude<keyof typeof RPC_REQUIRED_SCOPES, typeof WS_METHODS.nablaSubscribeAgents> =>
        tag !== WS_METHODS.nablaSubscribeAgents,
    ),
  );
  const handlers = group.toLayerHandler(
    WS_METHODS.nablaSubscribeAgents,
    () => NablaAgentRegistry.subscribeAgents,
  );

  it.effect("streams the current list and each new one, to thread readers only", () =>
    Effect.gen(function* () {
      expect(requiredScopeForRpcMethod(WS_METHODS.nablaSubscribeAgents)).toBe(
        AuthOrchestrationReadScope,
      );
      const directory = yield* NablaAgentDirectory.NablaAgentDirectory;
      yield* directory.replace({ revision: "r1", agents: [agent()], installed: [] });

      const denied = yield* RpcTest.makeClient(group).pipe(
        Effect.provide(Layer.merge(handlers, RpcAuthorization.layer([]))),
      );
      expect(
        yield* Stream.runDrain(denied[WS_METHODS.nablaSubscribeAgents]({})).pipe(Effect.flip),
      ).toMatchObject({ requiredPermission: AuthOrchestrationReadScope });

      const reader = yield* RpcTest.makeClient(group).pipe(
        Effect.provide(Layer.merge(handlers, RpcAuthorization.layer([AuthOrchestrationReadScope]))),
      );
      const received = yield* Queue.unbounded<NablaAgentsResponse>();
      yield* reader[WS_METHODS.nablaSubscribeAgents]({}).pipe(
        Stream.runForEach((snapshot) => Queue.offer(received, snapshot)),
        Effect.forkScoped,
      );
      expect((yield* Queue.take(received)).revision).toBe("r1");
      yield* directory.replace({ revision: "r2", agents: [], installed: [] });
      expect(yield* Queue.take(received)).toEqual({ revision: "r2", agents: [], installed: [] });
    }).pipe(Effect.provide(NablaAgentDirectory.layer)),
  );

  // A snapshot the contract cannot carry ends the client's subscription until its page reloads.
  const encode = Schema.encodeUnknownEffect(NablaAgentsSnapshot);

  it.effect("regression: a client that subscribes before the first list waits for it", () =>
    Effect.gen(function* () {
      const directory = yield* NablaAgentDirectory.NablaAgentDirectory;
      const received = yield* Queue.unbounded<NablaAgentsResponse>();
      yield* NablaAgentRegistry.subscribeAgents.pipe(
        Stream.mapEffect((snapshot) => encode(snapshot).pipe(Effect.as(snapshot))),
        Stream.runForEach((snapshot) => Queue.offer(received, snapshot)),
        Effect.forkScoped,
      );
      // A turn that starts meanwhile refreshes its own agent; that is no list either.
      yield* directory.refresh(agent());
      yield* TestClock.adjust(Duration.seconds(1));
      expect(yield* Queue.size(received)).toBe(0);
      yield* directory.replace({ revision: "r1", agents: [agent()], installed: [] });
      expect((yield* Queue.take(received)).revision).toBe("r1");
    }).pipe(Effect.provide(NablaAgentDirectory.layer)),
  );

  it.effect("streams an empty list a client can read where the server runs without Nabla", () =>
    Effect.gen(function* () {
      const shown = Option.getOrThrow(yield* Stream.runHead(NablaAgentRegistry.subscribeAgents));
      expect(yield* encode(shown)).toMatchObject({ agents: [], installed: [] });
    }),
  );
});
