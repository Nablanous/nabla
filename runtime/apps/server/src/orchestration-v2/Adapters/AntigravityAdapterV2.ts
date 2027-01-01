import {
  ANTIGRAVITY_DEFAULT_MODEL,
  ProviderDriverKind,
  ProviderInstanceId,
  ProviderSetupError,
  ThreadId,
  type OrchestrationV2ProviderCapabilities,
} from "@nabla-engine/contracts";
import { AgentScopeThreadId } from "@nabla-engine/shared/AgentScope";
import type { SelfInvocation } from "@nabla-engine/shared/nodeRuntime";
import * as SecureRandom from "effect/crypto/SecureRandom";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Path from "effect/Path";
import * as Exit from "effect/Exit";
import * as Predicate from "effect/Predicate";
import * as Semaphore from "effect/Semaphore";
import * as Scope from "effect/Scope";
import * as EffectAcpErrors from "@nabla-engine/effect-acp/errors";

import {
  isNablaHarnessStartError,
  NablaHarnessStartError,
} from "@nabla-engine/provider-core/server/failure";
import { folderNotTrusted, folderStart } from "@nabla-engine/provider-core/server/ProviderAdapter";
import * as ProviderHost from "@nabla-engine/provider-core/server/ProviderHost";
import { PULL_REQUEST_LINKING_INSTRUCTIONS } from "@nabla-engine/provider-core/server/runtimeInstructions";
import type { AntigravityAuth } from "../../provider/AntigravityAuth.ts";
import type * as AcpSessionRuntime from "@nabla-engine/provider-acp/server/AcpSessionRuntime";
import {
  antigravityAppendsSystemPrompt,
  antigravityPermissionMode,
  antigravityRuntimeModeForSessionMode,
  applyAntigravityAcpModelSelection,
  buildAntigravityPrompt,
  type AntigravityAcpRuntimeInput,
} from "../../provider/acp/AntigravityAcpSupport.ts";
import {
  ANTIGRAVITY_SUBAGENT_BATCH_TITLE,
  antigravitySubagentLaunches,
  describeAntigravitySubagentLaunches,
} from "../../provider/acp/AntigravityChildWork.ts";
import { readAntigravityClientTextFile } from "../../provider/acp/AntigravityClientFiles.ts";
import { watchAntigravityPromptOutcome } from "../../provider/acp/AntigravityTurnOutcome.ts";
import {
  antigravitySubagentOutput,
  classifyAntigravitySubagentToolCall,
  extractAntigravityUserInputQuestion,
  makeAntigravityReadRepair,
  makeAntigravityUserInputResponse,
  normalizeAntigravityToolCall,
} from "../../provider/acp/AntigravityProtocol.ts";
import { isAntigravitySignInRequiredError } from "../../provider/antigravityAuthSupport.ts";
import {
  ANTIGRAVITY_OVERLAY_NOT_CARRIED,
  antigravityOverlayMcpServers,
  antigravityOverlayRefusal,
  antigravitySystemPromptAppend,
  overlayNeedsSystemPrompt,
  withAntigravityOverlayServers,
} from "../../nabla/antigravityAgentOverlay.ts";
import {
  antigravityAnswers,
  antigravityChatAnswer,
  antigravityRunsUnasked,
  describeAntigravityApproval,
  type AntigravityQuestions,
} from "../../nabla/antigravityApproval.ts";
import { continueAfterDecline } from "../../nabla/antigravityDecline.ts";
import * as NablaAgentOverlayResolver from "../../nabla/NablaAgentOverlayResolver.ts";
import {
  AcpProviderCapabilitiesV2,
  makeAcpAdapterV2,
  type AcpAdapterV2Flavor,
  type AcpAdapterV2RuntimeInput,
} from "@nabla-engine/provider-acp/server/adapter";
import {
  acpPermissionDisposition,
  acpPolicyAsks,
} from "@nabla-engine/provider-acp/server/clientPolicy";

const ANTIGRAVITY_PROVIDER = ProviderDriverKind.make("antigravity");

