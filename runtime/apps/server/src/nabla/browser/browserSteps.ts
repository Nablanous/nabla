import type {
  PreviewAutomationOperation,
  PreviewAutomationSnapshotMetadata,
  PreviewTabId,
} from "@nabla-engine/contracts";
import * as Clock from "effect/Clock";
import * as Effect from "effect/Effect";
import * as Result from "effect/Result";
import * as Schedule from "effect/Schedule";

import { closeTo, pickByName } from "../nameFit.ts";
import { browserKeys, type BrowserTarget, type PageAction } from "./browserActions.ts";
import { type BrowserUseError, stepProblem } from "./BrowserUseError.ts";
import { comparable, pageLines } from "./pageLines.ts";
import { itemsOf, lineText, type ListedItem, type PageList } from "./pageList.ts";
import { numberLines } from "./pageNumbers.ts";
import { findTarget, itemByNumber, type TargetUse } from "./pageTargets.ts";
import { readPageTree } from "./pageTree.ts";
import type { PageLook, PageLookResult } from "./pageWatch.ts";

export interface BrowserCalls {
  readonly invoke: <A>(
    tabId: PreviewTabId,
    operation: PreviewAutomationOperation,
    input: unknown,
    timeoutMs?: number,
  ) => Effect.Effect<A, BrowserUseError>;
  /** A number no item had before. */
  readonly nextNumber: () => number;
}

export interface PagePicture {
  readonly mimeType: string;
  readonly data: string;
}

/** One tab as an agent knows it, kept between its calls. */
export interface PageView {
  readonly tabId: PreviewTabId;
  /** Names the state of the page that the list is from. */
  look: string;
  list: PageList;
  /** Where the links lead that it had before, by number. */
  readonly links: Map<number, string>;
  /** What the agent has been told of the page. Undefined for a page that is new to it. */
  told: PageList | undefined;
  url: string;
  title: string;
  /** CSS pixels in one pixel of the last picture. */
  scale: number | undefined;
  /** Until when the agent has been told of the page's errors. */
  heardAt: string;
  /** When the last file was saved that the agent has been told of. */
  savedAt: string;
  console: PreviewAutomationSnapshotMetadata["consoleEntries"];
  network: PreviewAutomationSnapshotMetadata["networkEntries"];
}

export const makePageView = (tabId: PreviewTabId): PageView => ({
  tabId,
  look: "",
  list: [],
  links: new Map(),
  told: undefined,
  url: "",
  title: "",
  scale: undefined,
  heardAt: "",
  savedAt: "",
  console: [],
  network: [],
});

type LookReply =
  | (PageLookResult & { readonly same: true })
  | (Omit<PreviewAutomationSnapshotMetadata, "screenshot"> &
      PageLookResult & {
        readonly same: false;
        readonly viewport: { readonly width: number; readonly height: number };
        readonly screenshot: { readonly width: number; readonly mimeType?: string; data?: string };
      });

/** Longer than a page gets to be ready, and than its reading takes. */
const LOOK_TIMEOUT_MS = 30_000;
/** A site that is slow to answer still opens, and one that never does says so. */
const OPEN_TIMEOUT_MS = 30_000;
/** A click also waits for the page it leads to. */
const CLICK_TIMEOUT_MS = 10_000;
const FIELD_TIMEOUT_MS = 5_000;
const FIND_LIMIT_MS = 2_000;
const WAIT_LIMIT_MS = 10_000;
const DIALOG_LIMIT_MS = 2_000;
const POLL = "100 millis";
const MAX_LINKS = 2_000;
const MAX_OPTIONS = 20;
/** Part of what a window shows stays in it, for the eye to go on from. */
const PAGE_SHARE = 0.9;

/** A click on one of these changes the thing itself, and seldom what is around it. */
const CALM: ReadonlySet<string> = new Set([
  "checkbox",
  "option",
  "radio",
  "searchbox",
  "spinbutton",
  "switch",
  "textbox",
]);
/** A field that is higher than this has room for several lines. */
const MAX_LINE_HEIGHT = 60;
const documentOf = (look: string) => look.split(":", 1)[0];

/** Opens an address in a tab. It is done when there is something to look at. */
export const openAddress = ({ invoke }: BrowserCalls, tabId: PreviewTabId, url: string) =>
  invoke<unknown>(tabId, "navigate", { url, readiness: "domContentLoaded" }, OPEN_TIMEOUT_MS);

