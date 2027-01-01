import { describe, expect, it } from "vite-plus/test";

import {
  readNablaProjectCreated,
  readNablaProjects,
  readNablaProjectSourcesState,
  readNablaViewsBadges,
} from "./payloads";

describe("what Nabla hands its native runtime", () => {
  it("takes a project Nabla made from the Sources, with its folder, strictly", () => {
    const created = { projectId: " proj_1 ", workspaceRoot: "/home/me/app" };
    expect(readNablaProjectCreated(created)).toEqual({
      projectId: "proj_1",
      workspaceRoot: "/home/me/app",
    });
    expect(readNablaProjectCreated({ ...created, workspaceRoot: "C:\\Users\\me\\app" })).toEqual({
      projectId: "proj_1",
      workspaceRoot: "C:\\Users\\me\\app",
    });
    expect(readNablaProjectCreated({ projectId: "proj_1" })).toEqual({
      projectId: "proj_1",
      workspaceRoot: null,
    });
    expect(readNablaProjectCreated({ ...created, requestId: "project-add-7" })).toEqual({
      projectId: "proj_1",
      workspaceRoot: "/home/me/app",
      requestId: "project-add-7",
    });
    for (const bad of [
      { ...created, projectId: "" },
      { ...created, projectId: 7 },
      { ...created, projectId: "x".repeat(257) },
      { ...created, projectId: "proj\n1" },
      { ...created, workspaceRoot: "app" },
      { ...created, workspaceRoot: "\\\\server\\share\\app" },
      { ...created, workspaceRoot: "/home/me/app\u0000" },
      { ...created, workspaceRoot: null },
      { ...created, requestId: "" },
      { ...created, requestId: " padded " },
      { ...created, requestId: "x".repeat(129) },
      { ...created, requestId: "req\n1" },
      { ...created, requestId: 7 },
      { ...created, requestId: undefined },
      { ...created, source: "local" },
      null,
      "proj_1",
    ]) {
      expect(readNablaProjectCreated(bad), JSON.stringify(bad)).toBeNull();
    }
  });

  it("reads Nabla's projects, leaving out a row the engine could not use", () => {
    const shop = { projectId: "p1", name: "Shop", folders: ["C:\\work\\shop", "/copies/shop"] };
    expect(readNablaProjects([{ ...shop, brief: "Sells mugs" }])).toEqual([shop]);
    expect(readNablaProjects([])).toEqual([]);
    // Folders that are no workspace are dropped, and a project left without one with them.
    expect(
      readNablaProjects([{ ...shop, folders: ["shop", "\\\\server\\shop", "/shop", 7] }]),
    ).toEqual([{ ...shop, folders: ["/shop"] }]);
    for (const bad of [
      { ...shop, projectId: "" },
      { ...shop, projectId: 7 },
      { ...shop, name: "" },
      { ...shop, name: " Shop" },
      { ...shop, name: "x".repeat(81) },
      { ...shop, name: "Shop\u202e" },
      { ...shop, folders: [] },
      { ...shop, folders: "C:\\work\\shop" },
      null,
      "p1",
    ]) {
      expect(readNablaProjects([bad, shop]), JSON.stringify(bad)).toEqual([shop]);
    }
    // 80 characters, counted as a person sees them.
    expect(readNablaProjects([{ ...shop, name: "🥐".repeat(80) }])).toHaveLength(1);
    for (const value of [null, undefined, {}, "p1"]) expect(readNablaProjects(value)).toBeNull();
  });

  it("reads the Inbox count and Tasks' live flag strictly", () => {
    const badges = (count: unknown, live: unknown) => ({ inbox: { count }, tasks: { live } });
    expect(readNablaViewsBadges(badges(3, true))).toStrictEqual({
      inbox: { count: 3 },
      tasks: { live: true },
    });
    // The bounds Nabla clamps to, then shapes that are dropped whole.
    expect(readNablaViewsBadges(badges(0, false))).toEqual(badges(0, false));
    expect(readNablaViewsBadges(badges(9999, false))).toEqual(badges(9999, false));
    for (const count of [-1, 10_000, 1.5, Number.NaN, Number.POSITIVE_INFINITY, "3", null]) {
      expect(readNablaViewsBadges(badges(count, true)), String(count)).toBeNull();
    }
    for (const live of ["true", 1, null, undefined]) {
      expect(readNablaViewsBadges(badges(3, live)), String(live)).toBeNull();
    }
    for (const value of [
      { inbox: { count: 3 } },
      { tasks: { live: true } },
      { inbox: 3, tasks: { live: true } },
      { inbox: { count: 3 }, tasks: true },
      null,
    ]) {
      expect(readNablaViewsBadges(value), JSON.stringify(value)).toBeNull();
    }
    // Unread news is a mark of its own (D900). Only `true` sets it.
    const news = (unread: unknown) => ({ inbox: { count: 0, unread }, tasks: { live: false } });
    expect(readNablaViewsBadges(news(true))).toStrictEqual(news(true));
    for (const unread of [false, 2, "true", null, undefined]) {
      expect(readNablaViewsBadges(news(unread)), String(unread)).toStrictEqual(badges(0, false));
    }
    // Fields the contract does not name are dropped.
    expect(
      readNablaViewsBadges({
        active: "inbox",
        inbox: { count: 3, reports: 2 },
        tasks: { live: true, runs: 4 },
      }),
    ).toStrictEqual({ inbox: { count: 3 }, tasks: { live: true } });
  });

  it("reads whether Nabla can add a project from GitHub, and nothing else", () => {
    expect(readNablaProjectSourcesState({ githubReady: true })).toStrictEqual({
      githubReady: true,
    });
    expect(readNablaProjectSourcesState({ githubReady: false, extra: 1 })).toStrictEqual({
      githubReady: false,
    });
    for (const value of [null, {}, { githubReady: "yes" }, { githubReady: 1 }, [true]]) {
      expect(readNablaProjectSourcesState(value), JSON.stringify(value)).toBeNull();
    }
  });
});
