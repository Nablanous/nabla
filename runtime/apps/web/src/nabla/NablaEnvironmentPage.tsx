import { runAtomCommand } from "@nabla-engine/client-runtime/state/runtime";
import type { EnvironmentProject } from "@nabla-engine/client-runtime/state/shell";
import { type EnvironmentId, ThreadId } from "@nabla-engine/contracts";
import { useParams, useRouter, useSearch } from "@tanstack/react-router";
import { MessageSquareDashedIcon } from "lucide-react";
import { type ReactNode, useEffect, useEffectEvent, useId, useState } from "react";

import { Alert, AlertAction, AlertTitle } from "../components/ui/alert";
import { Button } from "../components/ui/button";
import { SidebarInset } from "../components/ui/sidebar";
import { Spinner } from "../components/ui/spinner";
import { WorkspaceBreadcrumb, WorkspaceBreadcrumbItem } from "../components/WorkspaceBreadcrumb";
import { WorkspacePageHeader } from "../components/WorkspacePageHeader";
import { environmentCatalog } from "../connection/catalog";
import { isElectron } from "../env";
import { useNewThreadHandler } from "../hooks/useHandleNewThread";
import { useScratchProject } from "../hooks/useScratchProject";
import { workspaceAreaProps } from "../lib/workspaceFocus";
import { appAtomRegistry } from "../rpc/atomRegistry";
import { useProjects, useVisibleThreadShells } from "../state/entities";
import { usePrimaryEnvironmentId } from "../state/environments";
import { useEnvironmentPresentation } from "../state/presentation";
import { useEnvironmentShellStatus } from "../state/shell";
import { openInNabla } from "./nablaOpen";
import {
  decideEnvironmentOpen,
  ENVIRONMENT_OPEN_WAIT_MS,
  makeEnvironmentThreadStarter,
  NABLA_ENVIRONMENT_ROUTE_ID,
  type NablaEnvironmentUnavailable,
  readEnvironmentRequestId,
} from "./openEnvironment.logic";
import { readEnvironmentLabelHint } from "./openEnvironment";
import { NablaErrorState } from "./ui";

const UNAVAILABLE_TITLES: Record<
  Exclude<NablaEnvironmentUnavailable, "disabled">,
  (label: string) => string
> = {
  starting: (label) => `Chat hasn't finished starting, so it didn't open ${label}`,
  "this-computer": (label) => `${label} points to this computer, so Chat didn't open it`,
  missing: (label) => `${label} isn't connected to Chat yet`,
  offline: () => "You're offline",
  failed: (label) => `Couldn't connect to ${label}`,
  unsupported: (label) => `${label} needs an update to work with Chat`,
  timeout: (label) => `${label} didn't answer in time`,
};

// Retrying cannot register or update a computer, or fix an id that names this one: Computers can.
const OPENS_COMPUTERS: ReadonlySet<NablaEnvironmentUnavailable> = new Set([
  "this-computer",
  "missing",
  "unsupported",
]);
const OPEN_COMPUTERS = {
  label: "Open Computers",
  onClick: () => void openInNabla({ place: "settings", section: "connect" }),
};

/** `/nabla/environment/$environmentId`, one computer's page; a new id or thread starts it over. */
export function NablaEnvironmentRoute() {
  const { environmentId } = useParams({ from: NABLA_ENVIRONMENT_ROUTE_ID });
  const { invalid, thread = null } = useSearch({ from: NABLA_ENVIRONMENT_ROUTE_ID });
  const id = invalid === true ? null : readEnvironmentRequestId(environmentId);
  return id === null ? (
    <NablaEnvironmentRequestRefused />
  ) : (
    <NablaEnvironmentPage
      key={JSON.stringify([id, thread])}
      environmentId={id}
      requestedThreadId={thread}
    />
  );
}

