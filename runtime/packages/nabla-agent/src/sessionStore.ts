import * as SecureRandom from "effect/crypto/SecureRandom";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as FileSystem from "effect/FileSystem";
import * as Path from "effect/Path";
import type * as PlatformError from "effect/PlatformError";
import * as Schedule from "effect/Schedule";
import * as Schema from "effect/Schema";

import type { ChatMessage } from "./model/ModelChannel.ts";

/** A policy entry names a server and a tool apart; there is no string form to split. */
const ToolRefSchema = Schema.Struct({ server: Schema.String, tool: Schema.String });

/** `_meta.nabla` of `session/new` and `session/resume`, and what a saved session keeps of it. */
export const SessionMeta = Schema.Struct({
  instructions: Schema.optionalKey(Schema.String),
  models: Schema.optionalKey(Schema.Array(Schema.String)),
  contextSize: Schema.optionalKey(Schema.Number),
  maxOutputTokens: Schema.optionalKey(Schema.Number),
  maxToolResultChars: Schema.optionalKey(Schema.Number),
  toolPolicy: Schema.optionalKey(
    Schema.Struct({
      allow: Schema.optionalKey(Schema.Array(ToolRefSchema)),
      deny: Schema.optionalKey(Schema.Array(ToolRefSchema)),
      /** Ask for every call, whatever "Always allow" says. Off unless set. */
      approveEveryCall: Schema.optionalKey(Schema.Boolean),
      /** `false` asks the model for one call per reply. On unless set. */
      parallelToolCalls: Schema.optionalKey(Schema.Boolean),
    }),
  ),
});
export type SessionMeta = typeof SessionMeta.Type;

/** Format 2. "Always allow" answers are never saved: the next connection may start another executable. */
const SavedSession = Schema.Struct({
  version: Schema.Literal(2),
  sessionId: Schema.String,
  cwd: Schema.String,
  model: Schema.optionalKey(Schema.String),
  meta: SessionMeta,
  history: Schema.Array(Schema.Unknown),
});
export type SavedSession = typeof SavedSession.Type;

/** Format 1 wrote tool policies in shapes no longer read, so only its history and model are. */
const LegacySession = Schema.Struct({
  version: Schema.Literal(1),
  sessionId: Schema.String,
  model: Schema.optionalKey(Schema.String),
  history: Schema.Array(Schema.Unknown),
});

const decodeStored = Schema.decodeUnknownEffect(
  Schema.fromJsonString(Schema.Union([SavedSession, LegacySession])),
);
const encodeSaved = Schema.encodeEffect(Schema.fromJsonString(SavedSession));

export interface LoadedSession {
  /** Undefined for a format 1 file: its settings were not read. */
  readonly meta: SessionMeta | undefined;
  readonly model: string | undefined;
  readonly history: ReadonlyArray<ChatMessage>;
}

export class SessionNotSaved extends Schema.TaggedError<SessionNotSaved>()("SessionNotSaved", {
  sessionId: Schema.String,
}) {}

export class SaveFailed extends Schema.TaggedError<SaveFailed>()("SaveFailed", {
  sessionId: Schema.String,
  cause: Schema.optionalKey(Schema.Defect()),
}) {}

/** The session's newest snapshot never reached the disk, so its file, if any, is an older one. */
export class SessionSaveLost extends Schema.TaggedError<SessionSaveLost>()("SessionSaveLost", {
  sessionId: Schema.String,
}) {}

export interface SessionStore {
  /**
   * Queues `record` as its session's newest snapshot and waits until it, or a newer one queued
   * meanwhile, is on disk. Interrupting the wait (a deadline) leaves the write running.
   */
  readonly save: (record: SavedSession) => Effect.Effect<void, SaveFailed>;
  /**
   * The session as last saved in this process, or else as its file has it. A snapshot still
   * queued or being written is newer than the file and is the one returned. When the newest
   * snapshot's write failed, the file is behind the session and reading it would silently go
   * back in time: that fails with `SessionSaveLost` until a later save of the session lands.
   */
  readonly load: (
    sessionId: string,
  ) => Effect.Effect<LoadedSession, SessionNotSaved | SessionSaveLost>;
  /**
   * Gives up a session whose id the host was never told. A snapshot still waiting is not
   * written, and a write already under way leaves no file: it removes what it wrote.
   */
  readonly discard: (sessionId: string) => Effect.Effect<void>;
}

/** A rename Windows refused because the target was held open (EPERM, EACCES, EBUSY). */
const isRenameBlocked = (error: PlatformError.PlatformError) =>
  error.reason._tag === "PermissionDenied" || error.reason._tag === "Busy";
/** Up to four more tries, 50 to 400 ms apart. */
const RENAME_BACKOFF = Schedule.exponential("50 millis");

interface Writer {
  /** The newest snapshot not yet written, and everyone waiting for it or an older one. */
  next:
    | {
        readonly record: SavedSession;
        /** One set for the writer's whole queue: a newer snapshot takes it over as it is. */
        readonly waiting: Set<Deferred.Deferred<void, SaveFailed>>;
      }
    | undefined;
  /** The newest snapshot this writer was given: the one waiting, or else the one being written. */
  newest: SavedSession;
}

const loaded = (stored: {
  readonly meta?: SessionMeta;
  readonly model?: string | undefined;
  readonly history: ReadonlyArray<unknown>;
}): LoadedSession => ({
  meta: stored.meta,
  model: stored.model,
  history: stored.history as ReadonlyArray<ChatMessage>,
});

/**
 * Sessions in `<stateDir>/<sessionId>.json`. Each session id has one writer at a time, which
 * writes snapshots one after another and always the newest queued: an older write can neither
 * overlap a newer one nor land after it, however long the disk takes.
 */
