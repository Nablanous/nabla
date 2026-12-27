/**
 * Nabla: one-time browser storage migration across the engine rebrand (spec section 6, P10).
 * Keeps the exact same rules as the first-paint inline script in `apps/web/index.html` so unit
 * tests and the codemod parity test can verify it directly.
 */

export const LEGACY_STORAGE_BRIDGE_MARKER = "nabla-engine:storage-bridge:v1";

export const LEGACY_STORAGE_RESET_KEYS: ReadonlySet<string> = new Set([
  "t3.backgroundActivity.clientId",
  "t3code:analytics-device-id",
  "t3code:snap-shot-setup-resume:v1",
]);

export const LEGACY_INDEXED_DB_NAMES: ReadonlyArray<string> = [
  "t3code:connection-runtime",
  "t3code:cloud-auth",
  "t3code:project-favicons",
];

export const LEGACY_CACHE_STORAGE_NAMES: ReadonlyArray<string> = ["t3-acp-registry-icons-v1"];

const PREFIX_MAP: ReadonlyArray<readonly [from: string, to: string]> = [
  ["t3code:", "nabla-engine:"],
  ["t3code.", "nabla-engine."],
  ["t3.", "nabla-engine."],
];

export function mapLegacyStorageKey(key: string): string | null {
  for (const [from, to] of PREFIX_MAP) {
    if (key.startsWith(from)) {
      return `${to}${key.slice(from.length)}`;
    }
  }
  return null;
}

export interface LegacyStorageBridgeEnvironment {
  readonly localStorage: Pick<Storage, "length" | "key" | "getItem" | "setItem">;
  readonly indexedDB?: Pick<IDBFactory, "deleteDatabase"> | undefined;
  readonly caches?: Pick<CacheStorage, "delete"> | undefined;
}

export function runLegacyStorageBridge(env?: LegacyStorageBridgeEnvironment): void {
  try {
    const storage =
      env !== undefined
        ? env.localStorage
        : typeof window === "undefined"
          ? undefined
          : window.localStorage;
    if (storage === undefined) return;
    if (storage.getItem(LEGACY_STORAGE_BRIDGE_MARKER) !== null) return;
    const keys: Array<string> = [];
    for (let index = 0; index < storage.length; index += 1) {
      const key = storage.key(index);
      if (key !== null) keys.push(key);
    }
    keys.sort();
    let failed = false;
    for (const key of keys) {
      const next = mapLegacyStorageKey(key);
      if (next === null || LEGACY_STORAGE_RESET_KEYS.has(key)) continue;
      if (storage.getItem(next) === null) {
        const value = storage.getItem(key);
        if (value !== null) {
          try {
            storage.setItem(next, value);
          } catch {
            failed = true;
          }
        }
      }
    }
    try {
      const indexedDB =
        env !== undefined
          ? env.indexedDB
          : typeof window === "undefined" || typeof window.indexedDB === "undefined"
            ? undefined
            : window.indexedDB;
      if (indexedDB !== undefined) {
        for (const dbName of LEGACY_INDEXED_DB_NAMES) {
          try {
            indexedDB.deleteDatabase(dbName);
          } catch {
            // Ignore best-effort cleanup errors.
          }
        }
      }
    } catch {
      // Ignore restricted window.indexedDB access errors.
    }
    try {
      const caches =
        env !== undefined
          ? env.caches
          : typeof window === "undefined" || typeof window.caches === "undefined"
            ? undefined
            : window.caches;
      if (caches !== undefined) {
        for (const cacheName of LEGACY_CACHE_STORAGE_NAMES) {
          try {
            void Promise.resolve(caches.delete(cacheName)).catch(() => {});
          } catch {
            // Ignore best-effort cleanup errors.
          }
        }
      }
    } catch {
      // Ignore restricted window.caches access errors.
    }
    if (!failed) {
      storage.setItem(LEGACY_STORAGE_BRIDGE_MARKER, "1");
    }
  } catch {
    // The page renders the same whether the bridge ran or not.
  }
}
