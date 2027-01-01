import appCss from "../index.css?inline";
import type { EnvironmentServerConfig } from "@nabla-engine/client-runtime/connection";
import {
  DEFAULT_CLIENT_SETTINGS,
  EnvironmentId,
  ProjectId,
  RunId,
  ProviderInstanceId,
  ThreadId,
} from "@nabla-engine/contracts";
import { AsyncResult } from "effect/reactivity";
import type { CSSProperties } from "react";
import { describe, expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { makeTestNablaHost } from "../../test/nablaHost";
import { act, render } from "../../test/render";
import Sidebar from "../components/Sidebar";
import { Sidebar as SidebarShell, SidebarProvider } from "../components/ui/sidebar";
import { useHandleNewThread } from "../hooks/useHandleNewThread";
import { __setClientSettingsForTests, getClientSettings } from "../hooks/useSettings";
import { useThreadRouteTarget } from "../hooks/useThreadRouteTarget";
import { useProjects, useQuietThreadShells, useServerConfigs } from "../state/entities";
import { useConnectedEnvironmentIds, usePrimaryEnvironmentId } from "../state/environments";
import { useEnvironmentScope } from "../state/session";
import { makeThreadFixture } from "../test-fixtures";
import { AppAtomRegistryProvider } from "../rpc/atomRegistry";
import type { Project } from "../types";
import {
  NABLA_ORG_REGION_OPEN_KEY,
  NABLA_ORG_SCOPE_KEY,
  NablaThreadOrgBadge,
} from "./NablaOrgRegion";
import { NABLA_SETTLED_ROWS } from "./nablaSettledTail";
import { setNablaEmbedded } from "./nablaEmbedded";
import { readNablaOrgsPayload, setNablaOrgs, type NablaOrgs } from "./nablaOrgs";
import { setNablaViews } from "./nablaViews";
import { setNablaHost, type NablaHost } from "./native/host";

vi.mock("../state/session", { spy: true });
vi.mock("../state/environments", { spy: true });
vi.mock("../hooks/useNowSecond", () => ({
  useNowSecond: () => Date.parse("2026-01-01T00:03:05Z"),
}));
const actions = vi.hoisted(() => ({
  settleThread: vi.fn(),
  unsettleThread: vi.fn(),
  unsnoozeThread: vi.fn(),
}));
vi.mock("../hooks/useThreadActions", async (load) => {
  const original = await load<typeof import("../hooks/useThreadActions")>();
  return { ...original, useThreadActions: () => ({ ...original.useThreadActions(), ...actions }) };
});
vi.mock("../state/entities", { spy: true });
vi.mock("../hooks/useHandleNewThread", { spy: true });
vi.mock("../hooks/useThreadRouteTarget", { spy: true });
vi.mock("../components/sidebar/SidebarChrome", () => ({
  SidebarChromeHeader: () => null,
  SidebarChromeFooter: () => null,
}));

const ENVIRONMENT = EnvironmentId.make("local");
const PROJECT: Project = {
  id: ProjectId.make("web-app"),
  environmentId: ENVIRONMENT,
  title: "web-app",
  workspaceRoot: "/projects/web-app",
  repositoryIdentity: null,
  defaultModelSelection: null,
  createdAt: "2026-01-01T00:00:00.000Z",
  updatedAt: "2026-01-01T00:00:00.000Z",
  scripts: [],
};

interface FixtureOptions {
  personal?: number;
  busy?: boolean;
  snoozed?: boolean;
  readOnly?: boolean;
  /** My Acme thread "Ship the billing page" waits on an approval. */
  pendingApproval?: boolean;
  /** Personal settled threads beyond the one, all settled before it. */
  personalSettled?: number;
  /** My Acme settled threads beyond the one, likewise. */
  orgSettled?: number;
  /** My Beta thread "Tune the lab scheduler" waits on an answer. */
  betaWaits?: boolean;
  /** The settled personal thread waits on an approval, the settled Acme one on an answer. */
  settledWaits?: boolean;
}

function threadsFixture(options: FixtureOptions) {
  const make = (
    id: string,
    title: string,
    settledAt: string | null = null,
    extra: Partial<ReturnType<typeof makeThreadFixture>> = {},
  ) =>
    makeThreadFixture({
      environmentId: ENVIRONMENT,
      projectId: PROJECT.id,
      id: ThreadId.make(id),
      title,
      ...(settledAt !== null ? { settledOverride: "settled" as const, settledAt } : {}),
      ...extra,
    });
  const settled = "2026-01-01T00:00:00.000Z";
  return [
    ...Array.from({ length: options.personal ?? 4 }, (_, index) =>
      make(`personal-${index}`, `Personal ${index}`),
    ),
    make(
      "org-acme-1",
      "Ship the billing page",
      null,
      options.snoozed
        ? { snoozedAt: settled, snoozedUntil: "2099-01-01T09:00:00Z" }
        : options.pendingApproval
          ? { hasPendingApprovals: true }
          : {},
    ),
    make(
      "org-acme-2",
      "Review the API limits",
      null,
      options.busy
        ? {
            runtime: {
              status: "running",
              activeRunId: null,
              lastError: null,
              lastErrorClass: null,
              providerInstanceId: ProviderInstanceId.make("codex"),
              providerName: null,
              updatedAt: settled,
              activityStartedAt: settled,
            },
          }
        : {},
    ),
    make(
      "org-beta-1",
      "Tune the lab scheduler",
      null,
      options.betaWaits ? { hasPendingUserInput: true } : {},
    ),
    make(
      "personal-settled",
      "Old personal work",
      settled,
      options.settledWaits ? { hasPendingApprovals: true } : {},
    ),
    make(
      "org-acme-settled",
      "Old Acme work",
      settled,
      options.settledWaits ? { hasPendingUserInput: true } : {},
    ),
    ...Array.from({ length: options.personalSettled ?? 0 }, (_, index) =>
      make(
        `personal-older-${String(index).padStart(2, "0")}`,
        `Older personal ${index}`,
        `2025-12-${String(1 + (index % 28)).padStart(2, "0")}T00:00:00.000Z`,
      ),
    ),
    ...Array.from({ length: options.orgSettled ?? 0 }, (_, index) =>
      make(`org-acme-older-${index}`, `Older Acme ${index}`, "2025-12-01T00:00:00.000Z"),
    ),
  ];
}

function orgsFixture(
  options: {
    organizations?: number;
    sessions?: number;
    initials?: string;
    orgSettled?: number;
  } = {},
): NablaOrgs {
  const all = [
    { id: "acme", name: "Acme Engineering" },
    { id: "beta", name: "Beta Labs" },
    { id: "gamma", name: "Gamma Studio" },
  ];
  const organizations = all.slice(0, options.organizations ?? 2);
  const has = (id: string) => organizations.some((organization) => organization.id === id);
  const sessions = Array.from({ length: options.sessions ?? 2 }, (_, index) => ({
    id: `sess-${index}`,
    orgId: "acme",
    projectName: "web-app",
    title: `Teammate task ${index}`,
    person: {
      name: index % 2 === 0 ? "Mina Kim" : "Jun Park",
      initials: options.initials ?? (index % 2 === 0 ? "MK" : "JP"),
    },
    agent: { name: index % 2 === 0 ? "Claude Code" : "Codex" },
    state: index === 0 ? "running" : index === 1 ? "waiting" : index === 3 ? "done" : "idle",
    updatedAt: `2026-11-20T09:${String(index % 60).padStart(2, "0")}:00Z`,
  }));
  const orgs = readNablaOrgsPayload({
    type: "nabla:orgs",
    version: 1,
    organizations,
    threads: [
      { threadId: "org-acme-1", orgId: "acme", projectName: "web-app" },
      { threadId: "org-acme-2", orgId: "acme", projectName: "api" },
      { threadId: "org-acme-settled", orgId: "acme", projectName: "web-app" },
      ...Array.from({ length: options.orgSettled ?? 0 }, (_, index) => ({
        threadId: `org-acme-older-${index}`,
        orgId: "acme",
        projectName: "web-app",
      })),
      ...(has("beta") ? [{ threadId: "org-beta-1", orgId: "beta", projectName: "lab" }] : []),
    ],
    sessions,
  });
  if (orgs === null) throw new Error("the fixture must read");
  return orgs;
}

const EMPTY_ORGS: NablaOrgs = { organizations: [], threads: [], sessions: [] };

async function renderSidebar(
  options: FixtureOptions & {
    height?: number;
    rowMenu?: boolean;
    activeThread?: string;
    host?: NablaHost;
  } = {},
) {
  const stack = new AsyncDisposableStack();
  const style = document.createElement("style");
  style.textContent = appCss;
  document.head.append(style);
  stack.defer(() => style.remove());
  const previousSettings = getClientSettings();
  stack.defer(() => __setClientSettingsForTests(previousSettings));
  __setClientSettingsForTests(DEFAULT_CLIENT_SETTINGS);
  for (const key of [
    NABLA_ORG_REGION_OPEN_KEY,
    NABLA_ORG_SCOPE_KEY,
    "nabla-engine:sidebar:settled-expanded",
    "nabla-engine:sidebar:snoozed-expanded",
    "nabla:sidebar:working-open",
  ]) {
    localStorage.removeItem(key);
    stack.defer(() => localStorage.removeItem(key));
  }
  setNablaOrgs(null);
  setNablaViews(null);
  setNablaHost(options.host ?? null);
  setNablaEmbedded(true);
  stack.defer(() => {
    setNablaOrgs(null);
    setNablaViews(null);
    setNablaHost(null);
    setNablaEmbedded(false);
  });
  if (options.readOnly !== undefined) {
    for (const action of Object.values(actions)) {
      action.mockClear().mockResolvedValue(AsyncResult.success(undefined));
    }
    vi.mocked(useEnvironmentScope).mockImplementation(
      (id) => id === ENVIRONMENT && !options.readOnly,
    );
    stack.defer(() => {
      vi.mocked(useEnvironmentScope).mockReset();
    });
  }
  vi.mocked(useProjects).mockReturnValue([PROJECT]);
  vi.mocked(useQuietThreadShells).mockReturnValue(threadsFixture(options));
  vi.mocked(useThreadRouteTarget).mockReturnValue(
    options.activeThread === undefined
      ? null
      : {
          kind: "server",
          threadRef: { environmentId: ENVIRONMENT, threadId: ThreadId.make(options.activeThread) },
        },
  );
  vi.mocked(useHandleNewThread).mockReturnValue({
    activeDraftThread: null,
    activeThread: null,
    defaultProjectRef: { environmentId: ENVIRONMENT, projectId: PROJECT.id },
    defaultProjectFallbackReady: true,
    handleNewThread: vi.fn().mockResolvedValue(null),
    routeDraftId: null,
    routeThreadRef: null,
  });
  vi.mocked(useServerConfigs).mockReturnValue(
    new Map([
      [
        ENVIRONMENT,
        {
          scratchWorkspaceRoot: null,
          shellThreadFamilies: false,
          // Only where a test opens the row menu, which reads it: the base markup stays as it was.
          ...(options.rowMenu ? { environment: { capabilities: {} } } : {}),
        } as unknown as EnvironmentServerConfig,
      ],
    ]),
  );
  await page.viewport(1280, options.height ?? 900);
  const screen = stack.use(await render(<SidebarUnderTest />));
  // The engine tracks a working row briefly across remounts. Release fixture ids before reuse.
  stack.defer(async () => {
    vi.mocked(useQuietThreadShells).mockReturnValue([]);
    await act(() => setNablaOrgs({ ...EMPTY_ORGS }));
  });
  return { stack, screen };
}

function SidebarUnderTest() {
  return (
    <AppAtomRegistryProvider>
      <SidebarProvider style={{ "--sidebar-width": "300px" } as CSSProperties}>
        <SidebarShell side="left" collapsible="offcanvas">
          <Sidebar routeReveal={{ observedKey: null, pendingKey: null }} />
        </SidebarShell>
      </SidebarProvider>
    </AppAtomRegistryProvider>
  );
}

/** Markup without what the browser leaves on elements at run time (see the first test). */
function withoutRuntimeState(html: string): string {
  return html
    .replaceAll(' style=""', "")
    .replaceAll(/ data-(?:has-overflow-[xy]|overflow-[xy]-(?:start|end))=""/g, "")
    .replaceAll(/ --scroll-area-overflow-[xy]-(?:start|end): \d+(?:\.\d+)?px;/g, "")
    .replaceAll(/_r_[0-9a-z]+_/g, "_r_id_");
}

const rect = (element: Element) => element.getBoundingClientRect();
const tooltipText = () =>
  document.querySelector('[data-slot="tooltip-popup"]')?.textContent ?? null;
const region = () => document.querySelector<HTMLElement>("[data-nabla-org-region]");
const personalViewport = () =>
  document.querySelector<HTMLElement>('[data-slot="scroll-area-viewport"]')!;
const personalTitles = () =>
  [...personalViewport().querySelectorAll("[data-thread-item]")].map(
    (row) => row.textContent ?? "",
  );

/** The quiet rows of what is put away, in the personal list or in the region. */
const quietTitles = (place: Element) =>
  [...place.querySelectorAll("[data-nabla-quiet-row] [data-nabla-quiet-title]")].map(
    (title) => title.textContent ?? "",
  );

/** The heading that folds what is settled, in the personal list or in the region. */
const settledHeading = (place: Element) =>
  place.querySelector<HTMLElement>(
    '[data-testid="sidebar-settled-shelf-toggle"], [data-nabla-shelf="settled"]',
  )!;

async function openSettled() {
  const toggle = settledHeading(personalViewport());
  expect(toggle.getAttribute("aria-expanded")).toBe("false");
  toggle.focus();
  await userEvent.keyboard("{Enter}");
}

/** Opens the organization menu by keyboard. */
async function openMenu(trigger: string | ReturnType<typeof page.getByRole>) {
  const button =
    typeof trigger === "string" ? page.getByRole("button", { name: trigger }) : trigger;
  await expect.element(button).toBeVisible();
  button.element().focus();
  await userEvent.keyboard("{Enter}");
  await expect.element(page.getByRole("menu")).toBeVisible();
}

describe("the organization region of the engine sidebar", () => {
  it("draws nothing without organizations, so the sidebar stays byte for byte as it was", async () => {
    const { stack, screen } = await renderSidebar();
    await using _ = stack;
    settledHeading(personalViewport()).focus();
    await userEvent.keyboard("{Enter}");
    await expect.element(screen.getByText("Old Acme work")).toBeVisible();
    const before = screen.container.innerHTML;
    expect(region()).toBeNull();
    // Nothing moves out of the personal list: each thread is a row there once.
    const titles = threadsFixture({}).map((thread) => thread.title);
    expect(personalTitles()).toHaveLength(titles.length);
    for (const title of titles) {
      expect(
        personalTitles().filter((row) => row.includes(title)),
        title,
      ).toHaveLength(1);
    }

    // A message with no organization is valid and draws nothing either.
    await act(() => setNablaOrgs(EMPTY_ORGS));
    expect(screen.container.innerHTML).toBe(before);

    await act(() => setNablaOrgs(orgsFixture()));
    await vi.waitFor(() => expect(region()).not.toBeNull());
    expect(screen.container.innerHTML).not.toBe(before);

    // An empty list again (organizations left on Nabla's side): the sidebar of before. Rows that
    // came back are new elements, so what the run left on the old ones differs: React's ids, the
    // list motion's emptied inline style and the scroll area's measured overflow (refreshed on its
    // next scroll). Without those the markup is the same, byte for byte.
    await act(() => setNablaOrgs(EMPTY_ORGS));
    await vi.waitFor(() => expect(region()).toBeNull());
    await vi.waitFor(() =>
      expect(withoutRuntimeState(screen.container.innerHTML)).toBe(withoutRuntimeState(before)),
    );

    // Outside Nabla's Chat tab a message cannot come; even state left behind draws nothing.
    await act(() => setNablaEmbedded(false));
    const outside = screen.container.innerHTML;
    await act(() => setNablaOrgs(orgsFixture()));
    expect(region()).toBeNull();
    expect(screen.container.innerHTML).toBe(outside);
  });

  it("moves a conversation once as work starts, needs input and finishes, keeping a pinned one in place", async () => {
    const { stack, screen } = await renderSidebar({ personal: 2 });
    await using _ = stack;
    const orgs = orgsFixture({ sessions: 1 });
    localStorage.setItem(NABLA_ORG_REGION_OPEN_KEY, "true");
    const update = async (state: "running" | "answer" | "approval" | "finished") => {
      const threads = threadsFixture({ personal: 2, busy: true });
      const busy = threads.find((row) => row.id === "org-acme-2")!;
      vi.mocked(useQuietThreadShells).mockReturnValue(
        threads.map((row) => {
          if (row.id === "personal-1")
            return { ...row, runtime: busy.runtime, pinnedAt: row.createdAt };
          if (row.id !== "personal-0" && row.id !== busy.id) return row;
          return {
            ...row,
            runtime: state === "finished" ? null : busy.runtime,
            hasPendingApprovals: state === "approval",
            hasPendingUserInput: state === "answer",
            ...(state === "finished"
              ? {
                  latestRun: {
                    runId: RunId.make("completed"),
                    requestedAt: row.createdAt,
                    startedAt: row.createdAt,
                    assistantMessageId: null,
                    status: "completed" as const,
                    completedAt: row.createdAt,
                  },
                }
              : {}),
          };
        }),
      );
      await act(() => setNablaOrgs({ ...orgs }));
    };
    const list = personalViewport();
    const heading = screen.getByTestId("sidebar-working-shelf-toggle");
    const once = (title: string) => {
      const rows = [...list.querySelectorAll("[data-thread-item], [data-nabla-org-row]")].filter(
        (row) => !row.closest("[inert]") && row.textContent?.includes(title),
      );
      expect(rows, title).toHaveLength(1);
      return rows[0]!;
    };
    await update("running");
    await expect.element(heading).toHaveAttribute("aria-expanded", "true");
    expect(heading.element().textContent).toBe("Working2");
    expect(page.getByTestId("nabla-org-running").element().textContent).toBe("1");
    const bar = screen.getByTestId("nabla-org-bar").element();
    const inOrder = (a: Element, b: Element) =>
      expect(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    inOrder(once("Personal 1"), bar);
    inOrder(bar, heading.element());
    inOrder(heading.element(), once("Personal 0"));
    inOrder(once("Personal 0"), once("Review the API limits"));
    inOrder(once("Review the API limits"), settledHeading(list));
    expect(list.querySelectorAll('[data-nabla-org-shelf="working"] [role=separator]')).toHaveLength(
      1,
    );
    heading.element().focus();
    await userEvent.keyboard("{Enter}");
    await expect.element(heading).toHaveAttribute("aria-expanded", "false");
    expect(localStorage.getItem("nabla:sidebar:working-open")).toBe("false");
    expect(localStorage.getItem("nabla-engine:sidebar:working-expanded")).toBeNull();
    expect(list.querySelector("[data-nabla-org-shelf]")).toBeNull();
    await userEvent.keyboard("{Enter}");
    for (const state of ["approval", "answer", "finished"] as const) {
      await update("running");
      await expect.element(heading).toHaveAttribute("aria-expanded", "true");
      await update(state);
      await expect.element(heading).not.toBeInTheDocument();
      inOrder(once("Personal 0"), bar);
      expect(region()!.contains(once("Review the API limits"))).toBe(true);
      if (state !== "finished") {
        expect(once("Personal 0").textContent).toContain("Needs you");
        expect(once("Review the API limits").textContent).toContain("Needs you");
      }
    }
  });

  it("uses one divider per shared shelf only while both halves show and scopes them even with the bar folded", async () => {
    const { stack, screen } = await renderSidebar({ personal: 2 });
    await using _ = stack;
    const rows = threadsFixture({ personal: 2, busy: true });
    const running = rows.find((row) => row.id === "org-acme-2")!.runtime;
    vi.mocked(useQuietThreadShells).mockReturnValue(
      rows.map((row) => {
        if (row.id === "personal-0") return { ...row, runtime: running };
        if (row.id !== "personal-1" && row.id !== "org-acme-1") return row;
        return {
          ...row,
          hasPendingUserInput: true,
          pendingUserInputAt: row.createdAt,
          snoozedAt: row.createdAt,
          snoozedUntil: "2099-01-01T09:00:00Z",
        };
      }),
    );
    await act(() => setNablaOrgs(orgsFixture({ sessions: 0 })));
    const list = personalViewport();
    const bar = screen.getByTestId("nabla-org-region-toggle");
    await expect.element(bar).toHaveAttribute("aria-expanded", "false");
    const snoozed = screen.getByTestId("sidebar-snoozed-shelf-toggle");
    expect(snoozed.element().textContent).toBe("Snoozed2 need you");
    snoozed.element().focus();
    await userEvent.keyboard("{Enter}");
    await openSettled();
    const headers = () =>
      [...list.querySelectorAll("[data-testid$='-shelf-toggle']")].map((row) => row.textContent);
    const dividers = () => [...list.querySelectorAll("[data-nabla-org-shelf] [role=separator]")];
    await vi.waitFor(() => expect(headers()).toEqual(["Working2", "Snoozed2", "Settled2"]));
    expect(dividers()).toHaveLength(3);
    expect(list.querySelectorAll("[data-nabla-org-shelf]")).toHaveLength(3);
    expect(screen.getByTestId("nabla-org-running").elements()).toHaveLength(0);
    await openMenu("Organization: All organizations");
    await userEvent.click(page.getByRole("menuitemradio", { name: "Beta Labs" }));
    await vi.waitFor(() => expect(headers()).toEqual(["Working1", "Snoozed1", "Settled1"]));
    await vi.waitFor(() => expect(dividers()).toHaveLength(0));
    await act(() => setNablaOrgs(EMPTY_ORGS));
    expect(region()).toBeNull();
    expect(dividers()).toHaveLength(0);
    expect(headers()).toEqual(["Working2", "Snoozed2", "Settled2"]);
  });

  it("moves my organization threads out of the personal list into the region, folded at first", async () => {
    const { stack, screen } = await renderSidebar();
    await using _ = stack;
    await act(() => setNablaOrgs(orgsFixture()));
    const bar = page.getByTestId("nabla-org-bar");
    await expect.element(bar).toBeVisible();
    // Folded by default, the bar follows the personal rows in the same viewport.
    expect(region()!.dataset.nablaOrgRegion).toBe("folded");
    const toggle = page.getByRole("button", { name: "Organization threads" });
    await expect.element(toggle).toHaveAttribute("aria-expanded", "false");
    expect(toggle.element().hasAttribute("aria-controls")).toBe(false);
    expect(region()!.querySelector("ul")).toBeNull();
    expect(personalViewport().contains(region())).toBe(true);
    const last = screen.container.querySelectorAll("[data-thread-item]");
    await vi.waitFor(() =>
      expect(rect(bar.element()).top).toBeGreaterThanOrEqual(rect(last[last.length - 1]!).bottom),
    );
    expect(rect(bar.element()).bottom).toBeLessThanOrEqual(
      rect(settledHeading(personalViewport())).top,
    );
    expect(personalTitles().some((title) => title.includes("Ship the billing page"))).toBe(false);
    expect(personalTitles().some((title) => title.includes("Personal 0"))).toBe(true);
    // One running teammate session; no thread of mine is working.
    await expect.element(page.getByRole("img", { name: "1 running" })).toBeVisible();

    // The whole bar is the button.
    await userEvent.click(bar, { position: { x: 200, y: 4 } });
    await expect.element(toggle).toHaveAttribute("aria-expanded", "true");
    expect(localStorage.getItem(NABLA_ORG_REGION_OPEN_KEY)).toBe("true");
    const list = page.getByRole("list", { name: "Organization threads: All organizations" });
    await expect.element(list).toBeVisible();
    await expect
      .element(
        list.getByRole("button", { name: "Ship the billing page, Acme Engineering · web-app" }),
      )
      .toBeVisible();
    await expect
      .element(list.getByRole("button", { name: "Tune the lab scheduler, Beta Labs · lab" }))
      .toBeVisible();
    // A teammate's session: initials, name and agent.
    const teammate = list.getByRole("button", {
      name: "Teammate task 0, Mina Kim · Claude Code · Acme Engineering · web-app, Working",
    });
    await expect.element(teammate).toBeVisible();
    expect(teammate.element().textContent).toContain("MK");

    // Opening a teammate's session goes to the page that frames Nabla's view of it.
    await userEvent.click(teammate);
    await vi.waitFor(() =>
      expect(screen.router!.state.location.pathname).toBe("/nabla/team/sess-0"),
    );
  });

  it("shows one organization, or a menu of several plus All organizations, and remembers the pick", async () => {
    const { stack, screen } = await renderSidebar();
    await using _ = stack;
    await act(() => setNablaOrgs(orgsFixture({ organizations: 1 })));
    // One organization: its name, no menu.
    await expect
      .element(page.getByRole("button", { name: "Organization threads: Acme Engineering" }))
      .toBeVisible();
    await expect.element(page.getByTestId("nabla-org-menu-trigger")).not.toBeInTheDocument();

    await act(() => setNablaOrgs(orgsFixture({ organizations: 3 })));
    const trigger = page.getByRole("button", { name: "Organization: All organizations" });
    await expect.element(trigger).toBeVisible();
    // By keyboard: focus, open, move, choose.
    trigger.element().focus();
    await userEvent.keyboard("{Enter}");
    const menu = page.getByRole("menu");
    await expect.element(menu).toBeVisible();
    const items = menu.getByRole("menuitemradio");
    await expect.element(items.first()).toHaveAccessibleName("All organizations");
    expect(items.elements().map((item) => item.textContent)).toEqual([
      "All organizations",
      "Acme Engineering",
      "Beta Labs",
      "Gamma Studio",
    ]);
    await userEvent.click(menu.getByRole("menuitemradio", { name: "Beta Labs" }));
    await expect
      .element(page.getByRole("button", { name: "Organization: Beta Labs" }))
      .toBeVisible();
    expect(localStorage.getItem(NABLA_ORG_SCOPE_KEY)).toBe(JSON.stringify("beta"));
    // No running session in Beta Labs.
    await expect.element(page.getByTestId("nabla-org-running")).not.toBeInTheDocument();
    page.getByRole("button", { name: "Organization threads" }).element().focus();
    await userEvent.keyboard("{Enter}");
    const list = page.getByRole("list", { name: "Organization threads: Beta Labs" });
    expect(
      list
        .getByRole("button")
        .elements()
        .map((row) => row.getAttribute("aria-label")),
    ).toEqual(["Tune the lab scheduler, lab"]);
    // Acme's threads show nowhere while Beta Labs is chosen.
    expect(personalTitles().some((title) => title.includes("Ship the billing page"))).toBe(false);

    // The fold state and the pick survive a reload of the sidebar.
    await screen.unmount();
    const again = await render(<SidebarUnderTest />);
    await using _again = again;
    await expect
      .element(page.getByRole("button", { name: "Organization: Beta Labs" }))
      .toBeVisible();
    await expect
      .element(page.getByRole("button", { name: "Organization threads" }))
      .toHaveAttribute("aria-expanded", "true");
    // An organization that disappears falls back to all of them.
    const three = orgsFixture({ organizations: 3 });
    await act(() =>
      setNablaOrgs({
        ...three,
        organizations: three.organizations.filter((organization) => organization.id !== "beta"),
        threads: three.threads.filter((thread) => thread.orgId !== "beta"),
      }),
    );
    await expect
      .element(page.getByRole("button", { name: "Organization: All organizations" }))
      .toBeVisible();
  });

  it("moves focus through the bar and the rows by keyboard", async () => {
    const { stack } = await renderSidebar();
    await using _ = stack;
    await act(() => setNablaOrgs(orgsFixture()));
    const toggle = page.getByRole("button", { name: "Organization threads" });
    toggle.element().focus();
    await userEvent.keyboard("{Enter}");
    await expect.element(toggle).toHaveAttribute("aria-expanded", "true");
    expect(document.activeElement).toBe(toggle.element());
    // The bar's toggle and menu are buttons in tab order, then the rows.
    await userEvent.keyboard("{Tab}");
    expect(document.activeElement?.getAttribute("data-testid")).toBe("nabla-org-menu-trigger");
    // Then the counts: a keyboard reaches their words as a pointer does, not only their colour.
    await userEvent.keyboard("{Tab}");
    expect(document.activeElement?.getAttribute("data-testid")).toBe("nabla-org-running");
    await vi.waitFor(() => expect(tooltipText()).toBe("1 running"));
    const rows = [...region()!.querySelectorAll<HTMLElement>("[data-nabla-org-row]")];
    rows[0]!.focus();
    await userEvent.keyboard("{ArrowDown}");
    expect(document.activeElement).toBe(rows[1]);
    await userEvent.keyboard("{End}");
    expect(document.activeElement).toBe(rows.at(-1));
    await userEvent.keyboard("{Home}");
    expect(document.activeElement).toBe(rows[0]);
    await userEvent.keyboard("{ArrowUp}");
    expect(document.activeElement).toBe(rows[0]);
    // Space folds it again from the toggle.
    toggle.element().focus();
    await userEvent.keyboard(" ");
    await expect.element(toggle).toHaveAttribute("aria-expanded", "false");
    expect(region()!.querySelector("ul")).toBeNull();
    expect(document.activeElement).toBe(toggle.element());
  });

  describe("organization row actions", () => {
    async function mount(options: FixtureOptions = {}) {
      const result = await renderSidebar({ readOnly: false, ...options, rowMenu: true });
      localStorage.setItem(NABLA_ORG_REGION_OPEN_KEY, "true");
      await act(() => setNablaOrgs(orgsFixture()));
      await vi.waitFor(() => expect(region()?.dataset.nablaOrgRegion).toBe("open"));
      return result;
    }

    // The host sends a fresh shell snapshot after the command succeeds.
    async function updateShells(rows: ReturnType<typeof threadsFixture>) {
      vi.mocked(useQuietThreadShells).mockReturnValue(rows);
      await act(() => setNablaOrgs(orgsFixture()));
    }

    const billing = () => page.getByRole("button", { name: /^Ship the billing page,/ });
    const ref = { environmentId: ENVIRONMENT, threadId: ThreadId.make("org-acme-1") };

    it("settles on hover without opening the thread", async () => {
      const { stack, screen } = await mount();
      await using _ = stack;
      const path = screen.router!.state.location.pathname;
      const slot = billing().element().querySelector("[data-nabla-row-action-slot]");
      expect(slot).not.toBeNull();
      expect(getComputedStyle(slot!).opacity).toBe("0");
      await userEvent.hover(billing());
      expect(getComputedStyle(slot!).opacity).toBe("1");
      await userEvent.click(billing().getByRole("button", { name: "Settle thread" }));
      expect(actions.settleThread).toHaveBeenCalledExactlyOnceWith(ref);
      expect(screen.router!.state.location.pathname).toBe(path);
      await updateShells(
        threadsFixture({}).map((row) =>
          row.id === ref.threadId
            ? { ...row, settledOverride: "settled" as const, settledAt: row.updatedAt }
            : row,
        ),
      );
      await openSettled();
      await vi.waitFor(() =>
        expect(billing().element().closest('[data-nabla-org-shelf="settled"]')).not.toBeNull(),
      );
    });

    it.each(["{Enter}", " "])(
      "settles from keyboard focus with %s without opening",
      async (key) => {
        const { stack, screen } = await mount();
        await using _ = stack;
        const path = screen.router!.state.location.pathname;
        billing().element().focus();
        await userEvent.keyboard("{ArrowDown}{ArrowUp}");
        expect(document.activeElement).toBe(billing().element());
        const slot = billing().element().querySelector("[data-nabla-row-action-slot]");
        expect(slot).not.toBeNull();
        expect(getComputedStyle(slot!).opacity).toBe("1");
        await userEvent.keyboard("{Tab}");
        expect(document.activeElement?.getAttribute("aria-label")).toBe("Settle thread");
        await userEvent.keyboard(key);
        expect(actions.settleThread).toHaveBeenCalledExactlyOnceWith(ref);
        expect(screen.router!.state.location.pathname).toBe(path);
      },
    );

    it("un-settles from Settled", async () => {
      const { stack, screen } = await mount();
      await using _ = stack;
      const path = screen.router!.state.location.pathname;
      await openSettled();
      const row = page.getByRole("button", { name: /^Old Acme work,/ });
      await userEvent.hover(row);
      const undo = row.element().querySelector('button[aria-label="Un-settle thread"]');
      expect(undo).not.toBeNull();
      await userEvent.click(undo!);
      expect(actions.unsettleThread).toHaveBeenCalledExactlyOnceWith({
        ...ref,
        threadId: ThreadId.make("org-acme-settled"),
      });
      expect(screen.router!.state.location.pathname).toBe(path);
      await updateShells(
        threadsFixture({}).map((item) =>
          item.id === "org-acme-settled"
            ? { ...item, settledOverride: "active" as const, settledAt: null }
            : item,
        ),
      );
      await vi.waitFor(() => expect(region()!.contains(row.element())).toBe(true));
    });

    it("wakes from Snoozed", async () => {
      const { stack, screen } = await mount({ snoozed: true });
      await using _ = stack;
      const path = screen.router!.state.location.pathname;
      await userEvent.click(page.getByTestId("sidebar-snoozed-shelf-toggle"));
      await userEvent.hover(billing());
      const wake = billing().element().querySelector('button[aria-label="Wake thread now"]');
      expect(wake).not.toBeNull();
      await userEvent.click(wake!);
      expect(actions.unsnoozeThread).toHaveBeenCalledExactlyOnceWith(ref);
      expect(screen.router!.state.location.pathname).toBe(path);
      await updateShells(threadsFixture({}));
      await vi.waitFor(() => expect(region()!.contains(billing().element())).toBe(true));
    });

    it("omits actions in a read-only environment", async () => {
      const { stack } = await mount({ readOnly: true, snoozed: true });
      await using _ = stack;
      await openSettled();
      await userEvent.click(page.getByTestId("sidebar-snoozed-shelf-toggle"));
      await expect.element(billing()).toBeVisible();
      await expect.element(page.getByText("Old Acme work")).toBeVisible();
      expect(document.querySelector("[data-nabla-org-row] button")).toBeNull();
    });

    it("omits actions on a teammate session", async () => {
      const { stack } = await mount();
      await using _ = stack;
      const row = page.getByRole("button", { name: /^Teammate task 0,/ });
      await userEvent.hover(row);
      expect(row.element().querySelector("button")).toBeNull();
    });

    it("shows who runs a thread on another computer once it is loaded", async () => {
      const { stack, screen } = await mount();
      await using _ = stack;
      const remote = makeThreadFixture({
        environmentId: EnvironmentId.make("desk"),
        id: ThreadId.make("remote-thread"),
        title: "Remote review",
        hasPendingApprovals: true,
      });
      const listAway = () =>
        act(() =>
          setNablaOrgs({
            ...orgsFixture(),
            away: [
              {
                orgId: "acme",
                computer: "Desk",
                environmentId: "desk",
                problem: "",
                threads: [
                  { threadId: "remote-thread", title: "Remote review", projectName: "api" },
                ],
              },
            ],
          }),
        );
      await listAway();
      const row = page.getByRole("button", { name: /^Remote review,/ });
      await userEvent.hover(row);
      // The host's message names the thread only, so the row shows a computer and has no actions.
      expect(row.element().querySelector("button")).toBeNull();
      expect(row.element().querySelector(".lucide-monitor")).not.toBeNull();

      vi.mocked(useQuietThreadShells).mockReturnValue([...threadsFixture({}), remote]);
      await listAway();
      await vi.waitFor(() =>
        expect(row.element().querySelector('[data-testid="nabla-row-avatar"] svg')).not.toBeNull(),
      );
      expect(row.element().querySelector(".lucide-monitor")).toBeNull();
      expect(row.element().querySelector("[data-nabla-state-word]")?.textContent).toBe("Needs you");
      expect(page.getByRole("button", { name: /^Remote review,/ }).elements()).toHaveLength(1);

      // It still opens through the page that connects to its computer first.
      await userEvent.click(row);
      await vi.waitFor(() =>
        expect(screen.router!.state.location).toMatchObject({
          pathname: "/nabla/environment/desk",
          search: { thread: "remote-thread" },
        }),
      );
    });

    it("keeps another computer's threads in the region while it does not answer", async () => {
      using reset = new DisposableStack();
      reset.defer(() => vi.mocked(useConnectedEnvironmentIds).mockReset());
      const connect = (...ids: ReadonlyArray<string>) =>
        vi
          .mocked(useConnectedEnvironmentIds)
          .mockReturnValue(ids.map((id) => EnvironmentId.make(id)));
      connect("local", "desk");
      const { stack } = await mount();
      await using _ = stack;
      const loaded = ["Newer review", "Older review"].map((title) =>
        makeThreadFixture({
          environmentId: EnvironmentId.make("desk"),
          id: ThreadId.make(title),
          title,
        }),
      );
      const here = orgsFixture({ sessions: 0 });
      const orgId = "own:desk/acme";
      const show = async (problem: string) => {
        vi.mocked(useQuietThreadShells).mockReturnValue([...threadsFixture({}), ...loaded]);
        const threads = loaded.map(({ id, title }) => ({
          threadId: id,
          title,
          projectName: "api",
        }));
        await act(() =>
          setNablaOrgs({
            ...here,
            organizations: [...here.organizations, { id: orgId, name: "Acme · Desk" }],
            away: [{ orgId, computer: "Desk", environmentId: "desk", problem, threads }],
          }),
        );
      };
      const deskRows = () =>
        [...region()!.querySelectorAll("[data-nabla-org-row]")]
          .map((row) => row.getAttribute("aria-label")!)
          .filter((label) => label.includes("review,"))
          .map((label) => label.split(",")[0]);

      await show("");
      await vi.waitFor(() => expect(deskRows()).toHaveLength(2));
      const rows = deskRows();
      expect(region()!.textContent).not.toContain("Can't reach");
      // Nabla missed one answer, while Chat still shows the threads live: the list stands still.
      await show("unreachable");
      expect(deskRows()).toEqual(rows);
      expect(region()!.textContent).not.toContain("Can't reach");
      expect(personalTitles().filter((title) => title.includes("review"))).toEqual([]);
      // Chat lost it too: the threads stay, with the reason they say nothing new.
      connect("local");
      await show("unreachable");
      expect(deskRows()).toEqual(rows);
      expect(region()!.textContent).toContain("Can't reach Desk");
    });

    it.each(["{Enter}", " "])("opens the focused row with %s", async (key) => {
      const { stack, screen } = await mount();
      await using _ = stack;
      billing().element().focus();
      await userEvent.keyboard(key);
      await vi.waitFor(() =>
        expect(screen.router!.state.location.pathname).toBe("/local/org-acme-1"),
      );
      expect(actions.settleThread).not.toHaveBeenCalled();
    });

    it("opens the row menu with Shift+F10", async () => {
      const { stack } = await mount();
      await using _ = stack;
      billing().element().focus();
      await userEvent.keyboard("{Shift>}{F10}{/Shift}");
      await expect.element(page.getByRole("menuitem", { name: "Settle thread" })).toBeVisible();
      await userEvent.keyboard("{Escape}");
    });

    it("shows elapsed working time beside the arc", async () => {
      const { stack } = await mount({ busy: true });
      await using _ = stack;
      const row = page.getByRole("button", { name: /^Review the API limits,.*Working$/ }).element();
      expect(row.querySelector("[data-nabla-running-arc]")).not.toBeNull();
      expect(row.querySelector("[data-nabla-row-time]")?.textContent).toBe("3m");
    });
  });

  it("offers one press for a computer whose organizations Nabla may not see yet", async () => {
    let rows: unknown = [];
    const watching = new Set<() => void>();
    const say = (next: unknown) =>
      act(() => {
        rows = next;
        for (const tell of watching) tell();
      });
    const connectOrgs = vi.fn();
    const { stack, screen } = await renderSidebar({
      host: makeTestNablaHost({
        orgOffers: {
          current: () => rows,
          subscribe: (tell) => {
            watching.add(tell);
            return () => void watching.delete(tell);
          },
        },
        connectOrgs,
      }),
    });
    await using _ = stack;
    const drawn = () => screen.container.querySelectorAll("[data-nabla-org-offer]").length;
    await expect.element(screen.getByText("Personal 0")).toBeVisible();
    expect(drawn()).toBe(0);

    const desk = { id: "dev_desk", computer: "Desk", busy: false, said: "" };
    // Nothing can be pressed for a row that names no computer.
    await say([desk, { id: "dev_x", computer: " " }, null]);
    expect(drawn()).toBe(1);
    const offer = screen.getByRole("group", { name: "Organizations on Desk" });
    await expect.element(offer).toBeVisible();
    await userEvent.click(offer.getByRole("button", { name: "Connect" }));
    expect(connectOrgs).toHaveBeenCalledExactlyOnceWith("dev_desk");

    await say([{ ...desk, busy: true }]);
    const button = offer.getByRole("button", { name: "Connecting…" });
    await expect.element(button).toHaveAttribute("aria-disabled", "true");
    (button.element() as HTMLButtonElement).click();
    expect(connectOrgs).toHaveBeenCalledTimes(1);

    await say([{ ...desk, said: "Approve this computer on Desk." }]);
    await expect
      .element(offer.getByRole("status"))
      .toHaveTextContent("Approve this computer on Desk.");
    await say(null);
    expect(drawn()).toBe(0);
  });

  it("names the organization of an open thread by its own computer", async () => {
    using stack = new DisposableStack();
    stack.defer(() => {
      vi.mocked(usePrimaryEnvironmentId).mockReset();
      setNablaOrgs(null);
      setNablaEmbedded(false);
    });
    vi.mocked(usePrimaryEnvironmentId).mockReturnValue(ENVIRONMENT);
    setNablaEmbedded(true);
    const away = { orgId: "own:desk/acme", computer: "Desk", environmentId: "desk", problem: "" };
    setNablaOrgs({
      organizations: [
        { id: "acme", name: "Acme · Office" },
        { id: away.orgId, name: "Acme · Desk" },
      ],
      threads: [{ threadId: "same", orgId: "acme", projectName: "api" }],
      away: [{ ...away, threads: [{ threadId: "same", title: "Same", projectName: "web" }] }],
      sessions: [],
    });
    const badge = (environmentId: string) => (
      <AppAtomRegistryProvider>
        <NablaThreadOrgBadge
          threadRef={{
            environmentId: EnvironmentId.make(environmentId),
            threadId: ThreadId.make("same"),
          }}
        />
      </AppAtomRegistryProvider>
    );
    await using screen = await render(badge(ENVIRONMENT));
    expect(screen.container.textContent).toBe("Acme · Office · api");
    await screen.rerender(badge("desk"));
    expect(screen.container.textContent).toBe("Acme · Desk · web");
    await screen.rerender(badge("elsewhere"));
    expect(screen.container.textContent).toBe("");
  });

  it("keeps a thread that waits on me visible, folded and unfolded, with its row menu", async () => {
    const { stack } = await renderSidebar({ pendingApproval: true, rowMenu: true });
    await using _ = stack;
    await act(() => setNablaOrgs(orgsFixture()));
    // Folded: the bar says so beside the running count.
    await expect.element(page.getByRole("img", { name: "1 need you" })).toBeVisible();
    await expect.element(page.getByRole("img", { name: "1 running" })).toBeVisible();
    page.getByRole("button", { name: "Organization threads" }).element().focus();
    await userEvent.keyboard("{Enter}");
    const row = page.getByRole("button", {
      name: "Ship the billing page, Acme Engineering · web-app, Needs you",
    });
    await expect.element(row).toBeVisible();
    const word = row.element().querySelector<HTMLElement>("[data-nabla-state-word]")!;
    expect([word.textContent, word.dataset.look]).toEqual(["Needs you", "attention"]);
    // The row menu is the thread list's: it settles from here as from the list.
    row.element().dispatchEvent(
      new MouseEvent("contextmenu", {
        bubbles: true,
        cancelable: true,
        clientX: 40,
        clientY: 40,
      }),
    );
    const menu = page.getByRole("menu");
    await expect.element(menu.getByRole("menuitem", { name: "Settle thread" })).toBeVisible();
    await userEvent.keyboard("{Escape}");
    await expect.element(menu).not.toBeInTheDocument();
    // A thread without a status shows who runs it and nothing more.
    const plain = page.getByRole("button", {
      name: "Review the API limits, Acme Engineering · api",
    });
    await expect.element(plain).toBeVisible();
    expect(plain.element().querySelector('[data-testid="nabla-row-avatar"] svg')).not.toBeNull();
    expect(
      plain.element().querySelector("[data-nabla-state-word], [data-nabla-running-arc]"),
    ).toBeNull();
  });

  it("folds both kinds of settled thread under one heading after the organization", async () => {
    const { stack } = await renderSidebar();
    await using _ = stack;
    localStorage.setItem(NABLA_ORG_REGION_OPEN_KEY, "true");
    await act(() => setNablaOrgs(orgsFixture()));
    await vi.waitFor(() => expect(region()?.dataset.nablaOrgRegion).toBe("open"));
    const settledRow = (place: Element) =>
      [...place.querySelectorAll<HTMLElement>("[data-nabla-quiet-row]")].map((row) =>
        row.getAttribute("aria-label"),
      );
    // Folded, only the headings show. A row that leaves a list fades out first.
    await vi.waitFor(() => {
      expect(settledRow(personalViewport())).toEqual([]);
      expect(settledRow(region()!)).toEqual([]);
    });
    expect(settledHeading(personalViewport()).textContent).toBe("Settled2");
    expect(settledHeading(region()!)).toBeNull();
    expect(
      personalViewport().querySelectorAll('[data-testid="sidebar-settled-header"]'),
    ).toHaveLength(1);
    expect(personalViewport().textContent).not.toMatch(/Working/);

    await openSettled();
    await vi.waitFor(() =>
      expect(settledRow(personalViewport())).toEqual([
        expect.stringMatching(/^Old personal work, Settled\b/),
        "Old Acme work, Acme Engineering · web-app, Settled",
      ]),
    );
    expect(settledRow(region()!)).toEqual([]);
    expect(
      personalViewport().querySelectorAll('[data-nabla-org-shelf="settled"] [role=separator]'),
    ).toHaveLength(1);
    // Each is the last row of its list, one line high.
    const personalRows = [...personalViewport().querySelectorAll("[data-thread-item]")];
    expect(personalRows.at(-1)!.textContent).toContain("Old personal work");
    expect(rect(personalRows.at(-1)!).height).toBe(36);
    const regionRows = [
      ...personalViewport().querySelectorAll("[data-nabla-org-shelf] [data-nabla-org-row]"),
    ];
    expect(regionRows.at(-1)!.textContent).toContain("Old Acme work");
    expect(rect(regionRows.at(-1)!).height).toBe(36);
    // On both sides of the line the titles start at one edge.
    const title = (row: Element) => rect(row.querySelector("[data-nabla-quiet-title]")!);
    expect(title(regionRows.at(-1)!).left).toBeCloseTo(title(personalRows.at(-1)!).left, 0);
  });

  it("shows the first settled threads of each list, more on request, and folds them back", async () => {
    const { stack } = await renderSidebar({ personalSettled: 20, orgSettled: 14 });
    await using _ = stack;
    localStorage.setItem(NABLA_ORG_REGION_OPEN_KEY, "true");
    await act(() => setNablaOrgs(orgsFixture({ organizations: 1, orgSettled: 14 })));
    await vi.waitFor(() => expect(region()?.dataset.nablaOrgRegion).toBe("open"));
    await openSettled();
    const personal = () =>
      quietTitles(personalViewport()).filter((title) => title.includes("personal"));
    const organization = () =>
      quietTitles(personalViewport().querySelector("[data-nabla-org-shelf]")!);
    await vi.waitFor(() => expect(personal()).toHaveLength(NABLA_SETTLED_ROWS));
    expect(personal()[0]).toBe("Old personal work");
    expect(organization()).toHaveLength(NABLA_SETTLED_ROWS);
    expect(organization()[0]).toBe("Old Acme work");
    const buttons = (name: string) => page.getByRole("button", { name, exact: true });
    expect(buttons("Show more").elements()).toHaveLength(1);
    buttons("Show more").elements()[0]!.focus();
    await userEvent.keyboard("{Enter}");
    await vi.waitFor(() => expect(organization()).toHaveLength(15));
    expect(personal()).toHaveLength(21);
    expect(document.activeElement?.textContent).toBe("Show less");
    await userEvent.keyboard("{Enter}");
    await vi.waitFor(() => expect(organization()).toHaveLength(NABLA_SETTLED_ROWS));
    await vi.waitFor(() => expect(personal()).toHaveLength(NABLA_SETTLED_ROWS));
    expect(document.activeElement?.textContent).toBe("Show more");
  });

  it.each([900, 640, 420])(
    "scrolls both lists together and keeps the bar and shelves visible at %ipx",
    async (height) => {
      const { stack } = await renderSidebar({ personal: 30, height, busy: true });
      await using _ = stack;
      localStorage.setItem(NABLA_ORG_REGION_OPEN_KEY, "true");
      await act(() => setNablaOrgs(orgsFixture({ organizations: 2, sessions: 40 })));
      await vi.waitFor(() => expect(region()?.dataset.nablaOrgRegion).toBe("open"));
      const viewport = personalViewport();
      const list = region()!.querySelector("ul")!;
      expect(viewport.scrollHeight).toBeGreaterThan(viewport.clientHeight);
      expect(list.scrollHeight).toBe(list.clientHeight);
      const bar = page.getByTestId("nabla-org-bar").element();
      const working = page.getByTestId("sidebar-working-header").element();
      const settled = page.getByTestId("sidebar-settled-header").element();
      const initial = rect(list).top;
      for (const fraction of [0, 0.5, 1]) {
        viewport.scrollTop = (viewport.scrollHeight - viewport.clientHeight) * fraction;
        await vi.waitFor(() => {
          expect(rect(bar).top).toBeGreaterThanOrEqual(rect(viewport).top - 1);
          expect(rect(working).top).toBeGreaterThanOrEqual(rect(bar).bottom - 1);
          expect(rect(settled).top).toBeGreaterThanOrEqual(rect(working).bottom - 1);
          expect(rect(settled).bottom).toBeLessThanOrEqual(rect(viewport).bottom + 1);
        });
      }
      expect(rect(list).top).toBeLessThan(initial);
      expect(list.scrollTop).toBe(0);
    },
  );

  it("draws the bar's counts as numbers, so the organization's name keeps its width", async () => {
    const { stack } = await renderSidebar({ pendingApproval: true });
    await using _ = stack;
    await act(() => setNablaOrgs(orgsFixture()));
    const bar = page.getByTestId("nabla-org-bar");
    await expect.element(bar).toBeVisible();
    const needYou = page.getByRole("img", { name: "1 need you" });
    const running = page.getByRole("img", { name: "1 running" });
    await expect.element(needYou).toBeVisible();
    await expect.element(running).toBeVisible();
    // The words are in the tooltip and the accessible name; on the bar, the number, and the arc
    // before the number of those that run.
    expect(needYou.element().textContent).toBe("1");
    expect(needYou.element().querySelector("[data-nabla-running-arc]")).toBeNull();
    expect(running.element().textContent).toBe("1");
    expect(running.element().querySelector("[data-nabla-running-arc]")).not.toBeNull();
    expect(bar.element().textContent).not.toContain("need you");
    expect(bar.element().textContent).not.toContain("running");
    await userEvent.hover(needYou);
    await vi.waitFor(() => expect(tooltipText()).toBe("1 need you"));
    await userEvent.unhover(needYou);
    // The organization's name is whole at the sidebar's width.
    const name = page.getByTestId("nabla-org-menu-trigger").element().querySelector("span")!;
    expect(name.textContent).toBe("All organizations");
    expect(name.scrollWidth).toBeLessThanOrEqual(name.clientWidth);
    // The bar ends with its caret, in the column where the rows' states end; the counts stand
    // before it. Its name starts where the other headings and the rows do.
    const caret = () => bar.element().querySelector(":scope > svg")!;
    expect(rect(running.element()).right).toBeLessThanOrEqual(rect(caret()).left);
    page.getByRole("button", { name: "Organization threads" }).element().focus();
    await userEvent.keyboard("{Enter}");
    const row = await vi.waitFor(() => {
      const word = region()!.querySelector("[data-nabla-org-row] [data-nabla-state-word]");
      expect(word).not.toBeNull();
      return word!.closest("[data-nabla-org-row]")!;
    });
    // The caret turns as the section opens, and is wider than itself on the way.
    await vi.waitFor(() =>
      expect(rect(caret()).right).toBeCloseTo(
        rect(row.querySelector("[data-nabla-state-word]")!).right,
        0,
      ),
    );
    expect(rect(name).left).toBeCloseTo(rect(row.firstElementChild!).left, 0);
    const card = document.querySelector('[data-testid="sidebar-row-card"]')!;
    expect(rect(name).left).toBeCloseTo(rect(card.firstElementChild!).left, 0);
    // A count of 0 is not drawn: nothing runs in Beta Labs and nothing of mine works there.
    localStorage.setItem(NABLA_ORG_SCOPE_KEY, JSON.stringify("beta"));
    await act(() => setNablaOrgs(orgsFixture({ organizations: 3 })));
    await expect
      .element(page.getByRole("button", { name: /^Organization: Beta Labs/ }))
      .toBeVisible();
    await expect.element(page.getByTestId("nabla-org-running")).not.toBeInTheDocument();
  });

  it("keeps a thread that waits on me signalled while another organization is picked", async () => {
    const { stack } = await renderSidebar({ pendingApproval: true });
    await using _ = stack;
    await act(() => setNablaOrgs(orgsFixture()));
    await openMenu("Organization: All organizations");
    // Each organization's own count in the menu; All organizations carries all of them.
    const menu = page.getByRole("menu");
    await expect.element(menu).toBeVisible();
    expect(
      menu
        .getByRole("menuitemradio")
        .elements()
        .map((item) => item.getAttribute("aria-label")),
    ).toEqual(["All organizations, 1 need you", "Acme Engineering, 1 need you", "Beta Labs"]);
    await userEvent.click(menu.getByRole("menuitemradio", { name: "Beta Labs" }));
    // Beta Labs is on screen and my Acme thread waits: the bar still counts it, and the selector
    // says it waits in another organization.
    const trigger = page.getByRole("button", {
      name: "Organization: Beta Labs, 1 need you in another organization",
    });
    await expect.element(trigger).toBeVisible();
    await expect.element(page.getByTestId("nabla-org-need-you-elsewhere")).toHaveTextContent("+1");
    await userEvent.hover(trigger);
    await vi.waitFor(() =>
      expect(tooltipText()).toBe("Beta Labs. 1 need you in another organization"),
    );
    await userEvent.unhover(trigger);
    // The bar counts Beta Labs' own, where nothing waits: what waits elsewhere is the selector's.
    await expect.element(page.getByTestId("nabla-org-need-you")).not.toBeInTheDocument();
    // Picking the organization it waits in takes the selector's mark away; the bar counts it.
    await openMenu(trigger);
    await userEvent.click(
      page.getByRole("menu").getByRole("menuitemradio", { name: "Acme Engineering, 1 need you" }),
    );
    await expect
      .element(page.getByRole("button", { name: "Organization: Acme Engineering" }))
      .toBeVisible();
    await expect.element(page.getByTestId("nabla-org-need-you-elsewhere")).not.toBeInTheDocument();
    await expect.element(page.getByRole("img", { name: "1 need you" })).toBeVisible();
  });

  it("counts what waits in the organization on screen, and all of it with All organizations", async () => {
    const { stack } = await renderSidebar({ pendingApproval: true, betaWaits: true });
    await using _ = stack;
    await act(() => setNablaOrgs(orgsFixture({ organizations: 3 })));
    const count = page.getByTestId("nabla-org-need-you");
    await expect.element(count).toHaveAccessibleName("2 need you");
    await openMenu("Organization: All organizations");
    await userEvent.click(
      page.getByRole("menu").getByRole("menuitemradio", { name: "Acme Engineering, 1 need you" }),
    );
    // Acme's own count; Beta's thread is the selector's to say.
    await expect
      .element(
        page.getByRole("button", {
          name: "Organization: Acme Engineering, 1 need you in another organization",
        }),
      )
      .toBeVisible();
    await expect.element(count).toHaveAccessibleName("1 need you");
    expect(count.element().textContent).toBe("1");
    // Gamma Studio, where nothing waits: no count on the bar, both on the selector.
    await openMenu("Organization: Acme Engineering, 1 need you in another organization");
    await userEvent.click(
      page.getByRole("menu").getByRole("menuitemradio", { name: "Gamma Studio" }),
    );
    await expect
      .element(
        page.getByRole("button", {
          name: "Organization: Gamma Studio, 2 need you in another organization",
        }),
      )
      .toBeVisible();
    await expect.element(count).not.toBeInTheDocument();
    await expect
      .element(page.getByRole("img", { name: /in all organizations/ }))
      .not.toBeInTheDocument();
  });

  it("tells All organizations from an organization whose id is all", async () => {
    const { stack } = await renderSidebar();
    await using _ = stack;
    const orgs = readNablaOrgsPayload({
      type: "nabla:orgs",
      version: 1,
      organizations: [
        { id: "all", name: "All hands" },
        { id: "acme", name: "Acme Engineering" },
      ],
      threads: [
        { threadId: "org-acme-1", orgId: "acme", projectName: "web-app" },
        { threadId: "org-beta-1", orgId: "all", projectName: "lab" },
      ],
      sessions: [],
    });
    expect(orgs).not.toBeNull();
    await act(() => setNablaOrgs(orgs));
    await openMenu("Organization: All organizations");
    const menu = page.getByRole("menu");
    await expect
      .element(menu.getByRole("menuitemradio", { name: "All organizations" }))
      .toHaveAttribute("aria-checked", "true");
    await expect
      .element(menu.getByRole("menuitemradio", { name: "All hands" }))
      .toHaveAttribute("aria-checked", "false");
    await userEvent.click(menu.getByRole("menuitemradio", { name: "All hands" }));
    await expect
      .element(page.getByRole("button", { name: "Organization: All hands" }))
      .toBeVisible();
    expect(localStorage.getItem(NABLA_ORG_SCOPE_KEY)).toBe(JSON.stringify("all"));
    page.getByRole("button", { name: "Organization threads" }).element().focus();
    await userEvent.keyboard("{Enter}");
    const list = page.getByRole("list", { name: "Organization threads: All hands" });
    expect(
      list
        .getByRole("button")
        .elements()
        .map((row) => row.getAttribute("aria-label")),
    ).toEqual(["Tune the lab scheduler, lab"]);
    // The menu marks the organization, not All organizations, and All organizations goes back.
    await openMenu("Organization: All hands");
    await expect
      .element(page.getByRole("menu").getByRole("menuitemradio", { name: "All hands" }))
      .toHaveAttribute("aria-checked", "true");
    await expect
      .element(page.getByRole("menu").getByRole("menuitemradio", { name: "All organizations" }))
      .toHaveAttribute("aria-checked", "false");
    await userEvent.click(
      page.getByRole("menu").getByRole("menuitemradio", { name: "All organizations" }),
    );
    await expect
      .element(page.getByRole("button", { name: "Organization: All organizations" }))
      .toBeVisible();
    await expect
      .element(page.getByRole("list", { name: "Organization threads: All organizations" }))
      .toBeVisible();
  });

  it("gives the open row the surface of the thread list's open row", async () => {
    const surface = (element: Element) => {
      const { backgroundColor, boxShadow } = getComputedStyle(element);
      return [backgroundColor, boxShadow];
    };
    async function rows(activeThread: string) {
      const { stack } = await renderSidebar({ activeThread });
      await using _ = stack;
      localStorage.setItem(NABLA_ORG_REGION_OPEN_KEY, "true");
      await act(() => setNablaOrgs(orgsFixture()));
      const row = (name: RegExp) => page.getByRole("button", { name });
      const mine = row(/^Personal 0/);
      const theirs = row(/^Ship the billing page,/);
      await expect.element(theirs).toBeVisible();
      await expect
        .element(activeThread === "org-acme-1" ? theirs : mine)
        .toHaveAttribute("aria-current", "page");
      return { mine: surface(mine.element()), theirs: surface(theirs.element()) };
    }
    const first = await rows("org-acme-1");
    const second = await rows("personal-0");
    expect(first.theirs).toEqual(second.mine);
    expect(first.mine).toEqual(second.theirs);
    expect(first.theirs).not.toEqual(first.mine);
  });

  it("draws every open chat as the thread list draws its own", async () => {
    const { stack } = await renderSidebar({ pendingApproval: true });
    await using _ = stack;
    localStorage.setItem(NABLA_ORG_REGION_OPEN_KEY, "true");
    await act(() =>
      setNablaOrgs({
        ...orgsFixture(),
        away: [
          {
            orgId: "acme",
            computer: "Desk",
            environmentId: "desk",
            problem: "",
            threads: [{ threadId: "far", title: "Check the far build", projectName: "api" }],
          },
        ],
      }),
    );
    const row = (name: string) => page.getByRole("button", { name: new RegExp(`^${name},?`) });
    await expect.element(row("Check the far build")).toBeVisible();
    const look = (name: string) => {
      const element = row(name).element();
      const part = (id: string) => {
        const node = element.querySelector(`[data-testid="nabla-row-${id}"]`)!;
        const { color, fontSize, fontWeight, lineHeight } = getComputedStyle(node);
        const { height, left, top } = rect(node);
        const from = rect(element);
        return [left - from.left, top - from.top, height, fontSize, lineHeight, fontWeight, color];
      };
      return {
        row: [rect(element).left, rect(element).width, rect(element).height],
        parts: ["avatar", "agent", "title", "meta"].map(part),
      };
    };
    // Mine at rest, mine that waits, a teammate's, and one its computer has not sent yet.
    const own = look("Personal 0");
    expect(own.row[2]).toBe(66);
    for (const name of ["Ship the billing page", "Teammate task 0", "Check the far build"]) {
      expect(look(name)).toEqual(own);
    }
    const words = (name: string) =>
      ["agent", "title", "meta"].map(
        (id) => row(name).element().querySelector(`[data-testid="nabla-row-${id}"]`)!.textContent,
      );
    expect(words("Teammate task 0")).toEqual([
      "Mina Kim",
      "Teammate task 0",
      "Claude Code · Acme Engineering · web-app",
    ]);
    expect(words("Check the far build")).toEqual([
      "Desk",
      "Check the far build",
      "Acme Engineering · api",
    ]);
  });

  it("says each teammate session's state at the row's end, and dims the done one", async () => {
    const { stack } = await renderSidebar();
    await using _ = stack;
    localStorage.setItem(NABLA_ORG_REGION_OPEN_KEY, "true");
    await act(() => setNablaOrgs(orgsFixture({ sessions: 4, initials: "WMW" })));
    const row = (state: string) =>
      page.getByRole("button", { name: new RegExp(`^Teammate task \\d, .*, ${state}$`) });
    await expect.element(row("Working")).toBeVisible();
    const arc = (state: string) => row(state).element().querySelector("[data-nabla-running-arc]");
    const word = (state: string) =>
      row(state).element().querySelector<HTMLElement>("[data-nabla-state-word]");
    // What runs is the arc; what waits says so, quietly, since it waits for its own person.
    expect(arc("Working")).not.toBeNull();
    expect(word("Working")).toBeNull();
    expect(arc("Waiting")).toBeNull();
    expect(word("Waiting")?.textContent).toBe("Waiting");
    expect(word("Waiting")?.dataset.look).toBeUndefined();
    // Idle and done are in the row's name alone: the time stands there, and the done row is dimmed.
    const time = (state: string) => row(state).element().querySelector("[data-nabla-row-time]");
    for (const state of ["Idle", "Done"]) {
      expect(arc(state)).toBeNull();
      expect(word(state)).toBeNull();
      expect(time(state)?.textContent).toBeTruthy();
    }
    expect([time("Working"), time("Waiting")]).toEqual([null, null]);
    expect(Number(getComputedStyle(row("Done").element()).opacity)).toBeLessThan(1);
    expect(Number(getComputedStyle(row("Idle").element()).opacity)).toBe(1);
    // Nothing covers the initials: their circle holds them alone.
    const initials = [...row("Waiting").element().querySelectorAll("span")].find(
      (span) => span.textContent === "WMW" && span.childElementCount === 0,
    )!;
    expect([rect(initials).width, rect(initials).height]).toEqual([28, 28]);
  });

  it("keeps the bar in its place whatever the personal list does, folded and unfolded", async () => {
    const { stack } = await renderSidebar({ personal: 40, pendingApproval: true, height: 700 });
    await using _ = stack;
    await act(() => setNablaOrgs(orgsFixture()));
    const viewport = personalViewport();
    await vi.waitFor(() => expect(region()).not.toBeNull());
    expect(viewport.scrollHeight).toBeGreaterThan(viewport.clientHeight);
    const bar = page.getByTestId("nabla-org-bar").element();
    expect(rect(bar).bottom).toBeLessThanOrEqual(window.innerHeight);
    await expect.element(page.getByRole("img", { name: "1 need you" })).toBeVisible();
    viewport.scrollTop = viewport.scrollHeight;
    await vi.waitFor(() => expect(viewport.scrollTop).toBeGreaterThan(0));
    expect(rect(bar).top).toBeGreaterThanOrEqual(rect(viewport).top);
    expect(rect(bar).bottom).toBeLessThanOrEqual(rect(settledHeading(viewport)).top);
    expect(document.querySelectorAll('[data-testid="nabla-org-bar"]')).toHaveLength(1);
  });

  it("names the count of one organization as its own", async () => {
    const { stack } = await renderSidebar({ pendingApproval: true });
    await using _ = stack;
    await act(() => setNablaOrgs(orgsFixture({ organizations: 1 })));
    await expect.element(page.getByRole("img", { name: "1 need you" })).toBeVisible();
    await expect
      .element(page.getByRole("img", { name: /in all organizations/ }))
      .not.toBeInTheDocument();
  });

  it("says what waits elsewhere when the picked organization has nothing", async () => {
    const { stack } = await renderSidebar({ pendingApproval: true });
    await using _ = stack;
    localStorage.setItem(NABLA_ORG_REGION_OPEN_KEY, "true");
    localStorage.setItem(NABLA_ORG_SCOPE_KEY, JSON.stringify("gamma"));
    await act(() => setNablaOrgs(orgsFixture({ organizations: 3 })));
    const empty = page.getByTestId("nabla-org-region-empty");
    await expect.element(empty).toBeVisible();
    expect(empty.element().textContent).toContain("Nothing in Gamma Studio");
    expect(empty.element().textContent).toContain("1 need you in another organization");
    expect(empty.element().textContent).not.toContain("No organization threads yet");
    await userEvent.click(page.getByRole("button", { name: "Show all organizations" }));
    await expect
      .element(page.getByRole("button", { name: "Organization: All organizations" }))
      .toBeVisible();
    expect(JSON.parse(localStorage.getItem(NABLA_ORG_SCOPE_KEY) ?? "null")).toBeNull();
    await expect
      .element(page.getByRole("button", { name: /^Ship the billing page, / }))
      .toBeVisible();
  });

  it("names the picked organization when it has nothing and nothing waits elsewhere", async () => {
    const { stack } = await renderSidebar();
    await using _ = stack;
    localStorage.setItem(NABLA_ORG_REGION_OPEN_KEY, "true");
    localStorage.setItem(NABLA_ORG_SCOPE_KEY, JSON.stringify("gamma"));
    await act(() => setNablaOrgs(orgsFixture({ organizations: 3 })));
    const empty = page.getByTestId("nabla-org-region-empty");
    await expect.element(empty).toBeVisible();
    expect(empty.element().textContent).toBe("Nothing in Gamma Studio");
    await expect
      .element(page.getByRole("button", { name: "Show all organizations" }))
      .not.toBeInTheDocument();
  });

  it("keeps a short organization list at its natural height in the shared viewport", async () => {
    const { stack } = await renderSidebar({ personal: 30, height: 900 });
    await using _ = stack;
    localStorage.setItem(NABLA_ORG_REGION_OPEN_KEY, "true");
    await act(() => setNablaOrgs(orgsFixture({ organizations: 1, sessions: 1 })));
    await vi.waitFor(() => expect(region()?.dataset.nablaOrgRegion).toBe("open"));
    const list = region()!.querySelector("ul")!;
    const viewport = personalViewport();
    expect(viewport.contains(list)).toBe(true);
    expect(list.scrollHeight).toBeLessThanOrEqual(list.clientHeight);
    expect(rect(list).height).toBeLessThan(rect(viewport).height / 2);
    expect(viewport.scrollHeight).toBeGreaterThan(viewport.clientHeight);
  });

  it("marks a settled thread that waits on me, in the personal list and in the region", async () => {
    const { stack } = await renderSidebar({ settledWaits: true });
    await using _ = stack;
    localStorage.setItem(NABLA_ORG_REGION_OPEN_KEY, "true");
    await act(() => setNablaOrgs(orgsFixture({ organizations: 1 })));
    const quiet = (title: string) =>
      page.getByText(title).element().closest<HTMLElement>("[data-nabla-quiet-row]")!;
    // Folded, the heading says it.
    await vi.waitFor(() => {
      expect(settledHeading(personalViewport()).textContent).toBe("Settled2 need you");
      expect(settledHeading(region()!)).toBeNull();
    });
    await openSettled();
    await vi.waitFor(() => {
      expect(quiet("Old personal work").textContent).toContain("Needs you");
      expect(quiet("Old Acme work").textContent).toContain("Needs you");
    });
    // What it waits for is in the row's name.
    expect(quiet("Old personal work").getAttribute("aria-label")).toContain("Approval");
    // In full ink, though a settled row greys the rest of itself at rest.
    const word = quiet("Old personal work").querySelector<HTMLElement>("[data-nabla-state-word]")!;
    expect(word.dataset.look).toBe("attention");
    expect(getComputedStyle(word).color).not.toBe(
      getComputedStyle(page.getByText("Old personal work").element()).color,
    );
    // Outside Nabla it is upstream's row on upstream's shelf, with its date.
    await act(() => setNablaEmbedded(false));
    await vi.waitFor(() => {
      const slim = document.querySelector('[data-testid="sidebar-row-slim"]');
      expect(slim).not.toBeNull();
      expect(slim!.textContent).not.toContain("Needs you");
    });
  });
});
