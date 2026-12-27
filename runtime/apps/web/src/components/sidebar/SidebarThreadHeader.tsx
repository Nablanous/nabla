import {
  FolderPlusIcon,
  MonitorSmartphoneIcon,
  SearchIcon,
  SquarePenIcon,
  XIcon,
} from "lucide-react";
import {
  useRef,
  useState,
  type ComponentProps,
  type KeyboardEvent as ReactKeyboardEvent,
  type MouseEvent as ReactMouseEvent,
  type ReactNode,
  type RefObject,
} from "react";

import { isElectron } from "~/env";
import { cn } from "~/lib/utils";
import { openInNabla } from "~/nabla/nablaOpen";
import { useNablaEmbedded } from "~/nabla/nablaEmbedded";
import "~/nabla/nablaSidebar.css";
import { Button } from "../ui/button";
import { SidebarInput, SidebarMenuButton } from "../ui/sidebar";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../ui/tooltip";

export interface SidebarThreadHeaderProps {
  /** Starts the row: the sidebar toggle and, in Electron, history navigation. */
  leadingControls?: ReactNode;
  hasProjects: boolean;
  hasActiveProjectScope?: boolean;
  projectScope: ReactNode;
  onNewProject: () => void;
  onNewThread: (event: ReactMouseEvent) => void;
  newThreadDisabled: boolean;
  newThreadShortcutLabel: string | null | undefined;
  newThreadInProjectShortcutLabel: string | null | undefined;
  showNewThreadInProjectHint: boolean;
  searchInputRef: RefObject<HTMLInputElement | null>;
  searchQuery: string;
  onSearchQueryChange: (value: string) => void;
  onSearchKeyDown: (event: ReactKeyboardEvent<HTMLInputElement>) => void;
  isSearching: boolean;
  searchResultCount: number;
  activeSearchResultIndex: number;
  onClearSearch: () => void;
}

