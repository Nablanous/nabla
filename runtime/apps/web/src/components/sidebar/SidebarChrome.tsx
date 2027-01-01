import {
  ArrowLeftIcon,
  ArrowRightIcon,
  ChartNoAxesColumnIcon,
  PanelLeftCloseIcon,
  SettingsIcon,
} from "lucide-react";
import type { ReactNode } from "react";
import { memo } from "react";
import { useLocation, useNavigate } from "@tanstack/react-router";

import { useAtomValue } from "@effect/atom-react";
import { shortcutLabelForCommand } from "../../keybindings";
import {
  navigateHistory,
  useCanNavigateHistory,
  type HistoryDirection,
} from "../../navigationHistory";
import { primaryServerKeybindingsAtom } from "../../state/server";
import { usePullRequestsSupported } from "../../state/environments";
import {
  SidebarFooter,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  useSidebar,
  useSidebarVisibility,
} from "../ui/sidebar";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../ui/tooltip";
import { readPullRequestListPreferences } from "../pullRequest/pullRequestListPreferences";
import { isSidebarUtilityPage, useNavigateToMainApp } from "./mainAppLocation";
import { SidebarHeaderIconButton } from "./SidebarThreadHeader";
import { SidebarThreadUndoNotice } from "./SidebarThreadUndoNotice";
import { PullRequestGlyph } from "~/components/pullRequest/pullRequestIcons";
import { observeResize } from "~/lib/observeResize";
import { laterPart } from "~/nabla/laterPart";
import { useNablaEmbedded } from "~/nabla/nablaEmbedded";

// Nabla: the update notices load after the sidebar's first picture (D927).
const updates = () => import("~/nabla/SidebarChromeUpdates");
const SidebarProviderUpdatePill = laterPart(() =>
  updates().then((module) => module.SidebarProviderUpdatePill),
);
const SidebarUpdateArchitectureWarning = laterPart(() =>
  updates().then((module) => module.SidebarUpdateArchitectureWarning),
);
const SidebarUpdatePill = laterPart(() => updates().then((module) => module.SidebarUpdatePill));

/**
 * Starts the sidebar's first row, the Search row: the sidebar toggle, on the spot the
 * window-fixed toggle takes while the sidebar is collapsed, then Electron's history buttons.
 */
export const SidebarChromeHeader = memo(function SidebarChromeHeader({
  isElectron,
}: {
  isElectron: boolean;
}) {
  const keybindings = useAtomValue(primaryServerKeybindingsAtom);
  const usagePageOpen = useLocation({ select: (location) => location.pathname === "/usage" });
  const { toggleSidebar } = useSidebar();
  const isSidebarVisible = useSidebarVisibility();
  const shortcutLabel = shortcutLabelForCommand(keybindings, "sidebar.toggle", {
    context: { usagePageOpen },
  });
  const insideNabla = useNablaEmbedded();

  return (
    <div className="ml-[calc(var(--workspace-controls-left)+1px-var(--sidebar-content-inset)-env(safe-area-inset-left))] flex shrink-0 items-center md:ml-[calc(var(--workspace-controls-left)+1px-var(--sidebar-content-inset))]">
      <SidebarHeaderIconButton
        label="Toggle main sidebar"
        tooltip={`Toggle main sidebar${shortcutLabel ? ` (${shortcutLabel})` : ""}`}
        aria-pressed={isSidebarVisible}
        onClick={toggleSidebar}
      >
        <PanelLeftCloseIcon className={insideNabla ? "size-3.5" : undefined} />
      </SidebarHeaderIconButton>
      {isElectron ? (
        <div className="hidden items-center md:flex">
          <HistoryNavigationButton direction="back" />
          <HistoryNavigationButton direction="forward" />
        </div>
      ) : null}
    </div>
  );
});

/** Measures the Search row at its narrowest, which sets the sidebar's minimum width. */
export function SidebarHeaderWidthProbe({
  isElectron,
  onWidthChange,
}: {
  isElectron: boolean;
  onWidthChange: (width: number) => void;
}) {
  const observeWidth = (probe: HTMLDivElement) => {
    return observeResize(probe, ([entry]) => {
      if (entry) onWidthChange(entry.borderBoxSize[0]?.inlineSize ?? probe.offsetWidth);
    });
  };

  return (
    <div
      aria-hidden="true"
      className="pointer-events-none invisible fixed top-0 left-0 flex w-max gap-1"
      ref={observeWidth}
    >
      {/* The toggle and Electron's history buttons, after the window controls' inset. */}
      <div className="ml-[calc(var(--workspace-controls-left)+1px)] flex">
        <div className="w-7" />
        {isElectron ? <div className="w-14" /> : null}
      </div>
      {/* The search field, wide enough for its placeholder. */}
      <div className="w-24" />
      {/* Filter, add project and new thread, then the row's end inset. */}
      <div className="flex">
        <div className="w-21" />
        <div className="w-[var(--sidebar-content-inset)]" />
      </div>
    </div>
  );
}

