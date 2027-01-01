/**
 * Which accounts can take a child now (interface section 8, D906). A provider still calls an
 * account ready when its plan is used up or its subscription has ended. So this reads the usage the
 * engine already holds and remembers what the last turns ran into. Only the doors that agents start
 * threads through ask it: a person's chat runs where they put it.
 */
import type {
  NablaEngineClosed,
  OrchestrationV2ProviderFailure,
  OrchestrationV2Run,
  ProviderInstanceId,
  ServerProvider,
} from "@nabla-engine/contracts";
import type { ProviderInstance } from "@nabla-engine/provider-core/server/driver";
import type { ProviderAdapterV2Event } from "@nabla-engine/provider-core/server/ProviderAdapter";
import { writeFileStringAtomically } from "@nabla-engine/shared/atomicWrite";
import { currentModelSlug } from "@nabla-engine/shared/model";
import {
  accountKeyResolver,
  exhaustedUsageWindow,
  nativeReport,
} from "@nabla-engine/shared/usageLimits";
import * as Context from "effect/Context";
import * as DateTime from "effect/DateTime";
import * as Digest from "effect/crypto/Digest";
import * as Effect from "effect/Effect";
import * as Hex from "effect/encoding/Hex";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import * as PubSub from "effect/PubSub";
import * as Ref from "effect/Ref";
import * as Schema from "effect/Schema";
import * as Semaphore from "effect/Semaphore";
import * as Stream from "effect/Stream";

import * as ServerConfig from "../config.ts";
import { CLAUDE_PLAN_REFUSAL_PREFIXES } from "../orchestration-v2/WireProjection.ts";
import { windowLimitsModel } from "../provider/claudeUsageLimits.ts";
import * as ProviderRegistry from "../provider/ProviderRegistry.ts";

/** Under the engine state folder. */
export const STOPS_FILE = "nabla-account-stops.json";

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
/** A limit that names no reset and shows in no window may be a short rush (429). */
const UNTOLD = 10 * MINUTE;
/** A named reset that the usage does not bear out is tried again after this, as Nabla does (4.14). */
const UNSEEN = 6 * HOUR;
/** A refusal that the usage does not explain is tried again after this. */
const UNEXPLAINED = HOUR;

const Stop = Schema.Struct({
  /** A digest of the login: the file names nobody. */
  account: Schema.String,
  why: Schema.Literals(["limit", "refused"]),
  /** Closer cause of a refusal, when known. Absent on older files and unknown refusals. */
  because: Schema.optionalKey(Schema.Literal("plan")),
  /** Null is the whole account, while its usage cannot be read to tell more. */
  model: Schema.NullOr(Schema.String),
  at: Schema.Number,
  /** Null holds until the account is seen to answer again. */
  until: Schema.NullOr(Schema.Number),
});
type Stop = typeof Stop.Type;

const StopsFile = Schema.fromJsonString(
  Schema.Struct({ version: Schema.Literal(1), stops: Schema.Array(Stop) }),
);
const decodeStops = Schema.decodeEffect(StopsFile);
const encodeStops = Schema.encodeEffect(StopsFile);

/** Why an account takes no child for a model, and when it does again, if anything tells. */
export type Closed = Pick<Stop, "why" | "until" | "because">;
export type ClosedFor = (provider: ServerProvider, model: string) => Closed | undefined;

export const toWireClosed = (closed: Closed): NablaEngineClosed => ({
  why: closed.why,
  until: closed.until === null ? null : DateTime.formatIso(DateTime.makeUnsafe(closed.until)),
  ...(closed.because === undefined ? {} : { because: closed.because }),
});

interface EndedTurn {
  readonly instanceId: ProviderInstanceId;
  readonly event: Extract<ProviderAdapterV2Event, { readonly type: "turn.terminal" }>;
  readonly getInstance: (id: ProviderInstanceId) => Effect.Effect<ProviderInstance | undefined>;
  readonly run: Effect.Effect<OrchestrationV2Run | undefined>;
}

const refreshUsage = (instance: ProviderInstance | undefined) =>
  (instance?.snapshot.refreshUsage ?? Effect.void).pipe(Effect.ignoreCause({ log: true }));

export class NablaAccountRoom extends Context.Reference<{
  /** Learns from a turn's end, and reads the usage again when it ended at a limit. */
  readonly turnEnded: (turn: EndedTurn) => Effect.Effect<void>;
  readonly closedFor: Effect.Effect<ClosedFor>;
  /** Fires whenever remembered account stops change, so clients update without a refresh. */
  readonly changes?: Stream.Stream<void>;
}>("@nabla-engine/server/nabla/NablaAccountRoom", {
  defaultValue: () => ({
    turnEnded: ({ event, instanceId, getInstance }) =>
      event.status === "failed" && event.failure.class === "usage_limit"
        ? Effect.flatMap(getInstance(event.failure.accountInstanceId ?? instanceId), refreshUsage)
        : Effect.void,
    closedFor: Effect.succeed(() => undefined),
    changes: Stream.empty,
  }),
}) {}

