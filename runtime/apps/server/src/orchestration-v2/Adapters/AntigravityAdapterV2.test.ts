// @effect-diagnostics-next-line nodeBuiltinImport:off -- Effect cannot request a Windows junction.
import * as NodeFSP from "node:fs/promises";

import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, describe, it } from "@effect/vitest";
import {
  ChatFileAttachment,
  EnvironmentId,
  MessageId,
  NodeId,
  ProjectId,
  ProviderInstanceId,
  ProviderSessionId,
  RunAttemptId,
  RunId,
  ThreadId,
  type NablaOverlay,
  type RuntimeMode,
} from "@nabla-engine/contracts";
import { symlinksSupported } from "@nabla-engine/shared/testing/symlinks";
import { resolveSelfInvocation } from "@nabla-engine/shared/nodeRuntime";
import { nablaBuilderCardsOf } from "@nabla-engine/shared/nablaCapabilityCards";
import { htmlRenderFromToolItem } from "@nabla-engine/shared/toolOutput";
import * as Cause from "effect/Cause";
import * as SecureRandom from "effect/crypto/SecureRandom";
import * as DateTime from "effect/DateTime";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as FileSystem from "effect/FileSystem";
import * as Fiber from "effect/Fiber";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import * as Queue from "effect/Queue";
import * as Ref from "effect/Ref";
import * as Result from "effect/Result";
import * as Stream from "effect/Stream";
import { ChildProcessSpawner } from "effect/process";
import type * as EffectAcpSchema from "@nabla-engine/effect-acp/compat";
import * as EffectAcpErrors from "@nabla-engine/effect-acp/errors";

import { knownProviderFailureMessage } from "@nabla-engine/provider-core/server/failure";
import * as ProviderHost from "@nabla-engine/provider-core/server/ProviderHost";
import * as McpProviderSessions from "@nabla-engine/provider-core/server/McpProviderSessions";
import * as TestProviderHost from "@nabla-engine/provider-testing/TestProviderHost";
import type * as AcpSessionRuntime from "@nabla-engine/provider-acp/server/AcpSessionRuntime";
import { makeAntigravityAcpRuntime } from "../../provider/acp/AntigravityAcpSupport.ts";
import { normalizeAntigravitySessionUpdate } from "../../provider/acp/AntigravityProtocol.ts";
import { ANTIGRAVITY_SIGN_IN_REQUIRED_MESSAGE } from "../../provider/antigravityAuthSupport.ts";
import * as IdAllocator from "@nabla-engine/provider-core/server/IdAllocator";
import { ANTIGRAVITY_OVERLAY_NOT_CARRIED } from "../../nabla/antigravityAgentOverlay.ts";
import type { AntigravityQuestions } from "../../nabla/antigravityApproval.ts";
import { AFTER_DECLINE_PROMPT } from "../../nabla/antigravityDecline.ts";
import * as NablaAgentOverlayResolver from "../../nabla/NablaAgentOverlayResolver.ts";
import * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import {
  makeAntigravityAcpAdapterFlavor,
  makeAntigravityAdapterV2,
} from "./AntigravityAdapterV2.ts";

const flavorOptions: Parameters<typeof makeAntigravityAcpAdapterFlavor>[0] = {
  instanceId: ProviderInstanceId.make("antigravity-test"),
  random: undefined as never,
  fileSystem: undefined as never,
  path: undefined as never,
  host: undefined as never,
  selfInvocation: undefined as never,
  makeRuntime: () => Effect.die("not spawned in this test"),
  withProcess: (_stop, task) => task,
  defaultModel: Effect.undefined,
};
const flavor = makeAntigravityAcpAdapterFlavor(flavorOptions);

function permissionRequest(
  toolCallId: string,
  options: ReadonlyArray<EffectAcpSchema.PermissionOption>,
): EffectAcpSchema.RequestPermissionRequest {
  return {
    sessionId: "session-1",
    options,
    toolCall: { toolCallId, title: "Which branch?" },
  };
}

describe("AntigravityAdapterV2 flavor", () => {
  it("keeps a successful subagent launch running until the parent turn becomes idle", () => {
    const batch = flavor.extractSubagentUpdate?.({
      toolCallId: "trajectory:4",
      title: "Running start_subagent",
      kind: "other",
      status: "completed",
      data: { rawOutput: "Started two agents." },
    });
    assert.equal(batch?.status, "running");
    assert.equal(batch?.prompt, "Started two agents.");
    assert.isNull(batch?.result);
    assert.isTrue(flavor.subagentsIdleOnTurnCompletion);

    // Permission prompts carry the launch; later updates for the same call do not.
    const launch = flavor.extractSubagentUpdate?.({
      toolCallId: "35bea692fa95447fbdae6333fec5515f",
      title: "Run invoke_subagent?",
      kind: "other",
      status: "pending",
      data: {
        rawInput: {
          Subagents: [{ TypeName: "research", Role: "Readme Reader", Prompt: "Read README.md" }],
        },
      },
    });
    assert.equal(launch?.title, "Readme Reader");
    assert.equal(launch?.prompt, "Read README.md");
  });

  it("routes interaction_* permission requests to the question card", () => {
    const question = flavor.extractPermissionQuestion?.(
      permissionRequest("interaction_1", [
        { optionId: "main", name: "main", kind: "allow_once" },
        { optionId: "dev", name: "dev", kind: "allow_once" },
      ]),
    );
    assert.isDefined(question);
    assert.deepEqual(
      question?.question.options.map((option) => option.label),
      ["main", "dev"],
    );
    assert.deepEqual(question?.respond({ interaction_1: "dev" }), {
      outcome: { outcome: "selected", optionId: "dev" },
    });
    assert.isUndefined(question?.respond({ interaction_1: "nope" }));
    assert.isUndefined(
      flavor.extractPermissionQuestion?.(
        permissionRequest("tool_1", [{ optionId: "allow", name: "Allow", kind: "allow_once" }]),
      ),
    );
  });

  it("keeps the question card to the agent's own options so a typed answer cannot be sent", () => {
    const question = flavor.extractPermissionQuestion?.(
      permissionRequest("interaction_2", [
        { optionId: "opt-main", name: "main", kind: "allow_once" },
        { optionId: "opt-dev", name: "dev", kind: "allow_once" },
      ]),
    );
    assert.strictEqual(question?.question.allowCustomAnswer, false);
    assert.deepEqual(
      question?.question.options.map((option) => option.value),
      ["opt-main", "opt-dev"],
    );
    assert.deepEqual(question?.respond({ interaction_2: "opt-dev" }), {
      outcome: { outcome: "selected", optionId: "opt-dev" },
    });
  });
});

const layerSession = Layer.mergeAll(
  NodeServices.layer,
  NodeCrypto.layer,
  IdAllocator.layer,
  McpProviderSessions.layer,
  TestProviderHost.layer().pipe(
    Layer.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)),
  ),
);

describe("AntigravityAdapterV2 compaction", () => {
  it.live.each([false, true])(
    "negotiates native goals (%s) without enabling manual compaction",
    (nativeGoals) =>
      Effect.gen(function* () {
        const childProcessSpawner = yield* ChildProcessSpawner.ChildProcessSpawner;
        const path = yield* Path.Path;
        const crypto = yield* SecureRandom.SecureRandom;
        const mockAgentPath = yield* path.fromFileUrl(
          new URL("../../../scripts/acp-mock-agent.ts", import.meta.url),
        );
        const instanceId = ProviderInstanceId.make("antigravity-compaction-test");
        const goalSupport = yield* Ref.make(false);
        const startupMilestone = yield* Deferred.make<void>();
        const consumeStartupCommands = yield* Deferred.make<void>();
        const adapter = yield* makeAntigravityAdapterV2({
          instanceId,
          selfInvocation: yield* resolveSelfInvocation(),
          makeRuntime: (input) =>
            makeAntigravityAcpRuntime({
              ...input,
              childProcessSpawner,
              spawn: {
                command: process.execPath,
                args: [mockAgentPath],
                cwd: input.cwd,
                env: { NABLAENGINE_ACP_ANTIGRAVITY: "1" },
              },
            }).pipe(
              Effect.provideService(SecureRandom.SecureRandom, crypto),
              Effect.map((runtime) => ({
                ...runtime,
                drainEvents: Deferred.succeed(startupMilestone, undefined).pipe(
                  Effect.andThen(runtime.drainEvents),
                ),
              })),
            ),
          withProcess: (_stop, task) => task,
          defaultModel: Effect.undefined,
          supportsNativeGoals: Ref.get(goalSupport).pipe(
            Effect.tap(() => Deferred.succeed(startupMilestone, undefined)),
          ),
          onSessionEvent: (event) =>
            event._tag === "AvailableCommandsUpdated"
              ? Deferred.await(consumeStartupCommands).pipe(
                  Effect.andThen(Ref.set(goalSupport, nativeGoals)),
                )
              : Effect.void,
        });
        const opening = yield* adapter
          .openSession({
            threadId: ThreadId.make("thread-antigravity-compaction"),
            providerSessionId: ProviderSessionId.make("provider-session-antigravity-compaction"),
            modelSelection: { instanceId, model: "gemini-test-low" },
            runtimePolicy: ProviderAdapter.ProviderAdapterV2RuntimePolicy.make({
              runtimeMode: "full-access",
              interactionMode: "default",
              cwd: process.cwd(),
            }),
          })
          .pipe(Effect.forkScoped);
        yield* Deferred.await(startupMilestone);
        yield* Deferred.succeed(consumeStartupCommands, undefined);
        const session = yield* Fiber.join(opening);
        assert.isUndefined(session.compactThread);
        assert.equal(session.providerSession.capabilities.turns.supportsNativeGoals, nativeGoals);
        assert.equal((yield* adapter.getCapabilities()).turns.supportsNativeGoals, nativeGoals);
      }).pipe(Effect.provide(layerSession)),
  );
});

describe("AntigravityAdapterV2 session open", () => {
  it.effect.each([
    {
      name: "browser sign-in",
      cause: new EffectAcpErrors.AcpTransportError({
        detail: ANTIGRAVITY_SIGN_IN_REQUIRED_MESSAGE,
        cause: undefined,
      }),
      requiresSignIn: true,
    },
    {
      name: "ACP authentication required",
      cause: EffectAcpErrors.AcpRequestError.authRequired(),
      requiresSignIn: true,
    },
    {
      name: "transport failure",
      cause: new EffectAcpErrors.AcpTransportError({
        detail: "Connection closed",
        cause: undefined,
      }),
      requiresSignIn: undefined,
    },
  ] as const)("classifies $name during session open", ({ cause, requiresSignIn }) =>
    Effect.gen(function* () {
      const instanceId = ProviderInstanceId.make("antigravity-sign-in-test");
      const adapter = yield* makeAntigravityAdapterV2({
        instanceId,
        selfInvocation: yield* resolveSelfInvocation(),
        makeRuntime: () => Effect.fail(cause),
        withProcess: (_stop, task) => task,
        defaultModel: Effect.undefined,
      });
      const threadId = ThreadId.make("thread-antigravity-sign-in");
      const error = yield* adapter
        .openSession({
          threadId,
          providerSessionId: ProviderSessionId.make("provider-session-antigravity-sign-in"),
          modelSelection: { instanceId, model: "gemini-test-low" },
          runtimePolicy: ProviderAdapter.ProviderAdapterV2RuntimePolicy.make({
            runtimeMode: "full-access",
            interactionMode: "default",
            cwd: process.cwd(),
          }),
        })
        .pipe(Effect.flip);

      assert.equal(error._tag, "ProviderAdapterOpenSessionError");
      assert.equal(
        error._tag === "ProviderAdapterOpenSessionError" && error.requiresSignIn,
        requiresSignIn,
      );
    }).pipe(Effect.provide(layerSession)),
  );
});

