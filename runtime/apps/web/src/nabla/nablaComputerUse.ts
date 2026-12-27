import {
  computerUseApproval,
  createNablaComputerUseAtoms,
  makeComputerUseThreadMarker,
} from "@nabla-engine/client-runtime/state/nabla-computer-use";
import { parseThreadKey } from "@nabla-engine/client-runtime/state/entities";
import {
  AuthOrchestrationReadScope,
  type ComputerUseRequest,
  type ComputerUseSnapshot,
  type EnvironmentId,
  type OrchestrationV2ShellSnapshot,
} from "@nabla-engine/contracts";
import { AsyncResult, Atom } from "effect/reactivity";

import { connectionAtomRuntime } from "../connection/runtime";
import type { PendingApproval } from "../session-logic";
import { serverEnvironment } from "../state/server";
import { environmentSession, sessionHasScope } from "../state/session";

// `state/threads` reads this file, so its hooks live in useNablaComputerUse. A test that replaces
// `use-atom-command` loads `state/threads` to do it, and would wait for itself.

export const computerUse = createNablaComputerUseAtoms(connectionAtomRuntime);

const NO_REQUESTS: ReadonlyArray<ComputerUseRequest> = [];
export const NO_COMPUTER_USE_APPROVALS: ReadonlyArray<PendingApproval> = [];

export const computerUseSnapshotAtom = (environmentId: EnvironmentId) =>
  computerUse.snapshot({ environmentId, input: {} });

const sameRequests = (
  left: ReadonlyArray<ComputerUseRequest>,
  right: ReadonlyArray<ComputerUseRequest>,
) => left.length === right.length && left.every(({ id }, index) => id === right[index]?.id);

/** The apps an environment's agents wait to use. Nothing is read while the setting is off. */
const requestsAtom = Atom.family((environmentId: EnvironmentId) =>
  Atom.make((get): ReadonlyArray<ComputerUseRequest> => {
    const settings = get(serverEnvironment.settingsValueAtom(environmentId));
    if (settings?.enableAgentComputerAccess !== true) return NO_REQUESTS;
    const session = get(environmentSession.sessionStateAtom(environmentId));
    if (!sessionHasScope(session, AuthOrchestrationReadScope)) return NO_REQUESTS;
    return AsyncResult.getOrElse(
      get(computerUseSnapshotAtom(environmentId)),
      (): Pick<ComputerUseSnapshot, "requests"> => ({ requests: NO_REQUESTS }),
    ).requests;
  }).pipe(
    Atom.withEquality(sameRequests),
    Atom.withLabel(`web-computer-use-requests:${environmentId}`),
  ),
);

export const computerUseApprovalsAtom = Atom.family((key: string) => {
  const { environmentId, threadId } = parseThreadKey(key);
  return Atom.make((get): ReadonlyArray<PendingApproval> => {
    const requests = get(requestsAtom(environmentId)).filter(
      (request) => request.threadId === threadId,
    );
    return requests.length === 0 ? NO_COMPUTER_USE_APPROVALS : requests.map(computerUseApproval);
  }).pipe(Atom.withLabel(`web-computer-use-approvals:${key}`));
});

/** Shell snapshots whose threads also wait on the person while an agent asks to use an app. */
export function withComputerUseRequests(
  source: (environmentId: EnvironmentId) => Atom.Atom<OrchestrationV2ShellSnapshot | null>,
) {
  return Atom.family((environmentId: EnvironmentId) => {
    const mark = makeComputerUseThreadMarker();
    return Atom.make((get): OrchestrationV2ShellSnapshot | null => {
      const snapshot = get(source(environmentId));
      return snapshot === null ? null : mark(snapshot, get(requestsAtom(environmentId)));
    }).pipe(Atom.withLabel(`web-computer-use-shell:${environmentId}`));
  });
}
