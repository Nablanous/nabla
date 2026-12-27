import {
  isOrchestrationV2WorkActive,
  type NablaMemoryCaptureRequest,
  type OrchestrationV2DomainEvent,
  type OrchestrationV2ThreadProjection,
  type ProviderInstanceId,
  type RunId,
  type ThreadId,
} from "@nabla-engine/contracts";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Queue from "effect/Queue";
import type * as Scope from "effect/Scope";
import * as Stream from "effect/Stream";

import * as ThreadManagement from "../orchestration-v2/ThreadManagementService.ts";
import * as ProjectService from "../project/ProjectService.ts";
import { forkParked } from "../serverActivation.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import * as NablaConfig from "./NablaConfig.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";
import { classifyTurnItemEvidence, NABLA_MEMORY_CHECKPOINT_TITLE } from "./NablaMemoryLifecycle.ts";
import * as NablaOrgDirectory from "./NablaOrgDirectory.ts";
import * as NablaTaskThreads from "./NablaTaskThreads.ts";
import { isRetryable } from "./NablaUsageReporter.ts";

// Captures completed substantive Chat turns via `/engine/memory/capture` off the hot path.
// Nabla enforces `capture` settings, DLP scrubbing, dedupe, and workspace isolation; never logs text.

const CAPTURE_QUEUE_CAPACITY = 256;
const CAPTURE_RETRY_DELAYS: ReadonlyArray<Duration.Duration> = [
  Duration.seconds(2),
  Duration.seconds(10),
  Duration.seconds(30),
];
const MAX_CAPTURED_TURNS = 4_096;
const MAX_TITLE_CHARS = 200;
const MAX_PROMPT_CHARS = 16_000;
const MAX_FINAL_OUTPUT_CHARS = 100_000;
const MAX_CHANGED_FILES = 100;

export interface CapturedTurnSignal {
  readonly threadId: ThreadId;
  readonly runId: RunId;
  readonly providerTurnId: string | null;
  readonly instanceId: ProviderInstanceId | undefined;
}

export const capturedTurnFromEvent = (
  event: OrchestrationV2DomainEvent,
): CapturedTurnSignal | undefined => {
  if (event.type !== "turn-item.updated") return undefined;
  const item = event.payload;
  if (
    item.type !== "system_notice" ||
    item.status !== "completed" ||
    item.title !== NABLA_MEMORY_CHECKPOINT_TITLE ||
    item.runId === null
  ) {
    return undefined;
  }
  return {
    threadId: event.threadId,
    runId: item.runId,
    providerTurnId: item.providerTurnId,
    instanceId: event.providerInstanceId,
  };
};

/** The run a member's result opened. Its lead often only passes the answer on, so no checkpoint follows. */
const resultRunOf = (event: OrchestrationV2DomainEvent): RunId | null => {
  if (event.type !== "turn-item.updated") return null;
  const item = event.payload;
  return item.type === "notification" &&
    item.source.kind === "delegated_task" &&
    item.outcome !== "updated"
    ? item.runId
    : null;
};

export interface CaptureThreadFacts {
  readonly projection: OrchestrationV2ThreadProjection | null;
  readonly projectRoot: string | null;
  readonly agentId: string | null;
  readonly isOrgThread: boolean;
  readonly isTaskThread: boolean;
}

const trimTo = (value: string, max: number): string =>
  value.length > max ? value.slice(0, max) : value;

type ChatMessage = OrchestrationV2ThreadProjection["messages"][number];
type DelegatedTask = OrchestrationV2ThreadProjection["subagents"][number];

/** A message the engine writes itself: a member asks or has finished, a watched command moved. */
const isEngineNotice = (message: ChatMessage): boolean =>
  message.notification !== undefined ||
  message.delegatedCompletion !== undefined ||
  message.idleCompaction !== undefined;

const isRequest = (message: ChatMessage): boolean =>
  message.role === "user" && !isEngineNotice(message) && message.text.trim().length > 0;

const noticeOf = (
  projection: OrchestrationV2ThreadProjection,
  runId: RunId,
): ChatMessage | undefined =>
  projection.messages.find((m) => m.role === "user" && m.runId === runId && isEngineNotice(m));

/** The run that handed out the work a notice speaks of. */
const handedOutIn = (
  projection: OrchestrationV2ThreadProjection,
  notice: ChatMessage,
): RunId | null => {
  if (notice.delegatedCompletion !== undefined) return notice.delegatedCompletion.parentRunId;
  const source = notice.notification?.source;
  const taskIds = source?.kind === "delegated_task" ? source.taskIds : [];
  return projection.subagents.find((task) => taskIds.includes(task.id))?.runId ?? null;
};