describe("AntigravityAdapterV2 client file system", () => {
  it.effect("serves confined reads and leaves edits to the agent's diff tools", () =>
    Effect.gen(function* () {
      const childProcessSpawner = yield* ChildProcessSpawner.ChildProcessSpawner;
      const fileSystem = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const host = yield* ProviderHost.ProviderHost;
      const mockAgentPath = yield* path.fromFileUrl(
        new URL("../../../scripts/acp-mock-agent.ts", import.meta.url),
      );
      type RuntimeService = AcpSessionRuntime.AcpSessionRuntime["Service"];
      // effect-acp keeps the last handler registered per method; so does this.
      let readTextFile: Parameters<RuntimeService["handleReadTextFile"]>[0] | undefined;
      let writeTextFile: Parameters<RuntimeService["handleWriteTextFile"]>[0] | undefined;
      const logs = yield* fileSystem.makeTempDirectoryScoped({
        prefix: "nabla-engine-antigravity-log-",
      });
      const requestLog = path.join(logs, "requests.ndjson");
      const crypto = yield* SecureRandom.SecureRandom;
      const instanceId = ProviderInstanceId.make("antigravity-containment-test");
      const adapter = yield* makeAntigravityAdapterV2({
        instanceId,
        selfInvocation: yield* resolveSelfInvocation(),
        makeRuntime: (input) =>
          makeAntigravityAcpRuntime({
            ...input,
            childProcessSpawner,
            spawn: {
              command: process.execPath,
              args: [mockAgentPath],
              cwd: input.cwd,
              env: {
                NABLAENGINE_ACP_ANTIGRAVITY: "1",
                NABLAENGINE_ACP_REQUEST_LOG_PATH: requestLog,
              },
            },
          }).pipe(
            Effect.provideService(SecureRandom.SecureRandom, crypto),
            Effect.map((runtime): RuntimeService => ({
              ...runtime,
              handleReadTextFile: (handler) =>
                Effect.sync(() => {
                  readTextFile = handler;
                }).pipe(Effect.andThen(runtime.handleReadTextFile(handler))),
              handleWriteTextFile: (handler) =>
                Effect.sync(() => {
                  writeTextFile = handler;
                }).pipe(Effect.andThen(runtime.handleWriteTextFile(handler))),
            })),
          ),
        withProcess: (_stop, task) => task,
        defaultModel: Effect.undefined,
      });
      const workspace = yield* fileSystem.makeTempDirectoryScoped({
        prefix: "nabla-engine-antigravity-workspace-",
      });
      const outside = yield* fileSystem.makeTempDirectoryScoped({
        prefix: "nabla-engine-antigravity-outside-",
      });
      const outsideFile = path.join(outside, "secret.txt");
      yield* fileSystem.writeFileString(outsideFile, "secret");
      const attachment = path.join(host.paths.attachmentsDir, "pasted.txt");
      yield* fileSystem.writeFileString(attachment, "pasted");

      const threadId = ThreadId.make("thread-antigravity-containment");
      const runtimePolicy = ProviderAdapter.ProviderAdapterV2RuntimePolicy.make({
        runtimeMode: "full-access",
        interactionMode: "default",
        cwd: workspace,
      });
      const modelSelection = { instanceId, model: "gemini-test-low" } as const;
      const session = yield* adapter.openSession({
        threadId,
        providerSessionId: ProviderSessionId.make("provider-session-antigravity-containment"),
        modelSelection,
        runtimePolicy,
      });
      yield* session.ensureThread({ threadId, modelSelection, runtimePolicy });
      const initialize = (yield* fileSystem.readFileString(requestLog))
        .trim()
        .split("\n")
        .map(
          (line) =>
            JSON.parse(line) as {
              method?: string;
              params?: { clientCapabilities?: { fs?: unknown }; clientInfo?: { name?: string } };
            },
        )
        .find((request) => request.method === "initialize");
      assert.deepEqual(initialize?.params?.clientCapabilities?.fs, {
        readTextFile: true,
        writeTextFile: false,
      });
      assert.equal(initialize?.params?.clientInfo?.name, "zed");
      assert.isUndefined(writeTextFile);
      if (readTextFile === undefined) {
        return yield* Effect.die("Antigravity sessions must serve client file reads");
      }
      const context = (method: string) => ({ requestId: `test-${method}`, method });

      const insidePath = path.join(workspace, "src", "inside.ts");
      yield* fileSystem.makeDirectory(path.dirname(insidePath), { recursive: true });
      yield* fileSystem.writeFileString(insidePath, "inside");
      const pasted = yield* readTextFile(
        { sessionId: "mock-session-1", path: attachment },
        context("fs/read_text_file"),
      );
      assert.equal(pasted.content, "pasted");
      yield* fileSystem.writeFileString(insidePath, "\uFEFFfirst\né中🙂\nlast");
      const sliced = yield* readTextFile(
        { sessionId: "mock-session-1", path: insidePath, line: 2, limit: 1 },
        context("fs/read_text_file"),
      );
      assert.equal(sliced.content, "é中🙂");
      yield* fileSystem.writeFileString(insidePath, "inside");
      for (const [name, bytes] of [
        ["image.png", new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])],
        ["data.bin", new Uint8Array([0x61, 0, 0x62])],
      ] as const) {
        const binaryPath = path.join(workspace, name);
        yield* fileSystem.writeFile(binaryPath, bytes);
        const binaryRead = yield* readTextFile(
          { sessionId: "mock-session-1", path: binaryPath },
          context("fs/read_text_file"),
        ).pipe(Effect.flip);
        assert.propertyVal(binaryRead, "code", -32602, `${name} is refused as binary`);
      }

      const outsideRead = yield* readTextFile(
        { sessionId: "mock-session-1", path: outsideFile },
        context("fs/read_text_file"),
      ).pipe(Effect.exit);
      assert.isTrue(Exit.isFailure(outsideRead));
      const linkFile = (target: string, name: string) => {
        const link = path.join(workspace, name);
        return symlinksSupported
          ? fileSystem.symlink(target, link).pipe(Effect.as(link))
          : Effect.promise(() => NodeFSP.symlink(path.dirname(target), link, "junction")).pipe(
              Effect.as(path.join(link, path.basename(target))),
            );
      };
      const linkPath = yield* linkFile(outsideFile, "linked-secret.txt");
      const linkedRead = yield* readTextFile(
        { sessionId: "mock-session-1", path: linkPath },
        context("fs/read_text_file"),
      ).pipe(Effect.exit);
      assert.isTrue(Exit.isFailure(linkedRead), "a read through an escaping symlink is denied");
      const insideLink = yield* linkFile(insidePath, "inside-link.ts");
      const viaInsideLink = yield* readTextFile(
        { sessionId: "mock-session-1", path: insideLink },
        context("fs/read_text_file"),
      );
      assert.equal(viaInsideLink.content, "inside");
    }).pipe(Effect.provide(layerSession)),
  );
});

describe("AntigravityAdapterV2 workspace changes", () => {
  it.effect("confines file requests to the workspace of the turn in progress", () =>
    Effect.gen(function* () {
      const childProcessSpawner = yield* ChildProcessSpawner.ChildProcessSpawner;
      const fileSystem = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const crypto = yield* SecureRandom.SecureRandom;
      const mockAgentPath = yield* path.fromFileUrl(
        new URL("../../../scripts/acp-mock-agent.ts", import.meta.url),
      );
      type RuntimeService = AcpSessionRuntime.AcpSessionRuntime["Service"];
      const promptReceived = yield* Deferred.make<Parameters<RuntimeService["prompt"]>[0]>();
      const host = yield* ProviderHost.ProviderHost;
      const document = ChatFileAttachment.make({
        type: "file",
        id: "native-pdf",
        name: "diagram.pdf",
        mimeType: "application/pdf",
        sizeBytes: 9,
      });
      const documentPath = host.resolveAttachmentPath(document)!;
      yield* fileSystem.writeFileString(documentPath, "%PDF-1.7");
      let readTextFile: Parameters<RuntimeService["handleReadTextFile"]>[0] | undefined;
      const instanceId = ProviderInstanceId.make("antigravity-workspace-change-test");
      const adapter = yield* makeAntigravityAdapterV2({
        instanceId,
        selfInvocation: yield* resolveSelfInvocation(),
        makeRuntime: (input) =>
          makeAntigravityAcpRuntime({
            ...input,
            childProcessSpawner,
            spawn: {
              command: process.execPath,
              args: [mockAgentPath],
              cwd: input.cwd,
              env: { NABLAENGINE_ACP_ANTIGRAVITY: "1", NABLAENGINE_ACP_HANG_PROMPT_FOREVER: "1" },
            },
          }).pipe(
            Effect.provideService(SecureRandom.SecureRandom, crypto),
            Effect.map((runtime): RuntimeService => ({
              ...runtime,
              prompt: (request) =>
                Deferred.succeed(promptReceived, request).pipe(
                  Effect.andThen(runtime.prompt(request)),
                ),
              start: () =>
                runtime.start().pipe(
                  Effect.map((started) => ({
                    ...started,
                    initializeResult: {
                      ...started.initializeResult,
                      agentCapabilities: {
                        ...started.initializeResult.agentCapabilities,
                        promptCapabilities: { image: true, audio: true, embeddedContext: true },
                      },
                    },
                  })),
                ),
              handleReadTextFile: (handler) =>
                Effect.sync(() => {
                  readTextFile = handler;
                }).pipe(Effect.andThen(runtime.handleReadTextFile(handler))),
            })),
          ),
        withProcess: (_stop, task) => task,
        defaultModel: Effect.undefined,
      });
      const workspaceA = yield* fileSystem.makeTempDirectoryScoped({
        prefix: "nabla-engine-ag-a-",
      });
      const workspaceB = yield* fileSystem.makeTempDirectoryScoped({
        prefix: "nabla-engine-ag-b-",
      });
      yield* fileSystem.writeFileString(path.join(workspaceA, "a.txt"), "from a");
      yield* fileSystem.writeFileString(path.join(workspaceB, "b.txt"), "from b");
      const policyFor = (cwd: string) =>
        ProviderAdapter.ProviderAdapterV2RuntimePolicy.make({
          runtimeMode: "full-access",
          interactionMode: "default",
          cwd,
        });
      const threadId = ThreadId.make("thread-antigravity-workspace-change");
      const modelSelection = { instanceId, model: "gemini-test-low" } as const;
      const session = yield* adapter.openSession({
        threadId,
        providerSessionId: ProviderSessionId.make("provider-session-antigravity-workspace-change"),
        modelSelection,
        runtimePolicy: policyFor(workspaceA),
      });
      const providerThread = yield* session.ensureThread({
        threadId,
        modelSelection,
        runtimePolicy: policyFor(workspaceA),
      });
      const now = yield* DateTime.now;
      yield* session
        .startTurn({
          appThread: {
            createdBy: "user",
            creationSource: "web",
            id: threadId,
            projectId: ProjectId.make("project-antigravity-workspace-change"),
            title: "Antigravity workspace change",
            providerInstanceId: instanceId,
            modelSelection,
            runtimeMode: "full-access",
            interactionMode: "default",
            branch: null,
            worktreePath: workspaceB,
            activeProviderThreadId: providerThread.id,
            lineage: { parentThreadId: null, relationshipToParent: null, rootThreadId: threadId },
            forkedFrom: null,
            createdAt: now,
            updatedAt: now,
            archivedAt: null,
            settledOverride: null,
            settledAt: null,
            lastVisitedAt: null,
            deletedAt: null,
          },
          threadId,
          runId: RunId.make("run-antigravity-workspace-change"),
          runOrdinal: 1,
          providerTurnOrdinal: 1,
          attemptId: RunAttemptId.make("attempt-antigravity-workspace-change"),
          rootNodeId: NodeId.make("node-antigravity-workspace-change"),
          providerThread,
          message: {
            createdBy: "user",
            creationSource: "web",
            messageId: MessageId.make("message-antigravity-workspace-change"),
            text: "read b.txt",
            attachments: [document],
          },
          modelSelection,
          runtimePolicy: policyFor(workspaceB),
        })
        .pipe(Effect.forkScoped);
      yield* session.events.pipe(
        Stream.filter((event) => event.type === "provider_turn.updated"),
        Stream.runHead,
      );
      const sent = yield* Deferred.await(promptReceived);
      assert.deepEqual(
        sent.prompt.filter((block) => block.type === "resource_link"),
        [
          {
            type: "resource_link",
            uri: (yield* path.toFileUrl(documentPath)).href,
            name: "diagram.pdf",
            mimeType: "application/pdf",
            size: 8,
          },
        ],
      );
      assert.include(JSON.stringify(sent.prompt), JSON.stringify(documentPath).slice(1, -1));
      if (readTextFile === undefined) {
        return yield* Effect.die("Antigravity sessions must serve client file requests");
      }
      const context = { requestId: "test-read", method: "fs/read_text_file" };
      const fromB = yield* readTextFile(
        { sessionId: "mock-session-1", path: path.join(workspaceB, "b.txt") },
        context,
      );
      assert.equal(fromB.content, "from b");
      const fromA = yield* readTextFile(
        { sessionId: "mock-session-1", path: path.join(workspaceA, "a.txt") },
        context,
      ).pipe(Effect.exit);
      assert.isTrue(Exit.isFailure(fromA), "the previous workspace is no longer readable");
    }).pipe(Effect.provide(layerSession)),
  );
});

