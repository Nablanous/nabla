import { useLocation, useNavigate } from "@tanstack/react-router";
import type { EnvironmentThreadShell } from "@nabla-engine/client-runtime/state/models";
import { resolveSettledThreadTimestamp } from "@nabla-engine/client-runtime/state/thread-sort";

import { useSidebar } from "../components/ui/sidebar";
import { cn } from "../lib/utils";
import { type NablaBotChatThread, useNablaBotChats } from "./nablaBotChats";
import { useNablaEmbedded } from "./nablaEmbedded";
import { NablaQuietRow } from "./NablaQuietRow";
import { NablaRowTime } from "./NablaRowTime";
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
          active={active}
          aria-label={`${row.title}, Settled, ${row.botName}`}
          title={row.title}
          face={<BotFace row={row} small />}
          end={
            STATE[row.status] === null ? (
              <NablaRowTime timestamp={row.updatedAt} />
            ) : (
              <NablaState state={STATE[row.status]} />
            )
          }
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
function useListedBotChats(searchQuery: string, here: boolean): readonly NablaBotChatThread[] {
  const embedded = useNablaEmbedded();
  const rows = useNablaBotChats();
  const query = searchQuery.trim().toLowerCase();
  return embedded && here
    ? rows.filter((row) =>
        [row.title, row.botName, row.botAccount].some((text) =>
          text?.toLowerCase().includes(query),
        ),
      )
    : [];
}

/** `here`: the list shows this computer's chats. Personal agents' conversations are this Nabla's. */
export function useNablaBotRows(searchQuery: string, here = true) {
  const found = useListedBotChats(searchQuery, here);
  const navigate = useNavigate();
  const { isMobile, setOpenMobile } = useSidebar();
  const activeSessionId = useLocation({
    select: (location) => {
      if (!location.pathname.startsWith(BOT_CHAT_PREFIX)) return null;
      return decodeURIComponent(location.pathname.slice(BOT_CHAT_PREFIX.length));
    },
  });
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

  return {
    activeSessionId,
    renderRow,
    results: searchQuery.trim() ? found.map(renderRow) : [],
    active: found.filter((row) => !row.settled && row.status !== "running"),
    working: found.filter((row) => !row.settled && row.status === "running"),
    settled: found.filter((row) => row.settled),
  };
}

export function botInsertionPoints(
  threads: readonly EnvironmentThreadShell[],
  bots: readonly NablaBotChatThread[],
  section: "active" | "working" | "settled",
  returnedAt: (thread: EnvironmentThreadShell) => number | undefined,
) {
  const before = new Map<EnvironmentThreadShell | undefined, NablaBotChatThread[]>();
  const time = (bot: NablaBotChatThread) => Date.parse(bot.updatedAt ?? "") || 0;
  // Only advance through the engine order. A manual drag must never reorder its neighbors.
  let index = 0;
  for (const bot of bots.toSorted((a, b) => time(b) - time(a))) {
    while (index < threads.length) {
      const thread = threads[index]!;
      const timestamp =
        section === "settled"
          ? Date.parse(resolveSettledThreadTimestamp(thread) ?? "")
          : Math.max(
              Date.parse(thread.createdAt),
              Date.parse(thread.latestRun?.requestedAt ?? "") || 0,
              Date.parse(thread.latestRun?.completedAt ?? "") || 0,
              Date.parse(thread.unsettledAt ?? "") || 0,
              returnedAt(thread) ?? 0,
            );
      if (time(bot) > timestamp) break;
      index++;
    }
    const key = threads[index];
    const group = before.get(key) ?? [];
    group.push(bot);
    before.set(key, group);
  }
  return before;
}
