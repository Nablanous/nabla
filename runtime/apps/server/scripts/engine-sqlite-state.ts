#!/usr/bin/env node

import * as NodeRuntime from "@effect/platform-node/NodeRuntime";
import * as NodeServices from "@effect/platform-node/NodeServices";
import * as NodeOS from "node:os";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import {
  LIVE_INSTALL_HOME_DIR_NAME,
  NABLA_DEFAULT_HOME_DIR_NAME,
} from "@nabla-engine/shared/nablaIdentity";
import { fromJsonStringPretty } from "@nabla-engine/shared/schemaJson";
import * as Console from "effect/Console";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Option from "effect/Option";
import * as Path from "effect/Path";
import * as Schema from "effect/Schema";
import * as SqlClient from "effect/sql/SqlClient";
import { Argument, Command, Flag } from "effect/cli";

import * as NodeSqliteClient from "@nabla-engine/shared/nodeSqliteClient";

export const SqliteStateOperation = Schema.Literals(["query", "exec"]);
export type SqliteStateOperation = typeof SqliteStateOperation.Type;

export class SqliteStateMultipleSqlSourcesError extends Schema.TaggedError<SqliteStateMultipleSqlSourcesError>()(
  "SqliteStateMultipleSqlSourcesError",
  {},
) {
  override get message(): string {
    return "Provide only one of --sql or --file.";
  }
}

export class SqliteStateMissingSqlSourceError extends Schema.TaggedError<SqliteStateMissingSqlSourceError>()(
  "SqliteStateMissingSqlSourceError",
  {},
) {
  override get message(): string {
    return "Provide one of --sql or --file.";
  }
}

export class SqliteStateEmptySqlError extends Schema.TaggedError<SqliteStateEmptySqlError>()(
  "SqliteStateEmptySqlError",
  {},
) {
  override get message(): string {
    return "SQL input is empty.";
  }
}

export class SqliteStateDatabaseMissingError extends Schema.TaggedError<SqliteStateDatabaseMissingError>()(
  "SqliteStateDatabaseMissingError",
  {
    databasePath: Schema.String,
  },
) {
  override get message(): string {
    return `Database does not exist at '${this.databasePath}'. Start Nabla once to run migrations.`;
  }
}

export class SqliteStateSharedHomeMutationError extends Schema.TaggedError<SqliteStateSharedHomeMutationError>()(
  "SqliteStateSharedHomeMutationError",
  {},
) {
  override get message(): string {
    return `Refusing to mutate the shared ~/${LIVE_INSTALL_HOME_DIR_NAME} or ~/${NABLA_DEFAULT_HOME_DIR_NAME} database. Use an isolated --base-dir.`;
  }
}

export class SqliteStateSqlFileError extends Schema.TaggedError<SqliteStateSqlFileError>()(
  "SqliteStateSqlFileError",
  {
    filePath: Schema.String,
    cause: Schema.Defect(),
  },
) {
  override get message(): string {
    return `Failed to read SQL from '${this.filePath}'.`;
  }
}

export class SqliteStateDatabaseError extends Schema.TaggedError<SqliteStateDatabaseError>()(
  "SqliteStateDatabaseError",
  {
    operation: SqliteStateOperation,
    databasePath: Schema.String,
    cause: Schema.Defect(),
  },
) {
  override get message(): string {
    return `Failed to ${this.operation} SQLite database at '${this.databasePath}'.`;
  }
}

const SqliteStateValue = Schema.Union([
  Schema.Null,
  Schema.String,
  Schema.Number,
  Schema.Array(Schema.Number),
]);
const SqliteStateRow = Schema.Record(Schema.String, SqliteStateValue);
const SqliteStateQueryResult = Schema.Struct({
  operation: Schema.Literal("query"),
  database: Schema.String,
  rows: Schema.Array(SqliteStateRow),
});
const SqliteStateExecResult = Schema.Struct({
  operation: Schema.Literal("exec"),
  database: Schema.String,
  backup: Schema.String,
});
const SqliteStateResult = Schema.Union([SqliteStateQueryResult, SqliteStateExecResult]);
const encodeSqliteStateResult = Schema.encodeEffect(fromJsonStringPretty(SqliteStateResult));

export type SqliteStateResult = typeof SqliteStateResult.Type;

type RawSqliteValue = null | string | number | bigint | Uint8Array;
type RawSqliteRow = Readonly<Record<string, RawSqliteValue>>;

