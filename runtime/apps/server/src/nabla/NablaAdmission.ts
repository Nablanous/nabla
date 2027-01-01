import {
  isDelegatedAppThread,
  isNablaInstanceId,
  type MessageId,
  type ModelSelection,
  NablaAdmissionPhase,
  type NablaAdmissionRequest,
  type NablaAdmissionTransport,
  type NablaReason,
  type OrchestrationV2AppThread,
  type OrchestrationV2ConversationMessage,
  type OrchestrationV2Run,
  ProviderDriverKind,
  type ProviderInteractionMode,
  type ProviderInstanceConfig,
  type ProviderInstanceId,
  type RunAttemptId,
  type RunId,
  type RuntimeMode,
  type ServerSettings as ServerSettingsValue,
  TextGenerationError,
  textGeneratorForSelection,
} from "@nabla-engine/contracts";
import * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import * as Context from "effect/Context";
import * as Deferred from "effect/Deferred";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Schema from "effect/Schema";
import * as Stream from "effect/Stream";

import { isLoopbackUrl } from "../provider/Drivers/LocalModelDiscovery.ts";
import * as ServerSettings from "../serverSettings.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import * as NablaAgentOverlayResolver from "./NablaAgentOverlayResolver.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";
import * as NablaFolderTrust from "./NablaFolderTrust.ts";
import { FIRST_ANSWER_RETRY, FIRST_ANSWER_TRIES } from "./NablaListPoll.ts";
import * as NablaThreadLaunches from "./NablaThreadLaunches.ts";
import {
  type NablaThreadShellReader,
  resolveLineage,
  selectionEffort,
} from "./nablaAdmissionLineage.ts";

/** Nabla did not admit a model call, or could not be asked; the entrance shows `message`. */
export class NablaAdmissionRefusedError extends Schema.TaggedError<NablaAdmissionRefusedError>()(
  "NablaAdmissionRefusedError",
  {
    phase: NablaAdmissionPhase,
    code: Schema.String,
    message: Schema.String,
    cause: Schema.optional(Schema.Defect()),
  },
) {
  static fromReason(phase: NablaAdmissionPhase, reason: NablaReason): NablaAdmissionRefusedError {
    return new NablaAdmissionRefusedError({
      phase,
      code: reason.code,
      message: reason.hint ? `${reason.message} ${reason.hint}` : reason.message,
    });
  }

  static fromControlPlane(
    phase: NablaAdmissionPhase,
    cause: NablaControlPlane.NablaControlPlaneError,
  ): NablaAdmissionRefusedError {
    const { code, message, hint } = NablaAgentOverlayResolver.controlPlaneRefusal(cause);
    return new NablaAdmissionRefusedError({
      phase,
      code,
      message: hint ? `${message} ${hint}` : message,
      cause,
    });
  }
}

/** Why a session refused a call the cost door never admitted. */
export class NablaAdmissionTicketMissingError extends Schema.TaggedError<NablaAdmissionTicketMissingError>()(
  "NablaAdmissionTicketMissingError",
  { operation: Schema.Literals(["startTurn", "resumeTurn", "compactThread", "steerTurn"]) },
) {
  override get message(): string {
    return `Nabla never admitted this ${this.operation} call, so it was not sent.`;
  }
}

/** What the backstop looks up: one start of a run, or one steering message. */
export type NablaTicketKey =
  | { readonly runId: RunId; readonly attemptId: RunAttemptId }
  | { readonly runId: RunId; readonly steerMessageId: MessageId };

