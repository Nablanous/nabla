import { scopeProjectRef } from "@nabla-engine/client-runtime/environment";
import { findProjectByPath } from "@nabla-engine/client-runtime/state/projects";
import type { AnyRouter } from "@tanstack/react-router";
import { Atom } from "effect/reactivity";

import { type DraftId, useComposerDraftStore } from "../composerDraftStore";
import { toastManager } from "../components/ui/toast";
import {
  createNewThreadHandler,
  readLastUsedProjectKey,
  resolveDefaultProjectRef,
} from "../hooks/useHandleNewThread";
import { dispatchSnapShotComposerFocus } from "../lib/desktopSnapShot";
import { appAtomRegistry } from "../rpc/atomRegistry";
import { readProjects } from "../state/entities";
import { primaryEnvironmentIdAtom } from "../state/primaryEnvironment";
import { defaultProjectFallbackReadyAtom } from "../state/projects";
import { environmentShell } from "../state/shell";
import { useUiStateStore } from "../uiStateStore";
import { takeChatRequest } from "./chatRequestOrder";
import { engineProjectCandidates } from "./openAgent.logic";

const LOAD_TIMEOUT_MS = 15_000;
const PROVIDER_SLUG = /^[a-z][a-z0-9_-]{0,31}$/u;
const CONTROL_CHARS = /[\u0000-\u001f\u007f]/u;
const PROMPT_CONTROL_CHARS = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/u;
// The host holds the same number (frontend engineChat.js). A quoted Routine report has up to 16,000 characters.
const MAX_PROMPT_DRAFT_LENGTH = 20_000;
const MAX_FOLDER_LENGTH = 1_024;

export const NO_PROJECT_FOR_BUILD = "Add a project to start making an agent in Chat.";
export const NO_PROJECT_FOR_PROMPT_DRAFT = "Add a project to start in Chat.";

export interface NablaBuildAgentDraft {
  readonly provider: string;
  readonly providerLabel: string;
  readonly model: string;
}

export interface NablaPromptDraft {
  readonly prompt: string;
  readonly kind?: string | undefined;
  /** The folder the prompt is about. The draft opens in its project when Chat has one. */
  readonly folder?: string | undefined;
}

export interface NablaBuildDraftOptions {
  readonly signal?: AbortSignal | undefined;
}

export type NablaBuildDraftResult =
  | { readonly ok: true; readonly draftId: DraftId }
  | {
      readonly ok: false;
      readonly reason: "chat_unavailable" | "no_project" | "draft_busy" | "cancelled" | "failed";
    };

function cleanLine(value: unknown, maxLength: number): string {
  if (typeof value !== "string") return "";
  const trimmed = value.trim();
  if (trimmed.length === 0 || trimmed.length > maxLength || CONTROL_CHARS.test(trimmed)) return "";
  return trimmed;
}

export function readNablaBuildAgentDraft(input: unknown): NablaBuildAgentDraft | null {
  if (input === null || typeof input !== "object" || Array.isArray(input)) return null;
  const record = input as Record<string, unknown>;
  const provider = cleanLine(record.provider, 32).toLowerCase();
  const model = cleanLine(record.model, 128);
  if (!PROVIDER_SLUG.test(provider) || model.length === 0) return null;
  const providerLabel = cleanLine(record.providerLabel, 64) || provider;
  return { provider, providerLabel, model };
}

export function readNablaPromptDraft(input: unknown): NablaPromptDraft | null {
  if (input === null || typeof input !== "object" || Array.isArray(input)) return null;
  const record = input as Record<string, unknown>;
  if (typeof record.prompt !== "string") return null;
  const prompt = record.prompt.replace(/\r\n?/gu, "\n").trim();
  if (
    prompt.length === 0 ||
    prompt.length > MAX_PROMPT_DRAFT_LENGTH ||
    PROMPT_CONTROL_CHARS.test(prompt)
  ) {
    return null;
  }
  const rawKind = cleanLine(record.kind, 32).toLowerCase();
  const kind = rawKind.length > 0 && PROVIDER_SLUG.test(rawKind) ? rawKind : undefined;
  const folder = cleanLine(record.folder, MAX_FOLDER_LENGTH);
  return {
    prompt,
    ...(kind === undefined ? {} : { kind }),
    ...(folder === "" ? {} : { folder }),
  };
}

export function formatBuildAgentPrompt(draft: NablaBuildAgentDraft): string {
  const label = draft.providerLabel || draft.provider;
  const providerText =
    label.toLowerCase() === draft.provider.toLowerCase() ? label : `${label} (${draft.provider})`;
  return `Create a new Nabla agent with ${providerText} using the exact model \`${draft.model}\`. Keep that exact provider and model.`;
}

const livePrimaryAtom = Atom.make((get) => {
  const environmentId = get(primaryEnvironmentIdAtom);
  if (environmentId === null || get(environmentShell.statusAtom(environmentId)) !== "live") {
    return null;
  }
  return environmentId;
}).pipe(Atom.withLabel("web-nabla-build-draft-environment"));

function waitForLivePrimary(
  timeoutMs: number = LOAD_TIMEOUT_MS,
  signal?: AbortSignal,
): Promise<boolean> {
  if (signal?.aborted) return Promise.resolve(false);
  return new Promise((resolve) => {
    let settled = false;
    let unsubscribe: (() => void) | undefined;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const onAbort = () => finish(false);
    const finish = (ready: boolean) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      signal?.removeEventListener("abort", onAbort);
      unsubscribe?.();
      resolve(ready);
    };
    signal?.addEventListener("abort", onAbort, { once: true });
    timer = setTimeout(() => finish(false), timeoutMs);
    unsubscribe = appAtomRegistry.subscribe(
      livePrimaryAtom,
      (envId) => {
        if (envId !== null) finish(true);
      },
      { immediate: true },
    );
    if (settled) unsubscribe();
  });
}

