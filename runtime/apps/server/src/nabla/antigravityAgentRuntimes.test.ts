/** Runtimes of an agent on Antigravity while a person moves or renames that agent (Nabla D848). */
import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, describe, it } from "@effect/vitest";
import {
  MessageId,
  NodeId,
  ProjectId,
  ProviderInstanceId,
  ProviderSessionId,
  RunAttemptId,
  RunId,
  ThreadId,
} from "@nabla-engine/contracts";
import * as IdAllocator from "@nabla-engine/provider-core/server/IdAllocator";
import * as McpProviderSessions from "@nabla-engine/provider-core/server/McpProviderSessions";
import * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import * as ProviderEventLoggers from "@nabla-engine/provider-core/server/ProviderEventLoggers";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import * as Scope from "effect/Scope";
import * as Stream from "effect/Stream";
import { HttpClient } from "effect/http";
import { ChildProcess, ChildProcessSpawner } from "effect/process";

import * as ServerSecretStore from "../auth/ServerSecretStore.ts";
import * as BackgroundPolicy from "../background/BackgroundPolicy.ts";
import * as ServerConfig from "../config.ts";
import * as AntigravityInstallation from "../provider/AntigravityInstallation.ts";
import { resolveAntigravityInstanceDirectories } from "../provider/antigravityAuthSupport.ts";
import { AntigravityDriver } from "../provider/Drivers/AntigravityDriver.ts";
import * as ModelManifest from "../provider/ModelManifest.ts";
import * as ProviderHostLive from "../provider/ProviderHostLive.ts";
import * as ServerSettings from "../serverSettings.ts";

const MODEL = "gemini-test-low";
const ANSWER = "The page reads well.";

const layerTest = ProviderHostLive.layer.pipe(
  Layer.provideMerge(ServerSecretStore.layer),
  Layer.provideMerge(
    ServerConfig.layerTest(process.cwd(), { prefix: "nabla-engine-antigravity-agent-" }).pipe(
      Layer.provideMerge(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)),
      Layer.provideMerge(
        Layer.succeed(
          HttpClient.HttpClient,
          HttpClient.make(() => Effect.die("Unexpected quota request")),
        ),
      ),
      Layer.provideMerge(ServerSettings.layerTest()),
      Layer.provideMerge(
        Layer.mock(BackgroundPolicy.BackgroundPolicy)({
          shouldRunScopeWork: () => Effect.succeed(false),
        }),
      ),
      Layer.provideMerge(
        Layer.succeed(
          ProviderEventLoggers.ProviderEventLoggers,
          ProviderEventLoggers.NoOpProviderEventLoggers,
        ),
      ),
      Layer.provideMerge(ModelManifest.layerTest),
      Layer.provideMerge(IdAllocator.layer),
      Layer.provideMerge(McpProviderSessions.layer),
    ),
  ),
);

/** An instance whose agy CLI is the mock agent, and the processes it has started. */
const makeInstance = Effect.fn("makeAntigravityInstance")(function* (id: string) {
  const path = yield* Path.Path;
  const spawner = yield* ChildProcessSpawner.ChildProcessSpawner;
  const mockAgentPath = yield* path.fromFileUrl(
    new URL("../../scripts/acp-mock-agent.ts", import.meta.url),
  );
  const config = yield* ServerConfig.ServerConfig;
  const instanceId = ProviderInstanceId.make(id);
  const { runtimeTemp } = yield* resolveAntigravityInstanceDirectories(config.stateDir, instanceId);
  const launches: Array<ChildProcessSpawner.ChildProcessHandle> = [];
  // No file has this name, so a mistake here can never start the agy CLI of the computer.
  const agy = {
    executablePath: path.join(config.stateDir, "agy-of-this-test"),
    harnessPath: null,
    source: "path",
    version: "1.6.4",
    managedVersionDirectory: null,
  } as const;
  const scope = yield* Scope.make();
  yield* Effect.addFinalizer(() => Scope.close(scope, Exit.void));
  const instance = yield* AntigravityDriver.create({
    instanceId,
    displayName: "Critic",
    enabled: true,
    config: AntigravityDriver.defaultConfig(),
    environment: [
      { name: "NABLAENGINE_ACP_ANTIGRAVITY", value: "1" },
      { name: "NABLAENGINE_ACP_AGENT_VERSION", value: agy.version },
      { name: "NABLAENGINE_ACP_PROMPT_DELAY_MS", value: "1500" },
      { name: "NABLAENGINE_ACP_PROMPT_RESPONSE_TEXT", value: ANSWER },
    ].map((variable) => ({ ...variable, sensitive: false })),
  }).pipe(
    Effect.provide(
      Layer.mock(AntigravityInstallation.AntigravityInstallation)({
        managedDirectory: config.stateDir,
        resolve: () => Effect.succeed(agy),
        acquire: () => Effect.succeed(agy),
      }),
    ),
    Effect.provideService(
      ChildProcessSpawner.ChildProcessSpawner,
      ChildProcessSpawner.make((command) => {
        if (command._tag !== "StandardCommand" || !command.args.includes("acp")) {
          return spawner.spawn(command);
        }
        return spawner
          .spawn(ChildProcess.make(process.execPath, [mockAgentPath], command.options))
          .pipe(Effect.tap((handle) => Effect.sync(() => launches.push(handle))));
      }),
    ),
    Effect.provideService(Scope.Scope, scope),
  );
  return { instance, launches, runtimeTemp, close: Scope.close(scope, Exit.void) };
});

