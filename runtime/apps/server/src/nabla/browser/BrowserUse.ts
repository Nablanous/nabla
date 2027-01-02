import {
  type PreviewAutomationOperation,
  type PreviewAutomationStatus,
  PreviewTabId,
} from "@nabla-engine/contracts";
import { isPrivateNetworkHost } from "@nabla-engine/shared/hostClassification";
import { normalizePreviewUrl } from "@nabla-engine/shared/preview";
import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Result from "effect/Result";
import * as Schedule from "effect/Schedule";
import * as Semaphore from "effect/Semaphore";

import type { McpThreadInvocationScope } from "../../mcp/McpInvocationContext.ts";
import * as PreviewAutomationBroker from "../../mcp/PreviewAutomationBroker.ts";
import { nablaAppAddresses } from "../appAddresses.ts";
import { type CallingTurn, LOOKS_ONLY, whileRunning } from "../callingTurn.ts";
import {
  type BrowserAction,
  type BrowserActionInput,
  type PageAction,
  readBrowserActions,
} from "./browserActions.ts";
import {
  type BrowserCalls,
  fillsAnew,
  lookAt,
  makePageView,
  openAddress,
  type PagePicture,
  type PageView,
  performStep,
  type StepDone,
  waitsForPage,
} from "./browserSteps.ts";
import { browserError, BrowserUseError } from "./BrowserUseError.ts";
import { describeChanges, findLines, listPage } from "./pageList.ts";
import { clip } from "./pageLines.ts";

export interface BrowserUseInput {
  readonly url?: string | undefined;
  readonly actions?: ReadonlyArray<BrowserActionInput> | undefined;
  readonly find?: string | undefined;
  readonly part?: number | undefined;
  readonly screenshot?: boolean | undefined;
  readonly tab?: string | undefined;
}

export interface BrowserUseCaller extends CallingTurn {
  readonly scope: McpThreadInvocationScope;
}

export interface BrowserUseReply {
  readonly text: string;
  readonly picture: PagePicture | undefined;
  /** Whether the text has words that the page wrote. */
  readonly quotes?: boolean;
}

export class BrowserUse extends Context.Service<
  BrowserUse,
  {
    readonly use: (
      caller: BrowserUseCaller,
      input: BrowserUseInput,
    ) => Effect.Effect<BrowserUseReply, BrowserUseError>;
  }
>()("@nabla-engine/server/nabla/browser/BrowserUse") {}

/** What one agent session knows of its tabs. */
interface AgentBrowser {
  readonly lock: Semaphore.Semaphore;
  readonly views: Map<PreviewTabId, PageView>;
  lastNumber: number;
}

const MAX_AGENTS = 100;
const MAX_ACTIONS = 40;
const MAX_MESSAGES = 5;
const SAVING_LIMIT_MS = 10_000;
const NEW_TAB = "new";
/** What shows more of a page and does nothing in it. */
const LOOKING: ReadonlySet<BrowserAction["kind"]> = new Set([
  "close",
  "go",
  "hover",
  "scroll",
  "wait",
]);

const SETTLED: StepDone = { before: undefined, stirs: false };

const fail = (detail: string) => Effect.fail(new BrowserUseError({ detail }));
/** What comes after `tab_2` in an id only tells one start of the engine from another. */
const tabName = (tabId: PreviewTabId) => /^tab_[^_]+/u.exec(tabId)?.[0] ?? tabId;
const tabNames = (status: PreviewAutomationStatus, except?: PreviewTabId) =>
  (status.tabs ?? [])
    .filter(({ tabId }) => tabId !== except)
    .map(({ tabId, url }) => `${tabName(tabId)} ${url ? clip(url, 120) : "(blank)"}`)
    .join("; ");

const isBlank = ({ list, url }: PageView) => list.length === 0 && /^(?:about:blank)?$/u.test(url);

/** What waits for an answer before the page goes on. */
const openQuestions = ({ dialog, fileChooser }: PreviewAutomationStatus) => {
  const questions: Array<string> = [];
  if (dialog !== undefined && dialog !== null) {
    const answers = ['{"dialog":"accept"}'];
    if (dialog.type !== "alert") answers.push('{"dialog":"dismiss"}');
    if (dialog.type === "prompt") answers.push('{"dialog":"<the text it asks for>"}');
    questions.push(
      `The page waits for an answer to its ${dialog.type} dialog "${clip(dialog.message, 500)}": ${answers.join(" or ")}.`,
    );
  }
  if (fileChooser !== undefined && fileChooser !== null) {
    questions.push('The page waits for a file: {"upload":["<full path>"]}.');
  }
  return questions;
};

