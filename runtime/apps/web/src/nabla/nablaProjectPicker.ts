import type { EnvironmentProject } from "@nabla-engine/client-runtime/state/shell";

import { openCommandPalette } from "../commandPaletteBus";
import { useCommandPaletteStore } from "../commandPaletteStore";

/** 초안 작성창이 고르기를 열면, 고른 것은 새 초안을 여는 대신 그 초안을 쓴 글과 함께 옮긴다. */
export interface NablaProjectPickTarget {
  readonly pickProject: (project: EnvironmentProject) => void;
  readonly pickNoProject: () => void;
}

let opened: { readonly session: number; readonly target: NablaProjectPickTarget } | null = null;

/**
 * 작성창의 프로젝트 버튼이 여는 고르기(D697): 엔진 팔레트의 New thread in 화면 - 프로젝트 · No project ·
 * Nabla 의 Create project 로 돌린 Sources 줄 - 과 아래 줄의 Navigate · Select · Back · Close. 초안이 연 것만
 * `target` 을 준다. 진행 중인 스레드에서 고르면 엔진 그대로 그 프로젝트의 새 초안이 열린다.
 */
export function openNablaProjectPicker(target?: NablaProjectPickTarget): void {
  openCommandPalette({ open: "new-thread-in" });
  const state = useCommandPaletteStore.getState();
  opened =
    target !== undefined && state.open && state.openIntent?.kind === "new-thread-in"
      ? { session: state.session, target }
      : null;
}

/**
 * 지금 열린 팔레트 세션을 초안 작성창이 열었으면 그 몫. 팔레트가 세션을 띄울 때 한 번 읽는다 - 항목을 누르면
 * 팔레트가 먼저 닫혀 열린 뜻이 지워지기 때문이다. 세션은 열 때마다 바뀌므로 나중에 Ctrl+K 로 연 팔레트의
 * New thread in 은 엔진 그대로 새 초안을 연다.
 */
export function nablaProjectPickTarget(): NablaProjectPickTarget | null {
  const state = useCommandPaletteStore.getState();
  return opened !== null &&
    state.open &&
    state.openIntent?.kind === "new-thread-in" &&
    state.session === opened.session
    ? opened.target
    : null;
}
