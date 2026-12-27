import { workspaceAreaProps } from "../lib/workspaceFocus";
import { scopeProjectRef } from "@nabla-engine/client-runtime/environment";
import type { EnvironmentId } from "@nabla-engine/contracts";
import { useAtomValue } from "@effect/atom-react";
import { createFileRoute, useRouter, useRouterState } from "@tanstack/react-router";
import { useEffect, useEffectEvent, useRef, useState } from "react";

import { isElectron } from "../env";
import { NoProjectsHero } from "../components/NoProjectsHero";
import { sortScopedProjectsForSidebar } from "../components/Sidebar.logic";
import { HostedEmptyState } from "../components/HostedEmptyState";
import { SidebarInset } from "../components/ui/sidebar";
import { Spinner } from "../components/ui/spinner";
import { WorkspacePageHeader } from "../components/WorkspacePageHeader";
import { useNewThreadHandler } from "../hooks/useHandleNewThread";
import { useScratchProject } from "../hooks/useScratchProject";
import { agentOpeningAtom } from "../nabla/agentOpening";
import {
  type AutoScratchPhase,
  isHoldingForAutoScratchLanding,
  shouldAutoStartScratchLanding,
} from "../nabla/chatIndexAutoScratch";
import { useChatAnswered, useChatOutOfReach } from "../nabla/chatOutOfReach";
import { useNablaChatScope } from "../nabla/openEnvironment";
import { chatScopeCandidates } from "../nabla/openEnvironment.logic";
import { inQuickWindow } from "../nabla/quickWindow";
import { QuickWindowLanding } from "../nabla/QuickWindowLanding";
import { NablaErrorState } from "../nabla/ui";
import {
  readProject,
  useAllEnvironmentShellsBootstrapped,
  useProjects,
  useVisibleThreadShells,
} from "../state/entities";
import { useEnvironments, usePrimaryEnvironmentId } from "../state/environments";

function ChatIndexRouteView() {
  const { authGateState } = Route.useRouteContext();
  const { environments, isReady } = useEnvironments();

  if (authGateState.status === "hosted-static") {
    if (!isReady) return null;
    if (environments.length === 0) return <HostedEmptyState />;
  }

  const landing = <IndexDraftLanding />;
  return inQuickWindow() ? <QuickWindowLanding otherwise={landing} /> : landing;
}

