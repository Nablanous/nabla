import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import {
  ClaudeSettings,
  CodexSettings,
  type ModelSelection,
  type NablaAdmissionDecision,
  type NablaAdmissionRequest,
  ProjectId,
  ProviderDriverKind,
  ProviderInstanceId,
  type ServerProvider,
  TextGenerationError,
} from "@nabla-engine/contracts";
import type { ProviderInstance } from "@nabla-engine/provider-core/server/driver";
import { NablaFolderTrust } from "@nabla-engine/provider-core/server/ProviderHost";
import { SpawnExecutableResolution } from "@nabla-engine/shared/shell";
import * as Cause from "effect/Cause";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as Fiber from "effect/Fiber";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Logger from "effect/Logger";
import * as Path from "effect/Path";
import * as Schema from "effect/Schema";
import * as Sink from "effect/Sink";
import * as Stream from "effect/Stream";
import { ChildProcessSpawner } from "effect/process";
import { TestClock } from "effect/testing";
import { describe } from "vite-plus/test";

import * as ServerConfig from "../config.ts";
import * as ProviderInstallationGate from "../provider/ProviderInstallationGate.ts";
import * as ProviderInstanceRegistry from "../provider/ProviderInstanceRegistry.ts";
import * as ServerSettings from "../serverSettings.ts";
import * as SourceControlProviderRegistry from "../sourceControl/SourceControlProviderRegistry.ts";
import { makeAntigravityTextGeneration } from "../textGeneration/AntigravityTextGeneration.ts";
import { makeClaudeTextGeneration } from "../textGeneration/ClaudeTextGeneration.ts";
import { makeCodexTextGeneration } from "../textGeneration/CodexTextGeneration.ts";
import * as TextGeneration from "../textGeneration/TextGeneration.ts";
import * as TextGenerators from "../textGeneration/TextGenerators.ts";
import * as NablaAdmission from "./NablaAdmission.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";
import { timeoutCause } from "./textGenerationFallback.ts";

const REFUSED = {
  "plan ended":
    "Claude CLI command failed: Claude Code can't use your Claude subscription, usually because your plan has ended or a payment is past due",
  "limit reached": "Claude CLI command failed: You've hit your weekly limit",
  "signed out": "Claude CLI command failed: Not logged in · Please run /login",
} as const;

const CLAUDE_DRIVER = ProviderDriverKind.make("claudeAgent");
const CODEX_DRIVER = ProviderDriverKind.make("codex");
const OPENCODE_DRIVER = ProviderDriverKind.make("opencode");
const LOCAL_DRIVER = ProviderDriverKind.make("localModel");

const claudeFirst = ProviderInstanceId.make("claudeAgent");
const claudeSecond = ProviderInstanceId.make("hub-claude-2");
const claudeThird = ProviderInstanceId.make("hub-claude-3");
const codexDefault = ProviderInstanceId.make("codex");
const openCodeDefault = ProviderInstanceId.make("opencode");
const localInstance = ProviderInstanceId.make("local-llm");
const nablaAgent = ProviderInstanceId.make("nabla-writer");
const textGeneratorId = ProviderInstanceId.make("openrouter");
const projectId = ProjectId.make("project-a");

const decodeClaudeSettings = Schema.decodeSync(ClaudeSettings);
const decodeCodexSettings = Schema.decodeSync(CodexSettings);

const ALLOW: NablaAdmissionDecision = {
  decision: "allow",
  ticket: "ticket-text",
  billingClass: "subscription",
  reason: null,
};

const refuseDecision = (message = "Metered calls are off."): NablaAdmissionDecision => ({
  decision: "refuse",
  ticket: null,
  billingClass: "metered",
  reason: { code: "metered_api_unbounded", message },
});

interface FakeProviderSpec {
  readonly instanceId: ProviderInstanceId;
  readonly driver: ProviderDriverKind;
  readonly probeFailed?: boolean;
  readonly title?: (
    selection: ModelSelection,
  ) => Effect.Effect<{ readonly title: string }, TextGenerationError>;
  readonly commit?: (
    selection: ModelSelection,
  ) => Effect.Effect<{ readonly subject: string; readonly body: string }, TextGenerationError>;
  readonly reviewGuide?: (
    selection: ModelSelection,
  ) => Effect.Effect<TextGeneration.ReviewGuideGenerationResult, TextGenerationError>;
}