function HistoryNavigationButton({ direction }: { direction: HistoryDirection }) {
  const keybindings = useAtomValue(primaryServerKeybindingsAtom);
  const enabled = useCanNavigateHistory(direction);
  const label = direction === "back" ? "Go back" : "Go forward";
  const shortcutLabel = shortcutLabelForCommand(
    keybindings,
    direction === "back" ? "navigation.back" : "navigation.forward",
  );
  const Icon = direction === "back" ? ArrowLeftIcon : ArrowRightIcon;
  return (
    <SidebarHeaderIconButton
      label={label}
      tooltip={shortcutLabel ? `${label} (${shortcutLabel})` : label}
      disabled={!enabled}
      onClick={() => navigateHistory(direction)}
    >
      <Icon />
    </SidebarHeaderIconButton>
  );
}

function SidebarUtilityItem({
  icon,
  label,
  onClick,
}: {
  icon: ReactNode;
  label: string;
  onClick: () => void;
}) {
  return (
    <SidebarMenuItem className="shrink-0">
      <Tooltip>
        <TooltipTrigger
          render={
            <SidebarMenuButton aria-label={label} onClick={onClick} size="icon">
              {icon}
            </SidebarMenuButton>
          }
        />
        <TooltipPopup side="top">{label}</TooltipPopup>
      </Tooltip>
    </SidebarMenuItem>
  );
}

const SidebarUtilityMenu = memo(function SidebarUtilityMenu() {
  const navigate = useNavigate();
  const navigateToMainApp = useNavigateToMainApp();
  const { isMobile, setOpenMobile } = useSidebar();
  const isOnUtilityPage = useLocation({
    select: (location) => isSidebarUtilityPage(location.pathname),
  });
  const pullRequestsSupported = usePullRequestsSupported();
  // Nabla: inside its Chat tab, Nabla's rail has Settings, Usage and updates, and Pull requests is
  // a sidebar row (`NablaSidebarViews`, interface 12b).
  const insideNabla = useNablaEmbedded();
  const closeMobileSidebar = () => {
    if (isMobile) {
      setOpenMobile(false);
    }
  };
  const handlePullRequestsClick = () => {
    closeMobileSidebar();
    void navigate({
      to: "/pull-requests",
      search: readPullRequestListPreferences(),
    });
  };
  const handleSettingsClick = () => {
    closeMobileSidebar();
    void navigate({ to: "/settings" });
  };

  const handleUsageClick = () => {
    if (isMobile) {
      setOpenMobile(false);
    }
    void navigate({ to: "/usage" });
  };

  const handleBackClick = () => {
    closeMobileSidebar();
    void navigateToMainApp();
  };

  return (
    <SidebarMenu className="flex-row items-center">
      {isOnUtilityPage ? (
        <SidebarMenuItem className="min-w-0 flex-1">
          <SidebarMenuButton onClick={handleBackClick}>
            <ArrowLeftIcon />
            <span>Back</span>
          </SidebarMenuButton>
        </SidebarMenuItem>
      ) : insideNabla ? null : (
        <>
          <SidebarUtilityItem
            icon={<SettingsIcon />}
            label="Settings"
            onClick={handleSettingsClick}
          />
          {pullRequestsSupported ? (
            <SidebarUtilityItem
              icon={<PullRequestGlyph.pullRequest />}
              label="Pull requests"
              onClick={handlePullRequestsClick}
            />
          ) : null}
          <SidebarUtilityItem
            icon={<ChartNoAxesColumnIcon />}
            label="Usage"
            onClick={handleUsageClick}
          />
        </>
      )}
      <SidebarThreadUndoNotice />
      {insideNabla ? null : <SidebarUpdatePill />}
    </SidebarMenu>
  );
});

export const SidebarChromeFooter = memo(function SidebarChromeFooter() {
  const insideNabla = useNablaEmbedded();
  return (
    // Inside Nabla the footer takes no room until it has a Back button or an undo notice.
    <SidebarFooter className={insideNabla ? "not-has-[li]:hidden" : undefined}>
      {insideNabla ? null : <SidebarProviderUpdatePill />}
      {insideNabla ? null : <SidebarUpdateArchitectureWarning />}
      <SidebarUtilityMenu />
    </SidebarFooter>
  );
});
