import { AuthSessionId } from "@nabla-engine/contracts";
import * as NodeSqliteClient from "@nabla-engine/shared/nodeSqliteClient";
import * as Effect from "effect/Effect";
import * as Option from "effect/Option";
import * as Semaphore from "effect/Semaphore";
import type * as SqlClient from "effect/sql/SqlClient";
import type { SqlError } from "effect/sql/SqlError";

/** Strict validation pattern shared by D684 Connect deviceThumbprint and probe challenge tokens. */
const NABLA_CONNECT_TOKEN_PATTERN = /^[A-Za-z0-9_-]{16,128}$/u;

export const isValidNablaConnectToken = (value: string): boolean =>
  NABLA_CONNECT_TOKEN_PATTERN.test(value);

export interface NablaConnectBindings {
  readonly ensureTables: Effect.Effect<void, SqlError>;
  readonly bindGrant: (
    grantId: string,
    deviceThumbprint: string,
    createdAtMs: number,
  ) => Effect.Effect<void, SqlError>;
  readonly getGrantDeviceThumbprint: (
    grantId: string,
  ) => Effect.Effect<Option.Option<string>, SqlError>;
  readonly listGrantIdsByDeviceThumbprint: (
    deviceThumbprint: string,
  ) => Effect.Effect<ReadonlyArray<string>, SqlError>;
  readonly deleteRevokedGrantBinding: (grantId: string) => Effect.Effect<void, SqlError>;
  readonly deleteGrantBindingsByDeviceThumbprint: (
    deviceThumbprint: string,
  ) => Effect.Effect<void, SqlError>;
  readonly bindSession: (
    sessionId: AuthSessionId,
    deviceThumbprint: string,
    createdAtMs: number,
  ) => Effect.Effect<void, SqlError>;
  readonly getSessionDeviceThumbprint: (
    sessionId: AuthSessionId,
  ) => Effect.Effect<Option.Option<string>, SqlError>;
  readonly listSessionIdsByDeviceThumbprint: (
    deviceThumbprint: string,
  ) => Effect.Effect<ReadonlyArray<AuthSessionId>, SqlError>;
  readonly listAllSessionBindings: () => Effect.Effect<
    ReadonlyMap<AuthSessionId, string>,
    SqlError
  >;
  readonly hasDeviceBindings: (deviceThumbprint: string) => Effect.Effect<boolean, SqlError>;
  readonly deleteSessionBinding: (sessionId: AuthSessionId) => Effect.Effect<void, SqlError>;
  readonly deleteSessionBindingsByDeviceThumbprint: (
    deviceThumbprint: string,
  ) => Effect.Effect<void, SqlError>;
}

/**
 * Lazily-initialized SQLite bindings linking Nabla Connect `deviceThumbprint` identifiers to
 * issued pairing grants and redeemed sessions (Bearer + PeerLinks MCP OAuth) without altering
 * frozen upstream `Migrations*`.
 */
