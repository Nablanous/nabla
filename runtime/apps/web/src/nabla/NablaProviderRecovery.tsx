import { useAtomValue } from "@effect/atom-react";
import { AuthOrchestrationReadScope } from "@nabla-engine/contracts";
import { useEffect, useRef, useState } from "react";
import { AppRouteModal, AppRouteModalClose } from "../components/AppRouteModal";
import { getIncompatibleVersion } from "../components/chat/ProviderStatusBanner";
import { ProviderSettingsPanel } from "../components/settings/ProviderSettingsPanel";
import { useCloseAppModal } from "../components/sidebar/mainAppLocation";
import { Button } from "../components/ui/button";
import {
  Dialog,
  DialogHeader,
  DialogPanel,
  DialogPopup,
  DialogTitle,
} from "../components/ui/dialog";
import { formatProviderDriverKindLabel } from "../providerModels";
import { useEnvironment, usePrimaryEnvironmentId } from "../state/environments";
import { useEnvironmentQuery } from "../state/query";
import { providersIgnoringCheckedAtAtom, serverEnvironment } from "../state/server";
import { useEnvironmentScope } from "../state/session";
import { useAtomCommand } from "../state/use-atom-command";
import { nablaAgentsAtom } from "./nablaAgents";
import { useNablaComputer } from "./nablaComputers";
import { openInNabla, providerRecoveryAgents, type providerRecoveryTarget } from "./nablaOpen";
import { useNablaSignedOut } from "./nablaSignIns";
import { recoveryStep } from "./providerTrouble";

type Target = NonNullable<ReturnType<typeof providerRecoveryTarget>>;

export function NablaProviderRecovery({ target }: { readonly target: Target }) {
  const { environmentId, instanceId } = target;
  const close = useCloseAppModal();
  const primary = usePrimaryEnvironmentId();
  const environment = useEnvironment(environmentId);
  const local =
    primary === environmentId && environment?.entry.target._tag === "PrimaryConnectionTarget";
  const computer = useNablaComputer(primary === environmentId ? null : environmentId);
  const connected = environment?.connection.phase === "connected";
  const canRead = useEnvironmentScope(environmentId, AuthOrchestrationReadScope);
  const listing = useEnvironmentQuery(
    (local || computer) && connected && canRead ? nablaAgentsAtom(environmentId) : null,
  );
  const providers = useAtomValue(providersIgnoringCheckedAtAtom(environmentId));
  const provider = providers.find(
    (row) =>
      row.instanceId === instanceId &&
      (target.driver === undefined || target.driver === row.driver),
  );
  const refresh = useAtomCommand(serverEnvironment.refreshProviders, {
    label: "Refresh provider status",
  });
  const recheck = () => {
    void refresh({ environmentId, input: { instanceId, refreshModels: true } });
  };
  const [setup, setSetup] = useState(false);
  const [unlisted, setUnlisted] = useState(false);
  // Nabla has its signed-out provider off, and the engine asks no provider that is off.
  const signedOut = useNablaSignedOut(environmentId).includes(instanceId);
  const step = recoveryStep(
    provider,
    signedOut,
    provider ? getIncompatibleVersion(provider) : null,
  );
  // Nabla signs in another computer's account; whatever else that one needs is done there.
  const agents =
    (local || (computer && step.signIn)) && provider && listing.isSuccess && listing.data
      ? providerRecoveryAgents(instanceId, provider.driver, listing.data)
      : [];
  const open = (agentId: string) => {
    const away = computer ? { environmentId } : {};
    if (openInNabla({ place: "agents", agentId, ...step, ...away }, recheck)) void close();
    else setUnlisted(true);
  };
  const exact = agents.length === 1 ? agents[0] : undefined;
  const forwarded = useRef(false);
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- 등록 목록이 도착한 뒤 호스트에 현재 경로를 한 번만 넘긴다
  useEffect(() => {
    if (!exact || forwarded.current || setup || unlisted) return;
    forwarded.current = true;
    open(exact.agentId);
  }, [exact, open, setup, unlisted]);

  const device =
    environment?.label && environment.label !== environmentId
      ? environment.label
      : local
        ? "This computer"
        : "Remote device";
  const name = provider?.displayName?.trim();
  const label =
    name && name !== instanceId
      ? name
      : provider
        ? formatProviderDriverKindLabel(provider.driver)
        : "Provider";
  if (setup && connected && provider) {
    return (
      <AppRouteModal label="Provider setup" onClose={recheck}>
        <header className="flex items-center justify-between gap-3 px-5 py-3">
          <h2 className="truncate text-sm font-medium">
            {label} · {device}
          </h2>
          <AppRouteModalClose />
        </header>
        <ProviderSettingsPanel environmentId={environmentId} instanceId={instanceId} scoped />
      </AppRouteModal>
    );
  }
  if ((exact && !unlisted) || (listing.isPending && !listing.data)) return null;
  return (
    <Dialog
      open
      onOpenChange={(next) => {
        if (!next) void close();
      }}
    >
      <DialogPopup>
        <DialogHeader>
          <DialogTitle>Choose an account</DialogTitle>
        </DialogHeader>
        <DialogPanel>
          <div className="divide-y">
            {!unlisted &&
              agents.map((agent, index) => (
                <div className="flex items-center justify-between gap-4 py-3" key={agent.agentId}>
                  <span className="truncate text-sm">
                    {agent.name && agent.name !== agent.agentId
                      ? agent.name
                      : `Account ${index + 1}`}
                  </span>
                  <Button size="sm" variant="outline" onClick={() => open(agent.agentId)}>
                    Open
                  </Button>
                </div>
              ))}
            <div className="flex items-center justify-between gap-4 py-3">
              <div className="min-w-0">
                <div className="truncate text-sm">{label}</div>
                <div className="truncate text-xs text-muted-foreground">{device}</div>
              </div>
              <Button size="sm" disabled={!connected || !provider} onClick={() => setSetup(true)}>
                Open setup
              </Button>
            </div>
          </div>
          {!connected || !provider ? (
            <p className="text-sm text-muted-foreground">Reconnect to check this account.</p>
          ) : null}
        </DialogPanel>
      </DialogPopup>
    </Dialog>
  );
}
