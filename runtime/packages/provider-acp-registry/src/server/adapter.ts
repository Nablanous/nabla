import {
  extractClaudeSubagentUpdate,
  extractClaudeSubagentSessionEvent,
  isClaudeProvisionalSubagentTool,
} from "./claudeAcp.ts";
import {
  normalizeDevinSessionUpdate,
  normalizeDevinToolCall,
  extractDevinSubagentUpdate,
  devinAnswerablePermissionOptions,
} from "./devinAcp.ts";
import { deepSeekSandboxMode, isDeepSeekHarness, makeDeepSeekFlavor } from "./deepseekAcp.ts";
import { extractDroidElicitationForm } from "./droidAcp.ts";
import {
  askingAgent,
  carryNablaAgent,
  folderAgentOf,
  harnessExitCause,
  holdBackCommands,
  isGrok,
  isNablaHarness,
  loadNablaAgent,
  makeAskingFlavor,
  nablaAgentOnlyReads,
  nablaHarnessFlavor,
  offeredModes,
  startAsking,
  startInProject,
  withNablaAgentTools,
} from "./nablaHarness.ts";
import { extractOmpElicitationForm } from "./ompAcp.ts";
import { extractOpenCodeElicitationForm } from "./opencodeAcp.ts";
import {
  copilotClientCapabilitiesMeta,
  extractCopilotSubagentUpdate,
  isCopilotLostSessionError,
  makeCopilotSubagentRouting,
} from "./copilotAcp.ts";
import { prefersHttpMcpTransport } from "./mcpTransport.ts";
import { defaultInstanceIdForDriver, ProviderDriverKind } from "@nabla-engine/contracts";
import { readCustomModelEntries } from "@nabla-engine/shared/model";
import { AcpRegistrySettings } from "../settings.ts";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import { resolveSelfInvocation, type SelfInvocation } from "@nabla-engine/shared/nodeRuntime";
import * as SecureRandom from "effect/crypto/SecureRandom";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Path from "effect/Path";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Schema from "effect/Schema";
import type * as Scope from "effect/Scope";
import * as ChildProcessSpawner from "effect/process/ChildProcessSpawner";
import * as EffectAcpErrors from "@nabla-engine/effect-acp/errors";

import * as McpProviderSessions from "@nabla-engine/provider-core/server/McpProviderSessions";
import * as ProviderContinuationRequests from "@nabla-engine/provider-core/server/ProviderContinuationRequests";
import * as ProviderHost from "@nabla-engine/provider-core/server/ProviderHost";
import {
  normalizeAcpRegistryCommands,
  normalizeAcpRegistryLiveConfiguration,
  normalizeAcpRegistryWebUrl,
} from "./probe.ts";
import * as AcpRegistrySupport from "./AcpRegistrySupport.ts";
import * as AcpRegistryRuntimeCoordinator from "./AcpRegistryRuntimeCoordinator.ts";
import * as AcpSessionRuntime from "@nabla-engine/provider-acp/server/AcpSessionRuntime";
import {
  acpApprovalOptions,
  acpPolicyAsks,
  type AcpRuntimePolicy,
} from "@nabla-engine/provider-acp/server/clientPolicy";
import { makeAcpNativeLoggerFactory } from "@nabla-engine/provider-acp/server/nativeLogging";
import * as ProviderEventLoggers from "@nabla-engine/provider-core/server/ProviderEventLoggers";
import { mergeProviderInstanceEnvironment } from "@nabla-engine/provider-core/server/instanceEnvironment";
import * as IdAllocator from "@nabla-engine/provider-core/server/IdAllocator";
import { makeProviderFailure } from "@nabla-engine/provider-core/server/failure";
import {
  ProviderAdapterDriverCreateError,
  type ProviderAdapterDriver,
  type ProviderAdapterDriverCreateInput,
} from "@nabla-engine/provider-core/server/adapterDriver";
import {
  AcpProviderCapabilitiesV2,
  makeAcpAdapterV2,
  type AcpAdapterV2ExtensionContext,
  type AcpAdapterV2Flavor,
  type AcpAdapterV2RuntimeInput,
} from "@nabla-engine/provider-acp/server/adapter";

export const ACP_REGISTRY_PROVIDER = ProviderDriverKind.make("acpRegistry");
export const ACP_REGISTRY_DEFAULT_INSTANCE_ID = defaultInstanceIdForDriver(ACP_REGISTRY_PROVIDER);

const DEFAULT_ACP_REGISTRY_SETTINGS = Schema.decodeSync(AcpRegistrySettings)({});
const isAcpRequestError = Schema.is(EffectAcpErrors.AcpRequestError);