export const makeNablaConnectBindings = Effect.fn("NablaConnectBindings.make")(function* (
  sql: SqlClient.SqlClient,
): Effect.fn.Return<NablaConnectBindings> {
  const initLock = yield* Semaphore.make(1);
  let tablesReady = false;

  const ensureTables: Effect.Effect<void, SqlError> = Effect.suspend(() =>
    tablesReady
      ? Effect.void
      : initLock.withPermits(1)(
          Effect.suspend(() =>
            tablesReady
              ? Effect.void
              : Effect.gen(function* () {
                  yield* sql`
                    CREATE TABLE IF NOT EXISTS nabla_connect_grant_bindings (
                      grant_id TEXT PRIMARY KEY,
                      device_thumbprint TEXT NOT NULL,
                      created_at INTEGER NOT NULL
                    )
                  `;
                  yield* sql`
                    CREATE INDEX IF NOT EXISTS idx_nabla_connect_grant_bindings_device_thumbprint
                    ON nabla_connect_grant_bindings (device_thumbprint)
                  `;
                  yield* sql`
                    CREATE TABLE IF NOT EXISTS nabla_connect_session_bindings (
                      session_id TEXT PRIMARY KEY,
                      device_thumbprint TEXT NOT NULL,
                      created_at INTEGER NOT NULL
                    )
                  `;
                  yield* sql`
                    CREATE INDEX IF NOT EXISTS idx_nabla_connect_session_bindings_device_thumbprint
                    ON nabla_connect_session_bindings (device_thumbprint)
                  `;
                  tablesReady = true;
                }),
          ),
        ),
  );

  const bindGrant: NablaConnectBindings["bindGrant"] = (grantId, deviceThumbprint, createdAtMs) =>
    ensureTables.pipe(
      Effect.andThen(
        sql`
          INSERT OR REPLACE INTO nabla_connect_grant_bindings (
            grant_id,
            device_thumbprint,
            created_at
          )
          VALUES (
            ${grantId},
            ${deviceThumbprint},
            ${createdAtMs}
          )
        `,
      ),
      Effect.asVoid,
    );

  const getGrantDeviceThumbprint: NablaConnectBindings["getGrantDeviceThumbprint"] = (grantId) =>
    ensureTables.pipe(
      Effect.andThen(
        sql<{ readonly device_thumbprint: string }>`
          SELECT device_thumbprint
          FROM nabla_connect_grant_bindings
          WHERE grant_id = ${grantId}
          LIMIT 1
        `.pipe(NodeSqliteClient.readOnly),
      ),
      Effect.map((rows) => Option.fromNullishOr(rows[0]?.device_thumbprint)),
    );

  const listGrantIdsByDeviceThumbprint: NablaConnectBindings["listGrantIdsByDeviceThumbprint"] = (
    deviceThumbprint,
  ) =>
    ensureTables.pipe(
      Effect.andThen(
        sql<{ readonly grant_id: string }>`
          SELECT grant_id
          FROM nabla_connect_grant_bindings
          WHERE device_thumbprint = ${deviceThumbprint}
        `.pipe(NodeSqliteClient.readOnly),
      ),
      Effect.map((rows) => rows.map((row) => row.grant_id)),
    );

  const deleteRevokedGrantBinding: NablaConnectBindings["deleteRevokedGrantBinding"] = (grantId) =>
    ensureTables.pipe(
      Effect.andThen(
        sql`
          DELETE FROM nabla_connect_grant_bindings
          WHERE grant_id = ${grantId}
            AND EXISTS (
              SELECT 1 FROM auth_pairing_links
              WHERE id = ${grantId}
                AND revoked_at IS NOT NULL
                AND consumed_at IS NULL
            )
        `,
      ),
      Effect.asVoid,
    );

  const deleteGrantBindingsByDeviceThumbprint: NablaConnectBindings["deleteGrantBindingsByDeviceThumbprint"] =
    (deviceThumbprint) =>
      ensureTables.pipe(
        Effect.andThen(
          sql`
            DELETE FROM nabla_connect_grant_bindings
            WHERE device_thumbprint = ${deviceThumbprint}
          `,
        ),
        Effect.asVoid,
      );

  const bindSession: NablaConnectBindings["bindSession"] = (
    sessionId,
    deviceThumbprint,
    createdAtMs,
  ) =>
    ensureTables.pipe(
      Effect.andThen(
        sql`
          INSERT OR REPLACE INTO nabla_connect_session_bindings (
            session_id,
            device_thumbprint,
            created_at
          )
          VALUES (
            ${sessionId},
            ${deviceThumbprint},
            ${createdAtMs}
          )
        `,
      ),
      Effect.asVoid,
    );

  const getSessionDeviceThumbprint: NablaConnectBindings["getSessionDeviceThumbprint"] = (
    sessionId,
  ) =>
    ensureTables.pipe(
      Effect.andThen(
        sql<{ readonly device_thumbprint: string }>`
          SELECT device_thumbprint
          FROM nabla_connect_session_bindings
          WHERE session_id = ${sessionId}
          LIMIT 1
        `.pipe(NodeSqliteClient.readOnly),
      ),
      Effect.map((rows) => Option.fromNullishOr(rows[0]?.device_thumbprint)),
    );

  const listSessionIdsByDeviceThumbprint: NablaConnectBindings["listSessionIdsByDeviceThumbprint"] =
    (deviceThumbprint) =>
      ensureTables.pipe(
        Effect.andThen(
          sql<{ readonly session_id: string }>`
            SELECT session_id
            FROM nabla_connect_session_bindings
            WHERE device_thumbprint = ${deviceThumbprint}
          `.pipe(NodeSqliteClient.readOnly),
        ),
        Effect.map((rows) => rows.map((row) => AuthSessionId.make(row.session_id))),
      );

  const listAllSessionBindings: NablaConnectBindings["listAllSessionBindings"] = () =>
    ensureTables.pipe(
      Effect.andThen(
        sql<{ readonly session_id: string; readonly device_thumbprint: string }>`
          SELECT session_id, device_thumbprint
          FROM nabla_connect_session_bindings
        `.pipe(NodeSqliteClient.readOnly),
      ),
      Effect.map((rows) => {
        const map = new Map<AuthSessionId, string>();
        for (const row of rows) {
          map.set(AuthSessionId.make(row.session_id), row.device_thumbprint);
        }
        return map;
      }),
    );

  const hasDeviceBindings: NablaConnectBindings["hasDeviceBindings"] = (deviceThumbprint) =>
    ensureTables.pipe(
      Effect.andThen(
        sql<{ readonly found: number }>`
          SELECT 1 AS found
          FROM nabla_connect_grant_bindings
          WHERE device_thumbprint = ${deviceThumbprint}
          UNION ALL
          SELECT 1 AS found
          FROM nabla_connect_session_bindings
          WHERE device_thumbprint = ${deviceThumbprint}
          LIMIT 1
        `.pipe(NodeSqliteClient.readOnly),
      ),
      Effect.map((rows) => rows.length > 0),
    );

  const deleteSessionBinding: NablaConnectBindings["deleteSessionBinding"] = (sessionId) =>
    ensureTables.pipe(
      Effect.andThen(
        sql`
          DELETE FROM nabla_connect_session_bindings
          WHERE session_id = ${sessionId}
        `,
      ),
      Effect.asVoid,
    );

  const deleteSessionBindingsByDeviceThumbprint: NablaConnectBindings["deleteSessionBindingsByDeviceThumbprint"] =
    (deviceThumbprint) =>
      ensureTables.pipe(
        Effect.andThen(
          sql`
            DELETE FROM nabla_connect_session_bindings
            WHERE device_thumbprint = ${deviceThumbprint}
          `,
        ),
        Effect.asVoid,
      );

  return {
    ensureTables,
    bindGrant,
    getGrantDeviceThumbprint,
    listGrantIdsByDeviceThumbprint,
    deleteRevokedGrantBinding,
    deleteGrantBindingsByDeviceThumbprint,
    bindSession,
    getSessionDeviceThumbprint,
    listSessionIdsByDeviceThumbprint,
    listAllSessionBindings,
    hasDeviceBindings,
    deleteSessionBinding,
    deleteSessionBindingsByDeviceThumbprint,
  };
});
