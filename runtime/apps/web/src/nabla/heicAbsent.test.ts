// The composer and the file preview in a build without heic-to (scripts/nabla/public-tree.json).
import { afterEach, describe, expect, it, vi } from "vite-plus/test";

import { classifyComposerAttachmentFile } from "../components/chat/composerAttachmentFiles";
import { decodeImagePreview } from "../components/files/decodeImagePreview";
import { imagePreviewFailureMessage, unsupportedImageAttachmentMessage } from "./heicSupport";

vi.mock("./heicDecoder", () => import("./heicDecoder.absent"));

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("HEIC without a decoder", () => {
  it("refuses HEIC and HEIF at the composer and keeps every other image", () => {
    expect(classifyComposerAttachmentFile({ name: "photo.heic", type: "" })).toBe(
      "unsupported-image",
    );
    expect(classifyComposerAttachmentFile({ name: "scan.HEIF", type: "image/heif" })).toBe(
      "unsupported-image",
    );
    expect(classifyComposerAttachmentFile({ name: "photo.jpg", type: "image/jpeg" })).toBe("image");
    expect(unsupportedImageAttachmentMessage({ name: "photo.heic", type: "" })).toBe(
      "'photo.heic' is a HEIC or HEIF image, which is not supported in this build. Attach GIF, JPEG, PNG, or WebP images.",
    );
  });

  it("fails a HEIC preview with the plain message without starting the decode worker", async () => {
    const worker = vi.fn();
    vi.stubGlobal("Worker", worker);
    await expect(
      decodeImagePreview("blob:photo", true, new AbortController().signal),
    ).rejects.toThrow("HEIC and HEIF previews are not supported in this build.");
    expect(worker).not.toHaveBeenCalled();
    expect(imagePreviewFailureMessage({ name: "photo.heic", mimeType: "image/heic" })).toBe(
      "HEIC and HEIF previews are not supported in this build.",
    );
  });
});
