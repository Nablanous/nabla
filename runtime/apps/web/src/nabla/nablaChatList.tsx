import type { EnvironmentThreadShell as Thread } from "@nabla-engine/client-runtime/state/models";
import type { ComponentProps } from "react";

import { botInsertionPoints, type useNablaBotRows } from "./NablaBotThreadsSection";
import { NablaOrgOffers } from "./NablaOrgOffers";
import { NablaOrgRegion } from "./NablaOrgRegion";
import { nablaWaitingCount } from "./nablaSettledWaiting";

type OrgProps = Omit<ComponentProps<typeof NablaOrgRegion>, "shelf">;
type Bots = ReturnType<typeof useNablaBotRows>;
type Section = "active" | "working" | "snoozed" | "settled";

/** Add non-draggable rows at the edges of the engine's sortable rows, without changing drag ids. */
export function nablaChatList(input: {
  bots: Bots;
  org: OrgProps;
  active: readonly Thread[];
  working: readonly Thread[];
  snoozed: readonly Thread[];
  settled: readonly Thread[];
  workingOpen: boolean;
  snoozedOpen: boolean;
  settledOpen: boolean;
  limit: number;
  returnedAt: (thread: Thread) => number | undefined;
}) {
  const { bots, org, limit, returnedAt } = input;
  const visible = (rows: readonly Thread[], open: boolean, count = Infinity) =>
    rows.filter(
      (row, i) =>
        (open && i < count) ||
        (org.activeThread?.threadId === row.id &&
          org.activeThread.environmentId === row.environmentId),
    );
  const orgRows = {
    working: visible(org.split?.workingThreads ?? [], input.workingOpen),
    snoozed: visible(org.split?.snoozedThreads ?? [], input.snoozedOpen),
    settled: visible(org.split?.settledThreads ?? [], input.settledOpen, limit),
  };
  const working = bots.working.filter(
    (bot) => input.workingOpen || bot.id === bots.activeSessionId,
  );
  const settled = bots.settled.filter(
    (bot, index) => (input.settledOpen && index < limit) || bot.id === bots.activeSessionId,
  );
  const insertions = {
    active: botInsertionPoints(input.active, bots.active, "active", returnedAt),
    working: botInsertionPoints(input.working, working, "working", returnedAt),
    settled: botInsertionPoints(input.settled, settled, "settled", returnedAt),
  };
  const before = (section: Section | "pinned", thread?: Thread) =>
    section === "pinned" || section === "snoozed"
      ? undefined
      : insertions[section].get(thread)?.map(bots.renderRow);
  const divided = {
    working: input.working.length + working.length > 0,
    snoozed: input.snoozed.length > 0,
    settled: input.settled.length + settled.length > 0,
  };
  const end = (section: Section) => [
    before(section),
    // Keep the bar's slot stable when the host first reports organizations. The sidebar
    // guards newly inserted sortable rows against clicks already in flight.
    section === "active" ? (
      <li key="organization" className="contents" role="presentation">
        <NablaOrgRegion {...org} />
        <NablaOrgOffers />
      </li>
    ) : (
      org.split &&
      orgRows[section].length > 0 && (
        <NablaOrgRegion
          key={section}
          {...org}
          shelf={{ kind: section, rows: orgRows[section], divided: divided[section] }}
        />
      )
    ),
  ];
  return {
    before,
    end,
    waiting:
      nablaWaitingCount(org.split?.settledThreads ?? []) +
      bots.settled.filter((bot) => bot.status === "waiting").length,
  };
}
