import { useAtomValue } from "@effect/atom-react";
import { threadKey } from "@nabla-engine/client-runtime/state/entities";
import { computerUseAnswer } from "@nabla-engine/client-runtime/state/nabla-computer-use";
import type { ApprovalResponder } from "@nabla-engine/client-runtime/state/thread-requests";
import {
  AuthOrchestrationReadScope,
  type ComputerUseDriver,
  type EnvironmentId,
  type RuntimeRequestId,
  type ThreadId,
} from "@nabla-engine/contracts";
import { Atom } from "effect/reactivity";

import type { PendingApproval } from "../session-logic";
import { useEnvironmentQuery } from "../state/query";
import { useEnvironmentScope } from "../state/session";
import { useAtomCommand } from "../state/use-atom-command";
import {
  computerUse,
  computerUseApprovalsAtom,
  computerUseSnapshotAtom,
  NO_COMPUTER_USE_APPROVALS,
} from "./nablaComputerUse";

const NO_APPROVALS_ATOM = Atom.make(NO_COMPUTER_USE_APPROVALS).pipe(
  Atom.withLabel("web-computer-use-approvals:none"),
);

/** The apps a thread's agent waits to use, as approvals beside the ones its runtime asks for. */
export function useComputerUseApprovals(
  environmentId: EnvironmentId,
  threadId: ThreadId | null,
): {
  readonly approvals: ReadonlyArray<PendingApproval>;
  readonly respond: ApprovalResponder;
} {
  const approvals = useAtomValue(
    threadId === null
      ? NO_APPROVALS_ATOM
      : computerUseApprovalsAtom(threadKey({ environmentId, threadId })),
  );
  const answer = useAtomCommand(computerUse.answer, { reportFailure: false });
  return {
    approvals,
    respond: (requestId: RuntimeRequestId, decision) =>
      answer({ environmentId, input: { requestId, answer: computerUseAnswer(decision) } }),
  };
}

/** The program that moves an environment's apps, and how to fetch it again. */
export function useComputerUseDriver(environmentId: EnvironmentId | null): {
  readonly driver: ComputerUseDriver | null;
  readonly install: () => void;
} {
  const canRead = useEnvironmentScope(environmentId, AuthOrchestrationReadScope);
  const query = useEnvironmentQuery(
    environmentId === null || !canRead ? null : computerUseSnapshotAtom(environmentId),
  );
  const install = useAtomCommand(computerUse.install);
  return {
    driver: query.data?.driver ?? null,
    install: () => {
      if (environmentId !== null) void install({ environmentId, input: {} });
    },
  };
}
