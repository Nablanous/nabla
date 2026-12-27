import { assert, describe, it } from "@effect/vitest";
import {
  type ModelSelection,
  NablaInstanceId,
  type NablaEngineAgent,
  ProviderDriverKind,
  ProviderInstanceId,
  ProviderSessionId,
  type ServerProvider,
} from "@nabla-engine/contracts";
import type { ProviderInstance } from "@nabla-engine/provider-core/server/driver";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";

import * as ProviderInstanceRegistry from "../provider/ProviderInstanceRegistry.ts";
import * as MovedAgents from "./movedAgents.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";

const AGENT = NablaInstanceId.make("nabla-bug_fixer");
const OTHER = ProviderInstanceId.make("codex");
const CODEX = ProviderDriverKind.make("codex");
const CLAUDE = ProviderDriverKind.make("claudeAgent");

describe("holdsConversation", () => {
  const written = (by: ProviderDriverKind, row = by, instance: ProviderInstanceId = AGENT) => ({
    providerInstanceId: instance,
    driver: row,
    nativeThreadRef: { driver: by, nativeId: "native", strength: "strong" as const },
  });

  it("says who can go on in a conversation", () => {
    const now = { instanceId: AGENT, driver: CLAUDE };
    assert.isTrue(MovedAgents.holdsConversation(now, written(CLAUDE)));
    assert.isTrue(
      MovedAgents.holdsConversation(now, { ...written(CLAUDE), nativeThreadRef: null }),
    );
    assert.isFalse(MovedAgents.holdsConversation(now, written(CODEX)));
    assert.isFalse(MovedAgents.holdsConversation(now, written(CLAUDE, CLAUDE, OTHER)));
    // A start that failed after a move left the new CLI's name on the old CLI's thread.
    assert.isFalse(MovedAgents.holdsConversation(now, written(CODEX, CLAUDE)));
  });
});

describe("sharedSessionId", () => {
  it("never gives an agent its former CLI's shared session", () => {
    const shared = ProviderSessionId.make("provider-session:shared");
    const name = (instanceId: ProviderInstanceId, driver: ProviderDriverKind) =>
      MovedAgents.sharedSessionId({ instanceId, driver }, shared);
    const local = ProviderDriverKind.make("localModel");
    assert.equal(name(AGENT, CODEX), shared);
    assert.notEqual(name(AGENT, local), shared);
    assert.equal(name(OTHER, local), shared);
  });
});

describe("makeSelection", () => {
  const agent = {
    agentId: "bug_fixer",
    instanceId: AGENT,
    baseDriver: "claudeAgent",
    model: "claude-new",
    allowedModels: ["claude-new"],
    effort: "high",
  } as unknown as NablaEngineAgent;
  const levels = (...options: ReadonlyArray<string>) => ({
    optionDescriptors: [
      { type: "select", id: "effort", label: "Effort", options: options.map((id) => ({ id })) },
    ],
  });
  const models = [
    { slug: "claude-new", capabilities: levels("low", "high") },
    { slug: "claude-small", capabilities: levels("low") },
  ] as unknown as ServerProvider["models"];
  const read = (selection: ModelSelection, row = agent, driverKind = CLAUDE) =>
    Effect.gen(function* () {
      const directory = yield* NablaAgentDirectory.NablaAgentDirectory;
      yield* directory.replace({ revision: "1", agents: [row], installed: [] });
      const current = yield* MovedAgents.makeSelection;
      return yield* current(selection);
    }).pipe(
      Effect.provide(
        Layer.merge(
          NablaAgentDirectory.layer,
          Layer.mock(ProviderInstanceRegistry.ProviderInstanceRegistry)({
            getInstance: () =>
              Effect.succeed({
                driverKind,
                snapshot: { getSnapshot: Effect.succeed({ models }) },
              } as unknown as ProviderInstance),
          }),
        ),
      ),
    );

  it.effect("gives a chat its agent's own model and effort for one the agent has left", () =>
    Effect.gen(function* () {
      const own = {
        instanceId: AGENT,
        model: "claude-new",
        options: [{ id: "effort", value: "high" }],
      };
      const other = { instanceId: AGENT, model: "gpt-old", options: [{ id: "x", value: "y" }] };
      assert.deepEqual(yield* read(other), own);
      // Also one the present CLI has: the agent may run its own model only.
      assert.deepEqual(yield* read({ instanceId: AGENT, model: "claude-small" }), own);
      // An effort the model does not offer is left out.
      const small = { ...agent, model: "claude-small", allowedModels: ["claude-small"] };
      assert.deepEqual(yield* read(other, small), { instanceId: AGENT, model: "claude-small" });
    }),
  );

  it.effect("leaves every other selection as it is", () =>
    Effect.gen(function* () {
      const kept: ReadonlyArray<ModelSelection> = [
        { instanceId: AGENT, model: "claude-new", options: [{ id: "effort", value: "low" }] },
        { instanceId: OTHER, model: "gpt-old" },
      ];
      for (const selection of kept) assert.equal(yield* read(selection), selection);
      const early = { instanceId: AGENT, model: "gpt-old" };
      // An agent without a model of its own runs any.
      assert.equal(yield* read(early, { ...agent, model: null, allowedModels: [] }), early);
      // The registry has not moved the instance yet.
      assert.equal(yield* read(early, agent, CODEX), early);
      // The engine without Nabla.
      const plain = yield* MovedAgents.makeSelection;
      assert.equal(yield* plain(early), early);
    }),
  );
});
