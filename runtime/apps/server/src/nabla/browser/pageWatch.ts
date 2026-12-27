// @effect-diagnostics globalDate:off globalTimers:off - Playwright callbacks run outside the Effect runtime.
import { constVoid } from "effect/Function";
import type { CDPSession, Page, Request } from "playwright-core";

/** What `browser_use` asks for with a snapshot: the whole page, read when it is ready to be. */
export interface PageLook {
  /**
   * `now` takes the page as it is. `loaded` lets a new page get its content first, and `reacted`
   * lets an action show what it does.
   */
  readonly rest: "now" | "loaded" | "reacted";
  /** An earlier look. With `now`, nothing is read while that one still holds. */
  readonly since?: string | undefined;
  /** It holds as long as nothing in it went away or reads differently, whatever is new. */
  readonly untilGone?: boolean | undefined;
  /** Only says which look this is, without reading the page. */
  readonly glance?: boolean | undefined;
}

export interface PageLookResult {
  readonly same: boolean;
  readonly look: string;
  /** What an action asked the server for has no answer yet. */
  readonly unanswered?: boolean | undefined;
  /** Names of files that the browser is not done saving. */
  readonly saving?: ReadonlyArray<string> | undefined;
}

/** The page's own clock says for how long nothing has changed. */
const QUIET_MS = 150;
/** An answer from the server is on the page soon after it came. */
const ANSWERED_MS = 80;
/** What does nothing shows nothing. */
const REACTION_MS = 400;
/** Some pages never stop moving. */
const RESTLESS_MS = 1_000;
/** One that takes longer gets a `wait` of its own, or is never answered at all. */
const REQUEST_MS = 2_500;
/** Pages that keep asking for more are read as they are. */
const CONTENT_MS = 3_000;
const DOCUMENT_MS = 10_000;
/** An action begins this long before its look at most. */
const ACTION_MS = 1_000;
const POLL_MS = 25;
const ANSWER_MS = 1_000;
const WORLD = "nabla-engine-page";

/** Requests that bring what a page shows. */
const CONTENT: ReadonlySet<string> = new Set(["document", "script", "xhr", "fetch"]);

/**
 * Counts what changes, in a world of its own that the page cannot reach. Timers of a hidden page
 * are slowed down, so it only counts and the server does the waiting.
 */
const WATCH = `(() => {
  const state = (globalThis.nablaPage ??= (() => {
    const made = { id: Math.random().toString(36).slice(2, 10), changes: 0, gone: 0, walked: -1, at: performance.now(), roots: new WeakSet() };
    const observer = new MutationObserver((records) => {
      made.changes += records.length;
      made.at = performance.now();
      made.gone += records.filter(({ attributeName, removedNodes, type }) => type === "characterData" || attributeName === "aria-label" || removedNodes.length > 0).length;
    });
    made.watch = (root) => {
      if (!made.roots.has(root)) {
        made.roots.add(root);
        observer.observe(root, {
          subtree: true, childList: true, characterData: true, attributes: true,
          attributeFilter: ["class", "style", "hidden", "disabled", "open", "value", "aria-expanded", "aria-hidden", "aria-selected", "aria-checked", "aria-pressed", "aria-disabled", "aria-label", "aria-busy"],
        });
      }
      for (const element of root.querySelectorAll("*")) if (element.shadowRoot) made.watch(element.shadowRoot);
    };
    return made;
  })());
  if (state.walked !== state.changes) {
    state.walked = state.changes;
    state.watch(document);
  }
  return [state.id, state.changes, state.gone, performance.now() - state.at, document.readyState !== "loading"];
})()`;

type Reading = readonly [
  id: string,
  changes: number,
  gone: number,
  quietMs: number,
  parsed: boolean,
];

interface Saving {
  readonly name: string;
  readonly startedAt: number;
}

interface Activity {
  readonly requests: Map<Request, number>;
  readonly downloads: Set<Saving>;
  answeredAt: number;
  /** Where the counting goes on in this document. */
  context: number | undefined;
}

const activities = new WeakMap<Page, Activity>();

/** Follows a page's requests from its start, since the first ones bring its content. */
export const watchPage = (page: Page): Activity => {
  const known = activities.get(page);
  if (known !== undefined) return known;
  const activity: Activity = {
    requests: new Map(),
    downloads: new Set(),
    answeredAt: 0,
    context: undefined,
  };
  activities.set(page, activity);
  page.on("request", (request) => activity.requests.set(request, Date.now()));
  const answered = (request: Request) => {
    if (activity.requests.delete(request)) activity.answeredAt = Date.now();
  };
  page.on("requestfinished", answered);
  page.on("requestfailed", answered);
  return activity;
};

