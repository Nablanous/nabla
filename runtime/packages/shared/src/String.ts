/** Replace complete, non-nesting spans from left to right. Keep an unfinished span verbatim. */
export function replaceDelimitedText(
  text: string,
  open: string,
  close: string,
  replacement = "",
): string {
  if (!open || !close) return text;
  let offset = 0;
  const parts: string[] = [];
  for (;;) {
    const start = text.indexOf(open, offset);
    if (start === -1) break;
    const end = text.indexOf(close, start + open.length);
    if (end === -1) break;
    parts.push(text.slice(offset, start), replacement);
    offset = end + close.length;
  }
  if (offset === 0) return text;
  parts.push(text.slice(offset));
  return parts.join("");
}

export function truncate(text: string, maxLength = 50): string {
  const trimmed = text.trim();
  const characters = Array.from(trimmed);
  if (characters.length <= maxLength) {
    return trimmed;
  }

  return `${characters.slice(0, maxLength).join("")}...`;
}