export interface AcpRegistryAdapterV2Options {
  readonly instanceId: Parameters<typeof makeAcpAdapterV2>[0]["instanceId"];
  readonly settings: AcpRegistrySettings;
  readonly environment: NodeJS.ProcessEnv;
  readonly selfInvocation: SelfInvocation;
  readonly nativeLogging?: Parameters<typeof makeAcpAdapterV2>[0]["nativeLogging"];
  readonly makeRuntime?: (
    input: AcpAdapterV2RuntimeInput,
  ) => Effect.Effect<
    AcpSessionRuntime.AcpSessionRuntime["Service"],
    EffectAcpErrors.AcpError,
    ChildProcessSpawner.ChildProcessSpawner | SecureRandom.SecureRandom | Scope.Scope
  >;
  readonly continuationRequests?: Parameters<typeof makeAcpAdapterV2>[0]["continuationRequests"];
  readonly assertComplete?: Effect.Effect<void, EffectAcpErrors.AcpError>;
}

// Mistral Vibe's application rate-limit code, outside ACP.
const MISTRAL_VIBE_RATE_LIMITED = -31001;

const MistralVibeSessionRetrying = Schema.Struct({
  sessionId: Schema.String,
  category: Schema.Literals(["rate_limited", "server_error", "timed_out", "connection", "unknown"]),
  detail: Schema.String,
});

/** Mistral Vibe (v2.25.5) reports SDK backoff through this ACP extension. */
export function registerMistralVibeAcpExtensions(context: AcpAdapterV2ExtensionContext) {
  return context.runtime.handleExtNotification(
    "_session/retrying",
    MistralVibeSessionRetrying,
    (notice) =>
      context.reportProviderRetry({
        sessionId: notice.sessionId,
        failure: makeProviderFailure({
          message: notice.detail,
          class:
            notice.category === "rate_limited"
              ? "usage_limit"
              : notice.category === "unknown"
                ? "provider_error"
                : "transport_error",
          retryable: true,
        }),
      }),
  );
}

export function acpRegistryPromptFailure(agentId: string, cause: unknown) {
  return makeProviderFailure({
    cause,
    ...(isAcpRequestError(cause)
      ? {
          message: cause.errorMessage,
          code: String(cause.code),
          class:
            agentId === "mistral-vibe" && cause.code === MISTRAL_VIBE_RATE_LIMITED
              ? ("usage_limit" as const)
              : ("provider_error" as const),
        }
      : { class: "provider_error" as const }),
  });
}

/**
 * Nabla: Grok opens a session in the person's own "always approve" or "auto", which leave nothing
 * to Nabla, and offers no mode to switch. Told this, it asks as it does by default. Full access
 * keeps the person's own choice.
 */
export const grokSessionMeta =
  (policy: AcpRuntimePolicy): NonNullable<AcpAdapterV2RuntimeInput["sessionMeta"]> =>
  ({ _meta }) =>
    isGrok(_meta) && acpPolicyAsks(policy) ? { yoloMode: false, autoMode: false } : undefined;

