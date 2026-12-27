import {
  AVAILABLE_CONNECTION_STATE,
  type SupervisorConnectionState,
} from "@nabla-engine/client-runtime/connection";
import { describe, expect, it } from "vite-plus/test";

import { outOfReachReason } from "./chatOutOfReach";

const connection = (over: Partial<SupervisorConnectionState>): SupervisorConnectionState => ({
  ...AVAILABLE_CONNECTION_STATE,
  desired: true,
  ...over,
});

describe("outOfReachReason", () => {
  it("gives a computer that starts its first two attempts", () => {
    expect(outOfReachReason(connection({ phase: "connecting", attempt: 1 }), false)).toBeNull();
    expect(outOfReachReason(connection({ phase: "backoff", attempt: 2 }), false)).toBeNull();
  });

  it("counts one that never answered, also while the next attempt runs", () => {
    expect(outOfReachReason(connection({ phase: "backoff", attempt: 3 }), false)).toBe("");
    expect(outOfReachReason(connection({ phase: "connecting", attempt: 4 }), false)).toBe("");
    expect(outOfReachReason(connection({ phase: "blocked", attempt: 1 }), false)).toBe("");
  });

  it("leaves alone one whose projects are here, and one nobody connects to", () => {
    expect(outOfReachReason(connection({ phase: "backoff", attempt: 9 }), true)).toBeNull();
    expect(
      outOfReachReason(connection({ desired: false, phase: "available", attempt: 9 }), false),
    ).toBeNull();
  });
});
