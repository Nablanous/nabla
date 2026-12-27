import {
  ChevronDown,
  FileDiff,
  Files,
  Globe2,
  MessagesSquare,
  Smartphone,
  TerminalSquare,
} from "lucide-react";
import {
  type ComponentType,
  type KeyboardEvent as ReactKeyboardEvent,
  useEffect,
  useEffectEvent,
  useState,
} from "react";

import { PullRequestGlyph } from "~/components/pullRequest/pullRequestIcons";
import { Button } from "~/components/ui/button";
import { Menu, MenuItem, MenuPopup, MenuShortcut, MenuTrigger } from "~/components/ui/menu";
import { Tooltip, TooltipPopup, TooltipTrigger } from "~/components/ui/tooltip";
import { cn } from "~/lib/utils";

import { isRuntimeInputEvent } from "./native/mode";

export interface NablaSurfaceAction {
  readonly id:
    | "files"
    | "diff"
    | "terminal"
    | "browser"
    | "side-chat"
    | "pull-request"
    | "pull-requests"
    | "device";
  readonly group: "workspace" | "review";
  readonly label: string;
  readonly description: string;
  readonly icon: ComponentType<{ className?: string }>;
  readonly shortcut: string;
  readonly available: boolean;
  readonly disabledReason: string;
  readonly onClick: () => void;
}

export interface NablaRightPanelLauncherInput {
  readonly onAddBrowser: () => void;
  readonly onAddBrowserInProfile: (profileId: string) => void;
  readonly browserProfiles: ReadonlyArray<{ readonly id: string; readonly name: string }>;
  readonly onAddTerminal: () => void;
  readonly onAddDiff: () => void;
  readonly onAddFiles: () => void;
  readonly onAddPullRequest: () => void;
  readonly onAddPullRequests: () => void;
  readonly onAddDevice: () => void;
  readonly onAddSideChat?: (() => void) | undefined;
  readonly onClosePanel?: (() => void) | undefined;
  readonly browserAvailable: boolean;
  readonly terminalAvailable: boolean;
  readonly diffAvailable: boolean;
  readonly filesAvailable: boolean;
  readonly pullRequestAvailable: boolean;
  readonly pullRequestsAvailable: boolean;
  readonly deviceAvailable: boolean;
  readonly sideChatAvailable: boolean;
  readonly sideChatDisabledReason: string | null;
}

const NABLA_UNAVAILABLE_HINTS = {
  files: "Open a project to browse files.",
  diff: "Available for Git repositories.",
  terminal: "Open a project to run a terminal.",
  browser: "Browser preview is unavailable here.",
  sideChat: "Available after the first message.",
  pullRequest: "No pull request on this branch yet.",
  pullRequests: "No linked pull requests yet.",
  device: "Available from a thread.",
} as const;