/** What the person asked for: a run that a notice opened belongs to the run that handed the work out. */
const requestOf = (
  projection: OrchestrationV2ThreadProjection,
  runId: RunId | null,
): ChatMessage | undefined => {
  const seen = new Set<RunId>();
  let notice: ChatMessage | undefined;
  let at = runId;
  while (at !== null && !seen.has(at)) {
    seen.add(at);
    const current: RunId = at;
    const request = projection.messages.find((m) => m.runId === current && isRequest(m));
    if (request !== undefined) return request;
    const opened = noticeOf(projection, current);
    if (opened === undefined) break;
    notice = opened;
    at = handedOutIn(projection, opened);
  }
  if (notice === undefined) return undefined;
  return projection.messages.slice(0, projection.messages.indexOf(notice)).findLast(isRequest);
};

/** Still at work, or done with an answer that will open a turn of its own. */
const isOpenTask = (task: DelegatedTask, handedIn: ReadonlyArray<DelegatedTask["id"]>): boolean =>
  task.origin === "app_owned" &&
  (isOrchestrationV2WorkActive(task.status) ||
    ((task.completionDelivery?.state === "pending" ||
      task.completionDelivery?.state === "claimed") &&
      !handedIn.includes(task.id)));

/**
 * A lead is woken for every ask and every answer of its members. Only the turn that ends the work
 * is an episode: not one that relays an ask, nor one that leaves a task of the same request open.
 */
const isUnfinished = (
  projection: OrchestrationV2ThreadProjection,
  runId: RunId,
  request: ChatMessage | undefined,
): boolean => {
  const notice = request?.runId === runId ? undefined : noticeOf(projection, runId);
  if (
    notice?.notification?.source.kind === "delegated_task" &&
    notice.notification.outcome === "updated"
  ) {
    return true;
  }
  const handedIn = notice?.delegatedCompletion?.taskIds ?? [];
  return projection.subagents.some(
    (task) => isOpenTask(task, handedIn) && requestOf(projection, task.runId)?.id === request?.id,
  );
};

type TurnItem = OrchestrationV2ThreadProjection["turnItems"][number];

const isCheckpoint = (item: TurnItem): boolean =>
  item.type === "system_notice" && item.title === NABLA_MEMORY_CHECKPOINT_TITLE;

const isOwnMemoryWrite = (item: TurnItem): boolean =>
  item.type === "dynamic_tool" &&
  classifyTurnItemEvidence({
    type: item.type,
    status: item.status,
    toolName: item.toolName,
    output: item.output,
  }) === "memory_write_succeeded";

export const captureRequestOf = (
  signal: CapturedTurnSignal,
  facts: CaptureThreadFacts,
): NablaMemoryCaptureRequest | undefined => {
  if (facts.isOrgThread || facts.isTaskThread) return undefined;
  const projection = facts.projection;
  if (projection === null) return undefined;

  const thread = projection.thread;
  if (thread.lineage.relationshipToParent === "subagent" || thread.delegatedFrom != null) {
    return undefined;
  }

  const request = requestOf(projection, signal.runId);
  if (isUnfinished(projection, signal.runId, request)) return undefined;
  const messagesById = new Map(projection.messages.map((m) => [m.id, m] as const));
  const runItems = projection.turnItems.filter(
    (item) =>
      item.runId === signal.runId ||
      (signal.providerTurnId !== null && item.providerTurnId === signal.providerTurnId),
  );

  // A checkpoint stands for these two rules already, but the end of a member's work can come without one.
  if (
    !runItems.some(isCheckpoint) &&
    (thread.interactionMode === "plan" || runItems.some(isOwnMemoryWrite))
  ) {
    return undefined;
  }

  const prompt = (
    request?.text ??
    runItems.find((item) => item.type === "user_message")?.text ??
    ""
  ).trim();

  let finalOutput = "";
  for (let i = runItems.length - 1; i >= 0; i -= 1) {
    const item = runItems[i];
    if (item?.type !== "assistant_message") continue;
    const text = (messagesById.get(item.messageId)?.text ?? item.text).trim();
    if (text.length === 0) continue;
    if (item.phase === "final_answer" || finalOutput.length === 0) {
      finalOutput = text;
      if (item.phase === "final_answer") break;
    }
  }
  if (finalOutput.length === 0) {
    for (let i = projection.messages.length - 1; i >= 0; i -= 1) {
      const msg = projection.messages[i];
      if (msg?.role === "assistant" && msg.runId === signal.runId && msg.text.trim().length > 0) {
        finalOutput = msg.text.trim();
        break;
      }
    }
  }
  if (finalOutput.length === 0) return undefined;

  const changedFilesSet = new Set<string>();
  for (const item of runItems) {
    if (item.type === "file_change" && item.status === "completed") {
      const name = item.fileName.trim();
      if (name.length > 0 && changedFilesSet.size < MAX_CHANGED_FILES) {
        changedFilesSet.add(name);
      }
    }
  }

  const instanceId = signal.instanceId ?? thread.providerInstanceId;
  const agentId = facts.agentId ?? (instanceId ? `basic:${instanceId}` : "basic:unknown");
  const title = thread.title.trim();
  const workspacePath = thread.worktreePath ?? facts.projectRoot;
  const turnId = (
    signal.providerTurnId ??
    runItems.findLast((item) => item.providerTurnId != null)?.providerTurnId ??
    signal.runId
  ).trim();
  if (turnId.length === 0) return undefined;

  return {
    threadId: signal.threadId,
    turnId,
    agentId,
    title: title.length > 0 ? trimTo(title, MAX_TITLE_CHARS) : null,
    prompt: prompt.length > 0 ? trimTo(prompt, MAX_PROMPT_CHARS) : "",
    finalOutput: trimTo(finalOutput, MAX_FINAL_OUTPUT_CHARS),
    changedFiles: [...changedFilesSet],
    workspacePath: workspacePath && workspacePath.trim().length > 0 ? workspacePath : null,
  };
};