/** Marks each enabled provider whose account takes no work for any model (D906). */
export const withClosedAccounts = Effect.fn("NablaAccountRoom.withClosedAccounts")(function* (
  providers: ReadonlyArray<ServerProvider>,
  room?: Context.Service.Shape<typeof NablaAccountRoom>,
) {
  const closedFor = yield* (room ?? (yield* NablaAccountRoom)).closedFor;
  return providers.map((provider) => {
    const closed = provider.enabled ? closedForAll(provider, closedFor) : undefined;
    if (closed !== undefined) return { ...provider, closed: toWireClosed(closed) };
    if (provider.closed === undefined) return provider;
    const { closed: _dropped, ...open } = provider;
    return open;
  });
});

/**
 * One name for each login, as the usage page tells them apart. Several instances may share one, and
 * an agent's instance changes it when the agent moves.
 */
export const accountNames = (providers: ReadonlyArray<ServerProvider>) => {
  const nameOf = accountKeyResolver(providers.filter(({ enabled }) => enabled).map(nativeReport));
  return (provider: ServerProvider): string => {
    const { driver, auth, instanceId } = provider;
    // Behind an endpoint of its own the login pays for nothing.
    const login = auth.endpoint === undefined ? nameOf(nativeReport(provider)) : null;
    if (login !== null) return login;
    // The Antigravity CLI holds one Google sign-in for the whole computer (interface 6c).
    return driver === "antigravity" && auth.type === "oauth-personal"
      ? `${driver}:${auth.type}`
      : `${driver}:instance:${instanceId}`;
  };
};

/** What closes an account for every model it lists: the stop that ends first. */
export const closedForAll = (
  provider: ServerProvider,
  closedFor: ClosedFor,
): Closed | undefined => {
  const slugs = provider.models.length === 0 ? [""] : provider.models.map(({ slug }) => slug);
  let first: Closed | undefined;
  for (const slug of slugs) {
    const closed = closedFor(provider, slug);
    if (closed === undefined) return undefined;
    if (first === undefined || (closed.until ?? Infinity) < (first.until ?? Infinity)) {
      first = closed;
    }
  }
  return first;
};

const REFUSAL =
  /^(?:api_error_40[123]|unauthorized|UNAUTHENTICATED|PERMISSION_DENIED|40[123]\b.*)$/;

const isPlanRefusal = (message: string) =>
  CLAUDE_PLAN_REFUSAL_PREFIXES.some((prefix) => message.startsWith(prefix));

/** Whether a turn's failure means its plan is full or the provider turned its account away. */
export const whyOf = ({
  class: kind,
  code,
  message,
}: Pick<OrchestrationV2ProviderFailure, "class" | "code" | "message">): Closed["why"] | undefined =>
  kind === "usage_limit"
    ? "limit"
    : REFUSAL.test(code ?? "") ||
        isPlanRefusal(message) ||
        message.startsWith("Credit balance is too low")
      ? "refused"
      : undefined;

type Reading = ServerProvider["usageLimits"];
const isRead = (reading: Reading): reading is NonNullable<Reading> =>
  reading !== undefined && reading.unavailable === undefined && reading.windows.length > 0;
const isReadSince = (reading: Reading, at: number) =>
  isRead(reading) && Date.parse(reading.checkedAt) > at;

/** The better witness of an account: a whole reading before a partial one, then the later one. */
const better = (left: ServerProvider | undefined, right: ServerProvider) => {
  if (left === undefined || isRead(left.usageLimits) !== isRead(right.usageLimits)) {
    return left !== undefined && isRead(left.usageLimits) ? left : right;
  }
  const at = ({ usageLimits }: ServerProvider) => Date.parse(usageLimits?.checkedAt ?? "") || 0;
  return at(right) > at(left) ? right : left;
};

/** The windows that hold `model` back. A model's own window, or the cap on paid extra use, says nothing of the plan. */
const windowsFor = (provider: ServerProvider, model: string): ServerProvider => {
  const reading = provider.usageLimits;
  if (provider.driver !== "claudeAgent" || reading === undefined) return provider;
  const hasPlan = reading.windows.some(({ id }) => id !== "monthly_spend");
  return {
    ...provider,
    usageLimits: {
      ...reading,
      windows: reading.windows.filter(
        (window) => windowLimitsModel(window, model) && !(hasPlan && window.id === "monthly_spend"),
      ),
    },
  };
};

