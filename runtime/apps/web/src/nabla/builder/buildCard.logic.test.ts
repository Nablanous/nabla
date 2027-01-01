import {
  MessageId,
  studioToolOf,
  NABLA_HARNESS_DRIVER,
  ProviderDriverKind,
  ProviderInstanceId,
  type ManagedPolicySummary,
  type OrchestrationV2TurnItem,
} from "@nabla-engine/contracts";
import { describe, expect, it } from "vite-plus/test";

import { deriveTimelineMinimapItems } from "../../components/chat/timelineMinimapItems";
import { deriveTimelineEntriesFromVisibleTurnItems } from "../../session-logic";
import { makeStreamingTimelineFixture } from "../../test-fixtures";
import { formatBuildAgentPrompt, readNablaBuildAgentDraft } from "../openBuildDraft";
import {
  defaultAgentRuntimeMode,
  resolveAgentRuntimeMode,
  supportedRuntimeModesFor,
} from "./agentReview";
import {
  answerTo,
  buildCallOf,
  type ChatModel,
  evalIdFor,
  flowColumns,
  flowLinks,
  labelsIn,
  outcomeMark,
  outcomeText,
  placeAgent,
  type PlacementRequest,
  placePicked,
  replyPrefix,
  resolveAgentPlacement,
} from "./buildCard.logic";
import { ASK_PREFIX, AWAY_PREFIX, hideBuilderTurnFolds } from "./buildItem";
import type { BuilderBase, NablaBuilder } from "./builderHost";
import { saveTeam } from "./capabilityActions";
import { stepsInOrder } from "./stepsInOrder";

const base = (id: string, driver: string, ready: boolean, models: Array<string>): BuilderBase => ({
  id,
  name: id,
  driver,
  ready,
  models: models.map((name) => ({ id: name.toLowerCase().replaceAll(" ", "-"), name })),
});

const apiBase = (
  provider: string,
  id: string,
  name: string,
  ready: boolean,
  driver: string | null = null,
  models: Array<string> = [],
): BuilderBase => ({
  id,
  name,
  driver,
  kind: "api",
  provider,
  ready,
  models: models.map((modelId) => ({ id: modelId, name: modelId })),
});

const claude = base("claude", "claudeAgent", true, ["Opus 5.5", "Sonnet 5.5"]);
const codex = base("codex", "codex", true, ["GPT 6", "GPT 6 Mini"]);
const deepseekApi = apiBase("deepseek", "deepseek-api", "DeepSeek", true, null, ["deepseek-flash"]);
const openrouterApi = apiBase("openrouter", "openrouter-api", "OpenRouter", true, "openrouter", [
  "openai/gpt-6-luna",
]);
const xaiApi = apiBase("xai", "grok-api", "xAI", true, null, ["grok-4.7"]);
const googleApi = apiBase("google", "gemini-api", "Google", true, null, ["gemini-3.8-flash"]);
const sakanaApi = apiBase("sakana", "sakana-api", "Sakana AI", true, null, ["fugu"]);
const anthropicApi = apiBase("anthropic", "claude-api", "Anthropic", true, "anthropic", [
  "claude-sonnet-5",
]);
const openaiApi = apiBase("openai", "openai-api", "OpenAI", true, "openai", ["gpt-6-sol"]);