/** Builds the Nabla-ordered surface actions used by both the launcher and the `+` menu. */
export function buildNablaSurfaceActions(
  props: NablaRightPanelLauncherInput,
): readonly NablaSurfaceAction[] {
  return [
    {
      id: "files",
      group: "workspace",
      label: "Files",
      description: "Browse and inspect workspace files",
      icon: Files,
      shortcut: "F",
      available: props.filesAvailable,
      disabledReason: NABLA_UNAVAILABLE_HINTS.files,
      onClick: props.onAddFiles,
    },
    {
      id: "diff",
      group: "workspace",
      label: "Diff",
      description: "Review branch and turn changes",
      icon: FileDiff,
      shortcut: "D",
      available: props.diffAvailable,
      disabledReason: NABLA_UNAVAILABLE_HINTS.diff,
      onClick: props.onAddDiff,
    },
    {
      id: "terminal",
      group: "workspace",
      label: "Terminal",
      description: "Run shell commands in this workspace",
      icon: TerminalSquare,
      shortcut: "T",
      available: props.terminalAvailable,
      disabledReason: NABLA_UNAVAILABLE_HINTS.terminal,
      onClick: props.onAddTerminal,
    },
    {
      id: "browser",
      group: "workspace",
      label: "Browser",
      description: "Preview web apps and localhost",
      icon: Globe2,
      shortcut: "B",
      available: props.browserAvailable,
      disabledReason: NABLA_UNAVAILABLE_HINTS.browser,
      onClick: props.onAddBrowser,
    },
    ...(props.onAddSideChat
      ? [
          {
            id: "side-chat" as const,
            group: "workspace" as const,
            label: "Side chat",
            description: "Ask a side question while this runs",
            icon: MessagesSquare,
            shortcut: "S",
            available: props.sideChatAvailable && !props.sideChatDisabledReason,
            disabledReason: props.sideChatDisabledReason ?? NABLA_UNAVAILABLE_HINTS.sideChat,
            onClick: props.onAddSideChat,
          },
        ]
      : []),
    {
      id: "pull-request",
      group: "review",
      label: "Pull request",
      description: "Inspect the pull request for this branch",
      icon: PullRequestGlyph.pullRequest,
      shortcut: "P",
      available: props.pullRequestAvailable,
      disabledReason: NABLA_UNAVAILABLE_HINTS.pullRequest,
      onClick: props.onAddPullRequest,
    },
    {
      id: "pull-requests",
      group: "review",
      label: "Linked pull requests",
      description: "View pull requests linked to this thread",
      icon: PullRequestGlyph.link,
      shortcut: "L",
      available: props.pullRequestsAvailable,
      disabledReason: NABLA_UNAVAILABLE_HINTS.pullRequests,
      onClick: props.onAddPullRequests,
    },
    {
      id: "device",
      group: "review",
      label: "Device",
      description: "iOS Simulator or Android Emulator",
      icon: Smartphone,
      shortcut: "M",
      available: props.deviceAvailable,
      disabledReason: NABLA_UNAVAILABLE_HINTS.device,
      onClick: props.onAddDevice,
    },
  ];
}

const GROUPS = [
  { id: "workspace", label: "Workspace" },
  { id: "review", label: "Review & Devices" },
] as const;

const ROW = "flex h-9 w-full items-center gap-3 rounded-lg px-3 text-left text-sm";

function RowContent(props: { readonly action: NablaSurfaceAction; readonly nameClass?: string }) {
  const Icon = props.action.icon;
  return (
    <>
      <Icon className="size-4 shrink-0 text-muted-foreground" />
      <span className={cn("min-w-0 flex-1 truncate", props.nameClass)}>{props.action.label}</span>
      <MenuShortcut>{props.action.shortcut}</MenuShortcut>
    </>
  );
}

/**
 * Nabla's empty right panel: every surface on one quiet row (its icon, its name, its key), in the
 * `+` menu's two groups. What a surface is for, or why it is closed here, is the row's tooltip.
 */
