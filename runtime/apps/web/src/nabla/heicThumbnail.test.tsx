// A HEIC thumbnail in a thread, in a build without heic-to (scripts/nabla/public-tree.json).
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vite-plus/test";

import { AttachmentImage } from "../components/media/AttachmentImage";
import { unsupportedHeicImageLabel } from "./heicSupport";

vi.mock("./heicDecoder", () => import("./heicDecoder.absent"));

const message = "HEIC and HEIF previews are not supported in this build.";

describe("HEIC thumbnails", () => {
  it("label a HEIC or HEIF image only when the decoder is absent", () => {
    expect(unsupportedHeicImageLabel({ name: "photo.heic" }, false)).toBe(message);
    expect(unsupportedHeicImageLabel({ name: "scan", mimeType: "image/heif" }, false)).toBe(
      message,
    );
    expect(unsupportedHeicImageLabel({ name: "photo.heic" }, true)).toBeUndefined();
    expect(unsupportedHeicImageLabel({ name: "photo.png" }, false)).toBeUndefined();
  });

  it("render a HEIC attachment with the message as its alt text", () => {
    const markup = renderToStaticMarkup(
      <AttachmentImage src="blob:heic" name="photo.heic" mimeType="image/heic" alt="photo.heic" />,
    );
    expect(markup).toContain(`alt="${message}"`);
    expect(markup).toContain(`src="blob:heic"`);
    const png = renderToStaticMarkup(<AttachmentImage src="blob:png" name="photo.png" alt="p" />);
    expect(png).toContain('<img src="blob:png" alt="p"/>');
    expect(png).not.toContain(message);
  });
});
