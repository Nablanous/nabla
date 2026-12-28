import {
  findNablaAgent,
  isNablaInstanceId,
  isRuntimeModeAbove,
  managedRuntimeModeCeilingMessage,
  NABLA_HARNESS_DRIVER,
  type NablaAgentsSnapshot,
  type NablaEngineAgent,
  type NablaOverlay,
  type NablaReason,
  type ProviderInstanceId,
  type RuntimeMode,
  type ThreadId,
} from "@nabla-engine/contracts";
import { NablaHarnessStartError } from "@nabla-engine/provider-core/server/failure";
import type * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import {
  AGENT_SETUP_NOT_LOADED,
  NablaAgentHost,
} from "@nabla-engine/provider-core/server/ProviderHost";
import { isAllowedAgentModel } from "@nabla-engine/shared/model";
import { LIVE_INSTALL_MCP_SERVER_NAMES } from "@nabla-engine/shared/nablaIdentity";
import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Schema from "effect/Schema";

import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";

/** Interface section 3: what an entrance shows while Nabla cannot decide. */
export const NABLA_UNREACHABLE_MESSAGE = "Nabla is not reachable, so this turn was not started.";

/** A control-plane failure as the code and text an entrance shows. */
export const controlPlaneRefusal = (
  error: NablaControlPlane.NablaControlPlaneError,
): { readonly code: string; readonly message: string; readonly hint?: string } => {
  switch (error._tag) {
    case "NablaControlPlaneNotConfiguredError":
      return { code: "nabla_not_configured", message: NABLA_UNREACHABLE_MESSAGE };
    case "NablaControlPlaneUnreachableError":
      return error.reason === "peer_unverified"
        ? { code: "nabla_peer_unverified", message: NABLA_UNREACHABLE_MESSAGE, hint: error.message }
        : {
            code: error.reason === "timeout" ? "nabla_timeout" : "nabla_unreachable",
            message: NABLA_UNREACHABLE_MESSAGE,
          };
    case "NablaControlPlaneHttpError":
      return {
        code: error.code,
        message: error.message,
        ...(error.hint === undefined ? {} : { hint: error.hint }),
      };
    case "NablaControlPlaneDecodeError":
      return { code: "nabla_bad_answer", message: error.message };
  }
};

/** A specialized agent may not run this turn; the thread shows `message`. */
export class NablaAgentRefusedError extends Schema.TaggedError<NablaAgentRefusedError>()(
  "NablaAgentRefusedError",
  {
    instanceId: Schema.String,
    code: Schema.String,
    message: Schema.String,
    cause: Schema.optional(Schema.Defect()),
  },
) {
  static fromReason(instanceId: string, reason: NablaReason): NablaAgentRefusedError {
    return new NablaAgentRefusedError({
      instanceId,
      code: reason.code,
      message: reason.hint ? `${reason.message} ${reason.hint}` : reason.message,
    });
  }
}

/** A turn marked with an agent reached the adapter without the overlay its start resolved. */
export class NablaAgentOverlayMissingError extends Schema.TaggedError<NablaAgentOverlayMissingError>()(
  "NablaAgentOverlayMissingError",
  { agentId: Schema.String, revision: Schema.Number },
) {
  override get message(): string {
    return AGENT_SETUP_NOT_LOADED;
  }
}

export interface NablaAgentOverlayResolverShape {
  readonly threadServers?: (
    threadId: ThreadId,
    instanceId: ProviderInstanceId,
    change?: { name: string; enabled: boolean },
  ) => Effect.Effect<Record<string, { enabled: boolean }> | undefined>;
  /** Checks and loads the agent of a `nabla-*` instance and marks the policy with it. */
  readonly resolve: (input: {
    readonly threadId: ThreadId;
    readonly instanceId: ProviderInstanceId;
    readonly model: string;
    readonly runtimeMode: RuntimeMode;
    readonly runtimePolicy: ProviderAdapter.ProviderAdapterV2RuntimePolicy;
  }) => Effect.Effect<ProviderAdapter.ProviderAdapterV2RuntimePolicy, NablaAgentRefusedError>;
  /** The overlay a turn's policy points at, or undefined for a basic instance. */
  readonly overlayFor: (input: {
    readonly threadId: ThreadId;
    readonly runtimePolicy: ProviderAdapter.ProviderAdapterV2RuntimePolicy;
  }) => Effect.Effect<NablaOverlay | undefined, NablaAgentOverlayMissingError>;
}