export function NablaRightPanelLauncher(
  props: NablaRightPanelLauncherInput & {
    readonly blockingLayersSelector: string;
    readonly matchShortcutAction: (
      actions: readonly NablaSurfaceAction[],
      event: KeyboardEvent,
    ) => NablaSurfaceAction | null;
    readonly isTypingTarget: (target: Element) => boolean;
  },
) {
  const [highlight, setHighlight] = useState(-1);
  const actions = buildNablaSurfaceActions(props);
  const availableActions = actions.filter((action) => action.available);
  const highlightIndex =
    availableActions.length === 0 ? -1 : Math.min(highlight, availableActions.length - 1);

  const handleShortcut = useEffectEvent((event: KeyboardEvent) => {
    if (!isRuntimeInputEvent(event)) return;
    const action = props.matchShortcutAction(availableActions, event);
    if (!action) return;
    if (document.querySelector(props.blockingLayersSelector)) return;
    const target = event.composedPath()[0] ?? event.target;
    if (target instanceof Element && props.isTypingTarget(target)) return;
    event.preventDefault();
    event.stopPropagation();
    action.onClick();
  });
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- subscribes a capture-phase window keydown listener for surface shortcuts while the launcher is mounted
  useEffect(() => {
    const handler = (event: KeyboardEvent) => handleShortcut(event);
    window.addEventListener("keydown", handler, true);
    return () => window.removeEventListener("keydown", handler, true);
  }, []);

  const handleKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey) return;
    if (event.key === "Escape" && props.onClosePanel) {
      if (document.querySelector(props.blockingLayersSelector)) return;
      event.preventDefault();
      event.stopPropagation();
      props.onClosePanel();
      return;
    }
    if (availableActions.length === 0) return;
    if (event.key === "ArrowDown" || event.key === "ArrowRight") {
      event.preventDefault();
      setHighlight((highlightIndex + 1) % availableActions.length);
      return;
    }
    if (event.key === "ArrowUp" || event.key === "ArrowLeft") {
      event.preventDefault();
      setHighlight(
        highlightIndex === -1
          ? availableActions.length - 1
          : (highlightIndex - 1 + availableActions.length) % availableActions.length,
      );
      return;
    }
    if (event.key === "Enter") {
      if (event.target !== event.currentTarget) return;
      const action = availableActions[highlightIndex];
      if (!action) return;
      event.preventDefault();
      action.onClick();
    }
  };

  return (
    <div
      data-workspace-focus-default
      data-nabla-right-panel-launcher=""
      tabIndex={0}
      onKeyDown={handleKeyDown}
      aria-label="Open a surface"
      data-surface-launcher-keys={availableActions.map((action) => action.shortcut).join("")}
      className="scrollbar-gutter-both flex min-h-0 flex-1 items-center justify-center overflow-y-auto px-5 pb-(--workspace-topbar-height) outline-none"
    >
      <div className="flex w-full max-w-64 flex-col gap-4 py-6">
        {GROUPS.map((group) => (
          <section key={group.id} aria-label={group.label} className="flex flex-col gap-0.5">
            {actions
              .filter((action) => action.group === group.id)
              .map((action) => {
                if (!action.available) {
                  return (
                    <Tooltip key={action.id}>
                      <TooltipTrigger
                        render={
                          <div
                            tabIndex={0}
                            aria-disabled="true"
                            data-nabla-launcher-row={action.id}
                            className={cn(ROW, "cursor-default opacity-50")}
                          />
                        }
                      >
                        <RowContent action={action} />
                      </TooltipTrigger>
                      <TooltipPopup side="left">{action.disabledReason}</TooltipPopup>
                    </Tooltip>
                  );
                }
                const index = availableActions.indexOf(action);
                const profiles = action.id === "browser" ? props.browserProfiles : [];
                return (
                  <div
                    key={action.id}
                    className="relative"
                    onMouseEnter={() => setHighlight(index)}
                    onMouseLeave={() =>
                      setHighlight((current) => (current === index ? -1 : current))
                    }
                  >
                    <Tooltip>
                      <TooltipTrigger
                        render={
                          <button
                            type="button"
                            onClick={action.onClick}
                            data-nabla-launcher-row={action.id}
                            className={cn(
                              ROW,
                              "cursor-pointer text-foreground focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
                              highlightIndex === index && "bg-accent",
                            )}
                          />
                        }
                      >
                        <RowContent action={action} nameClass={cn(profiles.length > 1 && "pe-7")} />
                      </TooltipTrigger>
                      <TooltipPopup side="left">{action.description}</TooltipPopup>
                    </Tooltip>
                    {profiles.length > 1 ? (
                      <Menu>
                        <MenuTrigger
                          render={
                            <Button
                              aria-label="Open browser in a profile"
                              className="absolute top-1/2 right-8 -translate-y-1/2"
                              size="icon-xs"
                              variant="ghost-muted"
                            />
                          }
                        >
                          <ChevronDown className="size-3.5" />
                        </MenuTrigger>
                        <MenuPopup align="end" side="bottom" sideOffset={6} className="max-w-56">
                          {profiles.map((profile) => (
                            <MenuItem
                              key={profile.id}
                              onClick={() => props.onAddBrowserInProfile(profile.id)}
                            >
                              <span className="min-w-0 truncate">{profile.name}</span>
                            </MenuItem>
                          ))}
                        </MenuPopup>
                      </Menu>
                    ) : null}
                  </div>
                );
              })}
          </section>
        ))}
      </div>
    </div>
  );
}
