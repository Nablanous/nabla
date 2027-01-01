import { expect, it } from "@effect/vitest";
import {
  type ModelSelection,
  type NablaAdmissionDecision,
  type NablaAdmissionRequest,
  ProjectId,
  ProviderDriverKind,
  ProviderInstanceId,
  type ServerProvider,
  type TextGenerationError,
} from "@nabla-engine/contracts";
import type { ProviderInstance } from "@nabla-engine/provider-core/server/driver";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import { describe } from "vite-plus/test";

import * as ProviderInstallationGate from "../provider/ProviderInstallationGate.ts";
import * as ProviderInstanceRegistry from "../provider/ProviderInstanceRegistry.ts";
import * as ServerSettings from "../serverSettings.ts";
import * as SourceControlProviderRegistry from "../sourceControl/SourceControlProviderRegistry.ts";
import * as TextGeneration from "../textGeneration/TextGeneration.ts";
import * as TextGenerators from "../textGeneration/TextGenerators.ts";
import * as NablaAdmission from "./NablaAdmission.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";

const primary = ProviderInstanceId.make("codex");
const fallback = ProviderInstanceId.make("claude_work");
const agent = ProviderInstanceId.make("nabla-code_reviewer");
const generator = ProviderInstanceId.make("openrouter");
const projectId = ProjectId.make("project-text");
const REMOTE_GENERATOR = "https://openrouter.invalid/api";
const LOOPBACK_GENERATOR = "http://127.0.0.1:1234/v1";

const snapshot = (
  instanceId: ProviderInstanceId,
  ready: boolean,
  driver: ProviderDriverKind = ProviderDriverKind.make(
    instanceId === primary ? "codex" : "claudeAgent",
  ),
): ServerProvider => ({
  instanceId,
  driver,
  enabled: true,
  installed: ready,
  status: ready ? "ready" : "error",
  auth: { status: ready ? "authenticated" : "unknown" },
  version: null,
  checkedAt: "1970-01-01T00:00:00Z",
  models: [],
  slashCommands: [],
  skills: [],
});

