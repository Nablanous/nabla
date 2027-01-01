import { Toolbar } from "@base-ui/react/toolbar";
import { type ProviderInstanceId } from "@nabla-engine/contracts";
import { memo, useLayoutEffect, useRef, useState } from "react";
import { ChevronRightIcon, StarIcon } from "lucide-react";
import { ProviderInstanceIcon } from "./ProviderInstanceIcon";
import { Badge } from "../ui/badge";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../ui/tooltip";
import { cn } from "~/lib/utils";
import { useNowMinute } from "../../hooks/useNowMinute";
import { usePrimarySettings } from "../../hooks/useSettings";
import {
  isProviderInstancePickerReady,
  shouldShowInstanceBadge,
  type ProviderInstanceEntry,
} from "../../providerInstances";
import { activeClosed, describeAccountClosed } from "../../nabla/accountClosed";
import {
  modelPickerInstanceEntries,
  NABLA_AGENTS_TAB,
  type PickerTab,
} from "../../nabla/agentPicker.logic";
import { NablaAgentsTabButton } from "../../nabla/NablaAgentsTabButton";
import { NablaSignInRow } from "../../nabla/NablaSignInRow";
import type { NablaSignIn } from "../../nabla/nablaSignIns";
import { useNablaEmbedded } from "../../nabla/nablaEmbedded";
import { openInNabla } from "../../nabla/nablaOpen";

function describeUnavailableInstance(entry: ProviderInstanceEntry): string {
  const label = entry.displayName;
  // An unavailable instance (a driver this build lacks or the policy leaves out) says why instead.
  if ((!entry.enabled && entry.isAvailable) || entry.status === "disabled") {
    return `${label}: Disabled in settings.`;
  }
  if (entry.status === "ready" && entry.isAvailable) {
    return label;
  }
  const kind =
    entry.status === "error" ? "Unavailable" : entry.status === "warning" ? "Limited" : "Not ready";
  const msg = entry.snapshot.message?.trim();
  return msg ? `${label}: ${kind}. ${msg}` : `${label}: ${kind}.`;
}

const PICKER_TOOLTIP_SIDE = "left" as const;
const PICKER_TOOLTIP_SIDE_OFFSET = 8;