const makeAcpRegistryRuntime = Effect.fnUntraced(function* (
  options: AcpRegistryAdapterV2Options,
  catalog: AcpRegistrySupport.AcpRegistryCatalog["Service"],
  host: ProviderHost.ProviderHost["Service"],
) {
  const agents = yield* ProviderHost.NablaAgentHost;
  const files = { fileSystem: yield* FileSystem.FileSystem, path: yield* Path.Path };
  return (
    input: AcpAdapterV2RuntimeInput,
  ): Effect.Effect<
    AcpSessionRuntime.AcpSessionRuntime["Service"],
    EffectAcpErrors.AcpError,
    ChildProcessSpawner.ChildProcessSpawner | SecureRandom.SecureRandom | Scope.Scope
  > =>
    Effect.gen(function* () {
      const { processEnvironment: given, ...sessionInput } = input;
      // Nabla: the specialized agent this turn runs as, whose tools join the engine's (interface 9d).
      const agent = yield* loadNablaAgent(agents, options.settings, input);
      const agentServers = agent === undefined ? [] : AcpSessionRuntime.overlayMcpServers(agent);
      const runtimeInput = AcpSessionRuntime.withOverlayServers(sessionInput, agentServers);
      // Nabla: dsh reads its sandbox from the environment once, when it starts, and with it where
      // Chat keeps the files a person attached, which it may read without a question.
      const processEnvironment = isDeepSeekHarness(options.settings)
        ? {
            ...given,
            DSH_PERMISSION_MODE:
              agent !== undefined && nablaAgentOnlyReads(agent)
                ? "read-only"
                : deepSeekSandboxMode(input.runtimePolicy),
            DSH_NABLA_ATTACHMENTS: host.paths.attachmentsDir,
          }
        : given;
      const resolved = yield* catalog
        .resolve(options.settings, input.cwd, options.environment)
        .pipe(
          Effect.mapError(
            (cause) =>
              new EffectAcpErrors.AcpSpawnError({
                command: options.settings.agentId || ACP_REGISTRY_PROVIDER,
                cause,
              }),
          ),
        );
      const spawn =
        agent === undefined ? resolved.spawn : yield* carryNablaAgent(files, resolved.spawn, agent);
      const launch =
        processEnvironment === undefined
          ? spawn
          : { ...spawn, env: { ...spawn.env, ...processEnvironment } };
      // Nabla: a project's own settings start programs only where the person trusts them (D890).
      const asksFirst = acpPolicyAsks(input.runtimePolicy);
      const inProject = yield* startInProject(
        options.settings,
        { ...resolved, spawn: launch },
        input.runtimePolicy.folderTrust,
        host.paths.stateDir,
        files,
        asksFirst,
      );
      // Nabla: below full access Gemini CLI, Grok Build and Kimi Code start so that they ask (D881).
      const asking = asksFirst ? askingAgent(options.settings) : undefined;
      const { withSessions, ...start } =
        asking === undefined
          ? { ...inProject.start, withSessions: undefined }
          : yield* startAsking(asking, inProject, host.paths.stateDir, files);
      const context = yield* Layer.build(
        AcpSessionRuntime.layer({
          sessionMeta: grokSessionMeta(input.runtimePolicy),
          ...runtimeInput,
          ...start,
          ...(options.settings.authMethodId ? { authMethodId: options.settings.authMethodId } : {}),
          ...(isNablaHarness(options.settings) ? { exitCause: harnessExitCause } : {}),
          customModels: readCustomModelEntries(options.settings.customModels).map(
            (entry) => entry.slug,
          ),
        }),
      );
      const runtime = yield* Effect.service(AcpSessionRuntime.AcpSessionRuntime).pipe(
        Effect.provide(context),
      );
      return isDeepSeekHarness(options.settings)
        ? withNablaAgentTools(runtime, agentServers, host.connectedTools)
        : holdBackCommands(
            withSessions?.(runtime) ?? runtime,
            options.settings,
            input.runtimePolicy,
          );
    });
});

