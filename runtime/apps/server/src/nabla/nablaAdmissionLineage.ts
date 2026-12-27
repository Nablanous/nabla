import {
  NABLA_LINEAGE_ANCESTORS_MAX,
  type ModelSelection,
  type OrchestrationV2ThreadShell,
  type ThreadId,
} from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";

import type * as ProjectionStore from "../orchestration-v2/ProjectionStore.ts";
import type * as NablaThreadLaunches from "./NablaThreadLaunches.ts";

/** What a step up the lineage reads of a thread. */
export type NablaLineageThread = Pick<
  OrchestrationV2ThreadShell,
  "id" | "createdBy" | "lineage" | "delegatedFrom"
>;

/** How the cost door reads the threads above a turn's own; the caller's projection store. */
export interface NablaThreadShellReader {
  readonly getThreadShell: (
    threadId: ThreadId,
  ) => Effect.Effect<NablaLineageThread | null, ProjectionStore.ProjectionStoreV2Error>;
}

type Step =
  | { readonly _tag: "parent"; readonly threadId: ThreadId; readonly launched: boolean }
  | { readonly _tag: "root" }
  | { readonly _tag: "unknown" };

/**
 * The thread above `thread`: its lineage parent (a fork's source, a subagent's parent), else the
 * thread whose agent launched it. An agent-made thread without either, and a task a linked
 * environment handed over, came from a thread this walk cannot see, so the step is unknown.
 */
const stepUp = Effect.fn("NablaAdmissionLineage.stepUp")(function* (
  thread: NablaLineageThread,
  launches: NablaThreadLaunches.NablaThreadLaunches["Service"] | undefined,
) {
  const parent = thread.lineage.parentThreadId;
  if (parent !== null) return { _tag: "parent", threadId: parent, launched: false } as Step;
  const launch = launches === undefined ? undefined : yield* launches.lookup(thread.id);
  if (launch?._tag === "launched") {
    return { _tag: "parent", threadId: launch.launchedByThreadId, launched: true } as Step;
  }
  if (launch === undefined || launch._tag === "unreadable") return { _tag: "unknown" } as Step;
  return thread.delegatedFrom != null || thread.createdBy === "agent"
    ? ({ _tag: "unknown" } as Step)
    : ({ _tag: "root" } as Step);
});

/** Interface 4.3 `lineage` and `delegatedFromThreadId` of a turn's thread. */
export const resolveLineage = Effect.fn("NablaAdmissionLineage.resolveLineage")(function* (
  thread: NablaLineageThread,
  threads: NablaThreadShellReader | undefined,
  launches: NablaThreadLaunches.NablaThreadLaunches["Service"] | undefined,
) {
  const first = yield* stepUp(thread, launches);
  const launchedByThreadId = first._tag === "parent" && first.launched ? first.threadId : null;
  const { parentThreadId, relationshipToParent } = thread.lineage;
  const delegatedFromThreadId =
    relationshipToParent === "subagent" ||
    (relationshipToParent === "fork" && thread.createdBy === "agent")
      ? parentThreadId
      : launchedByThreadId;
  const ancestors: Array<ThreadId> = [];
  const seen = new Set<ThreadId>([thread.id]);
  let step = first;
  let truncated = false;
  while (step._tag === "parent") {
    if (seen.has(step.threadId) || ancestors.length >= NABLA_LINEAGE_ANCESTORS_MAX) {
      truncated = true;
      break;
    }
    ancestors.push(step.threadId);
    seen.add(step.threadId);
    // A thread that cannot be read ends the walk without a root: the chain may go on above it.
    const shell =
      threads === undefined
        ? null
        : yield* threads.getThreadShell(step.threadId).pipe(Effect.orElseSucceed(() => null));
    if (shell === null) {
      truncated = true;
      break;
    }
    step = yield* stepUp(shell, launches);
  }
  if (step._tag === "unknown") truncated = true;
  return {
    lineage: {
      rootThreadId: truncated ? null : (ancestors.at(-1) ?? thread.id),
      ancestors,
      truncated,
      launchedByThreadId,
    },
    delegatedFromThreadId,
  };
});

// The reasoning option ids the thread API and the picker read as an effort level.
const EFFORT_OPTION_IDS = ["reasoningEffort", "effort", "reasoning"] as const;

/** The reasoning level a selection carries, as the turn sends it; null for the model's default. */
export const selectionEffort = (selection: Pick<ModelSelection, "options">): string | null => {
  for (const id of EFFORT_OPTION_IDS) {
    const value = selection.options?.find((option) => option.id === id)?.value;
    if (typeof value === "string" && value.trim().length > 0) return value.trim();
  }
  return null;
};
