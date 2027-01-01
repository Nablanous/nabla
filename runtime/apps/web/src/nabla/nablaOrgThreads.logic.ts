import type {
  AwayOrganization,
  NablaOrganization,
  NablaOrgs,
  NablaOrgThread,
  NablaTeamSession,
  NablaTeamSessionState,
} from "./nablaOrgs";

/** The organizations on screen: one organization's id, or null for all of them. */
export type NablaOrgScope = string | null;

/** What the region reads: the active message, the organization the person picked, the fold. */
export interface NablaOrgView {
  readonly orgs: NablaOrgs;
  readonly primaryEnvironmentId?: string | null;
  readonly scope: NablaOrgScope;
  /** Unfolded: the region's rows under its bar. Folded: the bar alone, in the same place. */
  readonly open: boolean;
}

/**
 * The scope the bar shows: the stored organization while the message lists it, else all. With one
 * organization, all of them is that one, so its id is the scope and no menu is drawn.
 */
export function resolveNablaOrgScope(orgs: NablaOrgs, stored: string | null): NablaOrgScope {
  if (orgs.organizations.length === 1) return orgs.organizations[0]!.id;
  return stored !== null && orgs.organizations.some((organization) => organization.id === stored)
    ? stored
    : null;
}

function inNablaOrgScope(orgId: string, scope: NablaOrgScope): boolean {
  return scope === null || scope === orgId;
}

/** The bar's name for the scope. */
export function nablaOrgScopeLabel(orgs: NablaOrgs, scope: NablaOrgScope): string {
  const organization =
    scope === null ? null : orgs.organizations.find((candidate) => candidate.id === scope);
  return organization?.name ?? "All organizations";
}

export function nablaOrganizationById(orgs: NablaOrgs): ReadonlyMap<string, NablaOrganization> {
  return new Map(orgs.organizations.map((organization) => [organization.id, organization]));
}

interface ThreadLike {
  readonly id: string;
  readonly environmentId?: string;
}

interface SidebarPartitionLike<T extends ThreadLike> {
  readonly pinnedThreads: readonly T[];
  readonly activeThreads: readonly T[];
  readonly workingThreads: readonly T[];
  readonly snoozedThreads: readonly T[];
  readonly settledThreads: readonly T[];
}

/** How the sidebar's lists split once Nabla reports an organization. */
export interface NablaOrgSplit<T extends ThreadLike> {
  readonly view: NablaOrgView;
  /** My open organization threads in scope, in the sidebar's section order. */
  readonly regionThreads: readonly T[];
  /** Organization halves of the shared shelves, independent of the bar's fold. */
  readonly workingThreads: readonly T[];
  readonly snoozedThreads: readonly T[];
  readonly settledThreads: readonly T[];
  /** Every organization thread, which the personal list no longer holds, for the thread search. */
  readonly hiddenThreads: readonly T[];
  /** Threads that belong under an organization bar, including the ones out of scope. */
  readonly openThreads: readonly T[];
  readonly entryFor: (thread: ThreadLike) => NablaOrgThread | undefined;
}

/** Which organization a thread is in, by its computer and its id: two computers may share an id. */
export function nablaOrgEntries(orgs: NablaOrgs, primaryEnvironmentId?: string | null) {
  const local = new Map(orgs.threads.map((thread) => [thread.threadId, thread]));
  const remote = new Map<string, Map<string, NablaOrgThread>>();
  for (const home of orgs.away ?? []) {
    const entries = remote.get(home.environmentId) ?? new Map<string, NablaOrgThread>();
    for (const thread of home.threads) {
      entries.set(thread.threadId, { ...thread, orgId: home.orgId });
    }
    remote.set(home.environmentId, entries);
  }
  const entryFor = ({ id, environmentId }: ThreadLike): NablaOrgThread | undefined => {
    if (environmentId && remote.has(environmentId)) return remote.get(environmentId)?.get(id);
    if (primaryEnvironmentId && primaryEnvironmentId !== environmentId) return undefined;
    return local.get(id);
  };
  return { remote, entryFor };
}

