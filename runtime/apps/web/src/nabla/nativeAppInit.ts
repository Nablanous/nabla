import { scopedThreadKey, scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import type { ClientSettings } from "@nabla-engine/contracts/settings";
import { createMemoryHistory, type RouterHistory } from "@tanstack/react-router";

import { retainThreadOverlaysForThread } from "../components/chat/threadOverlayRetention";
import { startBackgroundThreadAnnouncements } from "../components/BackgroundThreadAnnouncer";
import { startAgentOpenedPreviews } from "../components/preview/agentOpenedPreviews";
import { startMainAppLocationTracking } from "../components/sidebar/mainAppLocation";
import { startThreadNotifications } from "../components/ThreadNotificationCoordinator";
import { startGuideRunNotifications } from "./deferredGuideRuns";
import {
  subscribeComposerDraftModelReconciliation,
  subscribeDraftThreadPromotion,
  useComposerDraftStore,
} from "../composerDraftStore";
import { startHostEnvironmentLookup } from "../state/primaryEnvironment";
import {
  getClientSettings,
  startModelPreferencesMigration,
  subscribeClientSettings,
} from "../hooks/useSettings";
import { getRouter, type AppRouter } from "../router";
import { appAtomRegistry } from "../rpc/atomRegistry";
import { environmentShell } from "../state/shell";
import { installChatRouteCommands } from "../shortcuts/chatRouteCommands";
import { startWorkspaceFocus } from "../lib/workspaceFocus";
import { startI18n } from "../i18n/runtime";
import { runAfterChatStands } from "./idlePrefetch";
import { inQuickWindow } from "./quickWindow";
import { environmentThreadShells, threadEnvironment } from "../state/threads";
import { resolveThreadRouteTarget } from "../threadRoutes";

/** Writes only the runtime's own chat width and diff colors; Nabla owns page theme and fonts. */
function startNativeAppearance(): void {
  const root = document.documentElement;
  let applied: ClientSettings | null = null;
  const apply = () => {
    const settings = getClientSettings();
    const previous = applied;
    applied = settings;
    if (previous?.diffColorScheme !== settings.diffColorScheme) {
      root.dataset.diffColorScheme = settings.diffColorScheme;
    }
    if (previous?.chatWidth !== settings.chatWidth) {
      root.dataset.chatWidth = settings.chatWidth;
    }
  };
  subscribeClientSettings(apply);
  apply();
}

function startThreadOverlayRetention(router: AppRouter): void {
  router.subscribe("onResolved", () => {
    const target = resolveThreadRouteTarget(router.state.matches.at(-1)?.params ?? {});
    const draftSession =
      target?.kind === "draft"
        ? useComposerDraftStore.getState().getDraftSession(target.draftId)
        : null;
    const threadRef =
      target?.kind === "server"
        ? target.threadRef
        : draftSession
          ? scopeThreadRef(draftSession.environmentId, draftSession.threadId)
          : null;
    retainThreadOverlaysForThread(threadRef ? scopedThreadKey(threadRef) : null);
  });
}

/**
 * Native-only subset of `startAppServices`: avoids statically pulling desktop/Electron, custom
 * theme palette, window-title, and standalone browser host modules into the initial Chat bundle.
 */
export function startNativeAppServices({
  history,
}: { readonly history?: RouterHistory } = {}): AppRouter {
  const router = getRouter(history ?? createMemoryHistory({ initialEntries: ["/"] }), {
    basepath: "/",
  });
  startNativeAppearance();
  startI18n();
  startHostEnvironmentLookup();
  startModelPreferencesMigration();
  const quick = inQuickWindow();
  if (!quick) startAgentOpenedPreviews();
  installChatRouteCommands(router);
  startThreadOverlayRetention(router);
  subscribeDraftThreadPromotion({
    registry: appAtomRegistry,
    threadShellAtom: environmentThreadShells.quietThreadShellAtom,
    threadRefsAtom: environmentThreadShells.threadRefsAtom,
  });
  subscribeComposerDraftModelReconciliation({
    registry: appAtomRegistry,
    threadShellAtom: environmentThreadShells.threadShellAtom,
    threadRefsAtom: environmentThreadShells.threadRefsAtom,
    shellStateAtom: environmentShell.stateAtom,
    pendingThreadIdsAtom: threadEnvironment.pendingThreadIdsAtom,
  });
  startMainAppLocationTracking(router);
  startWorkspaceFocus(router);
  startBackgroundThreadAnnouncements(appAtomRegistry, router);
  if (!quick) {
    startThreadNotifications(appAtomRegistry, router);
    startGuideRunNotifications(appAtomRegistry, router);
  }
  runAfterChatStands(() => {
    void import("./deferredAppServices")
      .then((module) => module.startDeferredAppServices(router, quick))
      .catch(() => undefined);
  });
  return router;
}