/** A file that an action brings is all there is to see of it, so the page waits for that too. */
export const watchDownload = (page: Page, name: string, saved: Promise<void>): void => {
  const activity = watchPage(page);
  const saving: Saving = { name, startedAt: Date.now() };
  activity.downloads.add(saving);
  void saved.catch(constVoid).then(() => {
    activity.downloads.delete(saving);
    activity.answeredAt = Date.now();
  });
};

/** Undefined while the page cannot answer: it is on its way to another one, or busy. */
const readPage = async (activity: Activity, cdp: CDPSession): Promise<Reading | undefined> => {
  const evaluate = async (contextId: number) => {
    const { result, exceptionDetails } = await cdp.send("Runtime.evaluate", {
      contextId,
      expression: WATCH,
      returnByValue: true,
    });
    return exceptionDetails === undefined ? (result.value as Reading) : undefined;
  };
  const read = async () => {
    if (activity.context !== undefined) {
      const reading = await evaluate(activity.context).catch(constVoid);
      if (reading !== undefined) return reading;
    }
    const { frameTree } = await cdp.send("Page.getFrameTree");
    const { executionContextId } = await cdp.send("Page.createIsolatedWorld", {
      frameId: frameTree.frame.id,
      worldName: WORLD,
    });
    activity.context = executionContextId;
    return evaluate(executionContextId);
  };
  let timer: ReturnType<typeof setTimeout> | undefined;
  const late = new Promise<undefined>((resolve) => {
    timer = setTimeout(() => resolve(undefined), ANSWER_MS);
  });
  return Promise.race([read().catch(constVoid), late])
    .then((reading) => reading ?? undefined)
    .finally(() => clearTimeout(timer));
};

const nameOf = ([id, changes, gone]: Reading) => `${id}:${changes}:${gone}`;
const holds = (reading: Reading, look: PageLook) => {
  const [id, changes, gone] = look.since?.split(":") ?? [];
  return (
    id === reading[0] &&
    (look.untilGone === true ? gone === String(reading[2]) : changes === String(reading[1]))
  );
};

const isMainDocument = (page: Page, request: Request) => {
  if (!request.isNavigationRequest()) return false;
  try {
    return request.frame() === page.mainFrame();
  } catch {
    // Playwright has no frame yet for the first request of a page that is only opening.
    return true;
  }
};

const pending = (page: Page, activity: Activity, now: number) => {
  let document = false;
  let content = false;
  for (const [request, startedAt] of activity.requests) {
    if (isMainDocument(page, request)) document = true;
    else if (now - startedAt < REQUEST_MS && CONTENT.has(request.resourceType())) content = true;
  }
  for (const { startedAt } of activity.downloads) content ||= now - startedAt < REQUEST_MS;
  return { document, content };
};

/**
 * Waits until a page is worth reading and says which look this is. It ends early when a dialog
 * opens or the person takes over, as `ended` tells.
 */
export const awaitPage = async (
  page: Page,
  cdp: CDPSession,
  look: PageLook,
  ended: () => boolean,
): Promise<PageLookResult> => {
  const activity = watchPage(page);
  const startedAt = Date.now();
  let loadedAt = startedAt;
  let answeredAt = startedAt;
  let reading = await readPage(activity, cdp);
  const saving = () => Array.from(activity.downloads, ({ name }) => name);
  if (look.rest === "now") {
    return reading === undefined
      ? { same: false, look: "", saving: saving() }
      : { same: holds(reading, look), look: nameOf(reading), saving: saving() };
  }
  let reacted = look.rest === "loaded" || (reading !== undefined && !holds(reading, look));
  for (;;) {
    const now = Date.now();
    const { document, content } = pending(page, activity, now);
    const loading = document || reading === undefined || !reading[4];
    if (loading) loadedAt = now;
    if (loading || content) {
      answeredAt = now;
      reacted = true;
    }
    const waited = now - startedAt;
    const quiet = reading !== undefined && reading[3] >= QUIET_MS;
    const complete =
      !content &&
      now - activity.answeredAt >= ANSWERED_MS &&
      (quiet || now - answeredAt >= RESTLESS_MS) &&
      (reacted || waited >= REACTION_MS);
    if (
      ended() ||
      waited >= DOCUMENT_MS ||
      (!loading && (complete || now - loadedAt >= CONTENT_MS))
    ) {
      const unanswered =
        look.rest === "reacted" &&
        activity.requests
          .entries()
          .some(
            ([request, askedAt]) =>
              askedAt > startedAt - ACTION_MS && CONTENT.has(request.resourceType()),
          );
      const name = reading === undefined ? "" : nameOf(reading);
      return { same: false, look: name, unanswered, saving: saving() };
    }
    await new Promise((resolve) => setTimeout(resolve, POLL_MS));
    reading = await readPage(activity, cdp);
    reacted ||= reading !== undefined && !holds(reading, look);
  }
};
