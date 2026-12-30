import { expect, it } from "@effect/vitest";
import { EnvironmentId, ProviderInstanceId, ThreadId } from "@nabla-engine/contracts";
import * as Context from "effect/Context";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as Layer from "effect/Layer";
import * as Ref from "effect/Ref";
import * as TestClock from "effect/testing/TestClock";
import { describe } from "vite-plus/test";

import * as McpInvocationContext from "../mcp/McpInvocationContext.ts";
import * as NablaConfig from "./NablaConfig.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";
import * as NablaOrgDirectory from "./NablaOrgDirectory.ts";

const environmentId = EnvironmentId.make("environment:nabla");
const orgThreadId = ThreadId.make("thread:org-1");
const personalThreadId = ThreadId.make("thread:personal-1");

const configLayer = (configured: boolean) =>
  Layer.succeed(
    NablaConfig.NablaConfig,
    NablaConfig.NablaConfig.of({
      configured,
      controlPlaneUrl: configured ? "http://127.0.0.1:8100" : undefined,
      connectionId: "chat-engine",
      connectionKeyFile: configured ? "C:/nabla/engine.key" : undefined,
      agentPollInterval: Duration.seconds(10),
      embedSecretFile: undefined,
      frameAncestors: [],
      engineInstance: undefined,
    }),
  );

/** The polling directory over a Nabla that refuses the first `refusals` reads. */
const startingDirectory = Effect.fn(function* (refusals: number) {
  const calls = yield* Ref.make(0);
  const context = yield* Layer.build(
    NablaOrgDirectory.layer.pipe(
      Layer.provide(configLayer(true)),
      Layer.provide(
        Layer.mock(NablaControlPlane.NablaControlPlane)({
          orgThreads: () =>
            Ref.updateAndGet(calls, (n) => n + 1).pipe(
              Effect.flatMap((call) =>
                call > refusals
                  ? Effect.succeed({ threads: [orgThreadId] })
                  : Effect.fail(
                      new NablaControlPlane.NablaControlPlaneUnreachableError({
                        operation: "orgThreads",
                        reason: "transport",
                      }),
                    ),
              ),
            ),
        }),
      ),
    ),
  );
  // Let the forked first read run at t=0.
  yield* TestClock.adjust(Duration.zero);
  return {
    calls: Ref.get(calls),
    directory: Context.get(context, NablaOrgDirectory.NablaOrgDirectory),
  };
});

const scopeFor = (options: {
  readonly threadId?: ThreadId;
  readonly subagent?: boolean;
  readonly capabilities?: ReadonlyArray<McpInvocationContext.McpCapability>;
}): McpInvocationContext.McpInvocationScope => ({
  environmentId,
  requestNamespace: "probe",
  thread:
    options.threadId === undefined
      ? undefined
      : {
          threadId: options.threadId,
          providerSessionId: `provider:${options.threadId}`,
          providerInstanceId: ProviderInstanceId.make("claudeAgent"),
          ...(options.subagent === undefined ? {} : { subagent: options.subagent }),
        },
  client:
    options.threadId === undefined
      ? { sessionId: "client-1", label: "External", access: "full-access" }
      : undefined,
  capabilities: new Set(options.capabilities ?? ["orchestration", "nabla"]),
  issuedAt: 0,
});

