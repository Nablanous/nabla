import {
  BearerConnectionCredential,
  BearerConnectionProfile,
  BearerConnectionRegistration,
  BearerConnectionTarget,
  ConnectionTransientError,
  PrimaryConnectionTarget,
  RelayConnectionRegistration,
  RelayConnectionTarget,
} from "@nabla-engine/client-runtime/connection";
import { EnvironmentId, ThreadId } from "@nabla-engine/contracts";
import {
  ConnectionCatalogDocument,
  Persistence,
  mergeLearnedRoutesInCatalog,
  mergeRegistrationInCatalog,
  removeRouteFromCatalog,
  reorderRoutesInCatalog,
} from "@nabla-engine/client-runtime/platform";
import { describe, expect, it } from "@effect/vitest";
import * as Effect from "effect/Effect";
import * as Deferred from "effect/Deferred";
import * as Option from "effect/Option";
import * as Schema from "effect/Schema";
import * as Stream from "effect/Stream";
import { afterEach, vi } from "vite-plus/test";

import * as ConnectionStorage from "./storage";

const emptyCatalog = {
  schemaVersion: 1,
  targets: [],
  profiles: [],
  credentials: [],
  remoteDpopTokens: [],
  disabledEnvironmentIds: [],
} as const;
const decodeCatalog = Schema.decodeUnknownSync(Schema.fromJsonString(ConnectionCatalogDocument));
const encodeCatalog = Schema.encodeSync(Schema.fromJsonString(ConnectionCatalogDocument));

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("ConnectionStorage.makeCatalogStore", () => {
  it.effect("quarantines malformed catalogs and starts from an empty document", () =>
    Effect.gen(function* () {
      const writes: string[] = [];
      const quarantined: string[] = [];
      const store = yield* ConnectionStorage.makeCatalogStore({
        read: Effect.succeed("{not-json"),
        write: (raw) => Effect.sync(() => writes.push(raw)),
        quarantine: (raw) => Effect.sync(() => quarantined.push(raw)),
      });

      expect(yield* store.read).toEqual(emptyCatalog);
      expect(quarantined).toEqual(["{not-json"]);
      expect(writes).toHaveLength(1);
      expect(decodeCatalog(writes[0]!)).toEqual(emptyCatalog);
    }),
  );

  it.effect("does not hide catalog read failures", () =>
    Effect.gen(function* () {
      const failure = new ConnectionTransientError({
        reason: "remote-unavailable",
        detail: "permission denied",
      });
      const store = yield* ConnectionStorage.makeCatalogStore({
        read: Effect.fail(failure),
        write: () => Effect.void,
      });

      expect(yield* Effect.flip(store.read)).toBe(failure);
    }),
  );
});

const fixedHandle = (database: IDBDatabase) => ({
  get: Effect.succeed(database),
  invalidate: () => Effect.void,
});

describe("ConnectionStorage.makeCatalogBackend", () => {
  it.effect("fails IndexedDB writes whose commit aborts", () =>
    Effect.gen(function* () {
      vi.stubGlobal("window", {});
      const transaction = Object.assign(new EventTarget(), {
        error: null as DOMException | null,
        objectStore: () => ({
          put: () => {
            // A failed commit aborts the transaction without an "error" event.
            queueMicrotask(() => {
              transaction.error = new DOMException("Quota exceeded", "QuotaExceededError");
              transaction.dispatchEvent(new Event("abort"));
            });
          },
        }),
      });
      const backend = ConnectionStorage.makeCatalogBackend(
        fixedHandle({ transaction: () => transaction } as unknown as IDBDatabase),
      );

      const error = yield* backend.write("{}").pipe(Effect.flip);

      expect(error.message).toContain("QuotaExceededError");
    }),
  );
});

