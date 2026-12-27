import { EnvironmentId } from "@nabla-engine/contracts";
import { afterEach, beforeEach, expect, it, vi } from "vite-plus/test";

import { readRememberedPrimary, rememberPrimary } from "./rememberedPrimary";

const ADDRESS = {
  httpBaseUrl: "http://127.0.0.1:47220/api/runtime/",
  wsBaseUrl: "ws://127.0.0.1:47220/api/runtime/",
};
const PRIMARY = { environmentId: EnvironmentId.make("env-a"), label: "Studio PC" };

function installStorage(overrides: Partial<Storage> = {}) {
  const values = new Map<string, string>();
  const storage = {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: vi.fn((key: string, value: string) => void values.set(key, value)),
    ...overrides,
  };
  vi.stubGlobal("window", { localStorage: storage });
  return { values, storage };
}

let stored: ReturnType<typeof installStorage>;
beforeEach(() => {
  stored = installStorage();
});
afterEach(() => {
  vi.unstubAllGlobals();
});

it("remembers the engine that answered at an address, and nothing for another address", () => {
  expect(readRememberedPrimary(ADDRESS)).toBeNull();
  expect(rememberPrimary(ADDRESS, PRIMARY)).toBe(true);
  expect(readRememberedPrimary(ADDRESS)).toEqual(PRIMARY);
  expect(
    readRememberedPrimary({ ...ADDRESS, httpBaseUrl: "http://127.0.0.1:8000/api/runtime/" }),
  ).toBeNull();
  expect(
    readRememberedPrimary({ ...ADDRESS, wsBaseUrl: "ws://127.0.0.1:8000/api/runtime/" }),
  ).toBeNull();
});

it("writes only what changed, and only the address, the id and the name", () => {
  rememberPrimary(ADDRESS, PRIMARY);
  expect(rememberPrimary(ADDRESS, PRIMARY)).toBe(true);
  expect(stored.storage.setItem).toHaveBeenCalledOnce();

  expect(rememberPrimary(ADDRESS, { ...PRIMARY, label: "Laptop" })).toBe(true);
  expect(stored.storage.setItem).toHaveBeenCalledTimes(2);
  expect([...stored.values.values()].map((value) => JSON.parse(value) as unknown)).toEqual([
    { ...ADDRESS, environmentId: "env-a", label: "Laptop" },
  ]);
});

it.each([
  ["not JSON", "{"],
  ["another shape", JSON.stringify("env-a")],
  ["no id", JSON.stringify({ ...ADDRESS, label: "Studio PC" })],
  ["an empty id", JSON.stringify({ ...ADDRESS, environmentId: "", label: "Studio PC" })],
  ["a name that is no text", JSON.stringify({ ...ADDRESS, environmentId: "env-a", label: 7 })],
])("remembers nothing from a record that holds %s", (_what, record) => {
  rememberPrimary(ADDRESS, PRIMARY);
  const key = [...stored.values.keys()][0]!;
  stored.values.set(key, record);
  expect(readRememberedPrimary(ADDRESS)).toBeNull();
});

it("reports a record it could not keep", () => {
  installStorage({
    setItem: () => {
      throw new Error("full");
    },
  });
  expect(rememberPrimary(ADDRESS, PRIMARY)).toBe(false);

  installStorage({
    getItem: () => {
      throw new Error("blocked");
    },
  });
  expect(readRememberedPrimary(ADDRESS)).toBeNull();
  expect(rememberPrimary(ADDRESS, PRIMARY)).toBe(false);
});
