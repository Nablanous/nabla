// @effect-diagnostics-next-line nodeBuiltinImport:off -- Windows directory junctions require node:fs symlinkSync(..., "junction").
import * as NodeFS from "node:fs";
import * as NodeOS from "node:os";
import * as NodeServices from "@effect/platform-node/NodeServices";
import {
  LIVE_INSTALL_HOME_DIR_NAME,
  NABLA_DEFAULT_HOME_DIR_NAME,
} from "@nabla-engine/shared/nablaIdentity";
import { assert, it } from "@effect/vitest";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Path from "effect/Path";
import * as SqlClient from "effect/sql/SqlClient";

import * as NodeSqliteClient from "@nabla-engine/shared/nodeSqliteClient";
import { runSqliteState } from "./engine-sqlite-state.ts";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import { symlinksSupported } from "@nabla-engine/shared/testing/symlinks";

const createFixtureDatabase = Effect.fn("createSqliteStateFixtureDatabase")(function* (
  baseDir: string,
) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const stateDir = path.join(baseDir, "userdata");
  const databasePath = path.join(stateDir, "statev2.sqlite");
  yield* fs.makeDirectory(stateDir, { recursive: true });
  yield* Effect.gen(function* () {
    const sql = yield* SqlClient.SqlClient;
    yield* sql`CREATE TABLE fixtures (id INTEGER PRIMARY KEY, label TEXT NOT NULL)`;
    yield* sql`INSERT INTO fixtures (id, label) VALUES (1, 'existing')`;
  }).pipe(Effect.provide(NodeSqliteClient.layer({ filename: databasePath })));
});

it.layer(NodeServices.layer)("engine-sqlite-state", (it) => {
  it.effect("enables checkpoint_fullfsync on its direct connection", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const baseDir = yield* fs.makeTempDirectoryScoped({
        prefix: "nabla-engine-sqlite-state-fsync-",
      });
      yield* createFixtureDatabase(baseDir);

      const result = yield* runSqliteState({
        operation: "query",
        baseDir,
        sql: "PRAGMA checkpoint_fullfsync",
      });

      assert.equal(result.operation, "query");
      if (result.operation === "query") {
        assert.deepStrictEqual(result.rows, [{ checkpoint_fullfsync: 1 }]);
      }
    }),
  );

  it.effect.skipIf(!symlinksSupported)(
    "backs up isolated state before writes and refuses the shared home",
    () =>
      Effect.gen(function* () {
        const fs = yield* FileSystem.FileSystem;
        const path = yield* Path.Path;
        const baseDir = yield* fs.makeTempDirectoryScoped({
          prefix: "nabla-engine-sqlite-state-exec-",
        });
        yield* createFixtureDatabase(baseDir);

        const mutation = yield* runSqliteState({
          operation: "exec",
          baseDir,
          sql: "INSERT INTO fixtures (id, label) VALUES (2, 'seeded')",
        });
        assert.equal(mutation.operation, "exec");
        if (mutation.operation === "exec" && (yield* HostProcess.Platform) !== "win32") {
          assert.equal((yield* fs.stat(mutation.backup)).mode & 0o777, 0o600);
        }

        const error = yield* runSqliteState(
          {
            operation: "exec",
            baseDir,
            sql: "DELETE FROM fixtures",
          },
          { sharedHome: baseDir },
        ).pipe(Effect.flip);
        assert.equal(error._tag, "SqliteStateSharedHomeMutationError");

        const aliasParent = yield* fs.makeTempDirectoryScoped({
          prefix: "nabla-engine-sqlite-state-alias-",
        });
        const aliasBaseDir = path.join(aliasParent, "shared-home-alias");
        yield* fs.symlink(baseDir, aliasBaseDir);
        const aliasError = yield* runSqliteState(
          {
            operation: "exec",
            baseDir: aliasBaseDir,
            sql: "DELETE FROM fixtures",
          },
          { sharedHome: baseDir },
        ).pipe(Effect.flip);
        assert.equal(aliasError._tag, "SqliteStateSharedHomeMutationError");
      }),
  );

  it.effect("refuses exec mutations targeting either the live home or resident engine home", () =>
    Effect.gen(function* () {
      const path = yield* Path.Path;
      for (const protectedName of [LIVE_INSTALL_HOME_DIR_NAME, NABLA_DEFAULT_HOME_DIR_NAME]) {
        const protectedError = yield* runSqliteState({
          operation: "exec",
          baseDir: path.join(NodeOS.homedir(), protectedName),
          sql: "DELETE FROM fixtures",
        }).pipe(Effect.flip);
        assert.equal(protectedError._tag, "SqliteStateSharedHomeMutationError");
      }
    }),
  );

  it.effect("refuses exec mutations when userdata links into a protected home", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const sharedHome = yield* fs.makeTempDirectoryScoped({
        prefix: "nabla-engine-sqlite-state-protected-",
      });
      yield* createFixtureDatabase(sharedHome);
      const sharedStateDir = path.join(sharedHome, "userdata");
      const filesBefore = yield* fs.readDirectory(sharedStateDir);

      // A nested baseDir inside the protected home must also be rejected.
      const nestedError = yield* runSqliteState(
        {
          operation: "exec",
          baseDir: path.join(sharedHome, "nested"),
          sql: "DELETE FROM fixtures",
        },
        { sharedHome },
      ).pipe(Effect.flip);
      assert.equal(nestedError._tag, "SqliteStateSharedHomeMutationError");

      // An isolated baseDir whose userdata is a symlink/junction into the protected home must be rejected.
      const isolatedBaseDir = yield* fs.makeTempDirectoryScoped({
        prefix: "nabla-engine-sqlite-state-linked-userdata-",
      });
      const linkedStateDir = path.join(isolatedBaseDir, "userdata");
      if ((yield* HostProcess.Platform) === "win32") {
        NodeFS.symlinkSync(sharedStateDir, linkedStateDir, "junction");
      } else {
        yield* fs.symlink(sharedStateDir, linkedStateDir);
      }

      const linkedError = yield* runSqliteState(
        {
          operation: "exec",
          baseDir: isolatedBaseDir,
          sql: "DELETE FROM fixtures",
        },
        { sharedHome },
      ).pipe(Effect.flip);
      assert.equal(linkedError._tag, "SqliteStateSharedHomeMutationError");
      assert.deepStrictEqual(yield* fs.readDirectory(sharedStateDir), filesBefore);

      if (symlinksSupported) {
        const fileLinkBaseDir = yield* fs.makeTempDirectoryScoped({
          prefix: "nabla-engine-sqlite-state-linked-db-",
        });
        const fileLinkStateDir = path.join(fileLinkBaseDir, "userdata");
        yield* fs.makeDirectory(fileLinkStateDir, { recursive: true });
        yield* fs.symlink(
          path.join(sharedStateDir, "statev2.sqlite"),
          path.join(fileLinkStateDir, "statev2.sqlite"),
        );
        const linkedDbError = yield* runSqliteState(
          {
            operation: "exec",
            baseDir: fileLinkBaseDir,
            sql: "DELETE FROM fixtures",
          },
          { sharedHome },
        ).pipe(Effect.flip);
        assert.equal(linkedDbError._tag, "SqliteStateSharedHomeMutationError");
        assert.deepStrictEqual(yield* fs.readDirectory(sharedStateDir), filesBefore);
      }
    }),
  );
});
