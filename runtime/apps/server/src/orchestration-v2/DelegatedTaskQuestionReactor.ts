import {
  CommandId,
  MessageId,
  type OrchestrationV2DomainEvent,
  type OrchestrationV2RuntimeRequest,
  type OrchestrationV2Subagent,
  ProviderRequestKind,
  type RuntimeRequestId,
  type ThreadId,
} from "@nabla-engine/contracts";
import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Schema from "effect/Schema";
import type * as Scope from "effect/Scope";
import * as Stream from "effect/Stream";

import { reportLabel } from "@nabla-engine/provider-core/server/notification";

import { memberApproval } from "../nabla/memberApproval.ts";
import { forkParked } from "../serverActivation.ts";
import * as Orchestrator from "./Orchestrator.ts";
import * as ProjectionStore from "./ProjectionStore.ts";

const isApprovalRequestKind = Schema.is(ProviderRequestKind);

type WakeKind = "question" | "approval";

export class DelegatedTaskQuestionReactor extends Context.Service<
  DelegatedTaskQuestionReactor,
  {
    readonly start: () => Effect.Effect<void, never, Scope.Scope>;
    readonly handle: (event: OrchestrationV2DomainEvent) => Effect.Effect<void>;
  }
>()("@nabla-engine/server/orchestration-v2/DelegatedTaskQuestionReactor") {}

