import type { LegendList as OriginalLegendList } from "@legendapp/list/react";

import { laterPart } from "./laterPart";

/** The virtual list for a popup that opens from the Chat's first picture. It loads with the timeline. */
export const LegendList = laterPart(
  () => import("@legendapp/list/react").then((module) => module.LegendList),
  { ahead: 0 },
) as unknown as typeof OriginalLegendList;
