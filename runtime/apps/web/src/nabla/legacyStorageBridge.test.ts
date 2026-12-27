import { describe, expect, it } from "vite-plus/test";

import indexHtml from "../../index.html?raw";
import {
  CUSTOM_THEMES_STORAGE_KEY,
  ENVIRONMENT_THEMES_STORAGE_KEY,
  THEME_APPEARANCE_MODE_STORAGE_KEY,
  THEME_FOLLOW_SYSTEM_STORAGE_KEY,
  THEME_HALVES_STORAGE_KEY,
} from "../themePalette";
import {
  LEGACY_CACHE_STORAGE_NAMES,
  LEGACY_INDEXED_DB_NAMES,
  LEGACY_STORAGE_BRIDGE_MARKER,
  LEGACY_STORAGE_RESET_KEYS,
  mapLegacyStorageKey,
  runLegacyStorageBridge,
} from "./legacyStorageBridge";

function createFakeStorage(
  initial: Record<string, string>,
  options: { readonly failOnKey?: string } = {},
) {
  const data = new Map(Object.entries(initial));
  return {
    data,
    storage: {
      get length() {
        return data.size;
      },
      key: (index: number) => Array.from(data.keys())[index] ?? null,
      getItem: (key: string) => data.get(key) ?? null,
      setItem: (key: string, value: string) => {
        if (key === options.failOnKey) throw new Error("QuotaExceededError");
        data.set(key, value);
      },
    },
  };
}

const inlineBridgeScript = (() => {
  const match = indexHtml.match(
    /<!-- Nabla: legacy storage bridge -->\s*<script data-nabla-storage-bridge>([\s\S]*?)<\/script>\s*<!-- \/Nabla: legacy storage bridge -->/,
  );
  if (!match?.[1]) {
    throw new Error("Could not find the inline legacy storage bridge in index.html");
  }
  return match[1];
})();