/**
 * The overlays of specialized agents (interface 4.2), fetched when a turn on a `nabla-*`
 * instance is admitted and read back by its adapter. Without Nabla, basic instances pass
 * unchanged and a turn marked with an agent finds no overlay.
 */
export class NablaAgentOverlayResolver extends Context.Reference<NablaAgentOverlayResolverShape>(
  "@nabla-engine/server/nabla/NablaAgentOverlayResolver",
  {
    defaultValue: () => ({
      resolve: ({ runtimePolicy }) => Effect.succeed(runtimePolicy),
      overlayFor: ({ runtimePolicy: { agentProfile } }) =>
        agentProfile === undefined
          ? Effect.undefined
          : Effect.fail(
              new NablaAgentOverlayMissingError({
                agentId: agentProfile.id,
                revision: agentProfile.revision,
              }),
            ),
    }),
  },
) {}

// Enough for every agent thread a person keeps open; a turn start refills an evicted one.
const MAX_CACHED_OVERLAYS = 128;

// The turn's admission just reached Nabla, so a slower answer is not worth waiting for.
const REFRESH_TIMEOUT = "2 seconds";

// Drivers whose adapter applies an overlay (interface 9, 9a and 9d).
const OVERLAY_DRIVERS: ReadonlySet<string> = new Set([
  "claudeAgent",
  "codex",
  "antigravity",
  "localModel",
  NABLA_HARNESS_DRIVER,
]);

// Bases whose own names for a model say nothing to a person: a file's path, or a provider's route.
const NAMED_BY_NABLA: ReadonlySet<string | null> = new Set(["localModel", NABLA_HARNESS_DRIVER]);

/** The models an agent may run, as a refusal names them: by Nabla's name where its own says little. */
export const allowedModelNames = (
  agent: Pick<NablaEngineAgent, "allowedModels" | "baseDriver" | "modelLabel">,
): string =>
  NAMED_BY_NABLA.has(agent.baseDriver) && agent.modelLabel
    ? agent.modelLabel
    : agent.allowedModels.join(", ");

// Interface 4.2: an overlay server's environment holds only these, with values of these shapes.
const OVERLAY_ENVIRONMENT = new Map<string, RegExp>([
  ["NABLA_ROOT", /^(?:[A-Za-z]:[\\/]|[\\/])[^\0\r\n]*$/u],
  ["PYTHONUTF8", /^[01]$/u],
  ["PYTHONIOENCODING", /^[A-Za-z0-9_.:-]{1,64}$/u],
]);

const ENGINE_MCP_SERVER_PREFIX: string = "nabla-engine";

/** True when an overlay server name collides with the engine's own key or a live upstream server key. */
export const isReservedEngineMcpServerName = (name: string): boolean => {
  const lower = name.toLowerCase();
  return (
    lower.startsWith(ENGINE_MCP_SERVER_PREFIX.toLowerCase()) ||
    LIVE_INSTALL_MCP_SERVER_NAMES.some((live) => lower.startsWith(live.toLowerCase()))
  );
};

/** An overlay server the engine may start: never an engine or live-install name, with the contract's env only. */
export const isUsableOverlayServer = (name: string, server: NablaOverlay["mcpServers"][string]) =>
  !isReservedEngineMcpServerName(name) &&
  Object.entries(server.env).every(
    ([key, value]) => OVERLAY_ENVIRONMENT.get(key)?.test(value) === true,
  );

/**
 * What the engine applies of an overlay: MCP servers other than `nabla-engine` whose environment holds
 * only the contract's variables, and pre-approvals only for those servers' tools, so an overlay
 * never approves the agent's built-in tools above the thread's mode.
 */
