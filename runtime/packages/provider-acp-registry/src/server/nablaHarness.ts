import {
  isNablaHarnessStartError,
  NablaHarnessStartError,
} from "@nabla-engine/provider-core/server/failure";
import type { AcpAdapterV2Flavor } from "@nabla-engine/provider-acp/server/adapter";

import type { AcpRegistrySettings } from "../settings.ts";

/** Nabla: whether Nabla starts this agent itself, with its launcher (`backend/harness_launch.py`). */
export const isNablaHarness = (
  settings: Pick<AcpRegistrySettings, "source" | "harness">,
): boolean => settings.source === "local" && settings.harness !== "";

/** The one line of the launcher, or of Nabla's plugin in the agent, when the agent does not start. */
const NABLA_SAID = /^\s*(?:Error: )?nabla: (\S[^\r\n]{0,498})\r?$/mu;
/** The launcher's exit status when starting it again can work before a person does anything. */
const TRY_AGAIN = 3;

/** Why Nabla did not start its agent, or undefined when the agent ended for a reason of its own. */
export function harnessExitCause(exit: {
  readonly code: number | undefined;
  readonly stderr: string;
}): NablaHarnessStartError | undefined {
  const reason = NABLA_SAID.exec(exit.stderr)?.[1]?.trim();
  return reason === undefined
    ? undefined
    : new NablaHarnessStartError({ reason, retryable: exit.code === TRY_AGAIN });
}

/** That reason in what a session or a check failed with. */
export function harnessStartError(failure: unknown): NablaHarnessStartError | undefined {
  const cause =
    typeof failure === "object" && failure !== null && "cause" in failure
      ? failure.cause
      : undefined;
  return isNablaHarnessStartError(cause) ? cause : undefined;
}

/** What every agent that Nabla starts shares. */
export const nablaHarnessFlavor = {
  // A turn that waits for a person is not started again and again: the reason shows at once.
  requiresSignIn: (cause) => harnessStartError(cause)?.retryable === false,
} satisfies Partial<AcpAdapterV2Flavor>;
