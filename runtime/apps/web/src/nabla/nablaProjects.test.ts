import { describe, expect, it } from "vite-plus/test";

import {
  isNablaMadeFolder,
  nablaProjectTitle,
  nablaProjectsByFolder,
  unopenedNablaProjects,
} from "./nablaProjects";

const MADE = "C:\\nabla\\managed-projects\\574bba9400565b1890080e5cf5f586ea";
const project = (name: string, ...folders: string[]) => ({
  projectId: `id-${name}`,
  name,
  folders,
});

describe("Nabla's projects beside the engine's own", () => {
  it("leaves out the ones the engine has a project for, in any of their folders", () => {
    const shop = project("Shop", "C:\\work\\shop", "D:\\copies\\shop");
    const maps = project("Maps", "C:\\work\\maps");
    const bakery = project("Bakery", MADE);
    const known = [{ workspaceRoot: "d:/copies/shop/" }, { workspaceRoot: "C:\\work\\other" }];
    // The newest first: the registry lists them in the order they were made.
    expect(unopenedNablaProjects([shop, maps, bakery], known)).toEqual([bakery, maps]);
    expect(unopenedNablaProjects([shop], [])).toEqual([shop]);
    expect(unopenedNablaProjects([], known)).toEqual([]);
    expect(unopenedNablaProjects(null, known)).toEqual([]);
  });

  it("finds a project by any of its folders, however the path is written", () => {
    const shop = project("Shop", "C:\\work\\shop", "D:\\copies\\shop");
    const byFolder = nablaProjectsByFolder([shop]);
    expect([...byFolder.values()]).toEqual([shop, shop]);
    expect(byFolder.get("d:\\copies\\shop")).toBe(shop);
  });

  it("knows the folder of a one-click project by its id", () => {
    expect(isNablaMadeFolder(MADE)).toBe(true);
    expect(isNablaMadeFolder("/data/managed-projects/574bba9400565b1890080e5cf5f586ea/")).toBe(
      true,
    );
    expect(isNablaMadeFolder("/home/me/managed-projects/shop")).toBe(false);
    expect(isNablaMadeFolder("/home/me/574bba9400565b1890080e5cf5f586ea")).toBe(false);
  });
});

describe("nablaProjectTitle", () => {
  const folder = "/home/me/web-app";

  it("follows Nabla while the title is not a person's own", () => {
    expect(nablaProjectTitle({ title: "web-app", workspaceRoot: folder }, "Shop", undefined)).toBe(
      "Shop",
    );
    expect(nablaProjectTitle({ title: folder, workspaceRoot: folder }, "Shop", undefined)).toBe(
      "Shop",
    );
    // The name Nabla gave last.
    expect(nablaProjectTitle({ title: "Shop", workspaceRoot: folder }, "Shop web", "Shop")).toBe(
      "Shop web",
    );
    // Only Nabla names the folder of a one-click project.
    expect(
      nablaProjectTitle({ title: "Untitled project", workspaceRoot: MADE }, "Bakery", undefined),
    ).toBe("Bakery");
  });

  it("keeps a name a person gave in the engine, and one that already matches", () => {
    expect(
      nablaProjectTitle({ title: "My app", workspaceRoot: folder }, "Shop", undefined),
    ).toBeNull();
    expect(
      nablaProjectTitle({ title: "My app", workspaceRoot: folder }, "Shop web", "Shop"),
    ).toBeNull();
    expect(
      nablaProjectTitle({ title: "Shop", workspaceRoot: folder }, "Shop", undefined),
    ).toBeNull();
  });
});
