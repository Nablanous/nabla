import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";

import {
  followNablaChannels,
  isNablaChannelId,
  type NablaChannel,
  readNablaChannels,
  readNablaChannelsPayload,
  setNablaChannels,
  shownNablaChannels,
} from "./nablaChannels";

const channel = (id: string, more: Partial<NablaChannel> = {}): NablaChannel => ({
  id,
  name: id,
  organization: null,
  unread: false,
  ...more,
});

describe("readNablaChannelsPayload", () => {
  it("keeps the host's order and drops what names no channel", () => {
    expect(
      readNablaChannelsPayload([
        { id: "c1dfe76fda32e382", name: "  web  ", organization: "Acme", unread: true },
        { id: "a1", name: "app" },
        { id: "a1", name: "app again" },
        { id: "../a2", name: "not an id" },
        { id: "a3", name: " " },
        { id: "a4" },
        null,
        "a5",
      ]),
    ).toEqual([
      { id: "c1dfe76fda32e382", name: "web", organization: "Acme", unread: true },
      { id: "a1", name: "app", organization: null, unread: false },
    ]);
  });

  it.each([null, undefined, {}, "channels"])("reads %s as no channels", (raw) => {
    expect(readNablaChannelsPayload(raw)).toEqual([]);
  });
});

describe("isNablaChannelId", () => {
  it.each(["c1dfe76fda32e382", "prj_1-a", "a"])("takes %s", (id) => {
    expect(isNablaChannelId(id)).toBe(true);
  });
  it.each(["", "-a", "a/b", "a b", "a".repeat(81), 3, null])("refuses %s", (id) => {
    expect(isNablaChannelId(id)).toBe(false);
  });
});

describe("shownNablaChannels", () => {
  const many = Array.from({ length: 9 }, (_, index) => channel(`c${index}`));

  it("shows every channel while the row for the rest would open one at most", () => {
    expect(shownNablaChannels(many.slice(0, 6), null)).toHaveLength(6);
  });

  it("shows the first five, and past them the ones with news and the one on screen", () => {
    const rows = many.map((row) => (row.id === "c6" ? { ...row, unread: true } : row));
    expect(shownNablaChannels(rows, "c8").map((row) => row.id)).toEqual([
      "c0",
      "c1",
      "c2",
      "c3",
      "c4",
      "c6",
      "c8",
    ]);
  });
});

describe("followNablaChannels", () => {
  const web = channel("web", { name: "Web", organization: "Acme", unread: true });
  const ops = channel("ops", { name: "Ops" });
  const kept = new Map<string, string>();

  beforeEach(() => {
    kept.clear();
    vi.stubGlobal("window", {
      localStorage: {
        getItem: (key: string) => kept.get(key) ?? null,
        setItem: (key: string, value: string) => void kept.set(key, value),
        removeItem: (key: string) => void kept.delete(key),
      },
    });
  });
  afterEach(() => {
    setNablaChannels([]);
    vi.unstubAllGlobals();
  });

  /** A page that starts with nothing drawn yet, over a host that says `value`. */
  function start(value: unknown, engineId: string | null = "env-1") {
    setNablaChannels([]);
    let listener = () => {};
    const page = { value, engineId };
    const again = followNablaChannels(
      {
        current: () => page.value,
        subscribe: (next) => {
          listener = next;
          return () => {};
        },
      },
      () => page.engineId,
    );
    return {
      says: (next: unknown) => {
        page.value = next;
        listener();
      },
      reaches: (next: string) => {
        page.engineId = next;
        again();
      },
    };
  }

  it("shows the last rows from the start until the host knows its own", () => {
    start(null).says([web, ops]);
    const host = start(null);
    expect(readNablaChannels()).toEqual([web, ops]);
    host.says([ops]);
    expect(readNablaChannels()).toEqual([ops]);
    host.says(null);
    expect(readNablaChannels()).toEqual([ops]);
  });

  it("drops the last rows once the host says there are no channels", () => {
    start(null).says([web]);
    const host = start(null);
    host.says([]);
    expect(readNablaChannels()).toEqual([]);
    expect(kept.size).toBe(0);
  });

  it("shows no rows of another engine, and keeps its own once its id is known", () => {
    start(null).says([web]);
    expect(start(null, "env-2") && readNablaChannels()).toEqual([]);
    const host = start([ops], null);
    expect(readNablaChannels()).toEqual([ops]);
    host.reaches("env-2");
    start(null, "env-2");
    expect(readNablaChannels()).toEqual([ops]);
  });

  it("does without a storage that is blocked or holds something else", () => {
    kept.set("nabla-engine:nabla-channels:v1", "{");
    start(null);
    expect(readNablaChannels()).toEqual([]);
    vi.stubGlobal("window", {});
    start([web]);
    expect(readNablaChannels()).toEqual([web]);
  });
});