describe("buildCallOf", () => {
  const item = (tool: string, input: unknown, output: unknown = { shown: true }) =>
    ({
      type: "dynamic_tool",
      status: "completed",
      toolName: `mcp__nabla-engine__${tool}`,
      input,
      output,
    }) as OrchestrationV2TurnItem;

  it("keeps false, zero and unsure on Decision cards, without asking to run examples", () => {
    for (const [type, expectValue] of [
      ["predicate", false],
      ["score", 0],
      ["choice", null],
    ]) {
      const decision = {
        provider: "sample",
        model: "sample-model",
        question: "A bug?",
        type,
        threshold: 0.8,
        options: type === "predicate" ? [] : ["Low", "High"],
        examples: [{ input: "Crashes", expect: expectValue }],
      };
      const tool = { id: "bug", name: "Bug", description: "Sort issues", decision };
      const call = buildCallOf(item("nabla_build_tools", { question: "Create?", tools: [tool] }));
      if (call?.tool !== "nabla_build_tools" || !call.input.tools[0])
        throw new Error("No tool card");
      expect(studioToolOf(call.input.tools[0])).toEqual({ ...tool, operation: "decision" });
    }
  });

  it("reads a call the way the server did", () => {
    const team = {
      id: "bracket_team",
      name: "Bracket Team",
      goal: "Design a bracket.",
      lead: "nabla-cad_designer",
      members: [
        { agent: "nabla-cad_designer", role: "Designer", task: null },
        { agent: "reviewer", role: "Reviewer" },
      ],
      workflow: null,
    };
    const call = buildCallOf(item("nabla_build_team", team));
    expect(buildCallOf(item("nabla_build_squad", team))).toEqual(call);
    expect(buildCallOf(item("nabla_build_squad", { ...team, mode: "team" }))).toMatchObject({
      tool: "nabla_build_team",
      input: { mode: "dynamic" },
    });
    expect(buildCallOf(item("nabla_build_summary", { squad: "old" }))).toMatchObject({
      input: { team: "old" },
    });
    expect(buildCallOf(item("nabla_build_summary", { team: "new", squad: "old" }))).toMatchObject({
      input: { team: "new" },
    });
    expect(call).toMatchObject({
      tool: "nabla_build_team",
      input: { lead: "cad_designer", members: [{ agent: "cad_designer" }, { agent: "reviewer" }] },
    });
  });

  it("reads the provider an agent asks to connect", () => {
    expect(buildCallOf(item("nabla_build_provider", { provider: "DeepSeek" }))).toEqual({
      tool: "nabla_build_provider",
      input: { provider: "DeepSeek" },
    });
  });

  it("decodes both legacy and detailed nabla_build_ask inputs, including null optional fields", () => {
    const legacy = buildCallOf(
      item("nabla_build_ask", {
        question: "Research first?",
        choices: [
          { label: "Research first", icon: "search" },
          { label: "Skip", icon: "pen" },
        ],
      }),
    );
    expect(legacy).toMatchObject({
      tool: "nabla_build_ask",
      input: {
        question: "Research first?",
        choices: [
          { label: "Research first", icon: "search" },
          { label: "Skip", icon: "pen" },
        ],
      },
    });

    const detailed = buildCallOf(
      item("nabla_build_ask", {
        question: "Research tools and best practices first?",
        description: "Choose a deeper setup or a quick start.",
        choices: [
          {
            label: "Research first for a stronger setup",
            icon: "search",
            description: "Look up tools, skills, app connections, and best practices first.",
            badge: "Recommended",
          },
          {
            label: "Build quickly without research",
            icon: "zap",
            description: "Design right away using only what you already shared.",
            badge: null,
          },
        ],
        multiple: false,
      }),
    );
    expect(detailed).toMatchObject({
      tool: "nabla_build_ask",
      input: {
        question: "Research tools and best practices first?",
        description: "Choose a deeper setup or a quick start.",
        choices: [
          {
            label: "Research first for a stronger setup",
            icon: "search",
            description: "Look up tools, skills, app connections, and best practices first.",
            badge: "Recommended",
          },
          {
            label: "Build quickly without research",
            icon: "zap",
            description: "Design right away using only what you already shared.",
          },
        ],
        multiple: false,
      },
    });
  });

  it("is no card when the server refused the call", () => {
    const refused = item("nabla_build_summary", { team: "team" }, { isError: true });
    expect(buildCallOf(refused)).toBeNull();
  });
});

