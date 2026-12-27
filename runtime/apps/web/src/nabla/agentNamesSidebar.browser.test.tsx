import appCss from "../index.css?inline";
import type { EnvironmentServerConfig } from "@nabla-engine/client-runtime/connection";
import {
  DEFAULT_CLIENT_SETTINGS,
  EnvironmentId,
  NablaInstanceId,
  ProjectId,
  ThreadId,
  type NablaEngineAgent,
} from "@nabla-engine/contracts";
import type { CSSProperties } from "react";
import { expect, it, vi } from "vite-plus/test";
import { page, userEvent, type Locator } from "vite-plus/test/browser";

import { act, render } from "../../test/render";
import Sidebar from "../components/Sidebar";
import { resolveThreadSidebarMinimumWidth } from "../components/threadSidebarWidth";
import { Sidebar as SidebarShell, SidebarProvider } from "../components/ui/sidebar";
import { useHandleNewThread } from "../hooks/useHandleNewThread";
import { __setClientSettingsForTests, getClientSettings } from "../hooks/useSettings";
import { useThreadRouteTarget } from "../hooks/useThreadRouteTarget";
import { useProjects, useQuietThreadShells, useServerConfigs } from "../state/entities";
import { makeThreadFixture } from "../test-fixtures";
import type { Project } from "../types";
import { useNablaAgentsByEnvironment } from "./nablaAgents";

vi.mock("../state/entities", { spy: true });
vi.mock("../hooks/useHandleNewThread", { spy: true });
vi.mock("../hooks/useThreadRouteTarget", { spy: true });
vi.mock("./nablaAgents", { spy: true });
vi.mock("../components/sidebar/SidebarChrome", () => ({
  SidebarChromeHeader: () => null,
  SidebarChromeFooter: () => null,
}));

const ENVIRONMENT = EnvironmentId.make("local");
const PROJECT: Project = {
  id: ProjectId.make("active"),
  environmentId: ENVIRONMENT,
  title: "active",
  workspaceRoot: "/projects/active",
  repositoryIdentity: null,
  defaultModelSelection: null,
  createdAt: "2026-01-01T00:00:00.000Z",
  updatedAt: "2026-01-01T00:00:00.000Z",
  scripts: [],
};
const REVIEWER = NablaInstanceId.make("nabla-m2_codex_reviewer");
// No provider entries reach this sidebar, as for an agent turned off since: its list names it.
const REVIEWER_AGENT: NablaEngineAgent = {
  agentId: "m2_codex_reviewer",
  instanceId: REVIEWER,
  name: "M2 Codex Reviewer",
  description: "",
  accentColor: null,
  baseDriver: "codex",
  homePath: null,
  model: null,
  allowedModels: [],
  effort: null,
  runtimeModeCeiling: null,
  delegatable: false,
  enabled: false,
  builtIn: false,
  revision: 1,
  refusal: null,
};
const TITLE = "Review the parser's error recovery";

/**
 * The sidebar at its narrowest, as AppSidebarLayout mounts it, listing the open thread, which the
 * reviewer handed off to Codex, and the reviewer's thread: settled (a slim row), or active in
 * project folders (a one-line folder row).
 */
