import { describe, expect, it } from "vite-plus/test";

import { type FocusedElement, runtimeMayTakeFocus } from "./mode";

interface Place {
  readonly inRuntime?: boolean;
  readonly inNablaView?: boolean;
  readonly inDialog?: boolean;
  readonly editable?: boolean;
}

/** A focused element by where it sits: in the runtime, in a Nabla view, in a dialog. */
function focused(tagName: string, place: Place = {}): FocusedElement {
  return {
    tagName,
    isContentEditable: place.editable === true,
    closest: (selectors) => {
      if (selectors.includes("data-nabla-runtime")) return place.inRuntime ? {} : null;
      if (selectors.includes("data-nabla-view")) return place.inNablaView ? {} : null;
      if (selectors.includes("dialog")) return place.inDialog ? {} : null;
      return null;
    },
  };
}

describe("a late open from Nabla moving focus into the chat", () => {
  it("takes focus from nothing, the page, a button or the chat's own UI", () => {
    for (const active of [
      null,
      focused("BODY"),
      focused("HTML"),
      focused("BUTTON"),
      focused("A"),
      focused("INPUT", { inRuntime: true }),
      focused("TEXTAREA", { inRuntime: true, inDialog: true }),
    ]) {
      expect(runtimeMayTakeFocus(active), active?.tagName ?? "nothing").toBe(true);
    }
  });

  it("leaves a field or dialog of Nabla's alone, an Inbox field inside the chat's page included", () => {
    for (const active of [
      focused("INPUT"),
      focused("input"),
      focused("TEXTAREA"),
      focused("SELECT"),
      focused("DIV", { editable: true }),
      focused("BUTTON", { inDialog: true }),
      focused("IFRAME"),
      focused("WEBVIEW"),
      focused("INPUT", { inRuntime: true, inNablaView: true }),
    ]) {
      expect(runtimeMayTakeFocus(active), active.tagName).toBe(false);
    }
  });
});
