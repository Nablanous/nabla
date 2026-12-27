import { runAtomCommand } from "@nabla-engine/client-runtime/state/runtime";
import { ProjectId } from "@nabla-engine/contracts";
import { AsyncResult, Atom } from "effect/reactivity";
import { describe, expect, it, vi } from "vite-plus/test";

import { removeLocalStorageItem } from "../hooks/useLocalStorage";
import { appAtomRegistry } from "../rpc/atomRegistry";
import { environmentProjects } from "../state/projects";
import { followNablaProjectNames } from "./nablaProjectNames";
import { setNablaProjects } from "./nablaProjects";

vi.mock("@nabla-engine/client-runtime/state/runtime", () => ({ runAtomCommand: vi.fn() }));
vi.mock("../state/primaryEnvironment", async () => {
  const { Atom } = await import("effect/reactivity");
  return { primaryEnvironmentIdAtom: Atom.make("local") };
});
vi.mock("../state/shell", async () => {
  const { Atom } = await import("effect/reactivity");
  return { liveShellEnvironmentIdsAtom: Atom.make(new Set(["local"])) };
});
vi.mock("../state/projects", async () => {
  const { Atom } = await import("effect/reactivity");
  return {
    environmentProjects: { projectsAtom: Atom.keepAlive(Atom.make<ReadonlyArray<unknown>>([])) },
    projectEnvironment: { update: {} },
  };
});

const MADE_FOLDER = "/data/managed-projects/574bba9400565b1890080e5cf5f586ea";
const SHOP_FOLDER = "/work/shop";

/** One window of Chat, beside an engine that takes every title it is given. */
function openWindow(engine: Readonly<Record<string, string>>) {
  removeLocalStorageItem("nabla-engine:nabla-project-names:v1");
  setNablaProjects(null);
  const titles = new Map(Object.entries(engine));
  const written: string[] = [];
  const publish = () => {
    const projects = environmentProjects.projectsAtom;
    if (!Atom.isWritable(projects)) throw new Error("Expected writable test projects");
    appAtomRegistry.set(
      projects,
      [...titles].map(([workspaceRoot, title]) => ({
        id: ProjectId.make(workspaceRoot),
        environmentId: "local",
        workspaceRoot,
        title,
      })),
    );
  };
  vi.mocked(runAtomCommand)
    .mockReset()
    .mockImplementation(async (_registry, _command, value) => {
      const { projectId, title } = (value as { input: { projectId: string; title: string } }).input;
      written.push(title);
      titles.set(projectId, title);
      publish();
      return AsyncResult.success(undefined) as never;
    });
  publish();
  const stop = followNablaProjectNames();
  return {
    written,
    /** Nabla's list as this window reads it now, one name for each folder. */
    read: (names: Readonly<Record<string, string>>) =>
      setNablaProjects(
        Object.entries(names).map(([folder, name]) => ({
          projectId: folder,
          name,
          folders: [folder],
        })),
      ),
    /** What another window makes of a project meanwhile. */
    elsewhere: (folder: string, title: string) => {
      titles.set(folder, title);
      publish();
    },
    [Symbol.dispose]: stop,
  };
}

describe("followNablaProjectNames", () => {
  it.each([MADE_FOLDER, SHOP_FOLDER])("follows a name that comes back in %s", (folder) => {
    using chat = openWindow({ [folder]: folder.split("/").at(-1)! });

    for (const name of ["Spring", "Summer", "Spring", "Summer"]) chat.read({ [folder]: name });

    expect(chat.written).toEqual(["Spring", "Summer", "Spring", "Summer"]);
  });

  it("leaves the names that a window with a newer list gave", () => {
    using chat = openWindow({ [MADE_FOLDER]: "Untitled project", [SHOP_FOLDER]: "Shop page" });
    const older = { [MADE_FOLDER]: "Untitled project", [SHOP_FOLDER]: "Shop page" };
    chat.read({ ...older, "/work/new": "New", "/work/menu": "Menu" });

    chat.elsewhere(MADE_FOLDER, "Spring menu");
    chat.elsewhere(SHOP_FOLDER, "shop");
    chat.elsewhere("/work/menu", "Summer menu");
    expect(chat.written).toEqual([]);

    // Only a project that nobody has named yet gets its name between two reads.
    chat.elsewhere("/work/new", "new");
    expect(chat.written).toEqual(["New"]);
  });
});
