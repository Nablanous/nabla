import type { EnvironmentThreadShell } from "@nabla-engine/client-runtime/state/models";
import { isThreadWorking } from "@nabla-engine/client-runtime/state/thread-inbox";
import { resolveSettledThreadTimestamp } from "@nabla-engine/client-runtime/state/thread-sort";
import { scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import type { ScopedThreadRef } from "@nabla-engine/contracts";
import { useMatches, useNavigate } from "@tanstack/react-router";
import * as Schema from "effect/Schema";
import { ChevronDownIcon, ChevronsUpDownIcon, MonitorIcon } from "lucide-react";
import { type KeyboardEvent, type MouseEvent, type ReactNode, useId } from "react";

import { hasUnseenCompletion, resolveSidebarRowStatus } from "../components/Sidebar.logic";
import { Badge } from "../components/ui/badge";
import { Menu, MenuPopup, MenuRadioGroup, MenuRadioItem, MenuTrigger } from "../components/ui/menu";
import { useSidebar } from "../components/ui/sidebar";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../components/ui/tooltip";
import { useLocalStorage } from "../hooks/useLocalStorage";
import { cn } from "../lib/utils";
import { usePrimaryEnvironmentId } from "../state/environments";
import { useNablaEmbedded } from "./nablaEmbedded";
import {
  activeNablaOrgs,
  nablaOrgThreadTarget,
  type NablaTeamSession,
  useNablaOrgs,
} from "./nablaOrgs";
import {
  type NablaOrgSplit,
  type NablaOrgView,
  nablaOrganizationById,
  nablaOrgNeedYou,
  nablaOrgNeedYouInScope,
  nablaOrgRunningCount,
  nablaOrgScopeLabel,
  resolveNablaOrgScope,
  scopedNablaTeamSessions,
} from "./nablaOrgThreads.logic";
import { NablaQuietRow, NablaShelfHeading, NablaShowMore, NablaWakeTime } from "./NablaQuietRow";
import { NablaRowTime } from "./NablaRowTime";
import { NablaRunningArc } from "./NablaRunningArc";
import { type NablaSettledTail, type NablaShelf, useNablaShelf } from "./nablaSettledTail";
import { nablaSettledRowState } from "./nablaSettledWaiting";
import { NablaState } from "./NablaStateWord";
import { NablaThreadFace } from "./NablaThreadFace";
import { nablaThreadNeedsPerson, nablaThreadState, type NablaStateWords } from "./nablaThreadState";

// 기기마다 기억한다(계약: fold state 와 고른 조직은 per device).
export const NABLA_ORG_REGION_OPEN_KEY = "nabla:sidebar:org-region-open";
export const NABLA_ORG_SCOPE_KEY = "nabla:sidebar:org-scope";
// 메뉴의 "All organizations" 값: 앞에 공백이 있어 읽기 함수가 받는 어떤 조직 id 와도 같을 수 없다
// (id 는 양끝 공백을 거절한다). id 가 "all" 인 조직도 따로 고를 수 있다.
const NABLA_ALL_ORGANIZATIONS_VALUE = " all organizations";
const TEAM_SESSION_ROUTE_ID = "/_chat/nabla/team/$sessionId";

const StoredScope = Schema.NullOr(Schema.String);

/**
 * The organization view the sidebar splits its threads by, else null: only inside Nabla's Chat tab,
 * and only once a valid `nabla:orgs` payload lists at least one organization (interface 6).
 */
export function useNablaOrgView(): NablaOrgView | null {
  const embedded = useNablaEmbedded();
  const primaryEnvironmentId = usePrimaryEnvironmentId();
  const orgs = activeNablaOrgs(useNablaOrgs());
  const [stored] = useLocalStorage(NABLA_ORG_SCOPE_KEY, null, StoredScope);
  const [open] = useLocalStorage(NABLA_ORG_REGION_OPEN_KEY, false, Schema.Boolean);
  if (!embedded || orgs === null) return null;
  return { orgs, primaryEnvironmentId, scope: resolveNablaOrgScope(orgs, stored), open };
}

/** Statuses of my threads that wait on me, as the thread list shows them. */
const waitsOnMe = (thread: EnvironmentThreadShell): boolean =>
  nablaThreadNeedsPerson(resolveSidebarRowStatus(thread));

type RegionProps = {
  activeThreadId: string | null;
  /** Whether the region's settled threads are open, how many it shows, and whether it can show more. */
  settledShelf: NablaShelf;
  /** How many there are; `null` while older ones are not held here. */
  settledCount: number | null;
  settledTail: NablaSettledTail;
  moreSettled: boolean;
  /** How the older settled threads this client does not hold yet are doing. */
  olderSettled: { loading: boolean; failed: boolean; retry: () => void };
  onOpenThread: (thread: EnvironmentThreadShell) => void;
  onThreadContextMenu: (threadRef: ScopedThreadRef, position: { x: number; y: number }) => void;
};

/**
 * My organization threads and teammates' sessions, below the personal list (interface 6): the bar
 * folds them away, and unfolded their rows take at most half of the thread area. Without a view,
 * nothing.
 */
export function NablaOrgRegion({
  split,
  ...props
}: RegionProps & {
  split: NablaOrgSplit<EnvironmentThreadShell> | undefined;
}) {
  // 빈 사이드바는 그 밖의 훅을 부르지 않는다: useId 하나도 이후 id 를 밀어 오늘과 다른 마크업이 된다.
  return split === undefined ? null : <OrgRegion split={split} {...props} />;
}

function OrgBar({
  split,
  listId,
}: {
  split: NablaOrgSplit<EnvironmentThreadShell>;
  listId: string | null;
}) {
  const [, setOpen] = useLocalStorage(NABLA_ORG_REGION_OPEN_KEY, false, Schema.Boolean);
  const [, setStoredScope] = useLocalStorage(NABLA_ORG_SCOPE_KEY, null, StoredScope);

  const { view } = split;
  const open = view.open;
  const organizations = view.orgs.organizations;
  const several = organizations.length > 1;
  const scopeLabel = nablaOrgScopeLabel(view.orgs, view.scope);
  const running = nablaOrgRunningCount(
    view,
    split.regionThreads.filter((thread) => isThreadWorking(thread)).length,
  );
  // 막대의 수는 화면의 조직 것이다(모든 조직이면 합계). 고르지 않은 조직에서 기다리는 스레드는
  // 선택기의 `+수` 와 메뉴의 수가 알린다.
  const needYou = nablaOrgNeedYou(split, waitsOnMe);
  const needYouHere = nablaOrgNeedYouInScope(needYou, view.scope);
  const elsewhereWords =
    needYou.elsewhere > 0 ? `${needYou.elsewhere} need you in another organization` : null;
  const triggerName = `Organization: ${scopeLabel}${elsewhereWords ? `, ${elsewhereWords}` : ""}`;
  const menuItemName = (name: string, count: number) =>
    count > 0 ? `${name}, ${count} need you` : name;

  return (
    <div
      data-testid="nabla-org-bar"
      className="relative mx-(--sidebar-content-inset) mt-1 flex h-8 shrink-0 items-center gap-2 px-2.5 text-xs font-medium text-sidebar-muted-foreground"
    >
      {/* The whole bar folds and unfolds, behind the menu and the counts. */}
      <button
        type="button"
        aria-expanded={open}
        aria-controls={listId ?? undefined}
        aria-label={several ? "Organization threads" : `Organization threads: ${scopeLabel}`}
        data-testid="nabla-org-region-toggle"
        onClick={() => setOpen((value) => !value)}
        className="absolute inset-0 cursor-pointer rounded-md focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
      />
      {several ? null : (
        <span aria-hidden className="pointer-events-none min-w-0 truncate">
          {scopeLabel}
        </span>
      )}
      {several ? (
        <Menu>
          <Tooltip>
            <TooltipTrigger
              render={
                <MenuTrigger
                  aria-label={triggerName}
                  data-testid="nabla-org-menu-trigger"
                  render={
                    <button
                      type="button"
                      className="relative -mx-1 inline-flex h-6 min-w-0 cursor-pointer items-center gap-1 rounded-md px-1 transition-colors hover:bg-sidebar-row-hover hover:text-sidebar-foreground focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring data-popup-open:bg-sidebar-row-hover"
                    />
                  }
                />
              }
            >
              <span className="min-w-0 truncate text-left">{scopeLabel}</span>
              {elsewhereWords ? (
                <span
                  aria-hidden
                  data-testid="nabla-org-need-you-elsewhere"
                  className="shrink-0 tabular-nums text-sidebar-foreground"
                >
                  +{needYou.elsewhere}
                </span>
              ) : null}
              <ChevronsUpDownIcon aria-hidden className="size-3 shrink-0 opacity-70" />
            </TooltipTrigger>
            <TooltipPopup side="top">
              {elsewhereWords ? `${scopeLabel}. ${elsewhereWords}` : scopeLabel}
            </TooltipPopup>
          </Tooltip>
          <MenuPopup side="top" align="start" className="min-w-48">
            <MenuRadioGroup
              aria-label="Organization"
              value={view.scope ?? NABLA_ALL_ORGANIZATIONS_VALUE}
              onValueChange={(value: string) =>
                setStoredScope(value === NABLA_ALL_ORGANIZATIONS_VALUE ? null : value)
              }
            >
              <MenuRadioItem
                value={NABLA_ALL_ORGANIZATIONS_VALUE}
                aria-label={menuItemName("All organizations", needYou.total)}
                closeOnClick
              >
                <MenuItemLabel name="All organizations" count={needYou.total} />
              </MenuRadioItem>
              {organizations.map((organization) => {
                const count = needYou.byOrg.get(organization.id) ?? 0;
                return (
                  <MenuRadioItem
                    key={organization.id}
                    value={organization.id}
                    aria-label={menuItemName(organization.name, count)}
                    closeOnClick
                  >
                    <MenuItemLabel name={organization.name} count={count} />
                  </MenuRadioItem>
                );
              })}
            </MenuRadioGroup>
          </MenuPopup>
        </Menu>
      ) : null}
      {needYouHere > 0 || running > 0 ? (
        // 기다리는 일은 숫자, 도는 일은 도는 호와 숫자다: 조직 이름이 남는 폭을 다 쓴다. 낱말은
        // 툴팁과 접근 이름에 있다.
        <span className="relative -mr-1 ml-auto flex shrink-0 items-center gap-0.5 tabular-nums">
          {needYouHere > 0 ? (
            <BarCount
              testId="nabla-org-need-you"
              count={needYouHere}
              words="need you"
              className="text-sidebar-foreground"
            />
          ) : null}
          {running > 0 ? (
            <BarCount
              testId="nabla-org-running"
              count={running}
              words="running"
              mark={<NablaRunningArc />}
              className="font-normal"
            />
          ) : null}
        </span>
      ) : null}
      <ChevronDownIcon
        aria-hidden
        className={cn(
          "pointer-events-none relative size-3 shrink-0 transition-transform",
          needYouHere + running === 0 && "ml-auto",
          !open && "-rotate-90",
        )}
      />
    </div>
  );
}

/**
 * One of the bar's counts: the number, the words in its tooltip and accessible name.
 * It is in the tab order, so a keyboard opens the tooltip with the words as a pointer does.
 */
function BarCount({
  testId,
  count,
  words,
  mark,
  className,
}: {
  testId: string;
  count: number;
  words: string;
  mark?: ReactNode;
  className: string;
}) {
  const label = `${count} ${words}`;
  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <span
            role="img"
            aria-label={label}
            tabIndex={0}
            data-testid={testId}
            className={cn(
              "flex items-center gap-1 rounded-sm px-1 py-0.5 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
              className,
            )}
          />
        }
      >
        {mark}
        <span aria-hidden>{count}</span>
      </TooltipTrigger>
      <TooltipPopup side="top">{label}</TooltipPopup>
    </Tooltip>
  );
}