describe("NablaOrgDirectory", () => {
  it.effect("does not poll when the control plane is not configured (standalone)", () =>
    Effect.scoped(
      Effect.gen(function* () {
        const calls = yield* Ref.make(0);
        const context = yield* Layer.build(
          NablaOrgDirectory.layer.pipe(
            Layer.provide(configLayer(false)),
            Layer.provide(
              Layer.mock(NablaControlPlane.NablaControlPlane)({
                orgThreads: () =>
                  Ref.update(calls, (n) => n + 1).pipe(Effect.as({ threads: [orgThreadId] })),
              }),
            ),
          ),
        );
        const directory = Context.get(context, NablaOrgDirectory.NablaOrgDirectory);
        yield* TestClock.adjust(Duration.minutes(2));
        expect(yield* Ref.get(calls)).toBe(0);
        expect(yield* directory.has(orgThreadId)).toBe(false);
        expect(directory.hasSync(orgThreadId)).toBe(false);
      }),
    ),
  );

  it.effect("polls /org/threads every 30 s while configured and replaces the set", () =>
    Effect.scoped(
      Effect.gen(function* () {
        const responses: Array<ReadonlyArray<string>> = [
          [orgThreadId],
          [orgThreadId, "thread:org-2"],
          [],
        ];
        const calls = yield* Ref.make(0);
        const context = yield* Layer.build(
          NablaOrgDirectory.layer.pipe(
            Layer.provide(configLayer(true)),
            Layer.provide(
              Layer.mock(NablaControlPlane.NablaControlPlane)({
                orgThreads: () =>
                  Ref.getAndUpdate(calls, (n) => n + 1).pipe(
                    Effect.map((index) => ({ threads: responses[index] ?? [] })),
                  ),
              }),
            ),
          ),
        );
        const directory = Context.get(context, NablaOrgDirectory.NablaOrgDirectory);
        // Let the forked initial poll run at t=0.
        yield* TestClock.adjust(Duration.zero);
        expect(yield* Ref.get(calls)).toBe(1);
        expect(yield* directory.has(orgThreadId)).toBe(true);
        expect(yield* directory.has("thread:org-2")).toBe(false);

        yield* TestClock.adjust(Duration.seconds(29));
        expect(yield* Ref.get(calls)).toBe(1);

        yield* TestClock.adjust(Duration.seconds(1));
        expect(yield* Ref.get(calls)).toBe(2);
        expect(yield* directory.has("thread:org-2")).toBe(true);

        yield* TestClock.adjust(Duration.seconds(30));
        expect(yield* Ref.get(calls)).toBe(3);
        expect(yield* directory.has(orgThreadId)).toBe(false);
        expect(yield* directory.has("thread:org-2")).toBe(false);
      }),
    ),
  );

  it.effect("reads every second until Nabla first answers, then every 30 s", () =>
    Effect.scoped(
      Effect.gen(function* () {
        const { calls, directory } = yield* startingDirectory(2);
        expect(yield* calls).toBe(1);
        yield* TestClock.adjust(Duration.seconds(1));
        expect(yield* calls).toBe(2);
        expect(directory.hasSync(orgThreadId)).toBe(false);
        yield* TestClock.adjust(Duration.seconds(1));
        expect(yield* calls).toBe(3);
        expect(directory.hasSync(orgThreadId)).toBe(true);

        yield* TestClock.adjust(Duration.seconds(29));
        expect(yield* calls).toBe(3);
        yield* TestClock.adjust(Duration.seconds(1));
        expect(yield* calls).toBe(4);
      }),
    ),
  );

  it.effect("reads every 30 s when Nabla has not answered for a minute", () =>
    Effect.scoped(
      Effect.gen(function* () {
        const { calls } = yield* startingDirectory(Number.POSITIVE_INFINITY);
        yield* TestClock.adjust(Duration.minutes(1));
        expect(yield* calls).toBe(61);
        yield* TestClock.adjust(Duration.seconds(29));
        expect(yield* calls).toBe(61);
        yield* TestClock.adjust(Duration.seconds(1));
        expect(yield* calls).toBe(62);
      }),
    ),
  );

  it.effect("lets a chat that opens before the first answer wait for it", () =>
    Effect.scoped(
      Effect.gen(function* () {
        const { directory } = yield* startingDirectory(2);
        const opening = yield* Effect.forkChild(directory.has(orgThreadId));
        const personal = yield* Effect.forkChild(directory.has(personalThreadId));
        yield* TestClock.adjust(Duration.seconds(1));
        expect(opening.pollUnsafe()).toBeUndefined();
        yield* TestClock.adjust(Duration.seconds(1));
        expect(yield* Fiber.join(opening)).toBe(true);
        expect(yield* Fiber.join(personal)).toBe(false);
      }),
    ),
  );

  it.effect("waits for the first answer once, for 3 seconds", () =>
    Effect.scoped(
      Effect.gen(function* () {
        const { directory } = yield* startingDirectory(5);
        const opening = yield* Effect.forkChild(directory.has(orgThreadId));
        yield* TestClock.adjust(Duration.millis(2_999));
        expect(opening.pollUnsafe()).toBeUndefined();
        yield* TestClock.adjust(Duration.millis(1));
        expect(yield* Fiber.join(opening)).toBe(false);

        // The clock stands still here: a later call must not wait again.
        expect(yield* directory.has(orgThreadId)).toBe(false);
        yield* TestClock.adjust(Duration.seconds(2));
        expect(yield* directory.has(orgThreadId)).toBe(true);
      }),
    ),
  );

  it.effect(
    "keeps the last set for 5 minutes on error, then empties it, and resets on recovery",
    () =>
      Effect.gen(function* () {
        const failing = yield* Ref.make(false);
        const listed = yield* Ref.make<ReadonlyArray<string>>([orgThreadId]);
        const controlPlane = Layer.mock(NablaControlPlane.NablaControlPlane)({
          orgThreads: () =>
            Ref.get(failing).pipe(
              Effect.flatMap((shouldFail) =>
                shouldFail
                  ? Effect.fail(
                      new NablaControlPlane.NablaControlPlaneUnreachableError({
                        operation: "orgThreads",
                        reason: "transport",
                      }),
                    )
                  : Ref.get(listed).pipe(Effect.map((threads) => ({ threads }))),
              ),
            ),
        });
        const directory = yield* NablaOrgDirectory.make.pipe(Effect.provide(controlPlane));

        yield* directory.sync;
        expect(yield* directory.has(orgThreadId)).toBe(true);

        // Start failing: kept while under 5 minutes.
        yield* Ref.set(failing, true);
        yield* directory.sync;
        expect(yield* directory.has(orgThreadId)).toBe(true);

        yield* TestClock.adjust(Duration.seconds(299));
        yield* directory.sync;
        expect(yield* directory.has(orgThreadId)).toBe(true);

        // Recovery before 5 minutes resets the error window.
        yield* Ref.set(failing, false);
        yield* directory.sync;
        expect(yield* directory.has(orgThreadId)).toBe(true);

        // Fail again and let the full 5 minutes pass: the set empties.
        yield* Ref.set(failing, true);
        yield* directory.sync;
        yield* TestClock.adjust(Duration.seconds(299));
        expect(yield* directory.has(orgThreadId)).toBe(true);

        yield* TestClock.adjust(Duration.seconds(1));
        expect(yield* directory.has(orgThreadId)).toBe(false);
        expect(directory.hasSync(orgThreadId)).toBe(false);
        expect((yield* directory.snapshot).size).toBe(0);
      }),
  );

  it.effect(
    "hiddenOutsideOrganizations enables tools only for non-subagent, non-task org threads",
    () =>
      Effect.gen(function* () {
        const evalWith = (
          scope: McpInvocationContext.McpInvocationScope | undefined,
          threads: ReadonlyArray<string> | undefined,
        ) => {
          let effect = Effect.sync(() => NablaOrgDirectory.hiddenOutsideOrganizations());
          if (scope !== undefined) {
            effect = effect.pipe(
              Effect.provideService(McpInvocationContext.McpInvocationContext, scope),
            );
          }
          if (threads !== undefined) {
            effect = effect.pipe(Effect.provide(NablaOrgDirectory.layerStatic(threads)));
          }
          return effect;
        };

        // Organization thread with orchestration + nabla: visible.
        expect(yield* evalWith(scopeFor({ threadId: orgThreadId }), [orgThreadId])).toBe(true);
        // Personal thread not in the directory: hidden.
        expect(yield* evalWith(scopeFor({ threadId: personalThreadId }), [orgThreadId])).toBe(
          false,
        );
        // Subagent thread, even if listed: hidden.
        expect(
          yield* evalWith(scopeFor({ threadId: orgThreadId, subagent: true }), [orgThreadId]),
        ).toBe(false);
        // Delegated Task thread holding only `nabla`, even if listed: hidden.
        expect(
          yield* evalWith(scopeFor({ threadId: orgThreadId, capabilities: ["nabla"] }), [
            orgThreadId,
          ]),
        ).toBe(false);
        // Thread without `nabla` capability: hidden.
        expect(
          yield* evalWith(scopeFor({ threadId: orgThreadId, capabilities: ["orchestration"] }), [
            orgThreadId,
          ]),
        ).toBe(false);
        // Outside MCP client (no thread): hidden.
        expect(yield* evalWith(scopeFor({}), [orgThreadId])).toBe(false);
        // Standalone / missing directory or scope: hidden.
        expect(yield* evalWith(scopeFor({ threadId: orgThreadId }), undefined)).toBe(false);
        expect(yield* evalWith(undefined, [orgThreadId])).toBe(false);
      }),
  );
});
