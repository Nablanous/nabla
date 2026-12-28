import { expect, it, vi } from "vite-plus/test";

vi.hoisted(() => vi.stubEnv("VITE_NABLA_NATIVE", "true"));

const opened = vi.hoisted(() => vi.fn<(computer: string | undefined, agentId: string) => void>());
vi.mock(import("../openAgent"), () => ({
  createNablaAgentOpener: (_router, options) => (agentId) =>
    opened(options?.environmentId, agentId),
}));

import { makeTestNablaHost } from "../../../test/nablaHost";
import { startNativeRuntime } from "./runtime";

it("opens an agent on the computer Nabla names, and on this one only when it names none", () => {
  const { openAgent } = startNativeRuntime(makeTestNablaHost());
  openAgent("release_notes");
  openAgent("release_notes", { environmentId: "env-laptop" });
  openAgent("release_notes", { environmentId: " " });
  openAgent("", { environmentId: "env-laptop" });
  expect(opened.mock.calls).toEqual([
    [undefined, "release_notes"],
    ["env-laptop", "release_notes"],
  ]);
});
