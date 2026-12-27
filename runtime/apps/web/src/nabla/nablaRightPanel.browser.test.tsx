import "./native/native.css";
import "./nablaLook";

import { EnvironmentId } from "@nabla-engine/contracts";
import { describe, expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { RightPanelTabs, type RightPanelTabsProps } from "~/components/RightPanelTabs";
import {
  PanelLayoutControls,
  WorkspaceTitlebarControls,
} from "~/components/chat/PanelLayoutControls";
import { AppAtomRegistryProvider } from "~/rpc/atomRegistry";
import { render } from "../../test/render";
import { setNablaEmbedded } from "./nablaEmbedded";
import { setNablaLook } from "./nablaLook";

function makeTabsProps(overrides: Partial<RightPanelTabsProps> = {}): RightPanelTabsProps {
  const noop = () => {};
  return {
    mode: "inline",
    open: true,
    keybindings: [],
    getShortcutContext: () => ({
      terminalFocus: false,
      terminalOpen: false,
      previewFocus: false,
      previewOpen: false,
      isWeb: true,
      isDesktop: false,
    }),
    surfaces: [],
    environmentId: EnvironmentId.make("environment-local"),
    activeSurfaceId: null,
    pendingSurfaceIds: new Set(),
    previewSessions: {},
    desktopByTabId: {},
    terminalLabelsById: new Map(),
    onActivate: noop,
    onCloseSurface: noop,
    onCloseOtherSurfaces: noop,
    onCloseSurfacesToRight: noop,
    onCloseAllSurfaces: noop,
    onCopyFilePath: noop,
    onAddBrowser: noop,
    onAddBrowserInProfile: noop,
    onAddTerminal: noop,
    onAddDiff: noop,
    onAddFiles: noop,
    onAddPullRequest: noop,
    onAddPullRequests: noop,
    onAddDevice: noop,
    onAddSideChat: noop,
    onClosePanel: noop,
    browserAvailable: true,
    terminalAvailable: true,
    diffAvailable: true,
    filesAvailable: true,
    pullRequestAvailable: false,
    pullRequestsAvailable: false,
    deviceAvailable: true,
    sideChatAvailable: true,
    children: null,
    ...overrides,
  };
}

function withNablaMode(enabled: boolean): Disposable {
  setNablaEmbedded(enabled);
  setNablaLook(enabled);
  return {
    [Symbol.dispose]() {
      setNablaEmbedded(false);
      setNablaLook(false);
    },
  };
}

describe("Nabla right panel renewal & desktop close fix", () => {
  it("renders a no-drag titlebar cutout inside [data-right-panel-tabbar] in Nabla desktop mode and keeps the close toggle clickable", async () => {
    using _nabla = withNablaMode(true);
    const onToggleRightPanel = vi.fn();

    await using screen = await render(
      <AppAtomRegistryProvider>
        <div
          data-nabla-runtime="chat"
          data-nabla-titlebar="wco"
          style={{ position: "relative", width: 800, height: 600, display: "flex" }}
        >
          <WorkspaceTitlebarControls
            showMaximizeControl
            rightPanelOpen
            animationsActive={false}
            maximized={false}
            onToggleMaximized={() => {}}
          >
            <PanelLayoutControls
              showThreadPanelControl={false}
              terminalAvailable
              terminalOpen={false}
              terminalShortcutLabel={null}
              threadPanelOpen={false}
              threadPanelPresentation="inline"
              threadPanelShortcutLabel={null}
              rightPanelAvailable={false}
              rightPanelOpen
              rightPanelShortcutLabel={null}
              onToggleTerminal={() => {}}
              onToggleThreadPanel={() => {}}
              onToggleRightPanel={onToggleRightPanel}
            />
          </WorkspaceTitlebarControls>
          <RightPanelTabs {...makeTabsProps()} />
        </div>
      </AppAtomRegistryProvider>,
      { router: false },
    );

    const tabbar = screen.container.querySelector<HTMLElement>("[data-right-panel-tabbar]")!;
    expect(tabbar).not.toBeNull();
    expect(tabbar.hasAttribute("data-nabla-right-panel-tabbar")).toBe(true);

    const cutout = tabbar.querySelector<HTMLElement>("[data-right-panel-controls-cutout]")!;
    expect(cutout).not.toBeNull();
    const cutoutRegion =
      getComputedStyle(cutout).getPropertyValue("app-region").trim() ||
      getComputedStyle(cutout).getPropertyValue("-webkit-app-region").trim();
    expect(cutoutRegion).toBe("no-drag");

    // Direct child wrappers reset inherited app-region so they don't emit drag rects over controls.
    const tabList = tabbar.querySelector<HTMLElement>("[data-right-panel-tab-list]")!;
    const tabListRegion =
      getComputedStyle(tabList).getPropertyValue("app-region").trim() ||
      getComputedStyle(tabList).getPropertyValue("-webkit-app-region").trim();
    expect(tabListRegion).not.toBe("drag");

    // Even when rightPanelAvailable flips false, an open panel's toggle stays enabled so it can close.
    const toggle = screen.getByRole("button", { name: "Toggle right panel" });
    await expect.element(toggle).not.toBeDisabled();
    await userEvent.click(toggle);
    expect(onToggleRightPanel).toHaveBeenCalledOnce();
  });

  it("lists all 8 tools as one name and one key each, in two groups, and closes on Escape inside Nabla", async () => {
    using _nabla = withNablaMode(true);
    const onAddFiles = vi.fn();
    const onAddDiff = vi.fn();
    const onAddSideChat = vi.fn();
    const onAddDevice = vi.fn();
    const onAddPullRequest = vi.fn();
    const onClosePanel = vi.fn();

    await using screen = await render(
      <AppAtomRegistryProvider>
        <div data-nabla-runtime="chat" style={{ width: 480, height: 720, display: "flex" }}>
          <RightPanelTabs
            {...makeTabsProps({
              onAddFiles,
              onAddDiff,
              onAddSideChat,
              onAddDevice,
              onAddPullRequest,
              onClosePanel,
              pullRequestAvailable: false,
              pullRequestsAvailable: false,
            })}
          />
        </div>
      </AppAtomRegistryProvider>,
      { router: false },
    );

    await expect.element(screen.getByRole("region", { name: "Workspace" })).toBeVisible();
    await expect.element(screen.getByRole("region", { name: "Review & Devices" })).toBeVisible();

    // A row is its name and its key. What it is for, or why it is closed, is its tooltip (D769).
    const rows = [...screen.container.querySelectorAll("[data-nabla-launcher-row]")];
    expect(rows.map((row) => row.textContent)).toEqual([
      "FilesF",
      "DiffD",
      "TerminalT",
      "BrowserB",
      "Side chatS",
      "Pull requestP",
      "Linked pull requestsL",
      "DeviceM",
    ]);
    await userEvent.hover(screen.getByText("Pull request", { exact: true }));
    await expect.element(page.getByText("No pull request on this branch yet.")).toBeVisible();
    await userEvent.hover(screen.getByText("Device", { exact: true }));
    await expect.element(page.getByText("iOS Simulator or Android Emulator")).toBeVisible();

    // D710/D713 no-pill check: no launcher control uses a pill radius.
    for (const el of screen.container.querySelectorAll<HTMLElement>(
      "[data-nabla-right-panel-launcher] *, [data-right-panel-tabbar] *",
    )) {
      expect(getComputedStyle(el).borderRadius).not.toContain("9999px");
    }

    const launcher = screen.container.querySelector<HTMLElement>(
      "[data-nabla-right-panel-launcher]",
    )!;
    // Arrow key navigation + Enter opens the highlighted tool (index 0 = Files, index 1 = Diff).
    launcher.focus();
    await userEvent.keyboard("{ArrowDown}{ArrowDown}{Enter}");
    expect(onAddDiff).toHaveBeenCalledOnce();

    // Single-key shortcuts open available tools without triggering disabled actions.
    await userEvent.keyboard("f");
    expect(onAddFiles).toHaveBeenCalledOnce();

    await userEvent.keyboard("m");
    expect(onAddDevice).toHaveBeenCalledOnce();

    await userEvent.keyboard("p");
    expect(onAddPullRequest).not.toHaveBeenCalled();

    // Escape closes the empty launcher.
    await userEvent.keyboard("{Escape}");
    expect(onClosePanel).toHaveBeenCalledTimes(1);

    await userEvent.click(screen.getByRole("button", { name: /Side chat/ }));
    expect(onAddSideChat).toHaveBeenCalledOnce();
  });

  it("renders grouped Workspace and Review & Devices sections in the + add surface menu inside Nabla", async () => {
    using _nabla = withNablaMode(true);
    const onAddTerminal = vi.fn();

    await using screen = await render(
      <AppAtomRegistryProvider>
        <div data-nabla-runtime="chat" style={{ width: 480, height: 720, display: "flex" }}>
          <RightPanelTabs {...makeTabsProps({ onAddTerminal })} />
        </div>
      </AppAtomRegistryProvider>,
      { router: false },
    );

    await userEvent.click(screen.getByRole("button", { name: "Add panel surface" }));
    await expect.element(page.getByRole("menuitem", { name: /Terminal/ })).toBeVisible();
    await userEvent.click(page.getByRole("menuitem", { name: /Terminal/ }));
    expect(onAddTerminal).toHaveBeenCalledOnce();
  });

  it("keeps the upstream Open a surface launcher untouched outside Nabla", async () => {
    using _nabla = withNablaMode(false);

    await using screen = await render(
      <AppAtomRegistryProvider>
        <div style={{ width: 480, height: 720, display: "flex" }}>
          <RightPanelTabs {...makeTabsProps()} />
        </div>
      </AppAtomRegistryProvider>,
      { router: false },
    );

    await expect.element(screen.getByText("Open a surface")).toBeVisible();
    expect(screen.container.querySelector("[data-nabla-right-panel-launcher]")).toBeNull();
    expect(screen.container.querySelector("[data-right-panel-controls-cutout]")).toBeNull();
  });
});
