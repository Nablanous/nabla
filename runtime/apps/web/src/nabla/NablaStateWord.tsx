import { NablaRunningArc } from "./NablaRunningArc";
import type { NablaStateWords } from "./nablaThreadState";
import "./nablaSidebar.css";

/** A state in a word, where a row or a tab ends. */
export function NablaStateWord({ word, look }: NablaStateWords) {
  return (
    <span data-nabla-state-word="" data-look={look}>
      {word}
    </span>
  );
}

/** How a row stands, at its right end: the arc while it runs, else its word; no state is a dot. */
export function NablaState({ state }: { readonly state: NablaStateWords | "running" | null }) {
  if (state === null) return null;
  return state === "running" ? <NablaRunningArc /> : <NablaStateWord {...state} />;
}