export const makeAcpRegistryAdapterV2 = Effect.fn("makeAcpRegistryAdapterV2")(function* (
  options: AcpRegistryAdapterV2Options,
) {
  const catalog = yield* AcpRegistrySupport.AcpRegistryCatalog;
  const host = yield* ProviderHost.ProviderHost;
  const runtimeCoordinator = Option.getOrUndefined(
    yield* Effect.serviceOption(AcpRegistryRuntimeCoordinator.AcpRegistryRuntimeCoordinator),
  );
  const registryAgentId = options.settings.source === "local" ? "" : options.settings.agentId;
  const startupKey =
    options.settings.source === "local" ? `local:${options.instanceId}` : registryAgentId;
  const isDevin = registryAgentId === "devin";
  const isOmp =
    options.settings.source === "local" &&
    /^omp(\.exe|\.cmd)?$/i.test(options.settings.commandPath.split(/[\\/]/).pop() ?? "");
  const isOpenCode =
    registryAgentId === "opencode" ||
    registryAgentId === "opencode-v2" ||
    (options.settings.source === "local" &&
      /^opencode(?:-v2)?(\.exe|\.cmd)?$/i.test(
        options.settings.commandPath.split(/[\\/]/).pop() ?? "",
      ));
  // Local installs launch the `copilot` binary directly with no registry id.
  const isCopilot =
    registryAgentId === "github-copilot-cli" ||
    (options.settings.source === "local" &&
      /^copilot(\.exe|\.cmd)?$/i.test(options.settings.commandPath.split(/[\\/]/).pop() ?? ""));
  const isClaude =
    registryAgentId === "claude-acp" ||
    (options.settings.source === "local" &&
      /^claude-agent-acp(\.exe|\.cmd)?$/i.test(
        options.settings.commandPath.split(/[\\/]/).pop() ?? "",
      ));
  const runtimeOptions = isClaude
    ? {
        ...options,
        environment: {
          ...options.environment,
          CLAUDE_AGENT_ACP_EXPERIMENTAL_V2:
            options.environment.CLAUDE_AGENT_ACP_EXPERIMENTAL_V2 ?? "1",
        },
      }
    : options;
  const copilotRouting = isCopilot ? makeCopilotSubagentRouting() : undefined;
  const asking = askingAgent(options.settings);
  // Copilot CLI 1.0.105 rejects stdio MCP servers from the client, and Command Code cannot
  // start the stdio bridge on Windows (it spawns MCP commands through cmd.exe, which splits
  // the unquoted "Nabla (Beta).exe" path). Both take Nabla's MCP endpoint over ACP HTTP.
  const useHttpMcpServers =
    copilotRouting !== undefined || prefersHttpMcpTransport(options.settings);
  const flavor: AcpAdapterV2Flavor = {
    driver: ACP_REGISTRY_PROVIDER,
    folderAgent: folderAgentOf(options.settings),
    ...nablaHarnessFlavor,
    // Cancelling a Copilot prompt also kills the background agents it started.
    capabilities: isCopilot
      ? {
          ...AcpProviderCapabilitiesV2,
          turns: { ...AcpProviderCapabilitiesV2.turns, supportsSteeringByInterruptRestart: false },
        }
      : AcpProviderCapabilitiesV2,
    customModels: readCustomModelEntries(options.settings.customModels).map((entry) => entry.slug),
    compactViaAdvertisedCommand: true,
    promptFailure: (cause) => acpRegistryPromptFailure(registryAgentId, cause),
    approvalOptions: (request) =>
      acpApprovalOptions(isDevin ? devinAnswerablePermissionOptions(request) : request.options),
    ...(registryAgentId === "factory-droid"
      ? { extractElicitationForm: extractDroidElicitationForm }
      : isOmp
        ? { extractElicitationForm: extractOmpElicitationForm }
        : isOpenCode
          ? { extractElicitationForm: extractOpenCodeElicitationForm }
          : {}),
    // glm-acp-agent is the one agent whose per-turn usage a live probe has verified.
    ...(registryAgentId === "glm-acp-agent" ? { reportsPerTurnPromptUsage: true } : {}),
    ...(registryAgentId === "mistral-vibe"
      ? { registerExtensions: registerMistralVibeAcpExtensions }
      : {}),
    ...(isClaude
      ? {
          followAgentWorkState: true,
          extractSubagentUpdate: extractClaudeSubagentUpdate,
          isProvisionalSubagentTool: isClaudeProvisionalSubagentTool,
          extractSubagentSessionEvent: extractClaudeSubagentSessionEvent,
        }
      : {}),
    ...(isDevin
      ? {
          clientCapabilitiesMeta: {
            "cognition.ai/subagentSupport": true,
            "cognition.ai/messageGrouping": true,
          },
          normalizeSessionUpdate: normalizeDevinSessionUpdate,
          normalizeToolCall: normalizeDevinToolCall,
          extractSubagentUpdate: extractDevinSubagentUpdate,
          answerablePermissionOptions: devinAnswerablePermissionOptions,
        }
      : {}),
    ...(copilotRouting === undefined
      ? {}
      : {
          clientCapabilitiesMeta: copilotClientCapabilitiesMeta,
          deferMcpTools: true,
          registerExtensions: copilotRouting.registerExtensions,
          normalizeSessionUpdate: copilotRouting.normalizeSessionUpdate,
          extractSubagentUpdate: extractCopilotSubagentUpdate,
          restartRuntimeAfterPromptError: isCopilotLostSessionError,
          // A finished background agent wakes the root after assistant.idle settled the run.
          enablePostSettleContinuation: true,
          // session/new reports a built-in default, not the model Copilot runs (github/copilot-cli#5363).
          alwaysSetModel: true,
        }),
    ...(asking === undefined ? {} : makeAskingFlavor(asking, host.connectedTools)),
    ...(isDeepSeekHarness(options.settings) ? makeDeepSeekFlavor(host.connectedTools) : {}),
    mcpOverHttp: useHttpMcpServers,
    makeRuntime:
      options.makeRuntime ?? (yield* makeAcpRegistryRuntime(runtimeOptions, catalog, host)),
    ...(runtimeCoordinator === undefined
      ? {}
      : {
          onAvailableCommandsUpdate: (commands) =>
            runtimeCoordinator.publishAvailableCommands(
              options.instanceId,
              normalizeAcpRegistryCommands(commands),
            ),
          // A new Copilot session starts at its own effort, not the one the composer shows.
          ...(isCopilot
            ? {
                unsetOptionDefaults: runtimeCoordinator
                  .getLiveConfiguration(options.instanceId)
                  .pipe(
                    Effect.map(
                      Option.match({
                        onNone: () => [],
                        onSome: ({ configOptions }) =>
                          configOptions.flatMap((descriptor) =>
                            descriptor.type === "select" &&
                            descriptor.role === "reasoning" &&
                            descriptor.currentValue !== undefined
                              ? [{ id: descriptor.id, value: descriptor.currentValue }]
                              : [],
                          ),
                      }),
                    ),
                  ),
              }
            : {}),
          // Nabla: the probe reads every dsh model and its levels; a session knows its own only.
          ...(isDeepSeekHarness(options.settings)
            ? {}
            : {
                onSessionConfigurationUpdate: (configOptions, modeState, modelState, promptImage) =>
                  runtimeCoordinator.publishLiveConfiguration(options.instanceId, {
                    ...normalizeAcpRegistryLiveConfiguration(
                      configOptions,
                      modeState,
                      modelState,
                      offeredModes(options.settings),
                    ),
                    promptImage,
                  }),
              }),
          onUrlElicitation: ({ elicitationId, url, message }) => {
            const normalizedUrl = normalizeAcpRegistryWebUrl(url);
            if (normalizedUrl === undefined || elicitationId.trim().length === 0) {
              return Effect.succeed(false);
            }
            return runtimeCoordinator.requestUrlAuthentication(options.instanceId, {
              elicitationId: elicitationId.trim().slice(0, 256),
              url: normalizedUrl,
              message: message.trim().slice(0, 1_024),
            });
          },
          withRuntimeStartup: <A, E, R>(effect: Effect.Effect<A, E, R>) =>
            runtimeCoordinator.withForegroundStartup(startupKey, effect),
        }),
    ...(options.assertComplete === undefined ? {} : { assertComplete: options.assertComplete }),
  };
  return yield* makeAcpAdapterV2({
    instanceId: options.instanceId,
    flavor,
    selfInvocation: options.selfInvocation,
    ...(options.continuationRequests === undefined
      ? {}
      : { continuationRequests: options.continuationRequests }),
    // Devin runs commands through client terminals and has no ask mode over ACP to fall back on.
    ...(isDevin
      ? {
          clientTerminals: {
            environment: options.environment,
            shellCommands: true,
          },
        }
      : {}),
    ...(options.nativeLogging === undefined ? {} : { nativeLogging: options.nativeLogging }),
  });
});

