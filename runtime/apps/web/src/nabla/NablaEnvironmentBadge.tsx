import type { EnvironmentId, EnvironmentMachineKind } from "@nabla-engine/contracts";
import { PlusIcon } from "lucide-react";
import { memo } from "react";

import { EnvironmentMachineIcon } from "../components/EnvironmentMachineIcon";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../components/ui/tooltip";
import { cn } from "../lib/utils";

export interface NablaEnvironmentBadgeProps {
  readonly label: string | null;
  readonly machine: EnvironmentMachineKind;
  readonly isRemote?: boolean;
  readonly variant?: "inline" | "chip";
  readonly className?: string;
}

/**
 * Compact device label showing which machine/environment a thread belongs to.
 * Renders inline beneath the thread title on every row whenever an environment label is known, in
 * quiet ink; a connected device's name is in stronger ink, on no ground of its own.
 */
export const NablaEnvironmentBadge = memo(function NablaEnvironmentBadge({
  label,
  machine,
  isRemote = false,
  variant = "inline",
  className,
}: NablaEnvironmentBadgeProps) {
  if (!label) return null;
  const trimmed = label.trim();
  if (trimmed.length === 0) return null;

  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <span
            data-testid="nabla-environment-badge"
            data-nabla-environment-badge=""
            data-remote={isRemote ? "true" : undefined}
            aria-label={`Machine: ${trimmed}`}
            className={cn(
              variant === "chip"
                ? cn(
                    "inline-flex max-w-[96px] shrink-0 items-center gap-1 rounded-sm border px-1.5 py-0.5 text-3xs leading-none font-medium",
                    isRemote
                      ? "border-primary/25 bg-primary/10 text-sidebar-foreground/85"
                      : "border-border/60 bg-muted/60 text-sidebar-muted-foreground",
                  )
                : cn(
                    "inline-flex max-w-[96px] shrink-0 items-center gap-1 leading-none",
                    isRemote
                      ? "font-medium text-sidebar-foreground/85"
                      : "text-sidebar-muted-foreground",
                  ),
              className,
            )}
          />
        }
      >
        <EnvironmentMachineIcon
          kind={machine}
          aria-hidden
          className={variant === "chip" ? "size-2.5 shrink-0" : "size-3 shrink-0 opacity-80"}
        />
        <span className="truncate">{trimmed}</span>
      </TooltipTrigger>
      <TooltipPopup side="top">
        {isRemote ? `Connected: ${trimmed}` : `This device: ${trimmed}`}
      </TooltipPopup>
    </Tooltip>
  );
});

export interface NablaConnectedEnvironmentsBarProps {
  readonly connectedEnvironmentIds: readonly EnvironmentId[];
  readonly primaryEnvironmentId: EnvironmentId | null;
  readonly environmentLabelById: ReadonlyMap<EnvironmentId, string>;
  readonly environmentMachineById: ReadonlyMap<EnvironmentId, EnvironmentMachineKind>;
  readonly selectedEnvironmentId?: EnvironmentId | null | undefined;
  readonly onSelectEnvironment?: ((environmentId: EnvironmentId | null) => void) | undefined;
  readonly onConnectDevice?: (() => void) | undefined;
}

/**
 * Compact strip of connected device filter chips shown in the sidebar header when 2+ environments
 * are connected. Clicking a device filters the thread list to that machine; clicking it again or
 * clicking All clears the filter. Returns null in single-environment mode.
 */
