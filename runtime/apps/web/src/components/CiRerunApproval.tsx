import {
  AuthAccessWriteScope,
  type AuthCiRerunRequest,
  type EnvironmentId,
} from "@nabla-engine/contracts";
import { useState } from "react";
import { authEnvironment } from "../state/auth";
import { useEnvironments } from "../state/environments";
import { useEnvironmentQuery } from "../state/query";
import { useEnvironmentScope } from "../state/session";
import { useAtomCommand } from "../state/use-atom-command";
import { Button } from "./ui/button";
import {
  Dialog,
  DialogPopup,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogPanel,
  DialogFooter,
} from "./ui/dialog";

export function CiRerunApproval() {
  const { environments } = useEnvironments();
  return environments.map((env) =>
    env.connection.phase === "connected" ? (
      <Pending key={env.environmentId} environmentId={env.environmentId} />
    ) : null,
  );
}

function Pending({ environmentId }: { readonly environmentId: EnvironmentId }) {
  const enabled = useEnvironmentScope(environmentId, AuthAccessWriteScope);
  const access = useEnvironmentQuery(
    enabled ? authEnvironment.accessChanges({ environmentId, input: null }) : null,
  );
  const request =
    access.data?.type === "snapshot" ? access.data.payload.ciRerunRequests?.[0] : undefined;
  return enabled && request ? (
    <Decision key={request.id} environmentId={environmentId} request={request} />
  ) : null;
}

function Decision({
  environmentId,
  request,
}: {
  readonly environmentId: EnvironmentId;
  readonly request: AuthCiRerunRequest;
}) {
  const decide = useAtomCommand(authEnvironment.decideCiRerun);
  const [sending, setSending] = useState(false);
  const respond = async (approve: boolean) => {
    if (sending) return;
    setSending(true);
    const result = await decide({ environmentId, input: { id: request.id, approve } });
    if (result._tag === "Failure") setSending(false);
  };
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) void respond(false);
      }}
    >
      <DialogPopup showCloseButton={false}>
        <DialogHeader>
          <DialogTitle>Rerun GitHub Actions?</DialogTitle>
          <DialogDescription>
            An agent requested a one-time rerun for {request.repository} #{request.number}. This
            request expires in two minutes.
          </DialogDescription>
        </DialogHeader>
        <DialogPanel>
          <code className="break-all">{request.headSha}</code>
          <ul className="mt-3 space-y-1">
            {request.jobs.map((job) => (
              <li key={job.id} className="break-words">
                Job {job.id} · <bdi>{job.name}</bdi>
              </li>
            ))}
          </ul>
        </DialogPanel>
        <DialogFooter>
          <Button variant="outline" disabled={sending} onClick={() => void respond(false)}>
            Deny
          </Button>
          <Button disabled={sending} onClick={() => void respond(true)}>
            Rerun once
          </Button>
        </DialogFooter>
      </DialogPopup>
    </Dialog>
  );
}