describe("placeAgent & resolveAgentPlacement", () => {
  it.each([
    ["the chat's own model by default", undefined, "codex", "gpt-6-mini", "GPT 6 Mini"],
    ["its provider's default when no agent has it", undefined, "codex", "gpt-7", "GPT 6"],
    [
      "the first signed-in agent for a chat on another one",
      undefined,
      "grok",
      "grok-5",
      "Opus 5.5",
    ],
    ["an exact display name", "gpt 6", "codex", "gpt-6-mini", "GPT 6"],
    ["an exact display name on another provider", "Sonnet 5.5", "codex", "gpt-6", "Sonnet 5.5"],
  ])("picks %s", (_, wanted, driver, model, label) => {
    expect(placeAgent([claude, codex], wanted, { driver, model })?.model).toBe(
      label.toLowerCase().replaceAll(" ", "-"),
    );
  });

  it("never substitutes fuzzy partial model names or silently switches providers", () => {
    const signedOut = { ...codex, ready: false };
    const chat = { driver: "codex", model: "gpt-6" };

    for (const partial of ["sonnet", "gpt", "5.5", "gpt-6-typo", "llama"]) {
      expect(placeAgent([claude, codex], partial, chat)).toBeNull();
      expect(resolveAgentPlacement([claude, codex], { model: partial }, chat)).toEqual({
        ok: false,
        blocked: { reason: "model_unavailable", title: "That model isn't available here" },
      });
    }
    expect(
      resolveAgentPlacement([claude, codex], { provider: "claude", model: "sonnet" }, chat),
    ).toEqual({
      ok: false,
      blocked: { reason: "model_unavailable", title: "That model isn't available on Claude Code" },
    });

    expect(placeAgent([signedOut, claude], "GPT 6", chat)).toBeNull();
    expect(resolveAgentPlacement([signedOut, claude], { model: "GPT 6" }, chat)).toEqual({
      ok: false,
      blocked: {
        reason: "not_signed_in",
        title: "Sign in to codex first",
        action: "agents",
        signIn: "codex",
      },
    });

    expect(placeAgent([signedOut], undefined, chat)).toBeNull();
  });

  it("names the installed agent that only needs a sign-in, and none where that isn't enough", () => {
    const chat = { driver: "claudeAgent", model: "opus-5.5" };
    const signedOut = { ...codex, ready: false };
    const why = (bases: ReadonlyArray<BuilderBase>) => {
      const placed = resolveAgentPlacement(bases, {}, chat);
      return placed.ok ? null : placed.blocked;
    };
    expect(why([signedOut])).toMatchObject({ reason: "no_base", signIn: "codex" });
    expect(why([{ ...claude, ready: false, disabled: true }, signedOut])).toMatchObject({
      signIn: "codex",
    });
    // One that Nabla connects in a window of its own needs more than a sign-in.
    for (const bases of [
      [],
      [{ ...signedOut, connect: "dsh" }],
      [{ ...signedOut, disabled: true }],
    ]) {
      expect(why(bases)).toEqual({
        reason: "no_base",
        title: "Connect a provider first",
        action: "agents",
      });
    }
  });

  it("lets the person's model leave the plan's provider, never the plan's own", () => {
    const plan = { provider: "codex", model: "gpt-6" };
    const chat = { driver: "claudeAgent", model: "opus-5.5" };
    expect(placePicked([claude, codex], plan, undefined, chat)).toMatchObject({
      ok: true,
      placement: { base: "codex", model: "gpt-6" },
    });
    expect(placePicked([claude, codex], plan, "sonnet-5.5", chat)).toMatchObject({
      ok: true,
      placement: { base: "claude", model: "sonnet-5.5" },
    });
    const signedOut = { ...codex, ready: false };
    expect(placePicked([claude, signedOut], plan, undefined, chat)).toMatchObject({
      ok: false,
      blocked: { reason: "not_signed_in" },
    });
    expect(placePicked([claude, signedOut], plan, "opus-5.5", chat)).toMatchObject({
      ok: true,
      placement: { base: "claude", model: "opus-5.5" },
    });
  });

  it("places an agent on Antigravity under every name of its model, and reads the effort in it", () => {
    const antigravity: BuilderBase = {
      ...base("agy", "antigravity", true, []),
      provider: "antigravity",
      models: [
        { id: "gemini-4-neon", name: "Gemini Neon", efforts: ["low", "high"] },
        { id: "gemini-pro-orchestrator-neon", name: "Orchestrator (Neon)", efforts: [] },
      ],
    };
    const all = [claude, codex, antigravity];
    const chat = { driver: "claudeAgent", model: "opus-5.5" };
    const place = (provider: string | undefined, model?: string) =>
      resolveAgentPlacement(all, { provider, model }, chat);
    const neon = { base: "agy", driver: "antigravity", model: "gemini-4-neon" };
    for (const provider of ["antigravity", "agy", "Antigravity", "gemini", "google", undefined]) {
      expect(place(provider, "gemini-4-neon")).toMatchObject({ ok: true, placement: neon });
      for (const model of ["gemini-4-neon-high", "Gemini 4 Neon (High)", "Gemini Neon (High)"])
        expect(place(provider, model)).toMatchObject({
          ok: true,
          placement: { ...neon, effort: "high" },
        });
    }
    expect(place("antigravity")).toMatchObject({ ok: true, placement: neon });
    expect(place("antigravity", "orchestrator (neon)")).toMatchObject({
      ok: true,
      placement: { model: "gemini-pro-orchestrator-neon" },
    });
    // An effort the model doesn't have is another model's name, not this one.
    expect(place("antigravity", "gemini-4-neon-max")).toEqual({
      ok: false,
      blocked: {
        reason: "model_unavailable",
        title: "That model isn't available on Antigravity",
      },
    });
    // With its key saved, Google stays the API the person asked for.
    expect(
      resolveAgentPlacement(
        [antigravity, googleApi],
        { provider: "gemini", model: "gemini-3.8-flash" },
        chat,
      ),
    ).toMatchObject({ ok: true, placement: { kind: "api", base: "gemini-api" } });
    expect(place("google", "gemini-3.8-flash")).toMatchObject({
      ok: false,
      blocked: { reason: "unsupported_provider" },
    });
    expect(
      placePicked(all, { model: "opus-5.5", provider: "claude" }, "gemini-4-neon", chat),
    ).toMatchObject({ ok: true, placement: neon });
    expect(resolveAgentPlacement([], {}, chat)).toMatchObject({
      blocked: { reason: "no_base", title: "Connect a provider first" },
    });
  });

  it("finds a second account by its id or name, and a company's own plan when no key is saved", () => {
    const studio: BuilderBase = {
      ...base("claude-studio", "claudeAgent", true, ["Opus 5.6"]),
      name: "Claude Code · Studio",
    };
    const chat = { driver: "codex", model: "gpt-6" };
    const place = (provider: string, bases = [{ ...claude, disabled: true }, codex, studio]) =>
      resolveAgentPlacement(bases, { provider }, chat);
    for (const provider of [
      "claude",
      "anthropic",
      "claude-studio",
      "hub-claude-studio",
      "Claude Code · Studio",
    ]) {
      expect(place(provider)).toMatchObject({
        ok: true,
        placement: { base: "claude-studio", model: "opus-5.6" },
      });
    }
    expect(place("openai")).toMatchObject({ ok: true, placement: { base: "codex" } });
    // A named account is that account: the agent never lands on another one.
    expect(place("claude-studio", [claude, { ...studio, ready: false }])).toMatchObject({
      ok: false,
      blocked: { reason: "not_signed_in", title: "Sign in to Claude Code · Studio first" },
    });
  });

  describe("on DeepSeek, which Nabla starts itself", () => {
    const flash = "deepseek-official/deepseek-flash";
    const pro = "deepseek-official/deepseek-v4-pro";
    const deepseek: BuilderBase = {
      id: "deepseek",
      name: "DeepSeek",
      driver: NABLA_HARNESS_DRIVER,
      kind: "engine",
      provider: "dsh",
      ready: true,
      personOnly: true,
      connect: "dsh",
      models: [
        { id: flash, name: "DeepSeek V4.1 Flash" },
        { id: pro, name: "DeepSeek V4 Pro" },
      ],
    };
    const unconnected = { ...deepseek, ready: false };
    const turnedOff = { ...deepseek, disabled: true };
    // The key's own names for the same two models.
    const key: BuilderBase = {
      ...deepseekApi,
      models: [
        { id: "deepseek-flash", name: "DeepSeek V4.1 Flash" },
        { id: "deepseek-v4-pro", name: "DeepSeek V4 Pro" },
      ],
    };
    const noKey = { ...key, ready: false };
    const chat = { driver: "claudeAgent", model: "opus-5.5" };
    const place = (bases: Array<BuilderBase>, plan: PlacementRequest, on: ChatModel = chat) =>
      resolveAgentPlacement(bases, plan, on);
    const onHarness = (model: string) => ({
      ok: true,
      placement: {
        kind: "engine",
        base: "deepseek",
        driver: NABLA_HARNESS_DRIVER,
        provider: "dsh",
        model,
        modelStatus: "confirmed",
      },
    });
    const onKey = (model: string) => ({
      ok: true,
      placement: { kind: "api", base: "deepseek-api", provider: "deepseek", model },
    });
    const connectFirst = {
      ok: false,
      blocked: {
        reason: "not_connected",
        title: "Connect DeepSeek first",
        action: "connect",
        connect: { id: "dsh", name: "DeepSeek", driver: NABLA_HARNESS_DRIVER },
      },
    };

    it("builds there under every name of it and of its models, also with DeepSeek's key saved", () => {
      for (const bases of [
        [claude, deepseek],
        [claude, deepseek, key],
      ]) {
        for (const provider of [
          "deepseek",
          "DeepSeek",
          "dsh",
          "deepseek-harness",
          "hub-deepseek",
        ]) {
          expect(place(bases, { provider })).toEqual(onHarness(flash));
        }
        for (const provider of ["deepseek", "DeepSeek Harness", undefined]) {
          for (const model of [pro, "deepseek-v4-pro", "DeepSeek V4 Pro"]) {
            expect(place(bases, { provider, model })).toEqual(onHarness(pro));
          }
        }
      }
    });

    it("ignores the old delegation flag when choosing between the harness and an API key", () => {
      const plan = { provider: "deepseek", model: "deepseek-flash" };
      const handedWork = { ...plan, delegatable: true };
      for (const harness of [deepseek, unconnected]) {
        const both = [claude, harness, key];
        expect(place(both, handedWork)).toEqual(place(both, plan));
        expect(place(both, { ...plan, model: "deepseek-r9" })).toMatchObject(onKey("deepseek-r9"));
        expect(placePicked(both, handedWork, "deepseek-v4-pro", chat)).toEqual(
          placePicked(both, plan, "deepseek-v4-pro", chat),
        );
        for (const named of [{ provider: "dsh" }, { provider: "deepseek", model: pro }]) {
          const legacy = { ...named, delegatable: true };
          expect(place(both, legacy)).toEqual(place(both, named));
        }
      }
      expect(
        place([claude, deepseek, key], { provider: "dsh", model: "deepseek-r9" }),
      ).toMatchObject({ blocked: { title: "That model isn't available on DeepSeek" } });
    });

    it("uses the key while the person keeps the harness turned off", () => {
      const off = [claude, turnedOff, key];
      expect(place(off, { provider: "deepseek", model: "deepseek-flash" })).toMatchObject(
        onKey("deepseek-flash"),
      );
      expect(place(off, { model: "DeepSeek V4 Pro" })).toMatchObject(onKey("deepseek-v4-pro"));
      for (const [bases, plan] of [
        [off, { provider: "dsh" }],
        [[claude, turnedOff, noKey], { provider: "deepseek" }],
      ] as const) {
        expect(place([...bases], plan)).toMatchObject({
          blocked: { title: "DeepSeek is turned off in Agent Hub" },
        });
      }
    });

    it("offers to connect it first, also with DeepSeek's key saved", () => {
      for (const bases of [
        [claude, unconnected],
        [claude, unconnected, noKey],
        [claude, unconnected, key],
      ]) {
        for (const plan of [
          { provider: "deepseek" },
          { provider: "deepseek", model: "deepseek-v4-pro" },
          { provider: "DeepSeek Harness" },
          { model: "DeepSeek V4 Pro" },
          { model: "deepseek-flash" },
          { model: pro },
        ]) {
          expect(place(bases, plan)).toEqual(connectFirst);
        }
        // Until then the person may put the agent on a model that is ready.
        expect(placePicked(bases, { provider: "deepseek" }, "opus-5.5", chat)).toMatchObject({
          placement: { base: "claude", model: "opus-5.5" },
        });
      }
      const legacy = { provider: "deepseek", delegatable: true };
      expect(place([claude, deepseek, noKey], legacy)).toEqual(onHarness(flash));
    });

    it("comes up by itself only where the chat runs on it, or where nothing else is ready", () => {
      const bases = [claude, deepseek];
      const acp = (model: string) => ({ driver: NABLA_HARNESS_DRIVER, model });
      expect(place(bases, {})).toMatchObject({ placement: { base: "claude" } });
      expect(place(bases, {}, acp(pro))).toEqual(onHarness(pro));
      // Another coding agent shares the driver, which doesn't make its chat one on DeepSeek.
      expect(place(bases, {}, acp("kimi-k3"))).toMatchObject({ placement: { base: "claude" } });
      const legacy = { provider: undefined, delegatable: true };
      expect(place(bases, legacy, acp(pro))).toEqual(onHarness(pro));
      expect(place([deepseek], {})).toEqual(onHarness(flash));
      expect(place([deepseek], legacy)).toEqual(onHarness(flash));
      expect(place([unconnected], {})).toMatchObject({ blocked: { reason: "no_base" } });
    });
  });

  it("distinguishes confirmed catalog models from unverified custom API models verbatim", () => {
    const allBases = [
      claude,
      codex,
      deepseekApi,
      openrouterApi,
      xaiApi,
      googleApi,
      sakanaApi,
      anthropicApi,
      openaiApi,
    ];
    const chat = { driver: "claudeAgent", model: "opus-5.5" };
    // Catalog-listed models are confirmed available.
    for (const [provider, expectedBase, exactModel] of [
      ["deepseek", "deepseek-api", "deepseek-flash"],
      ["openrouter", "openrouter-api", "openai/gpt-6-luna"],
      ["xai", "grok-api", "grok-4.7"],
      ["anthropic", "claude-api", "claude-sonnet-5"],
      ["openai", "openai-api", "gpt-6-sol"],
    ] as const) {
      expect(resolveAgentPlacement(allBases, { provider, model: exactModel }, chat)).toMatchObject({
        ok: true,
        placement: {
          kind: "api",
          provider,
          base: expectedBase,
          model: exactModel,
          modelStatus: "confirmed",
        },
      });
    }
    expect(resolveAgentPlacement(allBases, { model: "deepseek-flash" }, chat)).toMatchObject({
      ok: true,
      placement: {
        kind: "api",
        provider: "deepseek",
        base: "deepseek-api",
        model: "deepseek-flash",
        modelStatus: "confirmed",
      },
    });
    expect(resolveAgentPlacement(allBases, { model: "Sonnet 5.5" }, chat)).toMatchObject({
      ok: true,
      placement: { kind: "engine", base: "claude", model: "sonnet-5.5", modelStatus: "confirmed" },
    });

    // Unlisted custom API models stay creatable verbatim, marked unverified instead of confirmed.
    for (const [provider, expectedProvider, expectedBase, exactModel] of [
      ["deepseek", "deepseek", "deepseek-api", "deepseek-v4-pro"],
      ["openrouter", "openrouter", "openrouter-api", "anthropic/claude-opus-4.6"],
      ["xai", "xai", "grok-api", "grok-4"],
      ["grok", "xai", "grok-api", "grok-4-mini"],
      ["google", "google", "gemini-api", "gemini-2.5-pro"],
      ["gemini", "google", "gemini-api", "gemini-2.5-flash"],
      ["sakana", "sakana", "sakana-api", "fugu-ultra-v2.0"],
      ["anthropic", "anthropic", "claude-api", "claude-3-7-sonnet-20250219"],
      ["openai", "openai", "openai-api", "gpt-5.4-preview"],
    ] as const) {
      expect(resolveAgentPlacement(allBases, { provider, model: exactModel }, chat)).toMatchObject({
        ok: true,
        placement: {
          kind: "api",
          provider: expectedProvider,
          base: expectedBase,
          model: exactModel,
          modelStatus: "unverified",
        },
      });
    }
    expect(resolveAgentPlacement(allBases, { model: "anthropic/sonnet-5.5" }, chat)).toMatchObject({
      ok: true,
      placement: {
        kind: "api",
        provider: "openrouter",
        base: "openrouter-api",
        model: "anthropic/sonnet-5.5",
        modelStatus: "unverified",
      },
    });
  });

  it("marks discontinued, disabled, cross-provider, and missing-key models before Create", () => {
    const dsRetired: BuilderBase = {
      ...deepseekApi,
      discontinued: ["deepseek-chat", "deepseek-reasoner"],
    };
    const codexRetired: BuilderBase = { ...codex, discontinued: ["gpt-5.4"] };
    const chat = { driver: "claudeAgent", model: "opus-5.5" };
    const cases: Array<[Array<BuilderBase>, { provider?: string; model?: string }, object]> = [
      [
        [claude, dsRetired],
        { provider: "deepseek", model: "deepseek-chat" },
        { reason: "model_unavailable", title: "That model is no longer supported" },
      ],
      [
        [claude, codexRetired, dsRetired],
        { model: "deepseek-chat" },
        { reason: "model_unavailable", title: "That model is no longer supported" },
      ],
      [
        [claude, codexRetired],
        { provider: "codex", model: "gpt-5.4" },
        { reason: "model_unavailable", title: "That model is no longer supported" },
      ],
      [
        [claude, { ...dsRetired, disabled: true }],
        { provider: "deepseek", model: "deepseek-flash" },
        {
          reason: "model_unavailable",
          title: "DeepSeek is turned off in Agent Hub",
          action: "agents",
        },
      ],
      [
        [claude, dsRetired, anthropicApi],
        { provider: "deepseek", model: "claude-sonnet-5" },
        { reason: "model_unavailable", title: "That model isn't available on DeepSeek" },
      ],
      [
        [claude, dsRetired],
        { provider: "deepseek", model: "openai/gpt-6-luna" },
        { reason: "model_unavailable", title: "That model isn't available on DeepSeek" },
      ],
      [
        [claude, dsRetired],
        { provider: "deepseek", model: "bad model" },
        { reason: "model_unavailable", title: "That model isn't available on DeepSeek" },
      ],
      [
        [claude, { ...dsRetired, ready: false }],
        { provider: "deepseek", model: "deepseek-v4-pro" },
        {
          reason: "key_missing",
          title: "Add your DeepSeek key in Agent Hub first",
          action: "connect",
        },
      ],
      [
        [claude, deepseekApi],
        { provider: "moonshot", model: "kimi-k2" },
        { reason: "unsupported_provider", title: "Kimi agents aren't ready yet" },
      ],
      [
        [claude, deepseekApi],
        { model: "kimi-code/k3" },
        { reason: "unsupported_provider", title: "Kimi agents aren't ready yet" },
      ],
      [
        [claude, deepseekApi],
        { provider: "custom", model: "my-model" },
        {
          reason: "unsupported_provider",
          title: "Set up custom providers in Agent Hub",
          action: "agents",
        },
      ],
    ];
    for (const [pool, req, expected] of cases) {
      expect(resolveAgentPlacement(pool, req, chat)).toEqual({ ok: false, blocked: expected });
    }
  });
});

