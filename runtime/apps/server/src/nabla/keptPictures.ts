import type { ThreadId } from "@nabla-engine/contracts";
import type { ProviderAdapterV2Event } from "@nabla-engine/provider-core/server/ProviderAdapter";
import { isWindowsRenameLock } from "@nabla-engine/shared/atomicWrite";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import { markdownDestinationHostPath } from "@nabla-engine/shared/markdownLinks";
import { chatMarkdownImageSources } from "@nabla-engine/shared/markdownPipeline";
import { isWorkspaceImagePreviewPath } from "@nabla-engine/shared/mediaPreview";
import {
  isAbsolutePath,
  isNetworkPath,
  normalizeProjectPathForComparison,
} from "@nabla-engine/shared/path";
import * as Clock from "effect/Clock";
import * as Context from "effect/Context";
import * as Digest from "effect/crypto/Digest";
import * as Effect from "effect/Effect";
import * as Hex from "effect/encoding/Hex";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Path from "effect/Path";
import * as PlatformError from "effect/PlatformError";
import * as Result from "effect/Result";
import * as Semaphore from "effect/Semaphore";

import { openMediaFile, type OpenMediaFile } from "../assets/MediaFile.ts";
import { makeIsServerInternalPath } from "../auth/serverInternalPaths.ts";
import * as ServerConfig from "../config.ts";
import { isWithinRoot } from "../workspace/KnownWorkspaces.ts";

export const KEPT_PICTURES_DIR = "kept-pictures";
export const KEPT_PICTURE_MAX_FILE_BYTES = 10 * 1024 * 1024;
export const KEPT_PICTURES_MAX_TOTAL_BYTES = 300 * 1024 * 1024;
export const KEPT_PICTURES_MAX_MARKDOWN_IMAGES = 20;

const MAX_CONCURRENT_COPIES = 2;
const COPY_CHUNK_BYTES = 64 * 1024;
const THREAD_SEGMENT_MAX_PREFIX = 48;
const THREAD_SEGMENT_HASH_HEX = 16;
const RENAME_LOCK_RETRIES = 5;
const RENAME_LOCK_RETRY_DELAY = "50 millis";

export interface KeptPictureRef {
  readonly threadId: string;
  readonly path: string;
}

export interface KeptPicturesShape {
  readonly keep: (input: KeptPictureRef) => Effect.Effect<void>;
  readonly find: (input: KeptPictureRef) => Effect.Effect<string | null>;
  readonly forget: (threadId: string) => Effect.Effect<void>;
}

export class KeptPictures extends Context.Reference<KeptPicturesShape>(
  "@nabla-engine/server/nabla/KeptPictures",
  {
    defaultValue: () => ({
      keep: () => Effect.void,
      find: () => Effect.succeed(null),
      forget: () => Effect.void,
    }),
  },
) {}

export interface KeptPicturesOptions {
  readonly maxFileBytes?: number;
  readonly maxTotalBytes?: number;
}

interface KeptEntry {
  readonly filePath: string;
  readonly threadSegment: string;
  readonly size: number;
  readonly updatedAtMs: number;
  readonly seq: number;
}

function safeThreadSegment(threadId: string, hashHex: string): string | null {
  const trimmed = threadId.trim();
  if (trimmed.length === 0) return null;
  const slug = trimmed
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, "-")
    .replace(/-+/g, "-")
    .replace(/^[-_]+|[-_]+$/g, "")
    .slice(0, THREAD_SEGMENT_MAX_PREFIX)
    .replace(/[-_]+$/g, "");
  const suffix = hashHex.slice(0, THREAD_SEGMENT_HASH_HEX);
  return slug.length > 0 ? `${slug}-${suffix}` : `t-${suffix}`;
}

function normalizePathKey(resolvedPath: string, platform: NodeJS.Platform): string {
  return platform === "win32" ? resolvedPath.toLowerCase() : resolvedPath;
}

function isNotFoundError(error: unknown): boolean {
  if (PlatformError.isPlatformError(error)) return error.reason._tag === "NotFound";
  if (typeof error === "object" && error !== null && "cause" in error) {
    const code = (error.cause as NodeJS.ErrnoException | undefined)?.code;
    return code === "ENOENT" || code === "ENOTDIR";
  }
  return false;
}

// Extract only a coarse tag so logs never include user file paths.
function safeErrorReason(error: unknown): string {
  if (PlatformError.isPlatformError(error)) return error.reason._tag;
  if (
    typeof error === "object" &&
    error !== null &&
    "_tag" in error &&
    typeof error._tag === "string"
  ) {
    return error._tag;
  }
  return "unexpected";
}