export function SidebarThreadHeader({
  leadingControls,
  hasProjects,
  hasActiveProjectScope = false,
  projectScope,
  onNewProject,
  onNewThread,
  newThreadDisabled,
  newThreadShortcutLabel,
  newThreadInProjectShortcutLabel,
  showNewThreadInProjectHint,
  searchInputRef,
  searchQuery,
  onSearchQueryChange,
  onSearchKeyDown,
  isSearching,
  searchResultCount,
  activeSearchResultIndex,
  onClearSearch,
}: SidebarThreadHeaderProps) {
  const resultsVisible = isSearching && searchResultCount > 0;
  // Shrinking results can remove the active option; never leave aria-activedescendant pointing at it.
  const activeResultExists = resultsVisible && activeSearchResultIndex < searchResultCount;
  const newThreadLabel = newThreadShortcutLabel
    ? `New thread (${newThreadShortcutLabel})`
    : "New thread";
  const insideNabla = useNablaEmbedded();
  const [searchOpen, setSearchOpen] = useState(false);
  const focusSearchTriggerRef = useRef(false);
  const searchExpanded = searchOpen || isSearching;
  const attachSearchTrigger = (node: HTMLButtonElement | null) => {
    if (node === null || !focusSearchTriggerRef.current) return;
    focusSearchTriggerRef.current = false;
    node.focus();
  };

  if (insideNabla) {
    return (
      // Nabla (DE2): quiet header — bold "Chats" title, compact search toggle + new thread action,
      // and project filter/create controls tucked quietly until hovered, focused, or active.
      <div
        data-nabla-sidebar-header=""
        className={cn(
          "flex h-[calc(var(--workspace-topbar-height)-2*var(--sidebar-content-inset))] items-center gap-1",
          isElectron && "drag-region",
        )}
      >
        {leadingControls}
        {/* Keep the combobox mounted in one stable slot so focus and keyboard shortcuts never lose it. */}
        <div
          data-testid={searchExpanded ? "nabla-sidebar-search" : undefined}
          data-nabla-sidebar-search={searchExpanded ? "" : undefined}
          className={
            searchExpanded
              ? "flex min-w-0 flex-1 items-center gap-1.5 px-2 text-xs text-sidebar-muted-foreground focus-within:text-sidebar-foreground focus-within:ring-1 focus-within:ring-inset focus-within:ring-ring/70"
              : "sr-only"
          }
        >
          <SearchIcon aria-hidden className="size-3.5 shrink-0 text-sidebar-muted-foreground" />
          <SidebarInput
            ref={searchInputRef}
            nativeInput
            type="search"
            value={searchQuery}
            tabIndex={searchExpanded ? undefined : -1}
            onFocus={() => {
              if (!searchOpen) setSearchOpen(true);
            }}
            onChange={(event) => onSearchQueryChange(event.currentTarget.value)}
            onKeyDown={(event) => {
              if (event.key === "Escape") {
                if (isSearching) {
                  onSearchKeyDown(event);
                  return;
                }
                event.preventDefault();
                focusSearchTriggerRef.current = true;
                setSearchOpen(false);
                return;
              }
              onSearchKeyDown(event);
            }}
            placeholder="Search chats…"
            aria-label="Search threads"
            role="combobox"
            aria-autocomplete="list"
            aria-expanded={resultsVisible}
            aria-controls={resultsVisible ? "sidebar-thread-search-results" : undefined}
            aria-activedescendant={
              activeResultExists
                ? `sidebar-thread-search-result-${activeSearchResultIndex}`
                : undefined
            }
            className="min-w-0 flex-1"
          />
          {searchExpanded ? (
            isSearching ? (
              <Button
                type="button"
                size="icon-micro"
                variant="ghost-muted"
                className="shrink-0"
                aria-label="Clear thread search"
                onClick={() => {
                  onClearSearch();
                  searchInputRef.current?.focus();
                }}
              >
                <XIcon className="size-3" />
              </Button>
            ) : (
              <Button
                type="button"
                size="icon-micro"
                variant="ghost-muted"
                className="shrink-0"
                aria-label="Close search"
                onClick={() => {
                  focusSearchTriggerRef.current = true;
                  setSearchOpen(false);
                }}
              >
                <XIcon className="size-3" />
              </Button>
            )
          ) : null}
        </div>
        {searchExpanded ? null : (
          <>
            <span
              data-testid="nabla-sidebar-title"
              data-nabla-sidebar-title=""
              className="min-w-0 flex-1 truncate px-1 select-none"
            >
              Chats
            </span>
            <div data-nabla-header-actions="" className="flex shrink-0 items-center gap-0.5">
              <div
                data-testid="nabla-header-secondary"
                data-nabla-header-secondary=""
                data-filter-active={hasActiveProjectScope ? "true" : undefined}
                className="flex shrink-0 items-center"
              >
                {hasProjects ? (
                  <>
                    {projectScope}
                    {/* Nabla: inside its Chat tab, Nabla's own dialog creates the project. */}
                    <SidebarHeaderIconButton
                      label="Create project"
                      onClick={() => openInNabla({ place: "workspace", action: "create-project" })}
                    >
                      <FolderPlusIcon className="size-3.5" />
                    </SidebarHeaderIconButton>
                  </>
                ) : null}
                <SidebarHeaderIconButton
                  label="Connect devices"
                  onClick={() => openInNabla({ place: "settings", section: "connect" })}
                >
                  <MonitorSmartphoneIcon className="size-3.5" />
                </SidebarHeaderIconButton>
              </div>
              <SidebarHeaderIconButton
                ref={attachSearchTrigger}
                label="Search chats"
                onClick={() => {
                  setSearchOpen(true);
                  searchInputRef.current?.focus();
                }}
              >
                <SearchIcon className="size-3.5" />
              </SidebarHeaderIconButton>
              <SidebarHeaderIconButton
                label="New thread"
                tooltip={
                  showNewThreadInProjectHint ? (
                    <span className="flex flex-col gap-0.5">
                      <span>{newThreadLabel}</span>
                      <span className="text-muted-foreground">
                        New thread in current project: Shift+click
                        {newThreadInProjectShortcutLabel
                          ? ` (${newThreadInProjectShortcutLabel})`
                          : ""}
                      </span>
                    </span>
                  ) : (
                    newThreadLabel
                  )
                }
                disabled={newThreadDisabled}
                onClick={onNewThread}
              >
                <SquarePenIcon className="size-3.5" />
              </SidebarHeaderIconButton>
            </div>
          </>
        )}
      </div>
    );
  }

  return (
    // The sidebar's first row: with its group's inset, as tall as the main area's top bar.
    <div
      className={cn(
        "flex h-[calc(var(--workspace-topbar-height)-2*var(--sidebar-content-inset))] items-center gap-1",
        isElectron && "drag-region",
      )}
    >
      {leadingControls}
      <div className="flex h-8 min-w-0 flex-1 items-center gap-2 rounded-md px-2 py-1.5 text-sm font-medium text-sidebar-muted-foreground [-webkit-app-region:no-drag] hover:bg-sidebar-row-hover hover:text-sidebar-foreground focus-within:bg-sidebar-row-hover focus-within:text-sidebar-foreground focus-within:ring-1 focus-within:ring-inset focus-within:ring-ring/70">
        <SearchIcon className="size-4 shrink-0 text-(--sidebar-icon-color)" />
        <SidebarInput
          ref={searchInputRef}
          nativeInput
          type="search"
          value={searchQuery}
          onChange={(event) => onSearchQueryChange(event.currentTarget.value)}
          onKeyDown={onSearchKeyDown}
          placeholder="Search"
          aria-label="Search threads"
          role="combobox"
          aria-autocomplete="list"
          aria-expanded={resultsVisible}
          aria-controls={resultsVisible ? "sidebar-thread-search-results" : undefined}
          aria-activedescendant={
            activeResultExists
              ? `sidebar-thread-search-result-${activeSearchResultIndex}`
              : undefined
          }
          className="min-w-0 flex-1"
        />
        {isSearching ? (
          <Button
            type="button"
            size="icon-micro"
            variant="ghost-muted"
            className="shrink-0"
            aria-label="Clear thread search"
            onClick={() => {
              onClearSearch();
              searchInputRef.current?.focus();
            }}
          >
            <XIcon className="size-3" />
          </Button>
        ) : null}
      </div>
      <div className="flex shrink-0 items-center">
        {hasProjects ? (
          <>
            {projectScope}
            {/* Nabla: inside its Chat tab, Nabla's own dialog creates the project. */}
            {insideNabla ? (
              <SidebarHeaderIconButton
                label="Create project"
                onClick={() => openInNabla({ place: "workspace", action: "create-project" })}
              >
                <FolderPlusIcon />
              </SidebarHeaderIconButton>
            ) : (
              <SidebarHeaderIconButton label="Add project" onClick={onNewProject}>
                <FolderPlusIcon />
              </SidebarHeaderIconButton>
            )}
          </>
        ) : null}
        <SidebarHeaderIconButton
          label="New thread"
          tooltip={
            showNewThreadInProjectHint ? (
              <span className="flex flex-col gap-0.5">
                <span>{newThreadLabel}</span>
                <span className="text-muted-foreground">
                  New thread in current project: Shift+click
                  {newThreadInProjectShortcutLabel ? ` (${newThreadInProjectShortcutLabel})` : ""}
                </span>
              </span>
            ) : (
              newThreadLabel
            )
          }
          disabled={newThreadDisabled}
          onClick={onNewThread}
        >
          <SquarePenIcon />
        </SidebarHeaderIconButton>
      </div>
    </div>
  );
}

export function SidebarHeaderIconButton({
  label,
  tooltip = label,
  className,
  children,
  ...rest
}: {
  label: string;
  tooltip?: ReactNode;
  className?: string | undefined;
  children?: ReactNode;
} & Omit<
  ComponentProps<typeof SidebarMenuButton>,
  "children" | "className" | "tooltip" | "isActive" | "aria-label"
>) {
  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <SidebarMenuButton
            size="icon"
            type="button"
            aria-label={label}
            {...rest}
            className={cn("relative size-7 shrink-0", className)}
          />
        }
      >
        {children}
        <span
          aria-hidden
          className="pointer-events-none absolute left-1/2 top-1/2 size-[max(100%,3rem)] -translate-1/2 pointer-fine:hidden"
        />
      </TooltipTrigger>
      <TooltipPopup side="top">{tooltip}</TooltipPopup>
    </Tooltip>
  );
}
