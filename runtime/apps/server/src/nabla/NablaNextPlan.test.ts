import { assert, describe, it } from "@effect/vitest";
import {
  type ModelSelection,
  type NablaEngineAgent,
  type NablaNextPlanRequest,
  type NablaNextPlanResponse,
  type OrchestrationV2Command,
  type OrchestrationV2Run,
  type OrchestrationV2ThreadProjection,
  ProviderDriverKind,
  ProviderInstanceId,
  RunId,
  type ServerProvider,
  ThreadId,
} from "@nabla-engine/contracts";
import type { ProviderInstance } from "@nabla-engine/provider-core/server/driver";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import { TestClock } from "effect/testing";

import type * as ProjectionStore from "../orchestration-v2/ProjectionStore.ts";
import * as ProviderInstanceRegistry from "../provider/ProviderInstanceRegistry.ts";
import * as ProviderInstanceRegistryMutator from "../provider/ProviderInstanceRegistryMutator.ts";
import * as ServerSettings from "../serverSettings.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import * as NablaAgentRegistry from "./NablaAgentRegistry.ts";
import * as NablaConfig from "./NablaConfig.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";
import * as NablaNextPlan from "./NablaNextPlan.ts";

const CLAUDE = ProviderInstanceId.make("claudeAgent");
const WORK = ProviderInstanceId.make("claude_work");
const CODEX = ProviderInstanceId.make("codex");
const AGENT = ProviderInstanceId.make("nabla-bug_fixer");
const threadId = ThreadId.make("thread:limited");
const FIRST = RunId.make("run:1");
const at = (second: number) => DateTime.makeUnsafe(Date.UTC(2026, 11, 25, 12, 0, second));
const RESET = "2026-12-25T15:00:00.000Z";

const effort = (id: string, ...levels: ReadonlyArray<string>) => ({
  optionDescriptors: [
    { type: "select", id, label: "Effort", options: levels.map((level) => ({ id: level })) },
  ],
});
const LISTED: Record<string, { readonly driver: string; readonly models: ReadonlyArray<unknown> }> =
  {
    claudeAgent: {
      driver: "claudeAgent",
      models: [
        { slug: "claude-fable", name: "Fable" },
        { slug: "claude-opus", name: "Opus", capabilities: effort("effort", "high") },
      ],
    },
    codex: {
      driver: "codex",
      models: [
        { slug: "gpt-test", name: "GPT Test", capabilities: effort("reasoningEffort", "max") },
      ],
    },
  };
const instance = (listed: string, enabled = true) =>
  ({
    driverKind: ProviderDriverKind.make(LISTED[listed]!.driver),
    enabled,
    snapshot: {
      getSnapshot: Effect.succeed({ models: LISTED[listed]!.models } as unknown as ServerProvider),
    },
  }) as unknown as ProviderInstance;

const makeRun = (ordinal: number, changes: Partial<OrchestrationV2Run> = {}) =>
  ({
    id: RunId.make(`run:${ordinal}`),
    threadId,
    ordinal,
    providerInstanceId: CLAUDE,
    modelSelection: { instanceId: CLAUDE, model: "claude-opus" },
    providerThreadId: "provider-thread:1",
    userMessageId: `message:${ordinal}`,
    rootNodeId: `node:${ordinal}`,
    status: "failed",
    requestedAt: at(ordinal * 10),
    startedAt: at(ordinal * 10),
    completedAt: at(ordinal * 10 + 5),
    ...changes,
  }) as OrchestrationV2Run;

const message = (ordinal: number, text: string, changes: object = {}) => ({
  id: `message:${ordinal}`,
  role: "user",
  text,
  attachments: [],
  ...changes,
});

const makeChat = (
  runs: ReadonlyArray<OrchestrationV2Run>,
  messages: ReadonlyArray<object>,
  { failure = "usage_limit", driver = "claudeAgent", thread = {} } = {},
  background: ReadonlyArray<object> = [],
) =>
  ({
    thread: {
      id: threadId,
      projectId: "project:1",
      archivedAt: null,
      deletedAt: null,
      settledOverride: null,
      runtimeMode: "auto-accept-edits",
      interactionMode: "default",
      ...thread,
    },
    runs,
    messages,
    providerThreads: [{ id: "provider-thread:1", driver }],
    turnItems: [
      ...background,
      ...runs
        .filter((run) => run.status === "failed")
        .map((run) => ({
          id: `error:${run.id}`,
          type: "error",
          status: "failed",
          runId: run.id,
          nodeId: run.rootNodeId,
          updatedAt: at(0),
          ordinal: 1,
          failure: { class: failure, message: "You have hit your limit.", resetAt: RESET },
        })),
    ],
  }) as unknown as OrchestrationV2ThreadProjection;