export interface RunSqliteStateInput {
  readonly operation: SqliteStateOperation;
  readonly baseDir: string;
  readonly sql?: string | undefined;
  readonly file?: string | undefined;
}

export interface RunSqliteStateOptions {
  readonly sharedHome?: string | undefined;
}

const resolveSqlSource = Effect.fn("resolveSqliteStateSqlSource")(function* (
  sql: string | undefined,
  file: string | undefined,
) {
  if (sql !== undefined && file !== undefined) {
    return yield* new SqliteStateMultipleSqlSourcesError();
  }
  if (sql === undefined && file === undefined) {
    return yield* new SqliteStateMissingSqlSourceError();
  }

  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  let source: string;
  if (sql !== undefined) {
    source = sql;
  } else {
    const filePath = path.resolve(file as string);
    source = yield* fs
      .readFileString(filePath)
      .pipe(Effect.mapError((cause) => new SqliteStateSqlFileError({ filePath, cause })));
  }

  const trimmed = source.trim();
  if (trimmed.length === 0) {
    return yield* new SqliteStateEmptySqlError();
  }
  return trimmed;
});

function normalizeSqliteValue(value: RawSqliteValue): typeof SqliteStateValue.Type {
  if (typeof value === "bigint") {
    const numericValue = Number(value);
    return Number.isSafeInteger(numericValue) ? numericValue : value.toString();
  }
  if (value instanceof Uint8Array) {
    return Array.from(value);
  }
  return value;
}

function normalizeSqliteRow(row: RawSqliteRow): typeof SqliteStateRow.Type {
  return Object.fromEntries(
    Object.entries(row).map(([key, value]) => [key, normalizeSqliteValue(value)]),
  );
}

const MAX_SYMLINK_DEPTH = 40;

const resolveCanonicalPath = Effect.fnUntraced(function* (target: string) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  let current = path.resolve(target);
  let hops = 0;

  for (;;) {
    const missing: Array<string> = [];
    let existing = current;
    let redirected = false;

    for (;;) {
      const real = yield* fs.realPath(existing).pipe(Effect.option);
      if (Option.isSome(real)) {
        return path.join(real.value, ...[...missing].reverse());
      }
      const linkTarget = yield* fs.readLink(existing).pipe(Effect.option);
      if (Option.isSome(linkTarget) && hops < MAX_SYMLINK_DEPTH) {
        hops += 1;
        current = path.join(
          path.resolve(path.dirname(existing), linkTarget.value),
          ...[...missing].reverse(),
        );
        redirected = true;
        break;
      }
      const parent = path.dirname(existing);
      if (parent === existing) {
        return current;
      }
      missing.push(path.basename(existing));
      existing = parent;
    }

    if (!redirected) {
      return current;
    }
  }
});

const comparablePath = (path: Path.Path, value: string, foldCase: boolean): string => {
  const resolved = path.resolve(value);
  const root = path.parse(resolved).root;
  const trimmed =
    resolved.length > root.length && resolved.endsWith(path.sep) ? resolved.slice(0, -1) : resolved;
  return foldCase ? trimmed.toLowerCase() : trimmed;
};

const isSameOrInside = (
  path: Path.Path,
  candidate: string,
  parent: string,
  foldCase: boolean,
): boolean => {
  const normalizedCandidate = comparablePath(path, candidate, foldCase);
  const normalizedParent = comparablePath(path, parent, foldCase);
  if (normalizedCandidate === normalizedParent) return true;
  const prefix = normalizedParent.endsWith(path.sep)
    ? normalizedParent
    : `${normalizedParent}${path.sep}`;
  return normalizedCandidate.startsWith(prefix);
};

const assertTargetsOutsideHomes = Effect.fnUntraced(function* (
  targets: ReadonlyArray<string>,
  homes: ReadonlyArray<string>,
) {
  const path = yield* Path.Path;
  const platform = yield* HostProcess.Platform;
  const foldCase = platform === "win32" || platform === "darwin";
  const protectedHomes = Array.from(
    new Set([
      ...homes.map((home) => path.resolve(home)),
      ...(yield* Effect.forEach(homes, resolveCanonicalPath)),
    ]),
  );
  for (const target of targets) {
    if (protectedHomes.some((home) => isSameOrInside(path, target, home, foldCase))) {
      return yield* new SqliteStateSharedHomeMutationError();
    }
    const canonicalTarget = yield* resolveCanonicalPath(target);
    if (protectedHomes.some((home) => isSameOrInside(path, canonicalTarget, home, foldCase))) {
      return yield* new SqliteStateSharedHomeMutationError();
    }
  }
});