describe("builder timeline polish & prefill draft", () => {
  it("hides collapsed Worked-for folds on builder card turns and post-approval turns only", () => {
    const buildEvent = {
      kind: "event" as const,
      projectedItem: {
        item: {
          type: "dynamic_tool",
          status: "completed",
          runId: "run-build",
          toolName: "mcp__nabla-engine__nabla_build_agent",
          output: { shown: true },
        } as unknown as OrchestrationV2TurnItem,
      },
    };
    const rows = [
      { kind: "message", message: { id: "u1", role: "user" } },
      { kind: "turn-fold", runId: "run-normal", expanded: false, label: "Worked for 12s" },
      { kind: "turn-fold", runId: "run-build", expanded: false, label: "Worked for 1ms" },
      { kind: "turn-fold", runId: "run-build", expanded: false, label: "You stopped after 2s" },
      buildEvent,
      { kind: "message", message: { id: `${replyPrefix("c1")}1`, role: "user" } },
      { kind: "turn-fold", runId: "run-after", expanded: false, label: "Worked for 1ms" },
      { kind: "message", message: { id: "a2", role: "assistant" } },
    ];
    expect(hideBuilderTurnFolds(rows).map((r) => ("label" in r ? r.label : r.kind))).toEqual([
      "message",
      "Worked for 12s",
      "You stopped after 2s",
      "event",
      "message",
      "message",
    ]);
  });

  it("omits internal builder card replies from timeline minimap items", () => {
    const rows = [
      { id: "r1", kind: "message", message: { id: "user-1", role: "user", text: "Make an agent" } },
      {
        id: "r2",
        kind: "message",
        message: { id: `${replyPrefix("c1")}1`, role: "user", text: "✓ Helper" },
      },
      {
        id: "r3",
        kind: "message",
        message: { id: "asst-2", role: "assistant", text: "Created Helper." },
      },
    ] as never;
    expect(deriveTimelineMinimapItems(rows)).toEqual([
      { id: "r1", rowIndex: 0, userText: "Make an agent", assistantText: "Created Helper." },
    ]);
  });

  it("allowlists Connect build drafts and formats exact model prompt without secrets", () => {
    const draft = readNablaBuildAgentDraft({
      provider: " OpenRouter ",
      providerLabel: "OpenRouter",
      model: " vendor/model-x ",
      apiKey: "sk-secret-never",
    });
    expect(draft).toEqual({
      provider: "openrouter",
      providerLabel: "OpenRouter",
      model: "vendor/model-x",
    });
    expect(JSON.stringify(draft)).not.toContain("sk-secret-never");
    expect(formatBuildAgentPrompt(draft!)).toContain("vendor/model-x");
    expect(readNablaBuildAgentDraft({ provider: "deepseek", model: "bad\nline" })).toBeNull();
  });
});

