import {
  type ComputerUseAnswer,
  type ComputerUseAnswerInput,
  type ComputerUseAnswerResult,
  type ComputerUseApp,
  type ComputerUseRequest,
  ComputerUseSettingsError,
  type ComputerUseSnapshot,
  type ServerSettings,
  type ThreadId,
} from "@nabla-engine/contracts";
import * as Clock from "effect/Clock";
import * as Context from "effect/Context";
import * as DateTime from "effect/DateTime";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Path from "effect/Path";
import * as Schedule from "effect/Schedule";
import * as Scope from "effect/Scope";
import * as Semaphore from "effect/Semaphore";
import * as Stream from "effect/Stream";
import * as SubscriptionRef from "effect/SubscriptionRef";

import * as ServerConfig from "../../config.ts";
import * as ServerSettingsService from "../../serverSettings.ts";
import { type CallingTurn, LOOKS_ONLY, whileRunning } from "../callingTurn.ts";
import { type ComputerActionInput, readActions, refOf } from "./computerActions.ts";
import { type ComputerDriver, makeComputerDriver } from "./ComputerDriver.ts";
import {
  ComputerDriverInstall,
  ComputerDriverInstallError,
  ComputerDriverUnsupportedError,
  makeComputerDriverInstall,
} from "./ComputerDriverInstall.ts";
import {
  baseName,
  findInstalledApps,
  findWindow,
  installedAppId,
  installedNamesCloseTo,
  installedProgram,
  isBrowser,
  isSharedFrame,
  programFileId,
  programFileOf,
  programPath,
  refusalFor,
  showsNabla,
  spokenNamesOf,
  windowAppId,
} from "./computerPolicy.ts";
import { ComputerUseError } from "./ComputerUseError.ts";
import {
  type ComputerWindows,
  isPicker,
  makeComputerWindows,
  UNKNOWN_PICKER,
  type WindowPicture,
  type WindowView,
} from "./ComputerWindows.ts";
import { appsOf, type DriverApp, type DriverWindow, windowsOf } from "./driverReplies.ts";
import { appsSpokenOf, maySpeakOfWindow, spokenAppsNote } from "./spokenApps.ts";
import { makeStartProgram } from "./startProgram.ts";
import { makeWindowHand, type WindowHand } from "./windowHand.ts";
import { choseMarked } from "./windowSteps.ts";
import { changesSince, describeUpdate, findRows, listRows } from "./windowUpdate.ts";

export interface ComputerUseInput {
  readonly app?: string | undefined;
  readonly actions?: ReadonlyArray<ComputerActionInput> | undefined;
  readonly find?: string | undefined;
  readonly screenshot?: boolean | undefined;
}

export interface ComputerUseCaller extends CallingTurn {
  readonly threadId: ThreadId;
  readonly fullAccess: boolean;
}

export interface ComputerUseReply {
  readonly text: string;
  readonly picture: WindowPicture | undefined;
  /** Whether the text has words that an app wrote. */
  readonly quotes?: boolean;
}

export class ComputerUse extends Context.Service<
  ComputerUse,
  {
    readonly use: (
      caller: ComputerUseCaller,
      input: ComputerUseInput,
    ) => Effect.Effect<ComputerUseReply, ComputerUseError>;
    /** What an agent should know of the programs a message speaks of, or "" for none. */
    readonly noteFor: (message: string) => Effect.Effect<string>;
    readonly snapshots: Stream.Stream<ComputerUseSnapshot>;
    readonly answer: (
      input: ComputerUseAnswerInput,
    ) => Effect.Effect<ComputerUseAnswerResult, ComputerUseSettingsError>;
    /** Fetches the driver again after a download that failed. */
    readonly install: Effect.Effect<void>;
  }
>()("@nabla-engine/server/nabla/computer/ComputerUse") {}

type DriverStartError = ComputerDriverInstallError | ComputerDriverUnsupportedError;

export interface ComputerUseOptions {
  readonly driver: ComputerDriver<DriverStartError>;
  /** Listing the installed apps takes seconds, so a second process does it meanwhile. */
  readonly lister: ComputerDriver<DriverStartError>;
  readonly hand: WindowHand;
  /** Starts a desktop app. */
  readonly startProgram: (app: DriverApp) => Effect.Effect<void, ComputerUseError>;
}

type Access = Pick<
  ServerSettings,
  "enableAgentComputerAccess" | "computerUseApps" | "computerUseRevokedAppIds"
>;

interface ThreadControl {
  readonly lock: Semaphore.Semaphore;
  readonly windows: ComputerWindows<DriverStartError>;
  /** Apps the person allowed for this thread, each by the one they were asked about. */
  readonly allowed: Map<string, string>;
  /** A row number can point into another app used on an earlier call. */
  appForCall: string | undefined;
  /** The advice its agent was given, each piece once and where it helps first. */
  readonly advised: Set<string>;
  /** A menu that a step of its agent left open: in whose turn, and how long it may stay. */
  leftMenu: { readonly caller: ComputerUseCaller; readonly until: number } | undefined;
}