export const runSqliteState = Effect.fn("runSqliteState")(function* (
  input: RunSqliteStateInput,
  options: RunSqliteStateOptions = {},
) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const baseDir = path.resolve(input.baseDir);
  const liveInstallHome = path.resolve(path.join(NodeOS.homedir(), LIVE_INSTALL_HOME_DIR_NAME));
  const refusedHomes = Array.from(
    new Set([
      ...(options.sharedHome === undefined ? [] : [path.resolve(options.sharedHome)]),
      liveInstallHome,
      path.resolve(path.join(NodeOS.homedir(), NABLA_DEFAULT_HOME_DIR_NAME)),
    ]),
  );
  const stateDir = path.join(baseDir, "userdata");
  const databasePath = path.join(stateDir, "statev2.sqlite");
  const targetPaths = [
    baseDir,
    stateDir,
    databasePath,
    `${databasePath}-wal`,
    `${databasePath}-shm`,
  ];
  const source = yield* resolveSqlSource(input.sql, input.file);

  if (input.operation === "exec") {
    yield* assertTargetsOutsideHomes(targetPaths, refusedHomes);
  } else {
    yield* assertTargetsOutsideHomes(targetPaths, [liveInstallHome]);
  }
  if (!(yield* fs.exists(databasePath))) {
    return yield* new SqliteStateDatabaseMissingError({ databasePath });
  }

  const program = Effect.gen(function* () {
    const sql = yield* SqlClient.SqlClient;
    yield* sql.unsafe("PRAGMA busy_timeout = 5000").unprepared;
    // This connection can checkpoint statev2.sqlite, so it needs Sqlite.ts's F_FULLFSYNC barrier.
    yield* sql.unsafe("PRAGMA checkpoint_fullfsync = ON").unprepared;

    if (input.operation === "query") {
      const rows = yield* sql.unsafe<RawSqliteRow>(source).unprepared.pipe(
        Effect.provideService(SqlClient.SafeIntegers, true),
        Effect.map((rows) => rows.map(normalizeSqliteRow)),
      );
      return {
        operation: "query",
        database: databasePath,
        rows,
      } as const;
    }

    const timestamp = DateTime.formatIso(yield* DateTime.now).replaceAll(":", "-");
    const backupPath = `${databasePath}.backup-${timestamp}`;
    yield* assertTargetsOutsideHomes([backupPath], refusedHomes);
    yield* sql`VACUUM INTO ${backupPath}`;
    yield* fs.chmod(backupPath, 0o600);
    yield* sql.withTransaction(sql.unsafe(source).unprepared);

    return {
      operation: "exec",
      database: databasePath,
      backup: backupPath,
    } as const;
  });

  return yield* program.pipe(
    Effect.provide(
      NodeSqliteClient.layer({
        filename: databasePath,
        readonly: input.operation === "query",
      }),
    ),
    Effect.mapError(
      (cause) =>
        new SqliteStateDatabaseError({
          operation: input.operation,
          databasePath,
          cause,
        }),
    ),
  );
});

const engineSqliteStateCommand = Command.make(
  "engine-sqlite-state",
  {
    operation: Argument.Literals("operation", SqliteStateOperation.literals).pipe(
      Argument.withDescription("Run a read-only query or a backed-up fixture mutation."),
    ),
    baseDir: Flag.String("base-dir").pipe(
      Flag.withDescription("Explicit Nabla base directory containing userdata/statev2.sqlite."),
    ),
    sql: Flag.String("sql").pipe(
      Flag.optional,
      Flag.withDescription("SQL source supplied directly on the command line."),
    ),
    file: Flag.String("file").pipe(
      Flag.optional,
      Flag.withDescription("Path to a SQL source file."),
    ),
  },
  ({ operation, baseDir, sql, file }) =>
    runSqliteState({
      operation,
      baseDir,
      sql: Option.getOrUndefined(sql),
      file: Option.getOrUndefined(file),
    }).pipe(Effect.flatMap(encodeSqliteStateResult), Effect.flatMap(Console.log)),
).pipe(
  Command.withDescription(
    "Inspect or seed an isolated Nabla SQLite database with automatic backups for writes.",
  ),
);

if (import.meta.main) {
  Command.run(engineSqliteStateCommand, { version: "0.0.0" }).pipe(
    Effect.provide(NodeServices.layer),
    NodeRuntime.runMain,
  );
}
