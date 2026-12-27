import { useAtomValue } from "@effect/atom-react";
import {
  managedRelaySessionAtom,
  setManagedRelaySession,
} from "@nabla-engine/client-runtime/relay";
import * as Effect from "effect/Effect";

import { appAtomRegistry } from "../rpc/atomRegistry";

export function deactivateManagedRelayAuthentication(): void {
  setManagedRelaySession(appAtomRegistry, null);
}

export function activateManagedRelayAuthentication(
  accountId: string,
  readClerkToken: () => Promise<string | null>,
): void {
  setManagedRelaySession(appAtomRegistry, {
    accountId,
    readClerkToken,
  });
}

export interface ManagedAuthState {
  readonly isLoaded: boolean;
  readonly isSignedIn: boolean;
  readonly userId: string | null;
  readonly getToken: (options?: unknown) => Promise<string | null>;
}

const DISABLED_MANAGED_AUTH: ManagedAuthState = {
  isLoaded: true,
  isSignedIn: false,
  userId: null,
  getToken: async () => null,
};

/** Disabled managed-auth hook: Nabla runs without Clerk or hosted relay auth. */
export function useManagedAuth(_options?: unknown): ManagedAuthState {
  const session = useAtomValue(managedRelaySessionAtom);
  if (session === null) return DISABLED_MANAGED_AUTH;
  return {
    isLoaded: true,
    isSignedIn: true,
    userId: session.accountId,
    getToken: () => Effect.runPromise(session.readClerkToken()),
  };
}