/** Several clicks can be on their way at once, and the first of them may leave the page. */
const rememberLinks = ({ links, list, url }: PageView) => {
  for (const { number, url: address } of itemsOf(list)) {
    // Its own page is where a `#part` leads, and what an empty address stands for.
    const target = !address || address.startsWith("#") ? null : URL.parse(address, url);
    if (target !== null && /^https?:$/u.test(target.protocol)) links.set(number, target.href);
  }
  for (const number of links.keys()) {
    if (links.size <= MAX_LINKS) break;
    links.delete(number);
  }
};

export interface PageSeen {
  readonly look: string;
  readonly picture: PagePicture | undefined;
  readonly unanswered: boolean;
  readonly saving: ReadonlyArray<string>;
}

/** Reads the page unless it is as the view has it, and says which look this is. */
export const lookAt = Effect.fn("BrowserUse.lookAt")(function* (
  calls: BrowserCalls,
  view: PageView,
  look: PageLook,
  picture = false,
): Effect.fn.Return<PageSeen, BrowserUseError> {
  const reply = yield* calls
    .invoke<LookReply>(view.tabId, "snapshot", { look, pixelsRequired: picture }, LOOK_TIMEOUT_MS)
    .pipe(
      Effect.retry({
        times: 4,
        schedule: Schedule.spaced("150 millis"),
        while: ({ reason }) => reason === "moving",
      }),
    );
  const { look: name, saving = [], unanswered = false } = reply;
  const seen = { look: name, picture: undefined, unanswered, saving };
  if (reply.same || look.glance === true) return seen;
  const sameDocument = view.look !== "" && documentOf(view.look) === documentOf(reply.look);
  const lines = pageLines(readPageTree(String(reply.accessibilityTree)));
  rememberLinks(view);
  view.list = numberLines(sameDocument ? view.list : [], lines, calls.nextNumber);
  if (!sameDocument) {
    view.told = undefined;
    view.scale = undefined;
  }
  view.look = reply.look;
  view.url = reply.url;
  view.title = reply.title;
  view.console = reply.consoleEntries;
  view.network = reply.networkEntries;
  const { data, width, mimeType = "image/png" } = reply.screenshot;
  if (data === undefined || data === "") return seen;
  view.scale = reply.viewport.width / width;
  return { ...seen, picture: { mimeType, data } };
});

/** `Delete` and `Delete`, or `Delete Lunch` and `Delete Rent`: what every row of a list has. */
const areAlike = (left: ListedItem, right: ListedItem) => {
  const [one = [], other = []] = [left, right].map(({ name }) => name.toLowerCase().split(/\s+/u));
  return left.role === right.role && (one[0] === other[0] || one.at(-1) === other.at(-1));
};

/** A step waits for what the one before it brings, unless it names something already seen. */
export const waitsForPage = (
  action: PageAction,
  { clicked }: StepDone,
  list: PageList,
): boolean => {
  const items = itemsOf(list);
  const isOneOfSeveral = (number: number | undefined) => {
    const item = items.find((candidate) => candidate.number === number);
    return item !== undefined && items.some((other) => other !== item && areAlike(item, other));
  };
  // The rows of a list may move up, and what draws one may show another by the time it is clicked.
  const known = (target: BrowserTarget | undefined) => {
    if (target === undefined || "text" in target) return false;
    if (!("number" in target)) return !isOneOfSeveral(clicked);
    return target.number === clicked || !(isOneOfSeveral(clicked) || isOneOfSeveral(target.number));
  };
  switch (action.kind) {
    case "click":
    case "hover":
      return !known(action.target);
    case "fill":
    case "type":
    case "press":
    case "upload":
      return !known(action.into);
    case "scroll":
      return !known(action.at);
    case "drag":
      return !known(action.from) || !known(action.to);
    case "go":
    case "wait":
      return true;
    case "dialog":
      return false;
  }
};

/** Puts text into a field that got some earlier in the call, which a page may empty once it saved it. */
export const fillsAnew = (action: PageAction, written: ReadonlySet<number>): boolean => {
  if (action.kind !== "fill" && action.kind !== "type") return false;
  const { into } = action;
  return into !== undefined && "number" in into && written.has(into.number);
};

export interface StepDone {
  /** The look right before the step, which tells whether it did anything. None if it only looked. */
  readonly before: string | undefined;
  /** Whether the page may go on changing because of it. */
  readonly stirs: boolean;
  /** The number of what was clicked. */
  readonly clicked?: number | undefined;
  /** The number of the field that text went into. */
  readonly wrote?: number | undefined;
  /** What it did instead of what was asked. */
  readonly note?: string | undefined;
}

type Spot = { readonly locator: string } | { readonly x: number; readonly y: number };
interface Found {
  readonly spot: Spot;
  readonly item: ListedItem | undefined;
  readonly before: string;
}

