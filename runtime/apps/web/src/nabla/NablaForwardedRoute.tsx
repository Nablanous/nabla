import { useMatches } from "@tanstack/react-router";
import { type ReactNode, useEffect, useRef } from "react";

import { useCloseAppModal } from "../components/sidebar/mainAppLocation";
import { useNablaEmbedded } from "./nablaEmbedded";
import {
  nablaPlaceForSettingsPath,
  type NablaOpenRequest,
  openInNabla,
  providerRecoveryTarget,
} from "./nablaOpen";
import { NablaProviderRecovery } from "./NablaProviderRecovery";

/** A route page: it takes no props. */
type PageComponent = () => ReactNode;

/** Asks the shell for its place once, then leaves the page for the one it opened over. */
function ForwardToNabla({ request }: { readonly request: NablaOpenRequest }) {
  const closeAppModal = useCloseAppModal();
  // Strict Mode runs a mount's effect twice; the shell is asked, and the page left, once.
  const forwarded = useRef(false);
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- a route the shell owns asks the shell once on mount, then navigates back
  useEffect(() => {
    if (forwarded.current) return;
    forwarded.current = true;
    openInNabla(request);
    void closeAppModal();
  }, [closeAppModal, request]);
  return null;
}

/**
 * A route page that Nabla shows instead while its Chat tab frames this web (interface 6,
 * `nabla:open`): there the page draws nothing, asks the shell for `requestFor(pathname)` and goes
 * back. Outside Nabla it is the page itself.
 */
function forwardInsideNabla(
  Page: PageComponent,
  requestFor: (pathname: string) => NablaOpenRequest,
): PageComponent {
  return function NablaForwardedRoute() {
    const embedded = useNablaEmbedded();
    // The committed page, not the location: leaving moves the location before this unmounts.
    const match = useMatches({ select: (matches) => matches.at(-1) });
    if (!embedded) return <Page />;
    const pathname = match?.pathname ?? "";
    const target = providerRecoveryTarget(pathname, match?.search ?? {});
    if (target) return <NablaProviderRecovery key={JSON.stringify(target)} target={target} />;
    return <ForwardToNabla key={pathname} request={requestFor(pathname)} />;
  };
}

/** The engine's Settings pages: Nabla's Settings section, Agent Hub or Workspace instead. */
export const forwardSettingsInsideNabla = (Page: PageComponent) =>
  forwardInsideNabla(Page, nablaPlaceForSettingsPath);

/** The engine's Usage page: Nabla's Usage instead. */
export const forwardUsageInsideNabla = (Page: PageComponent) =>
  forwardInsideNabla(Page, () => ({ place: "usage" }));
