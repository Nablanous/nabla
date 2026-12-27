import { useAtomValue } from "@effect/atom-react";
import { inferProjectTitleFromPath } from "@nabla-engine/client-runtime/state/projects";
import { normalizeProjectPathForComparison } from "@nabla-engine/shared/path";
import { Atom } from "effect/reactivity";

import { appAtomRegistry } from "../rpc/atomRegistry";
import type { NablaProject } from "./native/payloads";

/** Nabla's projects with a folder on this computer (interface 6, `projects`); null before Nabla has read them. */
export const nablaProjectsAtom = Atom.make<ReadonlyArray<NablaProject> | null>(null).pipe(
  Atom.keepAlive,
  Atom.withLabel("nabla:projects"),
);

export function setNablaProjects(projects: ReadonlyArray<NablaProject> | null): void {
  appAtomRegistry.set(nablaProjectsAtom, projects);
}

export function useNablaProjects(): ReadonlyArray<NablaProject> | null {
  return useAtomValue(nablaProjectsAtom);
}

/** Nabla's projects by each of their folders, compared as the engine compares its own. */
export function nablaProjectsByFolder(
  projects: ReadonlyArray<NablaProject>,
): ReadonlyMap<string, NablaProject> {
  return new Map(
    projects.flatMap((project) =>
      project.folders.map(
        (folder) => [normalizeProjectPathForComparison(folder), project] as const,
      ),
    ),
  );
}

/** What Nabla calls the project in a folder; null when it has none there. */
export function nablaProjectNameAt(folder: string): string | null {
  const projects = appAtomRegistry.get(nablaProjectsAtom) ?? [];
  return (
    nablaProjectsByFolder(projects).get(normalizeProjectPathForComparison(folder))?.name ?? null
  );
}

/**
 * Nabla's projects that the engine has no project of its own for, the newest first: made in
 * Workspace and not opened in Chat yet. `known` is every project of this computer's engine, the
 * archived ones too, which the person put away here and must not come back as new ones.
 */
export function unopenedNablaProjects(
  projects: ReadonlyArray<NablaProject> | null,
  known: ReadonlyArray<{ readonly workspaceRoot: string }>,
): ReadonlyArray<NablaProject> {
  if (projects === null || projects.length === 0) return [];
  const folders = new Set(
    known.map(({ workspaceRoot }) => normalizeProjectPathForComparison(workspaceRoot)),
  );
  return projects
    .filter((project) =>
      project.folders.every((folder) => !folders.has(normalizeProjectPathForComparison(folder))),
    )
    .toReversed();
}

// Workspace's one-click project (Nabla D747) has a folder of its own, named by a request id.
const NABLA_MADE_FOLDER = /[\\/]managed-projects[\\/][0-9a-f]{32}[\\/]*$/i;

/** Whether Nabla made this folder for a one-click project: its name says nothing to a person. */
export const isNablaMadeFolder = (folder: string): boolean => NABLA_MADE_FOLDER.test(folder);

/** Whether the engine had no name for the project: its title is its folder's name or path. */
export const hasFolderTitle = (project: {
  readonly title: string;
  readonly workspaceRoot: string;
}): boolean =>
  project.title === project.workspaceRoot ||
  project.title === inferProjectTitleFromPath(project.workspaceRoot);

/**
 * The title an engine project should take from Nabla's registry, the one project registry (D697),
 * or null to leave it. A name a person gave in the engine stays. The other names are Nabla's to
 * change: the folder's name or path the engine fell back to, any name of a folder Nabla made, and
 * the one Nabla `given` before.
 */
export function nablaProjectTitle(
  project: { readonly title: string; readonly workspaceRoot: string },
  name: string,
  given: string | undefined,
): string | null {
  if (project.title === name) return null;
  return project.title === given ||
    hasFolderTitle(project) ||
    isNablaMadeFolder(project.workspaceRoot)
    ? name
    : null;
}