function createPrefilledDraftOpener<Input>(
  router: AnyRouter,
  formatPrompt: (input: Input) => string,
  noProjectMessage: string,
  options: {
    readonly focusComposer?: () => void;
    readonly loadTimeoutMs?: number;
    readonly folderOf?: (input: Input) => string | undefined;
  } = {},
): (input: Input, callOptions?: NablaBuildDraftOptions) => Promise<NablaBuildDraftResult> {
  const openDraft = createNewThreadHandler(router);
  const focusComposer = options.focusComposer ?? dispatchSnapShotComposerFocus;
  const loadTimeoutMs = options.loadTimeoutMs ?? LOAD_TIMEOUT_MS;
  let cancelPrevious: (() => void) | null = null;

  return (input, callOptions) => {
    const externalSignal = callOptions?.signal;
    if (externalSignal?.aborted) {
      return Promise.resolve({ ok: false, reason: "cancelled" });
    }
    return new Promise<NablaBuildDraftResult>((resolve) => {
      cancelPrevious?.();
      // A newer request that moves the Chat, such as a computer Connect opens, cancels this one.
      const current = takeChatRequest();
      const controller = new AbortController();
      let done = false;
      const finish = (result: NablaBuildDraftResult) => {
        if (done) return;
        done = true;
        externalSignal?.removeEventListener("abort", cancelThis);
        if (cancelPrevious === cancelThis) cancelPrevious = null;
        resolve(result);
      };
      const cancelThis = () => {
        controller.abort();
        finish({ ok: false, reason: "cancelled" });
      };
      const aborted = () => controller.signal.aborted || !current();
      cancelPrevious = cancelThis;
      externalSignal?.addEventListener("abort", cancelThis, { once: true });

      void (async () => {
        try {
          const ready = await waitForLivePrimary(loadTimeoutMs, controller.signal);
          if (aborted()) return finish({ ok: false, reason: "cancelled" });
          if (!ready) return finish({ ok: false, reason: "chat_unavailable" });
          const environmentId = appAtomRegistry.get(primaryEnvironmentIdAtom);
          if (environmentId === null) return finish({ ok: false, reason: "chat_unavailable" });
          const { projects, lastUsedProjectKey } = engineProjectCandidates(
            readProjects(),
            environmentId,
            readLastUsedProjectKey(),
          );
          const asked = findProjectByPath(projects, options.folderOf?.(input) ?? "");
          const projectRef = asked
            ? scopeProjectRef(asked.environmentId, asked.id)
            : resolveDefaultProjectRef(
                projects,
                useUiStateStore.getState().projectOrder,
                lastUsedProjectKey,
                appAtomRegistry.get(defaultProjectFallbackReadyAtom(lastUsedProjectKey)),
              );
          if (aborted()) return finish({ ok: false, reason: "cancelled" });
          if (projectRef === null) {
            toastManager.add({ type: "warning", title: noProjectMessage });
            return finish({ ok: false, reason: "no_project" });
          }
          const prompt = formatPrompt(input);
          const previousHref = router.state.location.href;
          // Pinned to this computer, whose provider and model Agent Hub chose, whatever Nabla opened.
          const opened = await openDraft(projectRef, {
            prompt,
            pinEnvironment: true,
            stillWanted: () => !aborted(),
          });
          if (aborted()) {
            if (opened !== null) {
              const store = useComposerDraftStore.getState();
              if (store.getComposerDraft(opened.draftId)?.prompt === prompt) {
                store.setPrompt(opened.draftId, "");
              }
              if (
                router.state.location.href === `/draft/${opened.draftId}` &&
                previousHref !== router.state.location.href
              ) {
                void router.navigate({ href: previousHref, replace: true }).catch(() => {});
              }
            }
            return finish({ ok: false, reason: "cancelled" });
          }
          if (opened === null) return finish({ ok: false, reason: "failed" });
          if (
            useComposerDraftStore.getState().getComposerDraft(opened.draftId)?.prompt !== prompt
          ) {
            return finish({ ok: false, reason: "draft_busy" });
          }
          focusComposer();
          finish({ ok: true, draftId: opened.draftId });
        } catch {
          finish({ ok: false, reason: "failed" });
        }
      })();
    });
  };
}

/**
 * Opens a new Chat draft prefilled with Connect's chosen `{ provider, providerLabel, model }`,
 * cancelling cleanly on host timeout/abort so late draft creation or stale prompts never leak.
 */
export function createNablaBuildDraftOpener(
  router: AnyRouter,
  options: { readonly focusComposer?: () => void; readonly loadTimeoutMs?: number } = {},
): (
  draft: NablaBuildAgentDraft,
  callOptions?: NablaBuildDraftOptions,
) => Promise<NablaBuildDraftResult> {
  return createPrefilledDraftOpener(router, formatBuildAgentPrompt, NO_PROJECT_FOR_BUILD, options);
}

/**
 * Opens a new Chat draft prefilled with an assisted-creation prompt and focuses the composer
 * without sending, so the user can pick any model and effort level before pressing Enter.
 */
export function createNablaPromptDraftOpener(
  router: AnyRouter,
  options: { readonly focusComposer?: () => void; readonly loadTimeoutMs?: number } = {},
): (
  draft: NablaPromptDraft,
  callOptions?: NablaBuildDraftOptions,
) => Promise<NablaBuildDraftResult> {
  return createPrefilledDraftOpener(router, (draft) => draft.prompt, NO_PROJECT_FOR_PROMPT_DRAFT, {
    ...options,
    folderOf: (draft) => draft.folder,
  });
}
