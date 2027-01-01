import { describe, expect, it } from "vite-plus/test";

import { isNablaTeamSessionId, nablaOrgThreadTarget, readNablaOrgsPayload } from "./nablaOrgs";
import {
  nablaAwayHomes,
  nablaOrgEntries,
  nablaOrgHoldsOlder,
  nablaOrgNeedYou,
  nablaOrgRunningCount,
  nablaOrgScopeLabel,
  resolveNablaOrgScope,
  scopedNablaTeamSessions,
  splitNablaOrgThreads,
} from "./nablaOrgThreads.logic";

const session = (overrides: Record<string, unknown> = {}) => ({
  id: "sess-1",
  orgId: "acme",
  projectName: "web-app",
  title: "Fix the login redirect",
  person: { name: "Mina Kim", initials: "MK" },
  agent: { name: "Claude Code" },
  state: "running",
  updatedAt: "2026-11-20T09:30:00Z",
  ...overrides,
});

const orgsMessage = (overrides: Record<string, unknown> = {}) => ({
  type: "nabla:orgs",
  version: 1,
  organizations: [
    { id: "acme", name: "Acme Engineering" },
    { id: "beta", name: "Beta Labs" },
  ],
  threads: [{ threadId: "thread-org", orgId: "acme", projectName: "web-app" }],
  sessions: [session()],
  ...overrides,
});

const repeat = (char: string, count: number) => char.repeat(count);

