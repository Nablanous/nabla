import type * as OriginalRow from "../components/sidebar/SidebarThreadRow";
import { laterPart } from "./laterPart";

export type SidebarProviderEntry = OriginalRow.SidebarProviderEntry;
export type SidebarSweepAction = OriginalRow.SidebarSweepAction;

export const draftSurfaceClassName = "bg-warning/4 hover:bg-warning/8";
export const draftPenClassName = "size-3 shrink-0 text-warning-foreground";
export const SIDEBAR_SORTABLE_DRAG_DISABLED = { draggable: true } as const;

/**
 * Build-time swap for `SidebarThreadRow`: keeps upstream row UI out of startup Chat JS in Nabla
 * (which renders `NablaSidebarThreadRow`) while exporting shared row constants directly.
 */
export const SortableThreadRow = laterPart(() =>
  import("../components/sidebar/SidebarThreadRow").then((module) => module.SortableThreadRow),
);

export const SidebarSearchResultRow = laterPart(
  () =>
    import("../components/sidebar/SidebarThreadRow").then(
      (module) => module.SidebarSearchResultRow,
    ),
  { ahead: 4 },
);
