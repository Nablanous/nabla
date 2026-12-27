import { EnvironmentId } from "@nabla-engine/contracts";
import { afterEach, beforeEach, expect, it, vi } from "vite-plus/test";

vi.hoisted(() => vi.stubEnv("VITE_NABLA_NATIVE", "true"));

const ENGINE = EnvironmentId.make("engine-a");
const FOLDER = "C:\\Users\\someone\\notes";

let storageFull: boolean;
beforeEach(() => {
  const values = new Map<string, string>();
  storageFull = false;
  vi.stubGlobal("window", {
    localStorage: {
      getItem: (key: string) => values.get(key) ?? null,
      setItem: (key: string, value: string) => {
        if (storageFull) throw new Error("full");
        values.set(key, value);
      },
    },
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
});

/** The chat's module as a new page reads it. */
const nextPage = () => {
  vi.resetModules();
  return import("../../components/ChatView.logic");
};

it("knows a folder without a repository on the next page, until it has one", async () => {
  const first = await nextPage();
  expect(first.recallCheckoutIsRepo(ENGINE, FOLDER)).toBeUndefined();
  first.rememberCheckoutIsRepo(ENGINE, FOLDER, false);
  first.rememberCheckoutIsRepo(ENGINE, "C:\\code\\app", true);

  const second = await nextPage();
  expect(second.recallCheckoutIsRepo(ENGINE, FOLDER)).toBe(false);
  // A repository is what the composer assumes anyway, so only the exceptions are kept.
  expect(second.recallCheckoutIsRepo(ENGINE, "C:\\code\\app")).toBeUndefined();
  second.rememberCheckoutIsRepo(ENGINE, FOLDER, true);

  const third = await nextPage();
  expect(third.recallCheckoutIsRepo(ENGINE, FOLDER)).toBeUndefined();
});

it("keeps the latest hundred folders, and works on where nothing can be kept", async () => {
  const page = await nextPage();
  for (let n = 0; n <= 100; n += 1) page.rememberCheckoutIsRepo(ENGINE, `folder-${n}`, false);
  const next = await nextPage();
  expect(next.recallCheckoutIsRepo(ENGINE, "folder-0")).toBeUndefined();
  expect(next.recallCheckoutIsRepo(ENGINE, "folder-1")).toBe(false);
  expect(next.recallCheckoutIsRepo(ENGINE, "folder-100")).toBe(false);

  storageFull = true;
  next.rememberCheckoutIsRepo(ENGINE, FOLDER, false);
  expect(next.recallCheckoutIsRepo(ENGINE, FOLDER)).toBe(false);
});
