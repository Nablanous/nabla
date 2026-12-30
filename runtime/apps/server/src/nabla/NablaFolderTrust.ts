import type { NablaFolderTrust as Answer, ThreadId } from "@nabla-engine/contracts";
import type * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import { NablaFolderTrust } from "@nabla-engine/provider-core/server/ProviderHost";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";

import * as NablaControlPlane from "./NablaControlPlane.ts";

export { NablaFolderTrust };

type Policy = ProviderAdapter.ProviderAdapterV2RuntimePolicy;

/** No answer. Every agent then leaves the project's settings out (`folderStart`). */
const NOT_READ: Answer = { agents: {}, roots: [] };

/** The person's answers, from Nabla. Nothing is kept here: the next message reads them again. */
const make = Effect.gen(function* () {
  const controlPlane = yield* NablaControlPlane.NablaControlPlane;
  const answerFor = Effect.fn("NablaFolderTrust.answerFor")(function* (
    folder: string | null,
    threadId?: ThreadId,
  ) {
    if (folder === null) return NOT_READ;
    return yield* controlPlane
      .folderTrust({ folder, ...(threadId === undefined ? {} : { threadId }) })
      .pipe(
        Effect.catch((error) =>
          Effect.logWarning("Nabla did not say what a project folder may start", { error }).pipe(
            Effect.as(NOT_READ),
          ),
        ),
      );
  });
  const read = Effect.fn("NablaFolderTrust.read")(function* (policy: Policy, threadId?: ThreadId) {
    const folderTrust = yield* answerFor(policy.cwd, threadId);
    return { ...policy, folderTrust };
  });
  return NablaFolderTrust.of({
    answerFor,
    read,
    unread: (policy) => ({ ...policy, folderTrust: NOT_READ }),
  });
});

export const layer = Layer.effect(NablaFolderTrust, make);