/** An organization menu item: its name, then its need-you count (the words are in the item's name). */
function MenuItemLabel({ name, count }: { name: string; count: number }) {
  return (
    <span className="flex min-w-0 items-center gap-2">
      <span className="min-w-0 flex-1 truncate">{name}</span>
      {count > 0 ? (
        <span
          aria-hidden
          data-testid="nabla-org-menu-need-you"
          className="shrink-0 text-xs font-medium tabular-nums"
        >
          {count}
        </span>
      ) : null}
    </span>
  );
}

function OrgRegion({
  split,
  activeThreadId,
  settledShelf,
  settledCount,
  settledTail,
  moreSettled,
  olderSettled,
  onOpenThread,
  onThreadContextMenu,
}: RegionProps & { split: NablaOrgSplit<EnvironmentThreadShell> }) {
  const navigate = useNavigate();
  const { isMobile, setOpenMobile } = useSidebar();
  const activeSessionId = useMatches({
    select: (matches) => {
      const match = matches.at(-1);
      return match?.routeId === TEAM_SESSION_ROUTE_ID
        ? ((match.params as { sessionId?: string }).sessionId ?? null)
        : null;
    },
  });
  const listId = useId();

  const { view } = split;
  const open = view.open;
  const organizationById = nablaOrganizationById(view.orgs);
  const several = view.orgs.organizations.length > 1;
  const scopeLabel = nablaOrgScopeLabel(view.orgs, view.scope);
  const sessions = scopedNablaTeamSessions(view);
  const away = (view.orgs.away ?? [])
    .filter((row) => view.scope === null || row.orgId === view.scope)
    .filter(
      (row, index, rows) =>
        !row.problem ||
        rows.findIndex((item) => item.orgId.split("/")[0] === row.orgId.split("/")[0]) === index,
    );
  const awayCount = away.reduce(
    (n, row) => n + row.threads.length + Number(Boolean(row.problem)),
    0,
  );
  const snoozedShelf = useNablaShelf("organization-snoozed");
  // The open conversation is always in the list.
  const snoozed = split.snoozedThreads.filter(
    (thread) => snoozedShelf.expanded || thread.id === activeThreadId,
  );
  const settled = split.settledThreads.filter(
    (thread, index) =>
      (settledShelf.expanded && index < settledTail.count) || thread.id === activeThreadId,
  );
  const rowsAbove = split.regionThreads.length + sessions.length + awayCount > 0;
  const empty =
    split.regionThreads.length +
      split.snoozedThreads.length +
      split.settledThreads.length +
      awayCount +
      sessions.length ===
    0;
  const closeMobileSheet = () => {
    if (isMobile) setOpenMobile(false);
  };
  // 조직을 여러 개 볼 때만 행에 조직 이름을 붙인다.
  const projectLine = (orgId: string, projectName: string) =>
    view.scope === null && several
      ? `${organizationById.get(orgId)?.name ?? ""} · ${projectName}`
      : projectName;
  const threadRow = (thread: EnvironmentThreadShell) => {
    const entry = split.entryFor(thread);
    return {
      active: activeThreadId === thread.id,
      title: thread.title,
      detail: entry ? projectLine(entry.orgId, entry.projectName) : "",
      face: <NablaThreadFace thread={thread} size={20} />,
      onClick: () => {
        closeMobileSheet();
        onOpenThread(thread);
      },
      onMenu: (position: { x: number; y: number }) =>
        onThreadContextMenu(scopeThreadRef(thread.environmentId, thread.id), position),
    };
  };

  return (
    <section
      aria-label="Organization threads"
      data-nabla-org-region={open ? "open" : "folded"}
      className={cn(
        "flex min-h-0 w-full flex-col border-t border-sidebar-border bg-sidebar",
        // 펼치면 개인 목록과 남는 높이를 반씩 나누되 내용보다 커지지 않는다:
        // 개인 쪽은 늘 절반 이상을 갖고 따로 스크롤한다. 위아래 여백을 여기 두면 절반을 넘긴다.
        open ? "max-h-max flex-1" : "shrink-0 pb-1",
      )}
    >
      <OrgBar split={split} listId={open ? listId : null} />
      {open ? (
        <ul
          id={listId}
          aria-label={`Organization threads: ${scopeLabel}`}
          onKeyDown={moveRowFocus}
          className="flex min-h-0 flex-1 flex-col gap-px overflow-y-auto overscroll-contain px-(--sidebar-content-inset) pb-1"
        >
          {split.regionThreads.map((thread) => {
            const state = nablaThreadState(resolveSidebarRowStatus(thread));
            return (
              <RegionRow
                key={`thread:${thread.environmentId}:${thread.id}`}
                {...threadRow(thread)}
                unread={state === null && hasUnseenCompletion(thread)}
                state={state}
              />
            );
          })}
          {away.map((home) =>
            home.problem ? (
              <li
                key={home.orgId}
                className="list-none px-2.5 py-1.5 text-xs text-sidebar-muted-foreground"
              >
                {home.problem === "offline"
                  ? `${home.computer} is offline`
                  : home.problem === "connect"
                    ? `Connect to ${home.computer} in Workspace`
                    : home.problem === "update"
                      ? `Update Nabla on ${home.computer}`
                      : `Can't reach ${home.computer}`}
              </li>
            ) : (
              home.threads.map((thread) => (
                <RegionRow
                  key={JSON.stringify([home.orgId, thread.threadId])}
                  active={false}
                  title={thread.title}
                  detail={projectLine(home.orgId, thread.projectName)}
                  face={<MonitorIcon className="size-4" />}
                  state={null}
                  onClick={() => {
                    closeMobileSheet();
                    void navigate(nablaOrgThreadTarget(home, thread.threadId));
                  }}
                />
              ))
            ),
          )}
          {sessions.map((session) => (
            <RegionRow
              key={`session:${session.id}`}
              active={activeSessionId === session.id}
              title={session.title}
              detail={`${session.person.name} · ${session.agent.name} · ${projectLine(session.orgId, session.projectName)}`}
              state={SESSION_STATE[session.state]}
              muted={session.state === "done"}
              face={<Initials session={session} />}
              onClick={() => {
                closeMobileSheet();
                void navigate({
                  to: "/nabla/team/$sessionId",
                  params: { sessionId: session.id },
                });
              }}
            />
          ))}
          {split.snoozedThreads.length > 0 ? (
            <NablaShelfHeading
              column="region"
              label="Snoozed"
              shelf={snoozedShelf}
              count={split.snoozedThreads.length}
              first={rowsAbove}
            />
          ) : null}
          {snoozed.map((thread) => (
            <PutAwayRow
              key={`thread:${thread.environmentId}:${thread.id}`}
              {...threadRow(thread)}
              word="Snoozed"
              end={
                thread.snoozedUntil == null ? null : <NablaWakeTime until={thread.snoozedUntil} />
              }
            />
          ))}
          {settledCount !== 0 ? (
            <NablaShelfHeading
              column="region"
              label="Settled"
              shelf={settledShelf}
              count={settledCount}
              waiting={split.settledThreads.filter(waitsOnMe).length}
              first={rowsAbove && split.snoozedThreads.length === 0}
            />
          ) : null}
          {settled.map((thread) => {
            const state = nablaSettledRowState(resolveSidebarRowStatus(thread));
            return (
              <PutAwayRow
                key={`thread:${thread.environmentId}:${thread.id}`}
                {...threadRow(thread)}
                word="Settled"
                end={
                  state === null ? (
                    <NablaRowTime timestamp={resolveSettledThreadTimestamp(thread)} />
                  ) : (
                    <NablaState state={state} />
                  )
                }
              />
            );
          })}
          {settledShelf.expanded ? (
            <NablaShowMore
              column="region"
              tail={settledTail}
              more={moreSettled}
              older={olderSettled}
            />
          ) : null}
          {empty ? <EmptyRegion split={split} scopeLabel={scopeLabel} /> : null}
        </ul>
      ) : null}
    </section>
  );
}