describe("IndexedDB connection recovery", () => {
  it.effect("reopens after a forced close and finalizes the current connection", () =>
    Effect.gen(function* () {
      vi.stubGlobal("window", {});
      const makeDatabase = () =>
        Object.assign(new EventTarget(), {
          close: vi.fn(),
          transaction: () => ({
            objectStore: () => ({
              get: () => {
                const request = Object.assign(new EventTarget(), {
                  result: undefined,
                  error: null,
                });
                queueMicrotask(() => request.dispatchEvent(new Event("success")));
                return request;
              },
            }),
          }),
        }) as unknown as IDBDatabase;
      const first = makeDatabase();
      const second = makeDatabase();
      const databases = [first, second];
      let openCount = 0;
      const open = vi.fn(() => {
        const request = Object.assign(new EventTarget(), {
          result: databases[openCount++],
          error: null,
        });
        queueMicrotask(() => request.dispatchEvent(new Event("success")));
        return request;
      });
      vi.stubGlobal("indexedDB", { open });

      yield* Effect.gen(function* () {
        const cache = yield* Persistence.EnvironmentCacheStore;
        const environmentId = EnvironmentId.make("env");
        const threadId = ThreadId.make("thread");
        expect(Option.isNone(yield* cache.loadThread(environmentId, threadId))).toBe(true);
        expect(open).toHaveBeenCalledTimes(1);

        first.dispatchEvent(new Event("close"));
        const recovered = yield* Effect.all(
          [cache.loadThread(environmentId, threadId), cache.loadThread(environmentId, threadId)],
          { concurrency: 2 },
        );
        expect(recovered.every(Option.isNone)).toBe(true);
        expect(open).toHaveBeenCalledTimes(2);
      }).pipe(Effect.provide(ConnectionStorage.layer));

      expect(first.close).not.toHaveBeenCalled();
      expect(second.close).toHaveBeenCalledOnce();
    }),
  );
});

describe("IndexedDB connection closed without a close event", () => {
  it.effect("reopens and retries the failing operation once", () =>
    Effect.gen(function* () {
      vi.stubGlobal("window", {});
      const closing = Object.assign(new EventTarget(), {
        close: vi.fn(),
        transaction: () => {
          // Chromium force-closed this connection; this tab never saw "close".
          throw new DOMException("The database connection is closing.", "InvalidStateError");
        },
      }) as unknown as IDBDatabase;
      const fresh = Object.assign(new EventTarget(), {
        close: vi.fn(),
        transaction: () => ({
          objectStore: () => ({
            get: () => {
              const request = Object.assign(new EventTarget(), { result: undefined, error: null });
              queueMicrotask(() => request.dispatchEvent(new Event("success")));
              return request;
            },
          }),
        }),
      }) as unknown as IDBDatabase;
      const databases = [closing, fresh];
      let openCount = 0;
      const open = vi.fn(() => {
        const request = Object.assign(new EventTarget(), {
          result: databases[openCount++],
          error: null,
        });
        queueMicrotask(() => request.dispatchEvent(new Event("success")));
        return request;
      });
      vi.stubGlobal("indexedDB", { open });

      yield* Effect.gen(function* () {
        const cache = yield* Persistence.EnvironmentCacheStore;
        const loaded = yield* cache.loadThread(EnvironmentId.make("env"), ThreadId.make("thread"));
        expect(Option.isNone(loaded)).toBe(true);
        expect(open).toHaveBeenCalledTimes(2);
      }).pipe(Effect.provide(ConnectionStorage.layer));
    }),
  );
});

