import { splitFilePathPosition } from "@nabla-engine/shared/fileLinks";
import {
  audioMimeTypeFromExtension,
  mediaMimeTypeFromExtension,
} from "@nabla-engine/shared/mediaPreview";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";

const DOCUMENT_EXTENSIONS: ReadonlySet<string> = new Set([
  ".txt",
  ".md",
  ".markdown",
  ".log",
  ".csv",
  ".tsv",
  ".json",
  ".jsonl",
  ".yaml",
  ".yml",
  ".toml",
  ".html",
  ".htm",
  ".pdf",
  ".epub",
  ".docx",
  ".xlsx",
  ".pptx",
  ".odt",
  ".ods",
  ".odp",
]);

/**
 * Whether the system's own "open" (`Invoke-Item`, `open`, `xdg-open`) only shows a file of this
 * name. The list says what may open, not what may not: which files start something depends on what
 * is installed (`.py`, `.sh`, `.jar`, `.jsx`). Office files that can hold macros are left out.
 */
export function opensAsDocument(path: string): boolean {
  const extension = /[^\\/.](\.[a-z0-9]+)$/i.exec(path)?.[1]?.toLowerCase();
  return (
    extension !== undefined &&
    (DOCUMENT_EXTENSIONS.has(extension) ||
      mediaMimeTypeFromExtension(extension) !== null ||
      audioMimeTypeFromExtension(extension) !== null)
  );
}

/**
 * The file that a link such as `src/app.ts:12:4` names. An editor goes to the line, but a file manager
 * looks for a file with that whole name and opens nothing. A file that really has the name keeps it:
 * `build:2026` is a legal name on macOS and Linux.
 */
export const withoutPosition = Effect.fnUntraced(function* (path: string) {
  const file = splitFilePathPosition(path).path;
  if (file === path) return path;
  const fileSystem = yield* FileSystem.FileSystem;
  const exists = yield* fileSystem.exists(path).pipe(Effect.orElseSucceed(() => false));
  return exists ? path : file;
});

/**
 * How the file manager opens a path without starting it. "Open" runs a script or a program, and a
 * person opens a path in a chat, a diff or a terminal to look at a file that a cloned repository or
 * an agent may have written. So a document opens in its app, a folder in a window, and any other
 * file is selected in its folder, where the person can decide to start it.
 */
export const openingOf = Effect.fnUntraced(function* (path: string) {
  const fileSystem = yield* FileSystem.FileSystem;
  // The system follows a link, so what it leads to has to be a document too.
  const real = yield* fileSystem.realPath(path).pipe(Effect.orElseSucceed(() => ""));
  if (opensAsDocument(path) && opensAsDocument(real)) return "document" as const;
  const isFile = yield* fileSystem.stat(path).pipe(
    Effect.map((info) => info.type !== "Directory"),
    Effect.orElseSucceed(() => false),
  );
  return isFile ? ("selected" as const) : ("folder" as const);
});