/**
 * Errors since the agent last heard of them, for a page on this machine or its network: that is
 * what it builds itself. The errors of other sites are not its own.
 */
const newErrors = (view: PageView) => {
  const { console, network } = view;
  const since = view.heardAt;
  view.heardAt = [console, network]
    .map((entries) => entries.at(-1)?.timestamp ?? "")
    .reduce((left, right) => (left > right ? left : right), since);
  if (!isPrivateNetworkHost(URL.parse(view.url)?.hostname ?? "")) return [];
  const errors = [
    ...network.flatMap(({ errorText, failed, method, status, timestamp, url }) =>
      timestamp > since && (failed || (status ?? 0) >= 400) && errorText !== "net::ERR_ABORTED"
        ? [`Request failed: ${method} ${clip(url, 200)} ${status ?? errorText ?? ""}`]
        : [],
    ),
    ...console.flatMap(({ level, text, timestamp }) =>
      // The browser says of every failed request that it failed.
      timestamp > since && level === "error" && !text.startsWith("Failed to load resource")
        ? [`Console error: ${clip(text.replace(/\s+/gu, " "), 400)}`]
        : [],
    ),
  ];
  const more = errors.length - MAX_MESSAGES;
  return more > 0 ? [...errors.slice(0, MAX_MESSAGES), `… and ${more} more errors.`] : errors;
};

const sizeText = (bytes: number) =>
  bytes < 1_024
    ? `${bytes} bytes`
    : bytes < 1_024 ** 2
      ? `${Math.round(bytes / 1_024)} KB`
      : `${(bytes / 1_024 ** 2).toFixed(1)} MB`;

/** Files that the page gave since the agent last heard of one. */
const newFiles = (view: PageView, { downloads = [] }: PreviewAutomationStatus) =>
  downloads.filter(({ completedAt }) => completedAt > view.savedAt);

const tellFiles = (files: ReturnType<typeof newFiles>) =>
  files.length === 0
    ? []
    : [
        ...files
          .slice(-MAX_MESSAGES)
          .map(
            ({ fileName, path, sizeBytes }) =>
              `Saved "${clip(fileName, 200)}" (${sizeText(sizeBytes)}) as ${path}`,
          ),
        "It goes when the tab closes, so copy what should stay.",
      ];