describe("the nabla:orgs reader", () => {
  it("reads a message of exactly the contract's shape", () => {
    expect(readNablaOrgsPayload(orgsMessage())).toEqual({
      organizations: [
        { id: "acme", name: "Acme Engineering" },
        { id: "beta", name: "Beta Labs" },
      ],
      threads: [{ threadId: "thread-org", orgId: "acme", projectName: "web-app" }],
      sessions: [session()],
    });
    // No organization at all is a valid message: the region then draws nothing.
    expect(
      readNablaOrgsPayload(orgsMessage({ organizations: [], threads: [], sessions: [] })),
    ).toEqual({ organizations: [], threads: [], sessions: [] });
    for (const state of ["running", "waiting", "idle", "done"]) {
      expect(readNablaOrgsPayload(orgsMessage({ sessions: [session({ state })] }))).not.toBeNull();
    }
    expect(
      readNablaOrgsPayload(
        orgsMessage({ sessions: [session({ updatedAt: "2026-11-20T09:30:00.123+09:00" })] }),
      ),
    ).not.toBeNull();
  });

  it("keeps matching names and thread ids on their own computers and rejects ambiguous rows", () => {
    const orgId = "own:dev_laptop/acme";
    const remote = {
      orgId,
      computer: "Laptop",
      environmentId: "env-laptop",
      problem: "",
      threads: [{ threadId: "thread-org", title: "The remote thread", projectName: "Web" }],
    };
    const data = orgsMessage({
      version: 2,
      here: "Office",
      away: [remote],
      organizations: [
        { id: "acme", name: "Acme" },
        { id: orgId, name: "Acme" },
      ],
      sessions: [session(), session({ orgId, id: "own:dev_laptop:sess-1" })],
    });
    const read = readNablaOrgsPayload(data);
    expect(read?.organizations.map((row) => row.name)).toEqual(["Acme · Office", "Acme · Laptop"]);
    expect(read?.away).toEqual([remote]);
    const home = read!.away![0]!;
    expect(nablaOrgThreadTarget(home, home.threads[0]!.threadId)).toEqual({
      to: "/nabla/environment/$environmentId",
      params: { environmentId: "env-laptop" },
      search: { thread: "thread-org" },
    });
    expect(read?.sessions).toHaveLength(2);
    expect(readNablaOrgsPayload({ ...data, sessions: [session({ orgId })] })).toBeNull();
    // While it does not answer, Nabla names the threads it knew last, and no teammate's session.
    const quiet = { ...data, away: [{ ...remote, problem: "offline" }], sessions: [session()] };
    expect(readNablaOrgsPayload(quiet)?.away).toEqual(quiet.away);
    const nowhere = { ...remote, problem: "offline", environmentId: "" };
    expect(readNablaOrgsPayload({ ...quiet, away: [nowhere] })).toBeNull();
    expect(readNablaOrgsPayload({ ...quiet, away: [{ ...nowhere, threads: [] }] })).not.toBeNull();
    for (const bad of [
      { extra: true },
      { computer: " " },
      { environmentId: "" },
      { orgId: "acme" },
      { problem: "offline" },
      { threads: [...remote.threads, ...remote.threads] },
    ]) {
      expect(readNablaOrgsPayload({ ...data, away: [{ ...remote, ...bad }] })).toBeNull();
    }
  });

  it("drops the whole message for a key the contract does not name, at any level", () => {
    const withExtra = [
      { ...orgsMessage(), extra: 1 },
      orgsMessage({ organizations: [{ id: "acme", name: "Acme", email: "a@acme.test" }] }),
      orgsMessage({
        threads: [{ threadId: "t", orgId: "acme", projectName: "p", path: "/repo" }],
      }),
      orgsMessage({ sessions: [{ ...session(), transcript: "hello" }] }),
      orgsMessage({
        sessions: [session({ person: { name: "Mina", initials: "MK", email: "m@acme.test" } })],
      }),
      orgsMessage({ sessions: [session({ agent: { name: "Claude", token: "synthetic" } })] }),
    ];
    for (const data of withExtra) expect(readNablaOrgsPayload(data)).toBeNull();
    // A missing key is another shape too.
    const { sessions: _sessions, ...withoutSessions } = orgsMessage();
    expect(readNablaOrgsPayload(withoutSessions)).toBeNull();
  });

  it("drops the whole message for another type, version or container shape", () => {
    expect(readNablaOrgsPayload(orgsMessage({ type: "nabla:views" }))).toBeNull();
    expect(readNablaOrgsPayload(orgsMessage({ version: 2 }))).toBeNull();
    expect(readNablaOrgsPayload(orgsMessage({ version: "1" }))).toBeNull();
    expect(readNablaOrgsPayload(orgsMessage({ organizations: {} }))).toBeNull();
    expect(readNablaOrgsPayload(orgsMessage({ threads: null }))).toBeNull();
    expect(readNablaOrgsPayload(orgsMessage({ sessions: "none" }))).toBeNull();
    expect(readNablaOrgsPayload(orgsMessage({ organizations: [["acme", "Acme"]] }))).toBeNull();
    expect(readNablaOrgsPayload([orgsMessage()])).toBeNull();
    expect(readNablaOrgsPayload("nabla:orgs")).toBeNull();
    class Message {
      type = "nabla:orgs";
      version = 1;
      organizations = [];
      threads = [];
      sessions = [];
    }
    expect(readNablaOrgsPayload(new Message())).toBeNull();
  });

  it("drops the whole message over any limit", () => {
    const orgs = (count: number) =>
      Array.from({ length: count }, (_, index) => ({ id: `org-${index}`, name: `Org ${index}` }));
    expect(
      readNablaOrgsPayload(orgsMessage({ organizations: orgs(20), threads: [], sessions: [] })),
    ).not.toBeNull();
    expect(
      readNablaOrgsPayload(orgsMessage({ organizations: orgs(21), threads: [], sessions: [] })),
    ).toBeNull();
    const threads = (count: number) =>
      Array.from({ length: count }, (_, index) => ({
        threadId: `t-${index}`,
        orgId: "acme",
        projectName: "p",
      }));
    expect(readNablaOrgsPayload(orgsMessage({ threads: threads(500) }))).not.toBeNull();
    expect(readNablaOrgsPayload(orgsMessage({ threads: threads(501) }))).toBeNull();
    const sessions = (count: number) =>
      Array.from({ length: count }, (_, index) => session({ id: `s-${index}` }));
    expect(readNablaOrgsPayload(orgsMessage({ sessions: sessions(200) }))).not.toBeNull();
    expect(readNablaOrgsPayload(orgsMessage({ sessions: sessions(201) }))).toBeNull();

    const atLimit = orgsMessage({
      organizations: [{ id: repeat("a", 64), name: repeat("n", 80) }],
      threads: [
        { threadId: repeat("t", 512), orgId: repeat("a", 64), projectName: repeat("p", 80) },
      ],
      sessions: [
        session({
          id: repeat("s", 128),
          orgId: repeat("a", 64),
          projectName: repeat("p", 80),
          title: repeat("x", 120),
          person: { name: repeat("m", 60), initials: "ABC" },
          agent: { name: repeat("g", 60) },
        }),
      ],
    });
    expect(readNablaOrgsPayload(atLimit)).not.toBeNull();
    const over = [
      orgsMessage({
        organizations: [{ id: repeat("a", 65), name: "A" }],
        threads: [],
        sessions: [],
      }),
      orgsMessage({ organizations: [{ id: "acme", name: repeat("n", 81) }] }),
      orgsMessage({ threads: [{ threadId: repeat("t", 513), orgId: "acme", projectName: "p" }] }),
      orgsMessage({ threads: [{ threadId: "t", orgId: "acme", projectName: repeat("p", 81) }] }),
      orgsMessage({ sessions: [session({ id: repeat("s", 129) })] }),
      orgsMessage({ sessions: [session({ title: repeat("x", 121) })] }),
      orgsMessage({ sessions: [session({ person: { name: repeat("m", 61), initials: "M" } })] }),
      orgsMessage({ sessions: [session({ person: { name: "Mina", initials: "ABCD" } })] }),
      orgsMessage({ sessions: [session({ agent: { name: repeat("g", 61) } })] }),
    ];
    for (const data of over) expect(readNablaOrgsPayload(data)).toBeNull();
    // Limits count characters, not UTF-16 units: three Hangul syllables are three initials.
    expect(
      readNablaOrgsPayload(
        orgsMessage({ sessions: [session({ person: { name: "김민아", initials: "김민아" } })] }),
      ),
    ).not.toBeNull();
  });

  it("drops the whole message for a bad value, a duplicate or an unknown organization", () => {
    const bad = [
      orgsMessage({ organizations: [{ id: "", name: "A" }], threads: [], sessions: [] }),
      orgsMessage({ organizations: [{ id: "acme", name: " Acme" }] }),
      orgsMessage({ organizations: [{ id: "acme", name: "Acme\nEngineering" }] }),
      orgsMessage({ organizations: [{ id: 7, name: "Seven" }], threads: [], sessions: [] }),
      orgsMessage({
        organizations: [
          { id: "acme", name: "Acme" },
          { id: "acme", name: "Acme again" },
        ],
      }),
      orgsMessage({ threads: [{ threadId: "t", orgId: "gamma", projectName: "p" }] }),
      orgsMessage({
        threads: [
          { threadId: "t", orgId: "acme", projectName: "p" },
          { threadId: "t", orgId: "beta", projectName: "q" },
        ],
      }),
      orgsMessage({ sessions: [session({ orgId: "gamma" })] }),
      orgsMessage({ sessions: [session(), session()] }),
      orgsMessage({ sessions: [session({ state: "stopped" })] }),
      orgsMessage({ sessions: [session({ id: "../admin" })] }),
      orgsMessage({ sessions: [session({ id: "a b" })] }),
      orgsMessage({ sessions: [session({ title: "" })] }),
      orgsMessage({ sessions: [session({ updatedAt: "yesterday" })] }),
      orgsMessage({ sessions: [session({ updatedAt: "2026-13-45T99:99:00Z" })] }),
      orgsMessage({ sessions: [session({ updatedAt: 1_700_000_000_000 })] }),
      orgsMessage({ sessions: [session({ person: "Mina" })] }),
      orgsMessage({ sessions: [session({ agent: null })] }),
      // Bidirectional overrides, isolates and marks could make a teammate's title read otherwise.
      orgsMessage({ sessions: [session({ title: "Fix \u202egnp.exe" })] }),
      orgsMessage({ sessions: [session({ title: "Fix \u2067the\u2069 bug" })] }),
      orgsMessage({ sessions: [session({ person: { name: "Mina\u200f", initials: "MK" } })] }),
      orgsMessage({ threads: [{ threadId: "t", orgId: "acme", projectName: "p\u061c" }] }),
      // The line and paragraph separators break a line like a newline does.
      orgsMessage({ sessions: [session({ title: "Fix the\u2028login" })] }),
      orgsMessage({ organizations: [{ id: "acme", name: "Acme\u2029Engineering" }] }),
      // Inside the string, so the class refuses them and not the check for spaces at the ends.
      orgsMessage({ threads: [{ threadId: "t\u2028x", orgId: "acme", projectName: "p" }] }),
      orgsMessage({ threads: [{ threadId: "t", orgId: "acme", projectName: "p\u2029q" }] }),
    ];
    for (const data of bad) expect(readNablaOrgsPayload(data)).toBeNull();
    // Other format characters stay allowed (an emoji's joiner in a name).
    expect(
      readNablaOrgsPayload(
        orgsMessage({
          organizations: [{ id: "acme", name: "Acme \ud83d\udc69\u200d\ud83d\udcbb" }],
        }),
      ),
    ).not.toBeNull();
    // Zero-width and other invisible format characters are accepted on purpose (interface 6): the
    // message is dropped whole, so a pasted zero-width space must not hide every organization.
    // Each one the contract names, the ends of its ranges included.
    const accepted = [
      0xad, 0x180e, 0x200b, 0x200c, 0x200d, 0x2060, 0x2064, 0x206a, 0x206f, 0xfeff, 0xfff9, 0xfffb,
      0x1d173, 0x1d17a, 0xe0001, 0xe0020, 0xe007f,
    ];
    for (const codePoint of accepted) {
      const title = `Fix the${String.fromCodePoint(codePoint)}login`;
      expect(readNablaOrgsPayload(orgsMessage({ sessions: [session({ title })] }))).not.toBeNull();
    }
  });

  it("checks a team session route's id as the reader does", () => {
    expect(isNablaTeamSessionId("sess-1")).toBe(true);
    expect(isNablaTeamSessionId("a:b.c_d-e")).toBe(true);
    expect(isNablaTeamSessionId("a/b")).toBe(false);
    expect(isNablaTeamSessionId("")).toBe(false);
    expect(isNablaTeamSessionId(repeat("s", 129))).toBe(false);
  });
});

