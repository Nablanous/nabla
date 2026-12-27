import { scopeProjectRef } from "@nabla-engine/client-runtime/environment";
import { inferProjectTitleFromPath } from "@nabla-engine/client-runtime/state/projects";
import { runAtomCommand } from "@nabla-engine/client-runtime/state/runtime";
import type { EnvironmentProject } from "@nabla-engine/client-runtime/state/shell";
import type { EnvironmentId, ScopedProjectRef } from "@nabla-engine/contracts";
import { useSyncExternalStore } from "react";

import { toastManager } from "../components/ui/toast";
import { newProjectId } from "../lib/utils";
import { appAtomRegistry } from "../rpc/atomRegistry";
import { readProjects } from "../state/entities";
import { environmentProjects, projectEnvironment } from "../state/projects";
import { waitForAtomValue } from "../state/waitForAtomValue";
import type { NablaProjectCreated } from "./native/payloads";
import { makeNablaProjectAdder } from "./nablaProjectAdd.logic";
import { type NablaProjectSource, openInNabla } from "./nablaOpen";
import type { NablaProjectPickTarget } from "./nablaProjectPicker";
import { nablaProjectNameAt } from "./nablaProjects";
import { findCreatedProject } from "./nablaProjectSources";
import { waitForEngineEnvironment } from "./openThread";

// 초안이 없는 한 번(진행 중인 스레드, 다른 길로 연 팔레트)은 새 초안을 연다. 여는 길은 앱이 시작할 때 준다
// (`nablaProjectCreated.ts`) - 팔레트가 이 파일을 읽으므로 라우터에 묶인 새 스레드 처리기는 여기서 읽지 않는다.
let openNewDraft: ((project: ScopedProjectRef) => void) | null = null;

const find = (created: NablaProjectCreated, environmentId: string) =>
  findCreatedProject(readProjects(), environmentId, created) ?? null;

const adder = makeNablaProjectAdder<EnvironmentProject>({
  openNablaSource: (source, requestId) =>
    openInNabla({ place: "workspace", action: "create-project", source, requestId }),
  engineEnvironment: waitForEngineEnvironment,
  listedProject: async (created, environmentId, timeoutMs) => {
    if (timeoutMs === 0) return find(created, environmentId);
    const listed = await waitForAtomValue({
      registry: appAtomRegistry,
      atom: environmentProjects.projectsAtom,
      predicate: (projects) => findCreatedProject(projects, environmentId, created) !== undefined,
      timeoutMs,
    });
    return listed ? find(created, environmentId) : null;
  },
  register: async (environmentId, workspaceRoot) => {
    await runAtomCommand(
      appAtomRegistry,
      projectEnvironment.create,
      {
        environmentId: environmentId as EnvironmentId,
        input: {
          projectId: newProjectId(),
          title: nablaProjectNameAt(workspaceRoot) ?? inferProjectTitleFromPath(workspaceRoot),
          workspaceRoot,
          createWorkspaceRootIfMissing: false,
          defaultModelSelection: null,
        },
      },
      { label: "nabla:project-created", reportFailure: false, reportDefect: true },
    );
  },
  openNewDraft: (project) => openNewDraft?.(scopeProjectRef(project.environmentId, project.id)),
  notify: (title) => toastManager.add({ type: "info", title }),
});

/** A Sources row the composer's picker routed to Nabla (D697): asks the shell and waits for it. */
export function requestNablaProjectSource(
  source: NablaProjectSource,
  target: NablaProjectPickTarget | null,
): void {
  adder.request(source, target);
}

/** How a project with no draft waiting opens a new draft there; the app sets it as it starts. */
export function setNablaNewDraftOpener(open: (project: ScopedProjectRef) => void): void {
  openNewDraft = open;
}

/** Answers the handle's `projectCreated` (interface 6, D697). */
export function receiveNablaProjectCreated(created: NablaProjectCreated): void {
  void adder.created(created);
}

/** Opens a project the shell names (interface 6) or the picker lists: in `target`'s draft, else a new one. */
export function openNablaProject(
  project: NablaProjectCreated,
  target: NablaProjectPickTarget | null = null,
): void {
  void adder.open(project, target);
}

/** While the engine waits to list the project Nabla made: the composer reads `Adding project…`. */
export function useNablaProjectAdding(): boolean {
  return useSyncExternalStore(adder.subscribe, adder.isAdding, () => false);
}

export const NABLA_PROJECT_ADDING_LABEL = "Adding project…";