describe("browser GitHub routing permissions", () => {
  it.effect("revokes across runtimes before storage events and resists stale catalog writes", () =>
    Effect.gen(function* () {
      const values = new Map<string, string>();
      const localStorage: Storage = {
        get length() {
          return values.size;
        },
        key: (index) => [...values.keys()][index] ?? null,
        getItem: (key) => values.get(key) ?? null,
        setItem: (key, value) => {
          values.set(key, value);
        },
        removeItem: (key) => {
          values.delete(key);
        },
        clear: () => {
          values.clear();
        },
      };
      const firstBrowser = Object.assign(new EventTarget(), { localStorage });
      const secondBrowser = Object.assign(new EventTarget(), { localStorage });
      const first = ConnectionStorage.makeBrowserPullRequestRoutingPermissions(firstBrowser);
      const second = ConnectionStorage.makeBrowserPullRequestRoutingPermissions(secondBrowser);
      const entry = {
        target: new PrimaryConnectionTarget({
          environmentId: EnvironmentId.make("first"),
          label: "First",
          httpBaseUrl: "http://localhost:3000",
          wsBaseUrl: "ws://localhost:3000",
        }),
        profile: Option.none(),
        enabled: true,
      };
      const other = {
        ...entry,
        target: new PrimaryConnectionTarget({
          ...entry.target,
          environmentId: EnvironmentId.make("second"),
        }),
      };
      expect(yield* first.get(entry)).toBe("off");
      yield* first.set(entry, "read-write");
      expect(yield* second.get(entry)).toBe("read-write");
      const oldPermissions = Option.getOrThrow(yield* Stream.runHead(first.changes));
      const staleCatalog = yield* ConnectionStorage.makeCatalogStore({
        read: Effect.succeed(
          encodeCatalog({ ...emptyCatalog, githubRoutingPermissions: oldPermissions }),
        ),
        write: () => Effect.void,
      });
      yield* staleCatalog.read;
      const listening = yield* Deferred.make<void>();
      const revoked = yield* Deferred.make<void>();
      yield* second.changes.pipe(
        Stream.runForEach((permissions) =>
          Deferred.succeed(permissions.length > 0 ? listening : revoked, undefined),
        ),
        Effect.forkChild,
      );
      yield* Deferred.await(listening);

      yield* first.set(entry, "off");
      expect(yield* second.get(entry)).toBe("off");
      secondBrowser.dispatchEvent(Object.assign(new Event("storage"), { key: null }));
      yield* Deferred.await(revoked);
      yield* second.set(other, "read");
      yield* staleCatalog.update((document) => ({ ...document, accountId: "updated" }));
      expect(yield* second.get(entry)).toBe("off");
      expect(yield* first.get(other)).toBe("read");
      expect(
        yield* ConnectionStorage.makeBrowserPullRequestRoutingPermissions(firstBrowser).get(entry),
      ).toBe("off");

      yield* first.set(entry, "read-write");
      yield* second.forget(entry.target.environmentId);
      expect(yield* first.get(entry)).toBe("off");
      expect(yield* first.get(other)).toBe("read");
      vi.spyOn(localStorage, "setItem").mockImplementation(() => {
        throw new Error("Storage unavailable");
      });
      expect(yield* first.set(entry, "read-write").pipe(Effect.flip)).toBeInstanceOf(
        ConnectionTransientError,
      );
      expect(yield* second.get(entry)).toBe("off");
    }),
  );
});

