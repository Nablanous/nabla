import { NABLA_SETTINGS_PAGES } from "@nabla-engine/contracts";
import { describe, expect, it } from "vite-plus/test";

import { NABLA_SETTINGS_SECTIONS, nablaPlaceForSettingsPath } from "./nablaOpen";
import {
  framedNavigation,
  NABLA_SETTINGS_PAGE_ENGINE_PATHS,
  NABLA_SETTINGS_PAGE_SECTIONS,
  readNablaSettingsPage,
} from "./nablaSettingsPages.logic";

describe("framed settings pages", () => {
  it("each belongs to one of Nabla's Settings sections and to the engine page Chat links to", () => {
    for (const page of NABLA_SETTINGS_PAGES) {
      expect(NABLA_SETTINGS_SECTIONS).toContain(NABLA_SETTINGS_PAGE_SECTIONS[page]);
      // A link to the engine's own page asks the shell for the very section that frames this page.
      expect(nablaPlaceForSettingsPath(NABLA_SETTINGS_PAGE_ENGINE_PATHS[page]), page).toEqual(
        page === "notifications"
          ? { place: "settings", section: "chat" }
          : { place: "settings", section: NABLA_SETTINGS_PAGE_SECTIONS[page] },
      );
    }
  });

  it("reads a page only from the closed list", () => {
    expect(readNablaSettingsPage("projects-git")).toBe("projects-git");
    for (const value of ["providers", "Chat", "", " chat", null, 7]) {
      expect(readNablaSettingsPage(value), String(value)).toBeNull();
    }
  });

  it("keeps a frame in its section and sends every other place to the shell", () => {
    // Maintenance's View diagnostics stays in the Maintenance frame, and its Back too.
    expect(framedNavigation("maintenance", "/settings/diagnostics")).toEqual({
      kind: "frame",
      page: "diagnostics",
    });
    expect(framedNavigation("diagnostics", "/nabla/settings/maintenance")).toEqual({
      kind: "stay",
    });
    // A page of another section is never shown in this frame.
    expect(framedNavigation("maintenance", "/nabla/settings/chat")).toEqual({ kind: "drop" });
    expect(framedNavigation("maintenance", "/nabla/settings/unknown")).toEqual({ kind: "drop" });
    // Links to other engine pages ask the shell for their place.
    expect(framedNavigation("threads", "/settings/providers")).toEqual({
      kind: "shell",
      request: { place: "agents" },
    });
    expect(framedNavigation("scheduled", "/settings/access")).toEqual({
      kind: "shell",
      request: { place: "settings", section: "connect" },
    });
    expect(framedNavigation("scheduled", "/settings/connections")).toEqual({
      kind: "shell",
      request: { place: "settings", section: "connect" },
    });
    expect(framedNavigation("connections", "/settings/devices")).toEqual({ kind: "drop" });
    expect(framedNavigation("chat", "/settings/integrations")).toEqual({
      kind: "shell",
      request: { place: "settings", section: "browser" },
    });
    expect(framedNavigation("chat", "/usage")).toEqual({
      kind: "shell",
      request: { place: "usage" },
    });
    expect(framedNavigation("chat", "/settings")).toEqual({
      kind: "shell",
      request: { place: "settings" },
    });
    // The page it is already on, a thread, a draft or the start page: nothing happens.
    for (const pathname of [
      "/settings/chat",
      "/",
      "/environment-1/thread-1",
      "/draft/d1",
      "/welcome",
      "/pull-requests",
      "/nabla/inbox",
    ]) {
      expect(framedNavigation("chat", pathname), pathname).toEqual({ kind: "drop" });
    }
  });
});