const errorCode = (error: NablaControlPlane.NablaControlPlaneError) => {
  switch (error._tag) {
    case "NablaControlPlaneHttpError":
      return `${error.status} ${error.code}`;
    case "NablaControlPlaneUnreachableError":
      return error.reason;
    case "NablaControlPlaneNotConfiguredError":
      return error.reason;
    case "NablaControlPlaneDecodeError":
      return "bad_answer";
  }
};

const rememberIn = <T>(set: Set<T>, value: T): void => {
  set.add(value);
  if (set.size <= MAX_CAPTURED_TURNS) return;
  const oldest = set.values().next();
  if (!oldest.done) set.delete(oldest.value);
};

const endedResultRun = (
  event: OrchestrationV2DomainEvent,
  resultRuns: ReadonlySet<RunId>,
): CapturedTurnSignal | undefined =>
  event.type === "run.updated" &&
  event.payload.status === "completed" &&
  resultRuns.has(event.payload.id)
    ? {
        threadId: event.threadId,
        runId: event.payload.id,
        providerTurnId: null,
        instanceId: event.payload.providerInstanceId,
      }
    : undefined;

export interface MemoryCapturerOptions {
  readonly send: (
    request: NablaMemoryCaptureRequest,
  ) => Effect.Effect<unknown, NablaControlPlane.NablaControlPlaneError>;
  readonly facts: (signal: CapturedTurnSignal) => Effect.Effect<CaptureThreadFacts>;
  readonly retryDelays?: ReadonlyArray<Duration.Duration>;
  readonly capacity?: number;
}

export const makeMemoryCapturer = Effect.fn("NablaMemoryCapturer.make")(function* (
  options: MemoryCapturerOptions,
) {
  const capacity = options.capacity ?? CAPTURE_QUEUE_CAPACITY;
  const retryDelays = options.retryDelays ?? CAPTURE_RETRY_DELAYS;
  const queue = yield* Queue.sliding<CapturedTurnSignal>(capacity);
  const seen = new Set<string>();
  const resultRuns = new Set<RunId>();

  const observe = (event: OrchestrationV2DomainEvent) =>
    Effect.suspend(() => {
      const resultRun = resultRunOf(event);
      if (resultRun !== null) {
        rememberIn(resultRuns, resultRun);
        return Effect.void;
      }
      const signal = capturedTurnFromEvent(event) ?? endedResultRun(event, resultRuns);
      if (signal === undefined) return Effect.void;
      resultRuns.delete(signal.runId);
      const key = `${signal.threadId}\u0000${signal.providerTurnId ?? signal.runId}`;
      if (seen.has(key)) return Effect.void;
      rememberIn(seen, key);
      return Queue.offer(queue, signal).pipe(Effect.asVoid);
    });

  const deliverOne = Effect.fn("NablaMemoryCapturer.deliverOne")(function* (
    signal: CapturedTurnSignal,
  ) {
    const request = captureRequestOf(signal, yield* options.facts(signal));
    if (request === undefined) return;
    for (let attempt = 0; ; attempt += 1) {
      const outcome = yield* options.send(request).pipe(Effect.result);
      if (outcome._tag === "Success") return;
      const error = outcome.failure;
      const delay = retryDelays[attempt];
      if (!isRetryable(error) || delay === undefined) {
        return yield* Effect.logDebug("Nabla did not save a chat turn episode", {
          threadId: signal.threadId,
          runId: signal.runId,
          code: errorCode(error),
          attempts: attempt + 1,
        });
      }
      yield* Effect.sleep(delay);
    }
  });

  const deliver = Queue.take(queue).pipe(
    Effect.flatMap((signal) => deliverOne(signal).pipe(Effect.ignoreCause({ log: true }))),
    Effect.forever,
  );

  return { observe, deliver, queue } as const;
});