const usableOverlay = (overlay: NablaOverlay): NablaOverlay => {
  const mcpServers = Object.fromEntries(
    Object.entries(overlay.mcpServers).filter(([name, server]) =>
      isUsableOverlayServer(name, server),
    ),
  );
  const toolPrefixes = Object.keys(mcpServers).map((name) => `mcp__${name}`);
  return {
    ...overlay,
    mcpServers,
    allowedTools: overlay.allowedTools.filter((tool) =>
      toolPrefixes.some((prefix) => tool === prefix || tool.startsWith(`${prefix}__`)),
    ),
  };
};

/**
 * The lowest ceiling an agent's turn runs under, as the policy's `maxRuntimeMode`. Adapters treat
 * it as a managed ceiling, so a native mode switch, such as Claude's "Allow for session", cannot
 * lift a live session above it.
 */
const lowestCeiling = (ceilings: ReadonlyArray<RuntimeMode | null | undefined>) =>
  ceilings.reduce<RuntimeMode | undefined>(
    (lowest, ceiling) =>
      ceiling == null || (lowest !== undefined && !isRuntimeModeAbove(lowest, ceiling))
        ? lowest
        : ceiling,
    undefined,
  );

/** What an agent's provider instance is registered with. Only the registry applies a change of it. */
const registeredAs = (agent: NablaEngineAgent) =>
  JSON.stringify([
    agent.baseDriver,
    agent.homePath,
    agent.accountVersion,
    agent.serverUrl,
    agent.model,
    agent.allowedModels,
    agent.harness,
    agent.launch,
  ]);

const cacheKey = (agentId: string, revision: number, threadId: string) =>
  JSON.stringify([agentId, revision, threadId]);

interface CachedOverlay {
  readonly disabled: Set<string>;
  readonly agentId: string;
  readonly revision: number;
  readonly overlay: NablaOverlay;
}

