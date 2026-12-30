import { describe, expect, it } from "vite-plus/test";

import routeTreeSource from "../routeTree.gen.ts?raw";
import {
  NABLA_PROJECT_SOURCES,
  NABLA_SETTINGS_SECTIONS,
  nablaPlaceForSettingsPath,
  providerRecoveryAgents,
  providerRecoveryTarget,
  readNablaOpenMessage,
} from "./nablaOpen";

describe("nabla:open", () => {
  it("reads old team destinations without relaxing the id check", () => {
    expect(readNablaOpenMessage({ type: "nabla:open", place: "squads", squadId: "demo" })).toEqual({
      type: "nabla:open",
      place: "teams",
      teamId: "demo",
    });
    expect(
      readNablaOpenMessage({ type: "nabla:open", place: "studio", squadId: "../x" }),
    ).toBeNull();
  });
  it("keeps the provider route scoped to the failing environment and instance", () => {
    const target = { environmentId: "local", instanceId: "hub-work" };
    expect(providerRecoveryTarget("/settings/providers", target)).toEqual(target);
    expect(
      providerRecoveryTarget("/settings/providers", { ...target, providerDriver: "codex" }),
    ).toEqual({ ...target, driver: "codex" });
    expect(
      providerRecoveryTarget("/settings/providers", { ...target, instanceId: "../work" }),
    ).toBeNull();
    expect(providerRecoveryTarget("/settings/providers", {})).toBeNull();
    expect(providerRecoveryTarget("/settings/providers", { instanceId: "codex" })).toBeNull();
    expect(providerRecoveryTarget("/settings/general", target)).toBeNull();
    expect(
      providerRecoveryTarget("/settings/providers", { ...target, environmentId: " " }),
    ).toBeNull();
  });

  it("matches registered accounts by instance and driver, never by name", () => {
    const work = { agentId: "work", name: "Codex", instanceId: "hub-work", driver: "codex" };
    const sameName = { ...work, agentId: "personal", instanceId: "codex" };
    const list = { installed: [sameName, work], agents: [] };
    expect(providerRecoveryAgents(work.instanceId, "codex", list)).toEqual([work]);
    expect(providerRecoveryAgents(work.instanceId, "claudeAgent", list)).toEqual([]);
    expect(providerRecoveryAgents("hub-other", "codex", list)).toEqual([]);
    const other = { ...work, agentId: "shared", name: "Shared" };
    expect(
      providerRecoveryAgents(work.instanceId, "codex", { ...list, installed: [work, other] }),
    ).toEqual([work, other]);
    const agent = {
      agentId: "writer",
      name: "Writer",
      instanceId: "nabla-writer",
      baseDriver: "codex",
    };
    expect(providerRecoveryAgents(agent.instanceId, "codex", { ...list, agents: [agent] })).toEqual(
      [agent],
    );
  });

  it("takes exactly the allowed places, each with only its own optional fields", () => {
    for (const message of [
      { type: "nabla:open", place: "settings" },
      { type: "nabla:open", place: "settings", section: "new-threads" },
      { type: "nabla:open", place: "agents" },
      { type: "nabla:open", place: "agents", providers: true },
      { type: "nabla:open", place: "agents", agentId: "code_reviewer" },
      { type: "nabla:open", place: "agents", agentId: "codex", signIn: true },
      { type: "nabla:open", place: "agents", agentId: "codex", signIn: true, environmentId: "e-2" },
      { type: "nabla:open", place: "agents", agentId: "codex", update: true },
      { type: "nabla:open", place: "usage" },
      { type: "nabla:open", place: "routines" },
      { type: "nabla:open", place: "routines", routineId: "morning-check" },
      { type: "nabla:open", place: "runs" },
      { type: "nabla:open", place: "runs", runId: "run_20261223-a1" },
      { type: "nabla:open", place: "studio" },
      { type: "nabla:open", place: "studio", teamId: "bracket_flow" },
      { type: "nabla:open", place: "teams", teamId: "브래킷-팀" },
      { type: "nabla:open", place: "workspace" },
      { type: "nabla:open", place: "workspace", action: "create-project" },
      ...NABLA_PROJECT_SOURCES.map((source) => ({
        type: "nabla:open",
        place: "workspace",
        action: "create-project",
        source,
      })),
      {
        type: "nabla:open",
        place: "workspace",
        action: "create-project",
        source: "local",
        requestId: "project-add-1",
      },
    ]) {
      expect(readNablaOpenMessage(message), JSON.stringify(message)).toEqual(message);
    }
    for (const section of NABLA_SETTINGS_SECTIONS) {
      expect(readNablaOpenMessage({ type: "nabla:open", place: "settings", section })).not.toBe(
        null,
      );
    }
  });

  it("refuses the whole message for any other shape, key or value", () => {
    for (const data of [
      null,
      "nabla:open",
      ["nabla:open"],
      { type: "nabla:open" },
      { type: "nabla:opened", place: "usage" },
      { type: "nabla:open", place: "unknown" },
      { type: "nabla:open", place: "routines", section: "chat" },
      { type: "nabla:open", place: "studio", section: "chat" },
      { type: "nabla:open", place: "Settings" },
      // Another place's field, or a field no place has.
      { type: "nabla:open", place: "usage", section: "chat" },
      { type: "nabla:open", place: "settings", agentId: "del" },
      { type: "nabla:open", place: "agents", action: "create-project" },
      { type: "nabla:open", place: "agents", providers: false },
      { type: "nabla:open", place: "agents", providers: true, agentId: "codex" },
      { type: "nabla:open", place: "agents", signIn: true },
      { type: "nabla:open", place: "agents", agentId: "codex", signIn: false },
      { type: "nabla:open", place: "agents", agentId: "../x", signIn: true },
      { type: "nabla:open", place: "agents", update: true },
      { type: "nabla:open", place: "agents", agentId: "codex", update: "now" },
      { type: "nabla:open", place: "agents", agentId: "codex", signIn: true, update: true },
      { type: "nabla:open", place: "teams", teamId: "demo", signIn: true },
      // Another computer is only asked for a sign-in.
      { type: "nabla:open", place: "agents", environmentId: "e-2" },
      { type: "nabla:open", place: "agents", agentId: "codex", environmentId: "e-2" },
      { type: "nabla:open", place: "agents", agentId: "codex", update: true, environmentId: "e-2" },
      { type: "nabla:open", place: "agents", agentId: "codex", signIn: true, environmentId: "" },
      { type: "nabla:open", place: "agents", agentId: "codex", signIn: true, environmentId: " e" },
      { type: "nabla:open", place: "agents", agentId: "codex", signIn: true, environmentId: 2 },
      { type: "nabla:open", place: "settings", section: "chat", environmentId: "e-2" },
      { type: "nabla:open", place: "workspace", section: "chat" },
      { type: "nabla:open", place: "settings", section: "chat", href: "https://example.com" },
      // Values outside the closed lists.
      { type: "nabla:open", place: "settings", section: "general" },
      { type: "nabla:open", place: "settings", section: "" },
      { type: "nabla:open", place: "settings", section: null },
      { type: "nabla:open", place: "settings", section: "__proto__" },
      { type: "nabla:open", place: "agents", agentId: "Del" },
      { type: "nabla:open", place: "agents", agentId: "../del" },
      { type: "nabla:open", place: "agents", agentId: "a".repeat(33) },
      { type: "nabla:open", place: "agents", agentId: 7 },
      { type: "nabla:open", place: "teams", teamId: "../team" },
      { type: "nabla:open", place: "studio", teamId: "" },
      { type: "nabla:open", place: "runs", runId: "../run" },
      { type: "nabla:open", place: "runs", teamId: "bracket" },
      { type: "nabla:open", place: "routines", routineId: "../x" },
      { type: "nabla:open", place: "routines", routineId: "a".repeat(65) },
      { type: "nabla:open", place: "routines", runId: "run_20261223-a1" },
      { type: "nabla:open", place: "agents", teamId: "team" },
      { type: "nabla:open", place: "workspace", action: "add-project" },
      { type: "nabla:open", place: "workspace", action: "delete-project" },
      // A source opens Create project on it, so it needs that action and a source Nabla offers.
      { type: "nabla:open", place: "workspace", source: "local" },
      { type: "nabla:open", place: "workspace", action: "create-project", source: "gitlab" },
      { type: "nabla:open", place: "workspace", action: "create-project", source: "Local" },
      { type: "nabla:open", place: "workspace", action: "create-project", source: null },
      { type: "nabla:open", place: "workspace", action: "create-project", requestId: "" },
      { type: "nabla:open", place: "workspace", action: "create-project", requestId: " padded " },
      {
        type: "nabla:open",
        place: "workspace",
        action: "create-project",
        requestId: "x".repeat(129),
      },
      { type: "nabla:open", place: "workspace", action: "create-project", requestId: "req\n1" },
      { type: "nabla:open", place: "workspace", requestId: "project-add-1" },
      { type: "nabla:open", place: "settings", section: "chat", source: "local" },
      { type: "nabla:open", place: "settings", section: "chat", requestId: "project-add-1" },
    ]) {
      expect(readNablaOpenMessage(data), JSON.stringify(data)).toBeNull();
    }
  });

  it("opens the Nabla place of each engine Settings page", () => {
    const place = (pathname: string) => nablaPlaceForSettingsPath(pathname);
    expect(place("/settings")).toEqual({ place: "settings" });
    expect(place("/settings/general")).toEqual({ place: "settings", section: "chat" });
    expect(place("/settings/voice")).toEqual({ place: "settings", section: "voice" });
    expect(place("/settings/threads")).toEqual({ place: "settings", section: "new-threads" });
    expect(place("/settings/keybindings")).toEqual({ place: "settings", section: "shortcuts" });
    expect(place("/settings/scheduled-tasks")).toEqual({
      place: "settings",
      section: "scheduled-prompts",
    });
    expect(place("/settings/worktrees")).toEqual({ place: "settings", section: "projects-git" });
    expect(place("/settings/providers")).toEqual({ place: "agents" });
    expect(place("/settings/projects")).toEqual({ place: "workspace" });
    expect(place("/settings/archived")).toEqual({ place: "workspace" });
    expect(place("/settings/connections")).toEqual({ place: "settings", section: "connect" });
    expect(place("/settings/devices")).toEqual({ place: "settings", section: "connect" });
    expect(place("/settings/computer-use")).toEqual({
      place: "settings",
      section: "computer-use",
    });
    expect(place("/settings/access")).toEqual({ place: "settings", section: "connect" });
    expect(NABLA_SETTINGS_SECTIONS).toContain("connect");
    expect(
      readNablaOpenMessage({ type: "nabla:open", place: "settings", section: "connect" }),
    ).toEqual({ type: "nabla:open", place: "settings", section: "connect" });
    expect(place("/settings/open-source-licenses")).toEqual({
      place: "settings",
      section: "about",
    });
    // The router matches a path in other letter case and with a trailing slash.
    expect(place("/Settings/Threads/")).toEqual({ place: "settings", section: "new-threads" });
    // A page this list does not name opens Settings where the shell left it.
    expect(place("/settings/constructor")).toEqual({ place: "settings" });
    expect(place("/settings/new-upstream-page")).toEqual({ place: "settings" });
  });

  it("names every Settings page the router has, so an upstream page never opens unmapped", () => {
    const pages = [...routeTreeSource.matchAll(/'\/_chat\/settings\/([a-z0-9-]+)'/g)].map(
      (match) => match[1]!,
    );
    expect(pages.length).toBeGreaterThan(20);
    for (const page of new Set(pages)) {
      const request = nablaPlaceForSettingsPath(`/settings/${page}`);
      // Each page names a section or another place, never the bare fallback.
      expect(request.place === "settings" && !("section" in request), page).toBe(false);
      expect(readNablaOpenMessage({ type: "nabla:open", ...request }), page).not.toBeNull();
    }
  });
});