const scrollScript = (
  direction: "up" | "down" | "left" | "right",
  pages: number,
  from: "page" | "hovered" | { readonly x: number; readonly y: number },
) => {
  const start =
    from === "page"
      ? "null"
      : from === "hovered"
        ? '[...document.querySelectorAll(":hover")].at(-1)'
        : `document.elementFromPoint(${from.x}, ${from.y})`;
  const across = direction === "left" || direction === "right";
  const share = (direction === "up" || direction === "left" ? -1 : 1) * pages * PAGE_SHARE;
  return `(() => {
  const across = ${across};
  const root = document.scrollingElement ?? document.documentElement;
  const room = (e) => across ? e.scrollWidth - e.clientWidth : e.scrollHeight - e.clientHeight;
  const scrolls = (e) => room(e) > 1 && (e === root || /auto|scroll|overlay/.test(getComputedStyle(e)[across ? "overflowX" : "overflowY"]));
  let area = ${start} ?? null;
  while (area && !scrolls(area)) area = area.parentElement ?? area.getRootNode().host ?? null;
  if (!area) {
    const size = (e) => e.clientWidth * e.clientHeight;
    area = scrolls(root) ? root : [...document.querySelectorAll("*")].filter((e) => room(e) > 1 && e.clientHeight > 80 && scrolls(e)).sort((a, b) => size(b) - size(a))[0] ?? root;
  }
  const at = () => across ? area.scrollLeft : area.scrollTop;
  const was = at();
  const by = ${share} * (across ? area.clientWidth : area === root ? innerHeight : area.clientHeight);
  area.scrollBy({ behavior: "instant", ...(across ? { left: by } : { top: by }) });
  return at() !== was;
})()`;
};

/** A field of one line that says something. What is typed into it is what it should read then. */
const holdsLine = ({ box, options, role, value }: ListedItem) =>
  options.length > 0 ||
  (value !== "" &&
    !value.includes("\n") &&
    (role === "combobox" || (box?.height ?? 0) <= MAX_LINE_HEIGHT));

/**
 * Does one step on a page. It fails without having done it, unless it says otherwise. `written` has
 * the fields that got text in the same call, which more text goes on with.
 */