it("names an eval after what it is for, in an id Nabla accepts", () => {
  expect(evalIdFor("cad_designer", "fits")).toBe("cad_designer_fits");
  expect(evalIdFor("Bracket-Flow", "fits")).toBe("bracket_flow_fits");
  expect(evalIdFor("a".repeat(64), "b".repeat(32))).toMatch(/^[a-z0-9_]{1,64}$/u);
});

it("saves a team with all its members without requesting changes to any of them", async () => {
  const team = {
    id: "editors",
    name: "Editors",
    goal: "Review drafts",
    lead: "lead",
    members: ["lead", "closed", "open", "refused", "claude"].map((agent) => ({
      agent,
      role: agent,
    })),
  };
  const calls: unknown[][] = [];
  const builder = {
    saveTeam: async (...args) => {
      calls.push(args);
    },
  } as NablaBuilder;
  await saveTeam(builder, team);
  expect(calls).toEqual([[{ ...team, mode: "dynamic" }]]);
});

describe("flowColumns", () => {
  const step = (id: string, after?: Array<string>) => ({
    id,
    agent: "reviewer",
    name: id,
    task: id,
    ...(after === undefined ? {} : { after }),
  });
  const ids = (steps: Array<ReturnType<typeof step>>) =>
    flowColumns(stepsInOrder(steps)).map((column) => column.map(({ id }) => id));

  it("runs steps one after another by default", () => {
    expect(ids([step("draw"), step("check"), step("print")])).toEqual([
      ["draw"],
      ["check"],
      ["print"],
    ]);
  });

  it("puts steps that wait for the same one side by side", () => {
    expect(
      ids([
        step("plan"),
        step("cad", ["plan"]),
        step("cost", ["plan"]),
        step("join", ["cad", "cost"]),
      ]),
    ).toEqual([["plan"], ["cad", "cost"], ["join"]]);
  });

  it("starts a step that waits for nothing with the first one", () => {
    expect(ids([step("cad"), step("cost", []), step("join", ["cad", "cost"])])).toEqual([
      ["cad", "cost"],
      ["join"],
    ]);
  });

  it("runs the step behind a decision on its yes unless it says another answer", () => {
    const sort = {
      ...step("sort"),
      decision: { tool: "bug", version: "0".repeat(64), input: "query" as const },
    };
    const steps = [
      sort,
      step("fix"),
      { ...step("reply", ["sort"]), when: "no" as const },
      step("report", ["fix", "reply"]),
    ];
    expect(stepsInOrder(steps).map(({ when }) => when)).toEqual([
      undefined,
      "yes",
      "no",
      undefined,
    ]);
  });
});