const makeProviderInstance = (
  spec: FakeProviderSpec,
  calls: Array<ModelSelection>,
): ProviderInstance => {
  const snapshot: ServerProvider = {
    instanceId: spec.instanceId,
    driver: spec.driver,
    enabled: true,
    installed: true,
    status: "ready",
    auth: { status: "authenticated" },
    version: null,
    checkedAt: "1970-01-01T00:00:00Z",
    models: [],
    slashCommands: [],
    skills: [],
    ...(spec.probeFailed
      ? {
          usageLimits: {
            checkedAt: "1970-01-01T00:00:00Z",
            windows: [],
            unavailable: { reason: "probeFailed" as const },
          },
        }
      : {}),
  };
  const unused = () => Effect.die("unused");
  return {
    instanceId: spec.instanceId,
    driverKind: spec.driver,
    continuationIdentity: { driverKind: spec.driver, continuationKey: spec.instanceId },
    displayName: undefined,
    enabled: true,
    snapshot: { getSnapshot: Effect.succeed(snapshot) } as ProviderInstance["snapshot"],
    orchestrationAdapter: {} as ProviderInstance["orchestrationAdapter"],
    textGeneration: TextGeneration.TextGeneration.of({
      generateCommitMessage: (input) =>
        Effect.suspend(() => {
          calls.push(input.modelSelection);
          return spec.commit
            ? spec.commit(input.modelSelection)
            : Effect.succeed({ subject: `Commit by ${spec.instanceId}`, body: "" });
        }),
      generatePrContent: unused,
      generateBranchName: unused,
      generateReviewGuide: (input) =>
        Effect.suspend(() => {
          calls.push(input.modelSelection);
          return spec.reviewGuide
            ? spec.reviewGuide(input.modelSelection)
            : Effect.succeed({} as TextGeneration.ReviewGuideGenerationResult);
        }),
      generateTranscriptionPostProcessing: unused,
      generateThreadTitle: (input) =>
        Effect.suspend(() => {
          calls.push(input.modelSelection);
          return spec.title
            ? spec.title(input.modelSelection)
            : Effect.succeed({ title: `Written by ${spec.instanceId}` });
        }),
    }),
  };
};

interface HarnessInput {
  readonly providers: ReadonlyArray<FakeProviderSpec>;
  readonly settings?: Parameters<typeof ServerSettings.layerTest>[0];
  readonly decision?: (request: NablaAdmissionRequest) => NablaAdmissionDecision;
  readonly textGeneratorRun?: (
    selection: ModelSelection,
  ) => Effect.Effect<never, TextGenerationError>;
}

const makeHarness = (input: HarnessInput) => {
  const calls: Array<ModelSelection> = [];
  const admissionRequests: Array<NablaAdmissionRequest> = [];
  const warnings: Array<unknown> = [];
  const captureLogger = Logger.make((options) => {
    if (options.logLevel === "Warn") {
      warnings.push(options.message);
    }
  });
  const instances = input.providers.map((spec) => makeProviderInstance(spec, calls));
  const admissionLayer = NablaAdmission.layer.pipe(
    Layer.provideMerge(
      Layer.mergeAll(
        Layer.mock(NablaControlPlane.NablaControlPlane)({
          admit: (request) =>
            Effect.sync(() => {
              admissionRequests.push(request);
              return input.decision ? input.decision(request) : ALLOW;
            }),
        }),
        NablaAgentDirectory.layer,
      ),
    ),
  );
  const service = TextGeneration.make.pipe(
    Effect.provide(
      Layer.mergeAll(
        Layer.mock(ProviderInstanceRegistry.ProviderInstanceRegistry)({
          listInstances: Effect.succeed(instances),
          getInstance: (id) =>
            Effect.succeed(instances.find((candidate) => candidate.instanceId === id)),
        }),
        Layer.mock(TextGenerators.TextGenerators)({
          runner: (id) =>
            Effect.succeed(
              id === textGeneratorId && input.textGeneratorRun !== undefined
                ? {
                    run: (request) =>
                      Effect.suspend(() => {
                        calls.push(request.modelSelection);
                        return input.textGeneratorRun!(request.modelSelection);
                      }),
                    baseUrl: "http://127.0.0.1:1234/v1",
                  }
                : undefined,
            ),
        }),
        Layer.mock(SourceControlProviderRegistry.SourceControlProviderRegistry)({
          resolveLink: () => Effect.die("unused"),
        }),
        ProviderInstallationGate.layer,
      ).pipe(
        Layer.provideMerge(admissionLayer),
        Layer.provideMerge(ServerSettings.layerTest(input.settings ?? {})),
      ),
    ),
  );
  const withCapturedLogs = <A, E, R>(effect: Effect.Effect<A, E, R>) =>
    effect.pipe(Effect.provideService(Logger.CurrentLoggers, new Set([captureLogger])));
  return { service, calls, admissionRequests, warnings, withCapturedLogs };
};