export const performStep = Effect.fn("BrowserUse.performStep")(function* (
  calls: BrowserCalls,
  view: PageView,
  action: PageAction,
  written: ReadonlySet<number>,
): Effect.fn.Return<StepDone, BrowserUseError> {
  const invoke = (operation: PreviewAutomationOperation, input: unknown, timeoutMs?: number) =>
    calls.invoke<unknown>(view.tabId, operation, input, timeoutMs);
  const glance = lookAt(calls, view, { rest: "now", since: view.look, glance: true }).pipe(
    Effect.map(({ look }) => look),
  );

  const locate = Effect.fn("BrowserUse.locate")(function* (target: BrowserTarget, use: TargetUse) {
    if ("x" in target) {
      if (view.scale === undefined) {
        return yield* stepProblem(
          "points into a picture, but there is none of this page yet. Ask for a `screenshot`.",
        );
      }
      const spot = { x: target.x * view.scale, y: target.y * view.scale };
      return { spot, item: undefined, before: yield* glance } satisfies Found;
    }
    if ("number" in target) {
      // What was told to the agent is still there when nothing went away.
      const { look } = yield* lookAt(calls, view, {
        rest: "now",
        since: view.look,
        untilGone: true,
      });
      const item = itemByNumber(view.list, target.number);
      if (item === undefined) {
        return yield* stepProblem(`names ${target.number}, which is not on the page any more.`);
      }
      return { spot: { locator: `aria-ref=${item.ref}` }, item, before: look } satisfies Found;
    }
    const deadline = (yield* Clock.currentTimeMillis) + FIND_LIMIT_MS;
    for (;;) {
      const { look } = yield* lookAt(calls, view, { rest: "now", since: view.look });
      const found = findTarget(view.list, target.text, use);
      if (Result.isSuccess(found)) {
        const { ref, item } = found.success;
        return { spot: { locator: `aria-ref=${ref}` }, item, before: look } satisfies Found;
      }
      const { several, message } = found.failure;
      if (several || (yield* Clock.currentTimeMillis) >= deadline) {
        return yield* stepProblem(message);
      }
      yield* Effect.sleep(POLL);
    }
  });

  /** The address of a link that has gone from the page. Its number may have come as text. */
  const goneLink = Effect.fn("BrowserUse.goneLink")(function* (target: BrowserTarget) {
    const text = "text" in target ? target.text : undefined;
    const number =
      "number" in target ? target.number : /^\d+$/u.test(text ?? "") ? Number(text) : 0;
    const address = view.links.get(number);
    if (address === undefined) return undefined;
    const { look } = yield* lookAt(calls, view, { rest: "now", since: view.look });
    const there =
      itemByNumber(view.list, number) !== undefined ||
      (text !== undefined && Result.isSuccess(findTarget(view.list, text, "click")));
    return there ? undefined : { address, look, number };
  });

  /** Acts on a target. Another read of the tab makes its name stale before anything happens. */
  const on = Effect.fn("BrowserUse.onTarget")(function* (
    target: BrowserTarget,
    use: TargetUse,
    act: (found: Found) => Effect.Effect<unknown, BrowserUseError>,
  ) {
    const found = yield* locate(target, use);
    return yield* act(found).pipe(
      Effect.as(found),
      Effect.catchIf(
        ({ reason }) => reason === "stale",
        () =>
          Effect.gen(function* () {
            yield* lookAt(calls, view, { rest: "now" });
            const again = yield* locate(target, use);
            yield* act(again);
            return again;
          }),
      ),
    );
  });
  const click = ({ spot }: Found, how: object = {}) =>
    invoke("click", { ...spot, ...how }, CLICK_TIMEOUT_MS);

  /** Opens a drop-down that the page drew itself, and clicks the option. */
  const pick = Effect.fn("BrowserUse.pick")(function* (found: Found, text: string) {
    const known = new Set(itemsOf(view.list).map(({ number }) => number));
    yield* click(found);
    yield* lookAt(calls, view, { rest: "reacted", since: found.before });
    const options = itemsOf(view.list).filter(
      ({ number, role }) => role === "option" || role === "menuitem" || !known.has(number),
    );
    const option = pickByName(options, text, ({ name }) => name);
    if (option === undefined) {
      return yield* stepProblem(
        missingOption(
          text,
          options.map(({ name }) => name),
        ),
      );
    }
    yield* click({ ...found, spot: { locator: `aria-ref=${option.ref}` } });
  });

  /** Makes a field read as a text, or a drop-down offer that option. */
  const fill = (found: Found, text: string): Effect.Effect<unknown, BrowserUseError> => {
    const { item, spot } = found;
    if (item !== undefined && item.options.length > 0) {
      const option = pickByName(item.options, text, (name) => name);
      return option === undefined
        ? Effect.fail(stepProblem(missingOption(text, item.options)))
        : invoke("select", { ...spot, values: [option], timeoutMs: FIELD_TIMEOUT_MS });
    }
    return invoke("type", { ...spot, text, clear: true, timeoutMs: FIELD_TIMEOUT_MS }).pipe(
      Effect.catchIf(
        ({ reason }) => reason === "locked",
        (error) =>
          item?.role === "combobox" || item?.role === "button"
            ? pick(found, text)
            : Effect.fail(error),
      ),
      Effect.catchIf(
        ({ detail }) => detail.includes("Malformed value"),
        () =>
          Effect.fail(
            stepProblem("needs a date like 2027-01-31, a time like 14:30, or both with a T."),
          ),
      ),
    );
  };

  switch (action.kind) {
    case "click": {
      const { button, count, target } = action;
      const gone = button === "left" ? yield* goneLink(target) : undefined;
      if (gone !== undefined) {
        yield* openAddress(calls, view.tabId, gone.address);
        const note = `Link ${gone.number} had gone, so its address was opened.`;
        return { before: gone.look, stirs: true, note };
      }
      const { item, before } = yield* on(target, "click", (found) =>
        click(found, { button, clickCount: count }),
      );
      const stirs = item === undefined || !CALM.has(item.role);
      return { before, stirs, clicked: item?.number };
    }
    case "hover": {
      const { before } = yield* on(action.target, "click", ({ spot }) =>
        invoke("hover", { ...spot, timeoutMs: FIELD_TIMEOUT_MS }),
      );
      return { before, stirs: true };
    }
    case "fill": {
      const { before, item } = yield* on(action.into, "field", (found) => fill(found, action.text));
      return { before, stirs: false, wrote: item?.number };
    }
    case "type": {
      const { text, into } = action;
      if (into === undefined) {
        const before = yield* glance;
        yield* invoke("type", { text, timeoutMs: FIELD_TIMEOUT_MS }).pipe(
          Effect.catchIf(
            ({ reason }) => reason === "locked",
            () => Effect.fail(stepProblem("found no field with the caret in it. Pass `into`.")),
          ),
        );
        return { before, stirs: false };
      }
      const { before, item } = yield* on(into, "field", (found) =>
        found.item !== undefined && holdsLine(found.item) && !written.has(found.item.number)
          ? fill(found, text)
          : invoke("type", { ...found.spot, text, timeoutMs: FIELD_TIMEOUT_MS }),
      );
      return { before, stirs: false, wrote: item?.number };
    }
    case "press": {
      const { into, keys } = action;
      const before = into === undefined ? yield* glance : (yield* on(into, "field", click)).before;
      for (const press of keys) yield* invoke("press", browserKeys(press));
      return { before, stirs: true };
    }
    case "scroll": {
      const { at, direction, pages } = action;
      let before: string;
      let from: Parameters<typeof scrollScript>[2] = "page";
      if (at === undefined) before = yield* glance;
      else {
        const found = yield* on(at, "click", ({ spot }) =>
          "x" in spot ? Effect.void : invoke("hover", { ...spot, timeoutMs: FIELD_TIMEOUT_MS }),
        );
        before = found.before;
        from = "x" in found.spot ? found.spot : "hovered";
      }
      const moved = yield* invoke("evaluate", {
        expression: scrollScript(direction, pages, from),
      });
      if (moved === false) return yield* stepProblem(`cannot scroll ${direction} any further.`);
      return { before, stirs: true };
    }
    case "drag": {
      const { before } = yield* on(action.from, "click", ({ spot: from }) =>
        Effect.flatMap(locate(action.to, "click"), ({ spot: to }) =>
          invoke("drag", {
            ...("locator" in from && "locator" in to
              ? { source: from.locator, target: to.locator }
              : { from, to }),
            timeoutMs: CLICK_TIMEOUT_MS,
          }),
        ),
      );
      return { before, stirs: true };
    }
    case "upload": {
      const { into, paths } = action;
      const give = invoke("upload", { paths, timeoutMs: FIELD_TIMEOUT_MS });
      if (into === undefined) {
        const before = yield* glance;
        yield* give;
        return { before, stirs: true };
      }
      const { before } = yield* on(into, "click", (found) =>
        invoke("upload", { ...found.spot, paths, timeoutMs: FIELD_TIMEOUT_MS }).pipe(
          // A button of the page opens the picker instead of being one.
          Effect.catchIf(
            ({ reason }) => reason !== "stale" && reason !== "dialog",
            () =>
              click(found).pipe(
                Effect.andThen(
                  Effect.retry(give, { times: 5, schedule: Schedule.spaced("200 millis") }),
                ),
              ),
          ),
        ),
      );
      return { before, stirs: true };
    }
    case "wait": {
      const wanted = comparable(action.text);
      const deadline = (yield* Clock.currentTimeMillis) + WAIT_LIMIT_MS;
      for (;;) {
        yield* lookAt(calls, view, { rest: "now", since: view.look });
        if (view.list.some((line) => comparable(lineText(line)).includes(wanted))) {
          return { before: undefined, stirs: false };
        }
        if ((yield* Clock.currentTimeMillis) >= deadline) {
          return yield* stepProblem(`did not see "${action.text}" within 10 s.`);
        }
        yield* Effect.sleep(POLL);
      }
    }
    case "go": {
      const before = yield* glance;
      yield* invoke("evaluate", {
        expression: action.where === "reload" ? "location.reload()" : `history.${action.where}()`,
      });
      return { before, stirs: true };
    }
    case "dialog": {
      yield* invoke("dialog", {
        accept: action.accept,
        ...(action.text === undefined ? {} : { promptText: action.text }),
      }).pipe(
        Effect.retry({
          // It may open only once the page has an answer from its server.
          times: DIALOG_LIMIT_MS / 100,
          schedule: Schedule.spaced(POLL),
          while: ({ detail }) => detail.includes("No dialog is pending"),
        }),
        Effect.catchIf(
          ({ detail }) => detail.includes("No dialog is pending"),
          () => Effect.fail(stepProblem("found no dialog of the browser to answer.")),
        ),
      );
      return { before: view.look, stirs: true };
    }
  }
});

const missingOption = (text: string, options: ReadonlyArray<string>) => {
  if (options.length === 0) return `found no option "${text}": nothing opened to choose from.`;
  const close = closeTo(options, text, (name) => [name]);
  const names = close.length > 0 ? close : options.filter((name) => name !== "");
  const shown = names.slice(0, MAX_OPTIONS);
  const more = names.length - shown.length;
  return `found no option "${text}". ${close.length > 0 ? "Close to it" : "It has"}: ${shown.join("; ")}${more > 0 ? `; and ${more} more` : ""}.`;
};
