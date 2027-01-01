import { expect, it, vi } from "vite-plus/test";

vi.hoisted(() => vi.stubEnv("VITE_NABLA_NATIVE", "true"));

const made = vi.hoisted(() => ({
  environment: vi.fn(),
  build: vi.fn(),
  prompt: vi.fn(),
  quickChat: vi.fn(),
  newDraft: vi.fn(),
}));
const opens = vi.hoisted(() => async () => ({ ok: true as const, draftId: "draft" as never }));
vi.mock(import("../openEnvironment"), () => ({
  createNablaEnvironmentOpener: () => {
    made.environment();
    return () => {};
  },
}));
vi.mock(import("../openBuildDraft"), async (original) => ({
  ...(await original()),
  createNablaBuildDraftOpener: () => {
    made.build();
    return opens;
  },
  createNablaPromptDraftOpener: () => {
    made.prompt();
    return opens;
  },
}));
vi.mock(import("../quickChat"), async (original) => ({
  ...(await original()),
  createQuickChatStarter: () => {
    made.quickChat();
    return async () => {};
  },
}));
vi.mock(import("../nablaProjectAdd"), async (original) => ({
  ...(await original()),
  setNablaNewDraftOpener: made.newDraft,
}));

import { makeTestNablaHost } from "../../../test/nablaHost";
import { startNativeRuntime } from "./runtime";

// Each keeps state between calls: the draft it is opening, its router subscription, and for a
// project the shell names, who opens a new draft there.
it("makes each way into the Chat once, as it starts", async () => {
  const chat = startNativeRuntime(makeTestNablaHost());
  const once = () => {
    for (const [name, make] of Object.entries(made)) expect(make, name).toHaveBeenCalledOnce();
  };
  once();
  chat.openEnvironment("env-laptop");
  chat.openEnvironment("env-laptop");
  chat.newChat();
  chat.newChat();
  await chat.openPromptDraft({ prompt: "One" });
  await chat.openPromptDraft({ prompt: "Two" });
  once();
});
