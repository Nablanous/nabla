import {
  type ComputerUseAnswer,
  type ComputerUseRequest,
  type OrchestrationV2ShellSnapshot,
  type OrchestrationV2ThreadShell,
  type ProviderApprovalDecision,
  RuntimeRequestId,
  WS_METHODS,
} from "@nabla-engine/contracts";
import * as DateTime from "effect/DateTime";
import type { Atom } from "effect/reactivity";

import type { EnvironmentRegistry } from "../connection/registry.ts";
import {
  createEnvironmentRpcCommand,
  createEnvironmentRpcSubscriptionAtomFamily,
} from "./runtime.ts";
import type { ThreadPendingApproval } from "./threadRequests.ts";

/** Per environment: the program that moves its apps, and the apps its agents wait to use. */
export function createNablaComputerUseAtoms<R, E>(
  runtime: Atom.AtomRuntime<EnvironmentRegistry | R, E>,
) {
  return {
    snapshot: createEnvironmentRpcSubscriptionAtomFamily(runtime, {
      label: "environment-data:nabla:computer-use",
      tag: WS_METHODS.nablaSubscribeComputerUse,
    }),
    answer: createEnvironmentRpcCommand(runtime, {
      label: "environment-data:nabla:computer-use:answer",
      tag: WS_METHODS.nablaAnswerComputerUse,
      concurrency: {
        mode: "singleFlight",
        key: ({ environmentId, input }) => JSON.stringify([environmentId, input.requestId]),
      },
    }),
    install: createEnvironmentRpcCommand(runtime, {
      label: "environment-data:nabla:computer-use:install",
      tag: WS_METHODS.nablaInstallComputerUse,
      concurrency: { mode: "singleFlight", key: ({ environmentId }) => environmentId },
    }),
  };
}

const OPTIONS = [
  { decision: "accept", label: "Allow in this chat" },
  { decision: "acceptForSession", label: "Always allow" },
  { decision: "decline", label: "Deny" },
] satisfies ThreadPendingApproval["options"];

/** An agent's request to use an app, as the approval card a thread shows for its runtime's own. */
export const computerUseApproval = ({
  id,
  app,
  createdAt,
}: ComputerUseRequest): ThreadPendingApproval => ({
  requestId: RuntimeRequestId.make(id),
  requestKind: "permission",
  createdAt,
  appName: app.name,
  // The name is what the app calls itself; the id says which program it is.
  detail: app.id,
  options: OPTIONS,
  responseCapability: "live",
});

export const computerUseAnswer = (decision: ProviderApprovalDecision): ComputerUseAnswer => {
  switch (decision) {
    case "accept":
      return "allow";
    case "acceptForSession":
    case "acceptAlways":
      return "always";
    case "decline":
    case "cancel":
      return "deny";
  }
};

/**
 * Marks the threads whose agent waits to use an app, so lists, badges and notifications say that
 * they need the person. A thread is copied once per request, because lists compare by identity.
 */
export function makeComputerUseThreadMarker() {
  const marked = new WeakMap<
    OrchestrationV2ThreadShell,
    { readonly requestId: string; readonly thread: OrchestrationV2ThreadShell }
  >();
  const mark = (thread: OrchestrationV2ThreadShell, { id, createdAt }: ComputerUseRequest) => {
    const known = marked.get(thread);
    if (known?.requestId === id) return known.thread;
    const next: OrchestrationV2ThreadShell = {
      ...thread,
      pendingRuntimeRequest: {
        id: RuntimeRequestId.make(id),
        kind: "permission",
        createdAt: DateTime.makeUnsafe(createdAt),
        blocking: true,
      },
    };
    marked.set(thread, { requestId: id, thread: next });
    return next;
  };
  return (
    snapshot: OrchestrationV2ShellSnapshot,
    requests: ReadonlyArray<ComputerUseRequest>,
  ): OrchestrationV2ShellSnapshot => {
    if (requests.length === 0) return snapshot;
    return {
      ...snapshot,
      threads: snapshot.threads.map((thread) => {
        const request = requests.find(({ threadId }) => threadId === thread.id);
        return request === undefined || thread.pendingRuntimeRequest !== null
          ? thread
          : mark(thread, request);
      }),
    };
  };
}
