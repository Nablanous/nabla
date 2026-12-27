import { readBinaryPreview } from "./readBinaryPreview";
import { HEIC_DECODER_AVAILABLE } from "../../nabla/heicDecoder";
import { HEIC_PREVIEW_UNSUPPORTED_MESSAGE } from "../../nabla/heicShared";

export async function decodeImagePreview(src: string, heif: boolean, signal: AbortSignal) {
  // Nabla: no worker for a format this build cannot decode (scripts/nabla/public-tree.json).
  if (heif && !HEIC_DECODER_AVAILABLE) throw new Error(HEIC_PREVIEW_UNSUPPORTED_MESSAGE);
  const worker = new Worker(new URL("./imageDecode.worker.ts", import.meta.url), {
    type: "module",
  });
  const controller = new AbortController();
  try {
    return await new Promise<Blob>((resolve, reject) => {
      const fail = (message: string) => reject(new Error(message));
      const abort = () => fail("Image decoding cancelled.");
      signal.addEventListener("abort", abort, { signal: controller.signal });
      if (signal.aborted) return abort();
      const timer = setTimeout(() => fail("This image took too long to decode."), 30_000);
      controller.signal.addEventListener("abort", () => clearTimeout(timer), { once: true });
      worker.addEventListener("error", () => fail("Could not load the image decoder."));
      worker.addEventListener("message", (event: MessageEvent<{ blob?: Blob; error?: string }>) => {
        if (event.data.blob) resolve(event.data.blob);
        else fail(event.data.error ?? "Could not decode this image.");
      });
      void readBinaryPreview(src, controller.signal).then(
        (bytes) => worker.postMessage({ bytes, heif }, [bytes]),
        reject,
      );
    });
  } finally {
    controller.abort();
    worker.terminate();
  }
}
