import type { ThreadId } from "@nabla-engine/contracts";
import { writeFileStringAtomically } from "@nabla-engine/shared/atomicWrite";
import * as Context from "effect/Context";
import * as Digest from "effect/crypto/Digest";
import * as Effect from "effect/Effect";
import * as Hex from "effect/encoding/Hex";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import * as Ref from "effect/Ref";
import * as Schema from "effect/Schema";

import * as ServerConfig from "../config.ts";

/** Under the engine state folder, one marker file per thread. */
export const MARKER_DIRECTORY = "nabla-task-threads";

/**
 * A delegated task's MCP grant: `nabla` without `orchestration`, which every other credential
 * holds. Such a session lists and pre-approves only the nabla_* tools.
 */
export const holdsOnlyNabla = (capabilities: ReadonlySet<string> | undefined) =>
  capabilities !== undefined && capabilities.has("nabla") && !capabilities.has("orchestration");

const ThreadMarker = Schema.Struct({
  version: Schema.Literal(1),
  threadId: Schema.String,
});
const encodeMarker = Schema.encodeEffect(Schema.fromJsonString(ThreadMarker));

export class NablaTaskThreadMarkError extends Schema.TaggedError<NablaTaskThreadMarkError>()(
  "NablaTaskThreadMarkError",
  {
    threadId: Schema.String,
    cause: Schema.Defect(),
  },
) {
  override get message() {
    return `The engine could not record thread ${this.threadId} as a task Nabla delegated.`;
  }
}

/**
 * Threads that carry a task a connection delegated (interface 6a): their sessions hold only the
 * `nabla` MCP capability, and other agents' MCP calls cannot put words into them. A mark is a file
 * in the state folder, written before the thread or message exists, and is never removed. Without
 * this service, as on a server without Nabla, no thread is a task's.
 */
export class NablaTaskThreads extends Context.Service<
  NablaTaskThreads,
  {
    readonly mark: (threadId: ThreadId) => Effect.Effect<void, NablaTaskThreadMarkError>;
    /** True for a marked thread, and when its mark cannot be read: an error never widens access. */
    readonly isTaskThread: (threadId: ThreadId) => Effect.Effect<boolean>;
  }
>()("@nabla-engine/server/nabla/NablaTaskThreads") {}

/**
 * Marks on threads that outlive a restart: one file per thread in `directoryName` under the engine
 * state folder, never removed. A mark that cannot be read counts, so an error never widens access.
 */
export const makeThreadMarks = Effect.fn("nabla.makeThreadMarks")(function* (
  directoryName: string,
) {
  const { stateDir } = yield* ServerConfig.ServerConfig;
  const fileSystem = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const digest = yield* Digest.Digest;
  const directory = path.join(stateDir, directoryName);
  // Engine ids hold `:` and `%`, so a file is named by the id's digest.
  const markerPath = (threadId: ThreadId) =>
    digest
      .digest(Digest.sha256, new TextEncoder().encode(threadId))
      .pipe(Effect.map((bytes) => path.join(directory, `${Hex.encode(bytes)}.json`)));
  // Only marks are remembered: a thread found unmarked may be marked later.
  const known = yield* Ref.make<ReadonlySet<ThreadId>>(new Set());
  const remember = (threadId: ThreadId) =>
    Ref.update(known, (threads) => new Set([...threads, threadId]));

  return {
    mark: Effect.fn("ThreadMarks.mark")(function* (threadId: ThreadId) {
      if ((yield* Ref.get(known)).has(threadId)) return;
      const filePath = yield* markerPath(threadId);
      yield* encodeMarker({ version: 1, threadId }).pipe(
        Effect.flatMap((contents) => writeFileStringAtomically({ filePath, contents })),
        Effect.provideService(FileSystem.FileSystem, fileSystem),
        Effect.provideService(Path.Path, path),
      );
      yield* remember(threadId);
    }),
    isMarked: Effect.fn("ThreadMarks.isMarked")(function* (threadId: ThreadId) {
      if ((yield* Ref.get(known)).has(threadId)) return true;
      return yield* fileSystem.exists(yield* markerPath(threadId)).pipe(
        Effect.tap((marked) => (marked ? remember(threadId) : Effect.void)),
        Effect.catch((error) =>
          Effect.logWarning("Could not read whether a thread is marked", {
            directory: directoryName,
            threadId,
            error: error.message,
          }).pipe(Effect.as(true)),
        ),
      );
    }),
  } as const;
});

export const make = Effect.gen(function* () {
  const marks = yield* makeThreadMarks(MARKER_DIRECTORY);
  return NablaTaskThreads.of({
    mark: Effect.fn("NablaTaskThreads.mark")((threadId) =>
      marks
        .mark(threadId)
        .pipe(Effect.mapError((cause) => new NablaTaskThreadMarkError({ threadId, cause }))),
    ),
    isTaskThread: marks.isMarked,
  });
});

export const layer = Layer.effect(NablaTaskThreads, make);
