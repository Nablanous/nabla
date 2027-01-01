import { assert, it } from "@effect/vitest";
import {
  CommandId,
  EnvironmentId,
  MessageId,
  type OrchestrationV2ProviderCapabilities,
  type OrchestrationV2ThreadProjection,
  ProviderInstanceId,
  ProviderSessionId,
  ProviderThreadId,
  RunAttemptId,
  RunId,
  ThreadId,
} from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";

import { CodexProviderCapabilitiesV2 } from "./Adapters/CodexAdapterV2.ts";
import * as CommandPolicy from "./CommandPolicy.ts";

const commandId = CommandId.make("command-policy-test");
const threadId = ThreadId.make("command-policy-thread");
const activeRunId = RunId.make("command-policy-active-run");
const activeAttemptId = RunAttemptId.make("command-policy-active-attempt");
const userMessageId = MessageId.make("command-policy-user-message");

const baseCapabilities: OrchestrationV2ProviderCapabilities = CodexProviderCapabilitiesV2;

function capabilities(
  override: (current: OrchestrationV2ProviderCapabilities) => OrchestrationV2ProviderCapabilities,
): OrchestrationV2ProviderCapabilities {
  return override(baseCapabilities);
}

function dispatchProjection(
  sessionCapabilities?: OrchestrationV2ProviderCapabilities,
): OrchestrationV2ThreadProjection {
  const providerThreadId = ProviderThreadId.make("command-policy-provider-thread");
  const providerSessionId = ProviderSessionId.make("command-policy-provider-session");
  return {
    runs:
      sessionCapabilities === undefined
        ? []
        : [
            {
              id: activeRunId,
              status: "running",
              providerThreadId,
              activeAttemptId,
              userMessageId,
            },
          ],
    messages: [{ id: userMessageId, text: "first", attachments: [] }],
    providerThreads:
      sessionCapabilities === undefined ? [] : [{ id: providerThreadId, providerSessionId }],
    providerSessions:
      sessionCapabilities === undefined
        ? []
        : [{ id: providerSessionId, capabilities: sessionCapabilities }],
    providerTurns:
      sessionCapabilities === undefined
        ? []
        : [{ runAttemptId: activeAttemptId, status: "running" }],
  } as unknown as OrchestrationV2ThreadProjection;
}

it("resolves automatic message delivery from authoritative provider capabilities", () => {
  assert.deepEqual(
    CommandPolicy.resolveMessageDispatchIntent(
      dispatchProjection(),
      { type: "start_immediately" },
      "auto",
    ),
    { type: "start_immediately" },
  );
  assert.deepEqual(
    CommandPolicy.resolveMessageDispatchIntent(
      dispatchProjection(baseCapabilities),
      { type: "start_immediately" },
      "auto",
    ),
    { type: "steer_active", targetRunId: activeRunId },
  );
  assert.deepEqual(
    CommandPolicy.resolveMessageDispatchIntent(
      dispatchProjection(
        capabilities((current) => ({
          ...current,
          turns: {
            ...current.turns,
            supportsActiveSteering: false,
            supportsQueuedMessages: true,
            supportsSteeringByInterruptRestart: true,
          },
        })),
      ),
      { type: "start_immediately" },
      "auto",
    ),
    { type: "queue_after_active" },
  );
  assert.deepEqual(
    CommandPolicy.resolveMessageDispatchIntent(
      dispatchProjection(
        capabilities((current) => ({
          ...current,
          turns: {
            ...current.turns,
            supportsActiveSteering: false,
            supportsQueuedMessages: false,
            supportsSteeringByInterruptRestart: true,
          },
        })),
      ),
      { type: "start_immediately" },
      "auto",
    ),
    { type: "restart_active", targetRunId: activeRunId },
  );
});

it("keeps an automatic follow-up behind only its own sender's pending message", () => {
  const base = dispatchProjection(baseCapabilities);
  const senderThreadId = ThreadId.make("sender");
  const linkedSender = {
    environmentId: EnvironmentId.make("remote"),
    threadId: senderThreadId,
    title: "Sender",
  };
  const pending = MessageId.make("pending");
  const steer = { type: "steer_active", targetRunId: activeRunId } as const;
  const queue = { type: "queue_after_active" } as const;
  const send = (
    first: { senderThreadId?: ThreadId; linkedSender?: typeof linkedSender },
    next: typeof first,
    status: "queued" | "cancelled" = "queued",
    deliveryIntent: "auto" | "steer" | "restart" = "auto",
  ) =>
    CommandPolicy.resolveMessageDispatch(
      {
        ...base,
        runs: [
          ...base.runs,
          { ...base.runs[0]!, id: RunId.make("pending-run"), userMessageId: pending, status },
        ],
        messages: [...base.messages, { ...base.messages[0]!, ...first, id: pending }],
      },
      {
        ...next,
        dispatchMode: { type: "start_immediately" },
        deliveryIntent,
        text: "Next",
        attachments: [],
      },
    );

  assert.deepEqual(send({ senderThreadId }, { senderThreadId }), queue);
  assert.deepEqual(
    send({ linkedSender }, { linkedSender: { ...linkedSender, title: "Renamed" } }),
    queue,
  );
  assert.deepEqual(send({ senderThreadId }, { senderThreadId: ThreadId.make("other") }), steer);
  assert.deepEqual(send({ senderThreadId }, { linkedSender }), steer);
  assert.deepEqual(send({ linkedSender }, { senderThreadId }), steer);
  assert.deepEqual(
    send(
      { linkedSender },
      { linkedSender: { ...linkedSender, environmentId: EnvironmentId.make("other") } },
    ),
    steer,
  );
  assert.deepEqual(send({}, {}), steer);
  assert.deepEqual(send({ senderThreadId }, { senderThreadId }, "cancelled"), steer);
  assert.deepEqual(send({ senderThreadId }, { senderThreadId }, "queued", "steer"), steer);
  assert.deepEqual(send({ senderThreadId }, { senderThreadId }, "queued", "restart"), {
    type: "restart_active",
    targetRunId: activeRunId,
  });
});