/**
 * The unfolded region with no row. With one organization picked it names that organization, and
 * when another organization waits on the person it says so and offers to show all of them.
 */
function EmptyRegion({
  split,
  scopeLabel,
}: {
  split: NablaOrgSplit<EnvironmentThreadShell>;
  scopeLabel: string;
}) {
  const [, setStoredScope] = useLocalStorage(NABLA_ORG_SCOPE_KEY, null, StoredScope);
  const { view } = split;
  const picked = view.orgs.organizations.length > 1 && view.scope !== null;
  const elsewhere = nablaOrgNeedYou(split, waitsOnMe).elsewhere;
  return (
    <li
      data-testid="nabla-org-region-empty"
      className="flex list-none flex-col items-center gap-1 px-2 py-3 text-center text-xs text-sidebar-muted-foreground"
    >
      <span>{picked ? `Nothing in ${scopeLabel}` : "No organization threads yet"}</span>
      {elsewhere > 0 ? (
        <>
          <span className="font-medium text-sidebar-foreground">
            {elsewhere} need you in another organization
          </span>
          <button
            type="button"
            onClick={() => setStoredScope(null)}
            className="cursor-pointer rounded-sm px-1 text-sidebar-foreground underline underline-offset-2 hover:text-sidebar-foreground/80 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
          >
            Show all organizations
          </button>
        </>
      ) : null}
    </li>
  );
}