async function renderNarrowSidebar(reviewerThread: "settled" | "in a folder") {
  const stack = new AsyncDisposableStack();
  const style = document.createElement("style");
  style.textContent = appCss;
  document.head.append(style);
  stack.defer(() => style.remove());
  const previousSettings = getClientSettings();
  stack.defer(() => __setClientSettingsForTests(previousSettings));
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    boringSidebarEnabled: reviewerThread === "in a folder",
  });
  const open = makeThreadFixture({
    environmentId: ENVIRONMENT,
    projectId: PROJECT.id,
    id: ThreadId.make("open-thread"),
    title: "Open thread",
    providerInstanceHistory: [REVIEWER],
  });
  const reviewed = makeThreadFixture({
    environmentId: ENVIRONMENT,
    projectId: PROJECT.id,
    id: ThreadId.make("reviewer-thread"),
    title: TITLE,
    modelSelection: { instanceId: REVIEWER, model: "gpt-5.5" },
    ...(reviewerThread === "settled"
      ? { settledOverride: "settled" as const, settledAt: "2026-01-01T00:00:00.000Z" }
      : {}),
  });
  const routeThreadRef = { environmentId: ENVIRONMENT, threadId: open.id };
  vi.mocked(useProjects).mockReturnValue([PROJECT]);
  vi.mocked(useQuietThreadShells).mockReturnValue([open, reviewed]);
  vi.mocked(useThreadRouteTarget).mockReturnValue({ kind: "server", threadRef: routeThreadRef });
  vi.mocked(useHandleNewThread).mockReturnValue({
    activeDraftThread: null,
    activeThread: null,
    defaultProjectRef: { environmentId: ENVIRONMENT, projectId: PROJECT.id },
    defaultProjectFallbackReady: true,
    handleNewThread: vi.fn().mockResolvedValue(null),
    routeDraftId: null,
    routeThreadRef,
  });
  vi.mocked(useServerConfigs).mockReturnValue(
    new Map([
      [
        ENVIRONMENT,
        {
          scratchWorkspaceRoot: null,
          shellThreadFamilies: false,
        } as unknown as EnvironmentServerConfig,
      ],
    ]),
  );
  vi.mocked(useNablaAgentsByEnvironment).mockReturnValue(
    new Map([[ENVIRONMENT, [REVIEWER_AGENT]]]),
  );
  // Below 768px the sidebar is a closed sheet.
  await page.viewport(1400, 900);
  const width = resolveThreadSidebarMinimumWidth(0);
  const screen = stack.use(
    await render(
      <SidebarProvider style={{ "--sidebar-width": `${width}px` } as CSSProperties}>
        <SidebarShell side="left" collapsible="offcanvas">
          <Sidebar routeReveal={{ observedKey: null, pendingKey: null }} />
        </SidebarShell>
      </SidebarProvider>,
    ),
  );
  const shelf = screen.container.querySelector<HTMLElement>('[data-sidebar-row="shelf:settled"]');
  if (shelf?.getAttribute("aria-expanded") === "false") await act(() => shelf.click());
  return stack;
}

/** The row shows the agent's base logo and name, and its title keeps at least the name's room. */
async function expectAgentMark(row: Locator) {
  await expect.element(row).toHaveAccessibleName(`${TITLE}, M2 Codex Reviewer, active`);
  const name = row.getByText("M2 Codex Reviewer", { exact: true }).element();
  const mark = name.parentElement!;
  expect(mark.querySelector("svg"), "the base model's logo").not.toBeNull();
  // At this width the whole mark would leave the title no room; the two share what is left.
  const title = row.getByText(TITLE, { exact: true }).element();
  const markWidth = mark.getBoundingClientRect().width;
  expect(title.getBoundingClientRect().width).toBeGreaterThanOrEqual(markWidth);
  expect(name.getBoundingClientRect().width, "the name truncates, it stays").toBeGreaterThan(0);
}

it("names an agent on a slim row and keeps its title readable at the sidebar's minimum width", async () => {
  await using _sidebar = await renderNarrowSidebar("settled");
  await expectAgentMark(page.getByTestId("sidebar-row-slim"));
});

it("names an agent on a one-line folder row and keeps its title readable at the minimum width", async () => {
  await using _sidebar = await renderNarrowSidebar("in a folder");
  await expectAgentMark(page.getByTestId("sidebar-row-folder").filter({ hasText: TITLE }));
});

it("names the agent a thread was handed off from in the row's hover card", async () => {
  await using _sidebar = await renderNarrowSidebar("settled");
  await userEvent.hover(page.getByTestId("sidebar-row-card").filter({ hasText: "Open thread" }));
  await vi.waitFor(() =>
    expect(
      [...document.querySelectorAll('[data-slot="tooltip-popup"]')].map(
        (popup) => popup.textContent,
      ),
    ).toContainEqual(expect.stringContaining("Handed off from M2 Codex Reviewer")),
  );
});
