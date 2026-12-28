import type {
  EnvironmentId,
  NablaInstalledAgent,
  ProviderDriverKind,
  ProviderInstanceId,
} from "@nabla-engine/contracts";

import { isProviderInstancePickerReady, type ProviderInstanceEntry } from "../providerInstances";
import { usePrimaryEnvironmentId } from "../state/environments";
import { useNablaAgentsSnapshot } from "./nablaAgents";
import { type NablaComputer, useNablaComputer } from "./nablaComputers";
import { useNablaEmbedded } from "./nablaEmbedded";

/** A program on the chat's computer that Chat has no models of until the person signs in. */
export interface NablaSignIn {
  readonly agentId: string;
  readonly name: string;
  readonly driver: ProviderDriverKind;
  readonly instanceId: ProviderInstanceId | null;
  /** The person's other computer it is on. */
  readonly computer?: NablaComputer;
}

/**
 * Nabla keeps a signed-out provider off in the engine (interface 8a), so the model picker lists it
 * nowhere, or cannot use it. `ready` are the providers that work: their answer is the newer one.
 */
export function nablaSignIns(
  installed: ReadonlyArray<NablaInstalledAgent>,
  ready: ReadonlyArray<{ readonly instanceId: ProviderInstanceId }>,
): ReadonlyArray<NablaSignIn> {
  // Two agents may share one account; its first agent stands for it.
  const seen = new Set<string>(ready.map((entry) => entry.instanceId));
  return installed.flatMap(({ agentId, name, driver, instanceId, refusal }) => {
    if (refusal?.code !== "signed_out" || driver === null) return [];
    if (instanceId !== null) {
      if (seen.has(instanceId)) return [];
      seen.add(instanceId);
    }
    return [{ agentId, name, driver, instanceId }];
  });
}

/** Of this computer, or of another of the person's: Agent Hub signs in no program anywhere else. */
export function useNablaSignIns(
  environmentId: EnvironmentId | null,
  entries: ReadonlyArray<ProviderInstanceEntry>,
): ReadonlyArray<NablaSignIn> {
  const here = usePrimaryEnvironmentId() === environmentId;
  const computer = useNablaComputer(here ? null : environmentId);
  const { installed } = useNablaAgentsSnapshot(here || computer ? environmentId : null);
  const signIns = nablaSignIns(installed, entries.filter(isProviderInstancePickerReady));
  return computer ? signIns.map((signIn) => ({ ...signIn, computer })) : signIns;
}

const NO_ENTRIES: ReadonlyArray<ProviderInstanceEntry> = [];

/** The providers of Chat that wait for a sign-in. None outside Nabla, which has nowhere to do it. */
export function useNablaSignedOut(
  environmentId: EnvironmentId | null,
): ReadonlyArray<ProviderInstanceId> {
  const signIns = useNablaSignIns(useNablaEmbedded() ? environmentId : null, NO_ENTRIES);
  return signIns.flatMap(({ instanceId }) => (instanceId === null ? [] : [instanceId]));
}

/** Whether the person picked a provider that can answer, other than the chat's `own`. */
export function goesOnElsewhere(
  entries: ReadonlyArray<ProviderInstanceEntry>,
  picked: ProviderInstanceId | null,
  own: ProviderInstanceId | null,
): boolean {
  if (picked === null || picked === own) return false;
  return entries.some(
    (entry) => entry.instanceId === picked && isProviderInstancePickerReady(entry),
  );
}

/**
 * The providers for a started chat on `own`. A chat whose provider is off goes on with another one,
 * and Nabla switches a provider off when its account is signed out: the chat would change its
 * program without a word. This one stays on it, and the chat says that it is signed out. Returns
 * `entries` itself when there is nothing to keep.
 */
export function keepSignedOut(
  entries: ReadonlyArray<ProviderInstanceEntry>,
  signedOut: ReadonlyArray<ProviderInstanceId>,
  own: ProviderInstanceId | null | undefined,
): ReadonlyArray<ProviderInstanceEntry> {
  const kept = entries.find((entry) => entry.instanceId === own && !entry.enabled);
  if (kept === undefined || !signedOut.includes(kept.instanceId)) return entries;
  // Its message says that it is off, which is not what the person can do something about.
  const { message: _message, ...snapshot } = kept.snapshot;
  const known = { enabled: true, installed: true, status: "error" } as const;
  const waiting: ProviderInstanceEntry = {
    ...kept,
    ...known,
    snapshot: { ...snapshot, ...known, auth: { status: "unauthenticated" } },
  };
  return entries.map((entry) => (entry === kept ? waiting : entry));
}
