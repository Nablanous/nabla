import { useLocation, useNavigate } from "@tanstack/react-router";
import { memo, useState } from "react";

import { CollapsibleSectionHeader } from "../components/ui/collapsible-section-header";
import { SidebarGroup, useSidebar } from "../components/ui/sidebar";
import { cn } from "../lib/utils";
import { type NablaBotChatThread, useNablaBotChats } from "./nablaBotChats";
import { useNablaEmbedded } from "./nablaEmbedded";
import { NablaQuietRow, NablaShelfCount, NablaShelfHeading, NablaShowMore } from "./NablaQuietRow";
import { NablaRowTime } from "./NablaRowTime";
import { useNablaSettledTail, useNablaShelf } from "./nablaSettledTail";
import { NablaState } from "./NablaStateWord";
import "./nablaSidebar.css";
import type { NablaStateWords } from "./nablaThreadState";

const BOT_CHAT_PREFIX = "/nabla/bot-chat/";

const STATE: Readonly<Record<NablaBotChatThread["status"], NablaStateWords | "running" | null>> = {
  waiting: { word: "Needs you", look: "attention" },
  running: "running",
  other: null,
};

function initialsOf(name: string): string {
  const [first = "A", second = ""] = name.trim().split(/\s+/);
  return `${first.slice(0, 1)}${second.slice(0, 1)}`.toUpperCase();
}

/** The personal agent as Agent Hub shows it: its own picture on no plate, else its initials. */
function BotFace({ row, small = false }: { row: NablaBotChatThread; small?: boolean }) {
  const size = small ? "size-5" : "size-8";
  return row.botAvatarSrc ? (
    <img
      src={row.botAvatarSrc}
      alt=""
      className={cn(
        "shrink-0",
        size,
        row.botAvatarFill ? "rounded-full object-cover" : "object-contain",
        row.botAvatarDarkInvert && "dark:invert",
      )}
    />
  ) : (
    <span
      aria-hidden
      className={cn(
        "flex shrink-0 items-center justify-center rounded-full bg-accent font-medium text-sidebar-foreground",
        size,
        small ? "text-3xs" : "text-xs",
      )}
    >
      {initialsOf(row.botName)}
    </span>
  );
}

/** One conversation of a personal agent: who it is and what it is about, nobody else's name. */
function BotThreadRow(props: {
  readonly row: NablaBotChatThread;
  readonly active: boolean;
  readonly onOpen: () => void;
}) {
  const { row, active } = props;
  const facts = {
    "data-testid": "nabla-bot-thread-row",
    "data-session-id": row.id,
    "data-status": row.status,
    "data-settled": row.settled ? "true" : "false",
  };
  if (row.settled) {
    return (
      <li className="list-none">
        <NablaQuietRow
          {...facts}
          column="list"
          active={active}
          aria-label={`${row.title}, Settled, ${row.botName}`}
          title={row.title}
          face={<BotFace row={row} small />}
          end={<NablaRowTime timestamp={row.updatedAt} />}
          onClick={props.onOpen}
        />
      </li>
    );
  }
  const unread = row.unread && !active;
  return (
    <li className="list-none py-0.5" data-nabla-thread-item="" data-nabla-two-lines="">
      <button
        {...facts}
        type="button"
        aria-current={active ? "page" : undefined}
        data-nabla-thread-row=""
        data-active={active ? "true" : undefined}
        data-unread={unread ? "true" : undefined}
        className={cn(
          "flex w-full cursor-pointer items-center gap-2.5 overflow-hidden rounded-md px-2.5 py-2 text-left text-sidebar-foreground outline-none select-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
          active ? "bg-sidebar-row-active" : "hover:bg-sidebar-row-hover",
        )}
        onClick={props.onOpen}
      >
        <BotFace row={row} />
        <span className="flex min-w-0 flex-1 flex-col justify-center">
          <span className="flex h-4 min-w-0 items-center gap-1.5">
            <span className="flex min-w-0 flex-1 items-center gap-1.5">
              <span data-nabla-row-agent="" className="min-w-0 truncate">
                {row.botName}
              </span>
              {row.botAccount ? (
                <span
                  data-nabla-row-meta=""
                  className="min-w-0 shrink-2 truncate text-sidebar-muted-foreground"
                >
                  {row.botAccount}
                </span>
              ) : null}
            </span>
            {STATE[row.status] === null ? (
              <NablaRowTime timestamp={row.updatedAt} />
            ) : (
              <NablaState state={STATE[row.status]} />
            )}
          </span>
          <span
            data-nabla-row-title=""
            data-unread={unread ? "true" : undefined}
            className="truncate font-normal"
          >
            {row.title}
          </span>
        </span>
      </button>
    </li>
  );
}

