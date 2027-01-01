import { EnvironmentId, type ExecutionEnvironmentDescriptor } from "@nabla-engine/contracts";
import * as Equal from "effect/Equal";
import { describe, expect, it } from "vite-plus/test";

import {
  attachPrimaryDescriptor,
  PrimaryConnectionTarget,
  readPrimaryDescriptor,
} from "./model.ts";

describe("primary target descriptor attachment", () => {
  it("stores and reads the discovered descriptor without changing target equality", () => {
    const left = new PrimaryConnectionTarget({
      environmentId: EnvironmentId.make("env-local"),
      label: "Local PC",
      httpBaseUrl: "http://127.0.0.1:47220/api/runtime",
      wsBaseUrl: "ws://127.0.0.1:47220/api/runtime/ws",
    });
    const right = new PrimaryConnectionTarget({
      environmentId: EnvironmentId.make("env-local"),
      label: "Local PC",
      httpBaseUrl: "http://127.0.0.1:47220/api/runtime",
      wsBaseUrl: "ws://127.0.0.1:47220/api/runtime/ws",
    });
    const descriptor: ExecutionEnvironmentDescriptor = {
      environmentId: EnvironmentId.make("env-local"),
      label: "Local PC",
      platform: { os: "windows", arch: "x64" },
      serverVersion: "0.0.0-test",
      capabilities: {
        repositoryIdentity: false,
        shellThreadFamilies: false,
        shellOlderSettled: false,
      },
    };

    expect(readPrimaryDescriptor(left)).toBeUndefined();
    attachPrimaryDescriptor(left, descriptor);
    expect(readPrimaryDescriptor(left)).toBe(descriptor);
    expect(Equal.equals(left, right)).toBe(true);
  });
});
