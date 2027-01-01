import {
  defaultInstanceIdForDriver,
  isNablaInstanceId,
  type ProviderInstanceId,
  type ServerProvider,
  type ServerProviderCompatibilityAdvisory,
} from "@nabla-engine/contracts";

import { formatNablaProviderName } from "./nablaTimeline.logic";

// Claude Code's check, for a program that is there and cannot run. The engine keeps the code.
const DOES_NOT_START =
  /^(?:Error: claude native binary not installed\.|Claude Agent CLI could not start\b|Claude Agent CLI is installed but failed to run\.$|Failed to execute Claude Agent CLI\b)/u;
const NO_ANSWER = /\btimed out\b/iu;
const FROM_VERSION = /^>=\s*(\d[\w.]*)$/u;

export interface NablaProviderNotice {
  readonly title: string;
  /** What the title leaves out, or null when it says all there is. */
  readonly detail: string | null;
}

/** The provider's name in Chat: the saved agent's or account's, or its program's. */
const nameOf = (status: Pick<ServerProvider, "driver" | "instanceId" | "displayName">): string =>
  formatNablaProviderName({
    instanceId: status.instanceId,
    driverKind: status.driver,
    registeredName: status.displayName,
    nablaAgentName: null,
  });

/** A failure without a recorded account can identify a direct run, never a saved agent. */
export function failedAccountName(
  providers: ReadonlyArray<ServerProvider>,
  id: ProviderInstanceId,
): string | null {
  if (isNablaInstanceId(id)) return null;
  const account = providers.find((row) => row.instanceId === id);
  if (!account?.enabled) return null;
  const peers = providers.filter(
    (row) => row.enabled && row.driver === account.driver && !isNablaInstanceId(row.instanceId),
  );
  if (peers.length < 2) return null;
  const first = defaultInstanceIdForDriver(account.driver);
  const program = nameOf({ instanceId: first, driver: account.driver });
  const name = nameOf(account);
  if (name !== program && !name.includes("@")) return name;
  const number =
    id === first ? 1 : 2 + peers.filter((row) => row.instanceId !== first).indexOf(account);
  return `${program} (Account ${number})`;
}

/** Why a chat whose provider waits for a sign-in cannot send. */
export const signInToSend = (status: Parameters<typeof nameOf>[0]): string =>
  `Sign in to ${nameOf(status)} to send a message.`;

/**
 * What Chat says about a provider that cannot answer, inside Nabla: what is wrong, and with a
 * saved agent also the program it runs on, which is the one to sign in to or install. The engine's
 * own sentences name commands, folders and error codes. Null for a state it has no words for.
 */
export function nablaProviderNotice(status: ServerProvider): NablaProviderNotice | null {
  const program = formatNablaProviderName({
    instanceId: null,
    driverKind: status.driver,
    registeredName: null,
    nablaAgentName: null,
  });
  const name = nameOf(status);
  const own = name === program;
  if (status.auth.status === "unauthenticated") {
    // The company ended this one, which the person did not do: its words say so.
    if (status.auth.ended)
      return { title: `${name} is signed out`, detail: status.message ?? null };
    return { title: `${name} is signed out`, detail: own ? null : `It runs on ${program}.` };
  }
  if (status.status !== "error") return null;
  const message = status.message ?? "";
  if (!status.installed) {
    return own
      ? { title: `${program} is not installed`, detail: null }
      : { title: `${name} is unavailable`, detail: `${program} is not installed.` };
  }
  if (DOES_NOT_START.test(message)) {
    return own
      ? { title: `${program} does not start`, detail: "Install it again." }
      : { title: `${name} is unavailable`, detail: `${program} does not start. Install it again.` };
  }
  if (NO_ANSWER.test(message)) {
    return own
      ? { title: `${program} did not answer`, detail: null }
      : { title: `${name} is unavailable`, detail: `${program} did not answer.` };
  }
  return null;
}

/** The first version this release supports, when a newer one is all the program needs. */
export const supportedFrom = (advisory: ServerProviderCompatibilityAdvisory): string | null =>
  advisory.recommendedVersion
    ? null
    : (advisory.recommendedRange?.match(FROM_VERSION)?.[1] ?? null);

/** What Agent Hub opens with the agent: the step that mends its provider, when one is known. */
export function recoveryStep(
  provider: Pick<ServerProvider, "auth"> | undefined,
  signedOut: boolean,
  incompatible: ServerProviderCompatibilityAdvisory | null,
): { readonly signIn?: true; readonly update?: true } {
  if (signedOut || provider?.auth.status === "unauthenticated") return { signIn: true };
  return incompatible && supportedFrom(incompatible) ? { update: true } : {};
}

/** A program whose version this release does not support, and which one to get. */
export function nablaVersionNotice(
  status: Pick<ServerProvider, "driver" | "version">,
  advisory: ServerProviderCompatibilityAdvisory,
): NablaProviderNotice {
  const program = formatNablaProviderName({
    instanceId: null,
    driverKind: status.driver,
    registeredName: null,
    nablaAgentName: null,
  });
  const title = `${[program, status.version].filter(Boolean).join(" ")} is not supported`;
  if (advisory.recommendedVersion)
    return { title, detail: `Use version ${advisory.recommendedVersion}.` };
  const from = supportedFrom(advisory);
  return { title, detail: from ? `Update it to ${from} or later.` : advisory.message };
}

/** The same in one line, where there is no title: the model list. */
export function nablaProviderSentence(status: ServerProvider): string | null {
  const notice = nablaProviderNotice(status);
  if (notice === null) return null;
  return notice.detail === null ? `${notice.title}.` : `${notice.title}. ${notice.detail}`;
}

/** Whether a turn failed for want of a sign-in, by the words the engine has for that. */
export const needsSignIn = (message: string, code?: string | null): boolean =>
  /^Sign in\b/u.test(message) &&
  !/^(?:api_error_40[23]|40[23]\b.*|PERMISSION_DENIED|forbidden)$/iu.test(code ?? "");