const make = Effect.gen(function* () {
  const engine = yield* Orchestrator.OrchestratorV2;
  const projections = yield* ProjectionStore.ProjectionStoreV2;

  const wakeParent = Effect.fnUntraced(function* (
    task: OrchestrationV2Subagent,
    request: OrchestrationV2RuntimeRequest,
  ) {
    if (task.childThreadId === null) return;
    const key = `${task.threadId}:${request.id}`;
    const label = reportLabel(task.title?.trim() || task.prompt);
    const situation =
      request.responseCapability.type === "message"
        ? `Delegated task ${task.id} asked a question and is still working.`
        : `Delegated task ${task.id} is blocked on a question and cannot continue until it is answered.`;
    yield* engine.dispatch({
      type: "message.dispatch",
      commandId: CommandId.make(`server:delegated-task-question:${key}`),
      threadId: task.threadId,
      messageId: MessageId.make(`message:delegated-task-question:${key}`),
      text: `${situation} Read it with engine_pending_request action read, threadId ${task.childThreadId}, and requestId ${request.id}. Answer it with action respond when the answer follows from the task or the user's instructions; otherwise ask the user, then answer it. If it is no longer pending, it was answered or dismissed.`,
      notification: {
        source: { kind: "delegated_task", taskIds: [task.id], childThreadId: task.childThreadId },
        outcome: "updated",
        summary: `Delegated task${label === undefined ? "" : ` "${label}"`} has a question`,
      },
      attachments: [],
      dispatchMode: { type: "queue_after_active" },
      createdBy: "agent",
      creationSource: "server",
    });
  });

  const wakeParentApproval = Effect.fnUntraced(function* (
    task: OrchestrationV2Subagent,
    request: OrchestrationV2RuntimeRequest,
  ) {
    if (task.childThreadId === null) return;
    const key = `${task.threadId}:${request.id}`;
    const label = reportLabel(task.title?.trim() || task.prompt);
    const { turnItems } = yield* projections
      .getThreadRecords(task.childThreadId, ["turnItems"], {
        turnItemTypes: ["approval_request"],
      })
      .pipe(Effect.orElseSucceed(() => ({ turnItems: [] })));
    const { detail, reason, appName } = memberApproval(
      turnItems.findLast(
        (candidate) => candidate.type === "approval_request" && candidate.requestId === request.id,
      ),
    );
    const parts = [
      appName ? `app: ${appName}` : undefined,
      detail ? `action: ${detail}` : undefined,
      reason ? `reason: ${reason}` : undefined,
    ].filter((part): part is string => part !== undefined);
    const context = parts.length > 0 ? ` (${parts.join("; ")})` : "";
    const subject =
      label === undefined ? `Delegated task ${task.id}` : `Delegated task ${task.id} ("${label}")`;
    yield* engine.dispatch({
      type: "message.dispatch",
      commandId: CommandId.make(`server:delegated-task-approval:${key}`),
      threadId: task.threadId,
      messageId: MessageId.make(`message:delegated-task-approval:${key}`),
      text: `${subject} running on ${task.providerInstanceId} is paused waiting for human permission approval (${request.kind})${context}. You cannot approve or bypass this request yourself. Briefly tell the user which member is waiting, what action it requested and any risk you see in it, and ask them to approve or decline it in the approval card shown in this chat. Say it at once, from this message alone and without tools: the user can answer the card while you look into it, and your own tools may need their approval too. Once the user decides, the member will resume automatically.`,
      notification: {
        source: { kind: "delegated_task", taskIds: [task.id], childThreadId: task.childThreadId },
        outcome: "updated",
        summary: `Delegated task${label === undefined ? "" : ` "${label}"`} needs permission approval`,
      },
      attachments: [],
      dispatchMode: { type: "queue_after_active" },
      createdBy: "agent",
      creationSource: "server",
    });
  });

  const cancelQueuedWakes = Effect.fnUntraced(function* (
    parentThreadId: ThreadId,
    requestIds: ReadonlyArray<RuntimeRequestId>,
    kind: WakeKind = "question",
  ) {
    if (requestIds.length === 0) return;
    const parent = yield* projections.getThreadRecords(parentThreadId, ["runs"]);
    const prefix = kind === "approval" ? "delegated-task-approval" : "delegated-task-question";
    for (const requestId of requestIds) {
      const key = `${parentThreadId}:${requestId}`;
      const messageId = MessageId.make(`message:${prefix}:${key}`);
      const queued = parent.runs.find(
        (run) => run.status === "queued" && run.userMessageId === messageId,
      );
      if (queued === undefined) continue;
      yield* engine
        .dispatch({
          type: "queued-run.cancel",
          commandId: CommandId.make(`server:${prefix}-cancel:${key}`),
          threadId: parentThreadId,
          runId: queued.id,
        })
        .pipe(
          Effect.catchCause((cause) =>
            Effect.logWarning(`cancelling a delegated task ${kind} wake failed`, {
              threadId: parentThreadId,
              requestId,
              cause,
            }),
          ),
        );
    }
  });

  // Runs for every domain event; most events return before any work is needed.
  const handle: DelegatedTaskQuestionReactor["Service"]["handle"] = Effect.fnUntraced(
    function* (event) {
      if (event.type === "run.updated") {
        if (!["completed", "failed", "waiting"].includes(event.payload.status)) return;
        const parent = yield* projections.getThreadRecords(event.threadId, ["subagents"]);
        if (parent.thread.archivedAt !== null || parent.thread.deletedAt !== null) return;
        for (const task of parent.subagents) {
          if (
            task.origin !== "app_owned" ||
            task.runId !== event.payload.id ||
            task.completionWake !== "settled_only" ||
            task.completionDelivery?.state === "disposed" ||
            task.childThreadId === null ||
            ["completed", "failed", "cancelled", "interrupted"].includes(task.status)
          ) {
            continue;
          }
          const child = yield* projections.getThreadRecords(task.childThreadId, [
            "runtimeRequests",
          ]);
          for (const request of child.runtimeRequests) {
            if (request.status !== "pending" || request.responseCapability.type !== "live") {
              continue;
            }
            if (request.kind === "user_input") {
              yield* wakeParent(task, request).pipe(
                Effect.catchCause((cause) =>
                  Effect.logWarning("catching up a delegated task question failed", {
                    taskId: task.id,
                    requestId: request.id,
                    cause,
                  }),
                ),
              );
            } else if (isApprovalRequestKind(request.kind)) {
              yield* wakeParentApproval(task, request).pipe(
                Effect.catchCause((cause) =>
                  Effect.logWarning("catching up a delegated task approval failed", {
                    taskId: task.id,
                    requestId: request.id,
                    cause,
                  }),
                ),
              );
            }
          }
        }
        return;
      }
      if (event.type === "subagent.updated") {
        const task = event.payload;
        if (
          task.origin !== "app_owned" ||
          task.childThreadId === null ||
          !["completed", "failed", "cancelled", "interrupted"].includes(task.status)
        ) {
          return;
        }
        // A settled task can no longer use an answer to its still-pending questions or approvals.
        const { runtimeRequests } = yield* projections.getThreadRecords(task.childThreadId, [
          "runtimeRequests",
        ]);
        const questions = runtimeRequests.filter((request) => request.kind === "user_input");
        const approvals = runtimeRequests.filter((request) => isApprovalRequestKind(request.kind));
        if (questions.length === 0 && approvals.length === 0) return;
        const child = yield* projections.getThreadRecords(task.childThreadId, ["runs", "nodes"]);
        const taskRunIds = new Set(
          child.runs
            .filter(
              (run) =>
                run.delegatedTaskId === task.id ||
                (run.delegatedTaskId === undefined &&
                  child.thread.forkedFrom?.type === "node" &&
                  child.thread.forkedFrom.nodeId === task.id),
            )
            .map((run) => run.id),
        );
        const taskNodeIds = new Set(
          child.nodes
            .filter((node) => node.runId !== null && taskRunIds.has(node.runId))
            .map((node) => node.id),
        );
        yield* cancelQueuedWakes(
          task.threadId,
          questions
            .filter((request) => taskNodeIds.has(request.nodeId))
            .map((request) => request.id),
          "question",
        );
        yield* cancelQueuedWakes(
          task.threadId,
          approvals
            .filter((request) => taskNodeIds.has(request.nodeId))
            .map((request) => request.id),
          "approval",
        );
        return;
      }
      if (event.type !== "runtime-request.updated") {
        return;
      }
      const isQuestion = event.payload.kind === "user_input";
      const isApproval = isApprovalRequestKind(event.payload.kind);
      if (!isQuestion && !isApproval) {
        return;
      }
      const child = yield* projections.getThread(event.threadId);
      const parentThreadId = child.lineage.parentThreadId;
      if (parentThreadId === null) return;
      const request = yield* projections.getRuntimeRequest(event.threadId, event.payload.id);
      if (event.payload.status !== "pending" || request?.status !== "pending") {
        yield* cancelQueuedWakes(
          parentThreadId,
          [event.payload.id],
          isApproval ? "approval" : "question",
        );
        return;
      }
      // Only live approvals pause execution waiting for a human click.
      if (isApproval && request.responseCapability.type !== "live") {
        return;
      }
      const parent = yield* projections.getThreadRecords(parentThreadId, ["subagents", "runs"]);
      const { runs } = yield* projections.getThreadRecords(child.id, ["runs"]);
      const run =
        runs.find((run) => run.id === event.runId) ??
        runs.toSorted((a, b) => b.ordinal - a.ordinal)[0];
      const taskId =
        run?.delegatedTaskId ??
        (child.forkedFrom?.type === "node" ? child.forkedFrom.nodeId : undefined);
      const task = parent.subagents.find(
        (candidate) => candidate.origin === "app_owned" && candidate.id === taskId,
      );
      if (
        task === undefined ||
        parent.thread.archivedAt !== null ||
        parent.thread.deletedAt !== null
      ) {
        return;
      }
      // A blocking delegate_task wait delivers the live question or approval itself.
      if (
        task.completionWake === "settled_only" &&
        event.payload.responseCapability.type === "live" &&
        parent.runs.some(
          (run) =>
            run.id === task.runId &&
            (run.status === "preparing" || run.status === "starting" || run.status === "running"),
        )
      ) {
        return;
      }
      if (isApproval) {
        yield* wakeParentApproval(task, request);
      } else {
        yield* wakeParent(task, request);
      }
    },
    (effect, event) =>
      effect.pipe(
        Effect.catchCause((cause) =>
          Effect.logWarning("waking the parent of a delegated task request failed", {
            threadId: event.threadId,
            cause,
          }),
        ),
      ),
  );

  const start: DelegatedTaskQuestionReactor["Service"]["start"] = () =>
    forkParked(
      Stream.runForEach(engine.streamDomainEvents, handle).pipe(
        Effect.catchCause((cause) =>
          Effect.logWarning("delegated task question event stream failed", { cause }),
        ),
      ),
    );

  return { start, handle } satisfies DelegatedTaskQuestionReactor["Service"];
});

export const layer = Layer.effect(DelegatedTaskQuestionReactor, make);