/** Up and Down, Home and End move between the region's rows, as in the thread list. */
function moveRowFocus(event: KeyboardEvent<HTMLUListElement>) {
  const keys = ["ArrowDown", "ArrowUp", "Home", "End"];
  if (!keys.includes(event.key) || event.altKey || event.ctrlKey || event.metaKey) return;
  const rows = [...event.currentTarget.querySelectorAll<HTMLElement>("[data-nabla-org-row]")];
  if (rows.length === 0) return;
  const index = rows.indexOf(document.activeElement as HTMLElement);
  const next =
    event.key === "Home"
      ? 0
      : event.key === "End"
        ? rows.length - 1
        : event.key === "ArrowDown"
          ? Math.min(rows.length - 1, index + 1)
          : Math.max(0, index - 1);
  event.preventDefault();
  rows[next]?.focus();
}

// 동료 세션의 상태: 도는 것은 도는 호, 제 사람을 기다리는 것은 조용한 낱말이다(내가 할 일이 아니다).
// 쉬는 세션과 끝난 세션은 행의 접근 이름만 말하고, 끝난 행은 흐려진다.
const SESSION_STATE: Record<NablaTeamSession["state"], RegionRowState> = {
  running: "running",
  waiting: { word: "Waiting" },
  idle: { word: "Idle", quiet: true },
  done: { word: "Done", quiet: true },
};