const make = Effect.gen(function* () {
  const controlPlane = yield* NablaControlPlane.NablaControlPlane;
  const directory = yield* NablaAgentDirectory.NablaAgentDirectory;
  const cache = new Map<string, CachedOverlay>();
  let cachedDirectoryRevision: string | undefined;

  // A new agent list drops the overlays of agents it changed or removed, and only those.
  const currentSnapshot = directory.snapshot.pipe(
    Effect.tap((snapshot: NablaAgentsSnapshot) =>
      Effect.sync(() => {
        if (snapshot.revision === cachedDirectoryRevision) return;
        cachedDirectoryRevision = snapshot.revision;
        const revisions = new Map(snapshot.agents.map((agent) => [agent.agentId, agent.revision]));
        for (const [key, entry] of cache) {
          if (revisions.get(entry.agentId) !== entry.revision) cache.delete(key);
        }
      }),
    ),
  );

  /**
   * The list is as old as the registry's last read, so a turn reads its own agent again: what a
   * person just changed counts from their next message. An agent that now runs another way, or only
   * now can run, waits for the registry, and so does everything while Nabla does not answer.
   */
  const refreshAgent = Effect.fn("NablaAgentOverlayResolver.refreshAgent")(function* (
    instanceId: ProviderInstanceId,
  ) {
    const listed = findNablaAgent((yield* directory.snapshot).agents, "instanceId", instanceId);
    if (listed === undefined || !listed.enabled || listed.refusal !== null) return;
    const answer = yield* controlPlane
      .listAgents()
      .pipe(Effect.timeoutOption(REFRESH_TIMEOUT), Effect.orElseSucceed(Option.none));
    if (Option.isNone(answer)) return;
    const latest = answer.value.agents.find((agent) => agent.agentId === listed.agentId);
    if (
      latest === undefined ||
      latest.revision === listed.revision ||
      registeredAs(latest) !== registeredAs(listed)
    ) {
      return;
    }
    yield* directory.refresh(latest);
  });

  const remember = (key: string, entry: CachedOverlay) =>
    Effect.sync(() => {
      cache.delete(key);
      cache.set(key, entry);
      if (cache.size > MAX_CACHED_OVERLAYS) {
        const oldest = cache.keys().next();
        if (oldest.done !== true) cache.delete(oldest.value);
      }
    });

  const fetchOverlay = Effect.fn("NablaAgentOverlayResolver.fetchOverlay")(function* (
    agent: NablaEngineAgent,
    input: {
      readonly threadId: ThreadId;
      readonly model: string;
      readonly runtimeMode: RuntimeMode;
      readonly cwd: string;
    },
  ) {
    const refuse = (code: string, message: string) =>
      new NablaAgentRefusedError({ instanceId: agent.instanceId, code, message });
    const fetched = yield* controlPlane
      .overlay({
        agentId: agent.agentId,
        revision: agent.revision,
        threadId: input.threadId,
        instanceId: agent.instanceId,
        model: input.model,
        runtimeMode: input.runtimeMode,
        cwd: input.cwd,
      })
      .pipe(
        Effect.mapError(
          (cause) =>
            new NablaAgentRefusedError({
              instanceId: agent.instanceId,
              ...controlPlaneRefusal(cause),
              cause,
            }),
        ),
      );
    if (fetched.refusal !== null) {
      return yield* NablaAgentRefusedError.fromReason(agent.instanceId, fetched.refusal);
    }
    if (fetched.agentId !== agent.agentId || fetched.revision !== agent.revision) {
      return yield* refuse(
        "agent_changed",
        `${agent.name} changed in Nabla while this turn started. Send the message again.`,
      );
    }
    const usable = usableOverlay(fetched);
    const droppedServers = Object.keys(fetched.mcpServers).filter(
      (name) => !Object.hasOwn(usable.mcpServers, name),
    );
    const droppedTools = fetched.allowedTools.length - usable.allowedTools.length;
    if (droppedServers.length > 0 || droppedTools > 0) {
      yield* Effect.logWarning("Dropped parts of a Nabla overlay that break the contract", {
        agentId: agent.agentId,
        servers: droppedServers,
        allowedTools: droppedTools,
      });
    }
    return usable;
  });

  return NablaAgentOverlayResolver.of({
    threadServers: Effect.fn("NablaAgentOverlayResolver.threadServers")(
      function* (threadId, instanceId, change) {
        const agent = (yield* currentSnapshot).agents.find(
          (a) => a.instanceId === instanceId && a.enabled,
        );
        const entry = agent && cache.get(cacheKey(agent.agentId, agent.revision, threadId));
        if (!entry) return change ? undefined : {};
        if (change) {
          if (!Object.hasOwn(entry.overlay.mcpServers, change.name)) return undefined;
          if (change.enabled) entry.disabled.delete(change.name);
          else entry.disabled.add(change.name);
        }
        return Object.fromEntries(
          Object.keys(entry.overlay.mcpServers).map((name) => [
            name,
            { enabled: !entry.disabled.has(name) },
          ]),
        );
      },
    ),
    resolve: Effect.fn("NablaAgentOverlayResolver.resolve")(function* (input) {
      if (!isNablaInstanceId(input.instanceId)) return input.runtimePolicy;
      const refuse = (code: string, message: string) =>
        new NablaAgentRefusedError({ instanceId: input.instanceId, code, message });
      yield* refreshAgent(input.instanceId);
      const snapshot = yield* currentSnapshot;
      const agent = findNablaAgent(snapshot.agents, "instanceId", input.instanceId);
      if (agent === undefined || !agent.enabled) {
        return yield* refuse(
          "agent_unavailable",
          "This Nabla agent is not available in chat. Check that it is on for chat in Nabla.",
        );
      }
      if (agent.refusal !== null) {
        return yield* NablaAgentRefusedError.fromReason(input.instanceId, agent.refusal);
      }
      // A base whose adapter ignores the overlay would run the agent without it.
      if (agent.baseDriver === null || !OVERLAY_DRIVERS.has(agent.baseDriver)) {
        return yield* refuse(
          "unsupported_base",
          agent.baseDriver === null
            ? `Chat cannot run ${agent.name} yet: Nabla names no base for it.`
            : `${agent.name} runs on ${agent.baseDriver}, which chat cannot run agents on yet.`,
        );
      }
      if (!isAllowedAgentModel(agent.allowedModels, input.model)) {
        return yield* refuse(
          "model_not_allowed",
          NAMED_BY_NABLA.has(agent.baseDriver)
            ? `${agent.name} runs only on ${allowedModelNames(agent)}.`
            : `${agent.name} cannot use ${input.model}. Pick ${allowedModelNames(agent)}.`,
        );
      }
      const aboveCeiling = (ceiling: RuntimeMode | null) =>
        ceiling !== null && isRuntimeModeAbove(input.runtimeMode, ceiling)
          ? refuse(
              "runtime_mode_above_ceiling",
              `${managedRuntimeModeCeilingMessage(agent.name, ceiling)} Switch this thread's mode to continue.`,
            )
          : undefined;
      const agentCeiling = aboveCeiling(agent.runtimeModeCeiling);
      if (agentCeiling !== undefined) return yield* agentCeiling;
      const cwd = input.runtimePolicy.cwd;
      if (cwd === null || cwd.trim().length === 0) {
        return yield* refuse("workspace_missing", `${agent.name} needs a project folder to run.`);
      }
      const key = cacheKey(agent.agentId, agent.revision, input.threadId);
      const overlay =
        cache.get(key)?.overlay ??
        (yield* fetchOverlay(agent, { ...input, cwd }).pipe(
          Effect.tap((fetched) =>
            remember(key, {
              disabled: new Set(),
              agentId: agent.agentId,
              revision: agent.revision,
              overlay: fetched,
            }),
          ),
        ));
      const overlayCeiling = aboveCeiling(overlay.runtimeModeCeiling);
      if (overlayCeiling !== undefined) return yield* overlayCeiling;
      const maxRuntimeMode = lowestCeiling([
        input.runtimePolicy.maxRuntimeMode,
        agent.runtimeModeCeiling,
        overlay.runtimeModeCeiling,
      ]);
      return {
        ...input.runtimePolicy,
        ...(maxRuntimeMode === undefined ? {} : { maxRuntimeMode }),
        agentProfile: { id: agent.agentId, revision: agent.revision },
      };
    }),
    overlayFor: Effect.fn("NablaAgentOverlayResolver.overlayFor")(function* ({
      threadId,
      runtimePolicy,
    }) {
      const profile = runtimePolicy.agentProfile;
      if (profile === undefined) return undefined;
      yield* currentSnapshot;
      const cached = cache.get(cacheKey(profile.id, profile.revision, threadId));
      if (cached === undefined) {
        return yield* new NablaAgentOverlayMissingError({
          agentId: profile.id,
          revision: profile.revision,
        });
      }
      if (!cached.disabled.size) return cached.overlay;
      return usableOverlay({
        ...cached.overlay,
        mcpServers: Object.fromEntries(
          Object.entries(cached.overlay.mcpServers).filter(([name]) => !cached.disabled.has(name)),
        ),
      });
    }),
  });
});

export const layer = Layer.effect(NablaAgentOverlayResolver, make);

/** The same overlays for the provider packages, which cannot reach this app (interface 9d). */
export const hostLayer = Layer.effect(
  NablaAgentHost,
  Effect.gen(function* () {
    const overlays = yield* NablaAgentOverlayResolver;
    const stopped = (reason: string) => new NablaHarnessStartError({ reason, retryable: false });
    return {
      overlayFor: Effect.fn("NablaAgentHost.overlayFor")(function* ({ threadId, runtimePolicy }) {
        if (runtimePolicy.agentProfile === undefined) return undefined;
        if (threadId === undefined) return yield* stopped(AGENT_SETUP_NOT_LOADED);
        return yield* overlays
          .overlayFor({ threadId, runtimePolicy })
          .pipe(Effect.mapError((error) => stopped(error.message)));
      }),
    };
  }),
);
