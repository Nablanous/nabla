import type { EnvironmentId, EnvironmentMachineKind } from "@nabla-engine/contracts";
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
}

/**
 * The names of the connected machines under the Search row, when there are two or more. Inside
 * Nabla the list is narrowed to one of them in words instead (NablaChatFilters.tsx).
 */
export const NablaConnectedEnvironmentsBar = memo(function NablaConnectedEnvironmentsBar({
  connectedEnvironmentIds,
  primaryEnvironmentId,
  environmentLabelById,
  environmentMachineById,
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

  return (
    <div
      data-testid="nabla-connected-environments"
      data-nabla-connected-environments=""
      role="group"
      aria-label="Connected machines"
      className="flex flex-wrap items-center gap-1 px-1 pt-1"
    >
      {entries.map((entry) => (
        <NablaEnvironmentBadge
          key={entry.environmentId}
          variant="chip"
          label={entry.label}
          machine={entry.machine}
          isRemote={entry.isRemote}
        />
      ))}
    </div>
  );
});