/** Whether the usage shows no room for `model`, and until when: the last full window decides. */
const fullFor = (provider: ServerProvider, model: string, now: number): Closed | undefined => {
  const read = windowsFor(provider, model);
  let closed: Closed | undefined;
  let window = exhaustedUsageWindow(read, now, model);
  while (window !== undefined) {
    const until = Date.parse(window.resetsAt ?? "");
    if (!Number.isFinite(until)) return { why: "limit", until: null };
    closed = { why: "limit", until };
    window = exhaustedUsageWindow(read, until, model);
  }
  return closed;
};

/** What is left of a whole account's `stop` once its usage has been looked up again. */
const narrow = (
  stop: Stop,
  provider: ServerProvider,
  model: string | undefined,
  resetNamed: boolean,
): Stop | undefined => {
  const reading = provider.usageLimits;
  const hasNone = reading === undefined || reading.unavailable?.reason === "unsupported";
  if (!hasNone) {
    // Not readable now, so nobody can tell: closed until it is, or until a turn completes there.
    if (!isReadSince(reading, stop.at)) return stop;
    // From here on the usage says it.
    if (model === undefined || fullFor(provider, model, stop.at) !== undefined) return undefined;
    // Room in every window and no reset named: a rush, not a limit.
    if (stop.why === "limit" && !resetNamed) return undefined;
  }
  // The usage does not show what turned the turn away, so it is about the model alone.
  return stop.why === "limit"
    ? { ...stop, model: model ?? null }
    : { ...stop, model: hasNone ? null : (model ?? null), until: stop.at + UNEXPLAINED };
};

const nowMillis = Effect.map(DateTime.now, DateTime.toEpochMillis);

