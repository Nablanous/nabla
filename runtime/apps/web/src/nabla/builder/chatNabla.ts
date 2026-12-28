import { useAtomValue } from "@effect/atom-react";
import type { EnvironmentId } from "@nabla-engine/contracts";

import { readPrimaryEnvironmentId } from "../../state/environments";
import { primaryEnvironmentIdAtom } from "../../state/primaryEnvironment";
import { type NablaHost, readNablaHost } from "../native/host";
import { type NablaComputer, readNablaComputers } from "../nablaComputers";
import type { NablaBuilder } from "./builderHost";
import { useHostSource } from "./useHostSource";

/** The Nabla a chat's cards read and save on: the one of the computer the chat runs on (D886). */
export interface ChatNabla {
  /** Null where this person can't press the chat's cards. */
  readonly builder: NablaBuilder | null;
  /** The person's other computer that Nabla is on. Null for this one. */
  readonly computer: NablaComputer | null;
}

const NOWHERE: ChatNabla = { builder: null, computer: null };

function nablaOf(
  host: NablaHost | null,
  environmentId: string,
  primary: string | null,
  computers: unknown,
): ChatNabla {
  if (environmentId === primary) return { builder: host?.builder ?? null, computer: null };
  const computer = readNablaComputers(computers).find((one) => one.environmentId === environmentId);
  const builder = computer && host?.builderFor?.(environmentId);
  return computer && builder ? { builder, computer } : NOWHERE;
}

/** Where a chat's cards save now, for a handler that must not trust what an earlier render saw. */
export function readChatNabla(environmentId: string): ChatNabla {
  const host = readNablaHost();
  return nablaOf(host, environmentId, readPrimaryEnvironmentId(), host?.computers?.current());
}

/** `readChatNabla` for a card, which follows the list of the person's computers as it changes. */
export function useChatNabla(environmentId: EnvironmentId): ChatNabla {
  const host = readNablaHost();
  const primary = useAtomValue(primaryEnvironmentIdAtom);
  const computers = useHostSource(host?.computers);
  return nablaOf(host, environmentId, primary, computers);
}
