import { scopeProjectRef } from "@nabla-engine/client-runtime/environment";
import { EnvironmentId, ProjectId } from "@nabla-engine/contracts";
import { expect, it, vi } from "vite-plus/test";

import { makeTestNablaHost } from "../../test/nablaHost";
import type { DraftId } from "../composerDraftStore";
import { createMemoryStorage } from "../lib/storage";

const PROJECT = "project-key";
const projectRef = scopeProjectRef(EnvironmentId.make("here"), ProjectId.make("project"));
const draft = (id: string) => id as DraftId;

/** Runs in pages that share one storage, as the app's windows do. */
async function withWindows(
  run: (
    open: (options?: {
      readonly quick: boolean;
    }) => Promise<typeof import("../composerDraftStore")>,
  ) => Promise<void>,
): Promise<void> {
  vi.stubGlobal("localStorage", createMemoryStorage());
  vi.stubGlobal("window", new EventTarget());
  vi.useFakeTimers();
  try {
    await run(async ({ quick } = { quick: false }) => {
      vi.resetModules();
      const { setNablaHost } = await import("./native/host");
      setNablaHost(makeTestNablaHost({ quick }));
      return import("../composerDraftStore");
    });
  } finally {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.resetModules();
  }
}
const saved = () => vi.advanceTimersByTimeAsync(300);

it("the quick window's new conversation leaves the main window's unsent draft in place", async () => {
  await withWindows(async (open) => {
    const main = (await open()).useComposerDraftStore.getState();
    main.setLogicalProjectDraftThreadId(PROJECT, projectRef, draft("main"));
    await saved();

    const quick = (await open({ quick: true })).useComposerDraftStore.getState();
    expect(quick.getDraftSessionByLogicalProjectKey(PROJECT)).toBeNull();
    quick.setLogicalProjectDraftThreadId(PROJECT, projectRef, draft("quick"));
    expect(quick.getDraftSession(draft("quick"))).toMatchObject({ logicalProjectKey: PROJECT });
    await saved();

    main.setPrompt(draft("main"), "Not sent yet");
    await saved();

    const later = (await open()).useComposerDraftStore.getState();
    expect(later.getDraftSessionByLogicalProjectKey(PROJECT)?.draftId).toBe("main");
    expect(later.getComposerDraft(draft("main"))?.prompt).toBe("Not sent yet");
    expect(later.getDraftSession(draft("quick"))).toBeNull();
  });
});

it("words left unsent in the quick window are kept as a draft the main window lists", async () => {
  await withWindows(async (open) => {
    const quick = (await open({ quick: true })).useComposerDraftStore.getState();
    quick.setLogicalProjectDraftThreadId(PROJECT, projectRef, draft("quick"));
    quick.setPrompt(draft("quick"), "Not sent either");
    await saved();

    const later = (await open()).useComposerDraftStore.getState();
    expect(later.getDraftSession(draft("quick"))).toMatchObject({ logicalProjectKey: PROJECT });
    expect(later.getComposerDraft(draft("quick"))?.prompt).toBe("Not sent either");
    expect(later.getDraftSessionByLogicalProjectKey(PROJECT)).toBeNull();
  });
});
