import { expect, it } from "@effect/vitest";
import {
  MessageId,
  type NablaAdmissionDecision,
  type NablaAdmissionRequest,
  type OrchestrationV2AppThread,
  ProviderDriverKind,
  ProviderInstanceId,
  ProviderSessionId,
  ProviderThreadId,
  ProviderTurnId,
  RunAttemptId,
  RunId,
  ThreadId,
} from "@nabla-engine/contracts";
import type * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import { describe } from "vite-plus/test";

import * as ServerSettings from "../serverSettings.ts";
import * as EventSink from "../orchestration-v2/EventSink.ts";
import * as ProjectionStore from "../orchestration-v2/ProjectionStore.ts";
import * as ProviderSessionManager from "../orchestration-v2/ProviderSessionManager.ts";
import * as ProviderTurnControlService from "../orchestration-v2/ProviderTurnControlService.ts";
import * as NablaAdmission from "./NablaAdmission.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";

const threadId = ThreadId.make("thread-control");
const runId = RunId.make("run-control");
const attemptId = RunAttemptId.make("attempt-control");
const messageId = MessageId.make("message-steer");
const providerThreadId = ProviderThreadId.make("provider-thread-control");
const providerTurnId = ProviderTurnId.make("provider-turn-control");
const providerSessionId = ProviderSessionId.make("provider-session-control");
const claude = ProviderInstanceId.make("claudeAgent");

const thread = {
  id: threadId,
  createdBy: "user",
  creationSource: "web",
  runtimeMode: "full-access",
  lineage: { parentThreadId: null, relationshipToParent: null, rootThreadId: threadId },
} as unknown as OrchestrationV2AppThread;
const run = {
  id: runId,
  status: "running",
  activeAttemptId: attemptId,
  modelSelection: { instanceId: claude, model: "claude-sonnet-5-5" },
} as unknown as NonNullable<ProjectionStore.ProjectionProviderControlContext["run"]>;
const providerThread = {
  id: providerThreadId,
  providerSessionId,
  providerInstanceId: claude,
} as unknown as NonNullable<ProjectionStore.ProjectionProviderControlContext["providerThread"]>;
const providerTurn = {
  id: providerTurnId,
  providerThreadId,
  runAttemptId: attemptId,
  status: "running",
} as unknown as NonNullable<ProjectionStore.ProjectionProviderControlContext["providerTurn"]>;
const steerMessage = {
  id: messageId,
  text: "Use the smaller fix.",
  attachments: [],
  createdBy: "agent",
  creationSource: "server",
} as unknown as NonNullable<ProjectionStore.ProjectionProviderControlContext["message"]>;

const makeHarness = (decision: () => NablaAdmissionDecision) => {
  const requests: Array<NablaAdmissionRequest> = [];
  const calls: Array<string> = [];
  const layerDoor = NablaAdmission.layer.pipe(
    Layer.provideMerge(
      Layer.mergeAll(
        Layer.mock(NablaControlPlane.NablaControlPlane)({
          admit: (request) => Effect.sync(() => (requests.push(request), decision())),
        }),
        NablaAgentDirectory.layer,
        ServerSettings.layerTest(),
      ),
    ),
  );
  const session = Effect.gen(function* () {
    const admission = yield* NablaAdmission.NablaAdmission;
    return admission.withTicketBackstop({
      instanceId: claude,
      driver: ProviderDriverKind.make("claudeAgent"),
      steerTurn: (input: ProviderAdapter.ProviderAdapterV2SteerInput) =>
        Effect.sync(() => void calls.push(`steer:${input.message.text}`)),
      applyModelSelection: (input: { readonly modelSelection: { readonly model: string } }) =>
        Effect.sync(() => void calls.push(`switch:${input.modelSelection.model}`)),
    } as unknown as ProviderAdapter.ProviderAdapterV2SessionRuntime);
  });
  const layer = ProviderTurnControlService.layer.pipe(
    Layer.provide(
      Layer.mergeAll(
        Layer.mock(EventSink.EventSinkV2)({}),
        Layer.mock(ProjectionStore.ProjectionStoreV2)({
          getProviderControlContext: () =>
            Effect.succeed({
              providerThread,
              providerTurn,
              attempt: undefined,
              message: steerMessage,
              run,
            }),
          getRunningTurnContext: () => Effect.succeed({ run, providerThread, providerTurn }),
          getThreadRecords: () => Effect.succeed({ thread } as never),
        }),
        Layer.effect(
          ProviderSessionManager.ProviderSessionManagerV2,
          Effect.map(session, (live) =>
            ProviderSessionManager.ProviderSessionManagerV2.of({
              get: () => Effect.succeedSome(live),
            } as unknown as ProviderSessionManager.ProviderSessionManagerV2["Service"]),
          ),
        ),
      ),
    ),
    Layer.provideMerge(layerDoor),
  );
  return { layer, requests, calls };
};

