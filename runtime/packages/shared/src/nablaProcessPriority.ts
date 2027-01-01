// @effect-diagnostics nodeBuiltinImport:off - OS process priority is a Node boundary.
import * as NodeOS from "node:os";

export const AGENT_PROCESS_PRIORITY = NodeOS.constants.priority.PRIORITY_BELOW_NORMAL;

export type AgentProcessPrioritySetter = (pid: number, priority: number) => void;

export interface SpawnedPriorityTarget {
  readonly pid?: number | undefined;
  once(event: "spawn", listener: () => void): unknown;
}

let prioritySetter: AgentProcessPrioritySetter = NodeOS.setPriority;

/**
 * Lowers an agent process to below-normal scheduling priority so its work and descendants leave
 * CPU headroom for Nabla. Invalid or already-exited pids and OS refusals are ignored.
 */
export function lowerAgentProcessPriority(pid: number | undefined): boolean {
  if (typeof pid !== "number" || !Number.isSafeInteger(pid) || pid <= 0) {
    return false;
  }
  try {
    prioritySetter(pid, AGENT_PROCESS_PRIORITY);
    return true;
  } catch {
    return false;
  }
}

/**
 * Lowers a Node or worker-spawned child process right away when its pid is already known, or on
 * its `"spawn"` event when spawned asynchronously (such as `SpawnWorker.spawnPiped` on Windows).
 */
export function lowerAgentChildPriority(child: SpawnedPriorityTarget): boolean {
  if (child.pid !== undefined) {
    return lowerAgentProcessPriority(child.pid);
  }
  child.once("spawn", () => {
    lowerAgentProcessPriority(child.pid);
  });
  return false;
}

/** Replaces the OS priority setter in tests and returns a disposer restoring the previous one. */
export function setAgentProcessPrioritySetterForTest(
  setter: AgentProcessPrioritySetter | null,
): () => void {
  const previous = prioritySetter;
  prioritySetter = setter ?? NodeOS.setPriority;
  return () => {
    prioritySetter = previous;
  };
}