const captureFacts = Effect.fn("NablaMemoryCapturer.captureFacts")(function* (
  signal: CapturedTurnSignal,
) {
  const threads = yield* ThreadManagement.ThreadManagementService;
  const projects = yield* ProjectService.ProjectService;
  const directory = yield* NablaAgentDirectory.NablaAgentDirectory;
  const orgDirectory = yield* NablaOrgDirectory.NablaOrgDirectory;
  const taskThreads = yield* NablaTaskThreads.NablaTaskThreads;

  const isOrgThread = yield* orgDirectory
    .has(signal.threadId)
    .pipe(Effect.orElseSucceed(() => true));
  const isTaskThread = yield* taskThreads
    .isTaskThread(signal.threadId)
    .pipe(Effect.orElseSucceed(() => true));
  if (isOrgThread || isTaskThread) {
    return {
      projection: null,
      projectRoot: null,
      agentId: null,
      isOrgThread,
      isTaskThread,
    } satisfies CaptureThreadFacts;
  }

  const snapshot = yield* threads
    .getThreadSnapshot(signal.threadId)
    .pipe(Effect.orElseSucceed(() => null));
  const projection = snapshot?.projection ?? null;
  const thread = projection?.thread ?? null;
  const project =
    thread === null || thread.worktreePath !== null
      ? Option.none()
      : yield* projects.getById(thread.projectId).pipe(Effect.orElseSucceed(() => Option.none()));
  const instanceId = signal.instanceId ?? thread?.providerInstanceId;
  const agent = instanceId === undefined ? Option.none() : yield* directory.lookup(instanceId);

  return {
    projection,
    projectRoot: Option.getOrUndefined(project)?.workspaceRoot ?? null,
    agentId: Option.getOrUndefined(agent)?.agentId ?? null,
    isOrgThread: false,
    isTaskThread: false,
  } satisfies CaptureThreadFacts;
});

const start: Effect.Effect<
  void,
  never,
  | Scope.Scope
  | NablaConfig.NablaConfig
  | NablaControlPlane.NablaControlPlane
  | ThreadManagement.ThreadManagementService
  | ProjectService.ProjectService
  | NablaAgentDirectory.NablaAgentDirectory
  | NablaOrgDirectory.NablaOrgDirectory
  | NablaTaskThreads.NablaTaskThreads
> = Effect.gen(function* () {
  const config = yield* NablaConfig.NablaConfig;
  if (!config.configured) return;
  const controlPlane = yield* NablaControlPlane.NablaControlPlane;
  const threads = yield* ThreadManagement.ThreadManagementService;
  const services = yield* Effect.context<
    | ThreadManagement.ThreadManagementService
    | ProjectService.ProjectService
    | NablaAgentDirectory.NablaAgentDirectory
    | NablaOrgDirectory.NablaOrgDirectory
    | NablaTaskThreads.NablaTaskThreads
  >();
  const capturer = yield* makeMemoryCapturer({
    send: controlPlane.memoryCapture,
    facts: (signal) => captureFacts(signal).pipe(Effect.provideContext(services)),
  });
  yield* forkParked(capturer.deliver);
  yield* forkParked(
    Stream.runForEach(threads.streamDomainEvents, capturer.observe).pipe(
      Effect.ignoreCause({ log: true }),
      Effect.andThen(Effect.sleep(Duration.seconds(5))),
      Effect.forever,
    ),
  );
});

/** Background chat episode capture worker, beside `NablaUsageReporter.layer` (`runtime.ts`). */
export const layer = Layer.effectDiscard(start);