const makeHarness = (input: {
  readonly decision: (request: NablaAdmissionRequest) => NablaAdmissionDecision;
  readonly primaryDriver?: ProviderDriverKind;
  readonly primaryReady?: boolean;
  /** What the Nabla agent runs on, and whether it answers. */
  readonly agentDriver?: ProviderDriverKind;
  readonly agentReady?: boolean;
  readonly fallbackReady?: boolean;
  readonly textGenerator?: boolean;
  /** The address the resolved runner calls, and the one settings hold when the door reads them. */
  readonly generatorRunsAt?: string;
  readonly generatorSavedAt?: string;
}) => {
  const requests: Array<NablaAdmissionRequest> = [];
  const calls: Array<string> = [];
  const primaryDriver = input.primaryDriver ?? ProviderDriverKind.make("codex");
  const agentDriver = input.agentDriver ?? ProviderDriverKind.make("claudeAgent");
  const ready = (instanceId: ProviderInstanceId) =>
    instanceId === primary
      ? input.primaryReady !== false
      : instanceId === agent
        ? input.agentReady !== false
        : input.fallbackReady !== false;
  const instances = [primary, fallback, agent].map((instanceId): ProviderInstance => {
    const record = (operation: string) => (request: { readonly modelSelection: ModelSelection }) =>
      Effect.sync(() => {
        calls.push(
          `${operation}@${request.modelSelection.instanceId}:${request.modelSelection.model}`,
        );
        return {} as never;
      });
    const driver =
      instanceId === primary
        ? primaryDriver
        : instanceId === agent
          ? agentDriver
          : ProviderDriverKind.make("claudeAgent");
    return {
      instanceId,
      driverKind: driver,
      continuationIdentity: { driverKind: driver, continuationKey: instanceId },
      displayName: undefined,
      enabled: true,
      snapshot: {
        getSnapshot: Effect.succeed(snapshot(instanceId, ready(instanceId), driver)),
      } as ProviderInstance["snapshot"],
      orchestrationAdapter: {} as ProviderInstance["orchestrationAdapter"],
      textGeneration: TextGeneration.TextGeneration.of({
        generateCommitMessage: record("generateCommitMessage"),
        generatePrContent: record("generatePrContent"),
        generateBranchName: record("generateBranchName"),
        generateReviewGuide: record("generateReviewGuide"),
        generateTranscriptionPostProcessing: record("generateTranscriptionPostProcessing"),
        generateThreadTitle: record("generateThreadTitle"),
      }),
    };
  });
  const layerDoor = NablaAdmission.layer.pipe(
    Layer.provideMerge(
      Layer.mergeAll(
        Layer.mock(NablaControlPlane.NablaControlPlane)({
          admit: (request) => Effect.sync(() => (requests.push(request), input.decision(request))),
        }),
        NablaAgentDirectory.layer,
      ),
    ),
  );
  const service = TextGeneration.make.pipe(
    Effect.tap(() =>
      NablaAgentDirectory.NablaAgentDirectory.use((directory) =>
        directory.replace({
          revision: "agents-1",
          agents: [
            {
              instanceId: agent,
              agentId: "code_reviewer",
              name: "Code reviewer",
              description: "",
              accentColor: null,
              baseDriver: agentDriver,
              homePath: null,
              model: null,
              allowedModels: [],
              effort: null,
              runtimeModeCeiling: null,
              delegatable: false,
              enabled: true,
              builtIn: false,
              revision: 1,
              refusal: null,
            },
          ],
          installed: [],
        }),
      ),
    ),
    Effect.provide(
      Layer.mergeAll(
        Layer.mock(ProviderInstanceRegistry.ProviderInstanceRegistry)({
          listInstances: Effect.succeed(instances),
          getInstance: (id) =>
            Effect.succeed(instances.find((instance) => instance.instanceId === id)),
        }),
        Layer.mock(TextGenerators.TextGenerators)({
          runner: (id) =>
            Effect.succeed(
              input.textGenerator === true && id === generator
                ? {
                    run: () =>
                      Effect.sync(
                        () => (
                          calls.push(`api@${input.generatorRunsAt ?? REMOTE_GENERATOR}`),
                          {} as never
                        ),
                      ),
                    baseUrl: input.generatorRunsAt ?? REMOTE_GENERATOR,
                  }
                : undefined,
            ),
        }),
        Layer.mock(SourceControlProviderRegistry.SourceControlProviderRegistry)({
          resolveLink: () => Effect.die("unused"),
        }),
        ProviderInstallationGate.layer,
      ).pipe(
        Layer.provideMerge(layerDoor),
        Layer.provideMerge(
          ServerSettings.layerTest({
            providerInstances: {
              [primary]: { driver: primaryDriver, enabled: true },
              [fallback]: { driver: ProviderDriverKind.make("claudeAgent") },
              [agent]: { driver: agentDriver, config: { baseUrl: LOOPBACK_GENERATOR } },
            },
            defaultModelSelection: { instanceId: fallback, model: "claude-sonnet-5-5" },
            textGenerators: {
              [generator]: {
                kind: "openaiCompatible",
                baseUrl: input.generatorSavedAt ?? REMOTE_GENERATOR,
              },
            },
          }),
        ),
      ),
    ),
  );
  return { service, requests, calls };
};

const allow: NablaAdmissionDecision = {
  decision: "allow",
  ticket: "ticket-text",
  billingClass: "subscription",
  reason: null,
};
const refuse: NablaAdmissionDecision = {
  decision: "refuse",
  ticket: null,
  billingClass: "metered",
  reason: { code: "metered_api_unbounded", message: "Metered calls are off." },
};

const selection = { instanceId: primary, model: "gpt-5.4" };
const request = (modelSelection: ModelSelection, chatModelSelection?: ModelSelection) =>
  ({
    cwd: "/workspace",
    branch: "main",
    message: "hello",
    transcript: "hello",
    linkedContext: "",
    stagedSummary: "",
    stagedPatch: "",
    modelSelection,
    chatModelSelection,
    projectId,
  }) as never;
