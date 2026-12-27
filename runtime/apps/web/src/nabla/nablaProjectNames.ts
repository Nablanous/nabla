import { runAtomCommand } from "@nabla-engine/client-runtime/state/runtime";
import type { ProjectId } from "@nabla-engine/contracts";
import { normalizeProjectPathForComparison } from "@nabla-engine/shared/path";
import * as Schema from "effect/Schema";

import { getLocalStorageItem, setLocalStorageItem } from "../hooks/useLocalStorage";
import { appAtomRegistry } from "../rpc/atomRegistry";
import { primaryEnvironmentIdAtom } from "../state/primaryEnvironment";
import { environmentProjects, projectEnvironment } from "../state/projects";
import { liveShellEnvironmentIdsAtom } from "../state/shell";
import {
  hasFolderTitle,
  nablaProjectTitle,
  nablaProjectsAtom,
  nablaProjectsByFolder,
} from "./nablaProjects";

const GIVEN_NAMES_KEY = "nabla-engine:nabla-project-names:v1";
const GivenNames = Schema.Record(Schema.String, Schema.String);

function readGivenNames(): Record<string, string> {
  try {
    return { ...getLocalStorageItem(GIVEN_NAMES_KEY, GivenNames) };
  } catch {
    return {};
  }
}

function keepGivenNames(names: Record<string, string>): void {
  try {
    setLocalStorageItem(GIVEN_NAMES_KEY, names, GivenNames);
  } catch {
    // Without it a second rename in Workspace is not followed for a folder a person made.
  }
}

/**
 * Keeps the engine's titles in step with the names in Nabla's Workspace: a project named after its
 * first prompt or renamed there reads the same in Chat. Each name is written once, so a title the
 * engine refuses waits for the next page, and a window with an older list never takes back the name
 * that another window gave.
 */
export function followNablaProjectNames(): () => void {
  // The last name dealt with for each project: one that comes back (A, B, A) is written again.
  const settled = new Map<ProjectId, string>();
  let listIsNew = true;
  const follow = () => {
    const nabla = appAtomRegistry.get(nablaProjectsAtom);
    const environmentId = appAtomRegistry.get(primaryEnvironmentIdAtom);
    if (nabla === null || environmentId === null) return;
    // A remembered list is not the engine's word: its titles may have changed since.
    if (!appAtomRegistry.get(liveShellEnvironmentIdsAtom).has(environmentId)) return;
    const nablaKnowsBest = listIsNew;
    listIsNew = false;
    const byFolder = nablaProjectsByFolder(nabla);
    const given = readGivenNames();
    let changed = false;
    for (const project of appAtomRegistry.get(environmentProjects.projectsAtom)) {
      if (project.environmentId !== environmentId) continue;
      const folder = normalizeProjectPathForComparison(project.workspaceRoot);
      const name = byFolder.get(folder)?.name;
      if (name === undefined) continue;
      if (project.title === name) {
        settled.set(project.id, name);
        if (given[folder] !== name) {
          given[folder] = name;
          changed = true;
        }
        continue;
      }
      if (settled.get(project.id) === name) continue;
      // Between two reads of Nabla's list, a new project that has a name got it from a newer list.
      if (!nablaKnowsBest && !hasFolderTitle(project)) continue;
      const title = nablaProjectTitle(project, name, given[folder]);
      if (title === null) continue;
      settled.set(project.id, title);
      void runAtomCommand(
        appAtomRegistry,
        projectEnvironment.update,
        { environmentId, input: { projectId: project.id, title } },
        { label: "nabla:project-name", reportFailure: false, reportDefect: true },
      );
    }
    if (changed) keepGivenNames(given);
  };
  const stops = [
    appAtomRegistry.subscribe(nablaProjectsAtom, () => {
      listIsNew = true;
      follow();
    }),
    appAtomRegistry.subscribe(environmentProjects.projectsAtom, follow),
    appAtomRegistry.subscribe(liveShellEnvironmentIdsAtom, follow),
  ];
  return () => stops.forEach((stop) => stop());
}
