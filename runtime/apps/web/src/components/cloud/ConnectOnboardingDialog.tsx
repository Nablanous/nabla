import { lazy, Suspense, useState } from "react";

import { useManagedAuth } from "~/cloud/managedAuth";
import { hasCloudPublicConfig } from "~/cloud/publicConfig";

const ConfiguredConnectOnboardingDialog = lazy(() =>
  import("./ConfiguredConnectOnboardingDialog").then((module) => ({
    default: module.ConfiguredConnectOnboardingDialog,
  })),
);

export interface ConnectOnboardingRequest {
  readonly account: string;
  readonly id: number;
}

export function ConnectOnboardingDialog() {
  if (!hasCloudPublicConfig()) return null;

  return <ConnectOnboardingDialogHost />;
}

function ConnectOnboardingDialogHost() {
  const { isLoaded, isSignedIn, userId } = useManagedAuth();
  // Start undefined so an existing account never looks like a fresh sign-in.
  const [observedAccount, setObservedAccount] = useState<string | null | undefined>(undefined);
  const [requestSeq, setRequestSeq] = useState(0);
  const [onboardingRequest, setOnboardingRequest] = useState<ConnectOnboardingRequest | null>(null);
  const [hasTriggeredOnboarding, setHasTriggeredOnboarding] = useState(false);

  let nextOnboardingRequest = onboardingRequest;

  // A signed-in snapshot without userId is incomplete; recording signed-out would fake a fresh sign-in.
  if (isLoaded && !(isSignedIn && !userId)) {
    const nextAccount = isSignedIn && userId ? userId : null;
    if (nextAccount !== observedAccount) {
      setObservedAccount(nextAccount);
      if (observedAccount !== undefined && nextAccount !== null) {
        const nextId = requestSeq + 1;
        setRequestSeq(nextId);
        nextOnboardingRequest = { account: nextAccount, id: nextId };
        setHasTriggeredOnboarding(true);
      }
    }
  }

  if (nextOnboardingRequest !== null && (!isSignedIn || userId !== nextOnboardingRequest.account)) {
    nextOnboardingRequest = null;
  }

  if (nextOnboardingRequest !== onboardingRequest) {
    setOnboardingRequest(nextOnboardingRequest);
  }

  if (!hasTriggeredOnboarding) return null;

  return (
    <Suspense fallback={null}>
      <ConfiguredConnectOnboardingDialog
        onboardingRequest={onboardingRequest}
        onComplete={() => setOnboardingRequest(null)}
      />
    </Suspense>
  );
}