const failProvider = (operation: string, detail: string, cause?: unknown) =>
  Effect.fail(
    new TextGenerationError({
      operation,
      detail,
      ...(cause === undefined ? {} : { cause }),
    }),
  );

describe("text generation runtime fallback", () => {
  it.effect.each(Object.keys(REFUSED) as Array<keyof typeof REFUSED>)(
    "another account writes the title when the first one refuses: %s",
    (why) =>
      Effect.gen(function* () {
        const sensitiveMessage = "Please ask person@example.invalid about secret-project-alpha";
        const harness = makeHarness({
          providers: [
            {
              instanceId: claudeFirst,
              driver: CLAUDE_DRIVER,
              probeFailed: true,
              title: () => failProvider("generateThreadTitle", REFUSED[why]),
            },
            {
              instanceId: claudeSecond,
              driver: CLAUDE_DRIVER,
              title: () => Effect.succeed({ title: "Written by the second account" }),
            },
          ],
          settings: {
            providerInstances: { [claudeSecond]: { driver: CLAUDE_DRIVER, config: {} } },
          },
        });
        const service = yield* harness.service;
        const result = yield* harness.withCapturedLogs(
          service.generateThreadTitle({
            cwd: "/tmp",
            message: sensitiveMessage,
            linkedContext: "",
            modelSelection: { instanceId: claudeFirst, model: "claude-haiku-5-5" },
            projectId,
          }),
        );

        expect(result.title).toBe("Written by the second account");
        expect(harness.calls.map((call) => call.instanceId)).toEqual([claudeFirst, claudeSecond]);
        expect(harness.admissionRequests.map((req) => [req.instanceId, req.model])).toEqual([
          [claudeFirst, "claude-haiku-5-5"],
          [claudeSecond, harness.calls[1]?.model],
        ]);
        expect(harness.warnings).toHaveLength(1);
        const logged = JSON.stringify(harness.warnings[0]);
        expect(logged).toContain("generateThreadTitle");
        expect(logged).toContain(claudeFirst);
        expect(logged).toContain(claudeSecond);
        expect(logged).not.toContain("secret-project-alpha");
        expect(logged).not.toContain("person@example.invalid");
        expect(logged).not.toContain(REFUSED[why]);
      }),
  );

  it.effect("falls back on generateCommitMessage without logging the diff", () =>
    Effect.gen(function* () {
      const stagedPatch = "diff --git a/secret.ts b/secret.ts\n+const secretDiffLine = 1;";
      const harness = makeHarness({
        providers: [
          {
            instanceId: claudeFirst,
            driver: CLAUDE_DRIVER,
            probeFailed: true,
            commit: () => failProvider("generateCommitMessage", REFUSED["plan ended"]),
          },
          {
            instanceId: claudeSecond,
            driver: CLAUDE_DRIVER,
            commit: () => Effect.succeed({ subject: "Fallback commit", body: "" }),
          },
        ],
        settings: {
          providerInstances: { [claudeSecond]: { driver: CLAUDE_DRIVER, config: {} } },
        },
      });
      const service = yield* harness.service;
      const result = yield* harness.withCapturedLogs(
        service.generateCommitMessage({
          cwd: "/tmp",
          branch: "fix/test",
          stagedSummary: "M secret.ts",
          stagedPatch,
          modelSelection: { instanceId: claudeFirst, model: "claude-haiku-5-5" },
          projectId,
        }),
      );

      expect(result).toEqual({ subject: "Fallback commit", body: "" });
      expect(harness.calls.map((call) => call.instanceId)).toEqual([claudeFirst, claudeSecond]);
      const logged = JSON.stringify(harness.warnings);
      expect(logged).toContain("generateCommitMessage");
      expect(logged).not.toContain("secretDiffLine");
      expect(logged).not.toContain(REFUSED["plan ended"]);
    }),
  );

  it.effect(
    "prefers Codex in existing fallback order, skips it when disabled for the project, and never asks nabla-* instances",
    () =>
      Effect.gen(function* () {
        const makeOrdered = (codexDisabledForProject: boolean, includeNonAgentFallbacks = true) =>
          makeHarness({
            providers: [
              {
                instanceId: claudeFirst,
                driver: CLAUDE_DRIVER,
                title: () => failProvider("generateThreadTitle", REFUSED["plan ended"]),
              },
              ...(includeNonAgentFallbacks
                ? [
                    {
                      instanceId: codexDefault,
                      driver: CODEX_DRIVER,
                      title: () => Effect.succeed({ title: "Written by Codex" }),
                    },
                    {
                      instanceId: claudeSecond,
                      driver: CLAUDE_DRIVER,
                      title: () => Effect.succeed({ title: "Written by second Claude" }),
                    },
                  ]
                : []),
              {
                instanceId: nablaAgent,
                driver: CLAUDE_DRIVER,
                title: () => Effect.succeed({ title: "Must not come from Nabla agent" }),
              },
            ],
            settings: {
              providerInstances: {
                ...(includeNonAgentFallbacks
                  ? { [claudeSecond]: { driver: CLAUDE_DRIVER, config: {} } }
                  : {}),
                [nablaAgent]: { driver: CLAUDE_DRIVER, enabled: true, config: {} },
              },
              ...(codexDisabledForProject
                ? {
                    projectSettingsOverrides: {
                      [projectId]: { providerInstances: { [codexDefault]: { enabled: false } } },
                    },
                  }
                : {}),
            },
          });

        const withCodex = makeOrdered(false);
        const codexAnswer = yield* (yield* withCodex.service).generateThreadTitle({
          cwd: "/tmp",
          message: "hello",
          linkedContext: "",
          modelSelection: { instanceId: claudeFirst, model: "claude-haiku-5-5" },
          projectId,
        });
        expect(codexAnswer.title).toBe("Written by Codex");
        expect(withCodex.calls.map((call) => call.instanceId)).toEqual([claudeFirst, codexDefault]);

        const withoutCodex = makeOrdered(true);
        const secondAnswer = yield* (yield* withoutCodex.service).generateThreadTitle({
          cwd: "/tmp",
          message: "hello",
          linkedContext: "",
          modelSelection: { instanceId: claudeFirst, model: "claude-haiku-5-5" },
          projectId,
        });
        expect(secondAnswer.title).toBe("Written by second Claude");
        expect(withoutCodex.calls.map((call) => call.instanceId)).toEqual([
          claudeFirst,
          claudeSecond,
        ]);

        const agentOnly = makeOrdered(false, false);
        const failure = yield* Effect.flip(
          (yield* agentOnly.service).generateThreadTitle({
            cwd: "/tmp",
            message: "hello",
            linkedContext: "",
            modelSelection: { instanceId: claudeFirst, model: "claude-haiku-5-5" },
            projectId,
          }),
        );
        expect(failure.detail).toBe(REFUSED["plan ended"]);
        expect(agentOnly.calls.map((call) => call.instanceId)).toEqual([claudeFirst]);
      }),
  );

  it.effect("applies ownOpenCodeModel before admitting and invoking an OpenCode fallback", () =>
    Effect.gen(function* () {
      const chatSelection = {
        instanceId: openCodeDefault,
        model: "anthropic/claude-sonnet-5-5",
      };
      const harness = makeHarness({
        providers: [
          {
            instanceId: claudeFirst,
            driver: CLAUDE_DRIVER,
            title: () => failProvider("generateThreadTitle", REFUSED["plan ended"]),
          },
          {
            instanceId: openCodeDefault,
            driver: OPENCODE_DRIVER,
            title: () => Effect.succeed({ title: "Written by OpenCode chat model" }),
          },
        ],
        settings: {
          providerInstances: {
            [openCodeDefault]: { driver: OPENCODE_DRIVER, enabled: true, config: {} },
          },
        },
      });
      const service = yield* harness.service;
      const result = yield* service.generateThreadTitle({
        cwd: "/tmp",
        message: "hello",
        linkedContext: "",
        modelSelection: { instanceId: claudeFirst, model: "claude-haiku-5-5" },
        chatModelSelection: chatSelection,
        projectId,
      });

      expect(result.title).toBe("Written by OpenCode chat model");
      expect(harness.calls).toEqual([
        { instanceId: claudeFirst, model: "claude-haiku-5-5" },
        chatSelection,
      ]);
      expect(harness.admissionRequests.map((req) => [req.instanceId, req.model])).toEqual([
        [claudeFirst, "claude-haiku-5-5"],
        [openCodeDefault, chatSelection.model],
      ]);
    }),
  );

  it.effect(
    "does not fall back on timeout, first admission refusal, local model, review guide, or text generator",
    () =>
      Effect.gen(function* () {
        const timeoutHarness = makeHarness({
          providers: [
            {
              instanceId: claudeFirst,
              driver: CLAUDE_DRIVER,
              title: () =>
                failProvider(
                  "generateThreadTitle",
                  "Claude CLI request timed out.",
                  new Cause.TimeoutError(),
                ),
            },
            { instanceId: claudeSecond, driver: CLAUDE_DRIVER },
          ],
          settings: {
            providerInstances: { [claudeSecond]: { driver: CLAUDE_DRIVER, config: {} } },
          },
        });
        const timeoutError = yield* Effect.flip(
          (yield* timeoutHarness.service).generateThreadTitle({
            cwd: "/tmp",
            message: "hello",
            linkedContext: "",
            modelSelection: { instanceId: claudeFirst, model: "claude-haiku-5-5" },
            projectId,
          }),
        );
        expect(timeoutError.detail).toBe("Claude CLI request timed out.");
        expect(Cause.isTimeoutError(timeoutError.cause)).toBe(true);
        expect(timeoutHarness.calls.map((call) => call.instanceId)).toEqual([claudeFirst]);
        expect(timeoutHarness.admissionRequests.map((req) => req.instanceId)).toEqual([
          claudeFirst,
        ]);

        const admissionHarness = makeHarness({
          providers: [
            { instanceId: claudeFirst, driver: CLAUDE_DRIVER },
            { instanceId: claudeSecond, driver: CLAUDE_DRIVER },
          ],
          settings: {
            providerInstances: { [claudeSecond]: { driver: CLAUDE_DRIVER, config: {} } },
          },
          decision: (req) => (req.instanceId === claudeFirst ? refuseDecision() : ALLOW),
        });
        const admissionError = yield* Effect.flip(
          (yield* admissionHarness.service).generateThreadTitle({
            cwd: "/tmp",
            message: "hello",
            linkedContext: "",
            modelSelection: { instanceId: claudeFirst, model: "claude-haiku-5-5" },
            projectId,
          }),
        );
        expect(admissionError.detail).toBe("Metered calls are off.");
        expect(admissionHarness.calls).toEqual([]);
        expect(admissionHarness.admissionRequests.map((req) => req.instanceId)).toEqual([
          claudeFirst,
        ]);

        const localHarness = makeHarness({
          providers: [
            {
              instanceId: localInstance,
              driver: LOCAL_DRIVER,
              title: () => failProvider("generateThreadTitle", "Local server unavailable."),
            },
            { instanceId: codexDefault, driver: CODEX_DRIVER },
            { instanceId: claudeSecond, driver: CLAUDE_DRIVER },
          ],
          settings: {
            providerInstances: {
              [localInstance]: {
                driver: LOCAL_DRIVER,
                config: { baseUrl: "http://127.0.0.1:11434/v1" },
              },
              [claudeSecond]: { driver: CLAUDE_DRIVER, config: {} },
            },
          },
        });
        const localError = yield* Effect.flip(
          (yield* localHarness.service).generateThreadTitle({
            cwd: "/tmp",
            message: "private local prompt",
            linkedContext: "",
            modelSelection: { instanceId: localInstance, model: "qwen3.5-4b" },
            projectId,
          }),
        );
        expect(localError.detail).toBe("Local server unavailable.");
        expect(localHarness.calls.map((call) => call.instanceId)).toEqual([localInstance]);
        expect(localHarness.admissionRequests.map((req) => req.instanceId)).toEqual([
          localInstance,
        ]);

        const reviewHarness = makeHarness({
          providers: [
            {
              instanceId: claudeFirst,
              driver: CLAUDE_DRIVER,
              reviewGuide: () => failProvider("generateReviewGuide", REFUSED["plan ended"]),
            },
            { instanceId: codexDefault, driver: CODEX_DRIVER },
          ],
        });
        const reviewError = yield* Effect.flip(
          (yield* reviewHarness.service).generateReviewGuide({
            cwd: "/tmp",
            number: 1,
            title: "Change",
            description: "",
            baseBranch: "main",
            baseCommit: "abc",
            settledReview: "",
            modelSelection: { instanceId: claudeFirst, model: "claude-haiku-5-5" },
            projectId,
          }),
        );
        expect(reviewError.detail).toBe(REFUSED["plan ended"]);
        expect(reviewHarness.calls.map((call) => call.instanceId)).toEqual([claudeFirst]);
        expect(reviewHarness.admissionRequests.map((req) => req.instanceId)).toEqual([claudeFirst]);

        const generatorHarness = makeHarness({
          providers: [{ instanceId: codexDefault, driver: CODEX_DRIVER }],
          textGeneratorRun: () => failProvider("generateThreadTitle", "API returned 401."),
        });
        const generatorError = yield* Effect.flip(
          (yield* generatorHarness.service).generateThreadTitle({
            cwd: "/tmp",
            message: "hello",
            linkedContext: "",
            modelSelection: { instanceId: textGeneratorId, model: "gpt-5-mini" },
            projectId,
          }),
        );
        expect(generatorError.detail).toBe("API returned 401.");
        expect(generatorHarness.calls.map((call) => call.instanceId)).toEqual([textGeneratorId]);
        expect(generatorHarness.admissionRequests.map((req) => req.instanceId)).toEqual([
          textGeneratorId,
        ]);
      }),
  );

  it.effect("does not fall back when the caller interrupts an in-flight call", () =>
    Effect.gen(function* () {
      const started = yield* Deferred.make<void>();
      const harness = makeHarness({
        providers: [
          {
            instanceId: claudeFirst,
            driver: CLAUDE_DRIVER,
            title: () => Deferred.succeed(started, undefined).pipe(Effect.andThen(Effect.never)),
          },
          { instanceId: claudeSecond, driver: CLAUDE_DRIVER },
        ],
        settings: { providerInstances: { [claudeSecond]: { driver: CLAUDE_DRIVER, config: {} } } },
      });
      const service = yield* harness.service;
      const fiber = yield* service
        .generateThreadTitle({
          cwd: "/tmp",
          message: "hello",
          linkedContext: "",
          modelSelection: { instanceId: claudeFirst, model: "claude-haiku-5-5" },
          projectId,
        })
        .pipe(Effect.forkChild);
      yield* Deferred.await(started);
      yield* Fiber.interrupt(fiber);
      const exit = yield* Fiber.await(fiber);

      expect(Exit.isFailure(exit) && Cause.hasInterruptsOnly(exit.cause)).toBe(true);
      expect(harness.calls.map((call) => call.instanceId)).toEqual([claudeFirst]);
      expect(harness.admissionRequests.map((req) => req.instanceId)).toEqual([claudeFirst]);
    }),
  );

  it.effect(
    "skips a fallback candidate refused by admission without calling it and admits the next one",
    () =>
      Effect.gen(function* () {
        const harness = makeHarness({
          providers: [
            {
              instanceId: claudeFirst,
              driver: CLAUDE_DRIVER,
              title: () => failProvider("generateThreadTitle", REFUSED["plan ended"]),
            },
            {
              instanceId: codexDefault,
              driver: CODEX_DRIVER,
              title: () => Effect.die("admit refused codex; must not run"),
            },
            {
              instanceId: claudeSecond,
              driver: CLAUDE_DRIVER,
              title: () => Effect.succeed({ title: "Written after skipping refused candidate" }),
            },
          ],
          settings: {
            providerInstances: { [claudeSecond]: { driver: CLAUDE_DRIVER, config: {} } },
          },
          decision: (req) => (req.instanceId === codexDefault ? refuseDecision() : ALLOW),
        });
        const service = yield* harness.service;
        const result = yield* harness.withCapturedLogs(
          service.generateThreadTitle({
            cwd: "/tmp",
            message: "hello",
            linkedContext: "",
            modelSelection: { instanceId: claudeFirst, model: "claude-haiku-5-5" },
            projectId,
          }),
        );

        expect(result.title).toBe("Written after skipping refused candidate");
        expect(harness.calls.map((call) => call.instanceId)).toEqual([claudeFirst, claudeSecond]);
        expect(harness.admissionRequests.map((req) => [req.instanceId, req.model])).toEqual([
          [claudeFirst, "claude-haiku-5-5"],
          [codexDefault, expect.any(String)],
          [claudeSecond, harness.calls[1]?.model],
        ]);
        expect(harness.warnings).toHaveLength(1);
      }),
  );

  it.effect(
    "asks at most three distinct providers when all fail, stops on fallback timeout, and returns the first failure",
    () =>
      Effect.gen(function* () {
        const fourFailing = makeHarness({
          providers: [
            {
              instanceId: claudeFirst,
              driver: CLAUDE_DRIVER,
              title: () => failProvider("generateThreadTitle", "first failure"),
            },
            {
              instanceId: codexDefault,
              driver: CODEX_DRIVER,
              title: () => failProvider("generateThreadTitle", "second failure"),
            },
            {
              instanceId: claudeSecond,
              driver: CLAUDE_DRIVER,
              title: () => failProvider("generateThreadTitle", "third failure"),
            },
            {
              instanceId: claudeThird,
              driver: CLAUDE_DRIVER,
              title: () => failProvider("generateThreadTitle", "fourth failure"),
            },
          ],
          settings: {
            providerInstances: {
              [claudeSecond]: { driver: CLAUDE_DRIVER, config: {} },
              [claudeThird]: { driver: CLAUDE_DRIVER, config: {} },
            },
          },
        });
        const firstOfFour = yield* Effect.flip(
          (yield* fourFailing.service).generateThreadTitle({
            cwd: "/tmp",
            message: "hello",
            linkedContext: "",
            modelSelection: { instanceId: claudeFirst, model: "claude-haiku-5-5" },
            projectId,
          }),
        );
        expect(firstOfFour.detail).toBe("first failure");
        expect(fourFailing.calls.map((call) => call.instanceId)).toEqual([
          claudeFirst,
          codexDefault,
          claudeSecond,
        ]);
        expect(fourFailing.admissionRequests.map((req) => req.instanceId)).toEqual([
          claudeFirst,
          codexDefault,
          claudeSecond,
        ]);

        const twoFailing = makeHarness({
          providers: [
            {
              instanceId: claudeFirst,
              driver: CLAUDE_DRIVER,
              title: () => failProvider("generateThreadTitle", "first failure"),
            },
            {
              instanceId: claudeSecond,
              driver: CLAUDE_DRIVER,
              title: () => failProvider("generateThreadTitle", "second failure"),
            },
          ],
          settings: {
            providerInstances: { [claudeSecond]: { driver: CLAUDE_DRIVER, config: {} } },
          },
        });
        const firstOfTwo = yield* Effect.flip(
          (yield* twoFailing.service).generateThreadTitle({
            cwd: "/tmp",
            message: "hello",
            linkedContext: "",
            modelSelection: { instanceId: claudeFirst, model: "claude-haiku-5-5" },
            projectId,
          }),
        );
        expect(firstOfTwo.detail).toBe("first failure");
        expect(twoFailing.calls.map((call) => call.instanceId)).toEqual([
          claudeFirst,
          claudeSecond,
        ]);

        const secondTimedOut = makeHarness({
          providers: [
            {
              instanceId: claudeFirst,
              driver: CLAUDE_DRIVER,
              title: () => failProvider("generateThreadTitle", "first failure"),
            },
            {
              instanceId: codexDefault,
              driver: CODEX_DRIVER,
              title: () =>
                failProvider(
                  "generateThreadTitle",
                  "Codex CLI request timed out.",
                  new Cause.TimeoutError(),
                ),
            },
            {
              instanceId: claudeSecond,
              driver: CLAUDE_DRIVER,
              title: () => Effect.succeed({ title: "Should not run after timeout" }),
            },
          ],
          settings: {
            providerInstances: { [claudeSecond]: { driver: CLAUDE_DRIVER, config: {} } },
          },
        });
        const timeoutFallbackError = yield* Effect.flip(
          (yield* secondTimedOut.service).generateThreadTitle({
            cwd: "/tmp",
            message: "hello",
            linkedContext: "",
            modelSelection: { instanceId: claudeFirst, model: "claude-haiku-5-5" },
            projectId,
          }),
        );
        expect(timeoutFallbackError.detail).toBe("first failure");
        expect(secondTimedOut.calls.map((call) => call.instanceId)).toEqual([
          claudeFirst,
          codexDefault,
        ]);
      }),
  );
});

