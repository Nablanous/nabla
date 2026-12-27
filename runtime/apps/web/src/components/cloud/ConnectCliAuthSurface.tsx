import { readConnectAuthorizeRequest } from "@nabla-engine/shared/connectAuth";
import { useEffect, useRef, useState } from "react";

import { buildConnectCliClerkAuthorizeUrl } from "../../cloud/connectCliAuth";
import { useManagedAuth } from "../../cloud/managedAuth";
import { StandalonePage, StandalonePageHeader } from "../ui/standalone-page";

const invalidLinkMessage = {
  context: "Authorization request",
  title: "This connect link is incomplete",
  description:
    "The link is missing its authorization request. Re-run `nabla-engine connect` in your terminal and open the freshly printed URL.",
} as const;

export function ConnectCliAuthorizeSurface() {
  const [request] = useState(() => readConnectAuthorizeRequest(new URL(window.location.href)));
  const { isLoaded, isSignedIn } = useManagedAuth();
  const redirecting = useRef(false);

  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- navigates the window to the authorize URL once a managed session is available
  useEffect(() => {
    if (!request || !isLoaded || !isSignedIn || redirecting.current) {
      return;
    }
    const authorizeUrl = buildConnectCliClerkAuthorizeUrl(request);
    if (!authorizeUrl) {
      return;
    }
    redirecting.current = true;
    window.location.assign(authorizeUrl);
  }, [isLoaded, isSignedIn, request]);

  if (!request) {
    return (
      <StandalonePage>
        <StandalonePageHeader {...invalidLinkMessage} />
      </StandalonePage>
    );
  }

  return (
    <StandalonePage>
      <StandalonePageHeader
        context="Browser authorization"
        title="Connecting your terminal"
        description={
          isSignedIn
            ? "Redirecting to authorize Connect for your CLI…"
            : "Hosted Connect sign-in is not enabled in this Nabla build."
        }
      />
    </StandalonePage>
  );
}
