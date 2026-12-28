import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import {
  ProviderDriverKind,
  ProviderInstanceId,
  resolveProviderInstanceEnabled,
  type NablaEnginesResponse,
  type ProviderInstanceMutation,
} from "@nabla-engine/contracts";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Path from "effect/Path";
import * as TestClock from "effect/testing/TestClock";
import { describe } from "vite-plus/test";

import * as ServerConfig from "../config.ts";
import * as CodexInstallation from "../provider/CodexInstallation.ts";
import * as ServerSettings from "../serverSettings.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";
import * as NablaEngineRegistry from "./NablaEngineRegistry.ts";

// A fixture, not a real key: no engine write may carry it anywhere.
const ENV_SECRET = "sk-ant-synthetic-41b7";
const claudeAgent = ProviderInstanceId.make("claudeAgent");
const codex = ProviderInstanceId.make("codex");
const opencode = ProviderInstanceId.make("opencode");
const antigravity = ProviderInstanceId.make("antigravity");
const claudeWork = ProviderInstanceId.make("hub-claude_work");
const codexWork = ProviderInstanceId.make("hub-codex_work");
const kimi = ProviderInstanceId.make("kimi_acp");
const deepseek = ProviderInstanceId.make("hub-deepseek");

type InstanceOverrides = NonNullable<
  Parameters<typeof ServerSettings.layerTest>[0]
>["providerInstances"];

/** The user's own instances: Claude configured with a secret, Codex on its managed sign-in. */
const userInstances: InstanceOverrides = {
  [claudeAgent]: {
    driver: ProviderDriverKind.make("claudeAgent"),
    environment: [{ name: "ANTHROPIC_API_KEY", value: ENV_SECRET, sensitive: true }],
    config: { binaryPath: "C:/tools/claude.exe", launchArgs: "--chrome" },
  },
  [codex]: {
    driver: ProviderDriverKind.make("codex"),
    displayName: "Work Codex",
    config: { setupMode: "managed", shadowHomePath: "C:/shadow", binaryPath: "C:/tools/codex.exe" },
  },
  [kimi]: {
    driver: ProviderDriverKind.make("acpRegistry"),
    displayName: "Kimi",
    enabled: true,
    config: { agentId: "kimi" },
  },
};

const row = (
  instanceId: ProviderInstanceId,
  driver: string,
  enabled: boolean,
  account: "default" | "second" | "added" = "default",
  extra: { displayName?: string | null; homePath?: string | null } = {},
) => ({
  instanceId,
  driver: ProviderDriverKind.make(driver),
  displayName: extra.displayName ?? null,
  homePath: extra.homePath ?? null,
  enabled,
  account,
});

const makeHarness = (providerInstances: InstanceOverrides = userInstances) => {
  const state: {
    answer: NablaEnginesResponse | NablaControlPlane.NablaControlPlaneError;
    running: Option.Option<ReadonlySet<ProviderInstanceId>>;
  } = {
    answer: { revision: "e1", engines: [], keepAwake: null },
    running: Option.some(new Set()),
  };
  const writes: Array<ProviderInstanceMutation> = [];
  const controlPlane = Layer.mock(NablaControlPlane.NablaControlPlane)({
    listEngines: () =>
      Effect.suspend(() => {
        const answer = state.answer;
        return "engines" in answer ? Effect.succeed(answer) : Effect.fail(answer);
      }),
  });
  const settings = Layer.effect(
    ServerSettings.ServerSettingsService,
    Effect.gen(function* () {
      const inner = yield* ServerSettings.ServerSettingsService;
      return ServerSettings.ServerSettingsService.of({
        ...inner,
        updateProviderInstance: (mutation, patch) =>
          Effect.sync(() => writes.push(mutation)).pipe(
            Effect.andThen(inner.updateProviderInstance(mutation, patch)),
          ),
      });
    }),
  ).pipe(Layer.provide(ServerSettings.layerTest({ providerInstances })));
  const running = Layer.succeed(
    NablaEngineRegistry.NablaRunningInstances,
    NablaEngineRegistry.NablaRunningInstances.of({ read: Effect.sync(() => state.running) }),
  );
  const services = Layer.mergeAll(
    controlPlane,
    settings,
    running,
    ServerConfig.layerTest(process.cwd(), { prefix: "nabla-engine-nabla-engines-" }),
  ).pipe(Layer.provideMerge(NodeServices.layer));
  return { state, writes, services };
};