export const make = Effect.gen(function* () {
  const { stateDir } = yield* ServerConfig.ServerConfig;
  const fileSystem = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const digest = yield* Digest.Digest;
  const registry = yield* ProviderRegistry.ProviderRegistry;
  const filePath = path.join(stateDir, STOPS_FILE);
  const oneAtATime = yield* Semaphore.make(1);

  const saved = Effect.gen(function* () {
    if (!(yield* fileSystem.exists(filePath))) return [];
    return (yield* fileSystem.readFileString(filePath).pipe(Effect.flatMap(decodeStops))).stops;
  }).pipe(
    // The next turn on a closed account finds it out again.
    Effect.catch((error) =>
      Effect.logWarning("Could not read which accounts are closed", { error: error.message }).pipe(
        Effect.as([]),
      ),
    ),
  );
  const stops = yield* Ref.make<ReadonlyArray<Stop>>(yield* saved);
  const changesPubSub = yield* PubSub.unbounded<void>();

  const change = Effect.fn("NablaAccountRoom.change")(function* (
    edit: (stops: ReadonlyArray<Stop>) => ReadonlyArray<Stop>,
  ) {
    const now = yield* nowMillis;
    const [changed, next] = yield* Ref.modify(stops, (before) => {
      const updated = edit(before).filter(({ until }) => until === null || until > now);
      return [[JSON.stringify(before) !== JSON.stringify(updated), updated] as const, updated];
    });
    if (!changed) return;
    yield* PubSub.publish(changesPubSub, undefined);
    yield* encodeStops({ version: 1, stops: next }).pipe(
      Effect.flatMap((contents) => writeFileStringAtomically({ filePath, contents })),
      Effect.provideService(FileSystem.FileSystem, fileSystem),
      Effect.provideService(Path.Path, path),
      Effect.catch((error) =>
        Effect.logWarning("Could not save which accounts are closed", { error: error.message }),
      ),
    );
  }, oneAtATime.withPermits(1));

  const accountsOf = Effect.fn("NablaAccountRoom.accountsOf")(function* (
    providers: ReadonlyArray<ServerProvider>,
  ) {
    const nameOf = accountNames(providers);
    const accounts = new Map<ProviderInstanceId, string>();
    for (const provider of providers) {
      const bytes = new TextEncoder().encode(nameOf(provider));
      accounts.set(provider.instanceId, Hex.encode(yield* digest.digest(Digest.sha256, bytes)));
    }
    return accounts;
  });

  const accountOf = (instanceId: ProviderInstanceId) =>
    registry.getProviders.pipe(
      Effect.flatMap(accountsOf),
      Effect.map((accounts) => accounts.get(instanceId)),
    );

  /** A turn that completed shows that its account answers again, for the model it ran on. */
  const answered = Effect.fn("NablaAccountRoom.answered")(function* (
    instanceId: ProviderInstanceId,
    getRun: EndedTurn["run"],
  ) {
    if ((yield* Ref.get(stops)).length === 0) return;
    const account = yield* accountOf(instanceId);
    if (!(yield* Ref.get(stops)).some((stop) => stop.account === account)) return;
    const run = yield* getRun;
    if (run?.startedAt == null) return;
    const startedAt = DateTime.toEpochMillis(run.startedAt);
    yield* change((all) =>
      all.filter(
        (stop) =>
          stop.account !== account ||
          // One that was already running when the account closed says nothing of what came after.
          stop.at >= startedAt ||
          (stop.model !== null && stop.model !== run.modelSelection.model),
      ),
    );
  });

  /** Closes the account that turned a turn away, then looks up in its usage how much of it. */
  const turnedAway = Effect.fn("NablaAccountRoom.turnedAway")(function* (
    turn: EndedTurn,
    failure: OrchestrationV2ProviderFailure,
  ) {
    const why = whyOf(failure);
    if (why === undefined) return;
    const at = yield* nowMillis;
    const instanceId = failure.accountInstanceId ?? turn.instanceId;
    const account = yield* accountOf(instanceId);
    const resetAt = Date.parse(failure.resetAt ?? "");
    const resetNamed = resetAt > at;
    const until = resetNamed ? Math.min(resetAt, at + UNSEEN) : at + UNTOLD;
    const stop: Stop | undefined =
      account === undefined
        ? undefined
        : {
            account,
            why,
            ...(why === "refused" && isPlanRefusal(failure.message)
              ? { because: "plan" as const }
              : {}),
            model: null,
            at,
            until: why === "limit" ? until : null,
          };
    if (stop !== undefined) {
      yield* change((all) => [
        ...all.filter((other) => other.account !== account || other.model !== null),
        stop,
      ]);
    }

    const instance = yield* turn.getInstance(instanceId);
    yield* refreshUsage(instance);
    if (stop === undefined || instance === undefined) return;
    const model = (yield* turn.run)?.modelSelection.model;
    const left = narrow(stop, yield* instance.snapshot.getSnapshot, model, resetNamed);
    if (left === stop) return;
    yield* change((all) => [
      ...all.filter(
        (other) =>
          other !== stop && (other.account !== account || other.model !== (left?.model ?? null)),
      ),
      ...(left === undefined ? [] : [left]),
    ]);
  });

  const closedFor = Effect.gen(function* () {
    const now = yield* nowMillis;
    const providers = yield* registry.getProviders;
    const accounts = yield* accountsOf(providers);
    const witnesses = new Map<string | undefined, ServerProvider>();
    for (const provider of providers) {
      const account = accounts.get(provider.instanceId);
      witnesses.set(account, better(witnesses.get(account), provider));
    }
    // A closed account whose usage has been read since answers again.
    const isOver = ({ account, model, at }: Stop) =>
      model === null && isReadSince(witnesses.get(account)?.usageLimits, at);
    if ((yield* Ref.get(stops)).some(isOver)) yield* change((all) => all.filter((s) => !isOver(s)));
    const standing = yield* Ref.get(stops);

    return ((provider, model) => {
      const account = accounts.get(provider.instanceId);
      const slug = (name: string) => currentModelSlug(provider.models, name);
      return [
        fullFor(witnesses.get(account) ?? provider, slug(model), now),
        ...standing.filter(
          (stop) =>
            stop.account === account &&
            (stop.model === null || slug(stop.model) === slug(model)) &&
            (stop.until === null || stop.until > now),
        ),
      ].reduce<Closed | undefined>(
        (last, next) =>
          next === undefined ||
          (last !== undefined && (last.until ?? Infinity) >= (next.until ?? Infinity))
            ? last
            : {
                why: next.why,
                until: next.until,
                ...(next.because === undefined ? {} : { because: next.because }),
              },
        undefined,
      );
    }) satisfies ClosedFor;
  });

  const turnEnded = Effect.fn("NablaAccountRoom.turnEnded")(function* (turn: EndedTurn) {
    if (turn.event.status === "failed") yield* turnedAway(turn, turn.event.failure);
    if (turn.event.status === "completed") {
      yield* answered(turn.event.accountInstanceId ?? turn.instanceId, turn.run);
    }
  });

  return NablaAccountRoom.of({
    turnEnded,
    closedFor,
    changes: Stream.fromPubSub(changesPubSub),
  });
});

export const layer = Layer.effect(NablaAccountRoom, make);
