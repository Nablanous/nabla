// The runtime proxy rejects these characters even when percent-encoded.
export function assetUrlName(fileName: string): string {
  if (fileName === "." || fileName === "..") return "_";
  return fileName.toWellFormed().replace(/[#%;?\\/\x00-\x1f\x7f]/gu, "_");
}
