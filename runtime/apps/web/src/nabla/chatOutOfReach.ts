import {
  AVAILABLE_CONNECTION_STATE,
  type SupervisorConnectionState,
} from "@nabla-engine/client-runtime/connection";
import { useAtomValue } from "@effect/atom-react";
import * as Option from "effect/Option";
import { AsyncResult, Atom } from "effect/reactivity";

import { environmentCatalog } from "../connection/catalog";
import { useAllEnvironmentShellsBootstrapped, useServerConfigs } from "../state/entities";
import { primaryEnvironmentIdAtom } from "../state/primaryEnvironment";
import { environmentShell } from "../state/shell";
import { useAtomCommand } from "../state/use-atom-command";

/**
 * Why this computer's Chat is out of reach, or null while it may still answer. A computer that sent
 * its projects once keeps them on screen, so only one that never did counts. Its first two attempts
 * are a start; later ones count while they run, so the page does not blink with each of them.
 */
export function outOfReachReason(
  connection: SupervisorConnectionState,
  hasProjects: boolean,
): string | null {
  if (hasProjects || !connection.desired) return null;
  if (connection.phase !== "blocked" && connection.attempt <= 2) return null;
  return connection.lastFailure?.message ?? "";
}

const chatOutOfReachAtom = Atom.make((get) => {
  const environmentId = get(primaryEnvironmentIdAtom);
  if (environmentId === null) return null;
  const connection = AsyncResult.getOrElse(
    get(environmentCatalog.stateAtom(environmentId)),
    () => AVAILABLE_CONNECTION_STATE,
  );
  const { snapshot } = get(environmentShell.stateValueAtom(environmentId));
  const detail = outOfReachReason(connection, Option.isSome(snapshot));
  return detail === null ? null : { environmentId, detail };
}).pipe(Atom.withLabel("nabla:chat-out-of-reach"));

/** What the page says and does when this computer's Chat never answered, or null. */
export function useChatOutOfReach(): {
  readonly detail: string;
  readonly onRetry: () => void;
} | null {
  const lost = useAtomValue(chatOutOfReachAtom);
  const retry = useAtomCommand(environmentCatalog.retryNow, { reportFailure: false });
  if (lost === null) return null;
  return { detail: lost.detail, onRetry: () => void retry(lost.environmentId) };
}

/**
 * Whether this computer has said what it has: its projects, and whether it takes a chat without one.
 * Before that an empty list means nothing yet, so the page must not ask for a first project.
 */
export function useChatAnswered(): boolean {
  const bootstrapped = useAllEnvironmentShellsBootstrapped();
  const outOfReach = useAtomValue(chatOutOfReachAtom) !== null;
  const primary = useAtomValue(primaryEnvironmentIdAtom);
  const configs = useServerConfigs();
  return bootstrapped && !outOfReach && (primary === null || configs.has(primary));
}