const AntigravityProviderCapabilitiesV2 = {
  ...AcpProviderCapabilitiesV2,
  sessions: {
    ...AcpProviderCapabilitiesV2.sessions,
    supportsModelSwitchInSession: true,
    supportsRuntimeModeSwitchInSession: true,
  },
  tools: {
    ...AcpProviderCapabilitiesV2.tools,
    supportsMcpTools: true,
  },
  subagents: {
    ...AcpProviderCapabilitiesV2.subagents,
    supportsSubagents: true,
  },
} satisfies OrchestrationV2ProviderCapabilities;

export interface AntigravityAdapterV2Options {
  readonly instanceId: ProviderInstanceId;
  readonly selfInvocation: SelfInvocation;
  readonly makeRuntime: (
    input: Omit<AntigravityAcpRuntimeInput, "spawn" | "childProcessSpawner">,
  ) => Effect.Effect<
    AcpSessionRuntime.AcpSessionRuntime["Service"] & AntigravityQuestions,
    EffectAcpErrors.AcpError | ProviderSetupError,
    Scope.Scope
  >;
  readonly withProcess: AntigravityAuth["withProcess"];
  readonly defaultModel: Effect.Effect<string | undefined>;
  readonly supportsNativeGoals?: Effect.Effect<boolean>;
  readonly onSessionStarted?: (
    started: AcpSessionRuntime.AcpSessionRuntimeStartResult,
    cwd: string,
  ) => Effect.Effect<void>;
  readonly onSessionEvent?: AcpAdapterV2Flavor["onSessionEvent"];
  readonly nativeLogging?: Parameters<typeof makeAcpAdapterV2>[0]["nativeLogging"];
  readonly continuationRequests?: Parameters<typeof makeAcpAdapterV2>[0]["continuationRequests"];
  /** The agent's GEMINI_HOME. Its session logs show turns that ended on an upstream error. */
  readonly profileDirectory?: string;
}

/**
 * Native subagent tools report no child session ids, so children stay read-only.
 * Only permission prompts carry the launch; NativeChildWorkQuery matches their ids by this text.
 */
const extractAntigravitySubagentUpdate: NonNullable<AcpAdapterV2Flavor["extractSubagentUpdate"]> = (
  toolCall,
) => {
  if (classifyAntigravitySubagentToolCall(toolCall) !== "subagent") {
    return undefined;
  }
  const status =
    toolCall.status === "failed" ? "failed" : toolCall.status === "pending" ? "pending" : "running";
  const launches = antigravitySubagentLaunches(toolCall.data.rawInput);
  const launch = launches === undefined ? undefined : describeAntigravitySubagentLaunches(launches);
  return {
    nativeTaskId: toolCall.toolCallId,
    prompt:
      launch?.prompt ??
      antigravitySubagentOutput(toolCall) ??
      toolCall.detail ??
      toolCall.title ??
      ANTIGRAVITY_SUBAGENT_BATCH_TITLE,
    title: launch?.title ?? ANTIGRAVITY_SUBAGENT_BATCH_TITLE,
    model: null,
    status,
    childSessionId: null,
    result: status === "failed" ? (antigravitySubagentOutput(toolCall) ?? null) : null,
  };
};

interface AntigravityFlavorServices {
  readonly random: SecureRandom.SecureRandom["Service"];
  readonly fileSystem: FileSystem.FileSystem;
  readonly path: Path.Path;
  readonly host: ProviderHost.ProviderHost["Service"];
  /** Nabla: the specialized agents' overlays; read from the context when absent. */
  readonly nablaOverlays?: NablaAgentOverlayResolver.NablaAgentOverlayResolverShape;
}