export const makeSessionStore = Effect.fn("NablaAgent.makeSessionStore")(function* (
  stateDir: string,
) {
  const fileSystem = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const scope = yield* Effect.scope;
  const writers = new Map<string, Writer>();
  /** Sessions whose last write failed: their file is older than what the session held. */
  const behind = new Set<string>();
  /** Sessions given up while a write of theirs was under way. */
  const discarded = new Set<string>();
  const fileOf = (sessionId: string) => path.join(stateDir, `${sessionId}.json`);

  /**
   * Through a temporary file of its own; a rename Windows refuses is tried again. A session
   * discarded while its write is out is checked on both sides of the rename, so no file stays.
   */
  const write = (record: SavedSession) => {
    const file = fileOf(record.sessionId);
    const temporary = `${file}.${SecureRandom.uuidV4Unsafe()}.tmp`;
    const removeIfDiscarded = (written: string) =>
      Effect.suspend(() =>
        discarded.has(record.sessionId)
          ? fileSystem.remove(written).pipe(Effect.ignore, Effect.as(true))
          : Effect.succeed(false),
      );
    return fileSystem.makeDirectory(stateDir, { recursive: true }).pipe(
      Effect.andThen(encodeSaved(record)),
      Effect.flatMap((text) => fileSystem.writeFileString(temporary, text)),
      Effect.andThen(removeIfDiscarded(temporary)),
      Effect.flatMap((removed) =>
        removed
          ? Effect.void
          : fileSystem
              .rename(temporary, file)
              .pipe(
                Effect.retry({ while: isRenameBlocked, times: 4, schedule: RENAME_BACKOFF }),
                Effect.andThen(removeIfDiscarded(file)),
              ),
      ),
      Effect.tapError(() => fileSystem.remove(temporary).pipe(Effect.ignore)),
      Effect.mapError((cause) => new SaveFailed({ sessionId: record.sessionId, cause })),
    );
  };

  /** Writes queued snapshots until none is left; the writer is forgotten with its last result. */
  const drain = (sessionId: string, writer: Writer): Effect.Effect<void> =>
    Effect.suspend(() => {
      const next = writer.next;
      if (next === undefined) return Effect.void;
      writer.next = undefined;
      return Effect.exit(write(next.record)).pipe(
        Effect.flatMap((exit) => {
          // Writes of a session run one after another, so the last one to end decides.
          if (Exit.isSuccess(exit)) behind.delete(sessionId);
          else behind.add(sessionId);
          // Forgotten in the step that records the result: a read never finds a writer whose
          // newest snapshot has already failed, nor misses one that is still to be written.
          if (writer.next === undefined) {
            writers.delete(sessionId);
            discarded.delete(sessionId);
          }
          return Effect.forEach(next.waiting, (waiter) => Deferred.done(waiter, exit), {
            discard: true,
          });
        }),
        Effect.andThen(drain(sessionId, writer)),
      );
    });

  const save: SessionStore["save"] = (record) =>
    Deferred.make<void, SaveFailed>().pipe(
      Effect.flatMap((done) => {
        let waiting: Set<Deferred.Deferred<void, SaveFailed>> | undefined;
        return Effect.suspend(() => {
          const writer = writers.get(record.sessionId);
          if (writer !== undefined) {
            // A snapshot still waiting is replaced: its waiters are served by this newer one.
            waiting = writer.next?.waiting ?? new Set();
            waiting.add(done);
            writer.next = { record, waiting };
            writer.newest = record;
            return Effect.void;
          }
          waiting = new Set([done]);
          const started: Writer = { next: { record, waiting }, newest: record };
          writers.set(record.sessionId, started);
          // The store's scope owns the writer, so no caller's deadline or cancel can cut a write.
          return drain(record.sessionId, started).pipe(Effect.forkIn(scope), Effect.asVoid);
        }).pipe(
          Effect.andThen(Deferred.await(done)),
          // A caller that stopped waiting (a deadline) is forgotten: on a disk that never
          // answers, the waiters of every later turn would otherwise pile up behind the write.
          Effect.onInterrupt(() => Effect.sync(() => void waiting?.delete(done))),
        );
      }),
    );

  const discard: SessionStore["discard"] = (sessionId) =>
    Effect.suspend(() => {
      const writer = writers.get(sessionId);
      // Nothing of the session is out: whatever it saved is on disk or failed already.
      if (writer === undefined) return Effect.void;
      discarded.add(sessionId);
      const queued = writer.next;
      writer.next = undefined;
      return Effect.forEach(
        queued?.waiting ?? [],
        (waiter) => Deferred.fail(waiter, new SaveFailed({ sessionId })),
        { discard: true },
      );
    });

  const load: SessionStore["load"] = (sessionId) =>
    Effect.suspend((): Effect.Effect<LoadedSession, SessionNotSaved | SessionSaveLost> => {
      // A writer stays in the map for as long as it has anything to write, also past the
      // session's close: what it holds is newer than the file.
      const writer = writers.get(sessionId);
      if (writer !== undefined) return Effect.succeed(loaded(writer.newest));
      if (behind.has(sessionId)) return Effect.fail(new SessionSaveLost({ sessionId }));
      return fileSystem.readFileString(fileOf(sessionId)).pipe(
        Effect.flatMap(decodeStored),
        // The path came from the requested id; the file must name that same session.
        Effect.filterOrFail((stored) => stored.sessionId === sessionId),
        Effect.map((stored) =>
          loaded(stored.version === 2 ? stored : { model: stored.model, history: stored.history }),
        ),
        Effect.mapError(() => new SessionNotSaved({ sessionId })),
      );
    });

  return { save, load, discard } satisfies SessionStore;
});