const thread = (id: string, extra: Record<string, unknown> = {}) => ({ id, ...extra });

function partition() {
  return {
    pinnedThreads: [thread("p-personal"), thread("p-acme")],
    activeThreads: [thread("a-personal"), thread("a-acme"), thread("a-beta")],
    workingThreads: [thread("w-acme")],
    snoozedThreads: [thread("z-personal"), thread("z-acme")],
    settledThreads: [thread("s-acme"), thread("s-personal"), thread("s-beta")],
    snoozeNow: "2026-11-20T10:00:00Z",
  };
}

function view(scope: string | null) {
  const orgs = readNablaOrgsPayload(
    orgsMessage({
      threads: [
        { threadId: "p-acme", orgId: "acme", projectName: "web-app" },
        { threadId: "a-acme", orgId: "acme", projectName: "web-app" },
        { threadId: "w-acme", orgId: "acme", projectName: "api" },
        { threadId: "z-acme", orgId: "acme", projectName: "api" },
        { threadId: "a-beta", orgId: "beta", projectName: "lab" },
        { threadId: "s-acme", orgId: "acme", projectName: "web-app" },
        { threadId: "s-beta", orgId: "beta", projectName: "lab" },
      ],
      sessions: [
        session({ id: "done-new", state: "done", updatedAt: "2026-11-20T09:00:00Z" }),
        session({ id: "idle", state: "idle" }),
        session({ id: "run-old", state: "running", updatedAt: "2026-11-19T09:00:00Z" }),
        session({ id: "run-new", state: "running", updatedAt: "2026-11-20T09:00:00Z" }),
        session({ id: "beta-wait", orgId: "beta", state: "waiting" }),
      ],
    }),
  )!;
  return { orgs, scope, open: false };
}

