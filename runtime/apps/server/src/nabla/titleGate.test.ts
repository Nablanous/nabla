import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import {
  CommandId,
  MessageId,
  type NablaAdmissionDecision,
  type OrchestrationV2AppThread,
  type OrchestrationV2ConversationMessage,
  type OrchestrationV2Run,
  ProjectId,
  ProviderInstanceId,
  RunAttemptId,
  RunId,
  ThreadId,
} from "@nabla-engine/contracts";
import * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as Layer from "effect/Layer";
import * as TestClock from "effect/testing/TestClock";
import { describe, vi } from "vite-plus/test";

import * as ProjectStore from "../orchestration-v2/ProjectStore.ts";
import * as ThreadManagementService from "../orchestration-v2/ThreadManagementService.ts";
import * as ThreadTitleRegeneration from "../orchestration-v2/ThreadTitleRegenerationService.ts";
import * as ServerSettings from "../serverSettings.ts";
import * as TextGeneration from "../textGeneration/TextGeneration.ts";
import * as NablaAdmission from "./NablaAdmission.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import * as NablaAgentOverlayResolver from "./NablaAgentOverlayResolver.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";

const now = DateTime.makeUnsafe("2026-11-16T12:00:00Z");
const threadId = ThreadId.make("thread-title");
const projectId = ProjectId.make("project-title");
const runId = RunId.make("run-title");
const attemptId = RunAttemptId.make("attempt-title");
const messageId = MessageId.make("message-title");
const requestId = CommandId.make("command-title");
const claude = ProviderInstanceId.make("claudeAgent");

const thread = {
  id: threadId,
  projectId,
  title: "New thread",
  modelSelection: { instanceId: claude, model: "claude-haiku-5-5" },
  titleRegeneration: { requestId, startedAt: now },
  createdBy: "user",
  creationSource: "web",
  runtimeMode: "full-access",
  worktreePath: null,
  forkedFrom: null,
  lineage: { parentThreadId: null, relationshipToParent: null, rootThreadId: threadId },
} as unknown as OrchestrationV2AppThread;
const message = {
  id: messageId,
  runId,
  role: "user",
  text: "Fix the login redirect",
  attachments: [],
  streaming: false,
  createdBy: "user",
  creationSource: "web",
} as unknown as OrchestrationV2ConversationMessage;
const run = {
  id: runId,
  activeAttemptId: attemptId,
  modelSelection: { instanceId: claude, model: "claude-haiku-5-5" },
} as unknown as OrchestrationV2Run;

const allow: NablaAdmissionDecision = {
  decision: "allow",
  ticket: "ticket-title",
  billingClass: "subscription",
  reason: null,
};
const refuse: NablaAdmissionDecision = {
  decision: "refuse",
  ticket: null,
  billingClass: "subscription",
  reason: { code: "not_delegatable", message: "Only a person can start this agent." },
};

/** The real title service and cost door, over a stub Nabla, thread store and model. */
const makeHarness = (decision: NablaAdmissionDecision) => {
  const generateThreadTitle = vi.fn(() => Effect.succeed({ title: "Login redirect fix" }));
  const completed: Array<{ readonly title?: string | undefined }> = [];
  const layerDoor = NablaAdmission.layer.pipe(
    Layer.provideMerge(NablaAgentOverlayResolver.layer),
    Layer.provideMerge(
      Layer.mergeAll(
        Layer.mock(NablaControlPlane.NablaControlPlane)({ admit: () => Effect.succeed(decision) }),
        NablaAgentDirectory.layer,
        ServerSettings.layerTest(),
      ),
    ),
  );
  const layer = ThreadTitleRegeneration.layer.pipe(
    Layer.provide(
      Layer.mergeAll(
        Layer.mock(ThreadManagementService.ThreadManagementService)({
          getThreadRecords: () => Effect.succeed({ thread, messages: [message] } as never),
          dispatch: (command) =>
            Effect.sync(() => {
              if (command.type === "thread.title.regeneration.complete") completed.push(command);
              return {} as never;
            }),
        }),
        Layer.mock(ProjectStore.ProjectStoreV2)({
          get: () => Effect.succeedSome({ title: "Project", workspaceRoot: "/repo" } as never),
        }),
        Layer.mock(TextGeneration.TextGeneration)({ generateThreadTitle }),
        ServerSettings.layerTest(),
        NodeServices.layer,
      ),
    ),
    Layer.provideMerge(layerDoor),
  );
  const generateTitle = Effect.gen(function* () {
    const titles = yield* ThreadTitleRegeneration.ThreadTitleRegenerationService;
    return yield* titles
      .execute({ threadId, requestId, kind: { type: "initial", messageId } })
      .pipe(Effect.forkChild({ startImmediately: true }));
  });
  const startTurn = Effect.gen(function* () {
    const admission = yield* NablaAdmission.NablaAdmission;
    yield* Effect.exit(
      admission.admitTurnStart({
        thread,
        run,
        attemptId,
        message,
        runtimePolicy: ProviderAdapter.ProviderAdapterV2RuntimePolicy.make({
          runtimeMode: "full-access",
          interactionMode: "default",
          cwd: "/repo",
        }),
      }),
    );
  });
  return { layer, generateThreadTitle, completed, generateTitle, startTurn };
};

describe("a new thread's first title", () => {
  it.effect("is not generated when the cost door refused the turn it names", () => {
    const harness = makeHarness(refuse);
    return Effect.gen(function* () {
      const title = yield* harness.generateTitle;
      yield* harness.startTurn;
      yield* Fiber.join(title);

      expect(harness.generateThreadTitle).not.toHaveBeenCalled();
      expect(harness.completed).toHaveLength(1);
      expect(harness.completed[0]?.title).toBeUndefined();
    }).pipe(Effect.provide(harness.layer));
  });

  it.effect("waits for an admitted start, then is generated", () => {
    const harness = makeHarness(allow);
    return Effect.gen(function* () {
      const title = yield* harness.generateTitle;
      expect(harness.generateThreadTitle).not.toHaveBeenCalled();
      yield* harness.startTurn;
      yield* Fiber.join(title);

      expect(harness.generateThreadTitle).toHaveBeenCalledOnce();
      expect(harness.completed[0]?.title).toBe("Login redirect fix");
    }).pipe(Effect.provide(harness.layer));
  });

  it.effect("is generated after the wait when the start never reaches the door", () => {
    const harness = makeHarness(refuse);
    return Effect.gen(function* () {
      const title = yield* harness.generateTitle;
      yield* TestClock.adjust("30 seconds");
      yield* Fiber.join(title);

      expect(harness.generateThreadTitle).toHaveBeenCalledOnce();
    }).pipe(Effect.provide(harness.layer));
  });
});