it.each(["preparing", "starting"] as const)(
  "queues an automatic message while the handoff run is %s",
  (status) => {
    const projection = dispatchProjection(baseCapabilities);
    assert.deepEqual(
      CommandPolicy.resolveMessageDispatchIntent(
        { ...projection, runs: projection.runs.map((run) => ({ ...run, status })) },
        { type: "start_immediately" },
        "auto",
      ),
      { type: "queue_after_active" },
    );
  },
);

it.each([
  ["has not started", []],
  ["is pending", [{ runAttemptId: activeAttemptId, status: "pending" }]],
  ["has completed", [{ runAttemptId: activeAttemptId, status: "completed" }]],
  [
    "belongs to a previous attempt",
    [{ runAttemptId: RunAttemptId.make("previous-attempt"), status: "running" }],
  ],
])("queues only automatic delivery when the active run's provider turn %s", (_, providerTurns) => {
  const projection = {
    ...dispatchProjection(baseCapabilities),
    providerTurns,
  } as unknown as OrchestrationV2ThreadProjection;
  assert.deepEqual(
    CommandPolicy.resolveMessageDispatchIntent(projection, { type: "start_immediately" }, "auto"),
    { type: "queue_after_active" },
  );
  assert.deepEqual(
    CommandPolicy.resolveMessageDispatchIntent(projection, { type: "start_immediately" }, "steer"),
    { type: "steer_active", targetRunId: activeRunId },
  );
  assert.deepEqual(
    CommandPolicy.resolveMessageDispatchIntent(
      projection,
      { type: "start_immediately" },
      "restart",
    ),
    { type: "restart_active", targetRunId: activeRunId },
  );
});

it("queues what the composer sends while a turn runs beside the conversation", () => {
  const projection = dispatchProjection(baseCapabilities);
  const beside = {
    ...projection,
    runs: projection.runs.map((run) => ({ ...run, besideConversation: true as const })),
  };
  const deliver = (deliveryIntent: "auto" | "steer" | "restart") =>
    CommandPolicy.resolveMessageDispatchIntent(
      beside,
      { type: "start_immediately" },
      deliveryIntent,
    );
  assert.deepEqual(deliver("auto"), { type: "queue_after_active" });
  // The composer's default for a running turn.
  assert.deepEqual(deliver("steer"), { type: "queue_after_active" });
  assert.deepEqual(deliver("restart"), { type: "restart_active", targetRunId: activeRunId });
  const named = { type: "steer_active", targetRunId: activeRunId } as const;
  assert.deepEqual(CommandPolicy.resolveMessageDispatchIntent(beside, named), named);
});

// regression: #26695 an interrupt-restart steer cancels Copilot's background agents
it("queues a steer for a provider that cannot steer either way", () => {
  const projection = dispatchProjection(
    capabilities((current) => ({
      ...current,
      turns: {
        ...current.turns,
        supportsActiveSteering: false,
        supportsSteeringByInterruptRestart: false,
        supportsQueuedMessages: true,
      },
    })),
  );
  for (const deliveryIntent of ["auto", "steer"] as const) {
    assert.deepEqual(
      CommandPolicy.resolveMessageDispatchIntent(
        projection,
        { type: "start_immediately" },
        deliveryIntent,
      ),
      { type: "queue_after_active" },
    );
  }
  assert.deepEqual(
    CommandPolicy.resolveMessageDispatchIntent(projection, {
      type: "steer_active",
      targetRunId: activeRunId,
    }),
    { type: "queue_after_active" },
  );
  assert.deepEqual(
    CommandPolicy.resolveMessageDispatchIntent(
      projection,
      { type: "start_immediately" },
      "restart",
    ),
    { type: "restart_active", targetRunId: activeRunId },
  );
  assert.deepEqual(
    CommandPolicy.resolveMessageDispatchIntent(projection, {
      type: "steer_active",
      targetRunId: RunId.make("command-policy-missing-run"),
    }),
    { type: "steer_active", targetRunId: RunId.make("command-policy-missing-run") },
  );
});