function EnvironmentPageFrame({
  label,
  open,
  children,
}: {
  readonly label: string;
  readonly open: string;
  readonly children: ReactNode;
}) {
  const contentArea = workspaceAreaProps("nabla-environment", 1, label);
  return (
    <SidebarInset className="h-dvh min-h-0 overflow-hidden overscroll-y-none">
      <div
        {...contentArea}
        role="main"
        data-testid="nabla-environment-page"
        data-nabla-environment-open={open}
        className="flex min-h-0 min-w-0 flex-1 flex-col overflow-x-hidden bg-background"
      >
        <WorkspacePageHeader electron={isElectron}>
          <WorkspaceBreadcrumb ariaLabel="Computer breadcrumb">
            <WorkspaceBreadcrumbItem current>
              <h1 className="truncate">{label}</h1>
            </WorkspaceBreadcrumbItem>
          </WorkspaceBreadcrumb>
        </WorkspacePageHeader>
        <div className="scrollbar-gutter-both flex min-h-0 flex-1 items-center justify-center overflow-y-auto p-8">
          <div className="flex w-full max-w-md min-w-0 flex-col gap-3">{children}</div>
        </div>
      </div>
    </SidebarInset>
  );
}

/** Nabla asked for an id that names no computer: the page says so, with no composer. */
function NablaEnvironmentRequestRefused() {
  return (
    <EnvironmentPageFrame label="Remote device" open="invalid">
      <NablaErrorState
        testId="nabla-environment-unavailable"
        title="Chat couldn't tell which computer to open"
        action={OPEN_COMPUTERS}
      />
    </EnvironmentPageFrame>
  );
}

/**
 * The computer Nabla asked the Chat to show: it opens the conversation Nabla named there, else that
 * computer's latest one, else lists its projects to start one in. Until the computer has connected
 * and synced the page only says so: it has no composer, so no message can leave for this or any
 * other computer meanwhile.
 */