export type AcpRegistryAdapterV2DriverEnv =
  | ChildProcessSpawner.ChildProcessSpawner
  | SecureRandom.SecureRandom
  | FileSystem.FileSystem
  | AcpRegistrySupport.AcpRegistryCatalog
  | IdAllocator.IdAllocatorV2
  | Path.Path
  | McpProviderSessions.McpProviderSessions
  | ProviderEventLoggers.ProviderEventLoggers
  | ProviderHost.ProviderHost;

export const AcpRegistryAdapterV2Driver: ProviderAdapterDriver<
  AcpRegistrySettings,
  AcpRegistryAdapterV2DriverEnv
> = {
  driverKind: ACP_REGISTRY_PROVIDER,
  configSchema: AcpRegistrySettings,
  defaultConfig: (): AcpRegistrySettings => DEFAULT_ACP_REGISTRY_SETTINGS,
  create: Effect.fn("AcpRegistryAdapterV2Driver.create")(
    function* (input: ProviderAdapterDriverCreateInput<AcpRegistrySettings>) {
      const hostEnvironment = yield* HostProcess.Environment;
      const selfInvocation = yield* resolveSelfInvocation();
      const providerEventLoggers = yield* ProviderEventLoggers.ProviderEventLoggers;
      const makeNativeLogger = yield* makeAcpNativeLoggerFactory();
      return yield* makeAcpRegistryAdapterV2({
        instanceId: input.instanceId,
        settings: { ...input.config, enabled: input.enabled },
        environment: yield* mergeProviderInstanceEnvironment(input.environment, hostEnvironment),
        selfInvocation,
        continuationRequests: yield* ProviderContinuationRequests.ProviderContinuationRequests,
        nativeLogging: (threadId) =>
          makeNativeLogger({
            nativeEventLogger: providerEventLoggers.native,
            provider: ACP_REGISTRY_PROVIDER,
            threadId,
          }),
      });
    },
    (effect, input) =>
      effect.pipe(
        Effect.mapError(
          (cause) =>
            new ProviderAdapterDriverCreateError({
              driver: ACP_REGISTRY_PROVIDER,
              instanceId: input.instanceId,
              detail: "Failed to create ACP Registry adapter.",
              cause,
            }),
        ),
      ),
  ),
};
