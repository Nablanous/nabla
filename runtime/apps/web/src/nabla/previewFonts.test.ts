import type { BundledFontFace } from "@betteroffice/fonts";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";

const loadBundledFontBytes = vi.hoisted(() => vi.fn<() => Promise<ArrayBuffer>>());
vi.mock("@betteroffice/fonts", () => ({ loadBundledFontBytes }));

import { loadPreviewFont } from "./previewFonts";

const face = (file: string, script?: "cjk-kr" | "cjk-jp" | "cjk-sc") =>
  ({ family: "a face", file, script, weight: 400, style: "normal" }) as BundledFontFace;
const bytes = (size: number) => new ArrayBuffer(size);

afterEach(() => {
  vi.unstubAllGlobals();
  loadBundledFontBytes.mockReset();
});

describe("loadPreviewFont", () => {
  it("uses the face the build carries and asks nobody", async () => {
    const fetch = vi.fn();
    vi.stubGlobal("fetch", fetch);
    loadBundledFontBytes.mockResolvedValue(bytes(4));

    expect((await loadPreviewFont(face("carried.otf", "cjk-kr"))).byteLength).toBe(4);
    expect(fetch).not.toHaveBeenCalled();
  });

  it("asks Nabla's server once for a CJK face the build leaves out", async () => {
    const fetch = vi.fn(async () => new Response(bytes(9)));
    vi.stubGlobal("fetch", fetch);
    loadBundledFontBytes.mockRejectedValue(new Error("HTTP 404"));

    const [first, second] = await Promise.all([
      loadPreviewFont(face("NotoSansKR-Regular.otf", "cjk-kr")),
      loadPreviewFont(face("NotoSansKR-Regular.otf", "cjk-kr")),
    ]);
    expect([first.byteLength, second.byteLength]).toEqual([9, 9]);
    expect(fetch.mock.calls).toEqual([["/api/preview-fonts/NotoSansKR-Regular.otf"]]);
  });

  it("fails as the package does when the server has no font either, and asks again the next time", async () => {
    const fetch = vi
      .fn<() => Promise<Response>>()
      .mockResolvedValueOnce(new Response("offline", { status: 503 }))
      .mockResolvedValueOnce(new Response(bytes(5)));
    vi.stubGlobal("fetch", fetch);
    loadBundledFontBytes.mockRejectedValue(new Error("HTTP 404"));

    await expect(loadPreviewFont(face("NotoSansJP-Regular.otf", "cjk-jp"))).rejects.toThrow(
      "HTTP 404",
    );
    expect((await loadPreviewFont(face("NotoSansJP-Regular.otf", "cjk-jp"))).byteLength).toBe(5);
  });

  it("leaves every other face to the package", async () => {
    const fetch = vi.fn();
    vi.stubGlobal("fetch", fetch);
    loadBundledFontBytes.mockRejectedValue(new Error("HTTP 404"));

    await expect(loadPreviewFont(face("Carlito-Regular.ttf"))).rejects.toThrow("HTTP 404");
    expect(fetch).not.toHaveBeenCalled();
  });
});