/** What an entrance knows of a model call; admission adds the agent, driver, home and env names. */
export interface NablaAdmissionEntrance {
  readonly phase: NablaAdmissionPhase;
  /** How the caller reaches the model; `admissionTransport` reports a loopback HTTP call as `local`. */
  readonly transport: Exclude<NablaAdmissionTransport, "local">;
  /** The URL an `api` call is about to use, when it is not a saved text generator's. */
  readonly endpoint?: string | undefined;
  readonly instanceId: ProviderInstanceId;
  readonly model: string;
  readonly runtimeMode: RuntimeMode | null;
  /** Null, as when left out, for an entrance without a thread. */
  readonly interactionMode?: ProviderInteractionMode | null | undefined;
  /** The selection's reasoning level, as `selectionEffort` reads it; null for the default. */
  readonly effort?: string | null | undefined;
  /** Reads the threads above `thread` for its lineage; without it the walk stops at the parent. */
  readonly threads?: NablaThreadShellReader | undefined;
  readonly thread: Pick<
    OrchestrationV2AppThread,
    "id" | "createdBy" | "creationSource" | "lineage" | "delegatedFrom"
  > | null;
  readonly runId: RunId | null;
  readonly attemptId: RunAttemptId | null;
  readonly message: Pick<
    OrchestrationV2ConversationMessage,
    "id" | "createdBy" | "creationSource"
  > | null;
  /** Stores the ticket under this key, for the session backstop. */
  readonly ticket?: NablaTicketKey;
}

/** A steer on a running turn. `loadThread` runs only when Nabla is asked. */
export interface NablaSteerAdmission<E> {
  readonly loadThread: Effect.Effect<{ readonly thread: OrchestrationV2AppThread }, E>;
  readonly threads?: NablaThreadShellReader | undefined;
  readonly run: OrchestrationV2Run;
  readonly message: OrchestrationV2ConversationMessage;
  readonly instanceId: ProviderInstanceId;
  readonly modelSelection: ModelSelection;
}

/** A selection change applied to a running provider process. */
export interface NablaModelSwitchAdmission<E> {
  readonly loadThread: Effect.Effect<{ readonly thread: OrchestrationV2AppThread }, E>;
  readonly threads?: NablaThreadShellReader | undefined;
  readonly run: OrchestrationV2Run | undefined;
  readonly instanceId: ProviderInstanceId;
  readonly modelSelection: ModelSelection;
}

export type NablaTurnStartRefusal =
  | NablaAdmissionRefusedError
  | NablaAgentOverlayResolver.NablaAgentRefusedError;

/** How a refused turn start reads in its thread, for `settleStartFailure`. */
export const turnStartRefusal = (error: NablaTurnStartRefusal) =>
  error._tag === "NablaAdmissionRefusedError"
    ? {
        signal: "nabla-cost-door",
        title: "Nabla did not start this turn",
        error,
        message: error.message,
        fromNabla: true,
      }
    : {
        signal: "nabla-agent-refused",
        title: "This agent can't run this turn",
        error,
        message: error.message,
        fromNabla: true,
      };

/**
 * The cost door (interface 4.3): every model-call entrance asks Nabla before the provider sees a
 * prompt, and a session refuses a turn whose start Nabla never admitted. Without Nabla the
 * engine runs as upstream; the server always provides the real door.
 */
export class NablaAdmission extends Context.Reference<{
  readonly admit: (
    entrance: NablaAdmissionEntrance,
  ) => Effect.Effect<void, NablaAdmissionRefusedError>;
  readonly hasTicket: (key: NablaTicketKey) => Effect.Effect<boolean>;
  /**
   * Whether the door let a run's first start through (overlay included), waiting up to `timeout`
   * for a start it has not decided yet; undefined when no decision came.
   */
  readonly turnStartDecision: (
    runId: RunId,
    timeout: Duration.Input,
  ) => Effect.Effect<boolean | undefined>;
  /**
   * Admits a run's start, then puts what the person answered for the project's own settings and a
   * specialized agent's overlay onto its policy.
   */
  readonly admitTurnStart: (input: {
    readonly thread: OrchestrationV2AppThread;
    readonly run: OrchestrationV2Run;
    readonly attemptId: RunAttemptId;
    readonly message: OrchestrationV2ConversationMessage;
    readonly runtimePolicy: ProviderAdapter.ProviderAdapterV2RuntimePolicy;
    readonly threads?: NablaThreadShellReader | undefined;
  }) => Effect.Effect<ProviderAdapter.ProviderAdapterV2RuntimePolicy, NablaTurnStartRefusal>;
  readonly admitSteer: <E>(
    input: NablaSteerAdmission<E>,
  ) => Effect.Effect<void, NablaAdmissionRefusedError | E>;
  /** False when Nabla refused the switch; the next turn starts on the new selection, admitted. */
  readonly admitModelSwitch: <E>(input: NablaModelSwitchAdmission<E>) => Effect.Effect<boolean, E>;
  readonly admitTextGeneration: (input: {
    readonly operation: string;
    readonly selection: Pick<ModelSelection, "instanceId" | "model">;
    readonly transport: Exclude<NablaAdmissionTransport, "local">;
    /** The URL an `api` call uses when its text generator is not saved yet (the add dialog's test). */
    readonly endpoint?: string | undefined;
  }) => Effect.Effect<void, TextGenerationError>;
  /** Makes a session's prompt-sending calls fail unless their run or steer was admitted. */
  readonly withTicketBackstop: (
    session: ProviderAdapter.ProviderAdapterV2SessionRuntime,
  ) => ProviderAdapter.ProviderAdapterV2SessionRuntime;
}>("@nabla-engine/server/nabla/NablaAdmission", {
  defaultValue: () => ({
    admit: () => Effect.void,
    hasTicket: () => Effect.succeed(true),
    turnStartDecision: () => Effect.undefined,
    admitTurnStart: ({ runtimePolicy }) => Effect.succeed(runtimePolicy),
    admitSteer: () => Effect.void,
    admitModelSwitch: () => Effect.succeed(true),
    admitTextGeneration: () => Effect.void,
    withTicketBackstop: (session) => session,
  }),
}) {}