const OFF = "Computer use is off. The person can turn it on in Settings > Computer use.";
const STOPPED = "Stopped.";
const UNSURE = "Some of the actions may have run, so look before you repeat them.";
const NO_PICTURE = "It gives no picture.";
const CUT = "It has more rows than could be read. A search or filter in the app may get to them.";
const UNCHANGED = "Nothing in the window changed yet. Look again before you repeat a step.";
const MISSED =
  "The app did not say in time what is in the window now, so its rows are from before. Look again.";
const CHOSEN = 'The entry is chosen now. { "press": "space" } changes its check mark.';
/** An agent that has read a window tends to do one entry of a job per call. */
const BATCHING =
  "Send all steps of the job in one `actions` list, for every entry. It stops where one fails.";
const PICKING =
  "`fill` a ComboBox with the text of an option, without opening it. An option it lacks is answered with all it has.";
const ANSWER_LIMIT = "5 minutes";
const DENIAL_STANDS_MS = 60_000;
/** An app stays with one agent this long after its last step, or until its turn ends. */
const APP_HOLD_MS = 60_000;
/** Longer than an app stays with an agent that has gone on to something else. */
const FREE_LIMIT = "70 seconds";
const FREE_POLL = "400 millis";
const MENU_POLL = "2 seconds";
const APPS_FRESH_MS = 10 * 60_000;
/** Listing the apps keeps a processor busy for seconds, which the engine's own start needs more. */
const FIRST_LISTING_DELAY = "30 seconds";
const MAX_ACTIONS = 40;
/** A turn waits no longer than this to learn which windows are open. */
const GLANCE_LIMIT = "600 millis";

const fail = (detail: string) => Effect.fail(new ComputerUseError({ detail }));
const quoted = (names: ReadonlyArray<string>) => names.map((name) => `"${name}"`).join(", ");
const frontFirst = (windows: ReadonlyArray<DriverWindow>) =>
  windows.toSorted((left, right) => (right.z_index ?? 0) - (left.z_index ?? 0));

/**
 * The answer when no window can be shown. What it still says of one, such as the title of a dialog
 * that closed or the options of a box, stands in quotation marks.
 */
const unseen = (lines: ReadonlyArray<string>): ComputerUseReply => {
  const text = lines.join("\n");
  return { text, picture: undefined, quotes: text.includes('"') };
};

/** Why agents never open an installed app. */
const installedRefusal = (app: DriverApp) => {
  const program = installedProgram(app);
  // A Store app names no program, but its package says what it is.
  const packaged = installedAppId(app).id.split("_")[0]?.split(".").at(-1) ?? "";
  return refusalFor(program === "" ? packaged : program, app.name);
};

