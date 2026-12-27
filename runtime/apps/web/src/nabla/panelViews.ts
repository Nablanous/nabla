import { ThreadId } from "@nabla-engine/contracts";

/** What a tab of Nabla's own shows in the right panel. */
export type NablaPanelView =
  /** The agents a thread put to work: one of them, or all of them in a list. */
  | { readonly kind: "agents"; readonly threadId: ThreadId | null }
  /** A team run the App holds, asked for from the chat, at the step the person picked if any. */
  | {
      readonly kind: "run";
      readonly runId: string;
      readonly title: string;
      readonly step: string | null;
    };

/** One kind of tab for all of Nabla's views, so a new view changes no file of the panel itself. */
export interface NablaPanelSurface {
  readonly id: `nabla:${string}`;
  readonly kind: "nabla";
  readonly view: NablaPanelView;
}

/** The tab for a view. A thread's agents share one tab; each run has its own. */
export const nablaPanelSurface = (view: NablaPanelView): NablaPanelSurface => ({
  id: view.kind === "run" ? `nabla:run:${view.runId}` : "nabla:agents",
  kind: "nabla",
  view,
});

export const nablaPanelTitle = (view: NablaPanelView): string =>
  view.kind === "run" ? view.title : "Agents";

const filled = (value: unknown): value is string => typeof value === "string" && value.length > 0;

/** The tab in a saved panel; null when what was saved is not one of ours. */
export function readNablaPanelSurface(saved: unknown): NablaPanelSurface | null {
  const view = (saved as { view?: unknown } | null)?.view as Record<string, unknown> | undefined;
  if (view === undefined || view === null || typeof view !== "object") return null;
  if (view.kind === "agents") {
    const threadId = filled(view.threadId) ? ThreadId.make(view.threadId) : null;
    return nablaPanelSurface({ kind: "agents", threadId });
  }
  if (view.kind === "run" && filled(view.runId)) {
    const title = filled(view.title) ? view.title : "Team run";
    const step = filled(view.step) ? view.step : null;
    return nablaPanelSurface({ kind: "run", runId: view.runId, title, step });
  }
  return null;
}
