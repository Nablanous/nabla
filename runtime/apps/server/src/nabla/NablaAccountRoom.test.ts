import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import {
  type OrchestrationV2ProviderFailure,
  type OrchestrationV2Run,
  ProviderDriverKind,
  ProviderInstanceId,
  type ServerProvider,
  type ServerProviderUsageWindow,
} from "@nabla-engine/contracts";
import type { ProviderInstance } from "@nabla-engine/provider-core/server/driver";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import * as TestClock from "effect/testing/TestClock";
import { describe } from "vite-plus/test";

import * as ServerConfig from "../config.ts";
import * as ProviderRegistry from "../provider/ProviderRegistry.ts";
import * as NablaAccountRoom from "./NablaAccountRoom.ts";

const HOUR = 3_600_000;
const START = Date.parse("2026-12-30T00:00:00.000Z");
const at = (hours: number) => START + hours * HOUR;
const iso = (hours: number) => DateTime.formatIso(DateTime.makeUnsafe(at(hours)));

const OPUS = "claude-opus-5-6";
const FABLE = "claude-fable-5-2";
const HOME = "person@home.test";
const WORK = "person@work.test";

const window = (id: string, usedPercent: number, resets?: number): ServerProviderUsageWindow => ({
  id,
  kind: "weekly",
  label: id,
  usedPercent,
  ...(resets === undefined ? {} : { resetsAt: iso(resets) }),
});
type Usage = ServerProvider["usageLimits"];
const read = (hours: number, ...windows: ReadonlyArray<ServerProviderUsageWindow>): Usage => ({
  checkedAt: iso(hours),
  windows,
});
const unread = (hours: number, reason: "probeFailed" | "unsupported" = "probeFailed"): Usage => ({
  checkedAt: iso(hours),
  windows: [],
  unavailable: { reason },
});

const provider = (
  instanceId: string,
  auth: Partial<ServerProvider["auth"]>,
  usageLimits?: Usage,
  driver = "claudeAgent",
): ServerProvider => ({
  instanceId: ProviderInstanceId.make(instanceId),
  driver: ProviderDriverKind.make(driver),
  enabled: true,
  installed: true,
  version: "test",
  status: "ready",
  auth: { status: "authenticated", ...auth },
  checkedAt: iso(0),
  models: [OPUS, FABLE].map((slug) => ({ slug, name: slug, isCustom: false, capabilities: null })),
  slashCommands: [],
  skills: [],
  usageLimits,
});

/** An engine with these accounts. Each `restart` reads the state folder again, as an engine start does. */
const engine = Effect.fn(function* (...providers: ReadonlyArray<ServerProvider>) {
  let listed = providers;
  const set = (instanceId: string, change: Partial<ServerProvider>) => {
    listed = listed.map((row) => (row.instanceId === instanceId ? { ...row, ...change } : row));
  };
  const restart = NablaAccountRoom.make.pipe(
    Effect.provide(
      Layer.mock(ProviderRegistry.ProviderRegistry)({ getProviders: Effect.sync(() => listed) }),
    ),
  );
  let room = yield* restart;
  const looked: Array<string> = [];
  const ends = (
    instanceId: string,
    ended: {
      readonly failure?: Partial<OrchestrationV2ProviderFailure>;
      readonly accountInstanceId?: ProviderInstanceId;
      /** What the usage check that follows finds; without it the check finds nothing new. */
      readonly thenReads?: Usage;
      readonly model?: string;
      readonly startedAt?: number;
    },
  ) =>
    room.turnEnded({
      instanceId: ProviderInstanceId.make(instanceId),
      event: (ended.failure === undefined
        ? {
            type: "turn.terminal",
            status: "completed",
            failure: null,
            accountInstanceId: ended.accountInstanceId,
          }
        : {
            type: "turn.terminal",
            status: "failed",
            failure: { class: "provider_error", message: "No.", code: null, ...ended.failure },
          }) as Parameters<typeof room.turnEnded>[0]["event"],
      getInstance: (id) =>
        Effect.sync(() => {
          looked.push(id);
          return {
            snapshot: {
              refreshUsage: Effect.sync(() => {
                if (ended.thenReads !== undefined) set(id, { usageLimits: ended.thenReads });
              }),
              getSnapshot: Effect.sync(() => listed.find((row) => row.instanceId === id)),
            },
          } as unknown as ProviderInstance;
        }),
      run: Effect.succeed({
        modelSelection: { instanceId, model: ended.model ?? OPUS },
        startedAt: DateTime.makeUnsafe(ended.startedAt ?? at(0)),
      } as OrchestrationV2Run),
    });
  const closed = (instanceId: string, model = OPUS) =>
    Effect.map(room.closedFor, (closedFor) =>
      closedFor(
        listed.find((row) => row.instanceId === instanceId)!,
        model,
      ),
    );
  return {
    set,
    ends,
    closed,
    looked,
    restart: Effect.map(restart, (next) => {
      room = next;
    }),
  };
});