/**
 * Extracts distinct absolute or file:// image paths from chat Markdown, bounded per message.
 */
export function extractMarkdownPicturePaths(
  markdown: string,
  limit = KEPT_PICTURES_MAX_MARKDOWN_IMAGES,
): ReadonlyArray<string> {
  if (limit <= 0 || (!markdown.includes("![") && !/<img/i.test(markdown))) return [];
  const paths: Array<string> = [];
  const seen = new Set<string>();
  for (const source of chatMarkdownImageSources(markdown)) {
    const hostPath = markdownDestinationHostPath(source);
    if (
      hostPath === null ||
      hostPath.includes("\0") ||
      isNetworkPath(hostPath) ||
      !isAbsolutePath(hostPath) ||
      !isWorkspaceImagePreviewPath(hostPath)
    ) {
      continue;
    }
    const dedupeKey = normalizeProjectPathForComparison(hostPath);
    if (seen.has(dedupeKey)) continue;
    seen.add(dedupeKey);
    paths.push(hostPath);
    if (paths.length >= limit) break;
  }
  return paths;
}

/**
 * Returns the thread and picture paths to snapshot for a committed provider event, if any.
 */
export function keptPicturesForProviderEvent(
  event: ProviderAdapterV2Event,
): { readonly threadId: ThreadId; readonly paths: ReadonlyArray<string> } | null {
  if (event.type === "turn_item.updated") {
    const item = event.turnItem;
    if (
      item.type === "dynamic_tool" &&
      item.status === "completed" &&
      item.viewedImagePath !== undefined
    ) {
      return { threadId: item.threadId, paths: [item.viewedImagePath] };
    }
    return null;
  }
  if (event.type === "message.updated") {
    const message = event.message;
    if (message.role !== "assistant" || message.streaming) return null;
    const paths = extractMarkdownPicturePaths(message.text);
    return paths.length > 0 ? { threadId: message.threadId, paths } : null;
  }
  return null;
}