it("a wrapped provider error keeps the mark of a timeout and no other cause", () => {
  const error = (cause?: unknown) =>
    new TextGenerationError({
      operation: "generateThreadTitle",
      detail: "Codex failed.",
      ...(cause === undefined ? {} : { cause }),
    });
  expect(Cause.isTimeoutError(timeoutCause(error(new Cause.TimeoutError())).cause)).toBe(true);
  expect(timeoutCause(error(new Error("the program's own words")))).toEqual({});
  expect(timeoutCause(error())).toEqual({});
});

const makeStalledHandle = () =>
  ChildProcessSpawner.makeHandle({
    pid: ChildProcessSpawner.ProcessId(1),
    exitCode: Effect.never,
    isRunning: Effect.succeed(true),
    kill: () => Effect.void,
    unref: Effect.succeed(Effect.void),
    stdin: Sink.drain,
    stdout: Stream.empty,
    stderr: Stream.empty,
    all: Stream.empty,
    getInputFd: () => Sink.drain,
    getOutputFd: () => Stream.empty,
  });

const makeOkHandle = (stdout: string) =>
  ChildProcessSpawner.makeHandle({
    pid: ChildProcessSpawner.ProcessId(2),
    exitCode: Effect.succeed(ChildProcessSpawner.ExitCode(0)),
    isRunning: Effect.succeed(false),
    kill: () => Effect.void,
    unref: Effect.succeed(Effect.void),
    stdin: Sink.drain,
    stdout: Stream.encodeText(Stream.make(stdout)),
    stderr: Stream.empty,
    all: Stream.empty,
    getInputFd: () => Sink.drain,
    getOutputFd: () => Stream.empty,
  });

