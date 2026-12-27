import { readNablaHost } from "./host";

// Inside Nabla's one React tree (`native.tsx`, D685 Milestone 3), `<html>`, `<body>`, the address and
// the window's keys are Nabla's: the runtime reads them and writes none of them. The build says which
// page this is (`vite/nablaNative.ts`), because `hooks/useTheme.ts` paints the page when it loads and a
// bundle does not keep the order of its imports.
const native = import.meta.env.VITE_NABLA_NATIVE === "true";

export function isNativeRuntime(): boolean {
  return native;
}

/** Where the runtime's UI sits in Nabla's page: its views and the Base UI portals they open. */
const NATIVE_RUNTIME_SCOPE = "[data-nabla-runtime], [data-base-ui-portal]";
/** Nabla's own views placed inside the runtime's pages (Inbox, Tasks, a team session). */
const NABLA_VIEW_SCOPE = "[data-nabla-view]";

/** Whether a key or paste event is the runtime's: always on its own page, in Nabla only from its own UI. */
export function isRuntimeInputEvent(event: Pick<Event, "target">): boolean {
  if (!native) return true;
  const { target } = event;
  // The quick window (D841) is the chat alone, so a key pressed with nothing focused is the chat's.
  if (target === document.body && readNablaHost()?.quick === true) return true;
  return (
    target instanceof Element &&
    target.closest(NATIVE_RUNTIME_SCOPE) !== null &&
    target.closest(NABLA_VIEW_SCOPE) === null
  );
}

/** The focused element's parts the focus rule reads. */
export interface FocusedElement {
  readonly tagName: string;
  readonly isContentEditable?: boolean;
  readonly closest: (selectors: string) => unknown;
}

const TYPING_TAGS = new Set([
  "INPUT",
  "TEXTAREA",
  "SELECT",
  "IFRAME",
  "WEBVIEW",
  "OBJECT",
  "EMBED",
]);
const DIALOGS = '[aria-modal="true"], [role="dialog"], [role="alertdialog"]';

/**
 * Whether an open Nabla handed over (an agent, at most two minutes late) may move focus into the
 * chat. Not while the person types in one of Nabla's fields or uses one of its dialogs: their next
 * keys would go to the agent's composer.
 */
export function runtimeMayTakeFocus(active: FocusedElement | null): boolean {
  if (active === null) return true;
  if (active.closest(NATIVE_RUNTIME_SCOPE) !== null && active.closest(NABLA_VIEW_SCOPE) === null) {
    return true;
  }
  const tag = active.tagName.toUpperCase();
  if (tag === "BODY" || tag === "HTML") return true;
  if (active.isContentEditable === true || TYPING_TAGS.has(tag)) return false;
  return active.closest(DIALOGS) === null;
}

/** Whether the page paints dark: the runtime's own `.dark`, or Nabla's `data-theme`. */
export function documentIsDark(root: HTMLElement = document.documentElement): boolean {
  return root.classList.contains("dark") || root.dataset.theme === "dark";
}