// regression: #32606 a slash command steered into a running turn replaced the task
it.each([
  ["/compact", { type: "queue_after_active" }],
  ["/context", { type: "queue_after_active" }],
  [" /context all\n", { type: "queue_after_active" }],
  ["/plugin:review-pr 12", { type: "queue_after_active" }],
  ["/home/me/x.ts fails", { type: "steer_active", targetRunId: activeRunId }],
  ["/ context", { type: "steer_active", targetRunId: activeRunId }],
  ["$skill /context", { type: "steer_active", targetRunId: activeRunId }],
] as const)("steers %j only when it is not a slash command", (text, expected) => {
  const projection = dispatchProjection(baseCapabilities);
  for (const deliveryIntent of ["auto", "steer"] as const) {
    assert.deepEqual(
      CommandPolicy.resolveMessageDispatch(projection, {
        dispatchMode: { type: "start_immediately" },
        deliveryIntent,
        text,
        attachments: [],
      }),
      expected,
    );
  }
});

it("still steers a slash-prefixed message that carries an attachment", () => {
  const projection = dispatchProjection(baseCapabilities);
  const attachment = {
    type: "image" as const,
    id: "att:1",
    name: "screen.png",
    mimeType: "image/png",
    sizeBytes: 64,
  };
  for (const deliveryIntent of ["auto", "steer"] as const) {
    assert.deepEqual(
      CommandPolicy.resolveMessageDispatch(projection, {
        dispatchMode: { type: "start_immediately" },
        deliveryIntent,
        text: "/context",
        attachments: [attachment],
      }),
      { type: "steer_active", targetRunId: activeRunId },
    );
  }
});

it("queues an auto slash command even on a restart-only provider, while keeping explicit restarts", () => {
  const projection = dispatchProjection(
    capabilities((current) => ({
      ...current,
      turns: {
        ...current.turns,
        supportsActiveSteering: false,
        supportsQueuedMessages: false,
        supportsSteeringByInterruptRestart: true,
      },
    })),
  );
  assert.deepEqual(
    CommandPolicy.resolveMessageDispatch(projection, {
      dispatchMode: { type: "start_immediately" },
      deliveryIntent: "auto",
      text: "/context",
      attachments: [],
    }),
    { type: "queue_after_active" },
  );
  assert.deepEqual(
    CommandPolicy.resolveMessageDispatch(projection, {
      dispatchMode: { type: "start_immediately" },
      deliveryIntent: "restart",
      text: "/context",
      attachments: [],
    }),
    { type: "restart_active", targetRunId: activeRunId },
  );
  assert.deepEqual(
    CommandPolicy.resolveMessageDispatch(projection, {
      dispatchMode: { type: "restart_active", targetRunId: activeRunId },
      text: "/context",
      attachments: [],
    }),
    { type: "restart_active", targetRunId: activeRunId },
  );
});

it.each(["/compact", " /LOGOUT "])("queues a steer sent while %s runs", (text) => {
  const projection = dispatchProjection(baseCapabilities);
  const maintenance = {
    ...projection,
    messages: [{ id: userMessageId, text, attachments: [] }],
  } as unknown as OrchestrationV2ThreadProjection;
  for (const deliveryIntent of ["auto", "steer"] as const) {
    assert.deepEqual(
      CommandPolicy.resolveMessageDispatchIntent(
        maintenance,
        { type: "start_immediately" },
        deliveryIntent,
      ),
      { type: "queue_after_active" },
    );
  }
  assert.deepEqual(
    CommandPolicy.resolveMessageDispatchIntent(maintenance, {
      type: "steer_active",
      targetRunId: activeRunId,
    }),
    { type: "queue_after_active" },
  );
  assert.deepEqual(
    CommandPolicy.resolveMessageDispatchIntent(
      maintenance,
      { type: "start_immediately" },
      "restart",
    ),
    { type: "restart_active", targetRunId: activeRunId },
  );
});

const layer = it.layer(CommandPolicy.layer);

layer("CommandPolicyV2", (it) => {
  it.effect("forks a busy source through portable context", () =>
    Effect.gen(function* () {
      const policy = yield* CommandPolicy.CommandPolicyV2;
      const decide = (sourceBusy: boolean) =>
        policy.decideForkExecution({
          commandId,
          threadId,
          providerInstanceId: ProviderInstanceId.make("codex"),
          capabilities: CodexProviderCapabilitiesV2,
          sameProvider: true,
          hasStrongNativeSource: true,
          sourceRunStatus: "completed",
          fromSpecificTurn: true,
          sourceBusy,
        });

      assert.equal(yield* decide(false), "native_fork");
      assert.equal(yield* decide(true), "portable_context");
    }),
  );
});