function Initials({ session }: { session: NablaTeamSession }) {
  return (
    <span
      aria-hidden
      className="flex size-5 items-center justify-center rounded-full bg-card text-3xs ring-1 ring-sidebar-border ring-inset font-medium uppercase leading-none text-sidebar-foreground"
    >
      {session.person.initials}
    </span>
  );
}

/** The thread list's row menu, by pointer and by its keys (ContextMenu, Shift+F10). */
function rowMenu(onMenu: ((position: { x: number; y: number }) => void) | undefined) {
  if (onMenu === undefined) return {};
  return {
    onContextMenu: (event: MouseEvent) => {
      event.preventDefault();
      onMenu({ x: event.clientX, y: event.clientY });
    },
    onKeyDown: (event: KeyboardEvent) => {
      if (event.key !== "ContextMenu" && !(event.shiftKey && event.key === "F10")) return;
      event.preventDefault();
      const box = event.currentTarget.getBoundingClientRect();
      onMenu({ x: box.left, y: box.bottom });
    },
  };
}

interface RowProps {
  readonly active: boolean;
  readonly title: string;
  readonly detail: string;
  readonly face: ReactNode;
  readonly onClick: () => void;
  /** Settle, snooze, pin, rename, archive; teammates' rows have no menu. */
  readonly onMenu?: (position: { x: number; y: number }) => void;
}

