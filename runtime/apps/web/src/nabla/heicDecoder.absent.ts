// Nabla: the HEIC decoder slot of a build without heic-to (the public tree): there is no decoder.
import type { HeicBitmapDecoder, HeicPngDecoder } from "./heicShared";

export const HEIC_DECODER_AVAILABLE: boolean = false;
export const decodeHeicToBitmap: HeicBitmapDecoder | null = null;
export const decodeHeicToPng: HeicPngDecoder | null = null;
