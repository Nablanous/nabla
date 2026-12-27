import { type BundledFontFace, loadBundledFontBytes } from "@betteroffice/fonts";

/** Nabla's own server hands over the faces a build leaves out (`backend/preview_fonts.py`). */
const PREVIEW_FONTS_PATH = "/api/preview-fonts/";

const served = new Map<string, Promise<ArrayBuffer>>();

/**
 * A face the document previews draw with. Nabla's Windows installer leaves the five CJK faces out (D875): there the
 * server answers with the computer's own font, the family the face stands in for, or with the face itself after it
 * downloaded it once. The bytes differ from the package's, which checks their length, so they do not go through it.
 */
export function loadPreviewFont(face: BundledFontFace): Promise<ArrayBuffer> {
  if (!face.script?.startsWith("cjk-")) return loadBundledFontBytes(face);

  const known = served.get(face.file);
  if (known) return known;

  const loading = loadBundledFontBytes(face).catch(async (missing: unknown) => {
    const response = await fetch(`${PREVIEW_FONTS_PATH}${face.file}`);
    if (!response.ok) throw missing;
    return response.arrayBuffer();
  });
  served.set(face.file, loading);
  // A failed load is forgotten, so the next page that needs the face asks again.
  loading.catch(() => served.delete(face.file));
  return loading;
}
