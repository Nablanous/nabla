import { expect, it } from "@effect/vitest";
import {
  type NablaEngineAgent,
  NablaInstanceId,
  type NablaOverlay,
  type NablaOverlayRequest,
  ProviderInstanceId,
  ThreadId,
} from "@nabla-engine/contracts";
import * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import { LIVE_INSTALL_MCP_SERVER_NAMES } from "@nabla-engine/shared/nablaIdentity";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as Layer from "effect/Layer";
import * as TestClock from "effect/testing/TestClock";
import { describe } from "vite-plus/test";

import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import * as NablaAgentOverlayResolver from "./NablaAgentOverlayResolver.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";

const threadId = ThreadId.make("thread-overlay");
const otherThreadId = ThreadId.make("thread-overlay-other");
const reviewer = NablaInstanceId.make("nabla-code_reviewer");
const runtimePolicy = ProviderAdapter.ProviderAdapterV2RuntimePolicy.make({
  runtimeMode: "auto-accept-edits",
  interactionMode: "default",
  cwd: "C:/work/repo",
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
  allowedModels: ["claude-sonnet-5-5"],
  effort: "high",
  runtimeModeCeiling: "auto-accept-edits",
  delegatable: false,
  enabled: true,
  builtIn: false,
  revision: 3,
  refusal: null,
};
const designServer = {
  type: "stdio" as const,
  command: "C:/nabla/python.exe",
  args: ["-I", "C:/nabla/backend/mcp/engine_launch.py", "--server", "design"],
  env: { NABLA_ROOT: "C:/nabla-data", PYTHONUTF8: "1", PYTHONIOENCODING: "utf-8" },
};
// Nabla's Apps relay as interface 4.2 shows it.
const appsServer = {
  ...designServer,
  args: [
    "-I",
    "C:/nabla/backend/mcp/engine_launch.py",
    "--server",
    "apps",
    "--thread",
    "thread-overlay",
    "--agent",
    "code_reviewer",
    "--control-plane",
    "http://127.0.0.1:8100",
    "--connection-id",
    "chat-engine",
    "--key-file",
    "C:/nabla-data/engine.key",
  ],
};
const overlay: NablaOverlay = {
  agentId: "code_reviewer",
  revision: 3,
  instructions: "Review carefully.",
  mcpServers: { "nabla-design": designServer },
  allowedTools: ["mcp__nabla-design__*"],
  disallowedTools: ["WebFetch"],
  additionalDirectories: ["C:/nabla-data/designs"],
  model: "claude-sonnet-5-5",
  effort: "high",
  runtimeModeCeiling: "auto-accept-edits",
  refusal: null,
};

const unreachable = new NablaControlPlane.NablaControlPlaneUnreachableError({
  operation: "listAgents",
  reason: "transport",
});

/** `current` is what Nabla lists when a turn starts; without it, Nabla does not answer that. */
const makeResolver = (
  answer: (
    request: NablaOverlayRequest,
  ) => Effect.Effect<NablaOverlay, NablaControlPlane.NablaControlPlaneError>,
  current: Effect.Effect<
    ReadonlyArray<NablaEngineAgent>,
    NablaControlPlane.NablaControlPlaneError
  > = Effect.fail(unreachable),
) => {
  const requests: Array<NablaOverlayRequest> = [];
  const layer = NablaAgentOverlayResolver.layer.pipe(
    Layer.provideMerge(
      Layer.mergeAll(
        Layer.mock(NablaControlPlane.NablaControlPlane)({
          overlay: (request) => Effect.suspend(() => (requests.push(request), answer(request))),
          listAgents: () =>
            current.pipe(Effect.map((agents) => ({ revision: "now", agents, installed: [] }))),
        }),
        NablaAgentDirectory.layer,
      ),
    ),
  );
  return { requests, layer };
};

const listAgents = (revision: string, agents: ReadonlyArray<NablaEngineAgent>) =>
  Effect.gen(function* () {
    const directory = yield* NablaAgentDirectory.NablaAgentDirectory;
    yield* directory.replace({ revision, agents, installed: [] });
  });

const resolveFor = (
  input: {
    readonly threadId?: ThreadId;
    readonly instanceId?: ProviderInstanceId;
    readonly model?: string;
    readonly runtimeMode?: ProviderAdapter.ProviderAdapterV2RuntimePolicy["runtimeMode"];
    readonly runtimePolicy?: ProviderAdapter.ProviderAdapterV2RuntimePolicy;
  } = {},
) =>
  Effect.gen(function* () {
    const resolver = yield* NablaAgentOverlayResolver.NablaAgentOverlayResolver;
    return yield* resolver.resolve({
      threadId,
      instanceId: reviewer,
      model: "claude-sonnet-5-5",
      runtimeMode: "auto-accept-edits",
      runtimePolicy,
      ...input,
    });
  });

describe("NablaAgentOverlayResolver", () => {
  it.effect("passes a basic instance through without asking Nabla", () => {
    const { requests, layer } = makeResolver(() => Effect.die("unused"));
    return Effect.gen(function* () {
      const policy = yield* resolveFor({ instanceId: ProviderInstanceId.make("claudeAgent") });
      expect(policy).toBe(runtimePolicy);
      expect(requests).toEqual([]);
    }).pipe(Effect.provide(layer));
  });

  it.effect(
    "marks the policy with the agent and keeps one overlay per agent, revision and thread",
    () => {
      const { requests, layer } = makeResolver(() => Effect.succeed(overlay));
      return Effect.gen(function* () {
        yield* listAgents("agents-1", [agent]);
        const resolver = yield* NablaAgentOverlayResolver.NablaAgentOverlayResolver;
        const policy = yield* resolveFor();

        expect(policy).toEqual({
          ...runtimePolicy,
          maxRuntimeMode: "auto-accept-edits",
          agentProfile: { id: "code_reviewer", revision: 3 },
        });
        expect(requests).toEqual([
          {
            agentId: "code_reviewer",
            revision: 3,
            threadId,
            instanceId: reviewer,
            model: "claude-sonnet-5-5",
            runtimeMode: "auto-accept-edits",
            cwd: "C:/work/repo",
          },
        ]);
        expect(yield* resolver.overlayFor({ threadId, runtimePolicy: policy })).toEqual(overlay);

        const change = resolver.threadServers!;
        expect(yield* change(threadId, reviewer)).toEqual({ "nabla-design": { enabled: true } });
        expect(
          yield* change(threadId, reviewer, { name: "unknown", enabled: true }),
        ).toBeUndefined();
        expect(yield* change(threadId, reviewer, { name: "nabla-design", enabled: false })).toEqual(
          { "nabla-design": { enabled: false } },
        );
        expect(yield* resolver.overlayFor({ threadId, runtimePolicy: policy })).toMatchObject({
          mcpServers: {},
          allowedTools: [],
        });
        yield* change(threadId, reviewer, { name: "nabla-design", enabled: true });
        expect(yield* resolver.overlayFor({ threadId, runtimePolicy: policy })).toEqual(overlay);

        // Another turn on the thread reuses it; another thread asks again.
        yield* resolveFor();
        yield* resolveFor({ threadId: otherThreadId });
        expect(requests.map((request) => request.threadId)).toEqual([threadId, otherThreadId]);

        // A list where only another agent changed keeps it; a new revision of this one drops it.
        yield* listAgents("agents-2", [
          agent,
          { ...agent, agentId: "del", instanceId: NablaInstanceId.make("nabla-del") },
        ]);
        yield* resolveFor();
        expect(requests).toHaveLength(2);
        yield* listAgents("agents-3", [{ ...agent, revision: 4 }]);
        expect(
          yield* resolver.overlayFor({ threadId, runtimePolicy: policy }).pipe(Effect.flip),
        ).toMatchObject({
          _tag: "NablaAgentOverlayMissingError",
          agentId: "code_reviewer",
          revision: 3,
        });
      }).pipe(Effect.provide(layer));
    },
  );

  // Under a ceiling, an approval's "Allow for session" cannot switch Claude's mode above it.
  it.effect.each([
    {
      name: "the overlay's",
      overlayCeiling: "approval-required" as const,
      managed: undefined,
      expected: "approval-required",
    },
    {
      name: "the administrator's",
      overlayCeiling: null,
      managed: "approval-required" as const,
      expected: "approval-required",
    },
    {
      name: "the agent's",
      overlayCeiling: null,
      managed: "full-access" as const,
      expected: "auto-accept-edits",
    },
  ])(
    "holds an agent's turn to its lowest ceiling, here $name",
    ({ overlayCeiling, managed, expected }) => {
      const { layer } = makeResolver(() =>
        Effect.succeed({ ...overlay, runtimeModeCeiling: overlayCeiling }),
      );
      return Effect.gen(function* () {
        yield* listAgents("agents-1", [agent]);
        const policy = yield* resolveFor({
          runtimeMode: "approval-required",
          runtimePolicy:
            managed === undefined ? runtimePolicy : { ...runtimePolicy, maxRuntimeMode: managed },
        });
        expect(policy.maxRuntimeMode).toBe(expected);
      }).pipe(Effect.provide(layer));
    },
  );

  it.effect.each(["claudeAgent", "codex", "antigravity", "localModel", "acpRegistry"])(
    "leaves the mode open for an agent without a ceiling, on %s",
    (baseDriver) => {
      const { layer } = makeResolver(() =>
        Effect.succeed({ ...overlay, runtimeModeCeiling: null }),
      );
      return Effect.gen(function* () {
        yield* listAgents("agents-1", [{ ...agent, baseDriver, runtimeModeCeiling: null }]);
        const policy = yield* resolveFor({ runtimeMode: "full-access" });
        expect(policy).toEqual({
          ...runtimePolicy,
          agentProfile: { id: "code_reviewer", revision: 3 },
        });
      }).pipe(Effect.provide(layer));
    },
  );

  it.effect.each([
    { name: "the agent is not listed", agents: [], input: {}, code: "agent_unavailable" },
    {
      name: "the agent is off for chat",
      agents: [{ ...agent, enabled: false }],
      input: {},
      code: "agent_unavailable",
    },
    {
      name: "Nabla lists the agent with a refusal",
      agents: [{ ...agent, refusal: { code: "isolated_harness", message: "Runs isolated." } }],
      input: {},
      code: "isolated_harness",
    },
    {
      name: "the agent's base driver does not apply overlays yet",
      agents: [{ ...agent, baseDriver: "cursor" }],
      input: {},
      code: "unsupported_base",
    },
    {
      name: "Nabla names no base driver for the agent",
      agents: [{ ...agent, baseDriver: null }],
      input: {},
      code: "unsupported_base",
    },
    {
      name: "the model is not one the agent allows",
      agents: [agent],
      input: { model: "claude-opus-5-5" },
      code: "model_not_allowed",
    },
    {
      name: "the thread's mode is above the agent's ceiling",
      agents: [agent],
      input: { runtimeMode: "full-access" as const },
      code: "runtime_mode_above_ceiling",
    },
    {
      name: "the thread has no workspace",
      agents: [agent],
      input: { runtimePolicy: { ...runtimePolicy, cwd: null } },
      code: "workspace_missing",
    },
  ])("refuses before asking for an overlay when $name", ({ agents, input, code }) => {
    const { requests, layer } = makeResolver(() => Effect.succeed(overlay));
    return Effect.gen(function* () {
      yield* listAgents("agents-1", agents);
      expect(yield* resolveFor(input).pipe(Effect.flip)).toMatchObject({
        _tag: "NablaAgentRefusedError",
        instanceId: reviewer,
        code,
      });
      expect(requests).toEqual([]);
    }).pipe(Effect.provide(layer));
  });

  it.effect.each([
    {
      name: "the overlay carries a refusal",
      answer: Effect.succeed({
        ...overlay,
        refusal: { code: "disabled", message: "Turned off.", hint: "Turn it on in Nabla." },
      }),
      code: "disabled",
      message: "Turned off. Turn it on in Nabla.",
    },
    {
      name: "the overlay is for another revision",
      answer: Effect.succeed({ ...overlay, revision: 4 }),
      code: "agent_changed",
      message: "Code reviewer changed in Nabla while this turn started. Send the message again.",
    },
    {
      // The refusal reads before the revision, so Nabla's echoed revision never matters.
      name: "Nabla no longer has the agent",
      answer: Effect.succeed({
        ...overlay,
        revision: 0,
        instructions: "",
        mcpServers: {},
        allowedTools: [],
        disallowedTools: [],
        additionalDirectories: [],
        model: null,
        effort: null,
        runtimeModeCeiling: null,
        refusal: { code: "unknown_agent", message: "Nabla has no specialized agent with this id." },
      }),
      code: "unknown_agent",
      message: "Nabla has no specialized agent with this id.",
    },
    {
      name: "Nabla is unreachable",
      answer: Effect.fail(
        new NablaControlPlane.NablaControlPlaneUnreachableError({
          operation: "overlay",
          reason: "timeout",
        }),
      ),
      code: "nabla_timeout",
      message: NablaAgentOverlayResolver.NABLA_UNREACHABLE_MESSAGE,
    },
  ])("refuses and caches nothing when $name", ({ answer, code, message }) => {
    const { requests, layer } = makeResolver(() => answer);
    return Effect.gen(function* () {
      yield* listAgents("agents-1", [agent]);
      const resolver = yield* NablaAgentOverlayResolver.NablaAgentOverlayResolver;
      expect(yield* resolveFor().pipe(Effect.flip)).toMatchObject({ code, message });
      const marked = { ...runtimePolicy, agentProfile: { id: "code_reviewer", revision: 3 } };
      expect(
        (yield* resolver.overlayFor({ threadId, runtimePolicy: marked }).pipe(Effect.flip))._tag,
      ).toBe("NablaAgentOverlayMissingError");
      yield* resolveFor().pipe(Effect.ignore);
      expect(requests).toHaveLength(2);
    }).pipe(Effect.provide(layer));
  });

  // The registry reads the list every ten seconds: nobody waits for that after a change in Nabla.
  it.effect("starts a turn with the agent as Nabla has it now, in an open thread too", () => {
    const other = { ...agent, agentId: "del", instanceId: NablaInstanceId.make("nabla-del") };
    let latest: ReadonlyArray<NablaEngineAgent> = [agent, other];
    const { requests, layer } = makeResolver(
      ({ revision }) => Effect.succeed({ ...overlay, revision, instructions: `Set ${revision}.` }),
      Effect.sync(() => latest),
    );
    return Effect.gen(function* () {
      yield* listAgents("agents-1", [agent, other]);
      const resolver = yield* NablaAgentOverlayResolver.NablaAgentOverlayResolver;
      const directory = yield* NablaAgentDirectory.NablaAgentDirectory;
      yield* resolveFor();
      expect(requests.map(({ revision }) => revision)).toEqual([3]);

      latest = [
        { ...agent, revision: 4, effort: "low" },
        { ...other, revision: 9 },
      ];
      for (const thread of [threadId, otherThreadId]) {
        const policy = yield* resolveFor({ threadId: thread });
        expect(policy.agentProfile).toEqual({ id: "code_reviewer", revision: 4 });
        expect(
          yield* resolver.overlayFor({ threadId: thread, runtimePolicy: policy }),
        ).toMatchObject({ instructions: "Set 4." });
      }
      expect(requests.map(({ revision }) => revision)).toEqual([3, 4, 4]);

      // The turn refreshed its own agent; the rest of the list stays the registry's to change.
      const { agents } = yield* directory.snapshot;
      expect(agents).toEqual([{ ...agent, revision: 4, effort: "low" }, other]);
      yield* resolveFor();
      expect(requests).toHaveLength(3);
    }).pipe(Effect.provide(layer));
  });

  it.effect.each([
    { name: "was turned off", latest: { enabled: false }, code: "agent_unavailable" },
    {
      name: "now has a refusal",
      latest: { refusal: { code: "isolated_harness", message: "Runs isolated." } },
      code: "isolated_harness",
    },
    {
      name: "now has a lower ceiling",
      latest: { runtimeModeCeiling: "approval-required" as const },
      code: "runtime_mode_above_ceiling",
    },
  ])("refuses an agent that a moment ago $name", ({ latest, code }) => {
    const { requests, layer } = makeResolver(
      () => Effect.succeed(overlay),
      Effect.succeed([{ ...agent, revision: 4, ...latest }]),
    );
    return Effect.gen(function* () {
      yield* listAgents("agents-1", [agent]);
      expect(yield* resolveFor().pipe(Effect.flip)).toMatchObject({ code });
      expect(requests).toEqual([]);
    }).pipe(Effect.provide(layer));
  });

  // Its provider instance still runs the old way until the registry registers it anew.
  it.effect.each([
    { name: "base", listed: {}, latest: { baseDriver: "codex" } },
    { name: "account home", listed: {}, latest: { homePath: "C:/accounts/second" } },
    { name: "account", listed: { accountVersion: "a" }, latest: { accountVersion: "b" } },
    { name: "server", listed: {}, latest: { serverUrl: "http://127.0.0.1:47600" } },
    { name: "model", listed: {}, latest: { model: "claude-opus-5-5" } },
    { name: "models", listed: {}, latest: { allowedModels: [] } },
    { name: "coding agent", listed: { harness: "dsh" }, latest: { harness: "other" } },
    {
      name: "launch",
      listed: { launch: { command: "python", args: ["old"] } },
      latest: { launch: { command: "python", args: ["new"] } },
    },
    {
      name: "refusal, now gone",
      listed: { refusal: { code: "off", message: "Off." } },
      latest: {},
    },
  ])("leaves an agent's new $name to the registry", ({ listed, latest }) => {
    const known = { ...agent, ...listed };
    const { layer } = makeResolver(
      () => Effect.succeed({ ...overlay, revision: 4 }),
      Effect.succeed([{ ...agent, revision: 4, ...latest }]),
    );
    return Effect.gen(function* () {
      yield* listAgents("agents-1", [known]);
      const directory = yield* NablaAgentDirectory.NablaAgentDirectory;
      expect((yield* resolveFor().pipe(Effect.flip)).code).toBe(
        known.refusal?.code ?? "agent_changed",
      );
      expect((yield* directory.snapshot).agents).toEqual([known]);
    }).pipe(Effect.provide(layer));
  });

  it.effect("starts with the agent it knows when Nabla takes too long to list them", () => {
    const { requests, layer } = makeResolver(() => Effect.succeed(overlay), Effect.never);
    return Effect.gen(function* () {
      yield* listAgents("agents-1", [agent]);
      const started = yield* resolveFor().pipe(Effect.forkChild);
      yield* TestClock.adjust("2 seconds");
      expect((yield* Fiber.join(started)).agentProfile?.revision).toBe(3);
      expect(requests).toHaveLength(1);
    }).pipe(Effect.provide(layer));
  });

  it.effect("loads the overlay of an agent on a Codex base like a Claude one", () => {
    const { requests, layer } = makeResolver(() => Effect.succeed(overlay));
    return Effect.gen(function* () {
      yield* listAgents("agents-1", [
        { ...agent, baseDriver: "codex", model: "gpt-5.4", allowedModels: ["gpt-5.4"] },
      ]);
      const resolver = yield* NablaAgentOverlayResolver.NablaAgentOverlayResolver;
      const policy = yield* resolveFor({ model: "gpt-5.4" });

      expect(policy.agentProfile).toEqual({ id: "code_reviewer", revision: 3 });
      expect(requests.map((request) => request.model)).toEqual(["gpt-5.4"]);
      expect(yield* resolver.overlayFor({ threadId, runtimePolicy: policy })).toEqual(overlay);
      // Its ceiling and allowed models hold as for any agent.
      expect(
        (yield* resolveFor({ model: "gpt-5.4", runtimeMode: "full-access" }).pipe(Effect.flip))
          .code,
      ).toBe("runtime_mode_above_ceiling");
      expect((yield* resolveFor({ model: "gpt-5.5" }).pipe(Effect.flip)).code).toBe(
        "model_not_allowed",
      );
    }).pipe(Effect.provide(layer));
  });

  it.effect("runs an agent on every revision of its Labs model, and names it in a refusal", () => {
    const { layer } = makeResolver(() => Effect.succeed(overlay));
    return Effect.gen(function* () {
      const endpoint = "ep_0123456789abcdef";
      yield* listAgents("agents-1", [
        {
          ...agent,
          baseDriver: "localModel",
          model: endpoint,
          allowedModels: [endpoint],
          modelLabel: "Ticket sorter",
        },
      ]);
      for (const model of [endpoint, `labs:${endpoint}@r1`, `labs:${endpoint}@r2`]) {
        expect((yield* resolveFor({ model })).agentProfile, model).toEqual({
          id: "code_reviewer",
          revision: 3,
        });
      }
      expect(
        yield* resolveFor({ model: "labs:ep_ffffffffffffffff@r1" }).pipe(Effect.flip),
      ).toMatchObject({
        code: "model_not_allowed",
        message: "Code reviewer runs only on Ticket sorter.",
      });
    }).pipe(Effect.provide(layer));
  });

  it.effect("names an agent's DeepSeek model as a person knows it in a refusal", () => {
    const { layer } = makeResolver(() => Effect.succeed({ ...overlay, readOnly: true }));
    return Effect.gen(function* () {
      const model = "deepseek-official/deepseek-v4-pro";
      const onDeepSeek = {
        ...agent,
        baseDriver: "acpRegistry",
        harness: "dsh",
        model,
        allowedModels: [model],
      };
      yield* listAgents("agents-1", [{ ...onDeepSeek, modelLabel: "DeepSeek V4 Pro" }]);
      const resolver = yield* NablaAgentOverlayResolver.NablaAgentOverlayResolver;
      const policy = yield* resolveFor({ model });
      // What makes the agent read-only reaches its adapter.
      expect(yield* resolver.overlayFor({ threadId, runtimePolicy: policy })).toMatchObject({
        readOnly: true,
      });
      const other = "deepseek-official/deepseek-flash";
      expect((yield* resolveFor({ model: other }).pipe(Effect.flip)).message).toBe(
        "Code reviewer runs only on DeepSeek V4 Pro.",
      );
      // A name Nabla could not show leaves the provider's own.
      yield* listAgents("agents-2", [{ ...onDeepSeek, modelLabel: null }]);
      expect((yield* resolveFor({ model: other }).pipe(Effect.flip)).message).toBe(
        `Code reviewer runs only on ${model}.`,
      );
    }).pipe(Effect.provide(layer));
  });

  it.effect("checks every turn against the ceiling of the overlay it keeps", () => {
    const { requests, layer } = makeResolver(() =>
      Effect.succeed({ ...overlay, runtimeModeCeiling: "approval-required" as const }),
    );
    return Effect.gen(function* () {
      yield* listAgents("agents-1", [agent]);
      expect(yield* resolveFor().pipe(Effect.flip)).toMatchObject({
        code: "runtime_mode_above_ceiling",
        message:
          "Code reviewer limits threads to Supervised. Switch this thread's mode to continue.",
      });
      const policy = yield* resolveFor({ runtimeMode: "approval-required" });
      expect(policy.agentProfile).toEqual({ id: "code_reviewer", revision: 3 });
      expect(requests).toHaveLength(1);
    }).pipe(Effect.provide(layer));
  });

  it.effect("starts only contract-shaped MCP servers and pre-approves only their tools", () => {
    const { layer } = makeResolver(() =>
      Effect.succeed({
        ...overlay,
        mcpServers: {
          "nabla-design": designServer,
          "nabla-apps": appsServer,
          "nabla-engine": { ...designServer, env: {} },
          [(LIVE_INSTALL_MCP_SERVER_NAMES[1] ?? "live-direct").toUpperCase()]: {
            ...designServer,
            env: {},
          },
          [`${LIVE_INSTALL_MCP_SERVER_NAMES[0] ?? "live"}-extra`]: { ...designServer, env: {} },
          "nabla-keys": {
            ...designServer,
            env: { ...designServer.env, OPENAI_API_KEY: "sk-fixture" },
          },
          "nabla-smuggled": { ...designServer, env: { PYTHONIOENCODING: "utf-8; rm -rf /" } },
          "nabla-relative": { ...designServer, env: { NABLA_ROOT: "nabla-data" } },
        },
        allowedTools: [
          "mcp__nabla-design__*",
          "mcp__nabla-keys__*",
          "Bash",
          "mcp__nabla-engine__*",
        ],
      }),
    );
    return Effect.gen(function* () {
      yield* listAgents("agents-1", [agent]);
      const resolver = yield* NablaAgentOverlayResolver.NablaAgentOverlayResolver;
      const policy = yield* resolveFor();
      const applied = yield* resolver.overlayFor({ threadId, runtimePolicy: policy });

      expect(Object.keys(applied?.mcpServers ?? {})).toEqual(["nabla-design", "nabla-apps"]);
      expect(applied?.mcpServers["nabla-apps"]).toEqual(appsServer);
      expect(applied?.allowedTools).toEqual(["mcp__nabla-design__*"]);
    }).pipe(Effect.provide(layer));
  });

  it.effect("fails closed for a turn marked with an agent when no resolver is provided", () =>
    Effect.gen(function* () {
      const resolver = yield* NablaAgentOverlayResolver.NablaAgentOverlayResolver;
      expect(yield* resolver.overlayFor({ threadId, runtimePolicy })).toBeUndefined();
      const marked = { ...runtimePolicy, agentProfile: { id: "code_reviewer", revision: 3 } };
      expect(
        (yield* resolver.overlayFor({ threadId, runtimePolicy: marked }).pipe(Effect.flip))._tag,
      ).toBe("NablaAgentOverlayMissingError");
    }),
  );
});