const instancesNow = Effect.gen(function* () {
  return (yield* (yield* ServerSettings.ServerSettingsService).getSettings).providerInstances;
});

const readManifest = Effect.gen(function* () {
  const fileSystem = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const { stateDir } = yield* ServerConfig.ServerConfig;
  return JSON.parse(
    yield* fileSystem.readFileString(path.join(stateDir, "nabla-engine-instances.json")),
  ) as unknown;
});

describe("NablaEngineRegistry", () => {
  it.effect("switches listed default instances and writes nothing else on them", () =>
    Effect.gen(function* () {
      const { state, writes, services } = makeHarness();
      yield* Effect.gen(function* () {
        const registry = yield* NablaEngineRegistry.make;
        state.answer = {
          revision: "e1",
          keepAwake: null,
          engines: [
            row(claudeAgent, "claudeAgent", false),
            row(codex, "codex", true),
            row(opencode, "opencode", true),
          ],
        };
        yield* registry.sync;

        const instances = yield* instancesNow;
        // Claude goes off and keeps every field the user set, its environment included.
        expect(instances[claudeAgent]).toEqual({ ...userInstances[claudeAgent], enabled: false });
        // Codex is on by default already, so nothing is written for it.
        expect(instances[codex]).toEqual(userInstances[codex]);
        // OpenCode is off by default and had no settings: it gains the switch alone.
        expect(instances[opencode]).toEqual({ driver: "opencode", enabled: true });
        // Antigravity is not listed: it stays as it was.
        expect(Object.hasOwn(instances, antigravity)).toBe(false);
        expect(writes.map((write) => write.instanceId).toSorted()).toEqual([claudeAgent, opencode]);

        expect(yield* registry.state).toEqual({
          appliedRevision: "e1",
          listed: new Set([claudeAgent, codex, opencode]),
          pending: new Map(),
        });

        // The same list again writes nothing.
        yield* registry.sync;
        expect(writes).toHaveLength(2);

        // Back on: both flags, so an instance turned off in its config comes back too.
        state.answer = {
          revision: "e2",
          keepAwake: null,
          engines: [row(claudeAgent, "claudeAgent", true)],
        };
        yield* registry.sync;
        expect((yield* instancesNow)[claudeAgent]).toEqual({
          ...userInstances[claudeAgent],
          enabled: true,
        });
        // Leaving opencode out of the list never switches it off.
        expect((yield* instancesNow)[opencode]).toEqual({ driver: "opencode", enabled: true });
      }).pipe(Effect.provide(services));
    }),
  );

  it.effect("turns on a default whose config switched it off", () =>
    Effect.gen(function* () {
      const { state, services } = makeHarness({
        [antigravity]: {
          driver: ProviderDriverKind.make("antigravity"),
          config: { enabled: false, x: 1 },
        },
      });
      yield* Effect.gen(function* () {
        const registry = yield* NablaEngineRegistry.make;
        state.answer = {
          revision: "e1",
          keepAwake: null,
          engines: [row(antigravity, "antigravity", true)],
        };
        yield* registry.sync;
        const instance = (yield* instancesNow)[antigravity];
        expect(instance === undefined ? false : resolveProviderInstanceEnabled(instance)).toBe(
          true,
        );
        expect(instance?.config).toMatchObject({ x: 1 });
      }).pipe(Effect.provide(services));
    }),
  );

  it.effect("changes no instance while a turn runs on it, then applies once it ends", () =>
    Effect.gen(function* () {
      const { state, writes, services } = makeHarness();
      yield* Effect.gen(function* () {
        const registry = yield* NablaEngineRegistry.make;
        state.running = Option.some(new Set([claudeAgent]));
        state.answer = {
          revision: "e1",
          keepAwake: null,
          engines: [row(claudeAgent, "claudeAgent", false), row(opencode, "opencode", true)],
        };
        yield* registry.sync;

        expect((yield* instancesNow)[claudeAgent]).toEqual(userInstances[claudeAgent]);
        expect(writes.map((write) => write.instanceId)).toEqual([opencode]);
        expect((yield* registry.state).pending).toEqual(new Map([[claudeAgent, false]]));

        // When the running turns cannot be read, nothing changes at all.
        state.running = Option.none();
        state.answer = {
          revision: "e2",
          keepAwake: null,
          engines: [row(claudeAgent, "claudeAgent", false), row(opencode, "opencode", false)],
        };
        yield* registry.sync;
        expect(writes).toHaveLength(1);

        state.running = Option.some(new Set());
        yield* registry.sync;
        expect((yield* instancesNow)[claudeAgent]?.enabled).toBe(false);
        expect((yield* instancesNow)[opencode]?.enabled).toBe(false);
        expect((yield* registry.state).pending).toEqual(new Map());
      }).pipe(Effect.provide(services));
    }),
  );

  it.effect("calls a default instance what its account is called in Nabla", () =>
    Effect.gen(function* () {
      const { state, writes, services } = makeHarness();
      const list = (revision: string, claude: string | null, enabled = true) => {
        state.answer = {
          revision,
          keepAwake: null,
          engines: [
            row(claudeAgent, "claudeAgent", enabled, "default", { displayName: claude }),
            row(codex, "codex", true),
          ],
        };
      };
      yield* Effect.gen(function* () {
        const registry = yield* NablaEngineRegistry.make;
        const claude = Effect.map(instancesNow, (instances) => instances[claudeAgent]);
        list("e1", null);
        yield* registry.sync;
        expect(writes).toEqual([]);

        // The name waits for a turn that runs, and nothing but the name changes.
        state.running = Option.some(new Set([claudeAgent]));
        list("e2", "Claude Code (Lab)");
        yield* registry.sync;
        expect(writes).toEqual([]);
        expect((yield* registry.state).pending).toEqual(new Map());
        state.running = Option.some(new Set());
        yield* registry.sync;
        expect(yield* claude).toEqual({
          ...userInstances[claudeAgent],
          displayName: "Claude Code (Lab)",
        });
        expect(yield* readManifest).toEqual({
          version: 1,
          instanceIds: [],
          names: { [claudeAgent]: "Claude Code (Lab)" },
        });
        yield* registry.sync;
        expect(writes).toHaveLength(1);

        list("e3", "Claude Code (Home)", false);
        yield* registry.sync;
        expect(yield* claude).toEqual({
          ...userInstances[claudeAgent],
          displayName: "Claude Code (Home)",
          enabled: false,
        });

        // The name Nabla gave goes with it. Codex keeps the name the person chose in Chat.
        list("e4", null);
        yield* registry.sync;
        expect(yield* claude).toEqual({ ...userInstances[claudeAgent], enabled: true });
        expect((yield* instancesNow)[codex]).toEqual(userInstances[codex]);
        expect(yield* readManifest).toEqual({ version: 1, instanceIds: [] });
      }).pipe(Effect.provide(services));
    }),
  );

  it.effect("leaves a default instance the name the person gave it in Chat since", () =>
    Effect.gen(function* () {
      const { state, services } = makeHarness();
      yield* Effect.gen(function* () {
        const registry = yield* NablaEngineRegistry.make;
        const settings = yield* ServerSettings.ServerSettingsService;
        state.answer = {
          revision: "e1",
          keepAwake: null,
          engines: [
            row(claudeAgent, "claudeAgent", true, "default", { displayName: "Claude Code (Lab)" }),
          ],
        };
        yield* registry.sync;
        const mine = {
          driver: ProviderDriverKind.make("claudeAgent"),
          displayName: "Mine",
          config: { binaryPath: "C:/tools/claude.exe" },
        };
        yield* settings.updateProviderInstance({
          operation: "upsert",
          instanceId: claudeAgent,
          instance: mine,
        });
        state.answer = {
          revision: "e2",
          keepAwake: null,
          engines: [row(claudeAgent, "claudeAgent", true)],
        };
        yield* registry.sync;
        expect((yield* instancesNow)[claudeAgent]).toEqual(mine);
      }).pipe(Effect.provide(services));
    }),
  );

  it.effect("keeps second accounts as hub-* instances on their own homes", () =>
    Effect.gen(function* () {
      const { state, services } = makeHarness();
      yield* Effect.gen(function* () {
        const registry = yield* NablaEngineRegistry.make;
        state.answer = {
          revision: "e1",
          keepAwake: null,
          engines: [
            row(claudeWork, "claudeAgent", true, "second", {
              displayName: "Claude Code (work)",
              homePath: "C:/Users/me/.claude-work",
            }),
            row(codexWork, "codex", true, "second", {
              displayName: "Codex (work)",
              homePath: "C:/Users/me/.codex-work",
            }),
          ],
        };
        yield* registry.sync;

        const instances = yield* instancesNow;
        expect(instances[claudeWork]).toEqual({
          driver: "claudeAgent",
          displayName: "Claude Code (work)",
          enabled: true,
          config: {
            binaryPath: "C:/tools/claude.exe",
            launchArgs: "--chrome",
            homePath: "C:/Users/me/.claude-work",
          },
        });
        // A Codex account runs Codex directly on its home, never on the default's shadow home.
        expect(instances[codexWork]).toEqual({
          driver: "codex",
          displayName: "Codex (work)",
          enabled: true,
          config: {
            setupMode: "existing",
            binaryPath: "C:/tools/codex.exe",
            homePath: "C:/Users/me/.codex-work",
          },
        });
        expect(JSON.stringify([instances[claudeWork], instances[codexWork]])).not.toContain(
          ENV_SECRET,
        );
        expect(yield* readManifest).toEqual({ version: 1, instanceIds: [claudeWork, codexWork] });

        // Off in Agent Hub: the instance stays, switched off.
        state.answer = {
          revision: "e2",
          keepAwake: null,
          engines: [
            row(claudeWork, "claudeAgent", false, "second", {
              displayName: "Claude Code (work)",
              homePath: "C:/Users/me/.claude-work",
            }),
          ],
        };
        yield* registry.sync;
        expect((yield* instancesNow)[claudeWork]?.enabled).toBe(false);
        // Gone from the list: removed, and no longer in the manifest.
        expect(Object.hasOwn(yield* instancesNow, codexWork)).toBe(false);
        expect(yield* readManifest).toEqual({ version: 1, instanceIds: [claudeWork] });
      }).pipe(Effect.provide(services));
    }),
  );

  it.effect("keeps a coding agent that Nabla starts as a hub-* instance on its command", () =>
    Effect.gen(function* () {
      const { state, services } = makeHarness();
      yield* Effect.gen(function* () {
        const registry = yield* NablaEngineRegistry.make;
        const list = (revision: string, enabled: boolean, args: ReadonlyArray<string>) => ({
          revision,
          keepAwake: null,
          engines: [
            {
              instanceId: deepseek,
              driver: ProviderDriverKind.make("acpRegistry"),
              displayName: "DeepSeek",
              homePath: null,
              enabled,
              account: "harness" as const,
              harness: "dsh",
              launch: { command: "C:/nabla/python.exe", args },
            },
          ],
        });
        state.answer = list("e1", true, ["-I", "C:/nabla/harness_launch.py", "dsh"]);
        yield* registry.sync;
        expect((yield* instancesNow)[deepseek]).toEqual({
          driver: "acpRegistry",
          displayName: "DeepSeek",
          enabled: true,
          config: {
            source: "local",
            harness: "dsh",
            commandPath: "C:/nabla/python.exe",
            commandArgs: ["-I", "C:/nabla/harness_launch.py", "dsh"],
          },
        });
        expect(yield* readManifest).toEqual({ version: 1, instanceIds: [deepseek] });
        // The person's own agent on the same driver stays as it is.
        expect((yield* instancesNow)[kimi]).toEqual(userInstances[kimi]);

        // Another Nabla folder and a switch in Agent Hub both reach it.
        state.answer = list("e2", false, ["-I", "D:/nabla/harness_launch.py", "dsh"]);
        yield* registry.sync;
        expect((yield* instancesNow)[deepseek]).toMatchObject({
          enabled: false,
          config: { commandArgs: ["-I", "D:/nabla/harness_launch.py", "dsh"] },
        });

        state.answer = { revision: "e3", keepAwake: null, engines: [] };
        yield* registry.sync;
        expect(Object.hasOwn(yield* instancesNow, deepseek)).toBe(false);
        expect(Object.hasOwn(yield* instancesNow, kimi)).toBe(true);
      }).pipe(Effect.provide(services));
    }),
  );

  it.effect("runs a Codex account over a managed default on the resolved Codex executable", () =>
    Effect.gen(function* () {
      const { state, services } = makeHarness();
      const resolved: Array<number> = [];
      const installation = Layer.mock(CodexInstallation.CodexInstallation)({
        managedDirectory: "C:/nabla/tools/codex",
        resolve: () =>
          Effect.sync(() => resolved.push(1)).pipe(
            Effect.as({
              executablePath: "C:/nabla/tools/codex/0.166.0/bin/codex.exe",
              source: "managed" as const,
              version: "0.166.0",
              managedVersionDirectory: "C:/nabla/tools/codex/0.166.0",
            }),
          ),
      });
      yield* Effect.gen(function* () {
        const registry = yield* NablaEngineRegistry.make;
        state.answer = {
          revision: "e1",
          keepAwake: null,
          engines: [row(claudeAgent, "claudeAgent", true)],
        };
        yield* registry.sync;
        // No Codex account is listed, so nothing is resolved.
        expect(resolved).toEqual([]);

        state.answer = {
          revision: "e2",
          keepAwake: null,
          engines: [
            row(codexWork, "codex", true, "second", { homePath: "C:/Users/me/.codex-work" }),
          ],
        };
        yield* registry.sync;
        expect((yield* instancesNow)[codexWork]?.config).toEqual({
          setupMode: "existing",
          binaryPath: "C:/nabla/tools/codex/0.166.0/bin/codex.exe",
          homePath: "C:/Users/me/.codex-work",
        });
        expect(resolved).toEqual([1]);
      }).pipe(Effect.provide(Layer.merge(services, installation)));
    }),
  );

  it.effect("leaves a hub-* instance it did not create and a removal on a running turn", () =>
    Effect.gen(function* () {
      const foreign = { driver: ProviderDriverKind.make("claudeAgent"), displayName: "Mine" };
      const { state, services } = makeHarness({ ...userInstances, [claudeWork]: foreign });
      yield* Effect.gen(function* () {
        const registry = yield* NablaEngineRegistry.make;
        const account = row(codexWork, "codex", true, "second", {
          displayName: "Codex (work)",
          homePath: "C:/Users/me/.codex-work",
        });
        state.answer = {
          revision: "e1",
          keepAwake: null,
          engines: [
            row(claudeWork, "claudeAgent", true, "second", {
              displayName: "Claude Code (work)",
              homePath: "C:/Users/me/.claude-work",
            }),
            account,
          ],
        };
        yield* registry.sync;
        expect((yield* instancesNow)[claudeWork]).toEqual(foreign);
        expect((yield* registry.state).listed.has(claudeWork)).toBe(false);

        state.running = Option.some(new Set([codexWork]));
        state.answer = { revision: "e2", keepAwake: null, engines: [] };
        yield* registry.sync;
        expect(Object.hasOwn(yield* instancesNow, codexWork)).toBe(true);
        expect((yield* registry.state).pending).toEqual(new Map([[codexWork, false]]));

        state.running = Option.some(new Set());
        yield* registry.sync;
        expect(Object.hasOwn(yield* instancesNow, codexWork)).toBe(false);
        expect((yield* instancesNow)[claudeWork]).toEqual(foreign);
      }).pipe(Effect.provide(services));
    }),
  );

  it.effect("keeps an account on while Nabla still checks it, and no longer than the grace", () =>
    Effect.gen(function* () {
      // Codex is on by default and has no settings yet: Nabla has never confirmed it.
      const { state, writes, services } = makeHarness({
        [claudeAgent]: { driver: ProviderDriverKind.make("claudeAgent"), enabled: true },
      });
      type Answer = "on" | "off" | "checking";
      const answer = (value: Answer) => ({
        enabled: value === "on",
        ...(value === "checking"
          ? { refusal: { code: "account_unverified", message: "Checking sign-in" } }
          : {}),
      });
      const list = (revision: string, claude: Answer, codexAnswer: Answer, work: Answer) => {
        state.answer = {
          revision,
          keepAwake: null,
          engines: [
            { ...row(claudeAgent, "claudeAgent", false), ...answer(claude) },
            { ...row(codex, "codex", false), ...answer(codexAnswer) },
            {
              ...row(claudeWork, "claudeAgent", false, "second", { homePath: "C:/work" }),
              ...answer(work),
            },
          ],
        };
      };
      const switches = Effect.map(instancesNow, (instances) =>
        [claudeAgent, codex, claudeWork].map((instanceId) => instances[instanceId]?.enabled),
      );
      yield* Effect.gen(function* () {
        const registry = yield* NablaEngineRegistry.make;
        // An account Nabla has never confirmed waits for its first check.
        list("e1", "on", "checking", "on");
        yield* registry.sync;
        expect(yield* switches).toEqual([true, false, true]);

        // Nabla started again and checks every account anew: nothing that was on goes off.
        writes.length = 0;
        list("e2", "checking", "checking", "checking");
        yield* registry.sync;
        yield* TestClock.adjust(Duration.minutes(4));
        yield* registry.sync;
        expect(yield* switches).toEqual([true, false, true]);
        expect(writes).toEqual([]);
        expect((yield* registry.state).appliedRevision).toBe("e2");

        // One check settles, and the other has not by the end of the grace.
        list("e3", "on", "checking", "checking");
        yield* TestClock.adjust(Duration.minutes(1));
        yield* registry.sync;
        expect(yield* switches).toEqual([true, false, false]);

        // The grace starts again with the next check, and an account that is off stays off in it.
        list("e4", "checking", "off", "checking");
        yield* TestClock.adjust(Duration.minutes(10));
        yield* registry.sync;
        expect(yield* switches).toEqual([true, false, false]);
      }).pipe(Effect.provide(services));
    }),
  );

  it.effect("switches off at once an account Nabla knows cannot run", () =>
    Effect.gen(function* () {
      const { state, services } = makeHarness({
        [claudeAgent]: { driver: ProviderDriverKind.make("claudeAgent"), enabled: true },
      });
      yield* Effect.gen(function* () {
        const registry = yield* NablaEngineRegistry.make;
        for (const code of ["signed_out", "not_installed", "duplicate_account"]) {
          state.answer = {
            revision: `on-${code}`,
            keepAwake: null,
            engines: [row(claudeAgent, "claudeAgent", true)],
          };
          yield* registry.sync;
          expect((yield* instancesNow)[claudeAgent]?.enabled).toBe(true);
          state.answer = {
            revision: code,
            keepAwake: null,
            engines: [
              { ...row(claudeAgent, "claudeAgent", false), refusal: { code, message: code } },
            ],
          };
          yield* registry.sync;
          expect((yield* instancesNow)[claudeAgent]?.enabled).toBe(false);
        }
      }).pipe(Effect.provide(services));
    }),
  );

  it.effect("switches an added instance only when it exists with that driver", () =>
    Effect.gen(function* () {
      const { state, writes, services } = makeHarness();
      yield* Effect.gen(function* () {
        const registry = yield* NablaEngineRegistry.make;
        state.answer = {
          revision: "e1",
          keepAwake: null,
          engines: [
            row(kimi, "acpRegistry", false, "added"),
            row(ProviderInstanceId.make("gemini_acp"), "acpRegistry", true, "added"),
            row(ProviderInstanceId.make("codex_two"), "codex", true, "added"),
          ],
        };
        yield* registry.sync;
        expect((yield* instancesNow)[kimi]).toEqual({ ...userInstances[kimi], enabled: false });
        expect(writes.map((write) => write.instanceId)).toEqual([kimi]);
        expect([...(yield* registry.state).listed]).toEqual([kimi]);
      }).pipe(Effect.provide(services));
    }),
  );

  it.effect("leaves out a default row of a driver without a default instance", () =>
    Effect.gen(function* () {
      const { state, writes, services } = makeHarness();
      yield* Effect.gen(function* () {
        const registry = yield* NablaEngineRegistry.make;
        const before = yield* instancesNow;
        const acpRegistry = ProviderInstanceId.make("acpRegistry");
        const unknown = ProviderInstanceId.make("nosuchdriver");
        // An older Nabla may still name a driver this build retired.
        const retired = ProviderInstanceId.make("cursor");
        state.answer = {
          revision: "e1",
          keepAwake: null,
          engines: [
            row(acpRegistry, "acpRegistry", true),
            row(unknown, "nosuchdriver", true),
            row(retired, "cursor", true),
            row(antigravity, "antigravity", true),
          ],
        };
        yield* registry.sync;
        expect(writes.map((write) => write.instanceId)).toEqual([antigravity]);
        const after = yield* instancesNow;
        expect(Object.hasOwn(after, acpRegistry)).toBe(false);
        expect(Object.hasOwn(after, unknown)).toBe(false);
        expect(Object.hasOwn(after, retired)).toBe(false);
        expect(Object.keys(after).toSorted()).toEqual(
          [...Object.keys(before), antigravity].toSorted(),
        );
        expect([...(yield* registry.state).listed]).toEqual([antigravity]);
      }).pipe(Effect.provide(services));
    }),
  );

  it.effect("pins the keep-awake switch to Nabla's and leaves it alone on null", () =>
    Effect.gen(function* () {
      const { state, services } = makeHarness();
      yield* Effect.gen(function* () {
        const registry = yield* NablaEngineRegistry.make;
        const keepAwake = Effect.map(
          (yield* ServerSettings.ServerSettingsService).getSettings,
          (settings) => settings.keepAwakeWhileAgentsWork,
        );
        expect(yield* keepAwake).toBe(true);
        state.answer = { revision: "e1", keepAwake: false, engines: [] };
        yield* registry.sync;
        expect(yield* keepAwake).toBe(false);
        state.answer = { revision: "e2", keepAwake: null, engines: [] };
        yield* registry.sync;
        expect(yield* keepAwake).toBe(false);
      }).pipe(Effect.provide(services));
    }),
  );

  it.effect("keeps every switch when Nabla does not answer or has no engine list", () =>
    Effect.gen(function* () {
      const { state, writes, services } = makeHarness();
      yield* Effect.gen(function* () {
        const registry = yield* NablaEngineRegistry.make;
        const before = yield* instancesNow;
        state.answer = new NablaControlPlane.NablaControlPlaneHttpError({
          operation: "listEngines",
          status: 404,
          code: "http_error",
          message: "Nabla answered listEngines with HTTP 404.",
        });
        yield* registry.sync;
        state.answer = new NablaControlPlane.NablaControlPlaneUnreachableError({
          operation: "listEngines",
          reason: "timeout",
        });
        yield* registry.sync;
        expect(writes).toEqual([]);
        expect(yield* instancesNow).toEqual(before);
        expect((yield* registry.state).appliedRevision).toBeNull();
      }).pipe(Effect.provide(services));
    }),
  );
});
