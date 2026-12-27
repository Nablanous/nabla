import {
  EnvironmentId,
  PROVIDER_SEND_TURN_MAX_ATTACHMENTS,
  ThreadId,
} from "@nabla-engine/contracts";
import { expect, it, vi } from "vite-plus/test";

import { act, render } from "../../../test/render";
import { DraftId, useComposerDraftStore } from "../../composerDraftStore";
import { removeLocalStorageItem } from "../../hooks/useLocalStorage";
import { isMacPlatform } from "../../lib/utils";
import {
  MAX_STASH_ENTRIES,
  PROMPT_STASH_STORAGE_KEY,
  usePromptStashStore,
  writePromptStashStorageForTest,
} from "../../promptStashStore";
import {
  addPreparingComposerImages,
  countPreparingComposerImages,
  removePreparingComposerImages,
} from "./preparingComposerImages";
import { useComposerStash } from "./useComposerStash";

type StashInput = Parameters<typeof useComposerStash>[0];

function Harness({ input }: { input: StashInput }) {
  useComposerStash(input);
  return null;
}

function setupStash() {
  const target = DraftId.make("stash-preparing-image");
  const environmentId = EnvironmentId.make("stash-env");
  const promptRef = { current: "Describe this screenshot" };
  const input = {
    environmentId,
    composerDraftTarget: target,
    promptRef,
    readAttachmentDraft: () => ({ images: [], files: [] }),
    readTerminalContexts: () => [],
    routeThreadRef: { environmentId, threadId: ThreadId.make("stash-thread") },
    projectSelectionRequired: false,
    pendingUserInputs: [],
    activePendingProgress: null,
    prompt: promptRef.current,
    composerMenuOpen: false,
    isComposerCollapsedMobile: false,
    composerPreviewAnnotations: [],
    composerReviewComments: [],
    composerThreadContexts: [],
    attachmentTargetKey: target,
    isComposerDraftTargetOpen: () => true,
    composerEditorRef: { current: null },
    isRevertingCheckpoint: () => false,
    pendingThreadImportsRef: { current: new Map() },
    setComposerCursor: vi.fn(),
    setComposerTrigger: vi.fn(),
    importContextRecords: () => new Map(),
    expandMobileComposer: vi.fn(),
  } satisfies StashInput;
  return {
    input,
    [Symbol.dispose]() {
      useComposerDraftStore.getState().clearComposerContent(target);
      writePromptStashStorageForTest("");
      removeLocalStorageItem(PROMPT_STASH_STORAGE_KEY);
    },
  };
}

async function pressStash(repeat = false) {
  const mod = isMacPlatform(navigator.platform) ? { metaKey: true } : { ctrlKey: true };
  await act(() => {
    window.dispatchEvent(
      new KeyboardEvent("keydown", { key: "s", ...mod, repeat, bubbles: true, cancelable: true }),
    );
  });
}

it("keeps the draft when stashing while a pasted image is still compressing", async () => {
  using stash = setupStash();
  const target = stash.input.composerDraftTarget;
  addPreparingComposerImages(target, [
    {
      id: "pasted",
      name: "shot.png",
      file: new File(["png"], "shot.png", { type: "image/png" }),
      hidden: false,
    },
  ]);
  using _preparing = {
    [Symbol.dispose]: () => removePreparingComposerImages(target, new Set(["pasted"])),
  };
  await using _screen = await render(<Harness input={stash.input} />);
  await pressStash();

  expect(usePromptStashStore.getState().entries).toEqual([]);
  expect(stash.input.promptRef.current).toBe("Describe this screenshot");
  expect(countPreparingComposerImages(target)).toBe(1);
});

it("keeps the draft in the composer when the stash is full", async () => {
  using stash = setupStash();
  const entries = Array.from({ length: MAX_STASH_ENTRIES }, (_, index) => ({
    id: `entry-${index}`,
    createdAt: "2026-10-01T00:00:00.000Z",
    prompt: `prompt ${index}`,
    attachments: [],
    droppedImageNames: [],
  }));
  writePromptStashStorageForTest(JSON.stringify({ version: 2, state: { entries } }));
  await using _screen = await render(<Harness input={stash.input} />);

  await pressStash();

  expect(usePromptStashStore.getState().entries).toEqual(entries);
  expect(stash.input.promptRef.current).toBe("Describe this screenshot");
});

// Restoring a prompt drops the attachments beyond the limit.
it("keeps a draft with too many attachments in the composer", async () => {
  using stash = setupStash();
  const images = Array.from({ length: PROVIDER_SEND_TURN_MAX_ATTACHMENTS + 1 }, (_, index) => ({
    type: "image" as const,
    id: `image-${index}`,
    name: `image-${index}.png`,
    mimeType: "image/png",
    sizeBytes: 3,
    previewUrl: `blob:image-${index}`,
    file: new File(["png"], `image-${index}.png`, { type: "image/png" }),
  }));
  await using _screen = await render(
    <Harness input={{ ...stash.input, readAttachmentDraft: () => ({ images, files: [] }) }} />,
  );

  await pressStash();

  expect(usePromptStashStore.getState().entries).toEqual([]);
  expect(stash.input.promptRef.current).toBe("Describe this screenshot");
});

it("keeps a prompt stashed after the stash shortcut repeats", async () => {
  using stash = setupStash();
  const prompt = stash.input.promptRef.current;
  await using _screen = await render(<Harness input={stash.input} />);

  await pressStash();
  expect(usePromptStashStore.getState().entries.map((entry) => entry.prompt)).toEqual([prompt]);
  expect(stash.input.promptRef.current).toBe("");

  await pressStash(true);
  expect({
    saved: usePromptStashStore.getState().entries.map((entry) => entry.prompt),
    composer: stash.input.promptRef.current,
  }).toEqual({ saved: [prompt], composer: "" });
});