const refuse: NablaAdmissionDecision = {
  decision: "refuse",
  ticket: null,
  billingClass: "subscription",
  reason: { code: "not_delegatable", message: "Only you can steer this agent." },
};
const allow: NablaAdmissionDecision = {
  decision: "allow",
  ticket: "ticket-control",
  billingClass: "subscription",
  reason: null,
};

const steer = Effect.gen(function* () {
  const control = yield* ProviderTurnControlService.ProviderTurnControlServiceV2;
  return yield* control.steer({
    threadId,
    providerSessionId,
    providerThreadId,
    providerTurnId,
    messageId,
    modelSelection: { instanceId: claude, model: "claude-opus-5-5" },
  });
});
const switchModel = Effect.gen(function* () {
  const control = yield* ProviderTurnControlService.ProviderTurnControlServiceV2;
  return yield* control.applyModelSelection({
    threadId,
    providerSessionId,
    providerThreadId,
    modelSelection: { instanceId: claude, model: "claude-haiku-5-5" },
  });
});

describe("running-turn controls through the cost door", () => {
  it.effect("declines a refused steer, so it queues as a follow-up, and never sends it", () => {
    const harness = makeHarness(() => refuse);
    return Effect.gen(function* () {
      const error = yield* steer.pipe(Effect.flip);

      expect(error).toMatchObject({
        _tag: "ProviderTurnControlError",
        operation: "steer",
        steerDeclined: true,
        cause: { _tag: "NablaAdmissionRefusedError", code: "not_delegatable" },
      });
      expect(harness.requests).toEqual([
        expect.objectContaining({
          phase: "turn.steer",
          runId,
          attemptId,
          model: "claude-opus-5-5",
          messageCreatedBy: "agent",
          messageCreationSource: "server",
        }),
      ]);
      expect(harness.calls).toEqual([]);
    }).pipe(Effect.provide(harness.layer));
  });

  it.effect("sends an admitted steer through the backstopped session", () => {
    const harness = makeHarness(() => allow);
    return Effect.gen(function* () {
      yield* steer;
      const admission = yield* NablaAdmission.NablaAdmission;

      expect(harness.calls).toEqual(["steer:Use the smaller fix."]);
      expect(yield* admission.hasTicket({ runId, steerMessageId: messageId })).toBe(true);
    }).pipe(Effect.provide(harness.layer));
  });

  it.effect("leaves the running process on its model when Nabla refuses the switch", () => {
    let decision: NablaAdmissionDecision = refuse;
    const harness = makeHarness(() => decision);
    return Effect.gen(function* () {
      yield* switchModel;
      expect(harness.calls).toEqual([]);
      expect(harness.requests[0]).toMatchObject({
        phase: "model.switch",
        model: "claude-haiku-5-5",
        runId,
        attemptId,
      });

      decision = allow;
      yield* switchModel;
      expect(harness.calls).toEqual(["switch:claude-haiku-5-5"]);
    }).pipe(Effect.provide(harness.layer));
  });
});