export const NablaConnectedEnvironmentsBar = memo(function NablaConnectedEnvironmentsBar({
  connectedEnvironmentIds,
  primaryEnvironmentId,
  environmentLabelById,
  environmentMachineById,
  selectedEnvironmentId = null,
  onSelectEnvironment,
  onConnectDevice,
}: NablaConnectedEnvironmentsBarProps) {
  if (connectedEnvironmentIds.length <= 1) return null;

  const entries = connectedEnvironmentIds
    .map((environmentId) => ({
      environmentId,
      label: environmentLabelById.get(environmentId) ?? null,
      machine: environmentMachineById.get(environmentId) ?? ("server" as const),
      isRemote: primaryEnvironmentId !== null && environmentId !== primaryEnvironmentId,
    }))
    .filter((entry): entry is typeof entry & { readonly label: string } => entry.label !== null);

  if (entries.length <= 1) return null;

  const interactive = onSelectEnvironment !== undefined;

  return (
    <div
      data-testid="nabla-connected-environments"
      data-nabla-connected-environments=""
      role="group"
      aria-label="Filter threads by device"
      className="flex flex-wrap items-center gap-1 px-1 pt-1"
    >
      {interactive ? (
        <button
          type="button"
          data-testid="nabla-env-filter-all"
          aria-pressed={selectedEnvironmentId === null}
          onClick={() => onSelectEnvironment(null)}
          className={cn(
            "inline-flex shrink-0 cursor-pointer items-center rounded-sm border px-1.5 py-0.5 text-3xs leading-none font-medium outline-none transition-colors focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
            selectedEnvironmentId === null
              ? "border-primary/35 bg-primary/15 text-sidebar-foreground"
              : "border-border/60 bg-transparent text-sidebar-muted-foreground hover:bg-sidebar-row-hover hover:text-sidebar-foreground",
          )}
        >
          All
        </button>
      ) : null}
      {entries.map((entry) => {
        const selected = selectedEnvironmentId === entry.environmentId;
        if (!interactive) {
          return (
            <NablaEnvironmentBadge
              key={entry.environmentId}
              variant="chip"
              label={entry.label}
              machine={entry.machine}
              isRemote={entry.isRemote}
            />
          );
        }
        return (
          <Tooltip key={entry.environmentId}>
            <TooltipTrigger
              render={
                <button
                  type="button"
                  data-testid={`nabla-env-filter-${entry.environmentId}`}
                  data-remote={entry.isRemote ? "true" : undefined}
                  aria-pressed={selected}
                  aria-label={`Filter by ${entry.label}`}
                  onClick={() => onSelectEnvironment(selected ? null : entry.environmentId)}
                  className={cn(
                    "inline-flex max-w-[112px] shrink-0 cursor-pointer items-center gap-1 rounded-sm border px-1.5 py-0.5 text-3xs leading-none font-medium outline-none transition-colors focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
                    selected
                      ? "border-primary/40 bg-primary/15 text-sidebar-foreground"
                      : entry.isRemote
                        ? "border-primary/20 bg-primary/8 text-sidebar-foreground/85 hover:bg-primary/15"
                        : "border-border/60 bg-muted/60 text-sidebar-muted-foreground hover:bg-sidebar-row-hover hover:text-sidebar-foreground",
                  )}
                />
              }
            >
              <EnvironmentMachineIcon
                kind={entry.machine}
                aria-hidden
                className="size-2.5 shrink-0"
              />
              <span className="truncate">{entry.label}</span>
            </TooltipTrigger>
            <TooltipPopup side="top">
              {entry.isRemote ? `Connected: ${entry.label}` : `This device: ${entry.label}`}
            </TooltipPopup>
          </Tooltip>
        );
      })}
      {onConnectDevice ? (
        <Tooltip>
          <TooltipTrigger
            render={
              <button
                type="button"
                data-testid="nabla-env-connect-add"
                aria-label="Connect another device"
                onClick={onConnectDevice}
                className="inline-flex size-4 shrink-0 cursor-pointer items-center justify-center rounded-full border border-border/60 text-sidebar-muted-foreground outline-none transition-colors hover:bg-sidebar-row-hover hover:text-sidebar-foreground focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
              />
            }
          >
            <PlusIcon aria-hidden className="size-2.5" />
          </TooltipTrigger>
          <TooltipPopup side="top">Connect another device</TooltipPopup>
        </Tooltip>
      ) : null}
    </div>
  );
});