/** Starts one turn in a chat of the instance, and gives what the chat reports until the turn ends. */
const startTurn = Effect.fn("startAntigravityTurn")(function* (
  instance: Effect.Success<ReturnType<typeof makeInstance>>["instance"],
) {
  const fs = yield* FileSystem.FileSystem;
  const cwd = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-engine-ag-agent-" });
  const threadId = ThreadId.make(`thread-${instance.instanceId}`);
  const modelSelection = { instanceId: instance.instanceId, model: MODEL };
  const runtimePolicy = ProviderAdapter.ProviderAdapterV2RuntimePolicy.make({
    runtimeMode: "approval-required",
    interactionMode: "default",
    cwd,
  });
  const session = yield* instance.orchestrationAdapter.openSession({
    threadId,
    providerSessionId: ProviderSessionId.make(`session-${instance.instanceId}`),
    modelSelection,
    runtimePolicy,
  });
  const providerThread = yield* session.ensureThread({ threadId, modelSelection, runtimePolicy });
  const now = yield* DateTime.now;
  yield* session
    .startTurn({
      appThread: {
        createdBy: "user",
        creationSource: "web",
        id: threadId,
        projectId: ProjectId.make("project-antigravity-agent"),
        title: "Critic",
        providerInstanceId: instance.instanceId,
        modelSelection,
        runtimeMode: "approval-required",
        interactionMode: "default",
        branch: null,
        worktreePath: cwd,
        activeProviderThreadId: providerThread.id,
        lineage: { parentThreadId: null, relationshipToParent: null, rootThreadId: threadId },
        forkedFrom: null,
        createdAt: now,
        updatedAt: now,
        archivedAt: null,
        settledOverride: null,
        settledAt: null,
        lastVisitedAt: null,
        deletedAt: null,
      },
      threadId,
      runId: RunId.make("run-antigravity-agent"),
      runOrdinal: 1,
      providerTurnOrdinal: 1,
      attemptId: RunAttemptId.make("attempt-antigravity-agent"),
      rootNodeId: NodeId.make("node-antigravity-agent"),
      providerThread,
      message: {
        createdBy: "user",
        creationSource: "web",
        messageId: MessageId.make("message-antigravity-agent"),
        text: "Read the page.",
        attachments: [],
      },
      modelSelection,
      runtimePolicy,
    })
    .pipe(Effect.forkScoped);
  yield* session.events.pipe(
    Stream.filter((event) => event.type === "provider_turn.updated"),
    Stream.runHead,
  );
  return {
    rest: session.events.pipe(
      Stream.takeUntil((event) => event.type === "turn.terminal"),
      Stream.runCollect,
    ),
  };
});

describe("an agent on Antigravity", () => {
  it.live("ends its turn on the instance it began on, and leaves no process behind", () =>
    Effect.gen(function* () {
      const agent = yield* makeInstance("nabla-critic");
      const chat = yield* Scope.make();
      const turn = yield* startTurn(agent.instance).pipe(Effect.provideService(Scope.Scope, chat));

      yield* agent.close;
      const events = yield* turn.rest;
      const terminal = events.find((event) => event.type === "turn.terminal");
      assert.equal(terminal?.type === "turn.terminal" ? terminal.status : null, "completed");
      assert.include(JSON.stringify(events), ANSWER);

      yield* Scope.close(chat, Exit.void);
      for (const launch of agent.launches) {
        yield* launch.exitCode.pipe(Effect.ignore);
        assert.isFalse(yield* launch.isRunning);
      }
    }).pipe(Effect.provide(layerTest)),
  );

  it.live("starts a turn that was on its way when its instance closed", () =>
    Effect.gen(function* () {
      const agent = yield* makeInstance("nabla-late_critic");
      yield* agent.close;
      const turn = yield* startTurn(agent.instance);
      const terminal = (yield* turn.rest).find((event) => event.type === "turn.terminal");
      assert.equal(terminal?.type === "turn.terminal" ? terminal.status : null, "completed");
    }).pipe(Effect.scoped, Effect.provide(layerTest)),
  );

  it.live("keeps the folders of that turn from the instance made next", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const before = yield* makeInstance("nabla-renamed_critic");
      const chat = yield* Scope.make();
      const turn = yield* startTurn(before.instance).pipe(Effect.provideService(Scope.Scope, chat));
      const [used] = yield* fs.readDirectory(before.runtimeTemp);
      assert.isDefined(used);

      yield* before.close;
      yield* makeInstance("nabla-renamed_critic");
      assert.deepEqual(yield* fs.readDirectory(before.runtimeTemp), [used]);

      yield* turn.rest;
      yield* Scope.close(chat, Exit.void);
      // Nothing works in there now, so the next instance sweeps what is left.
      yield* fs.makeDirectory(`${before.runtimeTemp}/run-left`, { recursive: true });
      yield* makeInstance("nabla-renamed_critic");
      assert.isFalse(yield* fs.exists(`${before.runtimeTemp}/run-left`));
    }).pipe(Effect.provide(layerTest)),
  );

  it.live("is not the person's own chat, whose process ends with its instance", () =>
    Effect.gen(function* () {
      const own = yield* makeInstance("antigravity");
      const chat = yield* Scope.make();
      yield* startTurn(own.instance).pipe(Effect.provideService(Scope.Scope, chat));
      const chats = own.launches.at(-1);
      assert.isDefined(chats);
      yield* own.close;
      yield* chats.exitCode.pipe(Effect.ignore);
      assert.isFalse(yield* chats.isRunning);
      yield* Scope.close(chat, Exit.void);
    }).pipe(Effect.provide(layerTest)),
  );
});