export const make = Effect.fn("KeptPictures.make")(function* (options?: KeptPicturesOptions) {
  const config = yield* ServerConfig.ServerConfig;
  const fileSystem = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const digest = yield* Digest.Digest;
  const platform = yield* HostProcess.Platform;
  const isServerInternalPath = yield* makeIsServerInternalPath;

  const maxFileBytes = options?.maxFileBytes ?? KEPT_PICTURE_MAX_FILE_BYTES;
  const maxTotalBytes = options?.maxTotalBytes ?? KEPT_PICTURES_MAX_TOTAL_BYTES;
  const keptDir = path.resolve(path.join(config.stateDir, KEPT_PICTURES_DIR));
  const attachmentsDir = path.resolve(config.attachmentsDir);

  const copySemaphore = yield* Semaphore.make(MAX_CONCURRENT_COPIES);
  const indexSemaphore = yield* Semaphore.make(1);

  let scanned = false;
  let totalBytes = 0;
  let seq = 0;
  let tempSeq = 0;
  const entries = new Map<string, KeptEntry>();

  const sha256Hex = (value: string) =>
    digest.digest(Digest.sha256, new TextEncoder().encode(value)).pipe(Effect.map(Hex.encode));

  const resolveDirOrLexical = (dir: string) =>
    fileSystem.realPath(dir).pipe(Effect.orElseSucceed(() => dir));

  const threadFolderSegment = Effect.fnUntraced(function* (threadId: string) {
    const trimmed = threadId.trim();
    if (trimmed.length === 0) return null;
    const hash = yield* sha256Hex(trimmed);
    return safeThreadSegment(trimmed, hash);
  });

  const destinationFor = Effect.fnUntraced(function* (input: KeptPictureRef) {
    if (
      input.path.length === 0 ||
      input.path.includes("\0") ||
      isNetworkPath(input.path) ||
      !path.isAbsolute(input.path)
    ) {
      return null;
    }
    const resolved = path.resolve(input.path);
    if (isNetworkPath(resolved)) return null;
    const ext = path.extname(resolved).toLowerCase();
    if (ext.length === 0 || !isWorkspaceImagePreviewPath(resolved)) return null;
    const segment = yield* threadFolderSegment(input.threadId);
    if (segment === null) return null;
    const threadDir = path.join(keptDir, segment);
    const pathHash = yield* sha256Hex(normalizePathKey(resolved, platform));
    const destPath = path.join(threadDir, `${pathHash}${ext}`);
    if (!isWithinRoot(path, destPath, keptDir)) return null;
    return { resolved, segment, threadDir, destPath };
  });

  const ensureScanned = Effect.fnUntraced(function* () {
    if (scanned) return;
    const threadDirs = yield* fileSystem.readDirectory(keptDir).pipe(
      Effect.catchIf(
        (error) => error.reason._tag === "NotFound",
        () => Effect.succeed([] as Array<string>),
      ),
    );
    scanned = true;
    for (const segment of threadDirs) {
      if (segment.startsWith(".")) continue;
      const threadDir = path.join(keptDir, segment);
      const files = yield* fileSystem
        .readDirectory(threadDir)
        .pipe(Effect.orElseSucceed(() => [] as Array<string>));
      for (const name of files) {
        if (name.startsWith(".")) continue;
        const filePath = path.join(threadDir, name);
        const stat = yield* fileSystem.stat(filePath).pipe(Effect.orElseSucceed(() => null));
        if (stat === null || stat.type !== "File") continue;
        const size = Number(stat.size);
        const updatedAtMs = Option.match(stat.mtime, {
          onNone: () => 0,
          onSome: (mtime) => mtime.getTime(),
        });
        seq += 1;
        entries.set(filePath, { filePath, threadSegment: segment, size, updatedAtMs, seq });
        totalBytes += size;
      }
    }
  });

  const renameAtomically = Effect.fnUntraced(function* (tempPath: string, destPath: string) {
    const first = yield* Effect.result(fileSystem.rename(tempPath, destPath));
    if (Result.isSuccess(first)) return;
    if (platform !== "win32" || !isWindowsRenameLock(first.failure)) {
      return yield* first.failure;
    }
    let lastError = first.failure;
    for (let retry = 0; retry < RENAME_LOCK_RETRIES; retry += 1) {
      yield* Effect.sleep(RENAME_LOCK_RETRY_DELAY);
      const attempt = yield* Effect.result(fileSystem.rename(tempPath, destPath));
      if (Result.isSuccess(attempt)) return;
      if (!isWindowsRenameLock(attempt.failure)) return yield* attempt.failure;
      lastError = attempt.failure;
    }
    return yield* lastError;
  });

  const copyOpenedToTemp = Effect.fnUntraced(function* (opened: OpenMediaFile, tempPath: string) {
    const out = yield* fileSystem.open(tempPath, { flag: "w" });
    const buffer = new Uint8Array(COPY_CHUNK_BYTES);
    let written = 0;
    while (true) {
      const bytesRead = yield* Effect.tryPromise({
        try: async () => (await opened.handle.read(buffer, 0, buffer.length, written)).bytesRead,
        catch: () => ({ _tag: "KeptPictureReadError" as const }),
      });
      if (bytesRead === 0) break;
      written += bytesRead;
      if (written > maxFileBytes) return null;
      yield* out.writeAll(buffer.subarray(0, bytesRead));
    }
    return written;
  });

  const evictIfOverLimit = Effect.fnUntraced(function* (justWrittenPath: string) {
    if (totalBytes <= maxTotalBytes) return;
    const ordered = [...entries.values()]
      .filter((entry) => entry.filePath !== justWrittenPath)
      .toSorted((left, right) => left.updatedAtMs - right.updatedAtMs || left.seq - right.seq);
    for (const entry of ordered) {
      if (totalBytes <= maxTotalBytes) break;
      yield* fileSystem
        .remove(entry.filePath, { force: true })
        .pipe(Effect.orElseSucceed(() => undefined));
      entries.delete(entry.filePath);
      totalBytes = Math.max(0, totalBytes - entry.size);
    }
  });

  const keepInner = Effect.fn("KeptPictures.keep")(function* (input: KeptPictureRef) {
    const target = yield* destinationFor(input);
    if (target === null) return;
    if (
      isWithinRoot(path, target.resolved, keptDir) ||
      isWithinRoot(path, target.resolved, attachmentsDir)
    ) {
      return;
    }

    yield* copySemaphore.withPermits(1)(
      Effect.gen(function* () {
        const canonical = yield* fileSystem
          .realPath(target.resolved)
          .pipe(Effect.catchIf(isNotFoundError, () => Effect.succeed(null)));
        if (canonical === null) return;
        if (isNetworkPath(canonical) || !isWorkspaceImagePreviewPath(canonical)) return;
        if (yield* isServerInternalPath(canonical)) return;

        const [realKeptDir, realAttachmentsDir] = yield* Effect.all(
          [resolveDirOrLexical(keptDir), resolveDirOrLexical(attachmentsDir)],
          { concurrency: "unbounded" },
        );
        if (
          isWithinRoot(path, canonical, realKeptDir) ||
          isWithinRoot(path, canonical, realAttachmentsDir)
        ) {
          return;
        }

        const info = yield* fileSystem
          .stat(canonical)
          .pipe(Effect.catchIf(isNotFoundError, () => Effect.succeed(null)));
        if (info === null || info.type !== "File" || Number(info.size) > maxFileBytes) return;

        yield* fileSystem.makeDirectory(target.threadDir, { recursive: true });
        tempSeq += 1;
        const tempPath = path.join(
          target.threadDir,
          `.tmp-${process.pid}-${tempSeq}-${yield* Clock.currentTimeMillis}`,
        );
        let renamed = false;

        yield* Effect.scoped(
          Effect.gen(function* () {
            yield* Effect.acquireRelease(Effect.void, () =>
              renamed
                ? Effect.void
                : fileSystem.remove(tempPath, { force: true }).pipe(Effect.ignore),
            );

            const writtenBytes = yield* Effect.scoped(
              Effect.gen(function* () {
                const opened = yield* openMediaFile(canonical).pipe(
                  Effect.catchIf(isNotFoundError, () => Effect.succeed(null)),
                );
                if (opened === null || opened.info.size > BigInt(maxFileBytes)) return null;
                return yield* copyOpenedToTemp(opened, tempPath);
              }),
            );
            if (writtenBytes === null) return;

            yield* indexSemaphore.withPermits(1)(
              Effect.gen(function* () {
                yield* ensureScanned();
                yield* renameAtomically(tempPath, target.destPath);
                renamed = true;
                const nowMs = yield* Clock.currentTimeMillis;
                const previous = entries.get(target.destPath);
                if (previous !== undefined) {
                  totalBytes = Math.max(0, totalBytes - previous.size);
                }
                seq += 1;
                entries.set(target.destPath, {
                  filePath: target.destPath,
                  threadSegment: target.segment,
                  size: writtenBytes,
                  updatedAtMs: nowMs,
                  seq,
                });
                totalBytes += writtenBytes;
                yield* evictIfOverLimit(target.destPath);
              }),
            );
          }),
        );
      }),
    );
  });

  const keep: KeptPicturesShape["keep"] = (input) =>
    keepInner(input).pipe(
      Effect.catch((error) =>
        Effect.logWarning("Failed to keep chat picture.", {
          reason: safeErrorReason(error),
        }),
      ),
      Effect.catchDefect((defect) =>
        Effect.logWarning("Failed to keep chat picture.", {
          reason: safeErrorReason(defect),
        }),
      ),
    );

  const find: KeptPicturesShape["find"] = Effect.fn("KeptPictures.find")(function* (input) {
    const target = yield* destinationFor(input);
    if (target === null) return null;
    const info = yield* fileSystem.stat(target.destPath).pipe(Effect.orElseSucceed(() => null));
    return info !== null && info.type === "File" ? target.destPath : null;
  });

  const forgetInner = Effect.fn("KeptPictures.forget")(function* (threadId: string) {
    const segment = yield* threadFolderSegment(threadId);
    if (segment === null) return;
    const threadDir = path.join(keptDir, segment);
    if (!isWithinRoot(path, threadDir, keptDir)) return;
    yield* indexSemaphore.withPermits(1)(
      Effect.gen(function* () {
        yield* fileSystem.remove(threadDir, { recursive: true, force: true });
        for (const [key, entry] of entries) {
          if (entry.threadSegment !== segment) continue;
          entries.delete(key);
          totalBytes = Math.max(0, totalBytes - entry.size);
        }
      }),
    );
  });

  const forget: KeptPicturesShape["forget"] = (threadId) =>
    forgetInner(threadId).pipe(
      Effect.catch((error) =>
        Effect.logWarning("Failed to forget kept chat pictures.", {
          reason: safeErrorReason(error),
        }),
      ),
      Effect.catchDefect((defect) =>
        Effect.logWarning("Failed to forget kept chat pictures.", {
          reason: safeErrorReason(defect),
        }),
      ),
    );

  return { keep, find, forget } satisfies KeptPicturesShape;
});

export const layer = Layer.effect(KeptPictures, make());