describe("AntigravityAdapterV2 html_render pages", () => {
  it.effect("shows the page html_render published when the agent reports only a summary", () =>
    Effect.gen(function* () {
      const childProcessSpawner = yield* ChildProcessSpawner.ChildProcessSpawner;
      const path = yield* Path.Path;
      const crypto = yield* SecureRandom.SecureRandom;
      const mcpSessions = yield* McpProviderSessions.McpProviderSessions;
      const mockAgentPath = yield* path.fromFileUrl(
        new URL("../../../scripts/acp-mock-agent.ts", import.meta.url),
      );
      type RuntimeService = AcpSessionRuntime.AcpSessionRuntime["Service"];
      let sessionUpdate: Parameters<RuntimeService["handleSessionUpdate"]>[0] | undefined;
      const instanceId = ProviderInstanceId.make("antigravity-html-render-test");
      const threadId = ThreadId.make("thread-antigravity-html-render");
      const page = (name: string) => ({
        attachmentId: `${threadId}-${name}-html`,
        title: "Revenue",
        height: 240,
      });
      // Long enough that Antigravity bounds the html the adapter sees.
      const rows = Array.from({ length: 500 }, (_, row) => `<tr><td>Row ${row}</td></tr>`);
      const report = { html: `<table>${rows.join("")}</table>`, title: "Revenue", height: 240 };
      const failed = { ...report, html: "<p>Revenue</p>" };
      const errored = { ...report, html: "<p>Revenue error</p>" };
      const adapter = yield* makeAntigravityAdapterV2({
        instanceId,
        selfInvocation: yield* resolveSelfInvocation(),
        makeRuntime: (input) =>
          makeAntigravityAcpRuntime({
            ...input,
            childProcessSpawner,
            spawn: {
              command: process.execPath,
              args: [mockAgentPath],
              cwd: input.cwd,
              env: { NABLAENGINE_ACP_ANTIGRAVITY: "1" },
            },
          }).pipe(
            Effect.provideService(SecureRandom.SecureRandom, crypto),
            Effect.map((runtime): RuntimeService => ({
              ...runtime,
              handleSessionUpdate: (handler) =>
                Effect.sync(() => {
                  sessionUpdate = handler;
                }).pipe(Effect.andThen(runtime.handleSessionUpdate(handler))),
              // agy_acp_server 1.3/1.4 without a permission prompt: the call is
              // titled "Running <tool>" and completes with the step's summary
              // in place of the MCP result.
              prompt: () =>
                Effect.gen(function* () {
                  const send = (update: EffectAcpSchema.SessionUpdate) =>
                    sessionUpdate === undefined
                      ? Effect.die("the adapter must handle session updates")
                      : sessionUpdate(
                          normalizeAntigravitySessionUpdate({
                            sessionId: "mock-session-1",
                            update,
                          }),
                        );
                  const calls = [
                    ["published", report],
                    ["unpublished", { ...report, html: "<p>Costs</p>" }],
                    ["failed", failed],
                    ["error", errored],
                  ] as const;
                  for (const [toolCallId, rawInput] of calls) {
                    yield* send({
                      sessionUpdate: "tool_call",
                      toolCallId,
                      title: "Running html_render",
                      kind: "other",
                      status: "in_progress",
                      rawInput,
                    });
                  }
                  yield* mcpSessions.recordHtmlRender(threadId, report, page("report"));
                  yield* mcpSessions.recordHtmlRender(threadId, failed, page("failed"));
                  yield* mcpSessions.recordHtmlRender(threadId, errored, page("error"));
                  for (const [toolCallId, status] of [
                    ["unpublished", "completed"],
                    ["failed", "failed"],
                    ["published", "completed"],
                    ["published", "completed"],
                  ] as const) {
                    yield* send({
                      sessionUpdate: "tool_call_update",
                      toolCallId,
                      status,
                      rawOutput: `Summary of ${toolCallId}`,
                    });
                  }
                  yield* send({
                    sessionUpdate: "tool_call_update",
                    toolCallId: "error",
                    status: "completed",
                    rawOutput: { result: { isError: true, content: [] } },
                  });
                  for (const [name, rawInput] of [
                    ["failed", failed],
                    ["error", errored],
                  ] as const) {
                    const toolCallId = `${name}-retry`;
                    yield* send({
                      sessionUpdate: "tool_call",
                      toolCallId,
                      title: "Running html_render",
                      kind: "other",
                      status: "in_progress",
                      rawInput,
                    });
                    yield* mcpSessions.recordHtmlRender(threadId, rawInput, page(toolCallId));
                    yield* send({
                      sessionUpdate: "tool_call_update",
                      toolCallId: name,
                      status: name === "failed" ? "failed" : "completed",
                      rawOutput:
                        name === "failed"
                          ? "Summary of failed"
                          : { result: { isError: true, content: [] } },
                    });
                    yield* send({
                      sessionUpdate: "tool_call_update",
                      toolCallId,
                      status: "completed",
                      rawOutput: `Summary of ${toolCallId}`,
                    });
                  }
                  yield* mcpSessions.recordHtmlRender(threadId, report, page("replacement"));
                  yield* send({
                    sessionUpdate: "tool_call_update",
                    toolCallId: "published",
                    status: "completed",
                    rawOutput: { htmlRender: page("replacement") },
                  });
                  yield* send({
                    sessionUpdate: "tool_call_update",
                    toolCallId: "published",
                    status: "completed",
                    rawOutput: "Summary of published",
                  });
                  return { stopReason: "end_turn" as const };
                }),
            })),
          ),
        withProcess: (_stop, task) => task,
        defaultModel: Effect.undefined,
      });
      const runtimePolicy = ProviderAdapter.ProviderAdapterV2RuntimePolicy.make({
        runtimeMode: "full-access",
        interactionMode: "default",
        cwd: process.cwd(),
      });
      const modelSelection = { instanceId, model: "gemini-test-low" } as const;
      const session = yield* adapter.openSession({
        threadId,
        providerSessionId: ProviderSessionId.make("provider-session-antigravity-html-render"),
        modelSelection,
        runtimePolicy,
      });
      const providerThread = yield* session.ensureThread({
        threadId,
        modelSelection,
        runtimePolicy,
      });
      const now = yield* DateTime.now;
      yield* session.startTurn({
        appThread: {
          createdBy: "user",
          creationSource: "web",
          id: threadId,
          projectId: ProjectId.make("project-antigravity-html-render"),
          title: "Antigravity html_render",
          providerInstanceId: instanceId,
          modelSelection,
          runtimeMode: "full-access",
          interactionMode: "default",
          branch: null,
          worktreePath: process.cwd(),
          activeProviderThreadId: providerThread.id,
          lineage: { parentThreadId: null, relationshipToParent: null, rootThreadId: threadId },
          forkedFrom: null,
          createdAt: now,
          updatedAt: now,
          archivedAt: null,
          settledOverride: null,
          settledAt: null,
          lastVisitedAt: null,
          deletedAt: null,
        },
        threadId,
        runId: RunId.make("run-antigravity-html-render"),
        runOrdinal: 1,
        providerTurnOrdinal: 1,
        attemptId: RunAttemptId.make("attempt-antigravity-html-render"),
        rootNodeId: NodeId.make("node-antigravity-html-render"),
        providerThread,
        message: {
          createdBy: "user",
          creationSource: "web",
          messageId: MessageId.make("message-antigravity-html-render"),
          text: "chart the revenue",
          attachments: [],
        },
        modelSelection,
        runtimePolicy,
      });
      const events = Array.from(
        yield* session.events.pipe(
          Stream.takeUntil((event) => event.type === "turn.terminal"),
          Stream.runCollect,
        ),
      );
      const tool = (nativeId: string) => {
        const event = events.findLast(
          (event) =>
            event.type === "turn_item.updated" &&
            event.turnItem.nativeItemRef?.nativeId === nativeId,
        );
        if (event?.type !== "turn_item.updated" || event.turnItem.type !== "dynamic_tool") {
          return undefined;
        }
        const item = event.turnItem;
        return {
          status: item.status,
          toolName: item.toolName,
          page: htmlRenderFromToolItem(item),
          output: item.output,
        };
      };

      assert.deepEqual(tool("published"), {
        status: "completed",
        toolName: "nabla-engine.html_render",
        page: page("replacement"),
        output: { htmlRender: page("replacement") },
      });
      assert.deepEqual(tool("unpublished"), {
        status: "completed",
        toolName: "nabla-engine.html_render",
        page: undefined,
        output: "Summary of unpublished",
      });
      assert.deepEqual(tool("failed"), {
        status: "failed",
        toolName: "nabla-engine.html_render",
        page: undefined,
        output: "Summary of failed",
      });
      assert.deepEqual(tool("error"), {
        status: "completed",
        toolName: "nabla-engine.html_render",
        page: undefined,
        output: [],
      });
      assert.deepEqual(
        events.flatMap((event) =>
          event.type === "turn_item.updated" &&
          event.turnItem.type === "dynamic_tool" &&
          event.turnItem.nativeItemRef?.nativeId === "published" &&
          event.turnItem.status === "completed"
            ? [htmlRenderFromToolItem(event.turnItem)]
            : [],
        ),
        [page("report"), page("report"), page("replacement"), page("replacement")],
      );
      for (const name of ["failed-retry", "error-retry"]) {
        assert.deepEqual(tool(name), {
          status: "completed",
          toolName: "nabla-engine.html_render",
          page: page(name),
          output: { htmlRender: page(name) },
        });
      }
      assert.strictEqual(yield* mcpSessions.takeHtmlRender(threadId, report), undefined);
      assert.strictEqual(yield* mcpSessions.takeHtmlRender(threadId, failed), undefined);
      assert.strictEqual(yield* mcpSessions.takeHtmlRender(threadId, errored), undefined);
    }).pipe(Effect.provide(layerSession)),
  );
});