// Tickets matter between an admission and the call it admits; this bounds the rest.
const MAX_TICKETS = 4_096;
const FIRST_LIST_TIMEOUT = Duration.times(FIRST_ANSWER_RETRY, FIRST_ANSWER_TRIES);

const ticketId = (key: NablaTicketKey) =>
  "attemptId" in key
    ? JSON.stringify(["turn", key.runId, key.attemptId])
    : JSON.stringify(["steer", key.runId, key.steerMessageId]);

const configString = (instance: ProviderInstanceConfig | undefined, field: string) => {
  const config = instance?.config;
  const value =
    config !== null && typeof config === "object" && !Array.isArray(config)
      ? (config as Record<string, unknown>)[field]
      : undefined;
  return typeof value === "string" && value.trim().length > 0 ? value.trim() : null;
};

/** The driver, configured home and env var names (never values) of the instance a call uses. */
const instanceFacts = (
  settings: ServerSettingsValue,
  instanceId: ProviderInstanceId,
  transport: NablaAdmissionTransport,
) => {
  const instance = Object.hasOwn(settings.providerInstances, instanceId)
    ? settings.providerInstances[instanceId]
    : undefined;
  const generator =
    transport === "api" ? textGeneratorForSelection(settings, instanceId) : undefined;
  return {
    driver:
      instance?.driver ??
      ProviderDriverKind.make(generator === undefined ? instanceId : generator.kind),
    homePath: configString(instance, "homePath"),
    envNames: [...new Set((instance?.environment ?? []).map((variable) => variable.name))],
  };
};

const LOCAL_MODEL_DRIVER = "localModel";

/** Antigravity sign-ins on a Google account's plan; the default method is the personal one. */
const ANTIGRAVITY_PLAN_SIGN_INS: ReadonlySet<unknown> = new Set([
  undefined,
  "oauth-personal",
  "oauth-business",
]);

const billsUsage = (instance: ProviderInstanceConfig | undefined): boolean => {
  if (instance?.driver !== "antigravity") return false;
  const config = instance.config;
  const method =
    config !== null && typeof config === "object" && !Array.isArray(config)
      ? (config as Record<string, unknown>).authMethod
      : undefined;
  return !ANTIGRAVITY_PLAN_SIGN_INS.has(method);
};

/**
 * The transport Nabla's cost door judges. Loopback Local Models and text generators go as `local`
 * with their URL, which Nabla re-checks. An Antigravity CLI on an API key, Agent Platform or an
 * unknown sign-in bills usage, so it goes as `api`, which the door refuses (D320).
 */