export const ModelPickerSidebar = memo(function ModelPickerSidebar(props: {
  selectedInstanceId: ProviderInstanceId | PickerTab;
  onSelectInstance: (instanceId: ProviderInstanceId | PickerTab) => void;
  onFocusSearch: () => void;
  onRequestClose?: (() => void) | undefined;
  instanceEntries: ReadonlyArray<ProviderInstanceEntry>;
  showFavorites?: boolean;
  /** Nabla: the Agents tab's button, right after Favorites. */
  showAgents?: boolean;
  /** Nabla: this computer's programs that wait for their sign-in, after the providers. */
  signIns?: ReadonlyArray<NablaSignIn>;
  disabledInstanceIds?: ReadonlySet<ProviderInstanceId>;
  selectableUnavailableInstanceIds?: ReadonlySet<ProviderInstanceId>;
  getDisabledInstanceTooltip?: (entry: ProviderInstanceEntry) => string;
}) {
  const insideNabla = useNablaEmbedded();
  const nowMinute = useNowMinute();
  const now = Date.parse(`${nowMinute}:00Z`);
  const timestampFormat = usePrimarySettings((settings) => settings.timestampFormat);
  const handleSelect = (instanceId: ProviderInstanceId | PickerTab) => {
    props.onSelectInstance(instanceId);
  };
  const showFavorites = props.showFavorites ?? true;
  const [hoveredInstanceId, setHoveredInstanceId] = useState<ProviderInstanceId | null>(null);
  const sidebarContentRef = useRef<HTMLDivElement>(null);
  const [selectedIndicatorTop, setSelectedIndicatorTop] = useState<number | null>(null);
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- reads the selected provider item's DOM offset to position the selection indicator
  useLayoutEffect(() => {
    if (insideNabla) return;
    const content = sidebarContentRef.current;
    if (!content) {
      return;
    }
    const selectedItem = Array.from(
      content.querySelectorAll<HTMLElement>("[data-model-picker-provider]"),
    ).find((item) => item.dataset.modelPickerProvider === props.selectedInstanceId);
    if (!selectedItem) {
      setSelectedIndicatorTop(null);
      return;
    }
    setSelectedIndicatorTop(selectedItem.offsetTop + selectedItem.offsetHeight / 2 - 10);
  }, [
    // oxlint-disable-next-line react/exhaustive-effect-dependencies -- Adding, removing or reordering providers moves the selected item, so the indicator re-measures.
    props.instanceEntries,
    props.selectedInstanceId,
    showFavorites,
    props.showAgents,
    insideNabla,
  ]);

  return (
    <Toolbar.Root
      className={
        insideNabla
          ? "flex w-36 shrink-0 flex-col overflow-hidden bg-sidebar sm:w-max sm:max-w-52 sm:min-w-36"
          : "w-11 shrink-0 overflow-hidden bg-muted/30"
      }
      data-model-picker-sidebar="true"
      data-nabla-picker-sidebar={insideNabla ? "true" : undefined}
      aria-label="Providers"
      orientation="vertical"
      onKeyDown={(event) => {
        if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
        if (event.key === "ArrowRight") {
          event.preventDefault();
          props.onFocusSearch();
          return;
        }
      }}
    >
      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain [-ms-overflow-style:none] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        <div
          ref={sidebarContentRef}
          className={
            insideNabla
              ? "relative flex min-h-full flex-col gap-0.5 p-1.5"
              : "relative flex min-h-full flex-col gap-1 p-1"
          }
        >
          {!insideNabla && selectedIndicatorTop !== null ? (
            <div
              data-model-picker-selected-indicator="true"
              className="pointer-events-none absolute right-1 z-10 h-5 w-0.75 rounded-full bg-primary transition-[top] duration-200 ease-out"
              style={{ top: selectedIndicatorTop }}
            />
          ) : null}
          {showFavorites ? (
            <>
              <div className="relative w-full" data-model-picker-provider="favorites">
                {insideNabla ? (
                  <Toolbar.Button
                    className={cn(
                      "relative isolate flex h-7 w-full cursor-pointer items-center gap-2 rounded-md px-2 text-left text-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset",
                      props.selectedInstanceId === "favorites"
                        ? "bg-sidebar-row-selected font-medium text-foreground"
                        : "text-muted-foreground hover:bg-accent hover:text-foreground",
                    )}
                    onClick={() => handleSelect("favorites")}
                    type="button"
                    aria-label="Favorites"
                    aria-pressed={props.selectedInstanceId === "favorites"}
                  >
                    <StarIcon className="size-3.5 shrink-0 fill-current" aria-hidden />
                    <span className="min-w-0 flex-1 truncate">Favorites</span>
                  </Toolbar.Button>
                ) : (
                  <Tooltip>
                    <TooltipTrigger
                      render={
                        <Toolbar.Button
                          className={cn(
                            "relative isolate flex w-full cursor-pointer aspect-square items-center justify-center rounded-md transition-colors hover:bg-foreground/10 focus-visible:bg-foreground/10 focus-visible:outline-none",
                          )}
                          onClick={() => handleSelect("favorites")}
                          type="button"
                          aria-label="Favorites"
                          aria-pressed={props.selectedInstanceId === "favorites"}
                        >
                          <StarIcon className="size-5 fill-current shrink-0" aria-hidden />
                        </Toolbar.Button>
                      }
                    />
                    <TooltipPopup
                      side={PICKER_TOOLTIP_SIDE}
                      sideOffset={PICKER_TOOLTIP_SIDE_OFFSET}
                      align="center"
                    >
                      Favorites
                    </TooltipPopup>
                  </Tooltip>
                )}
              </div>
              {!insideNabla || !props.showAgents ? (
                <div
                  className={
                    insideNabla ? "my-1 border-b border-border" : "border-b border-border/70"
                  }
                  aria-hidden="true"
                />
              ) : null}
            </>
          ) : null}
          {props.showAgents ? (
            <>
              <NablaAgentsTabButton
                selected={props.selectedInstanceId === NABLA_AGENTS_TAB}
                labeled={insideNabla}
                onSelect={() => handleSelect(NABLA_AGENTS_TAB)}
              />
              <div
                className={
                  insideNabla ? "my-1 border-b border-border" : "border-b border-border/70"
                }
                aria-hidden="true"
              />
            </>
          ) : null}

          {/* Nabla: agents are listed on the Agents tab, never with the providers. */}
          {modelPickerInstanceEntries(props.instanceEntries, null).map((entry) => {
            // Nabla: its sign-in row below stands for a provider that waits for one.
            if (props.signIns?.some((signIn) => signIn.instanceId === entry.instanceId))
              return null;
            const isUnavailable = !isProviderInstancePickerReady(entry);
            const isContextDisabled = props.disabledInstanceIds?.has(entry.instanceId) ?? false;
            const unavailableSelectionIsReachable =
              props.selectableUnavailableInstanceIds?.has(entry.instanceId) ?? false;
            const isDisabled =
              (isUnavailable && !unavailableSelectionIsReachable) || isContextDisabled;
            const isSelected = props.selectedInstanceId === entry.instanceId;
            const isHovered = hoveredInstanceId === entry.instanceId;
            const showInstanceBadge = shouldShowInstanceBadge(entry, props.instanceEntries);
            const closed = !isUnavailable ? activeClosed(entry.snapshot.closed, now) : null;
            const closedInfo = closed ? describeAccountClosed(closed, timestampFormat, now) : null;

            const tooltip = isUnavailable
              ? describeUnavailableInstance(entry)
              : isContextDisabled
                ? (props.getDisabledInstanceTooltip?.(entry) ?? entry.displayName)
                : closedInfo !== null
                  ? `${entry.displayName}: ${closedInfo.summary}`
                  : entry.displayName;

            const button = (
              <Toolbar.Button
                className={
                  insideNabla
                    ? cn(
                        "relative isolate flex w-full cursor-pointer items-center gap-2 rounded-md px-2 text-left text-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset",
                        closedInfo !== null ? "py-1" : "h-7",
                        isSelected
                          ? "bg-sidebar-row-selected font-medium text-foreground"
                          : "text-muted-foreground hover:bg-accent hover:text-foreground",
                        isDisabled && "cursor-not-allowed opacity-50 hover:bg-transparent",
                      )
                    : cn(
                        "relative isolate flex w-full cursor-pointer aspect-square items-center justify-center rounded-md transition-colors hover:bg-foreground/10 focus-visible:bg-foreground/10 focus-visible:outline-none",
                        isDisabled && "opacity-50 cursor-not-allowed hover:bg-transparent",
                      )
                }
                data-provider-accent-color={entry.accentColor}
                onClick={() => !isDisabled && handleSelect(entry.instanceId)}
                onMouseEnter={() => setHoveredInstanceId(entry.instanceId)}
                onMouseLeave={() =>
                  setHoveredInstanceId((current) => (current === entry.instanceId ? null : current))
                }
                onFocus={() => setHoveredInstanceId(entry.instanceId)}
                onBlur={() =>
                  setHoveredInstanceId((current) => (current === entry.instanceId ? null : current))
                }
                disabled={isDisabled}
                focusableWhenDisabled={!isDisabled}
                aria-pressed={isSelected}
                type="button"
                aria-label={
                  isUnavailable || isContextDisabled || closedInfo !== null
                    ? tooltip
                    : entry.displayName
                }
              >
                <ProviderInstanceIcon
                  driverKind={entry.driverKind}
                  displayName={entry.displayName}
                  accentColor={entry.accentColor}
                  acpRegistryAgentId={entry.acpRegistryAgentId}
                  acpRegistryIconUrl={entry.acpRegistryIconUrl}
                  showBadge={showInstanceBadge}
                  className={insideNabla ? "z-30 size-4 shrink-0" : "size-6 z-30"}
                  iconClassName={insideNabla ? "size-4" : "size-5"}
                  indicatorBackground={
                    insideNabla
                      ? isSelected
                        ? "var(--sidebar-accent)"
                        : isHovered && !isDisabled
                          ? "var(--accent)"
                          : "var(--sidebar)"
                      : isHovered && !isDisabled
                        ? "var(--muted)"
                        : isSelected
                          ? "var(--background)"
                          : "color-mix(in oklab, var(--muted) 30%, transparent)"
                  }
                  {...(entry.accentColor ? { badgeClassName: "h-3 min-w-3 px-0.5 text-5xs" } : {})}
                />
                {insideNabla ? (
                  <span className="flex min-w-0 flex-1 flex-col">
                    <span className="truncate leading-snug">{entry.displayName}</span>
                    {closedInfo !== null ? (
                      <span className="mt-0.5 flex min-w-0">
                        <Badge
                          variant={closedInfo.tone}
                          size="sm"
                          data-nabla-account-closed={closedInfo.kind}
                        >
                          {closedInfo.label}
                        </Badge>
                      </span>
                    ) : null}
                  </span>
                ) : null}
              </Toolbar.Button>
            );

            const trigger = isDisabled ? (
              <span className="relative block w-full">{button}</span>
            ) : (
              button
            );

            return (
              <div
                key={entry.instanceId}
                className="relative w-full"
                data-model-picker-provider={entry.instanceId}
              >
                {insideNabla && !isUnavailable && !isContextDisabled && closedInfo === null ? (
                  trigger
                ) : (
                  <Tooltip>
                    <TooltipTrigger render={trigger} />
                    <TooltipPopup
                      side={PICKER_TOOLTIP_SIDE}
                      sideOffset={PICKER_TOOLTIP_SIDE_OFFSET}
                      align="center"
                    >
                      {tooltip}
                    </TooltipPopup>
                  </Tooltip>
                )}
              </div>
            );
          })}
          {props.signIns?.map((signIn) => (
            <NablaSignInRow
              key={signIn.agentId}
              signIn={signIn}
              onRequestClose={props.onRequestClose}
            />
          ))}
        </div>
      </div>
      {insideNabla ? (
        <div className="shrink-0 border-t border-border p-1.5">
          <button
            type="button"
            data-nabla-manage-agents="true"
            onClick={() => {
              props.onRequestClose?.();
              openInNabla({ place: "agents" });
            }}
            className="flex h-7 w-full cursor-pointer items-center gap-1.5 rounded-md px-2 text-left text-xs text-muted-foreground transition-colors hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset"
          >
            <ChevronRightIcon className="size-3 shrink-0" aria-hidden="true" />
            <span className="min-w-0 flex-1 truncate">Manage agents</span>
          </button>
        </div>
      ) : null}
    </Toolbar.Root>
  );
});
