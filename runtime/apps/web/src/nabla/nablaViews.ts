import { useAtomValue } from "@effect/atom-react";
import { type AnyRouter, useMatches } from "@tanstack/react-router";
import { Atom } from "effect/reactivity";

import { appAtomRegistry } from "../rpc/atomRegistry";

/** Nabla's views the engine web shows on pages of its own (interface 6, "Inbox and Tasks"). */
export type NablaView = "inbox" | "tasks";

/** What Nabla last said about its Inbox and Tasks (the host's `badges`). */
export interface NablaViewsBadges {
  /** `count` waits for the person's answer; `unread` is news they have not opened (D900). */
  readonly inbox: { readonly count: number; readonly unread?: true };
  readonly tasks: { readonly live: boolean };
}

/** The view a route shows and when that changes, for the host's `onView`. */
export interface NablaViewSource {
  readonly current: () => NablaView | null;
  readonly subscribe: (onChange: () => void) => () => void;
}

const NABLA_VIEW_PATHS = {
  inbox: "/nabla/inbox",
  tasks: "/nabla/tasks",
} as const satisfies Record<NablaView, string>;

// The ids the router gives the two pages' routes (`routes/_chat.nabla.inbox.tsx` and `.tasks.tsx`).
const NABLA_VIEW_ROUTE_IDS = {
  inbox: "/_chat/nabla/inbox",
  tasks: "/_chat/nabla/tasks",
} as const satisfies Record<NablaView, string>;

// Null until Nabla reports its views, so on the runtime's own page there are no rows.
const nablaViewsAtom = Atom.make<NablaViewsBadges | null>(null).pipe(
  Atom.keepAlive,
  Atom.withLabel("nabla:views"),
);

// Written by the rows themselves: false while the sidebar is collapsed or not on the page.
const nablaViewRowsShownAtom = Atom.make(false).pipe(
  Atom.keepAlive,
  Atom.withLabel("nabla:view-rows-shown"),
);

export function isNablaView(value: unknown): value is NablaView {
  return value === "inbox" || value === "tasks";
}

export function nablaViewPath(view: NablaView) {
  return NABLA_VIEW_PATHS[view];
}

/**
 * The view of the page the router has committed, else null. Read from the matches, not the
 * location: a navigation moves the location at once but commits the matches only after its routes
 * have loaded, and the `_chat` layout picks its main view from the matches, so the page, its row
 * and the host's `onView` report change together with what the layout shows.
 */
export function nablaViewOfMatches(
  matches: ReadonlyArray<{ readonly routeId: string }>,
): NablaView | null {
  const routeId = matches.at(-1)?.routeId;
  return routeId === NABLA_VIEW_ROUTE_IDS.inbox
    ? "inbox"
    : routeId === NABLA_VIEW_ROUTE_IDS.tasks
      ? "tasks"
      : null;
}

/** The Inbox or Tasks page on screen, else null. */
export function useShownNablaView(): NablaView | null {
  return useMatches({ select: nablaViewOfMatches });
}

/** The Inbox row's count: none at 0, capped at `99+`. */
export function inboxCountLabel(count: number): string | null {
  return count <= 0 ? null : count > 99 ? "99+" : String(count);
}

/** The `/nabla/*` page the router has committed, and its changes: `onResolved` follows a commit. */
export function routerViewSource(router: AnyRouter): NablaViewSource {
  return {
    current: () => nablaViewOfMatches(router.state.matches),
    subscribe: (onChange) => router.subscribe("onResolved", onChange),
  };
}

/** Tells `onView` the page on screen now and each time it changes; returns the unsubscribe. */
export function reportShownView(
  router: AnyRouter,
  onView: (view: NablaView | null) => void,
): () => void {
  const shown = routerViewSource(router);
  let reported = shown.current();
  onView(reported);
  return shown.subscribe(() => {
    const view = shown.current();
    if (view === reported) return;
    reported = view;
    onView(view);
  });
}

export function readNablaViews(): NablaViewsBadges | null {
  return appAtomRegistry.get(nablaViewsAtom);
}

export function setNablaViews(views: NablaViewsBadges | null): void {
  const current = appAtomRegistry.get(nablaViewsAtom);
  if (
    views === current ||
    (views !== null &&
      current !== null &&
      views.inbox.count === current.inbox.count &&
      views.inbox.unread === current.inbox.unread &&
      views.tasks.live === current.tasks.live)
  ) {
    return;
  }
  appAtomRegistry.set(nablaViewsAtom, views);
}

export function useNablaViews(): NablaViewsBadges | null {
  return useAtomValue(nablaViewsAtom);
}

export function setNablaViewRowsShown(shown: boolean): void {
  appAtomRegistry.set(nablaViewRowsShownAtom, shown);
}

/** Whether the person can see the two rows, so that Nabla counts what waits elsewhere when not. */
export const nablaViewRowsShown = {
  current: () => appAtomRegistry.get(nablaViewRowsShownAtom),
  subscribe: (onChange: () => void) =>
    appAtomRegistry.subscribe(nablaViewRowsShownAtom, () => onChange()),
};
