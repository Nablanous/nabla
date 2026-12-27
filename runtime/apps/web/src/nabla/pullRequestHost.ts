import { sourceControlClients } from "@nabla-engine/client-runtime/source-control-clients";
import { PullRequestUnavailableError } from "@nabla-engine/contracts";
import * as Schema from "effect/Schema";

const isUnavailable = Schema.is(PullRequestUnavailableError);

/** The name of the host, such as GitHub, a read failed on because nobody is signed in to it here. */
export function hostToConnect(failure: unknown): string | null {
  if (!isUnavailable(failure) || failure.provider === undefined) return null;
  return failure.reason === "cli-missing" || failure.reason === "cli-unauthenticated"
    ? (sourceControlClients.find(failure.provider)?.label ?? null)
    : null;
}