const layerFiles = ServerConfig.layerTest(process.cwd(), {
  prefix: "nabla-engine-account-room-",
}).pipe(Layer.provideMerge(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)));
const run = <A, E>(test: Effect.Effect<A, E, Layer.Success<typeof layerFiles>>) =>
  TestClock.setTime(at(1)).pipe(Effect.andThen(test), Effect.provide(layerFiles));

const REFUSED = { code: "api_error_403" };
const LIMITED = { class: "usage_limit" as const, code: "api_error_429" };

describe("NablaAccountRoom", () => {
  it.effect("closes an account for the models its full windows hold back, until they reset", () =>
    run(
      Effect.gen(function* () {
        const { closed, set } = yield* engine(provider("claude", { email: HOME }));
        const reads = (...windows: ReadonlyArray<ServerProviderUsageWindow>) =>
          set("claude", { usageLimits: read(1, ...windows) });

        reads(window("five_hour", 99, 3), window("seven_day", 40, 90));
        expect(yield* closed("claude")).toBeUndefined();
        reads(window("five_hour", 100, 3), window("seven_day", 100, 90));
        expect(yield* closed("claude")).toEqual({ why: "limit", until: at(90) });
        reads(window("five_hour", 100, 0.5), window("seven_day", 40, 90));
        expect(yield* closed("claude")).toBeUndefined();

        // A model's own allowance is that model's alone.
        reads(window("seven_day", 40, 90), window("seven_day_fable", 100, 80));
        expect(yield* closed("claude", FABLE)).toEqual({ why: "limit", until: at(80) });
        expect(yield* closed("claude", OPUS)).toBeUndefined();

        // The cap on paid extra use closes only an account that has no plan to use up.
        reads(window("seven_day", 40, 90), window("monthly_spend", 100));
        expect(yield* closed("claude")).toBeUndefined();
        reads(window("monthly_spend", 100));
        expect(yield* closed("claude")).toEqual({ why: "limit", until: null });
      }),
    ),
  );

  it.effect("keeps an account its provider refused closed until it answers again", () =>
    run(
      Effect.gen(function* () {
        const { closed, ends, restart } = yield* engine(
          provider("claude", { email: HOME }, unread(0)),
          provider("nabla-lead", { email: HOME.toUpperCase() }, unread(0)),
          provider("claude-2", { email: WORK }, read(1, window("seven_day", 79, 90))),
        );
        yield* ends("claude", { failure: REFUSED, thenReads: unread(1) });

        // Every instance on that login, and no other.
        const refused = { why: "refused", until: null };
        expect(yield* closed("claude")).toEqual(refused);
        expect(yield* closed("nabla-lead", FABLE)).toEqual(refused);
        expect(yield* closed("claude-2")).toBeUndefined();

        const { stateDir } = yield* ServerConfig.ServerConfig;
        const file = (yield* Path.Path).join(stateDir, NablaAccountRoom.STOPS_FILE);
        expect(yield* (yield* FileSystem.FileSystem).readFileString(file)).not.toContain("person");
        yield* TestClock.setTime(at(100));
        yield* restart;
        expect(yield* closed("claude")).toEqual(refused);

        // A turn that was already running then proves nothing; a later one does.
        yield* ends("claude", { startedAt: at(0.5) });
        expect(yield* closed("claude")).toEqual(refused);
        yield* ends("nabla-lead", { startedAt: at(99) });
        expect(yield* closed("claude")).toBeUndefined();
        yield* restart;
        expect(yield* closed("claude")).toBeUndefined();
      }),
    ),
  );

  it.effect("opens a refused account once its usage can be read again", () =>
    run(
      Effect.gen(function* () {
        const { closed, ends, restart, set } = yield* engine(
          // The last good reading outlives the failed check.
          provider("claude", { email: HOME }, read(0, window("seven_day", 91, 90))),
        );
        yield* ends("claude", { failure: { message: "Credit balance is too low" } });
        expect(yield* closed("claude")).toEqual({ why: "refused", until: null });

        set("claude", { usageLimits: read(2, window("seven_day", 3, 200)) });
        expect(yield* closed("claude")).toBeUndefined();
        // For good, also when the next start cannot read it.
        set("claude", { usageLimits: unread(3) });
        yield* restart;
        expect(yield* closed("claude")).toBeUndefined();
      }),
    ),
  );

  it.effect("closes no more than what turned the turn away", () =>
    run(
      Effect.gen(function* () {
        const room = read(1.1, window("seven_day", 40, 90));
        const { closed, ends, set } = yield* engine(
          provider("claude", { email: HOME }, read(0, window("seven_day", 40, 90))),
          provider("codex", { email: HOME }, unread(0, "unsupported"), "codex"),
        );
        const both = Effect.all([closed("claude", OPUS), closed("claude", FABLE)]);

        // Refused with room in the plan: this model is not in it.
        yield* ends("claude", { failure: REFUSED, thenReads: room });
        expect(yield* both).toEqual([{ why: "refused", until: at(2) }, undefined]);
        yield* TestClock.setTime(at(2.5));
        expect(yield* both).toEqual([undefined, undefined]);

        // A rush: neither a reset nor a full window.
        yield* ends("claude", {
          failure: LIMITED,
          thenReads: read(3, window("seven_day", 41, 90)),
        });
        expect(yield* both).toEqual([undefined, undefined]);

        // A reset the usage does not bear out is not believed for long.
        yield* ends("claude", {
          failure: { ...LIMITED, resetAt: iso(90) },
          thenReads: read(3, window("seven_day", 41, 90)),
        });
        expect(yield* both).toEqual([{ why: "limit", until: at(8.5) }, undefined]);
        yield* ends("claude", { startedAt: at(3) });
        expect(yield* both).toEqual([undefined, undefined]);

        // The full window says it by itself from here on, and lifts with its reset.
        yield* ends("claude", {
          failure: { ...LIMITED, resetAt: iso(90) },
          thenReads: read(3, window("seven_day", 100, 90)),
        });
        expect(yield* both).toEqual([
          { why: "limit", until: at(90) },
          { why: "limit", until: at(90) },
        ]);
        set("claude", { usageLimits: read(4, window("seven_day", 0, 200)) });
        expect(yield* both).toEqual([undefined, undefined]);

        // An account that shows no usage at all: its word for the limit, on that model.
        yield* ends("codex", { failure: { ...LIMITED, resetAt: iso(4) } });
        expect(yield* closed("codex", OPUS)).toEqual({ why: "limit", until: at(4) });
        expect(yield* closed("codex", FABLE)).toBeUndefined();
        yield* ends("codex", { failure: { code: "unauthorized" } });
        expect(yield* closed("codex", FABLE)).toEqual({ why: "refused", until: at(3.5) });
      }),
    ),
  );

  it.effect("leaves the account's failure behind when an agent moves to another one", () =>
    run(
      Effect.gen(function* () {
        const { closed, ends, set } = yield* engine(
          provider("claude", { email: HOME }, unread(0)),
          provider("nabla-lead", { email: HOME }, unread(0)),
        );
        yield* ends("nabla-lead", { failure: REFUSED });
        set("nabla-lead", { auth: { status: "authenticated", email: WORK } });
        expect(yield* closed("nabla-lead")).toBeUndefined();
        expect(yield* closed("claude")).toEqual({ why: "refused", until: null });
      }),
    ),
  );

  it.effect("closes only the account that limited a session opened before an agent moved", () =>
    run(
      Effect.gen(function* () {
        const work = provider("claude-work", { email: WORK }, unread(0));
        const { closed, ends, set, looked } = yield* engine(
          work,
          provider("claude-home", { email: HOME }, unread(0)),
          provider("nabla-lead", { email: WORK }, unread(0)),
        );
        set("nabla-lead", { auth: { status: "authenticated", email: HOME } });
        yield* ends("nabla-lead", {
          failure: { ...LIMITED, resetAt: iso(6), accountInstanceId: work.instanceId },
        });
        expect(yield* closed("claude-home")).toBeUndefined();
        expect(yield* closed("nabla-lead")).toBeUndefined();
        expect(yield* closed("claude-work")).toEqual({ why: "limit", until: at(6) });
        expect(looked).toEqual([work.instanceId]);
      }),
    ),
  );

  it.effect("only a later answer on the new account clears its refusal", () =>
    run(
      Effect.gen(function* () {
        const work = provider("claude-work", { email: WORK }, unread(0));
        const home = provider("claude-home", { email: HOME }, unread(0));
        const { closed, ends, set } = yield* engine(
          work,
          home,
          provider("nabla-lead", { email: WORK }, unread(0)),
        );
        set("nabla-lead", { auth: home.auth });
        yield* ends("nabla-lead", { failure: { ...REFUSED, accountInstanceId: home.instanceId } });
        const refused = { why: "refused", until: null };
        expect(yield* closed("claude-home")).toEqual(refused);
        yield* TestClock.setTime(at(3));
        yield* ends("nabla-lead", { startedAt: at(2), accountInstanceId: work.instanceId });
        expect(yield* closed("claude-home")).toEqual(refused);
        yield* ends("nabla-lead", { startedAt: at(2), accountInstanceId: home.instanceId });
        expect(yield* closed("claude-home")).toBeUndefined();
      }),
    ),
  );

  it.effect("tells accounts apart that no email names", () =>
    run(
      Effect.gen(function* () {
        const google = { type: "oauth-personal" };
        const { closed, ends } = yield* engine(
          provider("antigravity", google, unread(0, "unsupported"), "antigravity"),
          provider("nabla-writer", google, unread(0, "unsupported"), "antigravity"),
          provider("gemini-key", { type: "gemini-api-key" }, undefined, "antigravity"),
          provider("hub", { email: HOME, endpoint: "http://hub.test" }, unread(0)),
          provider("claude", { email: HOME }, unread(0)),
        );
        yield* ends("nabla-writer", { failure: { code: "PERMISSION_DENIED" } });
        yield* ends("hub", { failure: REFUSED });
        const names = ["antigravity", "nabla-writer", "gemini-key", "hub", "claude"];
        const seen = yield* Effect.forEach(names, (name) => closed(name));
        expect(seen.map((stop) => stop?.why)).toEqual([
          "refused",
          "refused",
          undefined,
          "refused",
          undefined,
        ]);
      }),
    ),
  );

  it.effect("learns nothing from any other end, and starts afresh from a file it cannot read", () =>
    run(
      Effect.gen(function* () {
        const { stateDir } = yield* ServerConfig.ServerConfig;
        const file = (yield* Path.Path).join(stateDir, NablaAccountRoom.STOPS_FILE);
        const fileSystem = yield* FileSystem.FileSystem;
        yield* fileSystem.makeDirectory(stateDir, { recursive: true });
        yield* fileSystem.writeFileString(file, "{");
        const { closed, ends, looked } = yield* engine(
          provider("claude", { email: HOME }, unread(0)),
        );
        yield* ends("claude", { failure: { class: "transport_error", code: "NETWORK_ERROR" } });
        yield* ends("claude", { failure: { code: "api_error_529" } });
        yield* ends("claude", {});
        expect(looked).toEqual([]);
        expect(yield* closed("claude")).toBeUndefined();
      }),
    ),
  );

  it.effect(
    "marks Claude plan refusals with because: plan, leaves other 403s without it, and reads old v1 files",
    () =>
      run(
        Effect.gen(function* () {
          const planMessages = [
            "Claude Code can't use your Claude subscription, usually because your plan has ended",
            "Claude Code isn't included in your plan · Upgrade to Pro",
          ] as const;
          for (const message of planMessages) {
            const { closed, ends, restart } = yield* engine(
              provider("claude", { email: HOME }, unread(0)),
            );
            yield* ends("claude", {
              failure: { code: "api_error_403", message },
              thenReads: unread(1),
            });
            expect(yield* closed("claude")).toEqual({
              why: "refused",
              until: null,
              because: "plan",
            });
            yield* restart;
            expect(yield* closed("claude")).toEqual({
              why: "refused",
              until: null,
              because: "plan",
            });
          }

          // Any other 403 carries no `because` key.
          const { closed, ends } = yield* engine(provider("claude", { email: WORK }, unread(0)));
          yield* ends("claude", {
            failure: { code: "api_error_403", message: "Request rejected." },
            thenReads: unread(1),
          });
          const otherRefusal = yield* closed("claude");
          expect(otherRefusal).toEqual({ why: "refused", until: null });
          expect(Object.hasOwn(otherRefusal ?? {}, "because")).toBe(false);

          // An old v1 file whose entries have no `because` key still loads cleanly.
          const { stateDir } = yield* ServerConfig.ServerConfig;
          const file = (yield* Path.Path).join(stateDir, NablaAccountRoom.STOPS_FILE);
          const fileSystem = yield* FileSystem.FileSystem;
          const stored = JSON.parse(yield* fileSystem.readFileString(file)) as {
            version: number;
            stops: Array<Record<string, unknown>>;
          };
          const legacy = {
            version: 1,
            stops: stored.stops.map(({ because: _dropped, ...rest }) => rest),
          };
          yield* fileSystem.writeFileString(file, JSON.stringify(legacy));
          const reloaded = yield* engine(provider("claude", { email: WORK }, unread(0)));
          const legacyClosed = yield* reloaded.closed("claude");
          expect(legacyClosed).toEqual({ why: "refused", until: null });
          expect(Object.hasOwn(legacyClosed ?? {}, "because")).toBe(false);
        }),
      ),
  );
});
