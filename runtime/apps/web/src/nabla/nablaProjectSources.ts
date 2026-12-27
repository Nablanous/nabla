import { useAtomValue } from "@effect/atom-react";
import type { AddProjectRemoteSourceReadiness } from "@nabla-engine/client-runtime/operations/projects";
import { findProjectByPath } from "@nabla-engine/client-runtime/state/projects";
import { Atom } from "effect/reactivity";

import type { CommandPaletteGroup } from "../components/CommandPalette.logic";
import { appAtomRegistry } from "../rpc/atomRegistry";
import type { NablaProjectCreated } from "./native/payloads";
import { NABLA_PROJECT_SOURCES, type NablaProjectSource } from "./nablaOpen";

// 엔진의 Sources 줄 값(`action:add-project:<environment>:<source>`, 준비 안 된 줄은 끝에 `:not-ready`).
const SOURCE_ROW_PREFIX = "action:add-project:";
const NOT_READY = "not-ready";
// 엔진의 Sources 묶음 값(`sources:<environment>`).
const SOURCES_GROUP_PREFIX = "sources:";

function sourceRow(value: string): { readonly source: string; readonly ready: boolean } | null {
  if (!value.startsWith(SOURCE_ROW_PREFIX)) return null;
  const parts = value.slice(SOURCE_ROW_PREFIX.length).split(":");
  const ready = parts.at(-1) !== NOT_READY;
  const source = ready ? parts.at(-1) : parts.at(-2);
  return parts.length >= (ready ? 2 : 3) && source ? { source, ready } : null;
}

const isNablaProjectSource = (source: string): source is NablaProjectSource =>
  (NABLA_PROJECT_SOURCES as ReadonlyArray<string>).includes(source);

/**
 * 엔진의 Sources 줄을 Nabla 로 돌린다(D697, D5 의 A): 글 · `Setup Required` 는 그대로, 누르면 `route(source)` 가
 * Nabla 의 Create project 를 연다(등록부는 Nabla 하나, 계약 6). 받지 않는 호스팅의 줄은 뺀다. 묶음 값을 바꾸는
 * 까닭은 엔진의 값이면 그 화면이 열린 동안 팔레트가 엔진 자신의 흐름으로 묶음을 다시 짓기 때문이다.
 */
export function routeNablaProjectSources(
  groups: ReadonlyArray<CommandPaletteGroup>,
  route: (source: NablaProjectSource) => void,
): CommandPaletteGroup[] {
  return groups.map((group) =>
    group.value.startsWith(SOURCES_GROUP_PREFIX)
      ? {
          ...group,
          value: `nabla-${group.value}`,
          items: group.items.flatMap((item) => {
            const row = sourceRow(item.value);
            if (row === null) return [item];
            if (!isNablaProjectSource(row.source)) return [];
            if (!row.ready || item.kind !== "action") return [item];
            const source = row.source;
            return [
              {
                ...item,
                keepOpen: false,
                run: async () => route(source),
              },
            ];
          }),
        }
      : group,
  );
}

/** Nabla 의 호스트가 말한 Sources 준비 상태(계약 6, `projectSources`). */
export interface NablaProjectSourcesState {
  readonly githubReady: boolean;
}

// 셸이 말하기 전에는 null: GitHub 줄은 누를 수 있고, 준비는 Nabla 의 Create project 가 다시 본다.
const nablaProjectSourcesAtom = Atom.make<NablaProjectSourcesState | null>(null).pipe(
  Atom.keepAlive,
  Atom.withLabel("nabla:project-sources"),
);

export function setNablaProjectSources(state: NablaProjectSourcesState | null): void {
  appAtomRegistry.set(nablaProjectSourcesAtom, state);
}

export function useNablaProjectSources(): NablaProjectSourcesState | null {
  return useAtomValue(nablaProjectSourcesAtom);
}

export const NABLA_GITHUB_SETUP_HINT = "Connect GitHub in Settings -> Projects & Git.";

/**
 * Nabla 안 Sources 줄의 준비(D697): GitHub 는 Nabla 가 말한 `githubReady` 를 따르고(엔진의 소스 제어 탐지는
 * Nabla 의 GitHub 연결을 모른다) `false` 일 때만 `Setup Required` 다. 다른 줄은 엔진의 판단 그대로다.
 */
export function nablaSourceReadiness(
  engine: AddProjectRemoteSourceReadiness,
  state: NablaProjectSourcesState | null,
): AddProjectRemoteSourceReadiness {
  return (source) => {
    if (source !== "github") return engine(source);
    return state?.githubReady === false
      ? { ready: false, hint: NABLA_GITHUB_SETUP_HINT }
      : { ready: true, hint: null };
  };
}

/**
 * Nabla 가 만든 프로젝트에 맞는 엔진 프로젝트(엔진 환경 안에서): 같은 id, 없으면 같은 폴더.
 */
export function findCreatedProject<
  P extends { readonly environmentId: string; readonly id: string; readonly workspaceRoot: string },
>(projects: ReadonlyArray<P>, environmentId: string, created: NablaProjectCreated): P | undefined {
  const own = projects.filter((project) => project.environmentId === environmentId);
  return (
    own.find((project) => project.id === created.projectId) ??
    (created.workspaceRoot === null ? undefined : findProjectByPath(own, created.workspaceRoot))
  );
}