const ids = (list: ReadonlyArray<{ id: string }>) => list.map((item) => item.id);

describe("the sidebar's organization split", () => {
  it("lists a remote thread only in its organization and puts settled rows away", () => {
    const orgId = "own:desk/acme";
    const environmentId = "desk";
    const remote = (id: string) => ({ id, environmentId });
    const orgs = {
      ...view(null).orgs,
      away: [
        {
          orgId,
          computer: "Desk",
          environmentId,
          problem: "",
          threads: ["live", "busy", "done", "older"].map((threadId) => ({
            threadId,
            projectName: "Web",
            title: threadId,
          })),
        },
      ],
    };
    const local = { id: "live", environmentId: "here" };
    const split = splitNablaOrgThreads(
      {
        pinnedThreads: [],
        activeThreads: [local, remote("live"), remote("a-acme")],
        workingThreads: [remote("busy")],
        snoozedThreads: [],
        settledThreads: [remote("done")],
      },
      { orgs, scope: orgId, open: true },
    );
    expect(split.activeThreads).toEqual([local, remote("a-acme")]);
    expect(split.settledThreads).toEqual([]);
    const region = split.nablaOrg!;
    expect(ids(region.hiddenThreads)).toEqual(["live", "busy", "done"]);
    expect(ids(region.workingThreads)).toEqual(["busy"]);
    expect(ids(region.settledThreads)).toEqual(["done"]);
    expect(region.entryFor(remote("done"))?.orgId).toBe(orgId);
    expect(region.view.orgs.away![0]!.threads.map((t) => t.threadId)).toEqual(["live", "older"]);
    expect(region.regionThreads).toEqual([]);
    expect(orgs.away[0]!.threads).toHaveLength(4);
  });

  it("keeps another computer's rows in the sidebar's order and says once why it is quiet", () => {
    const away = (org: string, problem: string, threadIds: ReadonlyArray<string>) => ({
      orgId: `own:${org}`,
      computer: "Desk",
      environmentId: "desk",
      problem,
      threads: threadIds.map((threadId) => ({ threadId, projectName: "Web", title: threadId })),
    });
    const remote = (id: string) => ({ id, environmentId: "desk" });
    const homes = (
      rows: ReadonlyArray<ReturnType<typeof away>>,
      connected: ReadonlyArray<string>,
      settled: ReadonlyArray<string> = [],
    ) => {
      const { nablaOrg } = splitNablaOrgThreads(
        {
          pinnedThreads: [remote("pinned")],
          activeThreads: [remote("first"), remote("second")],
          workingThreads: [],
          snoozedThreads: [],
          settledThreads: settled.map(remote),
        },
        { orgs: { ...view(null).orgs, away: rows }, scope: null, open: true },
      );
      return nablaAwayHomes(nablaOrg!, connected).map(({ home, rows: shown, problem }) => [
        home.orgId,
        shown.map(({ named, thread }) => `${named.threadId}${thread ? "" : " (not loaded)"}`),
        problem,
      ]);
    };
    // The host names the newest first; "older" is one this client has not loaded.
    const named = ["older", "second", "first", "pinned"];
    const rows = ["pinned", "first", "second", "older (not loaded)"];
    expect(homes([away("desk/acme", "", named)], ["desk"])).toEqual([
      ["own:desk/acme", rows, null],
    ]);
    // Nabla could not ask it, while Chat still talks to it: nothing moves and nothing is said.
    const quiet = [away("desk/acme", "unreachable", named), away("desk/beta", "unreachable", [])];
    expect(homes(quiet, ["desk"])).toEqual([["own:desk/acme", rows, null]]);
    expect(homes(quiet, [])).toEqual([["own:desk/acme", rows, "unreachable"]]);
    // The same while all it has is put away, but not where none of it is known.
    const settled = [away("desk/acme", "offline", ["done"])];
    expect(homes(settled, ["desk"], ["done"])).toEqual([]);
    expect(homes([away("desk/acme", "offline", [])], ["desk"])).toEqual([
      ["own:desk/acme", [], "offline"],
    ]);
    // What the person must do stands, whoever still answers.
    expect(homes([away("desk/acme", "connect", ["first"])], ["desk"])).toEqual([
      ["own:desk/acme", ["first"], "connect"],
    ]);
  });

  it("finds the organization of a thread on its own computer only", () => {
    const orgs = {
      ...view(null).orgs,
      threads: [{ threadId: "same", orgId: "acme", projectName: "api" }],
      away: [
        {
          orgId: "own:desk/acme",
          computer: "Desk",
          environmentId: "desk",
          problem: "",
          threads: [{ threadId: "same", projectName: "Web", title: "Same" }],
        },
      ],
    };
    const { entryFor } = nablaOrgEntries(orgs, "here");
    expect(entryFor({ id: "same", environmentId: "here" })?.projectName).toBe("api");
    expect(entryFor({ id: "same", environmentId: "desk" })?.projectName).toBe("Web");
    expect(entryFor({ id: "same", environmentId: "elsewhere" })).toBeUndefined();
  });

  it("leaves the partition itself untouched without an organization view", () => {
    const input = partition();
    expect(splitNablaOrgThreads(input, null)).toBe(input);
  });

  it("moves my organization threads out of every personal section, in section order", () => {
    const split = splitNablaOrgThreads(partition(), view(null));
    expect(ids(split.pinnedThreads)).toEqual(["p-personal"]);
    expect(ids(split.activeThreads)).toEqual(["a-personal"]);
    expect(ids(split.workingThreads)).toEqual([]);
    expect(ids(split.snoozedThreads)).toEqual(["z-personal"]);
    expect(ids(split.settledThreads)).toEqual(["s-personal"]);
    expect(ids(split.nablaOrg!.regionThreads)).toEqual(["p-acme", "a-acme", "a-beta"]);
    expect(ids(split.nablaOrg!.workingThreads)).toEqual(["w-acme"]);
    // Each shelf keeps its own order.
    expect(ids(split.nablaOrg!.snoozedThreads)).toEqual(["z-acme"]);
    expect(ids(split.nablaOrg!.settledThreads)).toEqual(["s-acme", "s-beta"]);
    expect(split.snoozeNow).toBe("2026-11-20T10:00:00Z");
  });

  it("shows only the chosen organization and keeps the others for the search alone", () => {
    const split = splitNablaOrgThreads(partition(), view("acme"));
    expect(ids(split.nablaOrg!.regionThreads)).toEqual(["p-acme", "a-acme"]);
    expect(ids(split.nablaOrg!.workingThreads)).toEqual(["w-acme"]);
    expect(splitNablaOrgThreads(partition(), view("beta")).nablaOrg!.workingThreads).toEqual([]);
    expect(ids(split.nablaOrg!.snoozedThreads)).toEqual(["z-acme"]);
    expect(ids(split.nablaOrg!.settledThreads)).toEqual(["s-acme"]);
    expect(ids(split.settledThreads)).toEqual(["s-personal"]);
    expect(ids(split.nablaOrg!.hiddenThreads).toSorted()).toEqual(
      ["a-acme", "a-beta", "p-acme", "s-acme", "s-beta", "w-acme", "z-acme"].toSorted(),
    );
  });

  it("knows when the organizations on screen have a thread this client does not hold", () => {
    const held = [
      ...partition().pinnedThreads,
      thread("a-acme"),
      thread("w-acme"),
      thread("z-acme"),
    ];
    // Beta's two are missing, and Acme's settled one.
    expect(nablaOrgHoldsOlder(view(null), held)).toBe(true);
    expect(nablaOrgHoldsOlder(view("beta"), held)).toBe(true);
    expect(nablaOrgHoldsOlder(view("acme"), held)).toBe(true);
    expect(nablaOrgHoldsOlder(view("acme"), [...held, thread("s-acme")])).toBe(false);
  });

  it("scopes to the stored organization while it is listed, and to the only one there is", () => {
    const { orgs } = view(null);
    expect(resolveNablaOrgScope(orgs, null)).toBeNull();
    expect(resolveNablaOrgScope(orgs, "beta")).toBe("beta");
    expect(resolveNablaOrgScope(orgs, "gone")).toBeNull();
    const one = { ...orgs, organizations: [orgs.organizations[0]!] };
    expect(resolveNablaOrgScope(one, null)).toBe("acme");
    expect(nablaOrgScopeLabel(orgs, null)).toBe("All organizations");
    expect(nablaOrgScopeLabel(orgs, "beta")).toBe("Beta Labs");
  });

  it("orders teammates' sessions running first, newest first, and counts the running ones", () => {
    expect(ids(scopedNablaTeamSessions(view(null)))).toEqual([
      "run-new",
      "run-old",
      "beta-wait",
      "idle",
      "done-new",
    ]);
    expect(ids(scopedNablaTeamSessions(view("beta")))).toEqual(["beta-wait"]);
    expect(nablaOrgRunningCount(view(null), 1)).toBe(3);
    expect(nablaOrgRunningCount(view("beta"), 0)).toBe(0);
  });

  it("counts my threads that wait on me over every organization, whatever is in scope", () => {
    // The snoozed and settled rows are counted on their shelves. a-personal is not an organization's.
    const waiting = new Set(["p-acme", "a-acme", "z-acme", "a-beta", "s-acme", "a-personal"]);
    const waitsOnMe = (candidate: { id: string }) => waiting.has(candidate.id);
    const count = (scope: string | null) =>
      nablaOrgNeedYou(splitNablaOrgThreads(partition(), view(scope)).nablaOrg!, waitsOnMe);
    for (const scope of [null, "acme", "beta"]) {
      expect(count(scope).total).toBe(3);
      expect(Object.fromEntries(count(scope).byOrg)).toEqual({ acme: 2, beta: 1 });
    }
    // With one organization picked, what waits in the others is counted apart for the selector.
    expect(count(null).elsewhere).toBe(0);
    expect(count("acme").elsewhere).toBe(1);
    expect(count("beta").elsewhere).toBe(2);
    expect(ids(splitNablaOrgThreads(partition(), view("beta")).nablaOrg!.openThreads)).toEqual([
      "p-acme",
      "a-acme",
      "a-beta",
    ]);
  });
});