describe("legacyStorageBridge", () => {
  it("maps legacy storage prefixes and ignores unrelated keys", () => {
    expect(mapLegacyStorageKey("t3code:theme")).toBe("nabla-engine:theme");
    expect(mapLegacyStorageKey("t3code.sidebar")).toBe("nabla-engine.sidebar");
    expect(mapLegacyStorageKey("t3.lastEditor")).toBe("nabla-engine.lastEditor");
    expect(mapLegacyStorageKey("nabla-engine:theme")).toBeNull();
    expect(mapLegacyStorageKey("other:key")).toBeNull();
  });

  it("copies non-reset keys once, preserves old keys and existing new keys, and deletes legacy stores", () => {
    const { data, storage } = createFakeStorage({
      "t3code:theme": "grove",
      "t3code:composer-drafts:v1": '{"draft":"hello"}',
      "nabla-engine:composer-drafts:v1": '{"draft":"newer"}',
      "t3code.panelWidth": "320",
      "t3.editor": "vscode",
      "t3.backgroundActivity.clientId": "old-client-id",
      "t3code:analytics-device-id": "old-device-id",
      "t3code:snap-shot-setup-resume:v1": "old-resume",
      unrelated: "keep",
    });
    const deletedDbs: Array<string> = [];
    const deletedCaches: Array<string> = [];

    runLegacyStorageBridge({
      localStorage: storage,
      indexedDB: {
        deleteDatabase: (name: string) => {
          deletedDbs.push(name);
          return {} as IDBOpenDBRequest;
        },
      },
      caches: {
        delete: async (name: string) => {
          deletedCaches.push(name);
          return true;
        },
      },
    });

    expect(data.get(LEGACY_STORAGE_BRIDGE_MARKER)).toBe("1");
    expect(data.get("nabla-engine:theme")).toBe("grove");
    expect(data.get("t3code:theme")).toBe("grove");
    expect(data.get("nabla-engine:composer-drafts:v1")).toBe('{"draft":"newer"}');
    expect(data.get("nabla-engine.panelWidth")).toBe("320");
    expect(data.get("nabla-engine.editor")).toBe("vscode");
    for (const resetKey of LEGACY_STORAGE_RESET_KEYS) {
      expect(data.get(mapLegacyStorageKey(resetKey)!)).toBeUndefined();
    }
    expect(deletedDbs).toEqual([...LEGACY_INDEXED_DB_NAMES]);
    expect(deletedCaches).toEqual([...LEGACY_CACHE_STORAGE_NAMES]);

    // Second load sees the marker and does nothing.
    data.set("t3code:theme", "ember");
    deletedDbs.length = 0;
    runLegacyStorageBridge({
      localStorage: storage,
      indexedDB: {
        deleteDatabase: (name: string) => {
          deletedDbs.push(name);
          return {} as IDBOpenDBRequest;
        },
      },
    });
    expect(data.get("nabla-engine:theme")).toBe("grove");
    expect(deletedDbs).toEqual([]);
  });

  it("leaves the marker unset when setItem throws so the next load retries", () => {
    const { data, storage } = createFakeStorage(
      { "t3code:a": "1", "t3code:b": "2" },
      { failOnKey: "nabla-engine:a" },
    );
    runLegacyStorageBridge({ localStorage: storage });
    expect(data.get(LEGACY_STORAGE_BRIDGE_MARKER)).toBeUndefined();
    expect(data.get("nabla-engine:b")).toBe("2");
  });

  it("matches the inline bridge in index.html and precedes the theme boot script", () => {
    const bridgePos = indexHtml.indexOf("data-nabla-storage-bridge");
    const themeBootPos = indexHtml.indexOf("<script>");
    expect(bridgePos).toBeGreaterThan(-1);
    expect(themeBootPos).toBeGreaterThan(bridgePos);

    const { data, storage } = createFakeStorage({
      "t3code:theme": "ocean",
      "t3code:analytics-device-id": "skip-me",
      "t3.panel": "open",
    });
    const deletedDbs: Array<string> = [];
    const deletedCaches: Array<string> = [];
    const fakeWindow = {
      localStorage: storage,
      indexedDB: { deleteDatabase: (name: string) => deletedDbs.push(name) },
      caches: {
        delete: async (name: string) => {
          deletedCaches.push(name);
          return true;
        },
      },
    };
    new Function("window", inlineBridgeScript)(fakeWindow);

    expect(data.get(LEGACY_STORAGE_BRIDGE_MARKER)).toBe("1");
    expect(data.get("nabla-engine:theme")).toBe("ocean");
    expect(data.get("nabla-engine.panel")).toBe("open");
    expect(data.get("nabla-engine:analytics-device-id")).toBeUndefined();
    expect(deletedDbs).toEqual([...LEGACY_INDEXED_DB_NAMES]);
    expect(deletedCaches).toEqual([...LEGACY_CACHE_STORAGE_NAMES]);
  });

  it("catches SecurityError when window.localStorage access is restricted", () => {
    const securityError = () => {
      const error = new Error("Storage access denied");
      error.name = "SecurityError";
      return error;
    };
    const restrictedWindow = {};
    Object.defineProperty(restrictedWindow, "localStorage", {
      configurable: true,
      get() {
        throw securityError();
      },
    });
    const originalWindowDescriptor = Object.getOwnPropertyDescriptor(globalThis, "window");
    Object.defineProperty(globalThis, "window", {
      configurable: true,
      writable: true,
      value: restrictedWindow,
    });
    try {
      expect(() => runLegacyStorageBridge()).not.toThrow();
    } finally {
      if (originalWindowDescriptor) {
        Object.defineProperty(globalThis, "window", originalWindowDescriptor);
      } else {
        delete (globalThis as { window?: unknown }).window;
      }
    }
    expect(() => new Function("window", inlineBridgeScript)(restrictedWindow)).not.toThrow();

    // Restricted indexedDB / caches getters must not abort localStorage marker completion.
    const { data, storage } = createFakeStorage({});
    const partiallyRestrictedWindow = { localStorage: storage };
    for (const prop of ["indexedDB", "caches"] as const) {
      Object.defineProperty(partiallyRestrictedWindow, prop, {
        configurable: true,
        get() {
          throw securityError();
        },
      });
    }
    Object.defineProperty(globalThis, "window", {
      configurable: true,
      writable: true,
      value: partiallyRestrictedWindow,
    });
    try {
      expect(() => runLegacyStorageBridge()).not.toThrow();
    } finally {
      if (originalWindowDescriptor) {
        Object.defineProperty(globalThis, "window", originalWindowDescriptor);
      } else {
        delete (globalThis as { window?: unknown }).window;
      }
    }
    expect(data.get(LEGACY_STORAGE_BRIDGE_MARKER)).toBe("1");
  });

  it("keeps index.html first-paint theme keys aligned with themePalette store keys", () => {
    for (const key of [
      CUSTOM_THEMES_STORAGE_KEY,
      ENVIRONMENT_THEMES_STORAGE_KEY,
      THEME_FOLLOW_SYSTEM_STORAGE_KEY,
      THEME_APPEARANCE_MODE_STORAGE_KEY,
      THEME_HALVES_STORAGE_KEY,
    ]) {
      expect(indexHtml).toContain(`"${key}"`);
    }
  });
});