export function IndexDraftLanding() {
  const projects = useProjects();
  const threads = useVisibleThreadShells();
  const bootstrapped = useAllEnvironmentShellsBootstrapped();
  const handleNewThread = useNewThreadHandler();
  const primaryEnvironmentId = usePrimaryEnvironmentId();
  const { scratchEnvironmentId, openScratchProject } = useScratchProject();
  const scratchTargetEnvironmentId = scratchEnvironmentId(primaryEnvironmentId);
  const router = useRouter();
  const isOnIndexRoute = useRouterState({ select: (state) => state.location.pathname === "/" });
  // Read at effect time; this page can stay mounted while the router is already navigating away.
  const isStillOnIndex = useEffectEvent(() => router.state.location.pathname === "/");
  const ensureScratch = useEffectEvent((environmentId: EnvironmentId) =>
    openScratchProject(environmentId),
  );
  const startedAttemptRef = useRef<number | null>(null);
  const scratchStartedRef = useRef(false);
  const [startState, setStartState] = useState({ failed: false, retryRequest: 0 });
  const [scratchPhase, setScratchPhase] = useState<AutoScratchPhase>("idle");
  // Nabla: after Nabla opened a computer, the draft this page starts is in one of its projects.
  const chatScope = useNablaChatScope();
  // Nabla: an agent somebody asked for is on its way, and the draft this page starts runs another.
  const agentOpening = useAtomValue(agentOpeningAtom)?.wanted() === true;
  const outOfReach = useChatOutOfReach();
  const answered = useChatAnswered();

  const mostRecentProject =
    sortScopedProjectsForSidebar(
      chatScopeCandidates(projects, chatScope, null).projects.filter(
        (project) => project.archivedAt == null,
      ),
      threads,
      "updated_at",
    )[0] ?? null;
  const attempt = startState.retryRequest;
  const scratchInput = {
    bootstrapped,
    isOnIndex: isOnIndexRoute,
    projectCount: projects.length,
    hasActiveProject: mostRecentProject !== null,
    scratchEnvironmentId: scratchTargetEnvironmentId,
    scratchPhase,
  };
  const autoStartScratch = shouldAutoStartScratchLanding(scratchInput);
  const holdingForAutoScratch = isHoldingForAutoScratchLanding(scratchInput);

  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- auto-provisions the built-in scratch project on a fresh empty workspace so users land directly in a chat session
  useEffect(() => {
    if (
      !autoStartScratch ||
      scratchTargetEnvironmentId === null ||
      scratchStartedRef.current ||
      !isStillOnIndex()
    ) {
      return;
    }
    scratchStartedRef.current = true;
    setScratchPhase("starting");
    void ensureScratch(scratchTargetEnvironmentId)
      .catch(() => null)
      .finally(() => {
        setScratchPhase("done");
      });
  }, [autoStartScratch, scratchTargetEnvironmentId]);

  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- starts a draft thread in the most recent project and navigates to it while still on the index
  useEffect(() => {
    // Starting a draft after the user has left would replace the page they picked.
    if (
      agentOpening ||
      mostRecentProject === null ||
      startedAttemptRef.current === attempt ||
      !isStillOnIndex()
    ) {
      return;
    }
    const projectRef = scopeProjectRef(mostRecentProject.environmentId, mostRecentProject.id);
    if (readProject(projectRef) === null) {
      return;
    }
    startedAttemptRef.current = attempt;
    void handleNewThread(projectRef, { replace: true })
      .then((opened) => {
        if (opened === null) {
          setStartState((state) => ({ ...state, retryRequest: state.retryRequest + 1 }));
        }
      })
      .catch(() => {
        setStartState((state) => ({ ...state, failed: true }));
      });
  }, [agentOpening, attempt, handleNewThread, mostRecentProject]);

  if (mostRecentProject !== null) {
    if (agentOpening) return <AgentOpening />;
    return startState.failed ? (
      <IndexError
        title="Couldn’t start a new thread"
        onRetry={() => {
          setStartState((state) => ({
            failed: false,
            retryRequest: state.retryRequest + 1,
          }));
        }}
      />
    ) : null;
  }
  // Nabla: a computer that never answered has not said that it has no projects.
  if (outOfReach !== null) {
    return <IndexError title="Chat isn’t responding" {...outOfReach} />;
  }
  // A pending environment or in-flight scratch bootstrap cannot prove the workspace is empty.
  return answered && !holdingForAutoScratch ? <NoProjectsHero /> : null;
}

function AgentOpening() {
  const contentArea = workspaceAreaProps("home", 1, "Home");
  return (
    <SidebarInset
      {...contentArea}
      role="main"
      className="h-dvh min-h-0 overflow-hidden overscroll-y-none"
    >
      {isElectron ? <WorkspacePageHeader electron /> : null}
      <div className="flex flex-1 items-center justify-center">
        <Spinner size="md" tone="muted" />
      </div>
    </SidebarInset>
  );
}

function IndexError(props: {
  readonly title: string;
  readonly detail?: string;
  readonly onRetry: () => void;
}) {
  const contentArea = workspaceAreaProps("home", 1, "Home");
  return (
    <SidebarInset
      {...contentArea}
      role="main"
      className="h-dvh min-h-0 overflow-hidden overscroll-y-none"
    >
      {isElectron ? <WorkspacePageHeader electron /> : null}
      <NablaErrorState page {...props} />
    </SidebarInset>
  );
}

export const Route = createFileRoute("/_chat/")({
  component: ChatIndexRouteView,
});