const agent = {
  agentId: "bug_fixer",
  instanceId: AGENT,
  baseDriver: "claudeAgent",
  model: "claude-opus",
  allowedModels: ["claude-opus"],
  effort: "high",
} as unknown as NablaEngineAgent;

type Message = Extract<OrchestrationV2Command, { readonly type: "message.dispatch" }>;
const NOWHERE: NablaNextPlanResponse = { next: null, why: "no_room", from: "Claude", to: null };
const goes = (
  to: string,
  next: {
    readonly instanceId: ProviderInstanceId;
    readonly model: string;
    readonly effort?: string;
  },
): NablaNextPlanResponse => ({
  next: { effort: null, ...next } as NonNullable<NablaNextPlanResponse["next"]>,
  why: null,
  from: "Claude",
  to,
});

interface World {
  readonly answer?: NablaNextPlanResponse | "down";
  readonly instances?: Record<string, ProviderInstance>;
  readonly configured?: boolean;
  /** Runs while Nabla looks for the next plan. */
  readonly meanwhile?: Effect.Effect<void, never, never>;
}

/** Lets the last run of `chat` go on, and tells what Nabla was asked and what was sent. */
const goOn = (chat: OrchestrationV2ThreadProjection, world: World = {}) =>
  Effect.gen(function* () {
    const asked: Array<NablaNextPlanRequest> = [];
    const sent: Array<Message> = [];
    const steps: Array<string> = [];
    const instances = world.instances ?? {
      [CLAUDE]: instance("claudeAgent"),
      [WORK]: instance("claudeAgent"),
      [CODEX]: instance("codex"),
      [AGENT]: instance("claudeAgent"),
    };
    const step = (name: string) => Effect.sync(() => void steps.push(name));
    const ended = {
      chats: {
        getThreadRecords: () => Effect.succeed(chat),
      } as unknown as ProjectionStore.ProjectionStoreV2["Service"],
      threadId,
      run: chat.runs.at(-1)!,
    };
    const layer = NablaNextPlan.layer(() => ({})).pipe(
      Layer.provide(
        Layer.mergeAll(
          Layer.succeed(NablaConfig.NablaConfig, {
            configured: world.configured ?? true,
          } as NablaConfig.NablaConfig["Service"]),
          Layer.mock(NablaControlPlane.NablaControlPlane)({
            nextPlan: (request) =>
              Effect.gen(function* () {
                asked.push(request);
                yield* world.meanwhile ?? Effect.void;
                if (world.answer === "down") {
                  return yield* new NablaControlPlane.NablaControlPlaneUnreachableError({
                    operation: "nextPlan",
                    reason: "transport",
                  });
                }
                return world.answer ?? NOWHERE;
              }),
          }),
          Layer.mock(NablaAgentDirectory.NablaAgentDirectory)({
            lookup: (id) => Effect.succeed(id === AGENT ? Option.some(agent) : Option.none()),
          }),
          Layer.mock(NablaAgentRegistry.NablaAgentRegistry)({ sync: step("listed") }),
          Layer.mock(ProviderInstanceRegistryMutator.ProviderInstanceRegistryMutator)({
            reconcile: () => step("moved"),
          }),
          Layer.mock(ProviderInstanceRegistry.ProviderInstanceRegistry)({
            getInstance: (id) => Effect.succeed(instances[id]),
          }),
          ServerSettings.layerTest({
            providerInstances: Object.fromEntries(
              Object.entries(instances).map(([id, { driverKind }]) => [
                id,
                { driver: driverKind, enabled: true },
              ]),
            ),
          }),
        ),
      ),
    );
    return yield* Effect.gen(function* () {
      const nextPlan = yield* NablaNextPlan.NablaNextPlan;
      yield* TestClock.setTime(DateTime.toEpochMillis(ended.run.completedAt ?? at(0)));
      const before = yield* nextPlan.mayGoOn(ended);
      yield* nextPlan.goOn({
        ...ended,
        send: (command) =>
          step("sent").pipe(
            Effect.andThen(Effect.sync(() => void sent.push(command))),
            Effect.andThen(Effect.sync(() => assert.isTrue(nextPlan.isAsking(ended.run.id)))),
          ),
      });
      assert.isFalse(nextPlan.isAsking(ended.run.id));
      return { asked, sent, steps, before, after: yield* nextPlan.mayGoOn(ended) };
    }).pipe(Effect.provide(layer));
  });

const limited = (selection: ModelSelection, changes: Partial<OrchestrationV2Run> = {}) =>
  makeRun(1, { providerInstanceId: selection.instanceId, modelSelection: selection, ...changes });

