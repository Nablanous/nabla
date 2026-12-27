import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { describe, expect, it } from "@effect/vitest";
import { ProviderInstanceId } from "@nabla-engine/contracts";
import type * as AcpSessionRuntime from "@nabla-engine/provider-acp/server/AcpSessionRuntime";
import * as IdAllocator from "@nabla-engine/provider-core/server/IdAllocator";
import * as McpProviderSessions from "@nabla-engine/provider-core/server/McpProviderSessions";
import * as ProviderEventLoggers from "@nabla-engine/provider-core/server/ProviderEventLoggers";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import * as Stream from "effect/Stream";
import * as TestClock from "effect/testing/TestClock";
import * as ChildProcess from "effect/process/ChildProcess";
import * as ChildProcessSpawner from "effect/process/ChildProcessSpawner";
import { HttpClient } from "effect/http";

import * as ServerSecretStore from "../auth/ServerSecretStore.ts";
import * as BackgroundPolicy from "../background/BackgroundPolicy.ts";
import * as ServerConfig from "../config.ts";
import * as AntigravityInstallation from "../provider/AntigravityInstallation.ts";
import { AntigravityDriver } from "../provider/Drivers/AntigravityDriver.ts";
import * as ModelManifest from "../provider/ModelManifest.ts";
import * as ProviderHostLive from "../provider/ProviderHostLive.ts";
import * as ServerSettings from "../serverSettings.ts";
import * as AntigravityCliSignIn from "./antigravityCliSignIn.ts";

const antigravity = ProviderInstanceId.make("antigravity");
const critic = ProviderInstanceId.make("nabla-critic");
const writer = ProviderInstanceId.make("nabla-writer");

const signedIn: AntigravityCliSignIn.AntigravityCliAnswer = {
  signedIn: true,
  started: {
    sessionId: "session-1",
    initializeResult: { protocolVersion: 1 },
    sessionSetupResult: { sessionId: "session-1" },
    modelConfigId: undefined,
  } satisfies AcpSessionRuntime.AcpSessionRuntimeStartResult,
  configOptions: [],
};
const signedOut: AntigravityCliSignIn.AntigravityCliAnswer = { signedIn: false };

/** An instance that writes down what it hears and what it looked up itself. */
const makeMember = Effect.fn("makeMember")(function* (instanceId: ProviderInstanceId) {
  const shared = yield* AntigravityCliSignIn.AntigravityCliSignIn;
  const heard: Array<boolean> = [];
  let looks = 0;
  const hear = (answer: AntigravityCliSignIn.AntigravityCliAnswer) =>
    Effect.sync(() => {
      heard.push(answer.signedIn);
    });
  yield* shared.join(instanceId, hear);
  return {
    heard,
    looks: () => looks,
    leave: shared.leave(instanceId, hear),
    ask: (answer: AntigravityCliSignIn.AntigravityCliAnswer) =>
      shared.ask(
        instanceId,
        Effect.suspend(() => {
          looks += 1;
          return shared.tell(instanceId, answer);
        }),
      ),
  };
});