/** Every TextGeneration operation, by name, for one selection. */
const operations = (
  service: TextGeneration.TextGeneration["Service"],
  modelSelection: ModelSelection,
): ReadonlyArray<readonly [string, Effect.Effect<void, TextGenerationError>]> => [
  ["generateCommitMessage", Effect.asVoid(service.generateCommitMessage(request(modelSelection)))],
  ["generatePrContent", Effect.asVoid(service.generatePrContent(request(modelSelection)))],
  ["generateBranchName", Effect.asVoid(service.generateBranchName(request(modelSelection)))],
  ["generateReviewGuide", Effect.asVoid(service.generateReviewGuide(request(modelSelection)))],
  [
    "generateTranscriptionPostProcessing",
    Effect.asVoid(service.generateTranscriptionPostProcessing(request(modelSelection))),
  ],
  ["generateThreadTitle", Effect.asVoid(service.generateThreadTitle(request(modelSelection)))],
];
const operation = (
  service: TextGeneration.TextGeneration["Service"],
  modelSelection: ModelSelection,
  name: string,
) => operations(service, modelSelection).find(([candidate]) => candidate === name)![1];

describe("text generation through the cost door", () => {
  it.effect("refuses every operation before its provider runs", () => {
    const harness = makeHarness({ decision: () => refuse });
    return Effect.gen(function* () {
      const service = yield* harness.service;
      for (const [name, run] of operations(service, selection)) {
        expect({ name, error: yield* Effect.flip(run) }).toMatchObject({
          name,
          error: { _tag: "TextGenerationError", operation: name, detail: "Metered calls are off." },
        });
      }
      expect(harness.calls).toEqual([]);
      expect(harness.requests.map((sent) => [sent.phase, sent.instanceId, sent.transport])).toEqual(
        Array.from({ length: 6 }, () => ["text.generate", primary, "cli"]),
      );
    });
  });

  it.effect("admits the fallback instance a generation actually runs on", () => {
    const harness = makeHarness({ decision: () => allow, primaryReady: false });
    return Effect.gen(function* () {
      const service = yield* harness.service;
      yield* operation(service, selection, "generateThreadTitle");

      // The one request names the instance and model the provider was then called with.
      expect(harness.requests).toHaveLength(1);
      const [sent] = harness.requests;
      expect(sent).toMatchObject({
        phase: "text.generate",
        instanceId: fallback,
        driver: "claudeAgent",
        transport: "cli",
      });
      expect(harness.calls).toEqual([`generateThreadTitle@${fallback}:${sent?.model}`]);
    });
  });

  it.effect("never runs a generation on a Nabla agent's instance", () => {
    const toAgent = { instanceId: agent, model: "claude-sonnet-5-5" };
    const covered = makeHarness({ decision: () => allow, fallbackReady: false });
    const stranded = makeHarness({
      decision: () => allow,
      primaryReady: false,
      fallbackReady: false,
    });
    return Effect.gen(function* () {
      // A basic instance takes over a generation aimed at an agent.
      yield* operation(yield* covered.service, toAgent, "generateThreadTitle");
      expect(covered.requests.map((sent) => sent.instanceId)).toEqual([primary]);
      expect(covered.calls).toEqual([
        `generateThreadTitle@${primary}:${covered.requests[0]?.model}`,
      ]);

      // With none ready, the generation fails instead of running on the agent.
      const error = yield* Effect.flip(
        operation(yield* stranded.service, toAgent, "generateCommitMessage"),
      );
      expect(error).toMatchObject({
        _tag: "TextGenerationError",
        operation: "generateCommitMessage",
      });
      expect(stranded.requests).toEqual([]);
      expect(stranded.calls).toEqual([]);
    });
  });

  it.effect.each([true, false])(
    "leaves words meant for a model on this computer to it alone, running: %s",
    (agentReady) => {
      const toLocal = { instanceId: agent, model: "qwen3.5-4b" };
      const harness = makeHarness({
        decision: () => allow,
        agentDriver: ProviderDriverKind.make("localModel"),
        agentReady,
      });
      return Effect.gen(function* () {
        const service = yield* harness.service;
        yield* operation(service, toLocal, "generateThreadTitle");

        // The door sees a local call, and the ready Codex and Claude never see the words.
        expect(harness.requests[0]?.agentId).toBe("code_reviewer");
        expect(harness.requests.map((sent) => [sent.transport, sent.endpoint])).toEqual([
          ["local", LOOPBACK_GENERATOR],
        ]);
        expect(harness.calls).toEqual([`generateThreadTitle@${agent}:qwen3.5-4b`]);
      });
    },
  );

  it.effect(
    "writes with the chat's own model where OpenCode stands in, not with a free one",
    () => {
      const openCode = ProviderDriverKind.make("opencode");
      const chat = { instanceId: primary, model: "anthropic/claude-sonnet-5-5" };
      return Effect.gen(function* () {
        for (const [selected, chatModelSelection, model] of [
          // The stand-in of settings, and the one a generation falls back to by itself.
          [{ instanceId: primary, model: "opencode/big-pickle" }, chat, chat.model],
          [{ instanceId: ProviderInstanceId.make("gone"), model: "auto" }, chat, chat.model],
          // A model somebody chose, and a chat that runs elsewhere, change nothing.
          [{ instanceId: primary, model: "openai/gpt-6" }, chat, "openai/gpt-6"],
          [
            { instanceId: primary, model: "opencode/big-pickle" },
            { instanceId: fallback, model: "claude-sonnet-5-5" },
            "opencode/big-pickle",
          ],
        ] as const) {
          const harness = makeHarness({ decision: () => allow, primaryDriver: openCode });
          const service = yield* harness.service;
          yield* service.generateThreadTitle(request(selected, chatModelSelection));
          expect(harness.calls).toEqual([`generateThreadTitle@${primary}:${model}`]);
          expect(harness.requests.map((sent) => sent.model)).toEqual([model]);
        }
      });
    },
  );

  it.effect("asks for a text generator's direct API call as metered transport", () => {
    const harness = makeHarness({ decision: () => refuse, textGenerator: true });
    return Effect.gen(function* () {
      const service = yield* harness.service;
      const error = yield* Effect.flip(
        operation(service, { instanceId: generator, model: "gpt-5" }, "generateCommitMessage"),
      );

      expect(error).toMatchObject({
        _tag: "TextGenerationError",
        detail: "Metered calls are off.",
      });
      expect(harness.requests).toEqual([
        expect.objectContaining({
          instanceId: generator,
          driver: "openaiCompatible",
          transport: "api",
        }),
      ]);
      expect(harness.calls).toEqual([]);
    });
  });

  it.effect("admits the address the resolved text generator calls, not one saved after it", () =>
    Effect.gen(function* () {
      for (const [runsAt, savedAt, admitted] of [
        // Resolved against a remote API, then saved as loopback: still a metered call there.
        [REMOTE_GENERATOR, LOOPBACK_GENERATOR, ["api", null]],
        [LOOPBACK_GENERATOR, REMOTE_GENERATOR, ["local", LOOPBACK_GENERATOR]],
      ] as const) {
        const harness = makeHarness({
          decision: () => allow,
          textGenerator: true,
          generatorRunsAt: runsAt,
          generatorSavedAt: savedAt,
        });
        yield* Effect.exit(
          operation(
            yield* harness.service,
            { instanceId: generator, model: "gpt-5" },
            "generateCommitMessage",
          ),
        );
        expect(harness.requests.map((sent) => [sent.transport, sent.endpoint])).toEqual([admitted]);
        expect(harness.calls).toEqual([`api@${runsAt}`]);
      }
    }),
  );

  it.effect(
    "skips an OpenCode-backed built-in codex instance when falling back for review guides",
    () => {
      const harness = makeHarness({
        decision: () => allow,
        primaryDriver: ProviderDriverKind.make("opencode"),
        primaryReady: true,
        fallbackReady: true,
      });
      return Effect.gen(function* () {
        const service = yield* harness.service;
        const retiredSelection = {
          instanceId: ProviderInstanceId.make("cursor_legacy"),
          model: "auto",
        };
        yield* operation(service, retiredSelection, "generateReviewGuide");
        expect(harness.requests.map((sent) => sent.instanceId)).toEqual([fallback]);
        expect(harness.calls).toEqual([
          `generateReviewGuide@${fallback}:${harness.requests[0]?.model}`,
        ]);
      });
    },
  );
});