describe("goOn", () => {
  const onOpus = limited({
    instanceId: CLAUDE,
    model: "claude-opus",
    options: [
      { id: "effort", value: "high" },
      { id: "contextWindow", value: "1m" },
      { id: "fastMode", value: true },
    ],
  });
  const request = message(1, "Fix the failing test", { attachments: [{ id: "image-1" }] });

  it.effect("keeps the model and its options on another account of the company", () =>
    Effect.gen(function* () {
      const { asked, sent, steps, before, after } = yield* goOn(makeChat([onOpus], [request]), {
        answer: goes("Claude Code (Work)", {
          instanceId: WORK,
          model: "claude-opus",
          effort: "high",
        }),
      });
      assert.deepEqual(asked, [
        {
          threadId,
          instanceId: CLAUDE,
          agentId: null,
          model: "claude-opus",
          effort: "high",
          startedAt: DateTime.formatIso(at(10)),
          resetAt: RESET,
          text: "Fix the failing test",
          runtimeMode: "auto-accept-edits",
          interactionMode: "default",
        },
      ] as unknown as Array<NablaNextPlanRequest>);
      const [command] = sent;
      assert.isTrue(NablaNextPlan.isNextPlan(command!));
      // Fast mode can bill beyond a plan, and nobody asked for it on this one.
      assert.deepEqual(command?.modelSelection, {
        instanceId: WORK,
        model: "claude-opus",
        options: [
          { id: "effort", value: "high" },
          { id: "contextWindow", value: "1m" },
        ],
      });
      assert.equal(
        command?.notification?.summary,
        "Claude is at its limit. Claude Code (Work) goes on with Opus.",
      );
      // Its own conversation goes on there, so what was asked is in it.
      assert.notInclude(command?.text ?? "", "Fix the failing test");
      assert.lengthOf(command?.attachments ?? [], 0);
      assert.deepEqual([steps, before, after], [["sent"], true, false]);
    }),
  );

  it.effect(
    "reports only the former CLI's work, including native children missing from its roster",
    () =>
      Effect.gen(function* () {
        const item = {
          runId: onOpus.id,
          providerThreadId: onOpus.providerThreadId,
          status: "running",
        };
        const chat = makeChat([onOpus], [request], {}, [
          {
            ...item,
            id: "native",
            type: "subagent",
            origin: "provider_native",
            title: "Check the build",
            providerThreadId: "child",
          },
          {
            ...item,
            id: "app",
            type: "subagent",
            origin: "app_owned",
            title: "Review changes",
            childThreadId: "review",
          },
          { ...item, id: "delegate", type: "dynamic_tool", toolName: "delegate_task" },
          {
            ...item,
            id: "other",
            type: "command_execution",
            input: "other session",
            providerThreadId: "peer",
          },
        ]);
        const { sent } = yield* goOn(chat, {
          answer: goes("Codex", { instanceId: CODEX, model: "gpt-test" }),
        });
        const text = sent[0]!.text;
        assert.include(text, "- subagent: Check the build");
        assert.notInclude(text, "Review changes");
        assert.notInclude(text, "delegate_task");
        assert.notInclude(text, "other session");
      }),
  );

  it.effect("hands another company the whole request", () =>
    Effect.gen(function* () {
      const { sent } = yield* goOn(makeChat([onOpus], [request]), {
        answer: goes("Codex", { instanceId: CODEX, model: "gpt-test", effort: "max" }),
      });
      assert.deepEqual(sent[0]?.modelSelection, {
        instanceId: CODEX,
        model: "gpt-test",
        options: [{ id: "reasoningEffort", value: "max" }],
      });
      assert.include(sent[0]?.text ?? "", "Fix the failing test");
      assert.lengthOf(sent[0]?.attachments ?? [], 1);
      assert.notInclude(sent[0]?.notification?.detail ?? "", "Fix the failing test");
    }),
  );

  it.effect("says so when only one model of the plan is full", () =>
    Effect.gen(function* () {
      const { sent } = yield* goOn(
        makeChat([limited({ instanceId: CLAUDE, model: "claude-fable" })], [request]),
        { answer: goes("Claude", { instanceId: CLAUDE, model: "claude-opus", effort: "high" }) },
      );
      assert.equal(
        sent[0]?.notification?.summary,
        "Claude is at its limit for Fable. It goes on with Opus.",
      );
    }),
  );

  it.effect("starts an agent only once its instance runs on the next plan", () =>
    Effect.gen(function* () {
      const run = limited({ instanceId: AGENT, model: "claude-opus" });
      const { asked, sent, steps } = yield* goOn(makeChat([run], [request]), {
        answer: goes("Codex", { instanceId: AGENT, model: "gpt-test", effort: "max" }),
        instances: { [AGENT]: instance("codex") },
      });
      assert.deepEqual([asked[0]?.agentId, asked[0]?.instanceId], ["bug_fixer", AGENT]);
      assert.deepEqual(steps, ["listed", "moved", "sent"]);
      assert.equal(sent[0]?.modelSelection?.instanceId, AGENT);
      assert.equal(
        sent[0]?.notification?.summary,
        "Claude is at its limit. Codex goes on with GPT Test until the limit resets.",
      );
      // Another chat may have moved the agent before, so the chat's own conversation tells whose it is.
      assert.include(sent[0]?.text ?? "", "Fix the failing test");
    }),
  );

  it.effect("goes on with the request itself after a second limit", () =>
    Effect.gen(function* () {
      const second = makeRun(2, { usageLimitContinuationOfRunId: FIRST });
      const { asked, sent } = yield* goOn(
        makeChat([onOpus, second], [request, message(2, "Continue where you left off.")]),
        { answer: goes("Codex", { instanceId: CODEX, model: "gpt-test" }) },
      );
      assert.equal(asked[0]?.text, "Fix the failing test");
      assert.equal(sent[0]?.text.split("Continue where you left off.").length, 2);
    }),
  );

  it.effect("leaves the chat where it is", () =>
    Effect.gen(function* () {
      const answer = goes("Codex", { instanceId: CODEX, model: "gpt-test" });
      const stays: ReadonlyArray<readonly [OrchestrationV2ThreadProjection, World, number]> = [
        [makeChat([onOpus], [request]), { answer: NOWHERE }, 1],
        [makeChat([onOpus], [request]), { answer: "down" }, 1],
        [
          makeChat([onOpus], [request]),
          { answer, instances: { [CODEX]: instance("codex", false) } },
          1,
        ],
        [makeChat([onOpus], [request], { failure: "provider_error" }), { answer }, 0],
        [makeChat([onOpus], [request], { thread: { archivedAt: at(1) } }), { answer }, 0],
        [makeChat([onOpus], [request], { thread: { settledOverride: "settled" } }), { answer }, 0],
        [makeChat([onOpus], [message(1, "/compact")]), { answer }, 0],
        [makeChat([{ ...onOpus, status: "completed" }], [request]), { answer }, 0],
        [makeChat([onOpus], [request]), { answer, configured: false }, 0],
      ];
      for (const [chat, world, asks] of stays) {
        const { asked, sent, after } = yield* goOn(chat, world);
        assert.deepEqual([asked.length, sent.length, after], [asks, 0, false]);
      }
    }),
  );
});

