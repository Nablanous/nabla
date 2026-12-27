import { useAtomValue } from "@effect/atom-react";
import type { EnvironmentId } from "@nabla-engine/contracts";
import { PinIcon, PlusIcon, ScaleIcon, SettingsIcon } from "lucide-react";
import { memo, useState } from "react";

import { updateClientSettings, useClientSettings } from "../hooks/useSettings";
import { shortcutLabelForCommand } from "../keybindings";
import { cn } from "../lib/utils";
import { useNablaEmbedded } from "../nabla/nablaEmbedded";
import { readNablaHost } from "../nabla/native/host";
import { primaryServerKeybindingsAtom } from "../state/server";
import type { EnvironmentOption } from "./BranchToolbar.logic";
import { ComposerContextLabel } from "./ComposerContextLabel";
import { EnvironmentMachineIcon } from "./EnvironmentMachineIcon";
import { useComposerMenuProps } from "./chat/composerEventScope";
import { Popover, PopoverPopup, PopoverTrigger } from "./ui/popover";
import { Tooltip, TooltipPopup, TooltipTrigger } from "./ui/tooltip";

interface BranchToolbarEnvironmentSelectorProps {
  autoEnvironmentLabel?: string | undefined;
  onAutoEnvironment?: (() => void) | undefined;
  envLocked: boolean;
  environmentId: EnvironmentId;
  availableEnvironments: readonly EnvironmentOption[];
  onEnvironmentChange?: (environmentId: EnvironmentId) => void;
  onAddToMachine?: (() => void) | undefined;
  /** Stands on its own directly below the composer. */
  standalone?: boolean;
}

const ROW =
  "flex h-8 w-full items-center gap-2.5 rounded-lg px-2 text-left text-sm transition-colors";
const rowTone = (selected: boolean) =>
  selected ? "bg-accent text-foreground" : "text-foreground/85 hover:bg-accent/60";