describe("flowLinks", () => {
  it("draws no wait that a longer chain already makes, and none Nabla can't place", () => {
    expect(
      flowLinks([
        { id: "plan", after: [] },
        { id: "cad", after: ["plan"] },
        { id: "join", after: ["plan", "cad", "gone"] },
      ]),
    ).toEqual([
      { from: "plan", to: "cad", asks: undefined },
      { from: "cad", to: "join", asks: undefined },
    ]);
  });

  it("asks once before a step and sends a check's work back twice unless the plan says", () => {
    expect(
      flowLinks([
        { id: "cad", after: [] },
        { id: "cost", after: [], approval: "Start?" },
        { id: "check", after: ["cad", "cost"], approval: "Check it?", sendBack: { to: "cad" } },
        { id: "ship", after: ["check"], sendBack: { to: "gone", rounds: 1 } },
      ]),
    ).toEqual([
      { from: "cad", to: "check", asks: undefined },
      { from: "cost", to: "check", asks: "Check it?" },
      { from: "check", to: "cad", back: true, rounds: 2 },
      { from: "check", to: "ship", asks: undefined },
    ]);
  });
});

describe("card replies", () => {
  it("reads back exactly the labels a reply named", () => {
    const labels = ["CAD", "CAD review", "Simulation"];
    for (const picked of [["CAD"], ["CAD review"], ["CAD", "Simulation"], labels]) {
      expect([...labelsIn(picked.join(", "), labels)]).toEqual(picked);
      expect([...labelsIn(outcomeText(picked), labels)]).toEqual(picked);
    }
  });

  it("reads only what was made from a reply that also says what was not", () => {
    const labels = ["Gear ratio", "Longest cue"];
    const mixed = outcomeText(["Gear ratio"], ["Longest cue"], ["Longest cue: Line 2 is wrong"]);
    expect([...labelsIn(mixed, labels)]).toEqual(["Gear ratio"]);
    expect([...labelsIn(outcomeText([], labels), labels)]).toEqual([]);
  });

  it("says what was made and what was left out", () => {
    const made = outcomeText(["CAD Designer"], ["Fusion"]);
    const refused = outcomeText([], ["Evals"]);
    expect([made, refused]).toEqual(["✓ CAD Designer  ✕ Fusion", "✕ Evals"]);
    expect([made, refused, null].map(outcomeMark)).toEqual(["ok", "err", undefined]);
  });

  it("keeps private app errors and links out of builder replies", () => {
    expect(outcomeText(["Designer"], ["Fusion"], ["See https://example.invalid/connect"])).toBe(
      "✓ Designer  ✕ Fusion",
    );
    expect(outcomeText([], ["https://example.invalid/refused"])).toBe("✕ Hidden");
  });

  it("gives the reasons to the agent, not to the person", () => {
    const text = outcomeText(["CAD Designer"], ["Fusion"], ["Fusion: Not running"]);
    const { base, runId, threadId } = makeStreamingTimelineFixture();
    const shown = (messageId: string) => {
      const item: OrchestrationV2TurnItem = {
        ...base("reply", runId, 8),
        type: "user_message",
        messageId: MessageId.make(messageId),
        text,
        attachments: [],
        inputIntent: "turn_start",
        createdBy: "user",
        creationSource: "web",
      };
      return deriveTimelineEntriesFromVisibleTurnItems({
        visibleTurnItems: [
          {
            position: 8,
            visibility: "local",
            sourceThreadId: threadId,
            sourceItemId: item.id,
            item,
          },
        ],
        optimisticMessages: [],
      });
    };
    expect(shown(`${replyPrefix("card-1")}1`)).toMatchObject([
      { message: { text: "✓ CAD Designer  ✕ Fusion" } },
    ]);
    expect(shown(`${ASK_PREFIX}card-1:use_godot:1`)).toMatchObject([
      { message: { text: "✓ CAD Designer  ✕ Fusion" } },
    ]);
    expect(shown("typed")).toMatchObject([{ message: { text } }]);
  });

  /** A card in the chat, and what became of it after these messages of the person's. */
  const after = (tool: string, ...rows: ReadonlyArray<unknown>) =>
    answerTo(
      rows as never,
      {
        position: 3,
        item: { id: "card-1", type: "dynamic_tool", status: "completed", toolName: tool },
      } as never,
    );
  const said = (
    position: number,
    messageId: string,
    item: Readonly<Record<string, unknown>> = {},
  ) => ({
    position,
    item: {
      type: "user_message",
      messageId,
      createdBy: "user",
      creationSource: "web",
      text: messageId,
      ...item,
    },
  });
  const own = `${replyPrefix("card-1")}1`;
  const PLAN = "mcp__nabla-engine__nabla_build_agent";
  const QUESTION = "mcp__nabla-engine__nabla_build_ask";

  it("closes a card on the person's next message, and knows its own reply among them", () => {
    expect(after(PLAN, said(1, "before"))).toEqual({});
    expect(after(PLAN, said(4, "from another agent", { createdBy: "agent" }))).toEqual({});
    expect(after(PLAN, said(4, own), said(6, "later"))).toEqual({ reply: own });
    const another = `${replyPrefix("card-12")}1`;
    expect(after(PLAN, said(4, another))).toEqual({ closedBy: another });
    expect(after(PLAN, said(4, "make it bigger"), said(6, own))).toEqual({ reply: own });
    // The last message is the one the person opens a card again after.
    expect(after(PLAN, said(4, "wait"), said(6, "one more"))).toEqual({ closedBy: "one more" });
  });

  it("leaves a card open while one of its parts asks the chat for what it needs", () => {
    const asked = said(4, `${ASK_PREFIX}card-1:use_godot:1`);
    expect(after(PLAN, asked)).toEqual({});
    expect(after(PLAN, asked, said(6, own))).toEqual({ reply: own });
    expect(after(PLAN, asked, said(6, "bigger"))).toEqual({ closedBy: "bigger" });
  });

  it("leaves a plan open on a message from where the person can't press it", () => {
    const elsewhere = [
      said(4, `${AWAY_PREFIX}1`),
      said(4, "on a phone", { creationSource: "mobile" }),
      said(4, "in a terminal", { creationSource: "server" }),
      said(4, "/compact", { idleCompaction: "onReturn" }),
    ];
    for (const message of elsewhere) expect(after(PLAN, message)).toEqual({});
    expect(after(PLAN, ...elsewhere, said(6, "here"))).toEqual({ closedBy: "here" });
    expect(after(PLAN, ...elsewhere, said(6, own))).toEqual({ reply: own });
    // Wherever a person wrote it, their message answers what the agent asked.
    expect(after(QUESTION, elsewhere[0])).toEqual({ closedBy: `${AWAY_PREFIX}1` });
    expect(after(QUESTION, elsewhere[1])).toEqual({ closedBy: "on a phone" });
    // A message the server sent (such as a scheduled Routine round) does not answer a question.
    expect(after(QUESTION, elsewhere[2])).toEqual({});
    expect(after(QUESTION, elsewhere[3])).toEqual({});
  });

  it("resolves AgentCard RuntimeMode options per driver and clamps safely without escalating", () => {
    expect(defaultAgentRuntimeMode({})).toBe("approval-required");
    expect(defaultAgentRuntimeMode({ access: "read" })).toBe("approval-required");
    expect(defaultAgentRuntimeMode({ access: "edits" })).toBe("auto-accept-edits");
    expect(defaultAgentRuntimeMode({ access: "read", runtimeMode: "auto" })).toBe("auto");

    const withoutAuto = ["approval-required", "auto-accept-edits", "full-access"] as const;
    const stepped = resolveAgentRuntimeMode("auto", withoutAuto, undefined);
    expect(stepped.runtimeMode).toBe("auto-accept-edits");
    expect(stepped.runtimeModeOptions.map((option) => option.mode)).toEqual([
      "approval-required",
      "auto-accept-edits",
      "full-access",
    ]);

    const policy: ManagedPolicySummary = {
      organization: "Acme Corp",
      lockedSettings: [],
      limits: {
        maxRuntimeMode: "auto-accept-edits",
      },
    };
    const clamped = resolveAgentRuntimeMode("full-access", undefined, policy);
    expect(clamped.runtimeMode).toBe("auto-accept-edits");
    expect(
      clamped.runtimeModeOptions.find((option) => option.mode === "full-access")?.disabledReason,
    ).toBeTruthy();
    expect(
      clamped.runtimeModeOptions.find((option) => option.mode === "auto")?.disabledReason,
    ).toBeTruthy();

    const agyBase: BuilderBase = {
      ...base("antigravity", "antigravity", true, ["gemini-4-neon"]),
      supportedRuntimeModes: withoutAuto,
    };
    expect(
      supportedRuntimeModesFor(
        { base: "antigravity", driver: "antigravity", kind: "engine", model: "gemini-4-neon" },
        [agyBase],
      ),
    ).toEqual(withoutAuto);
    expect(
      supportedRuntimeModesFor(
        { base: "codex", driver: "codex", kind: "engine", model: "gpt-5.4" },
        [base("codex", "codex", true, ["gpt-5.4"])],
        [
          {
            driver: ProviderDriverKind.make("codex"),
            instanceId: ProviderInstanceId.make("codex"),
            supportedRuntimeModes: withoutAuto,
          },
        ],
      ),
    ).toEqual(withoutAuto);
    expect(
      supportedRuntimeModesFor(
        { base: "deepseek-api", driver: null, kind: "api", provider: "deepseek", model: "d-1" },
        [agyBase],
      ),
    ).toBeUndefined();
  });
});