describe("ConnectionStorage cross-frame catalog sync", () => {
  it.effect("invalidates cached catalog reads and notifies sibling frames via BroadcastChannel", () =>
    Effect.gen(function* () {
      let persisted = encodeCatalog(emptyCatalog);
      const bus = new EventTarget();
      const makeChannel = () => {
        const listeners = new Set<EventListener>();
        return {
          postMessage(data: unknown) {
            bus.dispatchEvent(new MessageEvent("message", { data }));
          },
          addEventListener(type: string, listener: EventListener) {
            if (type === "message") {
              listeners.add(listener);
              bus.addEventListener("message", listener);
            }
          },
          removeEventListener(type: string, listener: EventListener) {
            if (type === "message") {
              listeners.delete(listener);
              bus.removeEventListener("message", listener);
            }
          },
          close() {
            for (const listener of listeners) {
              bus.removeEventListener("message", listener);
            }
            listeners.clear();
          },
        } as unknown as BroadcastChannel;
      };

      const backend = {
        read: Effect.sync(() => persisted),
        write: (raw: string) =>
          Effect.sync(() => {
            persisted = raw;
          }),
      };

      let notifyWriter: (() => void) | undefined;
      const writerStore = yield* ConnectionStorage.makeCatalogStore(backend, {
        onWrite: () => notifyWriter?.(),
      });
      const writerSync = ConnectionStorage.makeBrowserCatalogSync(
        writerStore.invalidate,
        makeChannel,
      );
      notifyWriter = writerSync.notify;

      const readerStore = yield* ConnectionStorage.makeCatalogStore(backend);
      const readerSync = ConnectionStorage.makeBrowserCatalogSync(
        readerStore.invalidate,
        makeChannel,
      );

      try {
        // Warm reader's in-memory cache with empty catalog.
        expect((yield* readerStore.read).targets).toEqual([]);

        const synced = yield* Deferred.make<void>();
        yield* readerSync.service.changes.pipe(
          Stream.runForEach(() =>
            readerSync.service.invalidate.pipe(
              Effect.andThen(Deferred.succeed(synced, undefined)),
            ),
          ),
          Effect.forkChild,
        );
        yield* Effect.yieldNow;

        const target = new BearerConnectionTarget({
          environmentId: EnvironmentId.make("remote-device"),
          label: "Remote Device",
          connectionId: "conn-remote-device",
        });
        yield* writerStore.update((document) => ({
          ...document,
          targets: [target],
        }));

        yield* Deferred.await(synced);
        expect((yield* readerStore.read).targets).toEqual([target]);
      } finally {
        yield* writerSync.close;
        yield* readerSync.close;
      }
    }),
  );

  it.effect("serializes concurrent cross-frame IndexedDB catalog updates in a single readwrite transaction", () =>
    Effect.gen(function* () {
      vi.stubGlobal("window", {});
      let storedRaw: string | undefined;
      let txCount = 0;
      let chain = Promise.resolve();
      const database = {
        transaction: (_storeName: string, mode: IDBTransactionMode) => {
          txCount += 1;
          const tx = Object.assign(new EventTarget(), {
            mode,
            error: null as DOMException | null,
            abort() {
              tx.dispatchEvent(new Event("abort"));
            },
            objectStore: () => ({
              get: () => {
                const req = Object.assign(new EventTarget(), {
                  result: undefined as unknown,
                  error: null,
                });
                // Serialize each readwrite transaction strictly end-to-end like real IndexedDB.
                chain = chain.then(
                  () =>
                    new Promise<void>((resolveTx) => {
                      req.result = storedRaw;
                      req.dispatchEvent(new Event("success"));
                      queueMicrotask(() => {
                        tx.dispatchEvent(new Event("complete"));
                        resolveTx();
                      });
                    }),
                );
                return req;
              },
              put: (value: unknown) => {
                if (typeof value === "string") {
                  storedRaw = value;
                }
              },
            }),
          });
          return tx;
        },
      } as unknown as IDBDatabase;

      const frameA = yield* ConnectionStorage.makeCatalogStore(
        ConnectionStorage.makeCatalogBackend(fixedHandle(database)),
      );
      const frameB = yield* ConnectionStorage.makeCatalogStore(
        ConnectionStorage.makeCatalogBackend(fixedHandle(database)),
      );

      // Warm both frames' caches with the empty catalog first.
      expect((yield* frameA.read).targets).toEqual([]);
      expect((yield* frameB.read).targets).toEqual([]);
      const txBefore = txCount;

      const targetA = new BearerConnectionTarget({
        environmentId: EnvironmentId.make("device-a"),
        label: "Device A",
        connectionId: "conn-a",
      });
      const targetB = new BearerConnectionTarget({
        environmentId: EnvironmentId.make("device-b"),
        label: "Device B",
        connectionId: "conn-b",
      });

      yield* Effect.all(
        [
          frameA.update((doc) => ({ ...doc, targets: [...doc.targets, targetA] })),
          frameB.update((doc) => ({ ...doc, targets: [...doc.targets, targetB] })),
        ],
        { concurrency: "unbounded" },
      );

      // Each update used exactly ONE readwrite transaction (2 total) and preserved BOTH targets.
      expect(txCount - txBefore).toBe(2);
      const finalCatalog = decodeCatalog(storedRaw!);
      expect(finalCatalog.targets.map((t) => t.environmentId).toSorted()).toEqual([
        EnvironmentId.make("device-a"),
        EnvironmentId.make("device-b"),
      ]);
    }),
  );

  it.effect("serializes concurrent desktopBridge catalog updates via Web Locks", () =>
    Effect.gen(function* () {
      let persisted: string | null = encodeCatalog(emptyCatalog);
      let lockChain = Promise.resolve();
      let lockCalls = 0;
      vi.stubGlobal("navigator", {
        locks: {
          request: (_name: string, cb: () => Promise<unknown>) => {
            lockCalls += 1;
            const next = lockChain.then(() => cb());
            lockChain = next.then(
              () => undefined,
              () => undefined,
            );
            return next;
          },
        },
      });
      vi.stubGlobal("window", {
        desktopBridge: {
          getConnectionCatalog: async () => {
            await Promise.resolve();
            return persisted;
          },
          setConnectionCatalog: async (raw: string) => {
            await Promise.resolve();
            persisted = raw;
            return true;
          },
        },
      });

      const dummyDb = fixedHandle({} as unknown as IDBDatabase);
      const frameA = yield* ConnectionStorage.makeCatalogStore(
        ConnectionStorage.makeCatalogBackend(dummyDb),
      );
      const frameB = yield* ConnectionStorage.makeCatalogStore(
        ConnectionStorage.makeCatalogBackend(dummyDb),
      );

      const targetA = new BearerConnectionTarget({
        environmentId: EnvironmentId.make("desk-a"),
        label: "Desk A",
        connectionId: "conn-desk-a",
      });
      const targetB = new BearerConnectionTarget({
        environmentId: EnvironmentId.make("desk-b"),
        label: "Desk B",
        connectionId: "conn-desk-b",
      });

      yield* Effect.all(
        [
          frameA.update((doc) => ({ ...doc, targets: [...doc.targets, targetA] })),
          frameB.update((doc) => ({ ...doc, targets: [...doc.targets, targetB] })),
        ],
        { concurrency: "unbounded" },
      );

      expect(lockCalls).toBe(2);
      const finalCatalog = decodeCatalog(persisted!);
      expect(finalCatalog.targets.map((t) => t.environmentId).toSorted()).toEqual([
        EnvironmentId.make("desk-a"),
        EnvironmentId.make("desk-b"),
      ]);
    }),
  );

  it.effect(
    "preserves concurrent same-environment route registrations, removals, and reorders across frames",
    () =>
      Effect.gen(function* () {
        vi.stubGlobal("window", {});
        let storedRaw: string | undefined;
        let chain = Promise.resolve();
        const database = {
          transaction: (_storeName: string, mode: IDBTransactionMode) => {
            const tx = Object.assign(new EventTarget(), {
              mode,
              error: null as DOMException | null,
              abort() {
                tx.dispatchEvent(new Event("abort"));
              },
              objectStore: () => ({
                get: () => {
                  const req = Object.assign(new EventTarget(), {
                    result: undefined as unknown,
                    error: null,
                  });
                  chain = chain.then(
                    () =>
                      new Promise<void>((resolveTx) => {
                        req.result = storedRaw;
                        req.dispatchEvent(new Event("success"));
                        queueMicrotask(() => {
                          tx.dispatchEvent(new Event("complete"));
                          resolveTx();
                        });
                      }),
                  );
                  return req;
                },
                put: (value: unknown) => {
                  if (typeof value === "string") {
                    storedRaw = value;
                  }
                },
              }),
            });
            return tx;
          },
        } as unknown as IDBDatabase;

        const frameA = yield* ConnectionStorage.makeCatalogStore(
          ConnectionStorage.makeCatalogBackend(fixedHandle(database)),
        );
        const frameB = yield* ConnectionStorage.makeCatalogStore(
          ConnectionStorage.makeCatalogBackend(fixedHandle(database)),
        );

        const sharedEnv = EnvironmentId.make("shared-workstation");
        const makeReg = (id: string, host: string, token: string) =>
          new BearerConnectionRegistration({
            target: new BearerConnectionTarget({
              environmentId: sharedEnv,
              label: "Shared Workstation",
              connectionId: id,
            }),
            profile: new BearerConnectionProfile({
              connectionId: id,
              environmentId: sharedEnv,
              label: "Shared Workstation",
              httpBaseUrl: `https://${host}/`,
              wsBaseUrl: `wss://${host}/`,
            }),
            credential: new BearerConnectionCredential({ token }),
          });

        const regA = makeReg("bearer:shared:a", "a.workstation.test", "tok-a");
        const regB = makeReg("bearer:shared:b", "b.workstation.test", "tok-b");
        const regC = makeReg("bearer:shared:c", "c.workstation.test", "tok-c");

        // Concurrent registrations for the SAME environmentId from two frames preserve BOTH routes & credentials.
        yield* Effect.all(
          [
            frameA.update((doc) => mergeRegistrationInCatalog(doc, regA).document),
            frameB.update((doc) => mergeRegistrationInCatalog(doc, regB).document),
          ],
          { concurrency: "unbounded" },
        );

        const afterBoth = decodeCatalog(storedRaw!);
        expect(afterBoth.targets.map((t) => (t._tag === "BearerConnectionTarget" ? t.connectionId : "")).toSorted()).toEqual([
          "bearer:shared:a",
          "bearer:shared:b",
        ]);
        expect(afterBoth.profiles.map((p) => p.connectionId).toSorted()).toEqual([
          "bearer:shared:a",
          "bearer:shared:b",
        ]);
        expect(afterBoth.credentials.map((c) => c.connectionId).toSorted()).toEqual([
          "bearer:shared:a",
          "bearer:shared:b",
        ]);

        // knownAddressOnly rejects an unknown address atomically without modifying the catalog.
        const rejected = mergeRegistrationInCatalog(afterBoth, regC, { knownAddressOnly: true });
        expect(rejected.rejectedLabel).toBe("Shared Workstation");
        expect(rejected.document).toBe(afterBoth);

        // Reordering [b, a] concurrently with adding route C preserves C and its credentials.
        yield* Effect.all(
          [
            frameA.update((doc) =>
              reorderRoutesInCatalog(doc, sharedEnv, ["bearer:shared:b", "bearer:shared:a"]),
            ),
            frameB.update((doc) => mergeRegistrationInCatalog(doc, regC).document),
          ],
          { concurrency: "unbounded" },
        );
        const afterReorderAndAdd = decodeCatalog(storedRaw!);
        expect(
          afterReorderAndAdd.credentials.map((c) => c.connectionId).toSorted(),
        ).toEqual(["bearer:shared:a", "bearer:shared:b", "bearer:shared:c"]);

        // Removing route A leaves routes B and C intact with their credentials.
        yield* frameA.update((doc) => removeRouteFromCatalog(doc, sharedEnv, "bearer:shared:a"));
        const afterRemove = decodeCatalog(storedRaw!);
        expect(afterRemove.credentials.map((c) => c.connectionId).toSorted()).toEqual([
          "bearer:shared:b",
          "bearer:shared:c",
        ]);

        // Late learned-route report referencing deleted route A MUST NOT resurrect an orphaned route.
        const staleLearned = mergeLearnedRoutesInCatalog(afterRemove, {
          environmentId: sharedEnv,
          activeRoute: { target: regA.target, profile: Option.some(regA.profile) },
          reported: [{ httpBaseUrl: "https://learned-stale.workstation.test/", kind: "tailnet" }],
          allowInsecure: true,
        });
        expect(staleLearned.changed).toBe(false);
        expect(staleLearned.document).toBe(afterRemove);

        // Learned-route report referencing a route whose credential was removed MUST also be ignored.
        const missingCredDoc = {
          ...afterRemove,
          credentials: afterRemove.credentials.filter((c) => c.connectionId !== "bearer:shared:b"),
        };
        const missingCredLearned = mergeLearnedRoutesInCatalog(missingCredDoc, {
          environmentId: sharedEnv,
          activeRoute: { target: regB.target, profile: Option.some(regB.profile) },
          reported: [{ httpBaseUrl: "https://learned-nocred.workstation.test/", kind: "tailnet" }],
          allowInsecure: true,
        });
        expect(missingCredLearned.changed).toBe(false);
        expect(missingCredLearned.document).toBe(missingCredDoc);

        // Valid live route B DOES merge learned routes while keeping sibling route C intact.
        const validLearned = mergeLearnedRoutesInCatalog(afterRemove, {
          environmentId: sharedEnv,
          activeRoute: { target: regB.target, profile: Option.some(regB.profile) },
          reported: [{ httpBaseUrl: "https://learned-valid.workstation.test/", kind: "tailnet" }],
          allowInsecure: true,
        });
        expect(validLearned.changed).toBe(true);
        expect(
          validLearned.document.targets.some(
            (t) =>
              t._tag === "BearerConnectionTarget" &&
              t.connectionId ===
                `learned:${sharedEnv}:https://learned-valid.workstation.test@bearer:shared:b`,
          ),
        ).toBe(true);
        expect(validLearned.document.credentials.map((c) => c.connectionId).toSorted()).toEqual([
          "bearer:shared:b",
          "bearer:shared:c",
        ]);

        // Removing Relay route also rejects late nabla-engine-connect learned-route reports.
        const withRelay = mergeRegistrationInCatalog(
          afterRemove,
          new RelayConnectionRegistration({
            target: new RelayConnectionTarget({
              environmentId: sharedEnv,
              label: "Shared Workstation",
            }),
          }),
        ).document;
        const relayRemoved = removeRouteFromCatalog(withRelay, sharedEnv, "relay");
        const staleRelayLearned = mergeLearnedRoutesInCatalog(relayRemoved, {
          environmentId: sharedEnv,
          activeRoute: {
            target: new RelayConnectionTarget({
              environmentId: sharedEnv,
              label: "Shared Workstation",
            }),
            profile: Option.none(),
          },
          reported: [{ httpBaseUrl: "https://learned-relay.workstation.test/", kind: "tailnet" }],
          allowInsecure: true,
        });
        expect(staleRelayLearned.changed).toBe(false);
        expect(staleRelayLearned.document).toBe(relayRemoved);
      }),
  );

  it.effect(
    "does not overwrite a sibling frame's valid commit during corrupt-catalog read recovery",
    () =>
      Effect.gen(function* () {
        vi.stubGlobal("window", {});
        const validTarget = new BearerConnectionTarget({
          environmentId: EnvironmentId.make("recovered-env"),
          label: "Recovered",
          connectionId: "conn-recovered",
        });
        const validRaw = encodeCatalog({ ...emptyCatalog, targets: [validTarget] });
        let currentRaw: string | null = "{corrupt-initial";
        let writes = 0;

        const backend: ConnectionStorage.CatalogBackend = {
          read: Effect.sync(() => {
            const seen = currentRaw;
            // Simulate a sibling frame committing a valid catalog right after our read saw corruption.
            currentRaw = validRaw;
            return seen;
          }),
          write: (raw) =>
            Effect.sync(() => {
              writes += 1;
              currentRaw = raw;
            }),
          update: (transform) =>
            Effect.sync(() => {
              const res = transform(currentRaw);
              if (res.skipWrite !== true) {
                writes += 1;
                currentRaw = res.nextRaw;
              }
              return res.value;
            }),
        };

        const store = yield* ConnectionStorage.makeCatalogStore(backend);
        const loaded = yield* store.read;
        expect(loaded.targets).toEqual([validTarget]);
        expect(writes).toBe(0);
        expect(decodeCatalog(currentRaw!).targets).toEqual([validTarget]);
      }),
  );
});