/**
 * My organization threads leave every section of the personal list for the region (interface 6);
 * those of an organization out of scope show only in the search. Without a view, the partition
 * itself, untouched.
 */
export function splitNablaOrgThreads<P extends SidebarPartitionLike<ThreadLike>>(
  partition: P,
  view: NablaOrgView | null,
): P & { readonly nablaOrg?: NablaOrgSplit<P["settledThreads"][number]> } {
  type T = P["settledThreads"][number];
  if (view === null) return partition;
  const { remote, entryFor } = nablaOrgEntries(view.orgs, view.primaryEnvironmentId);
  const shelved = new Set<NablaOrgThread>();
  const hiddenThreads: T[] = [];
  const openThreads: T[] = [];
  const split = (list: readonly T[], shelf?: "working" | "snoozed" | "settled") => {
    const personal: T[] = [];
    const region: T[] = [];
    for (const thread of list) {
      const entry = entryFor(thread);
      if (entry === undefined) {
        personal.push(thread);
        continue;
      }
      hiddenThreads.push(thread);
      if (!shelf) openThreads.push(thread);
      // Live remote rows already have their own navigation target in the host message.
      if (thread.environmentId && remote.has(thread.environmentId)) {
        if (!shelf) continue;
        shelved.add(entry);
      }
      if (inNablaOrgScope(entry.orgId, view.scope)) region.push(thread);
    }
    return { personal, region };
  };
  const pinned = split(partition.pinnedThreads);
  const active = split(partition.activeThreads);
  const working = split(partition.workingThreads, "working");
  const snoozed = split(partition.snoozedThreads, "snoozed");
  const settled = split(partition.settledThreads, "settled");
  const away =
    shelved.size &&
    view.orgs.away?.map((home) => ({
      ...home,
      threads: home.threads.filter((thread) => {
        const entry = remote.get(home.environmentId)?.get(thread.threadId);
        return !entry || !shelved.has(entry);
      }),
    }));
  return {
    ...partition,
    pinnedThreads: pinned.personal,
    activeThreads: active.personal,
    workingThreads: working.personal,
    snoozedThreads: snoozed.personal,
    settledThreads: settled.personal,
    nablaOrg: {
      view: away ? { ...view, orgs: { ...view.orgs, away } } : view,
      regionThreads: [...pinned.region, ...active.region],
      workingThreads: working.region,
      snoozedThreads: snoozed.region,
      settledThreads: settled.region,
      hiddenThreads,
      openThreads,
      entryFor,
    },
  };
}

/** An organization on another computer, as the region shows it. */
export interface NablaAwayHome<T extends ThreadLike> {
  readonly home: AwayOrganization;
  /** What the host named, with the thread this client has loaded from there, if it has. */
  readonly rows: ReadonlyArray<{
    readonly named: AwayOrganization["threads"][number];
    readonly thread: T | undefined;
  }>;
  /** Why the computer does not answer, told once for each computer; null when there is no need. */
  readonly problem: string | null;
}

/**
 * The organizations in scope on other computers. Their loaded threads keep the sidebar's section
 * order, as on the computer itself. A computer Nabla could not ask needs no word while Chat still
 * talks to it and its threads are on the list.
 */
