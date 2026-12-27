import { ThreadId } from "@nabla-engine/contracts";
import { writeFileStringAtomically } from "@nabla-engine/shared/atomicWrite";
import * as Context from "effect/Context";
import * as Digest from "effect/crypto/Digest";
import * as Effect from "effect/Effect";
import * as Hex from "effect/encoding/Hex";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Path from "effect/Path";
import * as Ref from "effect/Ref";
import * as Schema from "effect/Schema";

import * as ServerConfig from "../config.ts";

/** Under the engine state folder, one record per thread an agent launched with an MCP tool. */
export const LAUNCH_DIRECTORY = "nabla-thread-launches";

const ThreadLaunchRecord = Schema.Struct({
  version: Schema.Literal(1),
  threadId: Schema.String,
  launchedByThreadId: Schema.String,
});
const ThreadLaunchJson = Schema.fromJsonString(ThreadLaunchRecord);
const encodeRecord = Schema.encodeEffect(ThreadLaunchJson);
const decodeRecord = Schema.decodeUnknownEffect(ThreadLaunchJson);

export class NablaThreadLaunchRecordError extends Schema.TaggedError<NablaThreadLaunchRecordError>()(
  "NablaThreadLaunchRecordError",
  {
    threadId: Schema.String,
    cause: Schema.Defect(),
  },
) {
  override get message() {
    return `The engine could not record which thread launched thread ${this.threadId}.`;
  }
}

/** What the record says of a thread: the thread that launched it, none, or that it cannot tell. */
export type NablaThreadLaunch =
  | { readonly _tag: "launched"; readonly launchedByThreadId: ThreadId }
  | { readonly _tag: "none" }
  | { readonly _tag: "unreadable" };

/**
 * The thread whose agent opened a thread with `engine_thread_launch` or `create_threads` (interface
 * 4.3 `lineage`). The orchestrator makes such a thread a root of its own (`parentThreadId` null),
 * so the engine records the launching thread in its state folder before the thread exists. A
 * record is written once, never removed, and outlives a restart; the engine adds no table for it.
 */
export class NablaThreadLaunches extends Context.Service<
  NablaThreadLaunches,
  {
    readonly record: (
      threadId: ThreadId,
      launchedByThreadId: ThreadId,
    ) => Effect.Effect<void, NablaThreadLaunchRecordError>;
    readonly lookup: (threadId: ThreadId) => Effect.Effect<NablaThreadLaunch>;
  }
>()("@nabla-engine/server/nabla/NablaThreadLaunches") {}

const make = Effect.gen(function* () {
  const { stateDir } = yield* ServerConfig.ServerConfig;
  const fileSystem = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const digest = yield* Digest.Digest;
  const directory = path.join(stateDir, LAUNCH_DIRECTORY);
  // Engine ids hold `:` and `%`, so a file is named by the id's digest.
  const recordPath = (threadId: ThreadId) =>
    digest
      .digest(Digest.sha256, new TextEncoder().encode(threadId))
      .pipe(Effect.map((bytes) => path.join(directory, `${Hex.encode(bytes)}.json`)));
  // Only records are remembered: a thread found without one may get one from the next launch.
  const known = yield* Ref.make<ReadonlyMap<ThreadId, ThreadId>>(new Map());
  const remember = (threadId: ThreadId, launchedBy: ThreadId) =>
    Ref.update(known, (records) => new Map([...records, [threadId, launchedBy]]));

  const read = Effect.fn("NablaThreadLaunches.read")(function* (filePath: string) {
    const contents = yield* fileSystem.readFileString(filePath).pipe(Effect.option);
    if (Option.isNone(contents)) {
      return (yield* fileSystem.exists(filePath).pipe(Effect.orElseSucceed(() => true)))
        ? ({ _tag: "unreadable" } as const)
        : ({ _tag: "none" } as const);
    }
    return yield* decodeRecord(contents.value).pipe(
      Effect.map((record) => ({ _tag: "found", record }) as const),
      Effect.orElseSucceed(() => ({ _tag: "unreadable" }) as const),
    );
  });

  return NablaThreadLaunches.of({
    record: Effect.fn("NablaThreadLaunches.record")(function* (threadId, launchedByThreadId) {
      if ((yield* Ref.get(known)).has(threadId)) return;
      const filePath = yield* recordPath(threadId);
      // A retry of the same launch finds its record; the first one stands.
      const existing = yield* read(filePath);
      if (existing._tag === "found" && existing.record.threadId === threadId) {
        yield* remember(threadId, ThreadId.make(existing.record.launchedByThreadId));
        return;
      }
      yield* encodeRecord({ version: 1, threadId, launchedByThreadId }).pipe(
        Effect.flatMap((contents) => writeFileStringAtomically({ filePath, contents })),
        Effect.provideService(FileSystem.FileSystem, fileSystem),
        Effect.provideService(Path.Path, path),
        Effect.mapError((cause) => new NablaThreadLaunchRecordError({ threadId, cause })),
      );
      yield* remember(threadId, launchedByThreadId);
    }),
    lookup: Effect.fn("NablaThreadLaunches.lookup")(function* (threadId) {
      const cached = (yield* Ref.get(known)).get(threadId);
      if (cached !== undefined) return { _tag: "launched", launchedByThreadId: cached } as const;
      const found = yield* read(yield* recordPath(threadId));
      if (found._tag !== "found") return found;
      if (found.record.threadId !== threadId) return { _tag: "unreadable" } as const;
      const launchedBy = ThreadId.make(found.record.launchedByThreadId);
      yield* remember(threadId, launchedBy);
      return { _tag: "launched", launchedByThreadId: launchedBy } as const;
    }),
  });
});

export const layer = Layer.effect(NablaThreadLaunches, make);
