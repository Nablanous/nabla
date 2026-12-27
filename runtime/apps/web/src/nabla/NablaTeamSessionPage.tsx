import { useParams } from "@tanstack/react-router";

import { Empty, EmptyDescription, EmptyHeader, EmptyTitle } from "../components/ui/empty";
import { SidebarInset } from "../components/ui/sidebar";
import {
  WorkspaceBreadcrumb,
  WorkspaceBreadcrumbItem,
  WorkspaceBreadcrumbSeparator,
  WorkspaceBreadcrumbText,
} from "../components/WorkspaceBreadcrumb";
import { WorkspacePageHeader } from "../components/WorkspacePageHeader";
import { isElectron } from "../env";
import { workspaceAreaProps } from "../lib/workspaceFocus";
import { readNablaHost } from "./native/host";
import { activeNablaOrgs, isNablaTeamSessionId, useNablaOrgs } from "./nablaOrgs";

/**
 * `/nabla/team/$sessionId`: a teammate's session in Nabla's own view, placed like the Inbox and
 * Tasks pages (interface 6, "Organization region"). It shows only a session the host's `orgs`
 * lists; otherwise it says the session is not here.
 */
export function NablaTeamSessionRoute() {
  const { sessionId } = useParams({ from: "/_chat/nabla/team/$sessionId" });
  const TeamSession = readNablaHost()?.views.team ?? null;
  const orgs = activeNablaOrgs(useNablaOrgs());
  const session = isNablaTeamSessionId(sessionId)
    ? orgs?.sessions.find((candidate) => candidate.id === sessionId)
    : undefined;
  const organization = session
    ? orgs?.organizations.find((candidate) => candidate.id === session.orgId)
    : undefined;
  const title = session?.title ?? "Team session";

  return (
    <SidebarInset className="h-dvh min-h-0 overflow-hidden overscroll-y-none">
      <div
        {...workspaceAreaProps("nabla-team-session", 1, title)}
        className="flex min-h-0 min-w-0 flex-1 flex-col overflow-x-hidden bg-background"
      >
        <WorkspacePageHeader
          electron={isElectron}
          // Nabla 의 모양 안에서 스레드 머리와 같은 15px 창 제목을 받는다(nablaLook.css).
          data-nabla-team-header=""
        >
          <WorkspaceBreadcrumb ariaLabel="Team session breadcrumb">
            {session && organization ? (
              <>
                <WorkspaceBreadcrumbItem className="shrink">
                  <WorkspaceBreadcrumbText className="text-muted-foreground">
                    {`${organization.name} · ${session.projectName}`}
                  </WorkspaceBreadcrumbText>
                </WorkspaceBreadcrumbItem>
                <WorkspaceBreadcrumbSeparator>
                  <WorkspaceBreadcrumbText>/</WorkspaceBreadcrumbText>
                </WorkspaceBreadcrumbSeparator>
              </>
            ) : null}
            <WorkspaceBreadcrumbItem current>
              <h1 className="truncate">{title}</h1>
            </WorkspaceBreadcrumbItem>
          </WorkspaceBreadcrumb>
          {session ? (
            <span className="hidden min-w-0 shrink truncate text-xs text-muted-foreground sm:inline">
              {`${session.person.name} · ${session.agent.name}`}
            </span>
          ) : null}
        </WorkspacePageHeader>
        {TeamSession !== null && session !== undefined ? (
          <div
            className="flex min-h-0 w-full flex-1 flex-col overflow-hidden"
            data-nabla-view="team"
          >
            <TeamSession key={session.id} sessionId={session.id} />
          </div>
        ) : (
          <Empty className="flex-1">
            <EmptyHeader>
              <EmptyTitle>This session isn't available here</EmptyTitle>
              <EmptyDescription>
                Open Chat in Nabla to see your organization's sessions.
              </EmptyDescription>
            </EmptyHeader>
          </Empty>
        )}
      </div>
    </SidebarInset>
  );
}
