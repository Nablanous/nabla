// @effect-diagnostics nodeBuiltinImport:off -- The test compares the decoder slot with the tree's own node_modules.
import * as NodeFS from "node:fs";
import * as NodePath from "node:path";
import * as NodeURL from "node:url";

import { describe, expect, it } from "vite-plus/test";

import * as absent from "./heicDecoder.absent";
import { HEIC_DECODER_AVAILABLE } from "./heicDecoder";
import {
  attachableImageTypes,
  imagePreviewFailureMessage,
  isUnsupportedHeicFile,
  unsupportedImageAttachmentMessage,
} from "./heicSupport";

describe("HEIC support wording", () => {
  it("keeps upstream's wording when the decoder is present", () => {
    expect(
      unsupportedImageAttachmentMessage({ name: "photo.cr2", type: "image/x-canon-cr2" }, true),
    ).toBe(
      "'photo.cr2' is not a supported image type. Attach GIF, HEIC, HEIF, JPEG, PNG, or WebP images.",
    );
    expect(isUnsupportedHeicFile({ name: "photo.heic", type: "" }, true)).toBe(false);
    expect(imagePreviewFailureMessage({ name: "photo.heic", mimeType: "image/heic" }, true)).toBe(
      "Unable to load image.",
    );
  });

  it("stops advertising HEIC and HEIF and names them when the decoder is absent", () => {
    expect(attachableImageTypes(false)).toBe("GIF, JPEG, PNG, or WebP");
    expect(unsupportedImageAttachmentMessage({ name: "IMG_1.HEIC", type: "" }, false)).toBe(
      "'IMG_1.HEIC' is a HEIC or HEIF image, which is not supported in this build. Attach GIF, JPEG, PNG, or WebP images.",
    );
    expect(
      unsupportedImageAttachmentMessage({ name: "photo.cr2", type: "image/x-canon-cr2" }, false),
    ).toBe("'photo.cr2' is not a supported image type. Attach GIF, JPEG, PNG, or WebP images.");
    expect(imagePreviewFailureMessage({ name: "scan.heif" }, false)).toBe(
      "HEIC and HEIF previews are not supported in this build.",
    );
    expect(imagePreviewFailureMessage({ name: "photo.png", mimeType: "image/png" }, false)).toBe(
      "Unable to load image.",
    );
  });

  it("has an empty decoder slot in a build without heic-to", () => {
    expect(absent.HEIC_DECODER_AVAILABLE).toBe(false);
    expect(absent.decodeHeicToBitmap).toBeNull();
    expect(absent.decodeHeicToPng).toBeNull();
  });

  it("points the decoder slot at heic-to exactly when this tree installs it", () => {
    const webRoot = NodePath.resolve(NodeURL.fileURLToPath(new URL("../..", import.meta.url)));
    const installed = NodeFS.existsSync(
      NodePath.join(webRoot, "node_modules", "heic-to", "package.json"),
    );
    expect(HEIC_DECODER_AVAILABLE).toBe(installed);
  });
});