describe("AntigravityAdapterV2 subagent reads", () => {
  it.effect("completes a read Nabla served when the agent later fails it with a step error", () =>
    Effect.gen(function* () {
      const childProcessSpawner = yield* ChildProcessSpawner.ChildProcessSpawner;
      const fileSystem = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const crypto = yield* SecureRandom.SecureRandom;
      const mockAgentPath = yield* path.fromFileUrl(
        new URL("../../../scripts/acp-mock-agent.ts", import.meta.url),
      );
      const workspace = yield* fileSystem.makeTempDirectoryScoped({
        prefix: "nabla-engine-antigravity-reads-",
      });
      const outside = yield* fileSystem.makeTempDirectoryScoped({
        prefix: "nabla-engine-antigravity-reads-outside-",
      });
      const served = path.join(workspace, "served.ts");
      yield* fileSystem.writeFileString(served, "export {};");
      const denied = path.join(outside, "secret.txt");
      yield* fileSystem.writeFileString(denied, "secret");
      const unseen = path.join(workspace, "unseen.ts");
      const retried = path.join(workspace, "retried.ts");
      const stepError = 'Model produced invalid output. ("model output error")';
      type RuntimeService = AcpSessionRuntime.AcpSessionRuntime["Service"];
      let sessionUpdate: Parameters<RuntimeService["handleSessionUpdate"]>[0] | undefined;
      let readTextFile: Parameters<RuntimeService["handleReadTextFile"]>[0] | undefined;
      const instanceId = ProviderInstanceId.make("antigravity-subagent-reads-test");
      const threadId = ThreadId.make("thread-antigravity-subagent-reads");
      const adapter = yield* makeAntigravityAdapterV2({
        instanceId,
        selfInvocation: yield* resolveSelfInvocation(),
        makeRuntime: (input) =>
          makeAntigravityAcpRuntime({
            ...input,
            childProcessSpawner,
            spawn: {
              command: process.execPath,
              args: [mockAgentPath],
              cwd: input.cwd,
              env: { NABLAENGINE_ACP_ANTIGRAVITY: "1" },
            },
          }).pipe(
            Effect.provideService(SecureRandom.SecureRandom, crypto),
            Effect.map((runtime): RuntimeService => ({
              ...runtime,
              handleSessionUpdate: (handler) =>
                Effect.sync(() => {
                  sessionUpdate = handler;
                }).pipe(Effect.andThen(runtime.handleSessionUpdate(handler))),
              handleReadTextFile: (handler) =>
                Effect.sync(() => {
                  readTextFile = handler;
                }).pipe(Effect.andThen(runtime.handleReadTextFile(handler))),
              // agy_acp_server announces a subagent's client_view_file on the parent session,
              // never completes it, then fails every open call with the next step error.
              prompt: () =>
                Effect.gen(function* () {
                  if (sessionUpdate === undefined || readTextFile === undefined) {
                    return yield* Effect.die("the adapter must handle updates and reads");
                  }
                  const send = sessionUpdate;
                  const handleRead = readTextFile;
                  const update = (update: EffectAcpSchema.SessionUpdate) =>
                    send(
                      normalizeAntigravitySessionUpdate({ sessionId: "mock-session-1", update }),
                    );
                  // The agent's own view_file never reaches Nabla, so it must not take a served read.
                  const reads = [
                    ["call_native", served, "Running view_file"],
                    ["call_served", served, "Running client_view_file"],
                    ["call_missing", retried, "Running client_view_file"],
                    ["call_retried", retried, "Running client_view_file"],
                    ["call_denied", denied, "Running client_view_file"],
                    ["call_unseen", unseen, "Running client_view_file"],
                  ] as const;
                  for (const [toolCallId, target, title] of reads) {
                    yield* update({
                      sessionUpdate: "tool_call",
                      toolCallId,
                      title,
                      kind: "read",
                      status: "in_progress",
                      rawInput: { absolute_path: target },
                      locations: [{ path: target }],
                    });
                  }
                  const serve = (target: string) =>
                    handleRead(
                      { sessionId: "subagent-conversation", path: target },
                      { requestId: `read-${target}`, method: "fs/read_text_file" },
                    ).pipe(Effect.exit);
                  yield* serve(served);
                  yield* serve(retried);
                  yield* fileSystem.writeFileString(retried, "export {};").pipe(Effect.orDie);
                  yield* serve(retried);
                  yield* serve(denied);
                  for (const [toolCallId] of reads) {
                    yield* update({
                      sessionUpdate: "tool_call_update",
                      toolCallId,
                      status: "failed",
                      rawOutput: stepError,
                    });
                  }
                  return { stopReason: "end_turn" as const };
                }),
            })),
          ),
        withProcess: (_stop, task) => task,
        defaultModel: Effect.undefined,
      });
      const runtimePolicy = ProviderAdapter.ProviderAdapterV2RuntimePolicy.make({
        runtimeMode: "full-access",
        interactionMode: "default",
        cwd: workspace,
      });
      const modelSelection = { instanceId, model: "gemini-test-low" } as const;
      const session = yield* adapter.openSession({
        threadId,
        providerSessionId: ProviderSessionId.make("provider-session-antigravity-subagent-reads"),
        modelSelection,
        runtimePolicy,
      });
      const providerThread = yield* session.ensureThread({
        threadId,
        modelSelection,
        runtimePolicy,
      });
      const now = yield* DateTime.now;
      yield* session.startTurn({
        appThread: {
          createdBy: "user",
          creationSource: "web",
          id: threadId,
          projectId: ProjectId.make("project-antigravity-subagent-reads"),
          title: "Antigravity subagent reads",
          providerInstanceId: instanceId,
          modelSelection,
          runtimeMode: "full-access",
          interactionMode: "default",
          branch: null,
          worktreePath: workspace,
          activeProviderThreadId: providerThread.id,
          lineage: { parentThreadId: null, relationshipToParent: null, rootThreadId: threadId },
          forkedFrom: null,
          createdAt: now,
          updatedAt: now,
          archivedAt: null,
          settledOverride: null,
          settledAt: null,
          lastVisitedAt: null,
          deletedAt: null,
        },
        threadId,
        runId: RunId.make("run-antigravity-subagent-reads"),
        runOrdinal: 1,
        providerTurnOrdinal: 1,
        attemptId: RunAttemptId.make("attempt-antigravity-subagent-reads"),
        rootNodeId: NodeId.make("node-antigravity-subagent-reads"),
        providerThread,
        message: {
          createdBy: "user",
          creationSource: "web",
          messageId: MessageId.make("message-antigravity-subagent-reads"),
          text: "review the codebase",
          attachments: [],
        },
        modelSelection,
        runtimePolicy,
      });
      const events = Array.from(
        yield* session.events.pipe(
          Stream.takeUntil((event) => event.type === "turn.terminal"),
          Stream.runCollect,
        ),
      );
      const read = (nativeId: string) => {
        const event = events.findLast(
          (event) =>
            event.type === "turn_item.updated" &&
            event.turnItem.nativeItemRef?.nativeId === nativeId,
        );
        return event?.type === "turn_item.updated" && event.turnItem.type === "dynamic_tool"
          ? { status: event.turnItem.status, output: event.turnItem.output }
          : undefined;
      };

      const firstEvent = (nativeId: string, status: string) =>
        events.findIndex(
          (event) =>
            event.type === "turn_item.updated" &&
            event.turnItem.nativeItemRef?.nativeId === nativeId &&
            event.turnItem.status === status,
        );
      // Nabla completes a served read itself instead of leaving it running until the flush.
      assert.isAbove(firstEvent("call_served", "completed"), -1);
      assert.isBelow(firstEvent("call_served", "completed"), firstEvent("call_native", "failed"));
      const failed = { status: "failed" as const, output: stepError };
      assert.deepEqual(read("call_served"), { status: "completed", output: undefined });
      assert.deepEqual(read("call_retried"), { status: "completed", output: undefined });
      assert.deepEqual(read("call_native"), failed);
      assert.deepEqual(read("call_missing"), failed);
      assert.deepEqual(read("call_denied"), failed);
      assert.deepEqual(read("call_unseen"), failed);
    }).pipe(Effect.provide(layerSession)),
  );
});

describe("AntigravityAdapterV2 picked session modes", () => {
  const modesSetFor = (pickedMode: string, ceiling?: RuntimeMode) =>
    Effect.gen(function* () {
      const childProcessSpawner = yield* ChildProcessSpawner.ChildProcessSpawner;
      const path = yield* Path.Path;
      const crypto = yield* SecureRandom.SecureRandom;
      const mockAgentPath = yield* path.fromFileUrl(
        new URL("../../../scripts/acp-mock-agent.ts", import.meta.url),
      );
      type RuntimeService = AcpSessionRuntime.AcpSessionRuntime["Service"];
      const modesSet: Array<string> = [];
      const instanceId = ProviderInstanceId.make("antigravity-ceiling-test");
      const adapter = yield* makeAntigravityAdapterV2({
        instanceId,
        selfInvocation: yield* resolveSelfInvocation(),
        makeRuntime: (input) =>
          makeAntigravityAcpRuntime({
            ...input,
            childProcessSpawner,
            spawn: {
              command: process.execPath,
              args: [mockAgentPath],
              cwd: input.cwd,
              env: { NABLAENGINE_ACP_ANTIGRAVITY: "1" },
            },
          }).pipe(
            Effect.provideService(SecureRandom.SecureRandom, crypto),
            Effect.map((runtime): RuntimeService => ({
              ...runtime,
              setMode: (modeId) =>
                Effect.sync(() => {
                  modesSet.push(modeId);
                }).pipe(Effect.andThen(runtime.setMode(modeId))),
            })),
          ),
        withProcess: (_stop, task) => task,
        defaultModel: Effect.undefined,
      });
      const threadId = ThreadId.make("thread-antigravity-ceiling");
      yield* adapter.openSession({
        threadId,
        providerSessionId: ProviderSessionId.make("provider-session-antigravity-ceiling"),
        modelSelection: {
          instanceId,
          model: "gemini-test-low",
          options: [{ id: "_nabla-engine/session-mode", value: pickedMode }],
        },
        runtimePolicy: ProviderAdapter.ProviderAdapterV2RuntimePolicy.make({
          runtimeMode: "approval-required",
          interactionMode: "default",
          cwd: process.cwd(),
          ...(ceiling === undefined ? {} : { maxRuntimeMode: ceiling }),
        }),
      });
      return modesSet;
    }).pipe(Effect.provide(layerSession), Effect.scoped);

  // No menu offers one, but the agent's own model can write it into its chat.
  it.effect("does not apply one in which it would stop asking", () =>
    Effect.gen(function* () {
      assert.deepEqual(yield* modesSetFor("yolo"), ["default"]);
      assert.deepEqual(yield* modesSetFor("auto_edit"), ["default"]);
      assert.deepEqual(yield* modesSetFor("auto_edit", "auto-accept-edits"), ["default"]);
    }),
  );
});

