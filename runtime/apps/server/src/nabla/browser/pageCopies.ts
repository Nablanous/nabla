// @effect-diagnostics globalDate:off globalTimers:off - Playwright callbacks run outside the Effect runtime.
import { constVoid } from "effect/Function";
import type { CDPSession } from "playwright-core";

/*
 * What a page copies by itself: its Copy button, or a terminal in it that takes Ctrl+C. The page
 * runs in the server's browser, whose clipboard is not the person's, so the text has to travel.
 * A browser lets a page copy for a while after a press in it. So does this, for the press of the
 * person who has control: an agent's press, a watcher and a page nobody pressed bring nothing.
 */

/** Chrome lets a page act on a press for as long. */
const PRESS_MS = 5_000;
/** A page that copies again and again takes the clipboard so many times and no more. */
const COPIES_PER_PRESS = 8;
const TEXT_LIMIT = 1024 * 1024;
const WORLD = "nabla-engine-page-copies";
const BINDING = "nablaPageCopied";
const WROTE = "nabla-engine-page-wrote";

/**
 * The Clipboard API fires no event, so the page's own world says what it wrote, once the browser
 * took it. Whatever a page says here it could as well have copied.
 */
const IN_PAGE = `(() => {
  const clipboard = globalThis.Clipboard?.prototype;
  if (!clipboard) return;
  const { apply } = Reflect;
  const { dispatchEvent } = EventTarget.prototype;
  const Wrote = CustomEvent;
  const say = (text) => {
    if (typeof text === "string") apply(dispatchEvent, globalThis, [new Wrote("${WROTE}", { detail: text })]);
  };
  const follow = (name, textOf) => {
    if (typeof clipboard[name] !== "function") return;
    clipboard[name] = new Proxy(clipboard[name], {
      apply(write, self, args) {
        const writing = apply(write, self, args);
        writing.then(() => textOf(args[0])).then(say).catch(() => {});
        return writing;
      },
    });
  };
  follow("writeText", String);
  follow("write", async (items) => {
    for (const item of items)
      if (item.types.includes("text/plain")) return (await item.getType("text/plain")).text();
  });
})()`;

/** Decides beside the page, in a world it cannot reach, and tells the server. */
const BESIDE_PAGE = `(() => {
  let pressedAt = -Infinity;
  let keying = false;
  for (const type of ["pointerdown", "mousedown", "pointerup", "mouseup", "click", "keydown"]) {
    addEventListener(type, (event) => {
      if (event.isTrusted) pressedAt = performance.now();
    }, true);
  }
  // A press in a frame counts in the page around it too, which only the browser knows.
  const pressed = () => performance.now() - pressedAt < ${PRESS_MS} || navigator.userActivation?.isActive === true;
  const tell = (text) => {
    if (typeof text === "string" && text !== "" && pressed()) globalThis.${BINDING}?.(text.slice(0, ${TEXT_LIMIT}));
  };
  addEventListener("${WROTE}", (event) => tell(event.detail), true);
  // What the browser itself copies on these keys is read by ServerBrowser's own script.
  addEventListener("keydown", (event) => {
    if (!event.isTrusted || event.altKey || event.ctrlKey === event.metaKey) return;
    if (!["c", "x"].includes(event.key.toLowerCase())) return;
    keying = true;
    setTimeout(() => { keying = false; });
  }, true);
  const selected = () => {
    let field = document.activeElement;
    while (field?.shadowRoot?.activeElement) field = field.shadowRoot.activeElement;
    if (field instanceof HTMLInputElement && field.type === "password") return "";
    const typed = field instanceof HTMLInputElement || field instanceof HTMLTextAreaElement;
    const inField = typed && field.selectionStart !== null ? field.value.slice(field.selectionStart, field.selectionEnd) : "";
    return inField || String(getSelection() ?? "");
  };
  const copying = (event) => {
    if (!event.isTrusted || keying) return;
    const text = selected();
    let replacement;
    const over = new AbortController();
    const look = () => {
      if (event.defaultPrevented) replacement = event.clipboardData?.getData("text/plain");
    };
    // The page may put another text there, and end the event anywhere on its way.
    for (const target of event.composedPath())
      for (const capture of [true, false]) target.addEventListener(event.type, look, { capture, signal: over.signal });
    setTimeout(() => {
      over.abort();
      tell(event.defaultPrevented ? replacement : text);
    });
  };
  for (const type of ["copy", "cut"]) addEventListener(type, copying, true);
})()`;

interface CopyingViewer {
  readonly id: string;
  readonly push: (output: { readonly _tag: "clipboard"; readonly text: string }) => void;
}

interface CopyingTab {
  readonly control: { readonly controller: string | null; readonly generation: number };
}

interface Press {
  readonly viewer: CopyingViewer;
  readonly generation: number;
  readonly at: number;
  copies: number;
  last: string | undefined;
}

const presses = new WeakMap<CopyingTab, Press>();

/** Keeps the last press of whoever has control. Moving the mouse and scrolling are none. */
export const notePress = (
  tab: CopyingTab,
  viewer: CopyingViewer,
  input: Readonly<Record<string, unknown>>,
): void => {
  const pressing =
    input.type === "mouse"
      ? input.action === "down" || input.action === "up"
      : input.type === "key" && input.action !== "up";
  if (!pressing) return;
  presses.set(tab, {
    viewer,
    generation: tab.control.generation,
    at: Date.now(),
    copies: 0,
    last: undefined,
  });
};

const bring = (tab: CopyingTab, text: string): void => {
  const press = presses.get(tab);
  if (press === undefined || Date.now() - press.at > PRESS_MS) return;
  const { controller, generation } = tab.control;
  if (controller !== press.viewer.id || generation !== press.generation) return;
  // To be sure, some pages copy the same text in two ways.
  if (text === press.last || press.copies >= COPIES_PER_PRESS) return;
  press.copies += 1;
  press.last = text;
  press.viewer.push({ _tag: "clipboard", text });
};

/** An enabled Runtime domain keeps every object a page logs, for a console nobody has open. */
const forgetLogs = (cdp: CDPSession): void => {
  let forgetting = false;
  const forget = () => {
    if (forgetting) return;
    forgetting = true;
    setTimeout(() => {
      forgetting = false;
      cdp.send("Runtime.releaseObjectGroup", { objectGroup: "console" }).catch(constVoid);
    }, 1_000).unref();
  };
  cdp.on("Runtime.consoleAPICalled", forget);
  cdp.on("Runtime.exceptionThrown", forget);
};

/** Follows one page or frame of the tab, and the documents that come after it there. */
export const bringCopies = async (tab: CopyingTab, cdp: CDPSession): Promise<void> => {
  cdp.on("Runtime.bindingCalled", ({ name, payload }) => {
    if (name === BINDING) bring(tab, payload);
  });
  forgetLogs(cdp);
  // New documents get their scripts only while the Page domain is on, and the binding only while
  // the Runtime domain is.
  await cdp.send("Page.enable");
  await cdp.send("Runtime.enable");
  await cdp.send("Runtime.addBinding", { name: BINDING, executionContextName: WORLD });
  await cdp.send("Page.addScriptToEvaluateOnNewDocument", {
    source: BESIDE_PAGE,
    worldName: WORLD,
    runImmediately: true,
  });
  await cdp.send("Page.addScriptToEvaluateOnNewDocument", {
    source: IN_PAGE,
    runImmediately: true,
  });
};