export const admissionTransport = (
  settings: ServerSettingsValue,
  instanceId: ProviderInstanceId,
  intended: Exclude<NablaAdmissionTransport, "local">,
  endpoint?: string,
): { readonly transport: NablaAdmissionTransport; readonly endpoint: string | null } => {
  if (intended === "api") {
    const url = (endpoint ?? textGeneratorForSelection(settings, instanceId)?.baseUrl ?? "").trim();
    return url && isLoopbackUrl(url)
      ? { transport: "local", endpoint: url }
      : { transport: "api", endpoint: null };
  }
  const instance = Object.hasOwn(settings.providerInstances, instanceId)
    ? settings.providerInstances[instanceId]
    : undefined;
  if (billsUsage(instance)) return { transport: "api", endpoint: null };
  if (instance?.driver !== LOCAL_MODEL_DRIVER) return { transport: intended, endpoint: null };
  const configured = configString(instance, "baseUrl");
  return { transport: "local", endpoint: configured };
};

const make = Effect.gen(function* () {
  const controlPlane = yield* NablaControlPlane.NablaControlPlane;
  const directory = yield* NablaAgentDirectory.NablaAgentDirectory;
  const settingsService = yield* ServerSettings.ServerSettingsService;
  const overlays = yield* NablaAgentOverlayResolver.NablaAgentOverlayResolver;
  const folderTrust = yield* NablaFolderTrust.NablaFolderTrust;
  // The server always provides it; without it no launch is known, so a lineage reads unknown.
  const launches = Option.getOrUndefined(
    yield* Effect.serviceOption(NablaThreadLaunches.NablaThreadLaunches),
  );
  const tickets = new Map<string, string>();
  // The first decision on each run's start; a title waits on its thread's first run here.
  const turnStartDecisions = new Map<RunId, Deferred.Deferred<boolean>>();
  const turnStartDecisionFor = (runId: RunId) =>
    Effect.sync(() => {
      const existing = turnStartDecisions.get(runId);
      if (existing !== undefined) return existing;
      const created = Deferred.makeUnsafe<boolean>();
      turnStartDecisions.set(runId, created);
      if (turnStartDecisions.size > MAX_TICKETS) {
        const oldest = turnStartDecisions.keys().next();
        if (oldest.done !== true) turnStartDecisions.delete(oldest.value);
      }
      return created;
    });
  const decideTurnStart = (runId: RunId, admitted: boolean) =>
    turnStartDecisionFor(runId).pipe(
      Effect.flatMap((decision) => Deferred.succeed(decision, admitted)),
    );

  const admit = Effect.fn("NablaAdmission.admit")(function* (entrance: NablaAdmissionEntrance) {
    const { phase, thread, message } = entrance;
    yield* Effect.annotateCurrentSpan({ phase, instanceId: entrance.instanceId });
    // Saved provider instances can outlive the in-memory directory across a restart.
    if (
      isNablaInstanceId(entrance.instanceId) &&
      !NablaAgentDirectory.hasListed(yield* directory.snapshot)
    ) {
      const listed = yield* directory.changes.pipe(
        Stream.filter(NablaAgentDirectory.hasListed),
        Stream.runHead,
        Effect.timeoutOrElse({ duration: FIRST_LIST_TIMEOUT, orElse: () => Effect.succeedNone }),
      );
      if (Option.isNone(listed)) {
        return yield* new NablaAdmissionRefusedError({
          phase,
          code: "nabla_unreachable",
          message: NablaAgentOverlayResolver.NABLA_UNREACHABLE_MESSAGE,
        });
      }
    }
    const settings = yield* settingsService.getSettings.pipe(
      Effect.mapError(
        (cause) =>
          new NablaAdmissionRefusedError({
            phase,
            code: "engine_settings_unreadable",
            message: "The engine could not read its settings, so this was not started.",
            cause,
          }),
      ),
    );
    const agent = Option.getOrUndefined(yield* directory.lookup(entrance.instanceId));
    const ancestry =
      thread === null ? undefined : yield* resolveLineage(thread, entrance.threads, launches);
    const reached = admissionTransport(
      settings,
      entrance.instanceId,
      entrance.transport,
      entrance.endpoint,
    );
    const request: NablaAdmissionRequest = {
      phase,
      threadId: thread?.id ?? null,
      runId: entrance.runId,
      attemptId: entrance.attemptId,
      instanceId: agent?.instanceId ?? entrance.instanceId,
      ...instanceFacts(settings, entrance.instanceId, entrance.transport),
      agentId: agent?.agentId ?? null,
      model: entrance.model,
      transport: reached.transport,
      endpoint: reached.endpoint,
      runtimeMode: entrance.runtimeMode,
      threadCreatedBy: thread?.createdBy ?? null,
      threadCreationSource: thread?.creationSource ?? null,
      // Nabla matches it against the messages it sent itself (interface 6a).
      messageId: message?.id ?? null,
      messageCreatedBy: message?.createdBy ?? null,
      messageCreationSource: message?.creationSource ?? null,
      subagent: thread !== null && isDelegatedAppThread(thread),
      parentThreadId: thread?.lineage.parentThreadId ?? null,
      lineage: ancestry?.lineage ?? null,
      delegatedFromThreadId: ancestry?.delegatedFromThreadId ?? null,
      interactionMode: entrance.interactionMode ?? null,
      effort: entrance.effort ?? null,
    };
    const decision = yield* controlPlane
      .admit(request)
      .pipe(Effect.mapError((cause) => NablaAdmissionRefusedError.fromControlPlane(phase, cause)));
    if (decision.decision === "refuse") {
      return yield* NablaAdmissionRefusedError.fromReason(phase, decision.reason);
    }
    yield* Effect.annotateCurrentSpan({ billingClass: decision.billingClass });
    const key = entrance.ticket;
    if (key === undefined) return;
    yield* Effect.sync(() => {
      const id = ticketId(key);
      tickets.delete(id);
      tickets.set(id, decision.ticket);
      if (tickets.size > MAX_TICKETS) {
        const oldest = tickets.keys().next();
        if (oldest.done !== true) tickets.delete(oldest.value);
      }
    });
  });

  const hasTicket = (key: NablaTicketKey) => Effect.sync(() => tickets.has(ticketId(key)));

  const requireTicket = <A, E>(
    key: NablaTicketKey,
    operation: NablaAdmissionTicketMissingError["operation"],
    refused: (cause: NablaAdmissionTicketMissingError) => E,
    call: () => Effect.Effect<A, E>,
  ) =>
    Effect.suspend(() =>
      tickets.has(ticketId(key))
        ? call()
        : Effect.fail(refused(new NablaAdmissionTicketMissingError({ operation }))),
    );

  return NablaAdmission.of({
    admit,
    hasTicket,
    turnStartDecision: Effect.fn("NablaAdmission.turnStartDecision")(function* (runId, timeout) {
      const decision = yield* turnStartDecisionFor(runId);
      return Option.getOrUndefined(
        yield* Deferred.await(decision).pipe(Effect.timeoutOption(timeout)),
      );
    }),
    admitTurnStart: Effect.fn("NablaAdmission.admitTurnStart")(
      function* ({ thread, run, attemptId, message, runtimePolicy, threads }) {
        const ticket = { runId: run.id, attemptId };
        yield* admit({
          phase: "turn.start",
          transport: "cli",
          instanceId: run.modelSelection.instanceId,
          model: run.modelSelection.model,
          runtimeMode: thread.runtimeMode,
          // The policy the turn starts with, which carries the thread's plan mode.
          interactionMode: runtimePolicy.interactionMode,
          effort: selectionEffort(run.modelSelection),
          threads,
          thread,
          runId: run.id,
          attemptId,
          message,
          ticket,
        });
        return yield* overlays
          .resolve({
            threadId: thread.id,
            instanceId: run.modelSelection.instanceId,
            model: run.modelSelection.model,
            runtimeMode: thread.runtimeMode,
            runtimePolicy: yield* folderTrust.read(runtimePolicy, thread.id),
          })
          .pipe(Effect.tapError(() => Effect.sync(() => tickets.delete(ticketId(ticket)))));
      },
      (effect, { run }) =>
        effect.pipe(
          Effect.tap(() => decideTurnStart(run.id, true)),
          Effect.tapError(() => decideTurnStart(run.id, false)),
        ),
    ),
    admitSteer: Effect.fn("NablaAdmission.admitSteer")(function* <E>({
      loadThread,
      threads,
      run,
      message,
      instanceId,
      modelSelection,
    }: NablaSteerAdmission<E>) {
      const { thread } = yield* loadThread;
      yield* admit({
        phase: "turn.steer",
        transport: "cli",
        instanceId,
        model: modelSelection.model,
        runtimeMode: thread.runtimeMode,
        interactionMode: thread.interactionMode,
        effort: selectionEffort(modelSelection),
        threads,
        thread,
        runId: run.id,
        attemptId: run.activeAttemptId,
        message,
        ticket: { runId: run.id, steerMessageId: message.id },
      });
    }),
    admitModelSwitch: Effect.fn("NablaAdmission.admitModelSwitch")(function* <E>({
      loadThread,
      threads,
      run,
      instanceId,
      modelSelection,
    }: NablaModelSwitchAdmission<E>) {
      const { thread } = yield* loadThread;
      return yield* admit({
        phase: "model.switch",
        transport: "cli",
        instanceId,
        model: modelSelection.model,
        runtimeMode: thread.runtimeMode,
        interactionMode: thread.interactionMode,
        effort: selectionEffort(modelSelection),
        threads,
        thread,
        runId: run?.id ?? null,
        attemptId: run?.activeAttemptId ?? null,
        message: null,
      }).pipe(
        Effect.as(true),
        Effect.catchTags({
          NablaAdmissionRefusedError: (refusal) =>
            Effect.logWarning("Nabla refused an in-session model switch", {
              threadId: thread.id,
              code: refusal.code,
            }).pipe(Effect.as(false)),
        }),
      );
    }),
    admitTextGeneration: Effect.fn("NablaAdmission.admitTextGeneration")(function* ({
      operation,
      selection,
      transport,
      endpoint,
    }) {
      yield* admit({
        phase: "text.generate",
        transport,
        endpoint,
        instanceId: selection.instanceId,
        model: selection.model,
        runtimeMode: null,
        interactionMode: null,
        effort: null,
        thread: null,
        runId: null,
        attemptId: null,
        message: null,
      }).pipe(
        Effect.mapError(
          (refusal) =>
            new TextGenerationError({ operation, detail: refusal.message, cause: refusal }),
        ),
      );
    }),
    withTicketBackstop: (session) => {
      const refused =
        (
          input: Pick<
            ProviderAdapter.ProviderAdapterV2TurnInput,
            "threadId" | "runId" | "providerThread"
          >,
        ) =>
        (cause: NablaAdmissionTicketMissingError) =>
          new ProviderAdapter.ProviderAdapterTurnStartError({
            driver: session.driver,
            threadId: input.threadId,
            providerThreadId: input.providerThread.id,
            runId: input.runId,
            cause,
          });
      const { startTurn, steerTurn, compactThread, resumeTurn } = session;
      const attempt = (input: { readonly runId: RunId; readonly attemptId: RunAttemptId }) => ({
        runId: input.runId,
        attemptId: input.attemptId,
      });
      // Assigned onto the session so accessors on it, such as a live providerSession, stay live.
      return Object.assign(session, {
        startTurn: (input: ProviderAdapter.ProviderAdapterV2TurnInput) =>
          requireTicket(attempt(input), "startTurn", refused(input), () => startTurn(input)),
        steerTurn: (input: ProviderAdapter.ProviderAdapterV2SteerInput) =>
          requireTicket(
            { runId: input.runId, steerMessageId: input.message.messageId },
            "steerTurn",
            refused(input),
            () => steerTurn(input),
          ),
        ...(compactThread === undefined
          ? {}
          : {
              compactThread: (input: ProviderAdapter.ProviderAdapterV2TurnInput) =>
                requireTicket(attempt(input), "compactThread", refused(input), () =>
                  compactThread(input),
                ),
            }),
        ...(resumeTurn === undefined
          ? {}
          : {
              resumeTurn: (input: ProviderAdapter.ProviderAdapterV2ResumeTurnInput) =>
                requireTicket(attempt(input), "resumeTurn", refused(input), () =>
                  resumeTurn(input),
                ),
            }),
      });
    },
  });
});

export const layer = Layer.effect(NablaAdmission, make);