export const makeBrowserUse = Effect.gen(function* () {
  const broker = yield* PreviewAutomationBroker.PreviewAutomationBroker;
  const agents = new Map<string, AgentBrowser>();
  const nablaApp = nablaAppAddresses();
  /** The browser refuses it as well, but in a tab that is open by then (D822). */
  const isNablaApp = (url: string) =>
    nablaApp.includes(
      Result.getOrElse(
        Result.try(() => normalizePreviewUrl(url)),
        () => url,
      ),
    );

  const agentOf = ({ thread }: McpThreadInvocationScope) => {
    const key = `${thread.providerSessionId}\u0000${thread.threadId}`;
    const agent = agents.get(key) ?? {
      lock: Semaphore.makeUnsafe(1),
      views: new Map(),
      lastNumber: 0,
    };
    // The one that called last is kept longest.
    agents.delete(key);
    agents.set(key, agent);
    for (const old of agents.keys()) {
      if (agents.size <= MAX_AGENTS) break;
      agents.delete(old);
    }
    return agent;
  };
  const viewOf = (agent: AgentBrowser, tabId: PreviewTabId) => {
    const view = agent.views.get(tabId) ?? makePageView(tabId);
    agent.views.set(tabId, view);
    return view;
  };

  const work = Effect.fn("BrowserUse.work")(function* (
    agent: AgentBrowser,
    caller: BrowserUseCaller,
    input: BrowserUseInput,
  ) {
    const actions = yield* Effect.fromResult(readBrowserActions(input.actions ?? [])).pipe(
      Effect.mapError((detail) => new BrowserUseError({ detail })),
    );
    if (actions.length > MAX_ACTIONS) {
      return yield* fail(`Send at most ${MAX_ACTIONS} actions in one call.`);
    }
    if (caller.readOnly && actions.some(({ kind }) => !LOOKING.has(kind))) {
      return yield* fail(
        `${LOOKS_ONLY} To follow a link, open its address with \`url\`; \`find\` shows it.`,
      );
    }
    if (input.tab === NEW_TAB && input.url === undefined) {
      return yield* fail("Pass a `url` to open in the new tab.");
    }
    if (input.url !== undefined && isNablaApp(input.url)) {
      return yield* fail(`${input.url} is Nabla's own app, which this browser does not open.`);
    }
    const steps = actions.filter((action): action is PageAction => action.kind !== "close");
    const closes = steps.length < actions.length;
    const call = <A>(
      operation: PreviewAutomationOperation,
      operationInput: unknown,
      tabId?: PreviewTabId,
      timeoutMs?: number,
    ) =>
      broker
        .invoke<A>({
          scope: caller.scope,
          operation,
          input: operationInput,
          ...(tabId === undefined ? {} : { tabId }),
          ...(timeoutMs === undefined ? {} : { timeoutMs }),
        })
        .pipe(Effect.mapError(browserError));
    const statusOf = (tabId?: PreviewTabId) => call<PreviewAutomationStatus>("status", {}, tabId);
    const calls: BrowserCalls = {
      invoke: (tabId, operation, operationInput, timeoutMs) =>
        call(operation, operationInput, tabId, timeoutMs),
      nextNumber: () => ++agent.lastNumber,
    };

    let status = yield* statusOf();
    // The tab of the last call may be closed by now.
    if (status.tabId === null) status = yield* statusOf();
    const asked = input.tab === NEW_TAB ? undefined : input.tab;
    if (asked !== undefined) {
      const tab = status.tabs?.find(({ tabId }) => tabId === asked || tabName(tabId) === asked);
      if (tab === undefined) {
        const open = tabNames(status);
        return yield* fail(
          `There is no tab "${asked}". ${open === "" ? "Pass `url` to open a page." : `Open tabs: ${open}.`}`,
        );
      }
      if (tab.tabId !== status.tabId) status = yield* statusOf(tab.tabId);
    }
    for (const tabId of agent.views.keys()) {
      if (status.tabs?.some((tab) => tab.tabId === tabId) !== true) agent.views.delete(tabId);
    }

    const { url } = input;
    if (url !== undefined) {
      const goesOn = asked !== undefined || status.control?.ownedByCaller === true;
      if (status.tabId === null || input.tab === NEW_TAB || !goesOn) {
        status = yield* call<PreviewAutomationStatus>("open", { reuseExistingTab: false });
      }
    }
    if (status.tabId === null) return yield* fail("No page is open. Pass `url` to open one.");
    let view = viewOf(agent, status.tabId);
    /** The last step whose outcome nobody has waited for. */
    let last = SETTLED;
    let problem: string | undefined;
    if (url !== undefined) {
      yield* openAddress(calls, view.tabId, url).pipe(
        Effect.catchIf(
          ({ reason }) => reason === "file",
          ({ detail }) =>
            Effect.sync(() => {
              problem = steps.length === 0 ? detail : `${detail} No action ran.`;
              last = { before: "", stirs: true };
            }),
        ),
      );
    }
    if (url !== undefined && problem === undefined) {
      // Whatever it had before, this page is new to the agent.
      view.look = "";
      yield* lookAt(calls, view, { rest: "loaded" }).pipe(
        // Its dialog is told below.
        Effect.catchIf(
          ({ reason }) => reason === "dialog",
          () => Effect.void,
        ),
      );
    }

    const notes: Array<string> = [];
    const known = new Set([view.tabId, ...(status.tabs ?? []).map(({ tabId }) => tabId)]);
    /** Goes on in a tab that a step opened, as the person's own browser would show it. */
    const follow = Effect.fn("BrowserUse.follow")(function* () {
      const now = yield* statusOf(view.tabId);
      const opened = now.tabs?.find(
        ({ openerTabId, tabId }) => openerTabId === view.tabId && !known.has(tabId),
      );
      if (opened === undefined) return now;
      known.add(opened.tabId);
      const popup = viewOf(agent, opened.tabId);
      yield* lookAt(calls, popup, { rest: "loaded" });
      if (isBlank(popup)) {
        const { saving } = yield* lookAt(calls, view, { rest: "now", glance: true });
        if (saving.length > 0 || newFiles(view, now).length > 0) {
          // The person's own browser also closes a window that only gave a file.
          yield* call("close", {}, popup.tabId);
          agent.views.delete(popup.tabId);
          return yield* statusOf(view.tabId);
        }
      }
      notes.push(`It opened a new tab, ${tabName(opened.tabId)}, and that is the current one now.`);
      view = popup;
      return yield* statusOf(view.tabId);
    });

    let done = 0;
    const written = new Set<number>();
    /** The look before the last step that the page may still answer with changes. */
    let unsettled = last.stirs ? last.before : undefined;
    for (const action of problem === undefined ? steps : []) {
      const step = Effect.gen(function* () {
        const waits = last.stirs && waitsForPage(action, last, view.list);
        if (unsettled !== undefined && (waits || fillsAnew(action, written))) {
          yield* lookAt(calls, view, { rest: "reacted", since: unsettled });
          last = SETTLED;
          unsettled = undefined;
          yield* follow();
        }
        return yield* performStep(calls, view, action, written);
      });
      const result = yield* Effect.result(step);
      if (Result.isFailure(result)) {
        const { detail, reason } = result.failure;
        const left = actions.length - done - 1;
        problem = `Action ${done + 1} ${reason === "step" ? detail : `did not work. ${detail}`}${left === 0 ? "" : ` The ${left} after it did not run.`}`;
        break;
      }
      const { before, note, wrote } = result.success;
      if (before !== undefined) last = result.success;
      if (last.stirs) unsettled = last.before;
      if (wrote !== undefined) written.add(wrote);
      if (note !== undefined) notes.push(note);
      done += 1;
    }

    const wantsPicture = input.screenshot === true;
    const looksOnly = actions.length === 0 && !wantsPicture;
    const fresh = { rest: "now", since: wantsPicture ? undefined : view.look } as const;
    const acted = view;
    let shown = yield* lookAt(
      calls,
      view,
      last.before === undefined ? fresh : { rest: "reacted", since: last.before },
      wantsPicture,
    ).pipe(
      Effect.repeat({
        // Who only looks while a file is being saved looks for that file.
        until: ({ saving }) => !looksOnly || saving.length === 0,
        times: SAVING_LIMIT_MS / 100,
        schedule: Schedule.spaced("100 millis"),
      }),
      Effect.result,
    );
    status = yield* follow().pipe(Effect.catch(() => statusOf()));
    if (view !== acted && wantsPicture) {
      shown = yield* Effect.result(lookAt(calls, view, { rest: "now" }, true));
    }
    const files = newFiles(view, status);
    view.savedAt = files.at(-1)?.completedAt ?? view.savedAt;
    const first = [
      ...(problem === undefined ? [] : [problem]),
      ...notes,
      ...tellFiles(files),
      ...openQuestions(status),
    ];
    if (Result.isFailure(shown)) {
      const { detail, reason } = shown.failure;
      if (reason !== "dialog") first.push(detail);
    } else if (shown.success.saving.length > 0) {
      const names = shown.success.saving.map((name) => `"${clip(name, 200)}"`).join(", ");
      first.push(`The browser still saves ${names}. Look again for where it is.`);
    }
    if ((view.look === "" || isBlank(view)) && first.length > 0) {
      const quotes = status.dialog !== undefined && status.dialog !== null;
      return { text: first.join("\n"), picture: undefined, quotes };
    }

    const { list, told } = view;
    view.told = list;
    const changes = told === undefined ? undefined : describeChanges(told, list);
    let body = changes ?? "";
    if (input.find !== undefined) {
      body = findLines(list, input.find) ?? `Nothing on the page has "${input.find}".`;
    } else if (changes === undefined || looksOnly || input.part !== undefined) {
      body = listPage(list, input.part);
    } else if (changes === "" && first.length === 0 && steps.length > 0) {
      body = "The actions ran. Nothing on the page changed.";
    }
    const unanswered = view === acted && Result.isSuccess(shown) && shown.success.unanswered;
    const header = [clip(view.title === "" ? "(no title)" : view.title, 200), clip(view.url, 300)];
    if (input.tab !== undefined || (status.tabs ?? []).length > 1) header.push(tabName(view.tabId));
    const errors = newErrors(view);
    // What the agent only just heard of would be gone with the tab.
    const holdsFiles =
      files.length > 0 || (Result.isSuccess(shown) && shown.success.saving.length > 0);
    const closed = closes && problem === undefined && !holdsFiles;
    if (closed) {
      yield* call("close", {}, view.tabId);
      agent.views.delete(view.tabId);
    }
    const others = closed || (looksOnly && url === undefined) ? tabNames(status, view.tabId) : "";
    return {
      text: [
        ...first,
        header.join(" · "),
        body,
        unanswered
          ? "The page still waits for its server. Look again before you repeat anything."
          : "",
        ...errors,
        closed ? "This tab is closed now." : closes && holdsFiles ? "The tab is still open." : "",
        others === "" ? "" : `Other tabs: ${others}`,
      ]
        .filter((line) => line !== "")
        .join("\n"),
      picture: Result.isSuccess(shown) ? shown.success.picture : undefined,
      quotes: true,
    };
  });

  return BrowserUse.of({
    use: Effect.fn("BrowserUse.use")(function* (caller, input) {
      const agent = agentOf(caller.scope);
      return yield* agent.lock
        .withPermit(work(agent, caller, input))
        .pipe(whileRunning(caller, () => fail("Stopped.")));
    }),
  });
});

export const layer = Layer.effect(BrowserUse, makeBrowserUse);