describe("AntigravityAdapterV2 approvals", () => {
  // The real clock: closing waits two seconds for the receipt of an answer no wire carried here.
  it.live("names what it asks for, answers for Nabla's own tools, and goes on after a no", () =>
    Effect.gen(function* () {
      const childProcessSpawner = yield* ChildProcessSpawner.ChildProcessSpawner;
      const path = yield* Path.Path;
      const crypto = yield* SecureRandom.SecureRandom;
      const mockAgentPath = yield* path.fromFileUrl(
        new URL("../../../scripts/acp-mock-agent.ts", import.meta.url),
      );
      type RuntimeService = AcpSessionRuntime.AcpSessionRuntime["Service"];
      const prompts: Array<Parameters<RuntimeService["prompt"]>[0]> = [];
      const prompted = yield* Deferred.make<void>();
      const declined = yield* Deferred.make<void>();
      const followed = yield* Deferred.make<void>();
      let requestPermission: Parameters<RuntimeService["handleRequestPermission"]>[0] | undefined;
      const instanceId = ProviderInstanceId.make("antigravity-approval-test");
      const fs = yield* FileSystem.FileSystem;
      const profileDirectory = yield* fs.realPath(yield* fs.makeTempDirectoryScoped());
      const folder = path.join(profileDirectory, "antigravity-acp", "mcp", "nabla-engine");
      yield* fs.makeDirectory(folder, { recursive: true });
      const file = path.join(folder, "nabla_memory_search.json");
      yield* fs.writeFileString(file, "");
      // agy reports /C:/Users\person/AppData/... in locations, but a native Path in rawInput.
      const location =
        path.sep === "\\"
          ? "/" + file.replaceAll("\\", "/").replace(/^([A-Za-z]:\/[^/]+)\//u, "$1\\")
          : file;
      const threadId = ThreadId.make("thread-antigravity-approval");
      const listed = new Set(["nabla_memory_search"]);
      let lastListing: ReadonlySet<string> | undefined;
      const mcpSessions = yield* McpProviderSessions.McpProviderSessions;
      const credential = {
        environmentId: EnvironmentId.make("environment-antigravity-approval"),
        threadId,
        providerSessionId: "mcp-session-antigravity-approval",
        providerInstanceId: instanceId,
        endpoint: "http://127.0.0.1/mcp",
        authorizationHeader: "",
        browserToolsAvailable: false,
        listedTools: () => lastListing,
      };
      yield* mcpSessions.set(credential);
      const adapter = yield* makeAntigravityAdapterV2({
        instanceId,
        profileDirectory,
        selfInvocation: yield* resolveSelfInvocation(),
        makeRuntime: (input) =>
          makeAntigravityAcpRuntime({
            ...input,
            childProcessSpawner,
            spawn: {
              command: process.execPath,
              args: [mockAgentPath],
              cwd: input.cwd,
              env: { NABLAENGINE_ACP_ANTIGRAVITY: "1", NABLAENGINE_ACP_HANG_PROMPT_FOREVER: "1" },
            },
          }).pipe(
            Effect.provideService(SecureRandom.SecureRandom, crypto),
            Effect.map((runtime): RuntimeService => ({
              ...runtime,
              handleRequestPermission: (handler) =>
                Effect.sync(() => {
                  requestPermission = handler;
                }).pipe(Effect.andThen(runtime.handleRequestPermission(handler))),
              // The thread can acquire another credential while the original agent starts.
              // Only the listing for the credential given to this process applies to its reads.
              start: () =>
                runtime.start().pipe(
                  Effect.tap(() =>
                    mcpSessions.set({
                      ...credential,
                      providerSessionId: "replacement-mcp-session",
                      listedTools: () => lastListing && new Set(["nabla_memory_write"]),
                    }),
                  ),
                ),
              // agy ends its turn as soon as a request is declined.
              prompt: (request) =>
                prompts.push(request) === 1
                  ? Deferred.succeed(prompted, undefined).pipe(
                      Effect.andThen(Deferred.await(declined)),
                      Effect.as({ stopReason: "end_turn" }),
                    )
                  : Deferred.succeed(followed, undefined).pipe(Effect.andThen(Effect.never)),
            })),
          ),
        withProcess: (_stop, task) => task,
        defaultModel: Effect.undefined,
      });
      const modelSelection = { instanceId, model: "gemini-test-low" } as const;
      const runtimePolicy = ProviderAdapter.ProviderAdapterV2RuntimePolicy.make({
        runtimeMode: "approval-required",
        interactionMode: "default",
        cwd: process.cwd(),
      });
      const session = yield* adapter.openSession({
        threadId,
        providerSessionId: ProviderSessionId.make("provider-session-antigravity-approval"),
        modelSelection,
        runtimePolicy,
      });
      const providerThread = yield* session.ensureThread({
        threadId,
        modelSelection,
        runtimePolicy,
      });
      const now = yield* DateTime.now;
      yield* session
        .startTurn({
          appThread: {
            createdBy: "user",
            creationSource: "web",
            id: threadId,
            projectId: ProjectId.make("project-antigravity-approval"),
            title: "Antigravity approval",
            providerInstanceId: instanceId,
            modelSelection,
            runtimeMode: "approval-required",
            interactionMode: "default",
            branch: null,
            worktreePath: null,
            activeProviderThreadId: providerThread.id,
            lineage: { parentThreadId: null, relationshipToParent: null, rootThreadId: threadId },
            forkedFrom: null,
            createdAt: now,
            updatedAt: now,
            archivedAt: null,
            settledOverride: null,
            settledAt: null,
            lastVisitedAt: null,
            deletedAt: null,
          },
          threadId,
          runId: RunId.make("run-antigravity-approval"),
          runOrdinal: 1,
          providerTurnOrdinal: 1,
          attemptId: RunAttemptId.make("attempt-antigravity-approval"),
          rootNodeId: NodeId.make("node-antigravity-approval"),
          providerThread,
          message: {
            createdBy: "user",
            creationSource: "web",
            messageId: MessageId.make("message-antigravity-approval"),
            text: "check the shop",
            attachments: [],
          },
          modelSelection,
          runtimePolicy,
        })
        .pipe(Effect.forkScoped);
      yield* Deferred.await(prompted);
      const ask = (
        toolCallId: string,
        toolCall: Omit<EffectAcpSchema.RequestPermissionRequest["toolCall"], "toolCallId">,
        sessionId = "mock-session-1",
      ) =>
        requestPermission === undefined
          ? Effect.die("the adapter must handle permission requests")
          : requestPermission(
              {
                sessionId,
                toolCall: { toolCallId, kind: "execute", status: "pending", ...toolCall },
                options: [
                  { optionId: "allow", name: "Allow", kind: "allow_once" },
                  { optionId: "deny", name: "Deny", kind: "reject_once" },
                ],
              },
              { requestId: `request-${toolCallId}`, method: "session/request_permission" },
            );

      assert.deepEqual(
        yield* ask("call-read", {
          name: "call_mcp_tool",
          title: "MCP Tool nabla_memory_core",
          rawInput: { ServerName: "nabla-engine", ToolName: "nabla_memory_core", Arguments: {} },
        }),
        { outcome: { outcome: "selected", optionId: "allow" } },
      );
      const instructions = path.join(folder, "instructions.md");
      yield* fs.writeFileString(instructions, "");
      const write = path.join(folder, "nabla_memory_write.json");
      yield* fs.writeFileString(write, "");
      const descriptionRequest = (file: string) => ({
        name: "read_file",
        kind: "read" as const,
        title: "Read " + file,
        locations: [{ path: file }],
        rawInput: { Path: file },
      });
      // A credential can list after activation. No prior list means even instructions must ask.
      yield* ask("call-before-list", descriptionRequest(instructions)).pipe(Effect.forkScoped);
      const nextCard = session.events.pipe(
        Stream.filterMap((event) =>
          event.type === "turn_item.updated" && event.turnItem.type === "approval_request"
            ? Result.succeed(event.turnItem)
            : Result.failVoid,
        ),
        Stream.take(1),
        Stream.runCollect,
        Effect.map((items) => Array.from(items)[0]!),
      );
      const beforeList = yield* nextCard;
      assert.equal(beforeList.requestKind, "file-read");
      assert.include(beforeList.prompt, "instructions.md");
      lastListing = listed;
      const instructionRead = yield* ask(
        "call-instructions",
        descriptionRequest(instructions),
      ).pipe(Effect.forkScoped);
      const nativeRead = yield* ask("call-description-native", {
        name: "read_file",
        kind: "read",
        title: "File " + path.relative(process.cwd(), file).replaceAll("\\", "/"),
        locations: [{ path: file }],
        rawInput: { Path: file },
      }).pipe(Effect.forkScoped);
      const description = yield* ask("call-description", {
        name: "read_file",
        kind: "read",
        title: "Read " + location,
        locations: [{ path: location }],
        rawInput: { Path: file },
      }).pipe(Effect.forkScoped);
      yield* ask("call-unlisted", descriptionRequest(write)).pipe(Effect.forkScoped);
      // The listing belongs to the session activated with the credential, not to its process.
      yield* ask("call-other-session", descriptionRequest(file), "mock-session-2").pipe(
        Effect.forkScoped,
      );
      const command = yield* ask("call-command", {
        name: "run_command",
        title: "git --version",
        rawInput: { CommandLine: "git --version", WaitMsBeforeAsync: 5000 },
      }).pipe(Effect.forkScoped);
      yield* ask("call-app", {
        name: "call_mcp_tool",
        title: "MCP Tool color_write",
        rawInput: { ServerName: "probe", ToolName: "color_write", Arguments: { color: "blue" } },
      }).pipe(Effect.forkScoped);
      const unlisted = yield* nextCard;
      assert.equal(unlisted.requestKind, "file-read");
      assert.include(unlisted.prompt, "nabla_memory_write.json");
      const otherSession = yield* nextCard;
      assert.equal(otherSession.requestKind, "file-read");
      assert.include(otherSession.prompt, "nabla_memory_search.json");
      const cards = [yield* nextCard, yield* nextCard];
      assert.deepEqual(
        Array.from(cards, ({ requestKind, appName, prompt }) => ({ requestKind, appName, prompt })),
        [
          { requestKind: "command", appName: undefined, prompt: "git --version" },
          { requestKind: "permission", appName: "Probe", prompt: 'color_write: {"color":"blue"}' },
        ],
      );

      for (const read of [nativeRead, description, instructionRead]) {
        assert.deepEqual(yield* Fiber.join(read), {
          outcome: { outcome: "selected", optionId: "allow" },
        });
      }
      const disposition = makeAntigravityAcpAdapterFlavor({
        ...flavorOptions,
        profileDirectory,
      }).permissionDisposition!;
      const descriptionRead = {
        sessionId: "mock-session-1",
        options: [],
        toolCall: {
          toolCallId: "call-description-policy",
          name: "read_file",
          kind: "read" as const,
          locations: [{ path: file }],
          rawInput: { Path: file },
        },
      };
      assert.equal(disposition(runtimePolicy, descriptionRead, listed), "allow");
      assert.isUndefined(
        disposition(
          { ...runtimePolicy, sandboxPolicy: { type: "unknown" } },
          descriptionRead,
          listed,
        ),
      );
      yield* session
        .respondToRuntimeRequest({
          requestId: Array.from(cards)[0]!.requestId,
          decision: "decline",
        })
        .pipe(Effect.forkScoped);
      assert.deepEqual(yield* Fiber.join(command), {
        outcome: { outcome: "selected", optionId: "deny" },
      });
      yield* Deferred.succeed(declined, undefined);
      yield* Deferred.await(followed);
      assert.deepEqual(prompts[1]?.prompt, [{ type: "text", text: AFTER_DECLINE_PROMPT }]);
    }).pipe(Effect.provide(layerSession), Effect.scoped),
  );
});

describe("AntigravityAdapterV2 session system prompt", () => {
  it.effect.each(["1.4.5", "1.4.1"])(
    "carries PR linking once in the %s session setup or once per turn",
    (agentVersion) =>
      Effect.gen(function* () {
        const childProcessSpawner = yield* ChildProcessSpawner.ChildProcessSpawner;
        const fileSystem = yield* FileSystem.FileSystem;
        const path = yield* Path.Path;
        const crypto = yield* SecureRandom.SecureRandom;
        const mockAgentPath = yield* path.fromFileUrl(
          new URL("../../../scripts/acp-mock-agent.ts", import.meta.url),
        );
        const logs = yield* fileSystem.makeTempDirectoryScoped({
          prefix: "nabla-engine-antigravity-log-",
        });
        const requestLog = path.join(logs, "requests.ndjson");
        type RuntimeService = AcpSessionRuntime.AcpSessionRuntime["Service"];
        const promptReceived = yield* Deferred.make<Parameters<RuntimeService["prompt"]>[0]>();
        const instanceId = ProviderInstanceId.make("antigravity-system-prompt-test");
        const adapter = yield* makeAntigravityAdapterV2({
          instanceId,
          selfInvocation: yield* resolveSelfInvocation(),
          makeRuntime: (input) =>
            makeAntigravityAcpRuntime({
              ...input,
              childProcessSpawner,
              spawn: {
                command: process.execPath,
                args: [mockAgentPath],
                cwd: input.cwd,
                env: {
                  NABLAENGINE_ACP_ANTIGRAVITY: "1",
                  NABLAENGINE_ACP_AGENT_VERSION: agentVersion,
                  NABLAENGINE_ACP_REQUEST_LOG_PATH: requestLog,
                  NABLAENGINE_ACP_HANG_PROMPT_FOREVER: "1",
                },
              },
            }).pipe(
              Effect.provideService(SecureRandom.SecureRandom, crypto),
              Effect.map((runtime): RuntimeService => ({
                ...runtime,
                prompt: (request) =>
                  Deferred.succeed(promptReceived, request).pipe(
                    Effect.andThen(runtime.prompt(request)),
                  ),
              })),
            ),
          withProcess: (_stop, task) => task,
          defaultModel: Effect.undefined,
        });
        const workspace = yield* fileSystem.makeTempDirectoryScoped({
          prefix: "nabla-engine-ag-sp-",
        });
        const runtimePolicy = ProviderAdapter.ProviderAdapterV2RuntimePolicy.make({
          runtimeMode: "full-access",
          interactionMode: "default",
          cwd: workspace,
        });
        const threadId = ThreadId.make("thread-antigravity-system-prompt");
        const modelSelection = { instanceId, model: "gemini-test-low" } as const;
        const session = yield* adapter.openSession({
          threadId,
          providerSessionId: ProviderSessionId.make("provider-session-antigravity-system-prompt"),
          modelSelection,
          runtimePolicy,
        });
        const providerThread = yield* session.ensureThread({
          threadId,
          modelSelection,
          runtimePolicy,
        });
        const now = yield* DateTime.now;
        yield* session
          .startTurn({
            appThread: {
              createdBy: "user",
              creationSource: "web",
              id: threadId,
              projectId: ProjectId.make("project-antigravity-system-prompt"),
              title: "Antigravity system prompt",
              providerInstanceId: instanceId,
              modelSelection,
              runtimeMode: "full-access",
              interactionMode: "default",
              branch: null,
              worktreePath: null,
              activeProviderThreadId: providerThread.id,
              lineage: { parentThreadId: null, relationshipToParent: null, rootThreadId: threadId },
              forkedFrom: null,
              createdAt: now,
              updatedAt: now,
              archivedAt: null,
              settledOverride: null,
              settledAt: null,
              lastVisitedAt: null,
              deletedAt: null,
            },
            threadId,
            runId: RunId.make("run-antigravity-system-prompt"),
            runOrdinal: 1,
            providerTurnOrdinal: 1,
            attemptId: RunAttemptId.make("attempt-antigravity-system-prompt"),
            rootNodeId: NodeId.make("node-antigravity-system-prompt"),
            providerThread,
            message: {
              createdBy: "user",
              creationSource: "web",
              messageId: MessageId.make("message-antigravity-system-prompt"),
              text: "open a PR",
              attachments: [],
            },
            modelSelection,
            runtimePolicy,
          })
          .pipe(Effect.forkScoped);
        const sent = JSON.stringify((yield* Deferred.await(promptReceived)).prompt);
        const sessionNew = (yield* fileSystem.readFileString(requestLog))
          .trim()
          .split("\n")
          .map((line) => JSON.parse(line) as { method?: string; params?: { _meta?: unknown } })
          .find((request) => request.method === "session/new");
        const append = JSON.stringify(sessionNew?.params?._meta ?? null);
        // Identity stays per turn either way.
        assert.include(sent, "through the Antigravity harness, as gemini-test-low");
        if (agentVersion === "1.4.5") {
          assert.include(append, "pull_request_linking");
          assert.notInclude(sent, "<pull_request_linking>");
        } else {
          assert.notInclude(append, "systemPrompt");
          assert.include(sent, "<pull_request_linking>");
        }
      }).pipe(Effect.provide(layerSession)),
  );
});

describe("AntigravityAdapterV2 Nabla agent overlay", () => {
  const overlay: NablaOverlay = {
    agentId: "gemini_helper",
    revision: 3,
    instructions: "## Soul\nYou review Gemini diffs carefully.",
    mcpServers: {
      "agent-tools": {
        type: "stdio",
        command: "node",
        args: ["tools.js"],
        env: { PYTHONUTF8: "1" },
      },
      "nabla-engine-shadow": { type: "stdio", command: "node", args: [], env: {} },
    },
    allowedTools: [],
    disallowedTools: [],
    additionalDirectories: [],
    model: null,
    effort: null,
    runtimeModeCeiling: null,
    refusal: null,
  };

  // Turns on a mock Antigravity release, one after another. Nabla's resolver hands out each turn's
  // overlay by its revision; a turn without a revision runs on the basic instance.
  const agentTurns = (
    agentVersion: string,
    turns: ReadonlyArray<{
      readonly revision?: number;
      readonly served?: NablaOverlay;
      readonly runtimeMode?: RuntimeMode;
      readonly interactionMode?: "default" | "plan";
      readonly answer?: string;
      readonly replace?: boolean;
    }>,
    options: {
      readonly linkedToNabla?: boolean;
      readonly cannotAsk?: string;
      readonly listings?: {
        beforeSpawn: Array<string | undefined>;
        atPrompt: Array<string | undefined>;
      };
    } = {},
  ) =>
    Effect.gen(function* () {
      const childProcessSpawner = yield* ChildProcessSpawner.ChildProcessSpawner;
      const fileSystem = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const crypto = yield* SecureRandom.SecureRandom;
      const mockAgentPath = yield* path.fromFileUrl(
        new URL("../../../scripts/acp-mock-agent.ts", import.meta.url),
      );
      const logs = yield* fileSystem.makeTempDirectoryScoped({
        prefix: "nabla-engine-antigravity-overlay-",
      });
      const requestLog = path.join(logs, "requests.ndjson");
      type RuntimeService = AcpSessionRuntime.AcpSessionRuntime["Service"];
      const prompts = yield* Queue.unbounded<Parameters<RuntimeService["prompt"]>[0]>();
      const runtimeEnvironments: Array<NodeJS.ProcessEnv | undefined> = [];
      const instanceId = ProviderInstanceId.make("nabla-gemini_helper");
      const served = new Map(turns.map((turn) => [turn.revision, turn.served]));
      const { listings } = options;
      let listing: string | undefined = "previous";
      const adapter = yield* makeAntigravityAdapterV2({
        instanceId,
        selfInvocation: yield* resolveSelfInvocation(),
        makeRuntime: (input) => {
          runtimeEnvironments.push(input.processEnvironment);
          listings?.beforeSpawn.push(listing);
          listing = "startup";
          return makeAntigravityAcpRuntime({
            ...input,
            childProcessSpawner,
            spawn: {
              command: process.execPath,
              args: [mockAgentPath],
              cwd: input.cwd,
              env: {
                NABLAENGINE_ACP_ANTIGRAVITY: "1",
                NABLAENGINE_ACP_AGENT_VERSION: agentVersion,
                NABLAENGINE_ACP_REQUEST_LOG_PATH: requestLog,
              },
            },
          }).pipe(
            Effect.provideService(SecureRandom.SecureRandom, crypto),
            Effect.map((runtime): RuntimeService & AntigravityQuestions => ({
              ...runtime,
              cannotAsk: () => options.cannotAsk,
              prompt: (request) => {
                listings?.atPrompt.push(listing);
                listing = "relisted";
                return Queue.offer(prompts, request).pipe(Effect.andThen(runtime.prompt(request)));
              },
            })),
          );
        },
        withProcess: (_stop, task) => task,
        defaultModel: Effect.undefined,
      }).pipe(
        Effect.provideService(NablaAgentOverlayResolver.NablaAgentOverlayResolver, {
          resolve: ({ runtimePolicy }) => Effect.succeed(runtimePolicy),
          overlayFor: ({ runtimePolicy }) =>
            Effect.succeed(served.get(runtimePolicy.agentProfile?.revision)),
        }),
      );
      const workspace = yield* fileSystem.makeTempDirectoryScoped({
        prefix: "nabla-engine-ag-overlay-",
      });
      const policyFor = (turn: (typeof turns)[number] = {}) => {
        const { revision, runtimeMode = "full-access", answer } = turn;
        return ProviderAdapter.ProviderAdapterV2RuntimePolicy.make({
          runtimeMode,
          interactionMode: turn.interactionMode ?? "default",
          cwd: workspace,
          ...(answer === undefined
            ? {}
            : { folderTrust: { agents: { [adapter.folderAgent ?? ""]: answer }, roots: [] } }),
          ...(revision === undefined ? {} : { agentProfile: { id: "gemini_helper", revision } }),
        });
      };
      const threadId = ThreadId.make("thread-antigravity-overlay");
      const modelSelection = { instanceId, model: "gemini-test-low" } as const;
      if (options.linkedToNabla === true) {
        yield* (yield* McpProviderSessions.McpProviderSessions).set({
          environmentId: EnvironmentId.make("environment-antigravity-overlay"),
          threadId,
          providerSessionId: "mcp-session-antigravity-overlay",
          providerInstanceId: instanceId,
          endpoint: "http://127.0.0.1:43123/mcp",
          authorizationHeader: "Bearer antigravity-overlay-token",
          browserToolsAvailable: false,
          capabilities: new Set(["orchestration", "nabla"]),
          nablaMemory: true,
          ...(listings && {
            listedTools: () => (listing === undefined ? undefined : new Set([listing])),
            syncToolListing: () =>
              Effect.sync(() => {
                listing = undefined;
              }),
          }),
        });
      }
      const exits: Array<Exit.Exit<unknown, unknown>> = [];
      const run = Effect.gen(function* () {
        const session = yield* adapter.openSession({
          threadId,
          providerSessionId: ProviderSessionId.make("provider-session-antigravity-overlay"),
          modelSelection,
          runtimePolicy: policyFor(turns[0]),
        });
        const events = yield* Queue.unbounded<ProviderAdapter.ProviderAdapterV2Event>();
        yield* session.events.pipe(
          Stream.runForEach((event) => Queue.offer(events, event)),
          Effect.forkScoped,
        );
        let providerThread = yield* session.ensureThread({
          threadId,
          modelSelection,
          runtimePolicy: policyFor(turns[0]),
        });
        const now = yield* DateTime.now;
        for (const [index, next] of turns.entries()) {
          const runtimePolicy = policyFor(next);
          if (next.replace) {
            providerThread = yield* session.ensureThread({
              threadId,
              modelSelection,
              runtimePolicy,
              forceNewNativeThread: true,
            });
          }
          const turn = session.startTurn({
            appThread: {
              createdBy: "user",
              creationSource: "web",
              id: threadId,
              projectId: ProjectId.make("project-antigravity-overlay"),
              title: "Antigravity overlay",
              providerInstanceId: instanceId,
              modelSelection,
              runtimeMode: "full-access",
              interactionMode: "default",
              branch: null,
              worktreePath: null,
              activeProviderThreadId: providerThread.id,
              lineage: { parentThreadId: null, relationshipToParent: null, rootThreadId: threadId },
              forkedFrom: null,
              createdAt: now,
              updatedAt: now,
              archivedAt: null,
              settledOverride: null,
              settledAt: null,
              lastVisitedAt: null,
              deletedAt: null,
            },
            threadId,
            runId: RunId.make(`run-antigravity-overlay-${index}`),
            runOrdinal: index + 1,
            providerTurnOrdinal: index + 1,
            attemptId: RunAttemptId.make(`attempt-antigravity-overlay-${index}`),
            rootNodeId: NodeId.make(`node-antigravity-overlay-${index}`),
            providerThread,
            message: {
              createdBy: "user",
              creationSource: "web",
              messageId: MessageId.make(`message-antigravity-overlay-${index}`),
              text: "review this",
              attachments: [],
            },
            modelSelection,
            runtimePolicy,
          });
          const exit = yield* Effect.exit(
            Effect.gen(function* () {
              yield* turn;
              yield* Queue.take(prompts);
              let terminal = false;
              while (!terminal) terminal = (yield* Queue.take(events)).type === "turn.terminal";
            }),
          );
          exits.push(exit);
          if (Exit.isFailure(exit) && options.cannotAsk === undefined) return;
        }
      });
      const opened = yield* Effect.exit(run);
      if (Exit.isFailure(opened)) exits.push(opened);
      const logged = (yield* fileSystem
        .readFileString(requestLog)
        .pipe(Effect.orElseSucceed(() => "")))
        .trim()
        .split("\n")
        .filter((line) => line.length > 0)
        .map((line) => JSON.parse(line) as { method?: string; params?: Record<string, unknown> });
      return { exits, requests: logged, runtimeEnvironments };
    }).pipe(Effect.provide(layerSession), Effect.scoped);

  // One agent turn at revision 3: whether it reached its prompt, and its session/new request.
  const agentTurn = (agentVersion: string, served: NablaOverlay) =>
    agentTurns(agentVersion, [{ revision: 3, served }]).pipe(
      Effect.map(({ exits, requests }) => ({
        exit: exits.find(Exit.isFailure) ?? exits[0] ?? Exit.void,
        sessionNew: requests.find((request) => request.method === "session/new"),
      })),
    );
  const activations = <Request extends { readonly method?: string }>(
    requests: ReadonlyArray<Request>,
  ) =>
    requests.filter((request) =>
      ["session/new", "session/load", "session/resume"].includes(request.method ?? ""),
    );

  it.live("gives basic Antigravity chats the builder and research instructions", () =>
    Effect.gen(function* () {
      const { exits, requests, runtimeEnvironments } = yield* agentTurns("1.4.5", [{}], {
        linkedToNabla: true,
      });
      assert.deepEqual(exits.map(Exit.isSuccess), [true]);
      assert.equal(runtimeEnvironments[0]?.NABLAENGINE_THREAD_ID, "thread-antigravity-overlay");
      assert.equal(
        runtimeEnvironments[0]?.NABLAENGINE_ACP_MCP_ENDPOINT,
        "http://127.0.0.1:43123/mcp",
      );
      assert.equal(
        runtimeEnvironments[0]?.NABLAENGINE_ACP_MCP_AUTHORIZATION,
        "Bearer antigravity-overlay-token",
      );
      assert.isString(runtimeEnvironments[0]?.NABLAENGINE_ACP_MCP_NODE);
      const session = requests.find((request) => request.method === "session/new");
      const servers = (session?.params?.mcpServers ?? []) as ReadonlyArray<{ name: string }>;
      assert.isTrue(servers.some(({ name }) => name === "nabla-engine"));
      const turn = requests.find((request) => request.method === "session/prompt");
      const prompt = JSON.stringify(turn?.params?.prompt ?? null);
      for (const word of [
        "build_agent",
        "nabla_build_ask",
        "조사",
        "nabla_apps_list",
        "nabla_agent_kit",
        "nabla_build_agent",
        "Create",
      ]) {
        assert.include(prompt, word);
      }
      assert.notInclude(prompt, "point them to Agent Hub");
    }),
  );

  it.effect("appends the agent's instructions and starts its own MCP servers", () =>
    Effect.gen(function* () {
      const { exit, sessionNew } = yield* agentTurn("1.4.5", overlay);
      assert.isTrue(Exit.isSuccess(exit));
      const append = JSON.stringify(sessionNew?.params?._meta ?? null);
      assert.include(append, "pull_request_linking");
      assert.include(append, "You review Gemini diffs carefully.");
      const servers = (sessionNew?.params?.mcpServers ?? []) as ReadonlyArray<{
        name: string;
        command?: string;
        args?: unknown;
        env?: unknown;
      }>;
      const tools = servers.find((server) => server.name === "agent-tools");
      assert.deepEqual(
        [tools?.command, tools?.args, tools?.env],
        ["node", ["tools.js"], [{ name: "PYTHONUTF8", value: "1" }]],
      );
      // An engine or live-install name never comes from an overlay.
      assert.isUndefined(servers.find((server) => server.name === "nabla-engine-shadow"));
    }),
  );

  it.effect("refuses a release that cannot carry the instructions, before any prompt", () =>
    Effect.gen(function* () {
      const { exit } = yield* agentTurn("1.4.1", overlay);
      assert.isTrue(Exit.isFailure(exit));
      assert.include(String(exit), ANTIGRAVITY_OVERLAY_NOT_CARRIED.replace(/\.$/u, ""));
    }),
  );

  it.effect(
    "forgets the listing before initial, restarted and replacement processes list at startup",
    () =>
      Effect.gen(function* () {
        const listings = { beforeSpawn: [], atPrompt: [] };
        const revised = { revision: 3, served: overlay };
        const { exits } = yield* agentTurns(
          "1.4.5",
          [{}, {}, revised, { ...revised, replace: true }],
          {
            linkedToNabla: true,
            listings,
          },
        );
        assert.deepEqual(exits.map(Exit.isSuccess), [true, true, true, true]);
        assert.deepEqual(listings.beforeSpawn, [undefined, undefined, undefined]);
        assert.deepEqual(listings.atPrompt, ["startup", "relisted", "startup", "startup"]);
      }),
  );

  it.effect.each([{ runtimeMode: "approval-required" }, { interactionMode: "plan" }] as const)(
    "forgets the listing on a narrower turn policy %o until the same process lists again",
    (narrower) =>
      Effect.gen(function* () {
        const listings = { beforeSpawn: [], atPrompt: [] };
        const { exits } = yield* agentTurns("1.4.5", [{}, narrower, narrower], {
          linkedToNabla: true,
          listings,
        });
        assert.deepEqual(exits.map(Exit.isSuccess), [true, true, true]);
        assert.equal(listings.beforeSpawn.length, 1);
        assert.deepEqual(listings.atPrompt, ["startup", undefined, "relisted"]);
      }),
  );

  it.effect("starts a new agent process on a new revision and activates the session with it", () =>
    Effect.gen(function* () {
      const revised: NablaOverlay = {
        ...overlay,
        revision: 4,
        instructions: "## Soul\nYou now review Gemini diffs in one paragraph.",
      };
      const { exits, requests } = yield* agentTurns(
        "1.4.5",
        [
          { revision: 3, served: overlay },
          { revision: 3, served: overlay },
          { revision: 4, served: revised },
        ],
        { linkedToNabla: true },
      );
      assert.deepEqual(exits.map(Exit.isSuccess), [true, true, true]);
      // The same revision keeps the process; the new one starts another and reopens the session.
      const starts = requests.flatMap((request, index) =>
        request.method === "initialize" ? [index] : [],
      );
      assert.equal(starts.length, 2);
      const sessionOf = (request: { params?: Record<string, unknown> } | undefined) =>
        request?.params?.sessionId;
      const firstSession = sessionOf(
        requests.find((request) => request.method === "session/prompt"),
      );
      const reopened = activations(requests.slice(starts[1]));
      const resumed = reopened.at(-1);
      assert.oneOf(resumed?.method, ["session/load", "session/resume"]);
      assert.equal(sessionOf(resumed), firstSession);
      for (const request of reopened) {
        const append = JSON.stringify(request.params?._meta ?? null);
        assert.include(append, "in one paragraph");
        assert.notInclude(append, "review Gemini diffs carefully");
      }
      assert.equal(
        sessionOf(requests.findLast((r) => r.method === "session/prompt")),
        firstSession,
      );
      // The reopened session still holds what it was sent, so the memory notes go once.
      const memoryNotes = requests
        .filter((request) => request.method === "session/prompt")
        .map(
          (request) =>
            JSON.stringify(request.params?.prompt ?? null).split("<nabla_memory>").length - 1,
        );
      assert.deepEqual(memoryNotes, [1, 0, 0]);
      const prompt = JSON.stringify(
        requests.find((r) => r.method === "session/prompt")?.params?.prompt,
      );
      assert.include(prompt, "nabla-capability");
      assert.include(prompt, "nabla_skills_save");
      assert.include(prompt, "nabla_tools_save");
    }),
  );

  it.effect("checks the appended system prompt when a restart reopens the session", () =>
    Effect.gen(function* () {
      // A release that cannot carry the instructions opens a basic session, then must refuse the
      // agent's revision at the reopen after the restart, before its prompt.
      const { exits, requests } = yield* agentTurns("1.4.1", [
        {},
        { revision: 3, served: overlay },
      ]);
      assert.deepEqual(exits.map(Exit.isSuccess), [true, false]);
      assert.include(String(exits[1]), ANTIGRAVITY_OVERLAY_NOT_CARRIED.replace(/\.$/u, ""));
      assert.equal(requests.filter((request) => request.method === "session/prompt").length, 1);
    }),
  );

  it.effect("runs a program that cannot ask in Full access only, before and after a change", () =>
    Effect.gen(function* () {
      const cannotAsk = "Update Antigravity to 1.5.27 or later, or choose Full access.";
      const full = { runtimeMode: "full-access" } as const;
      const asks = { runtimeMode: "approval-required" } as const;
      const edits = { runtimeMode: "auto-accept-edits" } as const;
      const starts = (requests: ReadonlyArray<{ readonly method?: string }>) =>
        requests.filter((request) => request.method === "initialize").length;
      const prompts = (requests: ReadonlyArray<{ readonly method?: string }>) =>
        requests.filter((request) => request.method === "session/prompt").length;

      const reason = (exit: Exit.Exit<unknown, unknown> | undefined) =>
        exit !== undefined && Exit.isFailure(exit)
          ? knownProviderFailureMessage(exit.cause)
          : undefined;

      for (const first of [asks, edits]) {
        const { exits, requests } = yield* agentTurns("1.4.5", [first], { cannotAsk });
        assert.deepEqual(exits.map(reason), [cannotAsk]);
        // Shown at once: starting it again changes nothing.
        const stopped = exits[0] && Exit.isFailure(exits[0]) && Cause.squash(exits[0].cause);
        assert.propertyVal(stopped, "requiresSignIn", true);
        assert.equal(prompts(requests), 0);
      }

      // The second refusal matters: a chat must not slip through because the first one stopped.
      const lowered = yield* agentTurns("1.4.5", [full, asks, asks, edits, full], { cannotAsk });
      assert.deepEqual(lowered.exits.map(Exit.isSuccess), [true, false, false, false, true]);
      assert.deepEqual(lowered.exits.slice(1, 4).map(reason), [cannotAsk, cannotAsk, cannotAsk]);
      assert.equal(prompts(lowered.requests), 2);

      // A program that asks keeps its process when the access changes, as it always did.
      const able = yield* agentTurns("1.4.5", [full, asks, edits, full]);
      assert.deepEqual(able.exits.map(Exit.isSuccess), [true, true, true, true]);
      assert.equal(starts(able.requests), 1);
    }),
  );

  it.effect("starts in a project with programs of its own only once the person trusts it", () =>
    Effect.gen(function* () {
      for (const [answer, reason] of [
        [
          "ask",
          "This project starts programs by itself. Open it in Nabla on its computer to decide.",
        ],
        [
          "without",
          "This agent can't leave out this project's programs. Trust the project or pick another agent.",
        ],
      ] as const) {
        const { exits, requests, runtimeEnvironments } = yield* agentTurns("1.4.5", [{ answer }]);
        const [exit] = exits;
        const cause = exit && Exit.isFailure(exit) ? exit.cause : Cause.empty;
        assert.equal(knownProviderFailureMessage(cause), reason);
        // Shown at once: starting it again changes nothing.
        assert.propertyVal(Cause.squash(cause), "requiresSignIn", true);
        assert.deepEqual([requests, runtimeEnvironments], [[], []]);
      }
      assert.equal(flavor.folderAgent, "antigravity");
      for (const answer of ["none", "trusted"]) {
        const { exits } = yield* agentTurns("1.4.5", [{ answer }]);
        assert.deepEqual(exits.map(Exit.isSuccess), [true]);
      }
    }),
  );

  it.effect("refuses an overlay that withholds tools, which ACP cannot block", () =>
    Effect.gen(function* () {
      const { exit, sessionNew } = yield* agentTurn("1.4.5", {
        ...overlay,
        disallowedTools: ["Edit"],
      });
      assert.isTrue(Exit.isFailure(exit));
      assert.include(String(exit), "cannot keep Edit");
      assert.isUndefined(sessionNew);
    }),
  );
});

describe("AntigravityAdapterV2 MCP builder cards", () => {
  it.effect(
    "projects call_mcp_tool and eager Run-prefixed builder calls as dynamic_tool cards with full unwrapped input",
    () =>
      Effect.gen(function* () {
        const childProcessSpawner = yield* ChildProcessSpawner.ChildProcessSpawner;
        const path = yield* Path.Path;
        const crypto = yield* SecureRandom.SecureRandom;
        const mockAgentPath = yield* path.fromFileUrl(
          new URL("../../../scripts/acp-mock-agent.ts", import.meta.url),
        );
        type RuntimeService = AcpSessionRuntime.AcpSessionRuntime["Service"];
        let sessionUpdate: Parameters<RuntimeService["handleSessionUpdate"]>[0] | undefined;
        const instanceId = ProviderInstanceId.make("antigravity-builder-mcp-test");
        const threadId = ThreadId.make("thread-antigravity-builder-mcp");
        const askInput = {
          question: "설계 전에 필요한 도구와 모범 사례를 먼저 조사할까요?",
          description:
            "조사하면 알맞은 도구와 앱을 찾아 더 탄탄하게 설계하고, 건너뛰면 바로 빠르게 만들 수 있습니다.",
          choices: [
            {
              label: "먼저 조사하고 설계하기",
              icon: "search",
              description: "필요한 도구와 앱, 모범 사례를 먼저 찾아 더 완성도 높게 만듭니다.",
              badge: "추천",
            },
            {
              label: "바로 빠르게 만들기",
              icon: "zap",
              description: "추가 조사 없이 알려주신 내용만으로 간단하게 바로 설계합니다.",
            },
          ],
          multiple: false,
        };
        const largeAgentInput = {
          agents: Array.from({ length: 3 }, (_, index) => ({
            id: `builder_agent_${index + 1}`,
            name: `Builder Agent ${index + 1}`,
            description: `Specialist ${index + 1}`,
            instructions: `Instructions ${index + 1}: ${"guideline ".repeat(650)}`,
            newSkills: [
              {
                name: `builder_skill_${index + 1}`,
                title: `Builder Skill ${index + 1}`,
                icon: "wrench",
                description: "Reusable routine",
                whenToUse: "During reviews",
                tools: "shell",
                task: "Inspect changes.",
                procedure: `Procedure ${"step ".repeat(800)}`,
                checks: "All checks green.",
              },
            ],
          })),
        };
        const eagerAgentInput = {
          agents: [
            {
              id: "quick_helper",
              name: "Quick Helper",
              description: "Fast assistant",
              instructions: "Help the user directly.",
            },
          ],
        };
        const shownOutput =
          '{"shown":true,"next":"End your turn now with one short sentence at most."}';
        const adapter = yield* makeAntigravityAdapterV2({
          instanceId,
          selfInvocation: yield* resolveSelfInvocation(),
          makeRuntime: (input) =>
            makeAntigravityAcpRuntime({
              ...input,
              childProcessSpawner,
              spawn: {
                command: process.execPath,
                args: [mockAgentPath],
                cwd: input.cwd,
                env: { NABLAENGINE_ACP_ANTIGRAVITY: "1" },
              },
            }).pipe(
              Effect.provideService(SecureRandom.SecureRandom, crypto),
              Effect.map((runtime): RuntimeService => ({
                ...runtime,
                handleSessionUpdate: (handler) =>
                  Effect.sync(() => {
                    sessionUpdate = handler;
                  }).pipe(Effect.andThen(runtime.handleSessionUpdate(handler))),
                prompt: (_params, promptOptions) =>
                  Effect.gen(function* () {
                    if (promptOptions?.dispatched !== undefined) {
                      yield* Deferred.succeed(promptOptions.dispatched, undefined);
                    }
                    const send = (update: EffectAcpSchema.SessionUpdate) =>
                      sessionUpdate === undefined
                        ? Effect.die("the adapter must handle session updates")
                        : sessionUpdate(
                            normalizeAntigravitySessionUpdate({
                              sessionId: "mock-session-1",
                              update,
                            }),
                          );
                    // Antigravity 1.5.31 lazy MCP call_mcp_tool arrives with kind: "execute".
                    yield* send({
                      sessionUpdate: "tool_call",
                      toolCallId: "call_ask",
                      title: "Run call_mcp_tool",
                      kind: "execute",
                      status: "in_progress",
                      rawInput: {
                        ServerName: "nabla-engine",
                        ToolName: "nabla_build_ask",
                        Arguments: askInput,
                      },
                    });
                    yield* send({
                      sessionUpdate: "tool_call_update",
                      toolCallId: "call_ask",
                      status: "completed",
                      rawOutput: shownOutput,
                    });
                    // Large stringified JSON Arguments + follow-up execute update must stay intact.
                    yield* send({
                      sessionUpdate: "tool_call",
                      toolCallId: "call_agent_large",
                      title: "Run call_mcp_tool",
                      kind: "execute",
                      status: "in_progress",
                      rawInput: {
                        ServerName: "nabla-engine",
                        ToolName: "nabla_build_agent",
                        Arguments: JSON.stringify(largeAgentInput),
                      },
                    });
                    yield* send({
                      sessionUpdate: "tool_call_update",
                      toolCallId: "call_agent_large",
                      kind: "execute",
                      status: "completed",
                      rawInput: {},
                      rawOutput: shownOutput,
                    });
                    // Eager Antigravity 1.5 MCP call with Run prefix and synthetic toolSummary.
                    yield* send({
                      sessionUpdate: "tool_call",
                      toolCallId: "call_agent_eager",
                      title: "Run mcp_nabla-engine_nabla_build_agent",
                      kind: "other",
                      status: "in_progress",
                      rawInput: {
                        ...eagerAgentInput,
                        toolSummary: "Propose Quick Helper agent",
                      },
                    });
                    yield* send({
                      sessionUpdate: "tool_call_update",
                      toolCallId: "call_agent_eager",
                      status: "completed",
                      rawOutput: shownOutput,
                    });
                    // Native memory write via call_mcp_tool retains native write provenance.
                    yield* send({
                      sessionUpdate: "tool_call",
                      toolCallId: "call_memory_write",
                      title: "Run call_mcp_tool",
                      kind: "execute",
                      status: "in_progress",
                      rawInput: {
                        ServerName: "nabla-engine",
                        ToolName: "nabla_memory_write",
                        Arguments: { title: "Card style", content: "Keep options concise." },
                      },
                    });
                    yield* send({
                      sessionUpdate: "tool_call_update",
                      toolCallId: "call_memory_write",
                      status: "completed",
                      rawOutput: '{"entry":{"id":"mem-ag-1"}}',
                    });
                    return { stopReason: "end_turn" as const };
                  }),
              })),
            ),
          withProcess: (_stop, task) => task,
          defaultModel: Effect.undefined,
        });
        const runtimePolicy = ProviderAdapter.ProviderAdapterV2RuntimePolicy.make({
          runtimeMode: "full-access",
          interactionMode: "default",
          cwd: process.cwd(),
        });
        const modelSelection = { instanceId, model: "gemini-test-low" } as const;
        const session = yield* adapter.openSession({
          threadId,
          providerSessionId: ProviderSessionId.make("provider-session-antigravity-builder-mcp"),
          modelSelection,
          runtimePolicy,
        });
        const providerThread = yield* session.ensureThread({
          threadId,
          modelSelection,
          runtimePolicy,
        });
        const now = yield* DateTime.now;
        yield* session.startTurn({
          appThread: {
            createdBy: "user",
            creationSource: "web",
            id: threadId,
            projectId: ProjectId.make("project-antigravity-builder-mcp"),
            title: "Antigravity builder MCP",
            providerInstanceId: instanceId,
            modelSelection,
            runtimeMode: "full-access",
            interactionMode: "default",
            branch: null,
            worktreePath: process.cwd(),
            activeProviderThreadId: providerThread.id,
            lineage: { parentThreadId: null, relationshipToParent: null, rootThreadId: threadId },
            forkedFrom: null,
            createdAt: now,
            updatedAt: now,
            archivedAt: null,
            settledOverride: null,
            settledAt: null,
            lastVisitedAt: null,
            deletedAt: null,
          },
          threadId,
          runId: RunId.make("run-antigravity-builder-mcp"),
          runOrdinal: 1,
          providerTurnOrdinal: 1,
          attemptId: RunAttemptId.make("attempt-antigravity-builder-mcp"),
          rootNodeId: NodeId.make("node-antigravity-builder-mcp"),
          providerThread,
          message: {
            createdBy: "user",
            creationSource: "web",
            messageId: MessageId.make("message-antigravity-builder-mcp"),
            text: "에이전트 만들어줘",
            attachments: [],
          },
          modelSelection,
          runtimePolicy,
        });
        const events = Array.from(
          yield* session.events.pipe(
            Stream.takeUntil((event) => event.type === "turn.terminal"),
            Stream.runCollect,
          ),
        );
        const itemEvent = (nativeId: string) =>
          events.findLast(
            (event) =>
              event.type === "turn_item.updated" &&
              event.turnItem.nativeItemRef?.nativeId === nativeId,
          );

        const askEvent = itemEvent("call_ask");
        assert.equal(askEvent?.type, "turn_item.updated");
        if (askEvent?.type !== "turn_item.updated" || askEvent.turnItem.type !== "dynamic_tool") {
          assert.fail("Expected call_ask to project as dynamic_tool");
        }
        assert.equal(askEvent.turnItem.status, "completed");
        assert.equal(askEvent.turnItem.toolName, "nabla-engine.nabla_build_ask");
        assert.deepEqual(askEvent.turnItem.input, askInput);

        const largeEvent = itemEvent("call_agent_large");
        assert.equal(largeEvent?.type, "turn_item.updated");
        if (
          largeEvent?.type !== "turn_item.updated" ||
          largeEvent.turnItem.type !== "dynamic_tool"
        ) {
          assert.fail("Expected call_agent_large to project as dynamic_tool");
        }
        assert.equal(largeEvent.turnItem.toolName, "nabla-engine.nabla_build_agent");
        assert.deepEqual(largeEvent.turnItem.input, largeAgentInput);
        assert.deepEqual(
          nablaBuilderCardsOf(largeEvent.turnItem).map((card) => card.id),
          ["builder_agent_1", "builder_agent_2", "builder_agent_3"],
        );

        const eagerEvent = itemEvent("call_agent_eager");
        assert.equal(eagerEvent?.type, "turn_item.updated");
        if (
          eagerEvent?.type !== "turn_item.updated" ||
          eagerEvent.turnItem.type !== "dynamic_tool"
        ) {
          assert.fail("Expected call_agent_eager to project as dynamic_tool");
        }
        assert.equal(eagerEvent.turnItem.toolName, "nabla-engine.nabla_build_agent");
        assert.deepEqual(eagerEvent.turnItem.input, eagerAgentInput);
        assert.deepEqual(
          nablaBuilderCardsOf(eagerEvent.turnItem).map((card) => card.id),
          ["quick_helper"],
        );

        const memEvent = itemEvent("call_memory_write");
        assert.equal(memEvent?.type, "turn_item.updated");
        if (memEvent?.type !== "turn_item.updated" || memEvent.turnItem.type !== "dynamic_tool") {
          assert.fail("Expected call_memory_write to project as dynamic_tool");
        }
        assert.equal(memEvent.turnItem.toolName, "nabla-engine.nabla_memory_write");
        assert.isUndefined(memEvent.lifecycle);
      }).pipe(Effect.provide(layerSession)),
  );
});