export function nablaAwayHomes<T extends ThreadLike>(
  { view, openThreads, hiddenThreads }: NablaOrgSplit<T>,
  connected: ReadonlyArray<string>,
): ReadonlyArray<NablaAwayHome<T>> {
  const homes = (view.orgs.away ?? []).filter((home) => inNablaOrgScope(home.orgId, view.scope));
  const computerOf = (home: AwayOrganization) => home.orgId.split("/")[0]!;
  const told = new Set(
    homes
      .filter(
        ({ problem, threads, environmentId }) =>
          (problem === "offline" || problem === "unreachable") &&
          connected.includes(environmentId) &&
          (threads.length > 0 ||
            hiddenThreads.some((thread) => thread.environmentId === environmentId)),
      )
      .map(computerOf),
  );
  const keyOf = (environmentId: string | undefined, id: string) =>
    JSON.stringify([environmentId, id]);
  const loaded = new Map(
    openThreads.map((thread, index) => [keyOf(thread.environmentId, thread.id), { thread, index }]),
  );
  return homes.flatMap((home) => {
    const computer = computerOf(home);
    const problem = home.problem && !told.has(computer) ? home.problem : null;
    if (problem) told.add(computer);
    const rows = home.threads
      .map((named) => ({ named, at: loaded.get(keyOf(home.environmentId, named.threadId)) }))
      .toSorted((left, right) => (left.at?.index ?? loaded.size) - (right.at?.index ?? loaded.size))
      .map(({ named, at }) => ({ named, thread: at?.thread }));
    return problem || rows.length > 0 ? [{ home, rows, problem }] : [];
  });
}

/** Whether the organizations in scope list a thread the client does not hold: an older one. */
export function nablaOrgHoldsOlder(view: NablaOrgView, held: ReadonlyArray<ThreadLike>): boolean {
  const heldIds = new Set(held.map((thread) => thread.id));
  return view.orgs.threads.some(
    (thread) => inNablaOrgScope(thread.orgId, view.scope) && !heldIds.has(thread.threadId),
  );
}

const STATE_ORDER: Record<NablaTeamSessionState, number> = {
  running: 0,
  waiting: 1,
  idle: 2,
  done: 3,
};

/** Teammates' sessions in scope: running first, then waiting, idle and done, newest first. */
export function scopedNablaTeamSessions(view: NablaOrgView): ReadonlyArray<NablaTeamSession> {
  return view.orgs.sessions
    .filter((session) => inNablaOrgScope(session.orgId, view.scope))
    .toSorted(
      (left, right) =>
        STATE_ORDER[left.state] - STATE_ORDER[right.state] ||
        Date.parse(right.updatedAt) - Date.parse(left.updatedAt),
    );
}

/** How many of my threads wait on me: in all, per organization, and outside the one in scope. */
export interface NablaOrgNeedYou {
  readonly total: number;
  readonly byOrg: ReadonlyMap<string, number>;
  readonly elsewhere: number;
}

/**
 * Counts my open organization rows that wait on me over EVERY organization, whatever is in
 * scope (interface 6): a thread of an organization not on screen leaves the personal list and is not
 * in the region, so the selector's number and the menu are its only signal.
 */
export function nablaOrgNeedYou<T extends ThreadLike>(
  split: NablaOrgSplit<T>,
  waitsOnMe: (thread: T) => boolean,
): NablaOrgNeedYou {
  const byOrg = new Map<string, number>();
  let total = 0;
  for (const thread of split.openThreads) {
    const orgId = split.entryFor(thread)?.orgId;
    if (orgId === undefined || !waitsOnMe(thread)) continue;
    byOrg.set(orgId, (byOrg.get(orgId) ?? 0) + 1);
    total += 1;
  }
  const scope = split.view.scope;
  const elsewhere = scope === null ? 0 : total - (byOrg.get(scope) ?? 0);
  return { total, byOrg, elsewhere };
}

/**
 * The bar's need-you count: the organization on screen's own, or all of them with All
 * organizations picked. What waits elsewhere shows on the selector (`elsewhere`), not here.
 */
export function nablaOrgNeedYouInScope(needYou: NablaOrgNeedYou, scope: NablaOrgScope): number {
  return scope === null ? needYou.total : (needYou.byOrg.get(scope) ?? 0);
}

/** The bar's count: teammates' running sessions in scope plus my threads in scope that work. */
export function nablaOrgRunningCount(view: NablaOrgView, myWorkingThreads: number): number {
  return (
    view.orgs.sessions.filter(
      (session) => session.state === "running" && inNablaOrgScope(session.orgId, view.scope),
    ).length + myWorkingThreads
  );
}