function NablaEnvironmentPage({
  environmentId,
  requestedThreadId,
}: {
  readonly environmentId: EnvironmentId;
  readonly requestedThreadId: string | null;
}) {
  const router = useRouter();
  const handleNewThread = useNewThreadHandler();
  const { scratchWorkspaceRootFor, openScratchProject } = useScratchProject();
  const { isReady, presentation } = useEnvironmentPresentation(environmentId);
  const shellStatus = useEnvironmentShellStatus(environmentId);
  const threads = useVisibleThreadShells();
  const projects = useProjects();
  const primaryEnvironmentId = usePrimaryEnvironmentId();
  const pathIds = useId();
  const [timedOut, setTimedOut] = useState(false);
  const [starting, setStarting] = useState(false);

  const thisComputer = environmentId === primaryEnvironmentId;
  const hint = readEnvironmentLabelHint(environmentId);
  // On a mix-up the list names this computer, so the name is the one Nabla asked for.
  const label = (thisComputer ? null : presentation?.entry.target.label) ?? hint ?? "Remote device";
  const open = decideEnvironmentOpen<EnvironmentProject>(
    environmentId,
    {
      primaryKnown: primaryEnvironmentId !== null,
      thisComputer,
      catalogReady: isReady,
      listed: presentation !== null,
      enabled: presentation?.entry.enabled ?? false,
      phase: presentation?.connection.phase ?? null,
      error: presentation?.connection.error ?? null,
      live: shellStatus === "live",
      threads,
      projects,
    },
    timedOut,
    requestedThreadId,
  );
  const waiting = open.kind === "waiting";
  const openThreadId = open.kind === "thread" ? open.threadId : null;
  const isStillHere = useEffectEvent(() => {
    const leaf = router.state.matches.at(-1);
    return (
      leaf?.routeId === NABLA_ENVIRONMENT_ROUTE_ID &&
      (leaf.params as { readonly environmentId?: string }).environmentId === environmentId
    );
  });

  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- bounds the wait for a computer that never answers, so the page says why instead of spinning; Retry waits anew
  useEffect(() => {
    if (!waiting) return;
    const timer = setTimeout(() => setTimedOut(true), ENVIRONMENT_OPEN_WAIT_MS);
    return () => clearTimeout(timer);
  }, [waiting]);

  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- shows the conversation asked for, or the computer's latest, once its threads have synced, unless the user already left
  useEffect(() => {
    if (openThreadId === null || !isStillHere()) return;
    void router.navigate({
      to: "/$environmentId/$threadId",
      params: { environmentId, threadId: ThreadId.make(openThreadId) },
      replace: true,
    });
  }, [environmentId, openThreadId, router]);

  const retry = () => {
    setTimedOut(false);
    void runAtomCommand(appAtomRegistry, environmentCatalog.retryNow, environmentId, {
      reportFailure: false,
    });
  };
  const turnOn = () => {
    setTimedOut(false);
    void runAtomCommand(
      appAtomRegistry,
      environmentCatalog.setEnabled,
      { environmentId, enabled: true },
      { reportFailure: false },
    );
  };
  const { startIn, startWithoutProject } = makeEnvironmentThreadStarter({
    environmentId,
    handleNewThread,
    openScratchProject,
    isStillHere,
    setStarting,
  });

  const opensComputers = open.kind === "unavailable" && OPENS_COMPUTERS.has(open.reason);
  return (
    <EnvironmentPageFrame label={label} open={open.kind}>
      {open.kind === "waiting" || open.kind === "thread" ? (
        <p
          role="status"
          className="flex items-center justify-center gap-2 text-sm text-muted-foreground"
        >
          <Spinner size="sm" aria-hidden="true" />
          {open.kind === "thread" ? `Opening ${label}…` : `Connecting to ${label}…`}
        </p>
      ) : null}
      {open.kind === "projects" ? (
        <>
          <p className="text-sm text-muted-foreground">{`Start a chat on ${label}`}</p>
          <ul aria-label={`Projects on ${label}`} className="flex flex-col gap-1.5">
            {open.projects.map((project, index) => (
              <li key={project.id} className="flex min-w-0">
                <Button
                  size="sm"
                  variant="outline"
                  disabled={starting}
                  className="min-w-0 flex-1"
                  title={project.workspaceRoot}
                  aria-describedby={`${pathIds}-${index}`}
                  onClick={() => void startIn(project)}
                >
                  <span className="truncate">{project.title}</span>
                </Button>
                <span id={`${pathIds}-${index}`} className="sr-only">
                  {project.workspaceRoot}
                </span>
              </li>
            ))}
          </ul>
        </>
      ) : null}
      {open.kind === "empty" ? (
        <Alert data-testid="nabla-environment-empty">
          <AlertTitle>{`${label} has no projects yet`}</AlertTitle>
          {scratchWorkspaceRootFor(environmentId) === null ? null : (
            <AlertAction>
              <Button
                size="xs"
                variant="secondary"
                disabled={starting}
                onClick={() => void startWithoutProject()}
              >
                <MessageSquareDashedIcon aria-hidden="true" />
                Start without a project
              </Button>
            </AlertAction>
          )}
        </Alert>
      ) : null}
      {open.kind === "unavailable" && open.reason === "disabled" ? (
        <Alert variant="warning" data-testid="nabla-environment-disabled">
          <AlertTitle>{`${label} is turned off in Chat`}</AlertTitle>
          <AlertAction>
            <Button size="xs" variant="secondary" onClick={turnOn}>
              Turn on
            </Button>
          </AlertAction>
        </Alert>
      ) : null}
      {open.kind === "unavailable" && open.reason !== "disabled" ? (
        <NablaErrorState
          testId="nabla-environment-unavailable"
          title={UNAVAILABLE_TITLES[open.reason](label)}
          detail={open.detail ?? ""}
          onRetry={opensComputers ? undefined : retry}
          action={opensComputers ? OPEN_COMPUTERS : undefined}
        />
      ) : null}
    </EnvironmentPageFrame>
  );
}
