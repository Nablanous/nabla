import { useAtomValue } from "@effect/atom-react";
import {
  AuthOrchestrationOperateScope,
  isNablaInstanceId,
  type ProviderApprovalDecision,
  type RuntimeRequestId,
  type ScopedThreadRef,
} from "@nabla-engine/contracts";
import type { ChildThreadApproval } from "@nabla-engine/client-runtime/state/thread-requests";
import { fullAccessOverrideExplanation } from "@nabla-engine/client-runtime/state/thread-requests";
import {
  isAtomCommandInterrupted,
  squashAtomCommandFailure,
} from "@nabla-engine/client-runtime/state/runtime";
import { useState } from "react";
import { NablaApprovalCard } from "../../nabla/NablaApprovalCard";
import { useNablaEmbedded } from "../../nabla/nablaEmbedded";
import { useEnvironmentProviders } from "../../state/environments";
import { useEnvironmentScope } from "../../state/session";
import { childThreadApprovalsAtom, threadEnvironment } from "../../state/threads";
import { useAtomCommand } from "../../state/use-atom-command";
import { ComposerPendingApprovalActions } from "./ComposerPendingApprovalActions";

function approvalSourceLabel(entry: ChildThreadApproval, agentName: string | undefined): string {
  if (!agentName) return entry.title;
  const trimmedTitle = entry.title.trim();
  if (
    trimmedTitle.length === 0 ||
    trimmedTitle.toLowerCase() === agentName.toLowerCase() ||
    trimmedTitle.toLowerCase().startsWith(`${agentName.toLowerCase()} `)
  ) {
    return trimmedTitle || agentName;
  }
  return `${agentName} (${trimmedTitle})`;
}

function ChildApproval({ entry }: { entry: ChildThreadApproval }) {
  const insideNabla = useNablaEmbedded();
  const providers = useEnvironmentProviders().get(entry.thread.environmentId);
  const memberName =
    entry.providerInstanceId && isNablaInstanceId(entry.providerInstanceId)
      ? providers?.find((provider) => provider.instanceId === entry.providerInstanceId)?.displayName
      : undefined;
  const sourceLabel = approvalSourceLabel(entry, memberName ?? undefined);
  const canRespond = useEnvironmentScope(entry.thread.environmentId, AuthOrchestrationOperateScope);
  const respond = useAtomCommand(threadEnvironment.respondToApproval, { reportFailure: false });
  const [responding, setResponding] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { approval } = entry;
  const submit = async (requestId: RuntimeRequestId, decision: ProviderApprovalDecision) => {
    if (!canRespond || responding) return;
    setResponding(true);
    setError(null);
    const result = await respond({
      environmentId: entry.thread.environmentId,
      input: { threadId: entry.thread.threadId, requestId, decision },
    });
    if (result._tag === "Failure" && !isAtomCommandInterrupted(result)) {
      const failure = squashAtomCommandFailure(result);
      setError(failure instanceof Error ? failure.message : "Failed to submit approval decision.");
    }
    setResponding(false);
    return result;
  };
  if (insideNabla) {
    return (
      <NablaApprovalCard
        aria-label={`Approval from ${sourceLabel}`}
        source={sourceLabel}
        approval={approval}
        disabled={!canRespond || responding}
        onDecide={(decision) => void submit(approval.requestId, decision)}
        error={error === null ? null : "Couldn't send your answer. Try again."}
      />
    );
  }
  return (
    <section
      aria-label={`Approval from ${sourceLabel}`}
      className="rounded-lg border border-border bg-background p-3 text-xs"
    >
      <p className="mb-2 font-medium">Approval needed from {sourceLabel}</p>
      <pre className="max-h-40 overflow-auto whitespace-pre-wrap break-words font-mono">
        {approval.detail || approval.requestKind}
      </pre>
      {approval.appName ? <p className="mt-2 text-muted-foreground">{approval.appName}</p> : null}
      {approval.responseCapability !== "live" ? (
        <p className="mt-2 text-warning">The agent stopped. Restart it to respond.</p>
      ) : null}
      {approval.reason ? <p className="mt-2 text-muted-foreground">{approval.reason}</p> : null}
      {approval.fullAccessOverride ? (
        <p className="mt-2 text-muted-foreground">
          {fullAccessOverrideExplanation(approval.fullAccessOverride)}
        </p>
      ) : null}
      <div className="mt-2 flex flex-wrap gap-2">
        <ComposerPendingApprovalActions
          presentation="inline"
          requestId={approval.requestId}
          isResponding={responding}
          canRespond={approval.responseCapability === "live"}
          disabled={!canRespond}
          options={approval.options}
          onRespondToApproval={submit}
        />
      </div>
      {error !== null ? (
        <p role="alert" className="mt-2 text-destructive">
          {error}
        </p>
      ) : null}
    </section>
  );
}

export function ChildThreadApprovals({ threadRef }: { threadRef: ScopedThreadRef | null }) {
  const approvals = useAtomValue(childThreadApprovalsAtom(threadRef));
  if (approvals.length === 0) return null;
  return (
    <div className="mb-2 flex max-h-80 flex-col gap-2 overflow-auto">
      {approvals.map((entry) => (
        <ChildApproval
          key={JSON.stringify([
            entry.thread.environmentId,
            entry.thread.threadId,
            entry.approval.requestId,
          ])}
          entry={entry}
        />
      ))}
    </div>
  );
}