describe("mayGoOn", () => {
  it.effect("holds until it is decided, and never for a run nobody reacts to any more", () =>
    Effect.gen(function* () {
      const chat = makeChat([makeRun(1)], [message(1, "Fix it")]);
      const waits: Array<boolean> = [];
      const { before, after } = yield* goOn(chat, {
        meanwhile: Effect.gen(function* () {
          // Long past the window of a run that is not asked about.
          yield* TestClock.adjust("1 minute");
          waits.push(true);
        }),
      });
      assert.deepEqual([before, after, waits], [true, false, [true]]);
      const old = makeChat([makeRun(1, { completedAt: at(-60) })], [message(1, "Fix it")]);
      assert.isFalse((yield* goOn(old)).after);
    }),
  );
});

describe("the runs a limit connects", () => {
  const first = makeRun(1);
  const next = makeRun(2, { status: "completed", usageLimitContinuationOfRunId: FIRST });

  it("goes on with the same work right after a limit, and starts new work after a reset", () => {
    assert.equal(NablaNextPlan.continuedRunId(next, [first, next]), FIRST);
    const resumed = { ...next, requestedAt: DateTime.add(at(0), { hours: 3 }) };
    assert.isUndefined(NablaNextPlan.continuedRunId(resumed, [first, resumed]));
    const restarted = makeRun(3, { restartContinuationOfRunId: next.id });
    assert.equal(NablaNextPlan.continuedRunId(restarted, [first, next, restarted]), next.id);
  });

  it("takes along what waits for the full plan or model", () => {
    const queued = (ordinal: number, selection: ModelSelection) =>
      makeRun(ordinal, {
        status: "queued",
        providerInstanceId: selection.instanceId,
        modelSelection: selection,
      });
    const chat = {
      runs: [
        first,
        queued(2, { instanceId: CLAUDE, model: "claude-opus" }),
        queued(3, { instanceId: CLAUDE, model: "claude-fable" }),
        queued(4, { instanceId: CODEX, model: "gpt-test" }),
      ],
      messages: [1, 2, 3, 4].map((ordinal) => message(ordinal, "")),
    } as unknown as OrchestrationV2ThreadProjection;
    const taken = (next: ModelSelection) =>
      NablaNextPlan.waitingForLimit(chat, first, next).map(({ id }) => String(id));
    assert.deepEqual(taken({ instanceId: CODEX, model: "gpt-test" }), ["message:2", "message:3"]);
    assert.deepEqual(taken({ instanceId: CLAUDE, model: "claude-fable" }), ["message:2"]);
  });
});
