import type { OrchestrationV2ThreadProjection, RunId } from "@nabla-engine/contracts";

type VisibleRow = OrchestrationV2ThreadProjection["visibleTurnItems"][number];

/** The notice of `ProviderRuntimeRecoveryService` that a restart cancelled the run. */
const saysCancelled = ({ item }: VisibleRow): boolean =>
  item.type === "system_notice" && item.id.endsWith(":signal:server-recovery");

/**
 * A chat that went on after a restart says so in one line, "Nabla restarted and resumed this
 * turn" (Nabla D903). The notice that its turn was cancelled is no news beside it. Neither is a
 * continuation that was itself cut before it began: the pause ahead of an update leaves one.
 */
export function withoutContinuedRestartRows<Row extends VisibleRow>(
  rows: ReadonlyArray<Row>,
  runs: OrchestrationV2ThreadProjection["runs"],
): ReadonlyArray<Row> {
  const continued = new Set<RunId>();
  for (const { restartContinuationOfRunId } of runs)
    if (restartContinuationOfRunId !== undefined) continued.add(restartContinuationOfRunId);
  if (continued.size === 0) return rows;
  const neverBegan = new Set(
    runs.flatMap(({ id, startedAt, restartContinuationOfRunId }) =>
      continued.has(id) && startedAt === null && restartContinuationOfRunId !== undefined
        ? [id]
        : [],
    ),
  );
  const hidden = (row: Row): boolean => {
    const { runId, type } = row.item;
    if (runId === null || !continued.has(runId)) return false;
    return saysCancelled(row) || (type === "notification" && neverBegan.has(runId));
  };
  return rows.some(hidden) ? rows.filter((row) => !hidden(row)) : rows;
}