describe("AntigravityCliSignIn", () => {
  it.effect("asks once for every instance, and one that joins later hears the answer at once", () =>
    Effect.gen(function* () {
      const base = yield* makeMember(antigravity);
      const agent = yield* makeMember(critic);
      yield* Effect.all([base.ask(signedIn), agent.ask(signedIn)], { concurrency: "unbounded" });
      expect(base.looks() + agent.looks()).toBe(1);
      expect(agent.heard).toEqual([true]);

      const later = yield* makeMember(writer);
      yield* later.ask(signedIn);
      expect(later.heard).toEqual([true]);
      expect(later.looks()).toBe(0);

      // A new model of the account shows without a restart.
      yield* TestClock.adjust("59 minutes");
      yield* later.ask(signedIn);
      expect(later.looks()).toBe(0);
      yield* TestClock.adjust("1 minute");
      yield* later.ask(signedIn);
      expect(later.looks()).toBe(1);
      expect(base.heard).toEqual([true]);
    }).pipe(Effect.provide(AntigravityCliSignIn.layer)),
  );

  it.effect("looks again for an instance made after a signed-out answer", () =>
    Effect.gen(function* () {
      const base = yield* makeMember(antigravity);
      const agent = yield* makeMember(critic);
      yield* base.ask(signedOut);
      yield* agent.ask(signedOut);
      expect([base.looks(), agent.looks()]).toEqual([1, 0]);
      expect(agent.heard).toEqual([false]);

      // The person signs in, and Nabla switches the default instance off and on.
      yield* base.leave;
      yield* TestClock.adjust("5 seconds");
      const again = yield* makeMember(antigravity);
      expect(again.heard).toEqual([]);
      yield* again.ask(signedIn);
      expect(again.looks()).toBe(1);
      expect(agent.heard).toEqual([false, true]);
    }).pipe(Effect.provide(AntigravityCliSignIn.layer)),
  );

  it.effect("tries a failed look again after a minute, and an interrupted one at once", () =>
    Effect.gen(function* () {
      const shared = yield* AntigravityCliSignIn.AntigravityCliSignIn;
      yield* makeMember(antigravity);
      const agent = yield* makeMember(critic);
      yield* shared.ask(antigravity, Effect.fail("offline")).pipe(Effect.flip);
      yield* agent.ask(signedIn);
      expect(agent.looks()).toBe(0);
      yield* TestClock.adjust("1 minute");

      const started = yield* Deferred.make<void>();
      const looking = yield* shared
        .ask(antigravity, Deferred.succeed(started, undefined).pipe(Effect.andThen(Effect.never)))
        .pipe(Effect.forkChild);
      yield* Deferred.await(started);
      yield* Fiber.interrupt(looking);
      yield* agent.ask(signedIn);
      expect(agent.looks()).toBe(1);
    }).pipe(Effect.provide(AntigravityCliSignIn.layer)),
  );

  it.effect("keeps an instance made again when the old one closes after it", () =>
    Effect.gen(function* () {
      const shared = yield* AntigravityCliSignIn.AntigravityCliSignIn;
      const old = yield* makeMember(antigravity);
      yield* makeMember(antigravity);
      yield* old.leave;
      expect([...(yield* shared.members)]).toEqual([antigravity]);
    }).pipe(Effect.provide(AntigravityCliSignIn.layer)),
  );
});

/** The driver over a stand-in for the agy CLI: Node running the mock agent, on every platform. */
const makeInstances = Effect.fn("makeInstances")(function* (options: {
  readonly signedOut?: boolean;
  readonly harnessPath?: string;
}) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const spawner = yield* ChildProcessSpawner.ChildProcessSpawner;
  const nodePath = yield* HostProcess.ExecutablePath;
  const root = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-engine-agy-sign-in-" });
  const requestLog = path.join(root, "requests.jsonl");
  const mockAgent = yield* path.fromFileUrl(
    new URL("../../scripts/acp-mock-agent.ts", import.meta.url),
  );
  const executable: AntigravityInstallation.AntigravityExecutable = {
    executablePath: path.join(root, "agy"),
    harnessPath: options.harnessPath ?? null,
    source: "path",
    version: "1.6.4",
    managedVersionDirectory: null,
  };
  const launches: Array<ReadonlyArray<string>> = [];
  const layerStandIns = Layer.mergeAll(
    Layer.mock(AntigravityInstallation.AntigravityInstallation)({
      managedDirectory: root,
      resolve: () => Effect.succeed(executable),
      acquire: () => Effect.succeed(executable),
    }),
    Layer.succeed(
      ChildProcessSpawner.ChildProcessSpawner,
      ChildProcessSpawner.make((command) => {
        if (command._tag !== "StandardCommand") return Effect.die("Unexpected process pipeline.");
        if (command.command !== executable.executablePath) return spawner.spawn(command);
        launches.push(command.args.map(String));
        return spawner.spawn(
          ChildProcess.make(nodePath, [mockAgent, ...command.args], command.options),
        );
      }),
    ),
  );
  const create = (instanceId: ProviderInstanceId) =>
    AntigravityDriver.create({
      instanceId,
      displayName: "Antigravity",
      enabled: true,
      config: AntigravityDriver.defaultConfig(),
      environment: [
        { name: "NABLAENGINE_ACP_ANTIGRAVITY", value: "1" },
        { name: "NABLAENGINE_ACP_REQUEST_LOG_PATH", value: requestLog },
        ...(options.signedOut ? [{ name: "NABLAENGINE_ACP_REQUIRE_AUTH", value: "1" }] : []),
      ].map((variable) => ({ ...variable, sensitive: false })),
    }).pipe(Effect.provide(layerStandIns));
  return {
    launches,
    instances: [yield* create(antigravity), yield* create(critic)] as const,
    requested: fs.readFileString(requestLog).pipe(
      Effect.map((text) => [...text.matchAll(/"method":"([^"]+)"/gu)].map((match) => match[1])),
      Effect.orElseSucceed(() => []),
    ),
  };
});

