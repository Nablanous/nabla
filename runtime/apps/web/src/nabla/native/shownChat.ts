import type { EnvironmentThreadShell } from "@nabla-engine/client-runtime/state/models";
import { threadRuntimeIsActive } from "@nabla-engine/client-runtime/state/models";
import type { ScopedThreadRef } from "@nabla-engine/contracts";
import type { AnyRouter } from "@tanstack/react-router";
import type { Atom, AtomRegistry } from "effect/reactivity";

import { composerDraftHasUserContent, useComposerDraftStore } from "../../composerDraftStore";
import { resolveThreadRouteTarget } from "../../threadRoutes";
import type { NablaHostSource } from "./host";

/** The conversation on screen, for a page that writes its title itself (the quick window, D841). */
export interface NablaShownChat {
  readonly threadId: string;
  readonly title: string;
  /** Its agent is at work or waits for the person. */
  readonly running: boolean;
}

/** Whether the message on screen holds words or files nobody has sent yet. */
export function hasUnsentMessage(router: Pick<AnyRouter, "state">): boolean {
  const target = resolveThreadRouteTarget(router.state.matches.at(-1)?.params ?? {});
  if (target === null) return false;
  const { getComposerDraft } = useComposerDraftStore.getState();
  return composerDraftHasUserContent(
    getComposerDraft(target.kind === "server" ? target.threadRef : target.draftId),
  );
}

/** The conversation the router shows; null for a new one nobody has sent and on other pages. */
export function shownChatSource(
  router: Pick<AnyRouter, "state" | "subscribe">,
  registry: AtomRegistry.AtomRegistry,
  threadShellAtom: (ref: ScopedThreadRef) => Atom.Atom<EnvironmentThreadShell | null>,
): NablaHostSource<NablaShownChat | null> {
  const shownThread = () => {
    const target = resolveThreadRouteTarget(router.state.matches.at(-1)?.params ?? {});
    return target?.kind === "server" ? target.threadRef : null;
  };
  let previous: NablaShownChat | null = null;
  return {
    current: () => {
      const ref = shownThread();
      const thread = ref === null ? null : registry.get(threadShellAtom(ref));
      if (thread === null) return (previous = null);
      const running = threadRuntimeIsActive(thread.runtime);
      if (
        previous?.threadId !== thread.id ||
        previous.title !== thread.title ||
        previous.running !== running
      ) {
        previous = { threadId: thread.id, title: thread.title, running };
      }
      return previous;
    },
    subscribe: (onChange) => {
      let stopThread = () => {};
      const followThread = () => {
        stopThread();
        const ref = shownThread();
        stopThread =
          ref === null ? () => {} : registry.subscribe(threadShellAtom(ref), () => onChange());
      };
      followThread();
      const stopRoute = router.subscribe("onResolved", () => {
        followThread();
        onChange();
      });
      return () => {
        stopRoute();
        stopThread();
      };
    },
  };
}
