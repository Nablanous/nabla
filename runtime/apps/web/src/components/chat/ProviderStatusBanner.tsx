import {
  type EnvironmentId,
  type ProviderInstanceId,
  type ServerProvider,
} from "@nabla-engine/contracts";
import { useAtomValue } from "@effect/atom-react";
import { memo, useRef, useState, useSyncExternalStore } from "react";
import { CircleAlertIcon, InfoIcon, TriangleAlertIcon, XIcon } from "lucide-react";
import { Alert, AlertAction, AlertDescription, AlertTitle } from "../ui/alert";
import { Button, InlineButton } from "../ui/button";
import { formatProviderDriverKindLabel } from "../../providerModels";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../ui/tooltip";
import { serverEnvironment } from "../../state/server";
import { useAtomCommand } from "../../state/use-atom-command";
import { RefreshIcon } from "../ui/refresh-icon";
import { useNablaEmbedded } from "../../nabla/nablaEmbedded";
import {
  nablaProviderNotice,
  nablaVersionNotice,
  supportedFrom,
} from "../../nabla/providerTrouble";
import "../../nabla/nablaTimeline.css";

export function getIncompatibleVersion(status: ServerProvider) {
  const compatibility = status.compatibilityAdvisory;
  if (status.status === "error" && status.auth.status === "unauthenticated") return null;
  return compatibility?.status === "broken" ||
    (status.status === "ready" && compatibility?.status === "unsupported")
    ? compatibility
    : null;
}

// Nabla: these say `error` once a check finds no CLI, so a missing one that is only a warning has
// not been checked yet, and there is nothing to tell the person.
const isBeforeFirstCheck = (status: ServerProvider): boolean =>
  ["claudeAgent", "codex", "opencode"].includes(status.driver) &&
  !status.installed &&
  status.status === "warning" &&
  status.auth.status === "unknown";

export function getProviderStatusBannerKey(status: ServerProvider | null): string | null {
  if (!status || status.status === "disabled" || isBeforeFirstCheck(status)) return null;
  const incompatible = getIncompatibleVersion(status);
  if (incompatible) {
    return [
      status.instanceId,
      incompatible.status,
      status.version ?? "",
      incompatible.message ?? "",
    ].join("\u0000");
  }
  if (status.status === "ready") return null;
  // Antigravity validates credentials at session start; unknown restart auth is not failure.
  if (
    status.driver === "antigravity" &&
    status.installed &&
    status.status === "warning" &&
    status.auth.status === "unknown"
  ) {
    return null;
  }
  return [status.instanceId, status.status, status.auth.status, status.message ?? ""].join(
    "\u0000",
  );
}

export function shouldShowProviderStatusBanner(
  status: ServerProvider | null,
  isDismissed: boolean,
): boolean {
  return getProviderStatusBannerKey(status) !== null && !isDismissed;
}

// Built-in instance ids such as `codex` repeat across environments.
export function getProviderStatusDismissalKey(
  environmentId: string | undefined,
  status: ServerProvider | null,
): string | null {
  const bannerKey = getProviderStatusBannerKey(status);
  return bannerKey === null ? null : `${environmentId ?? ""}\u0000${bannerKey}`;
}

// A dismissal lasts the session, not one view, so opening another thread cannot bring it back.
const sessionDismissedProviderStatusBannerKeys = new Set<string>();
const dismissalListeners = new Set<() => void>();

export function dismissProviderStatusBannerForSession(bannerKey: string | null): void {
  if (bannerKey === null || sessionDismissedProviderStatusBannerKeys.has(bannerKey)) return;
  sessionDismissedProviderStatusBannerKeys.add(bannerKey);
  for (const listener of dismissalListeners) listener();
}

export function isProviderStatusBannerDismissedForSession(bannerKey: string | null): boolean {
  return bannerKey !== null && sessionDismissedProviderStatusBannerKeys.has(bannerKey);
}

function subscribeToDismissals(listener: () => void) {
  dismissalListeners.add(listener);
  return () => dismissalListeners.delete(listener);
}

export function useProviderStatusBannerDismissed(bannerKey: string | null): boolean {
  return useSyncExternalStore(subscribeToDismissals, () =>
    isProviderStatusBannerDismissedForSession(bannerKey),
  );
}

export function hasProviderSetup(status: ServerProvider): boolean {
  return (
    status.driver === "antigravity" ||
    status.setup?.canAuthenticate === true ||
    status.setup?.canInstall === true
  );
}

export function getProviderStatusMessage(status: ServerProvider): string {
  if (
    status.auth.status !== "unauthenticated" &&
    status.compatibilityAdvisory?.status === "broken" &&
    status.compatibilityAdvisory.message
  ) {
    return status.compatibilityAdvisory.message;
  }
  if (status.message) return status.message;
  const providerName = status.displayName?.trim() || formatProviderDriverKindLabel(status.driver);
  if (!status.installed && hasProviderSetup(status)) {
    return `Open provider setup to install ${formatProviderDriverKindLabel(status.driver)} on this environment.`;
  }
  if (status.auth.status === "unauthenticated") {
    if (hasProviderSetup(status)) {
      return status.driver === "antigravity"
        ? "Open provider setup to sign in with Google."
        : "Open provider setup to sign in.";
    }
    return "Sign in via the CLI to authenticate again.";
  }
  return status.status === "ready"
    ? "No models are available for this provider."
    : status.status === "error"
      ? `${providerName} provider is unavailable.`
      : `${providerName} provider has limited availability.`;
}

