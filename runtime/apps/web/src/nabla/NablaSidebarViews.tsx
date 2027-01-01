import { useLocation, useNavigate, useParams } from "@tanstack/react-router";
import { ChevronDownIcon, ChevronUpIcon, HashIcon, InboxIcon, ListChecksIcon } from "lucide-react";
import { memo, type ReactNode, useEffect, useState } from "react";

import { PullRequestGlyph } from "../components/pullRequest/pullRequestIcons";
import { readPullRequestListPreferences } from "../components/pullRequest/pullRequestListPreferences";
import {
  SidebarGroup,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  useSidebar,
  useSidebarVisibility,
} from "../components/ui/sidebar";
import { usePullRequestsSupported } from "../state/environments";
import { shownNablaChannels, useNablaChannels } from "./nablaChannels";
import { useNablaEmbedded } from "./nablaEmbedded";
import { NablaRunningArc } from "./NablaRunningArc";
import "./nablaSidebar.css";
import {
  inboxCountLabel,
  type NablaView,
  nablaViewPath,
  setNablaViewRowsShown,
  useNablaViews,
  useShownNablaView,
} from "./nablaViews";

/**
 * Nabla's Inbox and Tasks rows (interface 12b), and inside Nabla's Chat tab the Pull requests row,
 * whose footer icon Nabla does not show there. Only Nabla's host gives the views' badges, so
 * outside Nabla there are none.
 */
export const NablaSidebarViews = memo(function NablaSidebarViews() {
  const views = useNablaViews();
  const embedded = useNablaEmbedded();
  const shownView = useShownNablaView();
  const pullRequestsShown = useLocation({
    select: (location) => location.pathname === "/pull-requests",
  });
  const pullRequestsSupported = usePullRequestsSupported();
  const navigate = useNavigate();
  const { isMobile, setOpenMobile } = useSidebar();
  const rowsShown = useSidebarVisibility() && views !== null;
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- Tells Nabla's rail, which is outside this tree, whether these rows are on screen.
  useEffect(() => {
    setNablaViewRowsShown(rowsShown);
    return () => setNablaViewRowsShown(false);
  }, [rowsShown]);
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

  const rows = (
    <SidebarMenu data-nabla-view-menu={embedded ? "" : undefined}>
      {views === null ? null : (
        <>
          <NablaViewRow
            embedded={embedded}
            icon={<InboxIcon />}
            label="Inbox"
            active={shownView === "inbox"}
            unread={views.inbox.unread === true}
            onClick={() => open("inbox")}
          >
            {inboxCount === null ? null : (
              <span className="shrink-0 text-xs font-normal tabular-nums text-sidebar-muted-foreground">
                {inboxCount}
                <span className="sr-only"> waiting for you</span>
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
      <NablaChannelRows embedded={embedded} onOpen={closeMobileSheet} />
    </SidebarMenu>
  );
  // Shares the inset below the Search row, as consecutive sidebar groups do.
  return embedded ? (
    rows
  ) : (
    <SidebarGroup className="-mt-(--sidebar-content-inset)">{rows}</SidebarGroup>
  );
});

/** The channels of the person's organization projects, each a conversation of its own (D910). */
function NablaChannelRows({ embedded, onOpen }: { embedded: boolean; onOpen: () => void }) {
  const channels = useNablaChannels();
  const [all, setAll] = useState(false);
  const shownId = useParams({
    strict: false,
    select: (params) => params.channelId ?? null,
  });
  const navigate = useNavigate();
  const few = shownNablaChannels(channels, shownId);
  const hidden = channels.length - few.length;
  const rows = all ? channels : few;
  return (
    <>
      {rows.map((channel) => (
        <NablaViewRow
          key={channel.id}
          embedded={embedded}
          icon={<HashIcon />}
          label={channel.name}
          whole={[channel.name, channel.organization].filter(Boolean).join(" · ")}
          active={channel.id === shownId}
          unread={channel.unread}
          onClick={() => {
            onOpen();
            void navigate({
              to: "/nabla/channel/$channelId",
              params: { channelId: channel.id },
            });
          }}
        >
          {channel.organization === null ? null : (
            <span className="max-w-1/2 shrink-0 truncate text-xs font-normal text-sidebar-muted-foreground">
              {channel.organization}
            </span>
          )}
          <span className="sr-only"> channel</span>
        </NablaViewRow>
      ))}
      {hidden > 0 ? (
        <NablaViewRow
          embedded={embedded}
          icon={all ? <ChevronUpIcon /> : <ChevronDownIcon />}
          label={all ? "Fewer channels" : `${hidden} more ${hidden === 1 ? "channel" : "channels"}`}
          active={false}
          onClick={() => setAll(!all)}
        />
      ) : null}
    </>
  );
}

/** Inside Nabla the head draws the rows itself, between its title and the line that filters. */
function NablaSidebarViewsOutside() {
  return useNablaEmbedded() ? null : <NablaSidebarViews />;
}

/**
 * The sidebar's fixed header: the Search row's group, then Nabla's rows. Sidebar.tsx calls this
 * around its upstream group instead of adding a wrapper element, which would re-indent that whole
 * block and conflict with every upstream change to it.
 */
export function withNablaSidebarViews(searchGroup: ReactNode): ReactNode {
  return (
    <>
      {searchGroup}
      <NablaSidebarViewsOutside />
    </>
  );
}

function NablaViewRow({
  embedded,
  icon,
  label,
  whole,
  active,
  unread = false,
  onClick,
  children,
}: {
  embedded: boolean;
  icon: ReactNode;
  label: string;
  /** What a person reads on hover where the row can cut its label. */
  whole?: string;
  active: boolean;
  unread?: boolean;
  onClick: () => void;
  children?: ReactNode;
}) {
  return (
    <SidebarMenuItem>
      <SidebarMenuButton
        data-nabla-view-row={embedded ? "" : undefined}
        data-unread={unread || undefined}
        isActive={active}
        aria-current={active ? "page" : undefined}
        title={whole}
        onClick={onClick}
      >
        {embedded && active ? (
          <span aria-hidden data-testid="nabla-view-accent" data-nabla-view-accent="" />
        ) : null}
        {icon}
        <span className="min-w-0 flex-1 truncate">{label}</span>
        {unread ? <span className="sr-only">, unread</span> : null}
        {children}
      </SidebarMenuButton>
    </SidebarMenuItem>
  );
}
