// @effect-diagnostics nodeBuiltinImport:off - verifies Node EventEmitter and OS priority constants.
import * as NodeEvents from "node:events";
import * as NodeOS from "node:os";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";

import {
  AGENT_PROCESS_PRIORITY,
  lowerAgentChildPriority,
  lowerAgentProcessPriority,
  setAgentProcessPrioritySetterForTest,
} from "./nablaProcessPriority.ts";

describe("nablaProcessPriority", () => {
  let restore: (() => void) | undefined;

  afterEach(() => {
    restore?.();
    restore = undefined;
  });

  it("sets below-normal priority for a valid pid", () => {
    const calls: Array<{ pid: number; priority: number }> = [];
    restore = setAgentProcessPrioritySetterForTest((pid, priority) => {
      calls.push({ pid, priority });
    });

    expect(lowerAgentProcessPriority(4242)).toBe(true);
    expect(calls).toEqual([
      { pid: 4242, priority: NodeOS.constants.priority.PRIORITY_BELOW_NORMAL },
    ]);
    expect(AGENT_PROCESS_PRIORITY).toBe(NodeOS.constants.priority.PRIORITY_BELOW_NORMAL);
  });

  it("ignores invalid, missing, or already-gone pids and OS refusals without throwing", () => {
    const setter = vi.fn((_pid: number, _priority: number) => {
      const error = Object.assign(new Error("EPERM: operation not permitted"), { code: "EPERM" });
      throw error;
    });
    restore = setAgentProcessPrioritySetterForTest(setter);

    expect(lowerAgentProcessPriority(undefined)).toBe(false);
    expect(lowerAgentProcessPriority(0)).toBe(false);
    expect(lowerAgentProcessPriority(-5)).toBe(false);
    expect(lowerAgentProcessPriority(1.5)).toBe(false);
    expect(setter).not.toHaveBeenCalled();

    expect(() => lowerAgentProcessPriority(5150)).not.toThrow();
    expect(lowerAgentProcessPriority(5150)).toBe(false);
    expect(setter).toHaveBeenCalledTimes(2);
    expect(setter).toHaveBeenCalledWith(5150, AGENT_PROCESS_PRIORITY);
  });

  it("lowers a worker-spawned child once its spawn event supplies the pid", () => {
    const seen: Array<number> = [];
    restore = setAgentProcessPrioritySetterForTest((pid) => {
      seen.push(pid);
    });

    const child = Object.assign(new NodeEvents.EventEmitter(), {
      pid: undefined as number | undefined,
    });
    expect(lowerAgentChildPriority(child)).toBe(false);
    expect(seen).toEqual([]);

    child.pid = 7331;
    child.emit("spawn");
    expect(seen).toEqual([7331]);
  });
});
