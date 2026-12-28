import { useAtomValue } from "@effect/atom-react";
import type { EnvironmentId } from "@nabla-engine/contracts";
import { type AnyRouter, useRouterState } from "@tanstack/react-router";
import { create } from "zustand";

import { useComposerDraftStore } from "../composerDraftStore";
import { useThreadRouteTarget } from "../hooks/useThreadRouteTarget";
import { appAtomRegistry } from "../rpc/atomRegistry";
import { primaryEnvironmentIdAtom } from "../state/primaryEnvironment";
import { resolveThreadRouteTarget } from "../threadRoutes";
import { takeChatRequest } from "./chatRequestOrder";
import {
  chatCanShowPages,
  chatStartKey,
  makeNablaEnvironmentOpener,
  nablaChatScope,
  type NablaChatScope,
  nablaEnvironmentPage,
  type NablaEnvironmentRequest,
} from "./openEnvironment.logic";

// The name Nabla gave the computer, shown until this client's own list names it.
const labelHints = new Map<string, string>();

export function readEnvironmentLabelHint(environmentId: string): string | null {
  return labelHints.get(environmentId) ?? null;
}

// The computer Nabla Connect opened last; New thread stays on it while the Chat shows its chats.
const useConnectSelection = create<{ readonly environmentId: EnvironmentId | null }>(() => ({
  environmentId: null,
}));

export function setConnectSelection(environmentId: EnvironmentId | null): void {
  useConnectSelection.setState({ environmentId });
}

function readShownEnvironmentId(router: AnyRouter): EnvironmentId | null {
  const target = resolveThreadRouteTarget(router.state.matches.at(-1)?.params ?? {});
  if (target === null) return null;
  return target.kind === "server"
    ? target.threadRef.environmentId
    : (useComposerDraftStore.getState().getDraftSession(target.draftId)?.environmentId ?? null);
}

/** Where a new chat starts now (`nablaChatScope`), read at event time. */
export function readNablaChatScope(router: AnyRouter): NablaChatScope {
  return nablaChatScope({
    page: nablaEnvironmentPage(router.state.matches),
    selected: useConnectSelection.getState().environmentId,
    shown: readShownEnvironmentId(router),
    primary: appAtomRegistry.get(primaryEnvironmentIdAtom),
  });
}

export function readChatStartKey(router: AnyRouter): string {
  return chatStartKey(router.state.location.href, readNablaChatScope(router));
}

export function useNablaChatScope(): NablaChatScope {
  const pageEnvironmentId = useRouterState({
    select: (state) => nablaEnvironmentPage(state.matches)?.environmentId,
  });
  const selected = useConnectSelection((state) => state.environmentId);
  const routeTarget = useThreadRouteTarget();
  const draftEnvironmentId = useComposerDraftStore((store) =>
    routeTarget?.kind === "draft"
      ? (store.getDraftSession(routeTarget.draftId)?.environmentId ?? null)
      : null,
  );
  const primary = useAtomValue(primaryEnvironmentIdAtom);
  return nablaChatScope({
    page: pageEnvironmentId === undefined ? null : { environmentId: pageEnvironmentId },
    selected,
    shown:
      routeTarget?.kind === "server" ? routeTarget.threadRef.environmentId : draftEnvironmentId,
    primary,
  });
}

/** Opens the page for the computer Nabla names (interface 6, the handle's `openEnvironment`). */
export function createNablaEnvironmentOpener(
  router: AnyRouter,
): (request: NablaEnvironmentRequest) => void {
  // Showing another computer's conversation or draft ends what Connect picked.
  router.subscribe("onResolved", () => {
    const selected = useConnectSelection.getState().environmentId;
    const shown = readShownEnvironmentId(router);
    if (selected !== null && shown !== null && shown !== selected) setConnectSelection(null);
  });
  const open = makeNablaEnvironmentOpener({
    ready: () =>
      chatCanShowPages({
        matches: router.state.matches,
        primary: appAtomRegistry.get(primaryEnvironmentIdAtom),
      }),
    watch: (listener) => {
      const stopRoute = router.subscribe("onResolved", listener);
      const stopPrimary = appAtomRegistry.subscribe(primaryEnvironmentIdAtom, listener);
      return () => {
        stopRoute();
        stopPrimary();
      };
    },
    navigate: ({ environmentId, label, threadId }) => {
      setConnectSelection(environmentId);
      if (environmentId === null) {
        void router.navigate({
          to: "/nabla/environment/$environmentId",
          params: { environmentId: "invalid" },
          search: { invalid: true },
        });
        return;
      }
      if (label !== null) labelHints.set(environmentId, label);
      void router.navigate({
        to: "/nabla/environment/$environmentId",
        params: { environmentId },
        search: threadId === undefined ? {} : { thread: threadId },
      });
    },
    takeRequest: takeChatRequest,
  });
  return (request) => void open(request);
}