/** My thread that is put away: one quiet line, whose organization is in its name. */
function PutAwayRow({
  word,
  detail,
  onMenu,
  ...row
}: RowProps & { readonly word: "Settled" | "Snoozed"; readonly end: ReactNode }) {
  return (
    <li className="list-none">
      <NablaQuietRow
        {...row}
        {...rowMenu(onMenu)}
        column="region"
        data-nabla-org-row=""
        aria-label={[row.title, detail, word].filter(Boolean).join(", ")}
      />
    </li>
  );
}

/** A row's state; `quiet` keeps the word to the row's accessible name. */
type RegionRowState = "running" | (NablaStateWords & { readonly quiet?: boolean }) | null;

function RegionRow({
  active,
  title,
  detail,
  state,
  unread = false,
  muted = false,
  face,
  onClick,
  onMenu,
}: RowProps & {
  readonly state: RegionRowState;
  /** Finished since it was last opened: the title is bold, as in the thread list. */
  readonly unread?: boolean;
  readonly muted?: boolean;
}) {
  const word = state === "running" ? "Working" : state?.word;
  return (
    <li className="list-none">
      <button
        {...rowMenu(onMenu)}
        type="button"
        data-nabla-org-row
        aria-current={active ? "page" : undefined}
        aria-label={[title, detail, unread ? "Done" : word].filter(Boolean).join(", ")}
        onClick={onClick}
        className={cn(
          "flex w-full cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-left transition-colors hover:bg-sidebar-row-hover focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
          // 스레드 목록의 열린 행과 같은 판: 밝은 판에서는 흰 행이 흰 사이드바에 묻히지 않게 가는 테를 두른다.
          active &&
            "bg-sidebar-row-active light:ring-1 light:ring-inset light:ring-sidebar-border/70",
          muted && "opacity-70",
        )}
      >
        <span className="flex size-5 shrink-0 items-center justify-center">{face}</span>
        <span className="flex min-w-0 flex-1 flex-col">
          <span
            className={cn(
              "truncate text-sm text-sidebar-foreground",
              unread ? "font-semibold" : "font-medium",
            )}
          >
            {title}
          </span>
          <span className="truncate text-xs text-sidebar-muted-foreground">{detail}</span>
        </span>
        <NablaState state={state !== "running" && state?.quiet ? null : state} />
      </button>
    </li>
  );
}

/** Beside an organization thread's title: `<organization> · <project>` (interface 6). */
export function NablaThreadOrgBadge({ threadId }: { threadId: string }) {
  const embedded = useNablaEmbedded();
  const orgs = activeNablaOrgs(useNablaOrgs());
  if (!embedded || orgs === null) return null;
  const entry = orgs.threads.find((thread) => thread.threadId === threadId);
  const organization = entry
    ? orgs.organizations.find((candidate) => candidate.id === entry.orgId)
    : undefined;
  if (entry === undefined || organization === undefined) return null;
  const label = `${organization.name} · ${entry.projectName}`;
  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <Badge
            variant="outline"
            // 기본 크기: sm(10px, 줄 높이 1)은 잘라내는 span 이 글자 아래를 자른다.
            data-testid="nabla-thread-org"
            className="max-w-48 min-w-0 shrink"
          />
        }
      >
        <span className="truncate">{label}</span>
      </TooltipTrigger>
      <TooltipPopup side="top">Organization project: {label}</TooltipPopup>
    </Tooltip>
  );
}
