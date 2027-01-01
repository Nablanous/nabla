import type { AnyRouter } from "@tanstack/react-router";
import { describe, expect, it } from "vite-plus/test";

import { nablaViewPaletteItems } from "./nablaViewPaletteItems";
import {
  inboxCountLabel,
  nablaViewOfMatches,
  readNablaViews,
  reportShownView,
  routerViewSource,
  setNablaViews,
} from "./nablaViews";

const matches = (...routeIds: ReadonlyArray<string>) => routeIds.map((routeId) => ({ routeId }));

describe("Nabla views", () => {
  it("knows its two pages from the route the router committed and nothing else", () => {
    expect(nablaViewOfMatches(matches("__root__", "/_chat", "/_chat/nabla/inbox"))).toBe("inbox");
    expect(nablaViewOfMatches(matches("__root__", "/_chat", "/_chat/nabla/tasks"))).toBe("tasks");
    for (const routeIds of [
      [],
      ["__root__"],
      ["__root__", "/_chat"],
      ["__root__", "/_chat", "/_chat/$environmentId/$threadId"],
      ["__root__", "/_chat", "/_chat/settings", "/_chat/settings/general"],
      ["__root__", "/_chat", "/_chat/pull-requests"],
      // Only the page itself counts, never a route above it.
      ["__root__", "/_chat", "/_chat/nabla/inbox", "/_chat/settings"],
    ]) {
      expect(nablaViewOfMatches(matches(...routeIds)), routeIds.join(" > ")).toBeNull();
    }
  });

  it("reports the page the router committed, not the location a navigation is still loading", () => {
    const router = {
      state: {
        location: { pathname: "/nabla/inbox" },
        matches: matches("__root__", "/_chat", "/_chat/$environmentId/$threadId"),
      },
    } as unknown as AnyRouter;
    const route = routerViewSource(router);
    expect(route.current()).toBeNull();

    (router.state as { matches: unknown }).matches = matches(
      "__root__",
      "/_chat",
      "/_chat/nabla/inbox",
    );
    expect(route.current()).toBe("inbox");
  });

  it("shows no Inbox count at 0 and caps it at 99+", () => {
    expect(inboxCountLabel(0)).toBeNull();
    expect(inboxCountLabel(1)).toBe("1");
    expect(inboxCountLabel(99)).toBe("99");
    expect(inboxCountLabel(100)).toBe("99+");
    expect(inboxCountLabel(9999)).toBe("99+");
  });

  it("tells Nabla the page on screen at once, then only when it changes, until stopped", () => {
    const listeners = new Set<() => void>();
    const router = {
      state: { matches: matches("__root__", "/_chat", "/_chat/$environmentId/$threadId") },
      subscribe: (_event: string, listener: () => void) => {
        listeners.add(listener);
        return () => void listeners.delete(listener);
      },
    } as unknown as AnyRouter;
    const resolve = (...routeIds: ReadonlyArray<string>) => {
      (router.state as { matches: unknown }).matches = matches(...routeIds);
      for (const listener of listeners) listener();
    };
    const reported: Array<string | null> = [];
    const stop = reportShownView(router, (view) => void reported.push(view));
    resolve("__root__", "/_chat", "/_chat/nabla/inbox");
    resolve("__root__", "/_chat", "/_chat/nabla/inbox");
    resolve("__root__", "/_chat", "/_chat/settings", "/_chat/settings/general");
    stop();
    resolve("__root__", "/_chat", "/_chat/nabla/tasks");
    expect(reported).toEqual([null, "inbox", null]);
  });

  it("offers Inbox and Tasks in the command palette only while the rows exist", async () => {
    expect(nablaViewPaletteItems(null, async () => undefined)).toEqual([]);
    const opened: Array<string> = [];
    const items = nablaViewPaletteItems(
      { inbox: { count: 0 }, tasks: { live: false } },
      async (view) => void opened.push(view),
    );
    expect(items.map((item) => item.title)).toEqual(["Open Inbox", "Open Tasks"]);
    for (const item of items) await item.run();
    expect(opened).toEqual(["inbox", "tasks"]);

    const shellOpened: Array<unknown> = [];
    const agentOpened: Array<string> = [];
    const embeddedItems = nablaViewPaletteItems(
      { inbox: { count: 1 }, tasks: { live: true } },
      async (view) => void opened.push(view),
      {
        embedded: true,
        openShell: (request) => {
          shellOpened.push(request);
          return true;
        },
        openAgent: (agentId) => {
          agentOpened.push(agentId);
        },
        delAvailable: true,
      },
    );
    expect(embeddedItems.map((item) => item.title)).toEqual([
      "Open Inbox",
      "Open Tasks",
      "Open Agent Hub",
      "Open Routines",
      "Open Studio",
      "Open Workspace",
      "Open Spend & Cost Gate",
      "Open Memory Settings",
      "Open Usage",
      "Open Approvals Settings",
      "Open Computers Settings",
      "Open API Keys Settings",
      "Open Agent Access Settings",
      "Chat with Del",
    ]);
    for (const item of embeddedItems.slice(2)) await item.run();
    expect(shellOpened).toEqual([
      { place: "agents" },
      { place: "routines" },
      { place: "studio" },
      { place: "workspace" },
      { place: "settings", section: "spend" },
      { place: "settings", section: "memory" },
      { place: "usage" },
      { place: "settings", section: "approvals" },
      { place: "settings", section: "connect" },
      { place: "settings", section: "api-keys" },
      { place: "settings", section: "agent-access" },
    ]);
    expect(agentOpened).toEqual(["del"]);
    // An engine without Del (D707) offers no Chat with Del.
    const withoutDel = nablaViewPaletteItems(null, async () => undefined, {
      embedded: true,
      openShell: () => true,
      openAgent: () => undefined,
      delAvailable: false,
    });
    expect(withoutDel.map((item) => item.value)).not.toContain("action:nabla-open-del");
  });

  it("holds Nabla's last word on its views", () => {
    setNablaViews(null);
    expect(readNablaViews()).toBeNull();

    const views = { inbox: { count: 4 }, tasks: { live: true } };
    setNablaViews(views);
    // The same values are no change, so the rows do not render again.
    setNablaViews({ inbox: { count: 4 }, tasks: { live: true } });
    expect(readNablaViews()).toBe(views);
    setNablaViews({ inbox: { count: 5 }, tasks: { live: true } });
    expect(readNablaViews()).toEqual({ inbox: { count: 5 }, tasks: { live: true } });
    setNablaViews({ inbox: { count: 5, unread: true }, tasks: { live: true } });
    expect(readNablaViews()?.inbox.unread).toBe(true);

    setNablaViews(null);
    expect(readNablaViews()).toBeNull();
  });
});