export const ProviderStatusBanner = memo(function ProviderStatusBanner({
  environmentId,
  onDismiss,
  onOpenProviderSetup,
  status,
}: {
  environmentId: EnvironmentId;
  onDismiss: () => void;
  onOpenProviderSetup?: (instanceId: ProviderInstanceId) => void;
  status: ServerProvider | null;
}) {
  const canRefresh = useAtomValue(serverEnvironment.refreshProviders.permissionAtom(environmentId));
  const refreshProviders = useAtomCommand(serverEnvironment.refreshProviders, {
    label: "Refresh provider status",
  });
  const refreshingRef = useRef(false);
  const [isRefreshing, setIsRefreshing] = useState(false);
  // Nabla: inside its Chat tab provider setup is Agent Hub's (the route forwards it, interface 6).
  const insideNabla = useNablaEmbedded();

  const refresh = async () => {
    if (!status || !canRefresh || refreshingRef.current) return;
    refreshingRef.current = true;
    setIsRefreshing(true);
    await refreshProviders({
      environmentId,
      input: { instanceId: status.instanceId, refreshModels: true },
    });
    refreshingRef.current = false;
    setIsRefreshing(false);
  };

  if (!status || getProviderStatusBannerKey(status) === null) {
    return null;
  }

  const providerName = status.displayName?.trim() || formatProviderDriverKindLabel(status.driver);
  // Nabla: Antigravity calls a missing sign-in a warning; there it is a sign-out like any other.
  const isUnauthenticated =
    status.auth.status === "unauthenticated" && (status.status === "error" || insideNabla);
  const incompatible = getIncompatibleVersion(status);
  const title = isUnauthenticated
    ? `${providerName} is unauthenticated`
    : incompatible
      ? `${providerName} ${status.version ?? ""} is ${incompatible.status === "broken" ? "known to be broken" : "unsupported"}`
      : `${providerName} provider status`;
  const nablaNotice = !insideNabla
    ? null
    : incompatible && !isUnauthenticated
      ? nablaVersionNotice(status, incompatible)
      : nablaProviderNotice(status);
  const message = nablaNotice
    ? nablaNotice.detail
    : (incompatible?.message ?? getProviderStatusMessage(status));
  const isWarning =
    incompatible?.status !== "broken" &&
    ((status.status === "warning" && !(insideNabla && isUnauthenticated)) || incompatible !== null);

  const nablaTitle =
    nablaNotice?.title ??
    (isWarning ? `${providerName} has limited availability` : `${providerName} is unavailable`);

  return (
    <div className="pointer-events-auto mx-auto w-fit max-w-[calc(100%-2rem)] pt-3">
      <Alert
        variant={isWarning ? "warning" : "error"}
        role={incompatible && incompatible.status !== "broken" ? "status" : "alert"}
        surface={insideNabla ? "default" : "glass"}
        controlAlignment="first-line"
        data-nabla-provider-banner={insideNabla ? "" : undefined}
      >
        {insideNabla ? isWarning ? <TriangleAlertIcon /> : <CircleAlertIcon /> : <InfoIcon />}
        <AlertTitle>{insideNabla ? nablaTitle : title}</AlertTitle>
        <AlertDescription>
          <div className="flex flex-col gap-2">
            {message ? (
              <Tooltip>
                <TooltipTrigger render={<div className="line-clamp-3" />}>{message}</TooltipTrigger>
                <TooltipPopup side="top" className="whitespace-pre-wrap">
                  {message}
                </TooltipPopup>
              </Tooltip>
            ) : null}
            <div
              className={
                insideNabla
                  ? "flex flex-wrap items-center justify-end gap-2"
                  : "flex flex-wrap items-center justify-end gap-3"
              }
            >
              {onOpenProviderSetup &&
              (hasProviderSetup(status) ||
                (insideNabla && (isUnauthenticated || incompatible !== null))) ? (
                insideNabla ? (
                  <Button
                    size="xs"
                    variant="default"
                    onClick={() => onOpenProviderSetup(status.instanceId)}
                  >
                    {isUnauthenticated
                      ? "Sign in"
                      : incompatible && supportedFrom(incompatible)
                        ? "Update"
                        : "Open Agent Hub"}
                  </Button>
                ) : (
                  <InlineButton onClick={() => onOpenProviderSetup(status.instanceId)}>
                    Open provider setup
                  </InlineButton>
                )
              ) : null}
              <Button
                aria-label={`Refresh ${providerName} provider status`}
                disabled={!canRefresh || isRefreshing}
                onClick={() => void refresh()}
                size="xs"
                variant="secondary"
              >
                <RefreshIcon />
                {isRefreshing ? "Refreshing..." : "Refresh"}
              </Button>
            </div>
          </div>
        </AlertDescription>
        <AlertAction>
          <Button
            aria-label={`Dismiss ${providerName} provider ${status.status}`}
            onClick={onDismiss}
            size="icon-xs"
            variant="ghost-muted"
          >
            <XIcon />
          </Button>
        </AlertAction>
      </Alert>
    </div>
  );
});
