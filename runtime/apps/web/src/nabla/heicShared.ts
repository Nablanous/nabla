// Nabla: what both decoder slots and their wording share. It imports nothing, so the preview
// worker can import it, and it does not use heic-to's types.
export type HeicBitmapDecoder = (blob: Blob) => Promise<ImageBitmap>;
export type HeicPngDecoder = (blob: Blob) => Promise<Blob>;

export const HEIC_PREVIEW_UNSUPPORTED_MESSAGE =
  "HEIC and HEIF previews are not supported in this build.";
