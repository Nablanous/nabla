import type { NablaProjectCreated } from "./native/payloads";
import type { NablaProjectSource } from "./nablaOpen";

/** 엔진이 Nabla 가 만든 프로젝트를 목록에 올리기를 기다리는 시간(D697). */
export const NABLA_PROJECT_ADD_TIMEOUT_MS = 10_000;
/** 그 시간 안에 목록에 오르지 않으면 띄우는 알림. */
export const NABLA_PROJECT_ADDED_TOAST = "Project added. Pick it from the list.";

/** 고른 Source 의 프로젝트를 받을 초안(쓴 글과 함께 옮긴다). 없으면 그 프로젝트의 새 초안이 열린다. */
export interface NablaProjectAddTarget<P> {
  readonly pickProject: (project: P) => void;
}

export interface NablaProjectAddDeps<P> {
  /** Nabla 의 Create project 창을 그 source 와 요청 id 로 연다(`nabla:open`). 셸에 물었으면 참. */
  readonly openNablaSource: (source: NablaProjectSource, requestId: string) => boolean;
  readonly engineEnvironment: () => Promise<string | null>;
  /** 엔진이 목록에 올린 그 프로젝트. `timeoutMs` 동안 기다리고, 0 이면 지금 것만 본다. */
  readonly listedProject: (
    created: NablaProjectCreated,
    environmentId: string,
    timeoutMs: number,
  ) => Promise<P | null>;
  /** 엔진이 모르는 그 폴더를 엔진 프로젝트로 더한다(엔진 자체 Local folder 와 같은 길). */
  readonly register: (environmentId: string, workspaceRoot: string) => Promise<void>;
  readonly openNewDraft: (project: P) => void;
  readonly notify: (title: string) => void;
}

/**
 * 작성창의 Sources 줄이 Nabla 로 넘긴 한 번(D697): 셸에 물으면 기다리고, Nabla 가 만든 프로젝트를 알리면
 * (손잡이의 `projectCreated`) 엔진 목록에 오를 때까지 `Adding project…` 이다가 그 초안을 옮기거나 새 초안을
 * 연다. 10초 안에 오르지 않으면 알림만 띄운다. 묻지 않은 알림이나 옛 요청 id 의 알림은 버리고, 새 물음이 옛 물음을 갈음한다.
 */
export function makeNablaProjectAdder<P>(deps: NablaProjectAddDeps<P>) {
  let pending: {
    readonly requestId: string;
    readonly target: NablaProjectAddTarget<P> | null;
  } | null = null;
  let requestSeq = 0;
  let adding = 0;
  let latest = 0;
  const listeners = new Set<() => void>();
  const setAdding = (run: number) => {
    adding = run;
    for (const listener of listeners) listener();
  };

  const request = (source: NablaProjectSource, target: NablaProjectAddTarget<P> | null) => {
    const requestId = `project-add-${++requestSeq}`;
    if (deps.openNablaSource(source, requestId)) pending = { requestId, target };
  };

  const listProject = async (message: NablaProjectCreated): Promise<P | null> => {
    const environmentId = await deps.engineEnvironment();
    if (environmentId === null) return null;
    const listedNow = await deps.listedProject(message, environmentId, 0);
    if (listedNow !== null) return listedNow;
    const listed = deps.listedProject(message, environmentId, NABLA_PROJECT_ADD_TIMEOUT_MS);
    // 더하기가 멈춰도 기한은 지킨다 - 목록에 오르는지만 기다린다.
    if (message.workspaceRoot !== null) {
      void deps.register(environmentId, message.workspaceRoot).catch(() => undefined);
    }
    return await listed;
  };

  const show = async (
    message: NablaProjectCreated,
    target: NablaProjectAddTarget<P> | null,
  ): Promise<void> => {
    const run = ++latest;
    setAdding(run);
    let timer: ReturnType<typeof setTimeout> | undefined;
    const deadline = new Promise<null>((resolve) => {
      timer = setTimeout(() => resolve(null), NABLA_PROJECT_ADD_TIMEOUT_MS);
    });
    try {
      const project = await Promise.race([listProject(message), deadline]);
      if (run !== latest) return;
      if (project === null) deps.notify(NABLA_PROJECT_ADDED_TOAST);
      else if (target !== null) target.pickProject(project);
      else deps.openNewDraft(project);
    } finally {
      clearTimeout(timer);
      if (adding === run) setAdding(0);
    }
  };

  const created = async (message: NablaProjectCreated): Promise<void> => {
    if (pending === null || message.requestId !== pending.requestId) return;
    const { target } = pending;
    pending = null;
    await show(message, target);
  };

  return {
    request,
    created,
    /** 셸이 스스로 여는 프로젝트나 고르기에서 고른 Nabla 의 프로젝트 - `target` 의 초안을 옮기거나 새 초안을 연다. 기다리던 Sources 줄의 물음은 그대로다. */
    open: (message: NablaProjectCreated, target: NablaProjectAddTarget<P> | null = null) =>
      show(message, target),
    isAdding: () => adding !== 0,
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => void listeners.delete(listener);
    },
  };
}
