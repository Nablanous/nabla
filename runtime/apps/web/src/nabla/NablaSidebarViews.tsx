import { useLocation, useNavigate } from "@tanstack/react-router";
import { InboxIcon, ListChecksIcon } from "lucide-react";
import { memo, type ReactNode } from "react";

import { PullRequestGlyph } from "../components/pullRequest/pullRequestIcons";
import { readPullRequestListPreferences } from "../components/pullRequest/pullRequestListPreferences";
import {
  SidebarGroup,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  useSidebar,
} from "../components/ui/sidebar";
import { usePullRequestsSupported } from "../state/environments";
import { useNablaEmbedded } from "./nablaEmbedded";
import { NablaRunningArc } from "./NablaRunningArc";
import "./nablaSidebar.css";
import {
  inboxCountLabel,
  type NablaView,
  nablaViewPath,
  useNablaViews,
  useShownNablaView,
} from "./nablaViews";

/**
 * Nabla's Inbox and Tasks rows, in a group of their own under the Search row (interface 12b),
 * and inside Nabla's Chat tab the Pull requests row, whose footer icon Nabla does not show there.
 * Only Nabla's host gives the views' badges, so outside Nabla there are none.
 */
const NablaSidebarViews = memo(function NablaSidebarViews() {
  const views = useNablaViews();
  const embedded = useNablaEmbedded();
  const shownView = useShownNablaView();
  const pullRequestsShown = useLocation({
    select: (location) => location.pathname === "/pull-requests",
  });
  const pullRequestsSupported = usePullRequestsSupported();
  const navigate = useNavigate();
  const { isMobile, setOpenMobile } = useSidebar();
  const pullRequestsRow = embedded && pullRequestsSupported;
  if (views === null && !pullRequestsRow) return null;

  const closeMobileSheet = () => {
    if (isMobile) setOpenMobile(false);
  };
  const open = (view: NablaView) => {
    closeMobileSheet();
    void navigate({ to: nablaViewPath(view) });
  };
  const inboxCount = views === null ? null : inboxCountLabel(views.inbox.count);

  return (
    // Shares the inset below the Search row, as consecutive sidebar groups do.
    <SidebarGroup className="-mt-(--sidebar-content-inset)">
      <SidebarMenu data-nabla-view-menu={embedded ? "" : undefined}>
        {views === null ? null : (
          <>
            <NablaViewRow
              embedded={embedded}
              icon={<InboxIcon />}
              label="Inbox"
              active={shownView === "inbox"}
              onClick={() => open("inbox")}
            >
              {inboxCount === null ? null : (
                <span className="shrink-0 text-xs font-normal tabular-nums text-sidebar-muted-foreground">
                  {inboxCount}
                </span>
              )}
            </NablaViewRow>
            <NablaViewRow
              embedded={embedded}
              icon={<ListChecksIcon />}
              label="Tasks"
              active={shownView === "tasks"}
              onClick={() => open("tasks")}
            >
              {views.tasks.live ? (
                <>
                  {embedded ? (
                    <NablaRunningArc />
                  ) : (
                    <span aria-hidden className="size-1.5 shrink-0 rounded-full bg-info" />
                  )}
                  <span className="sr-only">, running</span>
                </>
              ) : null}
            </NablaViewRow>
          </>
        )}
        {pullRequestsRow ? (
          <NablaViewRow
            embedded={embedded}
            icon={<PullRequestGlyph.pullRequest />}
            label="Pull requests"
            active={pullRequestsShown}
            onClick={() => {
              closeMobileSheet();
              void navigate({ to: "/pull-requests", search: readPullRequestListPreferences() });
            }}
          />
        ) : null}
      </SidebarMenu>
    </SidebarGroup>
  );
});

/**
 * The sidebar's fixed header: the Search row's group, then Nabla's rows. Sidebar.tsx calls this
 * around its upstream group instead of adding a wrapper element, which would re-indent that whole
 * block and conflict with every upstream change to it.
 */
export function withNablaSidebarViews(searchGroup: ReactNode): ReactNode {
  return (
    <>
      {searchGroup}
      <NablaSidebarViews />
    </>
  );
}

function NablaViewRow({
  embedded,
  icon,
  label,
  active,
  onClick,
  children,
}: {
  embedded: boolean;
  icon: ReactNode;
  label: string;
  active: boolean;
  onClick: () => void;
  children?: ReactNode;
}) {
  return (
    <SidebarMenuItem>
      <SidebarMenuButton
        data-nabla-view-row={embedded ? "" : undefined}
        isActive={active}
        aria-current={active ? "page" : undefined}
        onClick={onClick}
      >
        {embedded && active ? (
          <span aria-hidden data-testid="nabla-view-accent" data-nabla-view-accent="" />
        ) : null}
        {icon}
        <span className="min-w-0 flex-1 truncate">{label}</span>
        {children}
      </SidebarMenuButton>
    </SidebarMenuItem>
  );
}
