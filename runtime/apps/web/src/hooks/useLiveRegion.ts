import { useState } from "react";

// NVDA reads a polite region's leftover text again when focus returns from a
// dialog, so an announcement is cleared once it has had time to be spoken.
// Clearing doesn't cut off speech that already started.
const CLEAR_AFTER_MS = 7_000;

// Whether assistive technology can reach the element.
function isExposed(element: HTMLElement): boolean {
  return (
    element.isConnected &&
    element.closest("[hidden], [inert], [aria-hidden='true']") === null &&
    isRendered(element)
  );
}

// Before Safari 17.4 there is no `checkVisibility`: a box with no client rects
// is not rendered (display: none on it or an ancestor), and visibility inherits.
function isRendered(element: HTMLElement): boolean {
  if (typeof element.checkVisibility === "function") {
    return element.checkVisibility({ checkOpacity: false, checkVisibilityCSS: true });
  }
  const { visibility } = getComputedStyle(element);
  return (
    element.getClientRects().length > 0 && visibility !== "hidden" && visibility !== "collapse"
  );
}

/**
 * A polite live region written straight to the DOM, so speaking never
 * re-renders. `attach` is the ref callback of each element drawn for it; speech
 * goes to the oldest one assistive technology can reach (else the oldest one)
 * and is dropped while none is mounted.
 */
export function createLiveRegion() {
  // Nabla: its page can mount several views that draw the same region, and it
  // hides the views it is not showing (D685 M3).
  const regions: HTMLElement[] = [];
  let clearTimer: ReturnType<typeof setTimeout> | null = null;

  const cancelClear = () => {
    if (clearTimer !== null) clearTimeout(clearTimer);
    clearTimer = null;
  };

  const clear = () => {
    cancelClear();
    for (const region of regions) region.textContent = "";
  };

  const announce = (text: string) => {
    const region = regions.find(isExposed) ?? regions[0];
    if (region === undefined) return;
    cancelClear();
    // Screen readers ignore a write that leaves the text unchanged, so a repeat
    // gets a trailing non-breaking space to count as new.
    region.textContent = region.textContent === text ? `${text}\u00A0` : text;
    clearTimer = setTimeout(clear, CLEAR_AFTER_MS);
  };

  const attach = (node: HTMLElement | null) => {
    if (node === null) return;
    regions.push(node);
    return () => {
      const index = regions.indexOf(node);
      if (index !== -1) regions.splice(index, 1);
    };
  };

  return { attach, announce, clear };
}

export function useLiveRegion() {
  const [liveRegion] = useState(createLiveRegion);
  return { regionRef: liveRegion.attach, announce: liveRegion.announce, clear: liveRegion.clear };
}