export function makeAntigravityAcpAdapterFlavor(
  options: AntigravityAdapterV2Options & AntigravityFlavorServices,
): AcpAdapterV2Flavor {
  const { profileDirectory } = options;
  // Nabla: a program that cannot ask ran here, so a chat that lowers its access starts a new one.
  let someCannotAsk = false;
  const antigravityClientFileRoots = (cwd: string | null) =>
    cwd === null ? [options.host.paths.attachmentsDir] : [cwd, options.host.paths.attachmentsDir];
  // Nabla: a specialized agent's overlay, from the policy its admitted start marked (interface 9).
  const agentOverlay = Effect.fnUntraced(function* (input: AcpAdapterV2RuntimeInput) {
    if (input.runtimePolicy.agentProfile === undefined) return undefined;
    const overlays =
      options.nablaOverlays ?? (yield* NablaAgentOverlayResolver.NablaAgentOverlayResolver);
    const threadId = yield* AgentScopeThreadId;
    const refuse = (detail: string, cause?: unknown) =>
      new ProviderSetupError({ instanceId: options.instanceId, operation: "start", detail, cause });
    if (threadId === undefined) {
      return yield* refuse(
        new NablaAgentOverlayResolver.NablaAgentOverlayMissingError({
          agentId: input.runtimePolicy.agentProfile.id,
          revision: input.runtimePolicy.agentProfile.revision,
        }).message,
      );
    }
    const overlay = yield* overlays
      .overlayFor({ threadId: ThreadId.make(threadId), runtimePolicy: input.runtimePolicy })
      .pipe(Effect.mapError((error) => refuse(error.message, error)));
    const refusal = antigravityOverlayRefusal(overlay);
    return refusal === undefined ? overlay : yield* refuse(refusal);
  });
  const refused = (reason: string) =>
    new EffectAcpErrors.AcpTransportError({
      detail: reason,
      cause: new NablaHarnessStartError({ reason, retryable: false }),
    });
  const makeRuntime = Effect.fn("AntigravityAdapterV2.makeRuntime")(
    function* (input: AcpAdapterV2RuntimeInput) {
      const { folderTrust } = input.runtimePolicy;
      // Nabla: the CLI has no switch that leaves a project's hooks and servers out (interface 4.15).
      if (folderStart(folderTrust, "antigravity") === "without") {
        return yield* refused(folderNotTrusted(folderTrust, "antigravity"));
      }
      const overlay = yield* agentOverlay(input);
      const overlayServers = antigravityOverlayMcpServers(overlay);
      const scope = yield* Scope.fork(yield* Effect.scope);
      const native = yield* options
        .withProcess(
          Scope.close(scope, Exit.void),
          options.makeRuntime({
            ...withAntigravityOverlayServers(input, overlayServers),
            clientFileReads: true,
            sessionSystemPromptAppend: antigravitySystemPromptAppend(
              PULL_REQUEST_LINKING_INSTRUCTIONS,
              overlay,
            ),
            additionalDirectories: [
              options.host.paths.attachmentsDir,
              ...(overlay?.additionalDirectories ?? []),
            ],
          }),
        )
        .pipe(Effect.provideService(Scope.Scope, scope));
      // Nabla: a declined request ends the CLI's turn without a word; the agent goes on without it.
      const runtime = { ...native, ...continueAfterDecline(native) };
      // Nabla: a release that drops the appended system prompt would run the agent without its
      // instructions, and one that cannot ask would act without a word below full access. So every
      // activation checks both, a reload after a restart too.
      const mayRun = (started: AcpSessionRuntime.AcpSessionRuntimeStartResult) => {
        const { initializeResult } = started;
        const cannotAsk = native.cannotAsk?.(initializeResult);
        if (cannotAsk !== undefined) someCannotAsk = true;
        const refusal =
          overlayNeedsSystemPrompt(overlay) && !antigravityAppendsSystemPrompt(initializeResult)
            ? ANTIGRAVITY_OVERLAY_NOT_CARRIED
            : acpPolicyAsks(input.runtimePolicy)
              ? cannotAsk
              : undefined;
        return refusal === undefined ? Effect.succeed(started) : Effect.fail(refused(refusal));
      };
      // Repair keeps state across updates, so each runtime must have one session-update handler.
      const reads = makeAntigravityReadRepair();
      // Served reads are reported from the read handler, so they take turns with agent updates.
      const updates = yield* Semaphore.make(1);
      let projectUpdate: Parameters<typeof runtime.handleSessionUpdate>[0] | undefined;
      return {
        ...runtime,
        handleReadTextFile: (handler) =>
          runtime.handleReadTextFile((request, context) =>
            handler(request, context).pipe(
              Effect.onExit((exit) => {
                const served = reads.attempted(request.path, Exit.isSuccess(exit));
                if (served === undefined || projectUpdate === undefined) return Effect.void;
                return updates
                  .withPermit(
                    projectUpdate({
                      sessionId: served.sessionId,
                      update: {
                        sessionUpdate: "tool_call_update",
                        toolCallId: served.toolCallId,
                        status: "completed",
                      },
                    }),
                  )
                  .pipe(Effect.ignore);
              }),
            ),
          ),
        prompt: (payload, promptOptions) =>
          Effect.sync(reads.reset).pipe(Effect.andThen(runtime.prompt(payload, promptOptions))),
        handleSessionUpdate: (handler) => {
          projectUpdate = handler;
          return runtime.handleSessionUpdate((notification) =>
            updates.withPermit(handler(reads.repair(notification))),
          );
        },
        // Nabla: activations name their own server lists; the overlay's join each one.
        loadSession: (sessionId, activation) =>
          runtime
            .loadSession(
              sessionId,
              activation && withAntigravityOverlayServers(activation, overlayServers),
            )
            .pipe(Effect.flatMap(mayRun)),
        resumeSession: (sessionId, activation) =>
          runtime
            .resumeSession(
              sessionId,
              activation && withAntigravityOverlayServers(activation, overlayServers),
            )
            .pipe(Effect.flatMap(mayRun)),
        forkSession: (sessionId, activation, meta) =>
          runtime
            .forkSession(
              sessionId,
              activation && withAntigravityOverlayServers(activation, overlayServers),
              meta,
            )
            .pipe(Effect.flatMap(mayRun)),
        start: () =>
          runtime.start().pipe(
            Effect.flatMap(mayRun),
            Effect.tap((started) => options.onSessionStarted?.(started, input.cwd) ?? Effect.void),
          ),
      } satisfies typeof runtime;
    },
    Effect.provideService(SecureRandom.SecureRandom, options.random),
    Effect.mapError((cause): EffectAcpErrors.AcpError =>
      cause._tag === "ProviderSetupError"
        ? new EffectAcpErrors.AcpTransportError({ detail: cause.detail, cause })
        : cause,
    ),
  );

  return {
    driver: ANTIGRAVITY_PROVIDER,
    folderAgent: "antigravity",
    runtimeHarness: "Antigravity",
    capabilities: AntigravityProviderCapabilitiesV2,
    supportsNativeGoals: options.supportsNativeGoals ?? Effect.succeed(false),
    // Agents that advertise HTTP MCP skip the stdio bridge process; others keep stdio.
    mcpOverHttp: true,
    sessionCarriesPullRequestLinking: antigravityAppendsSystemPrompt,
    makeRuntime,
    // Nabla: the overlay rides on the process, so a new agent revision starts a new one.
    runtimeKeyForPolicy: (policy) => {
      const { agentProfile } = policy;
      const asks = someCannotAsk && acpPolicyAsks(policy) ? "asks" : undefined;
      return agentProfile === undefined
        ? asks
        : `${agentProfile.id}@${agentProfile.revision}${asks ?? ""}`;
    },
    buildAttachmentPrompt: ({
      text,
      attachments,
      resolveAttachmentPath,
      promptCapabilities,
      agentVersion,
      currentModel,
    }) =>
      buildAntigravityPrompt({
        input: text,
        attachments,
        resolveAttachmentPath,
        promptCapabilities,
        agentVersion,
        currentModel,
      }).pipe(
        Effect.map((blocks) => (text.trim() ? blocks.slice(1) : blocks)),
        Effect.provideService(FileSystem.FileSystem, options.fileSystem),
        Effect.provideService(Path.Path, options.path),
      ),
    // Loading history replays tool calls; resume avoids replay.
    subagentsIdleOnTurnCompletion: true,
    ...(options.onSessionEvent === undefined ? {} : { onSessionEvent: options.onSessionEvent }),
    applyModelSelection: Effect.fn("AntigravityAdapterV2.applyModelSelection")(function* ({
      runtime,
      modelSelection,
    }) {
      const defaultModel = yield* options.defaultModel;
      return yield* applyAntigravityAcpModelSelection({
        runtime,
        model:
          modelSelection.model === ANTIGRAVITY_DEFAULT_MODEL ? undefined : modelSelection.model,
        defaultModel,
        mapError: (cause) => cause,
      });
    }),
    sessionModeForPolicy: (policy) => antigravityPermissionMode(policy.runtimeMode),
    runtimeModeForSessionMode: antigravityRuntimeModeForSessionMode,
    // Nabla: in the CLI's `auto` and `accept-edits` even the hook's question gets no person.
    asksInDefaultModeOnly: true,
    clientFileSystem: {
      readTextFile: (request, cwd) =>
        readAntigravityClientTextFile({
          fileSystem: options.fileSystem,
          path: options.path,
          allowedRoots: antigravityClientFileRoots(cwd),
          request,
        }),
    },
    // Nabla: the CLI can't remember an allowed command, so the engine offers and keeps that answer.
    approvalOptions: antigravityAnswers,
    chatAnswer: antigravityChatAnswer,
    // Nabla: a question names the command, file or tool; reading Nabla itself needs none.
    describeApproval: describeAntigravityApproval,
    permissionDisposition: (policy, request, listedTools) =>
      antigravityRunsUnasked(request, profileDirectory, listedTools) &&
      // A policy that refuses every read refuses the CLI's own descriptions too.
      (request.toolCall.name !== "read_file" ||
        acpPermissionDisposition(policy, request) !== "deny")
        ? "allow"
        : undefined,
    extractPermissionQuestion: (request) => {
      const question = extractAntigravityUserInputQuestion(request);
      if (question === undefined) return undefined;
      return {
        question,
        respond: (answers) => makeAntigravityUserInputResponse(request, answers),
      };
    },
    normalizeToolCall: normalizeAntigravityToolCall,
    extractSubagentUpdate: extractAntigravitySubagentUpdate,
    supportsImagePrompts: true,
    // ACP 1.3.0 treats /compact as ordinary model input.
    supportsCompaction: false,
    // Nabla: a refusal of its own waits for a person too, so its reason shows without more tries.
    requiresSignIn: (cause) =>
      isAntigravitySignInRequiredError(cause) ||
      (Predicate.hasProperty(cause, "cause") && isNablaHarnessStartError(cause.cause)),
    // Antigravity can leave a prompt open without updates, including when a backgrounded
    // command stalls indefinitely (e.g. cloud-placeholder scans). Approvals pause indefinitely,
    // while completely silent open tools are bounded so turns cannot hang for hours.
    promptInactivityTimeout: "15 minutes",
    toolInactivityTimeout: "15 minutes",
    // 1.4.5 returns the root trajectory's Gemini usageMetadata delta; 1.4.1 returns none.
    reportsPerTurnPromptUsage: true,
    geminiPromptUsage: true,
    ...(profileDirectory === undefined
      ? {}
      : {
          watchPromptOutcome: (sessionId: string) =>
            watchAntigravityPromptOutcome(profileDirectory, sessionId),
        }),
  };
}

export const makeAntigravityAdapterV2 = Effect.fn("makeAntigravityAdapterV2")(function* (
  options: AntigravityAdapterV2Options,
) {
  const services: AntigravityFlavorServices = {
    random: yield* SecureRandom.SecureRandom,
    fileSystem: yield* FileSystem.FileSystem,
    path: yield* Path.Path,
    host: yield* ProviderHost.ProviderHost,
    nablaOverlays: yield* NablaAgentOverlayResolver.NablaAgentOverlayResolver,
  };
  return yield* makeAcpAdapterV2({
    instanceId: options.instanceId,
    flavor: makeAntigravityAcpAdapterFlavor({ ...options, ...services }),
    selfInvocation: options.selfInvocation,
    ...(options.nativeLogging === undefined ? {} : { nativeLogging: options.nativeLogging }),
    ...(options.continuationRequests === undefined
      ? {}
      : { continuationRequests: options.continuationRequests }),
  });
});