export const makeComputerUse = Effect.fn("ComputerUse.make")(function* (
  options: ComputerUseOptions,
) {
  const { driver, hand, lister } = options;
  const install = yield* ComputerDriverInstall;
  const settings = yield* ServerSettingsService.ServerSettingsService;
  const serviceScope = yield* Scope.Scope;

  const threads = new Map<ThreadId, ThreadControl>();
  // A no stops this chat and suspends the Full access shortcut in other chats.
  let denials: Array<{ readonly threadId: ThreadId; readonly id: string; readonly until: number }> =
    [];
  /** The agent that is at work in an app. Two never share a window. */
  const holders = new Map<string, { readonly caller: ComputerUseCaller; until: number }>();
  const requests = yield* SubscriptionRef.make<ReadonlyArray<ComputerUseRequest>>([]);
  const waiting = new Map<
    string,
    { readonly request: ComputerUseRequest; readonly answer: Deferred.Deferred<ComputerUseAnswer> }
  >();
  let requestCount = 0;

  let listing:
    | { readonly at: number; readonly apps: Deferred.Deferred<ReadonlyArray<DriverApp>> }
    | undefined;
  let installed: ReadonlyArray<DriverApp> = [];
  /** Starts listing the installed apps unless a recent list is there or on its way. */
  const listApps = Effect.fn("ComputerUse.listApps")(function* () {
    const at = yield* Clock.currentTimeMillis;
    if (listing !== undefined && at - listing.at < APPS_FRESH_MS) return listing.apps;
    const apps = yield* Deferred.make<ReadonlyArray<DriverApp>>();
    listing = { at, apps };
    yield* lister.call("list_apps", {}, "40 seconds").pipe(
      Effect.map((reply) => appsOf(reply.structured)),
      Effect.catch((cause) =>
        Effect.logWarning("Could not list the installed apps.", { cause }).pipe(
          Effect.as<ReadonlyArray<DriverApp>>([]),
        ),
      ),
      Effect.tap((found) =>
        Effect.sync(() => {
          if (found.length > 0) installed = found;
          else listing = undefined;
        }),
      ),
      Effect.flatMap((found) => Deferred.succeed(apps, found)),
      Effect.onInterrupt(() => Deferred.succeed(apps, [])),
      Effect.forkIn(serviceScope),
    );
    return apps;
  });
  const installedApps = listApps().pipe(Effect.flatMap(Deferred.await));
  const findInstalled = Effect.fn("ComputerUse.findInstalled")(function* (query: string) {
    const found = findInstalledApps(installed, query);
    return found.length > 0 ? found : findInstalledApps(yield* installedApps, query);
  });

  // Settings are read from disk with their secrets, so cache the access policy here.
  let accessRevision = 0;
  let access: Access = {
    enableAgentComputerAccess: false,
    computerUseApps: [],
    computerUseRevokedAppIds: [],
  };
  /** Apps that were always allowed until the person took them off that list. */
  const takenBack = new Set<string>();
  /** Takes an app from the threads that asked for it too, as they have it by themselves. */
  const takeBack = (id: string) => {
    takenBack.add(id);
    for (const { allowed } of threads.values()) {
      for (const [app, asked] of allowed) {
        if (app !== id && asked !== id) continue;
        allowed.delete(app);
        takenBack.add(app);
      }
    }
  };
  const follow = Effect.fn("ComputerUse.followSettings")(function* (next: Access) {
    const wasOn = access.enableAgentComputerAccess;
    const before = access.computerUseApps;
    access = next;
    accessRevision += 1;
    for (const id of next.computerUseRevokedAppIds) takenBack.add(id);
    for (const { id } of next.computerUseApps) {
      takenBack.delete(id);
      if (denials.length > 0 && !before.some((app) => app.id === id)) {
        denials = denials.filter((entry) => entry.id !== id);
      }
    }
    for (const { id } of before) {
      if (!next.computerUseApps.some((app) => app.id === id)) takeBack(id);
    }
    if (next.enableAgentComputerAccess && !wasOn) yield* install.start;
    if (!next.enableAgentComputerAccess && wasOn) {
      threads.clear();
      holders.clear();
      for (const { answer } of waiting.values()) yield* Deferred.succeed(answer, "deny");
      yield* driver.stop;
      yield* hand.stop;
      yield* lister.stop;
    }
  });
  const changes = yield* settings.subscribeChanges;
  yield* settings.getSettings.pipe(
    Effect.flatMap(follow),
    Effect.catch((cause) =>
      Effect.logWarning("Could not read the computer use settings.", { cause }),
    ),
  );
  yield* changes.pipe(
    Stream.runForEach((next) => {
      const turnedOn = next.enableAgentComputerAccess && !access.enableAgentComputerAccess;
      // Windows checks a new program when it first starts, which takes seconds. This gets it done.
      return turnedOn ? Effect.andThen(follow(next), listApps()) : follow(next);
    }),
    Effect.forkScoped,
  );
  // The list names the apps an agent asks for, so it is there before the first one does.
  yield* Effect.suspend(() =>
    access.enableAgentComputerAccess ? Effect.asVoid(listApps()) : Effect.void,
  ).pipe(Effect.delay(FIRST_LISTING_DELAY), Effect.forkScoped);

  const appOf = Effect.fn("ComputerUse.appOf")(function* (
    window: Pick<DriverWindow, "app_name" | "title">,
    programFile: string | undefined,
  ) {
    // Only the list of apps tells the Store apps apart that share one program.
    if (isSharedFrame(window.app_name) && installed.length === 0) yield* installedApps;
    return windowAppId(window, programFile, installed);
  });

  /** By its app, or by the file it runs from when an agent started that. */
  const idsOf = (app: ComputerUseApp, programFile: string | undefined) =>
    programFile === undefined ? [app.id] : [app.id, programFileId(programFile).id];
  const isAllowed = (thread: ThreadControl, app: ComputerUseApp, programFile?: string) =>
    idsOf(app, programFile).some(
      (allowed) =>
        thread.allowed.has(allowed) || access.computerUseApps.some(({ id }) => id === allowed),
    );
  /** What a thread read of an app before is no way into it once the person took that back. */
  const refusalIn = (
    thread: ThreadControl,
    { process, programFile, title }: Pick<WindowView, "process" | "programFile" | "title">,
  ) => {
    if (!access.enableAgentComputerAccess) return OFF;
    const refusal = refusalFor(process, title);
    if (refusal !== undefined) return refusal;
    const app = windowAppId({ app_name: process, title }, programFile, installed);
    if (isAllowed(thread, app, programFile)) return undefined;
    if (idsOf(app, programFile).some((id) => takenBack.has(id))) {
      return `The person took ${app.name} back. Pass it as \`app\` to ask them again.`;
    }
    return thread.appForCall === app.id
      ? undefined
      : "Pass the app name to ask for access before using its rows.";
  };

  const threadOf = (threadId: ThreadId): ThreadControl => {
    const known = threads.get(threadId);
    if (known !== undefined) return known;
    const thread: ThreadControl = {
      lock: Semaphore.makeUnsafe(1),
      allowed: new Map(),
      appForCall: undefined,
      advised: new Set(),
      leftMenu: undefined,
      windows: makeComputerWindows({
        driver,
        hand,
        session: `chat-${threads.size + 1}-${++requestCount}`,
        changesPages: isBrowser,
        accessRevision: () => accessRevision,
        isNabla: ({ app_name, title }) => showsNabla(app_name, title),
        appName: (window) => windowAppId(window, undefined, installed).name,
        refusal: (window) => (threads.get(threadId) === thread ? refusalIn(thread, window) : OFF),
      }),
    };
    threads.set(threadId, thread);
    return thread;
  };

  const ask = Effect.fn("ComputerUse.ask")(function* (threadId: ThreadId, app: ComputerUseApp) {
    const request: ComputerUseRequest = {
      id: `computer-use-${++requestCount}`,
      threadId,
      app,
      createdAt: DateTime.formatIso(yield* DateTime.now),
    };
    const answer = yield* Deferred.make<ComputerUseAnswer>();
    waiting.set(request.id, { request, answer });
    yield* SubscriptionRef.update(requests, (open) => [...open, request]);
    return yield* Deferred.await(answer).pipe(
      Effect.timeoutOption(ANSWER_LIMIT),
      Effect.map(Option.getOrUndefined),
      Effect.ensuring(
        Effect.suspend(() => {
          waiting.delete(request.id);
          return SubscriptionRef.update(requests, (open) =>
            open.filter(({ id }) => id !== request.id),
          );
        }),
      ),
    );
  });

  /** Full access lasts for this call only. A refusal or revocation still stands. */
  const permit = Effect.fn("ComputerUse.permit")(function* (
    thread: ThreadControl,
    { threadId, fullAccess }: ComputerUseCaller,
    app: ComputerUseApp,
    programFile?: string,
    // A request by path needs its own grant, but a refusal by program name still applies.
    program: ComputerUseApp = app,
  ) {
    const denied = `The person did not allow ${app.name}. Work without it, or ask them why.`;
    const ids = idsOf(program, programFile);
    const now = yield* Clock.currentTimeMillis;
    if (denials.length > 0) denials = denials.filter(({ until }) => until > now);
    const recent = denials.filter(({ id }) => ids.includes(id));
    if (recent.some((entry) => entry.threadId === threadId)) return yield* fail(denied);
    if (isAllowed(thread, app, programFile)) return;
    if (fullAccess && recent.length === 0 && !ids.some((id) => takenBack.has(id))) return;
    const answer = yield* ask(threadId, app);
    if (!access.enableAgentComputerAccess) return yield* fail(OFF);
    if (answer === undefined) {
      return yield* fail(
        `Nobody answered whether you may use ${app.name}. The person can answer when you ask again.`,
      );
    }
    if (answer === "deny") {
      const until = (yield* Clock.currentTimeMillis) + DENIAL_STANDS_MS;
      denials.push({ threadId, id: app.id, until });
      return yield* fail(denied);
    }
    thread.allowed.set(app.id, app.id);
  });

  const isTaken = Effect.fn("ComputerUse.isTaken")(function* (
    threadId: ThreadId,
    app: ComputerUseApp,
  ) {
    const holder = holders.get(app.id);
    if (holder === undefined || holder.caller.threadId === threadId) return false;
    if (holder.until <= (yield* Clock.currentTimeMillis)) return false;
    // By the time the answer is there, a third agent may have taken it.
    return (yield* holder.caller.isRunning) || holders.get(app.id) !== holder;
  });
  /** A job in an app is mostly done in seconds, so an agent waits for the one before it. */
  const awaitFree = (threadId: ThreadId, app: ComputerUseApp) =>
    isTaken(threadId, app).pipe(
      Effect.repeat({ while: (taken) => taken, schedule: Schedule.spaced(FREE_POLL) }),
      Effect.timeoutOption(FREE_LIMIT),
      Effect.flatMap((free) =>
        Option.isSome(free)
          ? Effect.void
          : fail(
              `Another agent is using ${app.name}. Try again later, or go on with something else.`,
            ),
      ),
    );
  const hold = Effect.fn("ComputerUse.hold")(function* (
    caller: ComputerUseCaller,
    app: ComputerUseApp,
  ) {
    yield* awaitFree(caller.threadId, app);
    holders.set(app.id, { caller, until: Infinity });
  });
  /** Starts the time after which the apps of an agent go to another one. */
  const pause = Effect.fn("ComputerUse.pause")(function* (threadId: ThreadId) {
    const until = (yield* Clock.currentTimeMillis) + APP_HOLD_MS;
    for (const holder of holders.values()) {
      if (holder.caller.threadId === threadId) holder.until = Math.min(holder.until, until);
    }
  });

  const openApps = Effect.fn("ComputerUse.openApps")(function* (thread: ThreadControl) {
    const windows = yield* thread.windows.list;
    const names = new Map<string, { readonly name: string; readonly titles: Array<string> }>();
    for (const window of frontFirst(windows)) {
      if (isPicker(window.app_name) || refusalFor(window.app_name, window.title) !== undefined)
        continue;
      const programFile = thread.windows.programFile(window);
      const app = windowAppId(window, programFile, installed);
      const entry = names.get(app.id) ?? { name: app.name, titles: [] };
      names.set(app.id, entry);
      // What a window is about stays with the person until they allow its app.
      if (isAllowed(thread, app, programFile)) entry.titles.push(window.title);
    }
    const lines = [...names.values()].map(({ name, titles }) =>
      titles.length === 0 ? `- ${name}` : `- ${name}: ${quoted(titles)}`,
    );
    return {
      text: [
        lines.length === 0 ? "No app has a window open." : "Open apps, front first:",
        ...lines,
        "Pass `app` to use one of them or to open another installed app.",
      ].join("\n"),
      picture: undefined,
      // A Store app that Windows does not list is named by its window's title.
      quotes: lines.length > 0,
    } satisfies ComputerUseReply;
  });

  /** The open window of the program at a path. */
  const windowOfFile = Effect.fn("ComputerUse.windowOfFile")(function* (
    thread: ThreadControl,
    windows: ReadonlyArray<DriverWindow>,
    file: string,
  ) {
    const program = baseName(file).toLowerCase();
    let unknown: DriverWindow | undefined;
    for (const window of frontFirst(windows)) {
      if (window.app_name.toLowerCase() !== program) continue;
      const { programFile } = yield* thread.windows.open(window);
      if (programFile === undefined) unknown ??= window;
      else if (programFile.toLowerCase() === file.toLowerCase()) return { window, sure: true };
    }
    // Windows does not say where a program of an administrator runs from.
    return unknown === undefined ? undefined : { window: unknown, sure: true };
  });

  /** The open window that an agent means, among those it may use. */
  const openWindowFor = Effect.fn("ComputerUse.openWindowFor")(function* (
    thread: ThreadControl,
    query: string,
  ) {
    const windows = yield* thread.windows.list;
    const usable = windows.filter(
      (window) => refusalFor(window.app_name, window.title) === undefined,
    );
    const file = programFileOf(query);
    const open =
      file === undefined ? findWindow(usable, query) : yield* windowOfFile(thread, usable, file);
    if (open?.sure === true) return { usable, open };
    const refused = file === undefined ? findWindow(windows, query) : undefined;
    if (refused?.sure === true) {
      return yield* fail(refusalFor(refused.window.app_name, refused.window.title) ?? OFF);
    }
    return { usable, open };
  });

  const nothingCalled = (query: string) => {
    const usable = installed.filter((app) => installedRefusal(app) === undefined);
    const close = installedNamesCloseTo(usable, query);
    const hint = close.length === 0 ? "" : ` Installed, and close to it: ${quoted(close)}.`;
    return `No window or installed app is called "${query}".${hint}`;
  };

  /** The window an agent means, opened when its app is not. */
  const windowFor = Effect.fn("ComputerUse.windowFor")(function* (
    thread: ThreadControl,
    caller: ComputerUseCaller,
    query: string,
  ) {
    const file = programFileOf(query);
    const before = yield* openWindowFor(thread, query);
    if (before.open?.sure === true) return before.open.window;
    const fitting: ReadonlyArray<DriverApp> =
      file === undefined
        ? yield* findInstalled(query)
        : [{ name: baseName(file), kind: "desktop", launch_path: file }];
    // Reading what is installed can take seconds, and an app that was starting is open by then.
    const { usable, open } = file === undefined ? yield* openWindowFor(thread, query) : before;
    if (open?.sure === true) return open.window;
    const found = fitting.filter((candidate) => installedRefusal(candidate) === undefined);
    if (found.length === 0 && fitting[0] !== undefined) {
      return yield* fail(installedRefusal(fitting[0]) ?? OFF);
    }
    const [app, ...others] = found;
    if (app === undefined || others.length > 0) {
      if (open !== undefined) return open.window;
      return yield* fail(
        app === undefined
          ? `${nothingCalled(query)}\n${(yield* openApps(thread)).text}`
          : `Several apps fit "${query}": ${quoted(found.slice(0, 8).map(({ name }) => name))}. Name one.`,
      );
    }

    const installedId = installedAppId(app);
    const identity = file === undefined ? installedId : programFileId(file);
    const program = installedProgram(app).toLowerCase();
    const running = frontFirst(
      usable.filter((window) =>
        isSharedFrame(window.app_name)
          ? windowAppId(window, undefined, [app]).id === identity.id
          : program !== "" && window.app_name.toLowerCase() === program,
      ),
    )[0];
    if (running !== undefined && file === undefined) return running;

    if (caller.readOnly) return yield* fail(`${identity.name} is not open. ${LOOKS_ONLY}`);
    const launchFile = file ?? programFileOf(programPath(app.launch_path ?? "") ?? "");
    yield* permit(thread, caller, identity, launchFile, installedId);
    const launched = yield* thread.windows.launch({
      name: identity.name,
      // With another program of that name open, only a new window is the right one.
      program: program === "" || running !== undefined ? undefined : program,
      start:
        /^shell:appsfolder\\(.+![^!]+)$/iu.exec(app.launch_path ?? "")?.[1] ??
        options.startProgram(app),
    });
    // The driver knows the window it opened, whatever the window calls itself.
    if (launched.own && isAllowed(thread, identity)) {
      thread.allowed.set((yield* appOf(launched.window, undefined)).id, identity.id);
    }
    return launched.window;
  });

  const rowsText = (view: WindowView, find: string | undefined) => {
    if (view.rows.length === 0) {
      const why = view.silentUntil > 0 ? "takes too long to list its" : "lists no";
      return `This window ${why} controls. Point at the picture with [x,y], or type and press keys.`;
    }
    const found = find === undefined ? undefined : findRows(view.rows, find);
    const text =
      found?.matches === 0
        ? `Nothing among its ${view.rows.length} rows has "${find}".`
        : listRows(found?.rows ?? view.rows);
    return [text, ...(view.missed ? [MISSED] : []), ...(view.cut ? [CUT] : [])].join("\n");
  };

  /** A window that lists no controls is told by its picture, when it gives one. */
  const pictureOf = (thread: ThreadControl, view: WindowView) =>
    view.rows.length > 0
      ? Effect.undefined
      : thread.windows
          .picture(view)
          .pipe(Effect.catchTags({ ComputerUseError: () => Effect.undefined }));

  const advice = ({ advised }: ThreadControl, views: ReadonlyArray<WindowView>) => {
    const lists = views.some(({ rows }) => rows.some(({ role }) => role === "ComboBox"));
    const fresh = [BATCHING, ...(lists ? [PICKING] : [])].filter((text) => !advised.has(text));
    for (const text of fresh) advised.add(text);
    return fresh;
  };

  const otherWindows = (thread: ThreadControl, shown: ReadonlyArray<WindowView>) => {
    const titles = thread.windows
      .known()
      .filter(({ pid, app_name }) => pid === shown.at(-1)?.pid && !isPicker(app_name))
      .filter(({ window_id }) => !shown.some(({ id }) => id === window_id))
      .map((window) => window.title);
    return titles.length === 0 ? [] : [`Its other windows: ${quoted(titles.slice(0, 8))}`];
  };

  const work = Effect.fn("ComputerUse.work")(function* (
    thread: ThreadControl,
    caller: ComputerUseCaller,
    input: ComputerUseInput,
  ) {
    const actions = yield* Effect.fromResult(readActions(input.actions ?? [])).pipe(
      Effect.mapError((detail) => new ComputerUseError({ detail })),
    );
    if (actions.length > MAX_ACTIONS) {
      return yield* fail(`Send at most ${MAX_ACTIONS} actions in one call.`);
    }
    if (actions.length > 0 && caller.readOnly) {
      return yield* fail(`${LOOKS_ONLY} Leave out \`actions\` until the plan is approved.`);
    }
    const { windows } = thread;
    const wantsPicture = input.screenshot === true;
    yield* Effect.forkIn(hand.warm, serviceScope);
    yield* windows.begin;
    yield* Effect.asVoid(listApps());

    if (input.app === undefined && actions.length === 0) {
      if (input.find === undefined && !wantsPicture) {
        return yield* openApps(thread);
      }
    }
    let start = windows.current();
    if (input.app !== undefined) {
      start = yield* windows.open(yield* windowFor(thread, caller, input.app));
    } else if (start !== undefined && (isBrowser(start.process) || isPicker(start.process))) {
      // The person may have turned it to another page since.
      yield* windows.renew(start);
    }
    if (start === undefined) {
      return yield* fail("Pass `app` first: the name of a window or of an installed app.");
    }
    const owner = windows.appView(start);
    if (owner === undefined) return yield* fail(UNKNOWN_PICKER);
    const { process, programFile, title } = owner;
    const app = yield* appOf({ app_name: process, title }, programFile);
    const refusal = refusalFor(process, title) ?? refusalFor(start.process, start.title);
    if (refusal !== undefined) return yield* fail(refusal);
    yield* awaitFree(caller.threadId, app);
    yield* permit(thread, caller, app, programFile);
    thread.appForCall = app.id;
    yield* hold(caller, app);
    // The person may have left the approval card open while the dialog changed hands.
    if (isPicker(start.process)) {
      yield* windows.renew(start);
      if (windows.appView(start) !== owner) return yield* fail(UNKNOWN_PICKER);
    }
    yield* Effect.forkIn(windows.hurry(start), serviceScope, { startImmediately: true });

    if (actions.length === 0) {
      const image = yield* windows.look(start, {
        picture: wantsPicture,
        asked: true,
        settled: true,
      });
      const refusedNow = windows.refusalOf(start);
      if (refusedNow !== undefined) return yield* fail(refusedNow);
      const picture = image ?? (yield* pictureOf(thread, start));
      const dialogs = yield* windows.dialogsOver(start);
      const shown = [...dialogs, start];
      for (const view of shown) {
        const refusal = windows.refusalOf(view);
        if (refusal !== undefined) return yield* fail(refusal);
      }
      windows.use(shown[0]);
      for (const view of shown) view.told = view.rows;
      // A point in the picture of the window behind is none in the dialog.
      if (picture !== undefined) for (const dialog of dialogs) dialog.shown = undefined;
      const pictured = picture === undefined ? NO_PICTURE : `The picture is of "${start.title}".`;
      return {
        text: [
          ...shown.flatMap((view, index) => [
            index === 0 ? view.title : `Behind it, until that is closed: ${view.title}`,
            rowsText(view, input.find),
          ]),
          ...otherWindows(thread, shown),
          ...(caller.readOnly ? [] : advice(thread, shown)),
          ...(wantsPicture && (picture === undefined || dialogs.length > 0) ? [pictured] : []),
        ].join("\n"),
        picture,
        quotes: true,
      } satisfies ComputerUseReply;
    }

    windows.use(start);
    const performed = yield* windows
      .perform(start, actions)
      .pipe(
        Effect.mapError(({ message }) => new ComputerUseError({ detail: `${message} ${UNSURE}` })),
      );
    const lines: Array<string> = [];
    if (performed.problem !== undefined) {
      const left = actions.length - performed.done - 1;
      lines.push(
        `Action ${performed.done + 1} ${performed.problem}${left === 0 ? "" : ` The ${left} after it did not run.`}`,
      );
    }
    const settled = yield* windows
      .settle(performed, { picture: wantsPicture })
      .pipe(Effect.catch(({ message }) => Effect.succeed(message)));
    if (typeof settled === "string") {
      windows.use(performed.view);
      if (performed.problem === undefined) lines.push("The actions ran.");
      lines.push(settled);
      return unseen(lines);
    }
    windows.use(settled.view);
    if (settled.closed !== undefined && performed.problem?.includes("closed") !== true) {
      lines.push(`"${settled.closed}" closed.`);
    }
    const { view } = settled;
    if (view === undefined) {
      lines.push(`${app.name} has no window open any more.`);
      return {
        text: lines.join("\n"),
        picture: undefined,
        quotes: true,
      } satisfies ComputerUseReply;
    }
    if (settled.refusal !== undefined) {
      if (performed.problem?.endsWith(settled.refusal) !== true) lines.push(settled.refusal);
      return unseen(lines);
    }
    const picture = settled.picture ?? (yield* pictureOf(thread, view));
    // An agent that asks for a row nothing has gets the whole list, to go on without another call.
    const wanted = performed.problem === undefined ? undefined : refOf(actions[performed.done]!);
    const lost =
      performed.lost || (wanted !== undefined && !view.rows.some(({ ref }) => ref === wanted));
    const update =
      view.told === undefined || view.told.length === 0 || lost
        ? undefined
        : describeUpdate(changesSince(view.told, view.rows));
    lines.push(view.title);
    if (input.find !== undefined || update === undefined) lines.push(rowsText(view, input.find));
    else if (update !== "" || view.missed) {
      lines.push(...(update === "" ? [] : [update]), ...(view.missed ? [MISSED] : []));
    } else if (settled.closed !== undefined) lines.push("Nothing else changed.");
    else if (performed.problem === undefined) {
      lines.push(choseMarked(view, performed.last) ? CHOSEN : UNCHANGED);
    }
    if (wantsPicture && picture === undefined) lines.push(NO_PICTURE);
    view.told = view.rows;
    const behind = yield* windows.changedBehind(view);
    const refusedNow = windows.refusalOf(view);
    if (refusedNow !== undefined) return yield* fail(refusedNow);
    const there = behind?.told && describeUpdate(changesSince(behind.told, behind.rows));
    if (behind !== undefined && there) {
      lines.push(`What changed behind it, in ${behind.title}:`, there);
      behind.told = behind.rows;
    }
    return { text: lines.join("\n"), picture, quotes: true } satisfies ComputerUseReply;
  });

  const closeLeft = Effect.fn("ComputerUse.closeLeft")(function* (thread: ThreadControl) {
    const { leftMenu } = thread;
    if (leftMenu === undefined) return;
    const isFresh = leftMenu.until > (yield* Clock.currentTimeMillis);
    if (isFresh && (yield* leftMenu.caller.isRunning)) return;
    thread.leftMenu = undefined;
    yield* thread.windows.closeMenus;
  });
  /** An open menu lies in front of all that the person has, so it goes once its agent is done. */
  const watchMenu = Effect.fn("ComputerUse.watchMenu")(function* (
    thread: ThreadControl,
    caller: ComputerUseCaller,
    { actions = [] }: ComputerUseInput,
  ) {
    const isWatched = thread.leftMenu !== undefined;
    // One that was open before may be the person's own.
    const isLeft = (isWatched || actions.length > 0) && thread.windows.leavesOpen();
    const until = (yield* Clock.currentTimeMillis) + APP_HOLD_MS;
    thread.leftMenu = isLeft ? { caller, until } : undefined;
    if (!isLeft || isWatched) return;
    yield* thread.lock.withPermit(closeLeft(thread)).pipe(
      Effect.repeat({
        while: () => thread.leftMenu !== undefined,
        schedule: Schedule.spaced(MENU_POLL),
      }),
      Effect.forkIn(serviceScope),
    );
  });

  const use: ComputerUse["Service"]["use"] = Effect.fn("ComputerUse.use")(
    function* (caller, input) {
      if (!access.enableAgentComputerAccess) return yield* fail(OFF);
      const thread = threadOf(caller.threadId);
      const working = work(thread, caller, input).pipe(
        Effect.tap(() => watchMenu(thread, caller, input)),
        Effect.onInterrupt(() => thread.windows.closeMenus),
        Effect.ensuring(
          Effect.sync(() => {
            thread.appForCall = undefined;
          }),
        ),
        Effect.ensuring(Effect.andThen(thread.windows.putBack, pause(caller.threadId))),
      );
      return yield* thread.lock.withPermit(working).pipe(
        Effect.tap(() => Effect.sync(thread.windows.answer)),
        whileRunning(caller, () => fail(STOPPED)),
      );
    },
    Effect.mapError((error) =>
      error._tag === "ComputerUseError" ? error : new ComputerUseError({ detail: error.message }),
    ),
  );

  /** Goes on by itself beyond the limit, as a call that is broken off ends the driver. */
  const openWindows = driver.call("list_windows", {}).pipe(
    Effect.map((reply) => windowsOf(reply.structured)),
    Effect.orElseSucceed((): ReadonlyArray<DriverWindow> => []),
    Effect.forkIn(serviceScope),
    Effect.flatMap((listed) => Fiber.join(listed).pipe(Effect.timeoutOption(GLANCE_LIMIT))),
    Effect.map(Option.getOrElse((): ReadonlyArray<DriverWindow> => [])),
  );
  const noteFor: ComputerUse["Service"]["noteFor"] = Effect.fn("ComputerUse.noteFor")(
    function* (message) {
      if (!access.enableAgentComputerAccess) return "";
      const windows = maySpeakOfWindow(message) ? yield* openWindows : [];
      return spokenAppsNote(
        appsSpokenOf(message, {
          installed: installed
            .filter((app) => installedRefusal(app) === undefined)
            .filter((app) => !isBrowser(installedProgram(app)))
            .map(({ name }) => name),
          open: windows
            .filter(({ app_name, title }) => refusalFor(app_name, title) === undefined)
            .filter(({ app_name }) => !isBrowser(app_name))
            .flatMap(spokenNamesOf),
        }),
      );
    },
  );

  const answer: ComputerUse["Service"]["answer"] = Effect.fn("ComputerUse.answer")(function* ({
    requestId,
    answer: given,
  }) {
    const open = waiting.get(requestId);
    if (open === undefined) return { answered: false };
    if (given === "always") {
      const { app } = open.request;
      yield* settings
        .withSettingsSnapshot((current) => Effect.succeed(current.computerUseApps))
        .pipe(
          Effect.flatMap((apps) =>
            settings.updateSettings({
              computerUseApps: [...apps.filter(({ id }) => id !== app.id), app],
            }),
          ),
          Effect.mapError((cause) => new ComputerUseSettingsError({ cause })),
        );
    }
    return { answered: yield* Deferred.succeed(open.answer, given) };
  });

  return ComputerUse.of({
    use,
    noteFor,
    answer,
    install: install.start,
    snapshots: Stream.zipLatestWith(
      install.changes,
      SubscriptionRef.changes(requests),
      (driverState, open): ComputerUseSnapshot => ({ driver: driverState, requests: open }),
    ),
  });
});

export const layer = Layer.effect(
  ComputerUse,
  Effect.gen(function* () {
    const config = yield* ServerConfig.ServerConfig;
    const path = yield* Path.Path;
    const install = yield* makeComputerDriverInstall({ baseDir: config.baseDir });
    const home = path.join(config.stateDir, "computer-use");
    return yield* makeComputerUse({
      driver: yield* makeComputerDriver({ executable: install.executable, home }),
      lister: yield* makeComputerDriver({
        executable: install.executable,
        home,
        idleTimeToLive: "5 seconds",
      }),
      hand: yield* makeWindowHand({ home }),
      startProgram: yield* makeStartProgram,
    }).pipe(Effect.provideService(ComputerDriverInstall, install));
  }),
);