/** The conversations of personal agents the sidebar lists: none outside Nabla. */
function useListedBotChats(searchQuery: string): readonly NablaBotChatThread[] {
  const embedded = useNablaEmbedded();
  const rows = useNablaBotChats();
  const query = searchQuery.trim().toLowerCase();
  return embedded
    ? rows.filter((row) =>
        [row.title, row.botName, row.botAccount].some((text) =>
          text?.toLowerCase().includes(query),
        ),
      )
    : [];
}

/** The thread list's name, which it needs only while the personal agents stand above it. */
export function NablaThreadsHeading({ searchQuery }: { searchQuery: string }) {
  return useListedBotChats(searchQuery).length === 0 ? null : (
    <h2
      data-testid="nabla-threads-heading"
      className="flex h-8 items-center px-2.5 text-xs font-medium text-sidebar-muted-foreground"
    >
      Threads
    </h2>
  );
}

/**
 * The conversations of personal agents (`chat_start` sessions), above the thread list. Each opens
 * at `/nabla/bot-chat/$sessionId`; the settled ones are folded under a heading at the section's end.
 */
export const NablaBotThreadsSection = memo(function NablaBotThreadsSection({
  searchQuery = "",
}: {
  searchQuery?: string;
}) {
  const found = useListedBotChats(searchQuery);
  const [collapsed, setCollapsed] = useState(false);
  const tail = useNablaSettledTail(null);
  const shelf = useNablaShelf("personal-agents-settled");
  const navigate = useNavigate();
  const { isMobile, setOpenMobile } = useSidebar();
  const activeSessionId = useLocation({
    select: (location) => {
      if (!location.pathname.startsWith(BOT_CHAT_PREFIX)) return null;
      return decodeURIComponent(location.pathname.slice(BOT_CHAT_PREFIX.length));
    },
  });
  if (found.length === 0) return null;

  const openRows = found.filter((row) => !row.settled);
  const settledRows = found.filter((row) => row.settled);
  const searching = searchQuery.trim() !== "";
  const waiting = openRows.filter((row) => row.status === "waiting").length;
  // A search shows all it finds, and the open conversation is always in the list.
  const shownSettled = settledRows.filter(
    (row, index) =>
      searching || (shelf.expanded && index < tail.count) || row.id === activeSessionId,
  );
  const renderRow = (row: NablaBotChatThread) => (
    <BotThreadRow
      key={row.id}
      row={row}
      active={activeSessionId === row.id}
      onOpen={() => {
        if (isMobile) setOpenMobile(false);
        void navigate({ to: "/nabla/bot-chat/$sessionId", params: { sessionId: row.id } });
      }}
    />
  );

  return (
    <SidebarGroup data-testid="nabla-bot-threads">
      <div className="mx-0.5">
        <CollapsibleSectionHeader
          expanded={!collapsed}
          onClick={() => setCollapsed((value) => !value)}
          data-testid="nabla-bot-threads-toggle"
          accessory={
            // Folded, the heading says what its rows would.
            <NablaShelfCount waiting={collapsed ? waiting : 0} count={openRows.length} />
          }
        >
          Personal agents
        </CollapsibleSectionHeader>
      </div>
      {collapsed ? null : (
        <ul data-nabla-bot-threads-menu="">
          {openRows.map(renderRow)}
          {searching || settledRows.length === 0 ? null : (
            <NablaShelfHeading
              column="list"
              label="Settled"
              shelf={shelf}
              count={settledRows.length}
              waiting={settledRows.filter((row) => row.status === "waiting").length}
              first={openRows.length > 0}
            />
          )}
          {shownSettled.map(renderRow)}
          {searching || !shelf.expanded ? null : (
            <NablaShowMore column="list" tail={tail} more={settledRows.length > tail.count} />
          )}
        </ul>
      )}
    </SidebarGroup>
  );
});