export const BranchToolbarEnvironmentSelector = memo(function BranchToolbarEnvironmentSelector({
  autoEnvironmentLabel,
  onAutoEnvironment,
  envLocked,
  environmentId,
  availableEnvironments,
  onEnvironmentChange,
  onAddToMachine,
  standalone = false,
}: BranchToolbarEnvironmentSelectorProps) {
  const [open, setOpen] = useState(false);
  const insideNabla = useNablaEmbedded();
  const composerFloatingLayerProps = useComposerMenuProps();
  const pinnedEnvironmentId = useClientSettings((settings) => settings.pinnedEnvironmentId);
  const shortcutLabel = shortcutLabelForCommand(
    useAtomValue(primaryServerKeybindingsAtom),
    "composer.host",
  );
  const activeEnvironment =
    availableEnvironments.find((env) => env.environmentId === environmentId) ?? null;
  const activeLabel = autoEnvironmentLabel ?? activeEnvironment?.label ?? "Run on";
  const canOpenSettingsConnect = insideNabla && readNablaHost() !== null;
  const canInteract =
    !envLocked &&
    (onEnvironmentChange !== undefined ||
      onAddToMachine !== undefined ||
      availableEnvironments.length > 0 ||
      canOpenSettingsConnect);

  const togglePin = (targetId: EnvironmentId) => {
    const nextPinned = pinnedEnvironmentId === targetId ? null : targetId;
    void updateClientSettings({ pinnedEnvironmentId: nextPinned });
  };

  const triggerClasses = standalone
    ? "inline-flex h-7 max-w-[16rem] min-w-0 items-center gap-1.5 rounded-lg px-2.5 text-xs font-normal text-muted-foreground transition-colors hover:bg-accent hover:text-foreground data-popup-open:bg-accent data-popup-open:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
    : "relative inline-flex h-7 min-w-0 max-w-full shrink-0 cursor-pointer items-center justify-center gap-1.5 whitespace-nowrap rounded-(--control-radius) border border-transparent px-1.75 font-normal text-foreground/70 text-sm outline-none hover:bg-accent hover:text-foreground data-popup-open:bg-accent dark:text-muted-foreground sm:h-6 sm:text-xs";

  if (!canInteract) {
    const lockedRow = (
      <span
        className={cn(
          standalone
            ? "inline-flex h-7 max-w-[16rem] min-w-0 items-center gap-1.5 px-2.5 text-xs font-normal text-muted-foreground/80"
            : "inline-flex h-7 min-w-0 max-w-full items-center gap-1.5 border border-transparent px-1.75 font-normal text-muted-foreground/70 text-sm sm:h-6 sm:text-xs",
        )}
        data-composer-context-control
        data-testid="composer-host-pill"
      >
        <EnvironmentMachineIcon
          kind={activeEnvironment?.machine ?? "server"}
          className="size-3.5 shrink-0"
        />
        <ComposerContextLabel>{activeLabel}</ComposerContextLabel>
      </span>
    );
    return (
      <Tooltip>
        <TooltipTrigger render={lockedRow} />
        <TooltipPopup>{activeLabel}</TooltipPopup>
      </Tooltip>
    );
  }

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <Tooltip>
        <TooltipTrigger
          render={
            <PopoverTrigger
              render={
                <button
                  type="button"
                  className={cn(triggerClasses, "cursor-pointer")}
                  aria-label={`Run on: ${activeLabel}`}
                  data-composer-shortcut="composer.host"
                  data-composer-context-control
                  data-testid="composer-host-pill"
                />
              }
            >
              {autoEnvironmentLabel ? (
                <ScaleIcon className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
              ) : (
                <EnvironmentMachineIcon
                  kind={activeEnvironment?.machine ?? "server"}
                  className="size-3.5 shrink-0 text-muted-foreground"
                />
              )}
              <ComposerContextLabel>{activeLabel}</ComposerContextLabel>
            </PopoverTrigger>
          }
        />
        <TooltipPopup>
          {activeLabel}
          {shortcutLabel ? ` · ${shortcutLabel}` : null}
        </TooltipPopup>
      </Tooltip>
      <PopoverPopup
        align="start"
        side="bottom"
        sideOffset={6}
        padding="none"
        width="sm"
        data-testid="composer-host-menu"
        {...composerFloatingLayerProps}
      >
        <div className="flex flex-col gap-0.5 p-1.5">
          <div className="flex flex-col gap-0.5" role="listbox" aria-label="Run on">
            {onAutoEnvironment ? (
              <button
                type="button"
                role="option"
                aria-selected={Boolean(autoEnvironmentLabel)}
                className={cn(ROW, "cursor-pointer", rowTone(Boolean(autoEnvironmentLabel)))}
                onClick={() => {
                  onAutoEnvironment();
                  setOpen(false);
                }}
              >
                <ScaleIcon className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                <span className="min-w-0 flex-1 truncate">
                  {autoEnvironmentLabel ?? "Auto balance"}
                </span>
              </button>
            ) : null}
            {availableEnvironments.map((env) => {
              const isSelected = !autoEnvironmentLabel && env.environmentId === environmentId;
              const isPinned = pinnedEnvironmentId === env.environmentId || Boolean(env.isPinned);
              const canSelect =
                onEnvironmentChange !== undefined || env.environmentId === environmentId;
              return (
                <div
                  key={env.environmentId}
                  className={cn("group/host-row", ROW, rowTone(isSelected))}
                  data-testid={`composer-host-option-${env.environmentId}`}
                >
                  <button
                    type="button"
                    role="option"
                    aria-selected={isSelected}
                    disabled={!canSelect}
                    className={cn(
                      "flex h-full min-w-0 flex-1 items-center gap-2.5 text-left outline-none",
                      canSelect ? "cursor-pointer" : "cursor-default opacity-64",
                    )}
                    onClick={() => {
                      if (onEnvironmentChange && env.environmentId !== environmentId) {
                        onEnvironmentChange(env.environmentId);
                      }
                      setOpen(false);
                    }}
                  >
                    <EnvironmentMachineIcon
                      kind={env.machine}
                      className="size-4 shrink-0 text-muted-foreground"
                    />
                    <span className="min-w-0 flex-1 truncate">{env.label}</span>
                  </button>
                  <Tooltip>
                    <TooltipTrigger
                      render={
                        <button
                          type="button"
                          aria-label={
                            isPinned ? `Unpin ${env.label}` : `Pin ${env.label} as default`
                          }
                          aria-pressed={isPinned}
                          data-testid={`composer-host-pin-${env.environmentId}`}
                          className={cn(
                            "inline-flex size-6 shrink-0 cursor-pointer items-center justify-center rounded-md transition-opacity",
                            isPinned
                              ? "text-foreground/85 opacity-100"
                              : "text-muted-foreground opacity-0 group-hover/host-row:opacity-75 hover:!opacity-100 focus-visible:opacity-100",
                          )}
                          onClick={() => togglePin(env.environmentId)}
                        />
                      }
                    >
                      <PinIcon
                        className={cn("size-3.5", isPinned && "fill-current")}
                        aria-hidden="true"
                      />
                    </TooltipTrigger>
                    <TooltipPopup side="right">
                      {isPinned ? "New threads start here" : "Start new threads here"}
                    </TooltipPopup>
                  </Tooltip>
                </div>
              );
            })}
          </div>
          {onAddToMachine || canOpenSettingsConnect ? (
            <div aria-hidden="true" className="mx-2 my-1 h-px bg-border/70" />
          ) : null}
          {onAddToMachine ? (
            <button
              type="button"
              className={cn(ROW, "cursor-pointer", rowTone(false))}
              onClick={() => {
                setOpen(false);
                onAddToMachine();
              }}
            >
              <PlusIcon aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
              <span className="min-w-0 flex-1 truncate">Add to another machine</span>
            </button>
          ) : null}
          {canOpenSettingsConnect ? (
            <button
              type="button"
              className={cn(ROW, "cursor-pointer", rowTone(false))}
              data-testid="composer-host-manage"
              onClick={() => {
                setOpen(false);
                readNablaHost()?.openPlace({ place: "settings", section: "connect" });
              }}
            >
              <SettingsIcon aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
              <span className="min-w-0 flex-1 truncate">Manage computers…</span>
            </button>
          ) : null}
        </div>
      </PopoverPopup>
    </Popover>
  );
});
