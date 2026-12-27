import {
  type EngineActionInput,
  ThreadId,
  NablaTeamRunRequest,
  NablaRunRef,
  NablaRunRequestRef,
  nablaThreadTitle,
} from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";
import * as S from "effect/Schema";
import { NablaControlPlane } from "../../../nabla/NablaControlPlane.ts";
import { callerOrClientOf } from "../nabla/handlers.ts";
import { ActionStore } from "./store.ts";
import { encode, denied, invalid, unavailable, type Thread, type Check } from "./github.ts";

type Input = EngineActionInput<"engine_workflow">;

const runStatus = (status: string) =>
  ({
    pending_approval: "waiting",
    approved: "running",
    rejected: "cancelled",
    expired: "cancelled",
    ok: "completed",
    stopped: "cancelled",
    running: "running",
  })[status] ?? "failed";

export const workflow = Effect.fn("EngineActions.workflow")(function* (
  input: Input,
  thread: Thread,
  check: Check,
) {
  const { threadId, agentId, outsideClient } = yield* callerOrClientOf().pipe(
    Effect.mapError(() => denied("This thread cannot run agent teams.")),
  );
  const owner = { threadId, agentId };
  const plane = yield* NablaControlPlane;
  const store = yield* ActionStore;
  const { action, workflow, runId, key, value, idempotencyKey } = input;
  switch (action) {
    case "hooks":
      return { hooks: [] };
    case "store":
      return yield* store.transaction(thread, (state) =>
        Effect.succeed({
          result: { entries: state.entries.filter((e) => e.key.startsWith(key ?? "")) },
        }),
      );
    case "store_set":
    case "store_delete": {
      if (!key || (action === "store_set" && value === undefined))
        return yield* invalid("Supply a key and a JSON value for store_set.");
      if (value !== undefined && (yield* encode(value)).length > 16384)
        return yield* invalid("Value too large.");
      return yield* store.transaction(thread, (state) =>
        Effect.gen(function* () {
          const entries = state.entries.filter((e) => e.key !== key);
          const deleted = entries.length !== state.entries.length;
          if (action === "store_set" && value !== undefined) entries.push({ key, value });
          yield* check;
          return {
            state: { ...state, entries },
            result: { key, deleted: action === "store_delete" && deleted },
          };
        }),
      );
    }
    case "start": {
      if (!workflow || !idempotencyKey || input.input === undefined)
        return yield* invalid("Provide workflow, input and idempotencyKey.");
      const body = typeof input.input === "string" ? input.input : yield* encode(input.input);
      if (body.length > 65536 || !/^[a-zA-Z0-9_-]+$/u.test(workflow))
        return yield* invalid("Invalid team or input.");
      const request = yield* S.decodeEffect(NablaTeamRunRequest)({
        ...owner,
        teamId: workflow,
        query: body,
        workspace: null,
        permission: "plan",
        threadTitle: nablaThreadTitle(thread.title),
      }).pipe(Effect.mapError(() => invalid("Invalid workflow request.")));
      // 같은 프로젝트에서도 외부 앱의 실행 키는 승인한 연결에만 속한다.
      const storeOwner = outsideClient ? { ...thread, id: ThreadId.make(threadId) } : thread;
      return yield* store.transaction(storeOwner, (state) =>
        Effect.gen(function* () {
          const existing = state.starts.find(
            (s) => s.key === idempotencyKey && s.workflow === workflow,
          );
          if (existing)
            return {
              result: {
                runId: existing.runId,
                created: false,
                status: "waiting",
                approveIn: "Nabla Inbox",
              },
            };
          yield* check;
          const receipt = yield* plane.teamRunRequest(request).pipe(Effect.mapError(unavailable));
          return {
            state: {
              ...state,
              starts: [
                ...state.starts,
                { key: idempotencyKey, workflow, runId: receipt.requestId },
              ],
            },
            result: {
              runId: receipt.requestId,
              created: true,
              status: "waiting",
              approveIn: receipt.approveIn,
            },
          };
        }),
      );
    }
    case "list":
    case "questions": {
      const { requests } = yield* plane
        .runsList({ ...owner, limit: 30 })
        .pipe(Effect.mapError(unavailable));
      const rows = requests
        .map((r) => ({
          runId: r.requestId,
          workflow: r.teamId,
          status: runStatus(r.status),
          subject: thread.id,
          createdAt: r.createdAt,
          executionId: r.runId,
        }))
        .filter(
          (r) =>
            (!workflow || r.workflow === workflow) &&
            (!input.status || input.status === r.status) &&
            (!input.tag || input.tag === r.workflow) &&
            (!input.subject || input.subject === thread.id),
        );
      if (action === "questions")
        return {
          questions: rows
            .filter((r) => r.status === "waiting" && (!input.kind || input.kind === "approval"))
            .map((r) => ({ ...r, kind: "approval", wait: "Inbox" })),
        };
      const offset = input.before ? rows.findIndex((r) => r.runId === input.before) + 1 : 0;
      if (input.before && !offset) return yield* invalid("Invalid workflow cursor.");
      const end = offset + (input.limit ?? 30);
      return { runs: rows.slice(offset, end), more: rows.length > end };
    }
    case "read":
    case "cancel": {
      if (!runId) return yield* invalid("A workflow runId is required.");
      const requestRef = yield* S.decodeEffect(NablaRunRequestRef)({
        ...owner,
        requestId: runId,
      }).pipe(Effect.mapError(() => invalid("Invalid runId.")));
      const request = yield* plane.runRequestStatus(requestRef).pipe(Effect.mapError(unavailable));
      if (!request.runId) {
        if (action === "cancel")
          return yield* denied("Only a person can dismiss a pending Inbox request.");
        return { runId, workflow: request.teamId, status: runStatus(request.status), steps: [] };
      }
      const ref = yield* S.decodeEffect(NablaRunRef)({ ...owner, runId: request.runId }).pipe(
        Effect.mapError(unavailable),
      );
      if (action === "cancel") {
        yield* check;
        const cancelled = yield* plane.runCancel(ref).pipe(Effect.mapError(unavailable));
        return { runId, status: runStatus(cancelled.status) };
      }
      const run = yield* plane.runStatus(ref).pipe(Effect.mapError(unavailable));
      return {
        runId,
        workflow: run.teamId,
        status: runStatus(run.status),
        steps: run.nodes.map((n) => ({ ...n })),
        output: run.output,
      };
    }
    case "resume":
    case "signal":
    case "withdraw":
      return yield* denied(
        "Agent team runs have no agent-controlled waits or retries. Only a person can answer in Inbox.",
      );
  }
});