const layerDriver = ProviderHostLive.layer.pipe(
  Layer.provideMerge(ServerSecretStore.layer),
  Layer.provideMerge(
    ServerConfig.layerTest(process.cwd(), { prefix: "nabla-engine-agy-sign-in-config-" }).pipe(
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

/** The first state in which the sign-in is known. */
const checked = (instance: Effect.Success<ReturnType<typeof makeInstances>>["instances"][number]) =>
  Stream.concat(
    Stream.fromEffect(instance.snapshot.getSnapshot),
    instance.snapshot.streamChanges,
  ).pipe(
    Stream.filter((snapshot) => snapshot.auth.status !== "unknown"),
    Stream.runHead,
    Effect.flatMap((found) => Effect.fromOption(found)),
  );

it.layer(Layer.merge(layerDriver, AntigravityCliSignIn.layer))(
  "AntigravityDriver on the agy CLI",
  (it) => {
    it.effect("finds the computer's sign-in once for the default instance and its agents", () =>
      Effect.gen(function* () {
        const h = yield* makeInstances({});
        for (const instance of h.instances) {
          const snapshot = yield* checked(instance);
          expect(snapshot.auth).toEqual({
            status: "authenticated",
            type: "oauth-personal",
            label: "Google account",
          });
          expect(snapshot.status).toBe("ready");
          expect(snapshot.message).toBeUndefined();
          expect(snapshot.models.map((model) => model.slug)).toEqual([
            "gemini-test-low",
            "gemini-test-high",
          ]);
        }
        expect(h.launches).toHaveLength(1);
        expect(yield* h.requested).not.toContain("auth/login");
        const shared = yield* AntigravityCliSignIn.AntigravityCliSignIn;
        expect([...(yield* shared.members)].toSorted()).toEqual([antigravity, critic]);
      }),
    );
  },
);

it.layer(Layer.merge(layerDriver, AntigravityCliSignIn.layer))(
  "AntigravityDriver on a signed-out agy CLI",
  (it) => {
    it.effect("says so on every instance and starts no sign-in", () =>
      Effect.gen(function* () {
        const h = yield* makeInstances({ signedOut: true });
        for (const instance of h.instances) {
          expect((yield* checked(instance)).auth.status).toBe("unauthenticated");
        }
        expect(h.launches).toHaveLength(1);
        expect(yield* h.requested).toEqual(["initialize", "session/new"]);
      }),
    );
  },
);

it.layer(Layer.merge(layerDriver, AntigravityCliSignIn.layer))(
  "AntigravityDriver on the managed runtime",
  (it) => {
    it.effect("keeps its own sign-in and is not started by a health check", () =>
      Effect.gen(function* () {
        const h = yield* makeInstances({ harnessPath: "localharness_external" });
        for (const instance of h.instances) {
          expect((yield* instance.snapshot.refresh).auth.status).toBe("unknown");
        }
        expect(h.launches).toEqual([]);
        const shared = yield* AntigravityCliSignIn.AntigravityCliSignIn;
        expect([...(yield* shared.members)]).toEqual([]);
      }),
    );
  },
);
