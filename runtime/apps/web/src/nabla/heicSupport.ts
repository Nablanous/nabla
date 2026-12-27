// Nabla: how the UI words HEIC/HEIF: upstream's text with a decoder, "not supported in this
// build" and a type list without HEIC and HEIF without one.
import { isHeicImageFile } from "../lib/imageCompression";
import { HEIC_DECODER_AVAILABLE } from "./heicDecoder";
import { HEIC_PREVIEW_UNSUPPORTED_MESSAGE } from "./heicShared";

export function attachableImageTypes(heicDecoder: boolean = HEIC_DECODER_AVAILABLE): string {
  return heicDecoder ? "GIF, HEIC, HEIF, JPEG, PNG, or WebP" : "GIF, JPEG, PNG, or WebP";
}

/** Whether `file` is a HEIC/HEIF image this build cannot read. */
export function isUnsupportedHeicFile(
  file: Pick<File, "name" | "type">,
  heicDecoder: boolean = HEIC_DECODER_AVAILABLE,
): boolean {
  return !heicDecoder && isHeicImageFile(file);
}

/** The composer's refusal of an image it cannot attach. */
export function unsupportedImageAttachmentMessage(
  file: Pick<File, "name" | "type">,
  heicDecoder: boolean = HEIC_DECODER_AVAILABLE,
): string {
  const types = attachableImageTypes(heicDecoder);
  return isUnsupportedHeicFile(file, heicDecoder)
    ? `'${file.name}' is a HEIC or HEIF image, which is not supported in this build. Attach ${types} images.`
    : `'${file.name}' is not a supported image type. Attach ${types} images.`;
}

/** The file preview's failure text. */
export function imagePreviewFailureMessage(
  file: { readonly name: string; readonly mimeType?: string | undefined },
  heicDecoder: boolean = HEIC_DECODER_AVAILABLE,
): string {
  return isUnsupportedHeicFile({ name: file.name, type: file.mimeType ?? "" }, heicDecoder)
    ? HEIC_PREVIEW_UNSUPPORTED_MESSAGE
    : "Unable to load image.";
}

/** The alt text of a HEIC/HEIF thumbnail this build cannot decode; undefined otherwise. */
export function unsupportedHeicImageLabel(
  file: { readonly name: string; readonly mimeType?: string | undefined },
  heicDecoder: boolean = HEIC_DECODER_AVAILABLE,
): string | undefined {
  return isUnsupportedHeicFile({ name: file.name, type: file.mimeType ?? "" }, heicDecoder)
    ? HEIC_PREVIEW_UNSUPPORTED_MESSAGE
    : undefined;
}
