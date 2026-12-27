import { SourceControlProviderKind } from "@nabla-engine/contracts";
import { describe, expect, it, vi } from "vite-plus/test";

import type {
  CommandPaletteActionItem,
  CommandPaletteGroup,
} from "../components/CommandPalette.logic";
import {
  NABLA_GITHUB_SETUP_HINT,
  findCreatedProject,
  nablaSourceReadiness,
  routeNablaProjectSources,
} from "./nablaProjectSources";

const ENV = "environment:local";

const row = (value: string, disabled = false): CommandPaletteActionItem => ({
  kind: "action",
  value,
  searchTerms: [],
  title: value,
  icon: null,
  keepOpen: true,
  ...(disabled ? { disabled: true } : {}),
  run: async () => {
    throw new Error(`The engine's own flow ran for ${value}.`);
  },
});

describe("routeNablaProjectSources", () => {
  it("routes each Source Nabla offers to Nabla and drops the hosts it does not", async () => {
    const sources: CommandPaletteGroup = {
      value: `sources:${ENV}`,
      label: "Sources",
      items: [
        row(`action:add-project:${ENV}:new`),
        row(`action:add-project:${ENV}:local`),
        row(`action:add-project:${ENV}:url`),
        row(`action:add-project:${ENV}:github`),
        row(`action:add-project:${ENV}:gitlab`),
        row(`action:add-project:${ENV}:bitbucket:not-ready`, true),
        row(`action:add-project:${ENV}:github:not-ready`, true),
      ],
    };
    const other: CommandPaletteGroup = {
      value: "environments",
      label: "Environments",
      items: [row(`action:add-project:environment:${ENV}`)],
    };
    const route = vi.fn();
    const [routed, untouched] = routeNablaProjectSources([sources, other], route);

    expect(untouched).toBe(other);
    expect(routed!.value).toBe(`nabla-sources:${ENV}`);
    expect(routed!.label).toBe("Sources");
    expect(routed!.items.map((item) => item.value)).toEqual([
      `action:add-project:${ENV}:new`,
      `action:add-project:${ENV}:local`,
      `action:add-project:${ENV}:url`,
      `action:add-project:${ENV}:github`,
      `action:add-project:${ENV}:github:not-ready`,
    ]);
    for (const item of routed!.items.slice(0, 4)) {
      expect(item.kind === "action" && item.keepOpen).toBe(false);
      if (item.kind === "action") await item.run();
    }
    expect(route.mock.calls.map(([source]) => source)).toEqual(["new", "local", "url", "github"]);
    // A source that is not ready stays the engine's disabled row with its Setup Required button.
    expect(routed!.items[4]).toBe(sources.items[6]);
  });
});

describe("nablaSourceReadiness", () => {
  it("takes GitHub's readiness from Nabla, not the engine's scan, and leaves other hosts alone", () => {
    const hint = "Provider status unavailable.";
    const engine = vi.fn((_source: string) => ({ ready: false, hint }));
    const github = SourceControlProviderKind.make("github");
    // Until Nabla says, and when it says ready, the GitHub row is the routed one.
    for (const state of [null, { githubReady: true }]) {
      expect(nablaSourceReadiness(engine, state)(github)).toEqual({ ready: true, hint: null });
    }
    expect(nablaSourceReadiness(engine, { githubReady: false })(github)).toEqual({
      ready: false,
      hint: NABLA_GITHUB_SETUP_HINT,
    });
    expect(engine).not.toHaveBeenCalled();
    const gitlab = SourceControlProviderKind.make("gitlab");
    expect(nablaSourceReadiness(engine, { githubReady: true })(gitlab)).toEqual({
      ready: false,
      hint,
    });
  });
});

describe("findCreatedProject", () => {
  const project = (id: string, workspaceRoot: string, environmentId = ENV) => ({
    id,
    workspaceRoot,
    environmentId,
  });

  it("finds the engine's project by the id Nabla sent, else by its folder, on this engine only", () => {
    const projects = [
      project("elsewhere", "/home/me/app", "environment:remote"),
      project("by-folder", "/home/me/app/"),
      project("proj_1", "/home/me/other"),
    ];
    expect(
      findCreatedProject(projects, ENV, { projectId: "proj_1", workspaceRoot: "/home/me/app" })?.id,
    ).toBe("proj_1");
    expect(
      findCreatedProject(projects, ENV, { projectId: "nabla-id", workspaceRoot: "/home/me/app" })
        ?.id,
    ).toBe("by-folder");
    expect(
      findCreatedProject(projects, ENV, { projectId: "nabla-id", workspaceRoot: null }),
    ).toBeUndefined();
  });
});