const trustedFolderLayer = Layer.succeed(NablaFolderTrust, {
  answerFor: () => Effect.succeed({ agents: {}, roots: [] }),
  read: Effect.succeed,
  unread: (policy) => policy,
});

it.layer(
  ServerConfig.ServerConfig.layerTest(process.cwd(), {
    prefix: "nabla-engine-fallback-timeout-test-",
  }).pipe(Layer.provideMerge(NodeServices.layer), Layer.provideMerge(trustedFolderLayer)),
)("provider text generation timeout causes", (it) => {
  it.effect("Claude, Codex, and Antigravity attach Cause.TimeoutError on timeout", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const tempDir = yield* fs.makeTempDirectoryScoped({
        prefix: "nabla-engine-timeout-cause-",
      });

      const claudeSpawned = yield* Deferred.make<void>();
      const claudeSpawner = ChildProcessSpawner.make(() =>
        Deferred.succeed(claudeSpawned, undefined).pipe(Effect.as(makeStalledHandle())),
      );
      const claudeService = yield* makeClaudeTextGeneration(
        decodeClaudeSettings({ binaryPath: "/fake/claude" }),
      ).pipe(Effect.provideService(ChildProcessSpawner.ChildProcessSpawner, claudeSpawner));
      const claudeFiber = yield* claudeService
        .generateThreadTitle({
          cwd: tempDir,
          message: "hello",
          modelSelection: { instanceId: claudeFirst, model: "claude-haiku-5-5" },
        })
        .pipe(Effect.forkChild);
      yield* Deferred.await(claudeSpawned);
      yield* TestClock.adjust("181 seconds");
      const claudeError = yield* Effect.flip(Fiber.join(claudeFiber));
      expect(claudeError.detail).toBe("Claude CLI request timed out.");
      expect(Cause.isTimeoutError(claudeError.cause)).toBe(true);

      const codexSpawned = yield* Deferred.make<void>();
      const codexSpawner = ChildProcessSpawner.make((command) => {
        if (
          command._tag === "StandardCommand" &&
          command.args.includes("mcp") &&
          command.args.includes("list")
        ) {
          return Effect.succeed(makeOkHandle("[]"));
        }
        return Deferred.succeed(codexSpawned, undefined).pipe(Effect.as(makeStalledHandle()));
      });
      const codexService = yield* makeCodexTextGeneration(
        decodeCodexSettings({ binaryPath: "/fake/codex" }),
      ).pipe(Effect.provideService(ChildProcessSpawner.ChildProcessSpawner, codexSpawner));
      const codexFiber = yield* codexService
        .generateThreadTitle({
          cwd: tempDir,
          message: "hello",
          modelSelection: { instanceId: codexDefault, model: "gpt-5.4-mini" },
        })
        .pipe(Effect.forkChild);
      yield* Deferred.await(codexSpawned);
      yield* TestClock.adjust("181 seconds");
      const codexError = yield* Effect.flip(Fiber.join(codexFiber));
      expect(codexError.detail).toBe("Codex CLI request timed out.");
      expect(Cause.isTimeoutError(codexError.cause)).toBe(true);

      const antigravityStarted = yield* Deferred.make<void>();
      const antigravityService = yield* makeAntigravityTextGeneration({
        profileDirectory: path.join(tempDir, "profile"),
        makeRuntime: () =>
          Deferred.succeed(antigravityStarted, undefined).pipe(Effect.andThen(Effect.never)),
        withProcess: (_stop, task) => task,
      });
      const antigravityFiber = yield* antigravityService
        .generateThreadTitle({
          cwd: tempDir,
          message: "hello",
          modelSelection: {
            instanceId: ProviderInstanceId.make("antigravity"),
            model: "gemini-test",
          },
        })
        .pipe(Effect.forkChild);
      yield* Deferred.await(antigravityStarted);
      yield* TestClock.adjust("181 seconds");
      const antigravityError = yield* Effect.flip(Fiber.join(antigravityFiber));
      expect(antigravityError.detail).toBe("Antigravity text generation timed out.");
      expect(Cause.isTimeoutError(antigravityError.cause)).toBe(true);
    }).pipe(
      Effect.scoped,
      Effect.provideService(SpawnExecutableResolution, (command) => command),
    ),
  );
});
