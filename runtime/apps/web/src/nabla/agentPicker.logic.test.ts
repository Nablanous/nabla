import {
  managedRuntimeModeDenial,
  NablaAgentsResponse,
  NablaAgentsSnapshot,
  NablaInstanceId,
  ProviderDriverKind,
  ProviderInstanceId,
  type ManagedPolicySummary,
  type NablaEngineAgent,
  type ProviderOptionDescriptor,
  type RuntimeMode,
  type ServerProvider,
} from "@nabla-engine/contracts";
import { shouldShowInstanceBadge } from "@nabla-engine/client-runtime/state/provider-instance-display";
import { createModelCapabilities } from "@nabla-engine/shared/model";
import * as Schema from "effect/Schema";
import { describe, expect, it } from "vite-plus/test";

import { matchComposerModelItems } from "../components/chat/composerModelMentions";
import { modelPickerModelKey, parseModelPickerModelKey } from "../components/chat/modelPickerKeys";
import { deriveProviderInstanceEntries, type ProviderInstanceEntry } from "../providerInstances";

import {
  agentDraftNow,
  agentEffortLock,
  agentSpeedLock,
  agentModelOptions,
  agentPickModes,
  agentPickSelection,
  agentSectionHeadings,
  agentSelection,
  agentSelectionNow,
  clampRuntimeModeToAgent,
  modelPickerAgentItems,
  modelPickerInstanceEntries,
  searchModelPickerAgents,
  selectedAgent,
  teamHint,
  teamSize,
  withAgentDisabledReasons,
  withAgentModeCeiling,
  withAgentSpeed,
} from "./agentPicker.logic";

const claude = ProviderDriverKind.make("claudeAgent");
const claudeAgent = ProviderInstanceId.make("claudeAgent");
const codex = ProviderInstanceId.make("codex");
const reviewerId = NablaInstanceId.make("nabla-code_reviewer");
const writerId = NablaInstanceId.make("nabla-writer");
const ALL_MODES: ReadonlyArray<RuntimeMode> = [
  "approval-required",
  "auto-accept-edits",
  "auto",
  "full-access",
];

const reviewer: NablaEngineAgent = {
  agentId: "code_reviewer",
  instanceId: reviewerId,
  name: "Code reviewer",
  description: "Reviews diffs for correctness",
  accentColor: "#7c5cff",
  baseDriver: "claudeAgent",
  homePath: null,
  model: "claude-sonnet-5-5",
  allowedModels: ["claude-sonnet-5-5"],
  effort: "high",
  runtimeModeCeiling: "auto-accept-edits",
  delegatable: false,
  enabled: true,
  builtIn: false,
  revision: 3,
  refusal: null,
};
const writer: NablaEngineAgent = {
  ...reviewer,
  agentId: "writer",
  instanceId: writerId,
  name: "Writer",
  description: "Drafts release notes",
  model: null,
  runtimeModeCeiling: null,
};

const effortLevels = createModelCapabilities({
  optionDescriptors: [
    { type: "boolean", id: "fastMode", label: "Fast mode" },
    {
      type: "select",
      id: "effort",
      label: "Effort",
      options: [
        { id: "low", label: "Low" },
        { id: "high", label: "High", isDefault: true },
      ],
    },
  ],
});
const claudeModels = [
  { slug: "claude-opus-5-5", name: "Claude Opus 5.5", isCustom: false, isDefault: true },
  { slug: "claude-sonnet-5-5", name: "Claude Sonnet 5.5", isCustom: false },
].map((model) => ({ ...model, capabilities: effortLevels }));

/** A provider instance as the server reports it; agents run on `nabla-*` ones of their base. */
const provider = (
  instanceId: ProviderInstanceId,
  driver: string,
  overrides: Partial<ServerProvider> = {},
): ServerProvider => ({
  instanceId,
  driver: ProviderDriverKind.make(driver),
  enabled: true,
  installed: true,
  version: null,
  status: "ready",
  auth: { status: "authenticated" },
  checkedAt: "2026-01-01T00:00:00.000Z",
  models: driver === "claudeAgent" ? claudeModels : [],
  slashCommands: [],
  skills: [],
  ...overrides,
});

const optionsOf = (entries: ReadonlyArray<ProviderInstanceEntry>) =>
  new Map(entries.map((entry) => [entry.instanceId, entry.models]));

// The engine's read of Nabla's list (4.1), and the snapshot the server streams to the web as the
// WebSocket RPC encodes it (JSON).
const decodeListing = Schema.decodeUnknownSync(NablaAgentsResponse);
const encodeSnapshot = Schema.encodeUnknownSync(Schema.toCodecJson(NablaAgentsSnapshot));
const decodeSnapshot = Schema.decodeUnknownSync(Schema.toCodecJson(NablaAgentsSnapshot));

describe("Agents on the model picker's Agents tab", () => {
  it("lists every agent on the model a pick selects, and says why one cannot run", () => {
    const refused = {
      ...writer,
      agentId: "isolated",
      instanceId: NablaInstanceId.make("nabla-isolated"),
      name: "Isolated",
      refusal: { code: "isolated_harness", message: "Runs only in its own harness." },
    };
    const switchedOff = {
      ...writer,
      agentId: "off",
      instanceId: NablaInstanceId.make("nabla-off"),
      name: "Off",
      enabled: false,
    };
    const unplaced = {
      ...writer,
      agentId: "gemini",
      instanceId: NablaInstanceId.make("nabla-gemini"),
      name: "Gemini analyst",
      baseDriver: null,
      refusal: { code: "unsupported_base", message: "" },
    };
    const failing = {
      ...writer,
      agentId: "failing",
      instanceId: NablaInstanceId.make("nabla-failing"),
      name: "Failing",
    };
    const entries = deriveProviderInstanceEntries([
      provider(claudeAgent, "claudeAgent"),
      provider(reviewerId, "claudeAgent"),
      provider(failing.instanceId, "claudeAgent", {
        status: "error",
        message: "Claude Code is not signed in.",
      }),
    ]);
    const items = modelPickerAgentItems({
      agents: [reviewer, writer, refused, switchedOff, unplaced, failing],
      activeInstanceId: reviewerId,
      instanceEntries: entries,
      modelOptionsByInstance: optionsOf(entries),
      lockedProvider: null,
    });

    expect(
      items.map((item) => [
        item.instanceId,
        item.slug,
        item.driverKind,
        item.nablaAgent.modelLabel,
        item.nablaAgent.unavailableReason,
      ]),
    ).toEqual([
      [reviewerId, "claude-sonnet-5-5", claude, "Sonnet 5.5", null],
      // Not registered yet: its base driver's own instance names the model it would run.
      [writerId, "claude-opus-5-5", claude, "Opus 5.5", "Not available in chat yet."],
      // The engine never registers these, so their rows select no model.
      [
        refused.instanceId,
        "nabla-agent:2:isolated",
        claude,
        "Opus 5.5",
        "Runs only in its own harness.",
      ],
      [
        switchedOff.instanceId,
        "nabla-agent:3:off",
        claude,
        "Opus 5.5",
        "Turn on Use in chat for this agent in Agent Hub to use it in chat.",
      ],
      // No base at all: no model to name, and the logo falls back to the agent's initials.
      [
        unplaced.instanceId,
        "nabla-agent:4:gemini",
        "unconfigured",
        null,
        "Not available in chat yet.",
      ],
      [
        failing.instanceId,
        "claude-opus-5-5",
        claude,
        "Opus 5.5",
        "Unavailable. Claude Code is not signed in.",
      ],
    ]);
    expect(items[0]).toMatchObject({ name: "Code reviewer", instanceDisplayName: "Code reviewer" });
    expect(items.map((item) => item.nablaAgent.selected)).toEqual([
      true,
      false,
      false,
      false,
      false,
      false,
    ]);

    // A started thread locked to Codex keeps every Claude-based agent out.
    expect(
      modelPickerAgentItems({
        agents: [reviewer],
        activeInstanceId: codex,
        instanceEntries: entries,
        modelOptionsByInstance: optionsOf(entries),
        lockedProvider: ProviderDriverKind.make("codex"),
      })[0]?.nablaAgent,
    ).toMatchObject({
      unavailableReason:
        "Code reviewer is unavailable in this thread. Start a new thread to switch providers.",
      selected: false,
    });
    // Settings pickers pass no agents and get no tab.
    expect(
      modelPickerAgentItems({
        agents: undefined,
        activeInstanceId: reviewerId,
        instanceEntries: entries,
        modelOptionsByInstance: optionsOf(entries),
        lockedProvider: null,
      }),
    ).toEqual([]);
  });

  it("ends a row that cannot run with one short word for its cause, and Del leads", () => {
    const named = (
      agentId: string,
      overrides: Partial<NablaEngineAgent> = {},
    ): NablaEngineAgent => ({
      ...writer,
      agentId,
      instanceId: NablaInstanceId.make(`nabla-${agentId}`),
      name: agentId,
      ...overrides,
    });
    const cases = [
      {
        agent: named("refused", { refusal: { code: "isolated_harness", message: "No." } }),
        word: "Off",
      },
      { agent: named("off", { enabled: false }), word: "Off" },
      { agent: named("unregistered"), word: "Not in Chat" },
      { agent: named("failing"), word: "Unavailable", status: { status: "error" as const } },
      { agent: named("limited"), word: "Limited", status: { status: "warning" as const } },
      {
        agent: named("waiting"),
        word: "Not ready",
        status: { availability: "unavailable" as const },
      },
      { agent: named("ready"), word: null, status: {} },
    ];
    const entries = deriveProviderInstanceEntries(
      cases.flatMap(({ agent, status }) =>
        status === undefined ? [] : [provider(agent.instanceId, "claudeAgent", status)],
      ),
    );
    const rows = (lockedProvider: ProviderDriverKind | null) =>
      modelPickerAgentItems({
        agents: cases.map(({ agent }) => agent),
        activeInstanceId: claudeAgent,
        instanceEntries: entries,
        modelOptionsByInstance: optionsOf(entries),
        lockedProvider,
      });
    expect(rows(null).map((item) => [item.name, item.nablaAgent.unavailableWord])).toEqual(
      cases.map(({ agent, word }) => [agent.name, word]),
    );
    // Each word comes with its full reason, which the row's tooltip and description carry.
    for (const item of rows(null)) {
      expect(item.nablaAgent.unavailableReason === null).toBe(
        item.nablaAgent.unavailableWord === null,
      );
    }
    // A thread locked to another provider.
    expect(rows(ProviderDriverKind.make("codex")).at(-1)?.nablaAgent.unavailableWord).toBe(
      "Locked",
    );

    // Del leads whatever order Nabla lists; the others keep theirs.
    const del = named("del", { builtIn: true, name: "Del" });
    expect(
      modelPickerAgentItems({
        agents: [reviewer, writer, del],
        activeInstanceId: claudeAgent,
        instanceEntries: entries,
        modelOptionsByInstance: optionsOf(entries),
        lockedProvider: null,
      }).map((item) => item.name),
    ).toEqual(["Del", "Code reviewer", "Writer"]);
  });

  it("keeps two agents Nabla refuses for sharing an instance id apart, each with its reason", () => {
    // `code.reviewer` and `code_reviewer` both map to nabla-code_reviewer (4.1 instance_conflict).
    const conflict = {
      code: "instance_conflict",
      message: "Another agent maps to the same chat instance id. Rename one of them.",
    };
    const dotted = { ...reviewer, agentId: "code.reviewer", name: "Dotted", refusal: conflict };
    const underscored = { ...reviewer, name: "Underscored", refusal: conflict };
    const entries = deriveProviderInstanceEntries([provider(claudeAgent, "claudeAgent")]);
    // A thread that ran on the instance before the clash: the first listed runs it.
    const items = modelPickerAgentItems({
      agents: [dotted, underscored, writer],
      activeInstanceId: reviewerId,
      instanceEntries: entries,
      modelOptionsByInstance: optionsOf(entries),
      lockedProvider: null,
    });
    const keys = items.map((item) => modelPickerModelKey(item.instanceId, item.slug));

    expect(new Set(keys).size).toBe(3);
    expect(items.map((item) => [item.name, item.nablaAgent.modelLabel])).toEqual([
      ["Dotted", "Sonnet 5.5"],
      ["Underscored", "Sonnet 5.5"],
      ["Writer", "Opus 5.5"],
    ]);
    expect(items.map((item) => item.nablaAgent.selected)).toEqual([true, false, false]);
    const reason = withAgentDisabledReasons(() => null, items);
    // Each row answers for itself, and a pick of either finds it disabled.
    expect(
      keys.map((key) => {
        const pick = parseModelPickerModelKey(key);
        return pick === null ? null : reason?.(pick.instanceId, pick.slug);
      }),
    ).toEqual([conflict.message, conflict.message, "Not available in chat yet."]);
  });

  it("picks a local model agent on its model's current address, and says when it isn't running", () => {
    const local = (agentId: string, model: string): NablaEngineAgent => ({
      ...writer,
      agentId,
      instanceId: NablaInstanceId.make(`nabla-${agentId}`),
      name: agentId,
      baseDriver: "localModel",
      model,
      allowedModels: [model],
      modelLabel: "Ticket sorter",
      effort: null,
    });
    const running = local("running", "ep_5555555555555555");
    const stopped = local("stopped", "ep_2222222222222222");
    const entries = deriveProviderInstanceEntries([
      provider(claudeAgent, "claudeAgent"),
      provider(running.instanceId, "localModel", {
        models: [
          {
            slug: "labs:ep_5555555555555555@r4",
            name: "Tickets",
            aliases: ["default", "ep_5555555555555555"],
            isCustom: false,
            isDefault: true,
            capabilities: null,
          },
        ],
      }),
      provider(stopped.instanceId, "localModel", {
        status: "error",
        message: "Its model isn't running.",
      }),
    ]);
    const items = modelPickerAgentItems({
      agents: [running, stopped],
      activeInstanceId: claudeAgent,
      instanceEntries: entries,
      modelOptionsByInstance: optionsOf(entries),
      lockedProvider: null,
    });
    const localModel = ProviderDriverKind.make("localModel");
    expect(
      items.map(({ slug, driverKind, nablaAgent }) => [
        slug,
        driverKind,
        nablaAgent.modelLabel,
        nablaAgent.unavailableWord,
        nablaAgent.unavailableReason,
      ]),
    ).toEqual([
      ["labs:ep_5555555555555555@r4", localModel, "Ticket sorter", null, null],
      [
        "ep_2222222222222222",
        localModel,
        "Ticket sorter",
        "Unavailable",
        "Unavailable. Its model isn't running.",
      ],
    ]);
  });

  it("names an agent's model by the modelLabel Nabla lists, else its short name, else the slug", () => {
    // Del: a Codex-based agent on a model the engine does not list (interface 11).
    const del: NablaEngineAgent = {
      ...writer,
      agentId: "del",
      instanceId: NablaInstanceId.make("nabla-del"),
      name: "Del",
      baseDriver: "codex",
      model: "openrouter-luna",
      allowedModels: ["openrouter-luna"],
      builtIn: true,
      refusal: { code: "key_missing", message: "Add your OpenRouter API key." },
    };
    const entries = deriveProviderInstanceEntries([
      provider(claudeAgent, "claudeAgent"),
      provider(reviewerId, "claudeAgent"),
    ]);
    const labels = (agents: ReadonlyArray<NablaEngineAgent>) =>
      modelPickerAgentItems({
        agents,
        activeInstanceId: claudeAgent,
        instanceEntries: entries,
        modelOptionsByInstance: optionsOf(entries),
        lockedProvider: null,
      }).map((item) => item.nablaAgent.modelLabel);

    // Without it (a Nabla that does not send it yet): the slug, and the engine's own name.
    expect(labels([del, reviewer])).toEqual(["openrouter-luna", "Sonnet 5.5"]);
    // With it, it names the row, for a model the engine lists too.
    expect(
      labels([
        { ...del, modelLabel: "Luna (OpenRouter)" },
        { ...reviewer, modelLabel: "Sonnet 5.5 (work)" },
      ]),
    ).toEqual(["Luna (OpenRouter)", "Sonnet 5.5 (work)"]);
    // Read defensively, with the contract's own check: anything the agent list would drop (not a
    // trimmed string of 1 to 60 characters, or one with a control or bidirectional mark).
    const bad: ReadonlyArray<unknown> = [
      "",
      " Luna",
      "Luna ",
      "x".repeat(61),
      "Lu\nna",
      "Lu‮na",
      7,
      null,
    ];
    for (const modelLabel of bad) {
      expect(labels([{ ...del, modelLabel } as unknown as NablaEngineAgent])).toEqual([
        "openrouter-luna",
      ]);
    }
    // 60 characters is the most, counted as characters, not UTF-16 units.
    expect(labels([{ ...del, modelLabel: "😀".repeat(60) }])).toEqual(["😀".repeat(60)]);

    // The label travels from Nabla's listing (4.1, decoded by the engine), through the snapshot
    // the server streams (`nabla.subscribeAgents`, encoded and decoded again), to the picker row.
    const wire: unknown = JSON.parse(
      JSON.stringify({
        revision: "r9",
        agents: [
          { ...del, modelLabel: "Luna (OpenRouter)" },
          { ...reviewer, modelLabel: "Son‮net" },
        ],
      }),
    );
    const streamed = decodeSnapshot(
      JSON.parse(JSON.stringify(encodeSnapshot(decodeListing(wire)))),
    );
    expect(streamed.agents[1]?.modelLabel).toBeNull();
    expect(labels(streamed.agents)).toEqual(["Luna (OpenRouter)", "Sonnet 5.5"]);
  });

  it("keeps agents out of the providers, the badges and model mentions", () => {
    expect(selectedAgent([reviewer], reviewerId)).toBe(reviewer);
    expect(selectedAgent([reviewer], claudeAgent)).toBeNull();

    const entries = [claudeAgent, reviewerId, codex, writerId].map((instanceId) => ({
      instanceId,
      driverKind: instanceId === codex ? ProviderDriverKind.make("codex") : claude,
      enabled: true,
    }));
    // The composer offers the Agents tab, so no agent is a provider there, not even the picked one.
    expect(modelPickerInstanceEntries(entries, null).map((entry) => entry.instanceId)).toEqual([
      claudeAgent,
      codex,
    ]);
    // A picker without the tab keeps the agent now picked in view.
    expect(
      modelPickerInstanceEntries(entries, reviewerId).map((entry) => entry.instanceId),
    ).toEqual([claudeAgent, reviewerId, codex]);
    // Hidden agents on the same driver do not badge the user's own Claude.
    expect(shouldShowInstanceBadge(entries[0]!, entries)).toBe(false);
    const ready = entries.map(
      (entry) =>
        ({
          ...entry,
          displayName: entry.instanceId,
          isAvailable: true,
          status: "ready",
        }) as unknown as ProviderInstanceEntry,
    );
    const sonnet = [{ slug: "claude-sonnet-5-5", name: "Claude Sonnet 5.5" }];
    expect(
      matchComposerModelItems({
        instanceEntries: ready,
        modelOptionsByInstance: new Map(entries.map((entry) => [entry.instanceId, sonnet])),
        query: "sonnet",
      }).map((item) => item.instanceId),
    ).toEqual([claudeAgent, codex]);
  });

  it("lists teams after the agents, with their size, and finds one by its lead", () => {
    const teamId = NablaInstanceId.make("nabla-team--review-team");
    const team: NablaEngineAgent = {
      ...reviewer,
      agentId: "team--review-team",
      instanceId: teamId,
      name: "Review team",
      description: "Writes and reviews a change",
      kind: "team",
      teamId: "review-team",
      memberCount: 3,
      leadName: "Code reviewer",
    };
    const entries = deriveProviderInstanceEntries([
      provider(claudeAgent, "claudeAgent"),
      provider(reviewerId, "claudeAgent"),
      provider(writerId, "claudeAgent"),
      provider(teamId, "claudeAgent"),
    ]);
    const items = modelPickerAgentItems({
      agents: [team, reviewer, writer],
      activeInstanceId: teamId,
      instanceEntries: entries,
      modelOptionsByInstance: optionsOf(entries),
      lockedProvider: null,
    });
    expect(items.map((item) => item.name)).toEqual(["Code reviewer", "Writer", "Review team"]);
    const picked = items.at(-1)!;
    expect([picked.slug, picked.nablaAgent.selected, picked.nablaAgent.unavailableWord]).toEqual([
      "claude-sonnet-5-5",
      true,
      null,
    ]);
    // On hover: who answers and how the team works, each only when Nabla says so.
    const hint = (agent: NablaEngineAgent, leadName?: string) => teamHint({ agent, leadName });
    expect(hint({ ...team, mode: "dynamic" }, picked.nablaAgent.leadName)).toBe(
      "Code reviewer answers · Dynamic",
    );
    expect(hint({ ...team, mode: "workflow" })).toBe("Workflow");
    expect(hint(team, "Code reviewer")).toBe("Code reviewer answers");
    expect([hint(team), hint(reviewer)]).toEqual([null, null]);
    expect(agentSelection(team)).toEqual({ instanceId: teamId, model: "claude-sonnet-5-5" });
    expect(searchModelPickerAgents(items, "code reviewer").map((item) => item.name)).toEqual([
      "Code reviewer",
      "Review team",
    ]);
    expect([
      teamSize(team),
      teamSize({ ...team, memberCount: 1 }),
      // A count Nabla could not send.
      teamSize({ ...team, memberCount: null }),
      teamSize(reviewer),
    ]).toEqual(["3 agents", "1 agent", null, null]);

    // Agents and teams stand apart, each under its own heading.
    const headings = (query: string) => {
      const shown = searchModelPickerAgents(items, query);
      return [...agentSectionHeadings(shown, items)].map(([item, heading]) => [item.name, heading]);
    };
    expect(headings("")).toEqual([
      ["Code reviewer", { label: "Agents", count: 2, follows: false }],
      ["Review team", { label: "Teams", count: 1, follows: true }],
    ]);
    // The section with the best match leads a search, so Enter picks that match.
    expect(headings("review team")).toEqual([
      ["Review team", { label: "Teams", count: 1, follows: false }],
    ]);
    expect(headings("review")).toEqual([
      ["Review team", { label: "Teams", count: 1, follows: false }],
      ["Code reviewer", { label: "Agents", count: 1, follows: true }],
    ]);
    // Without a team listed the tab is agents only, as its rail button says.
    expect(agentSectionHeadings(items.slice(0, 2), items.slice(0, 2)).size).toBe(0);
  });

  it("searches the tab by name and description, and lets an agent's own reason lead", () => {
    const entries = deriveProviderInstanceEntries([
      provider(claudeAgent, "claudeAgent"),
      provider(reviewerId, "claudeAgent"),
      provider(writerId, "claudeAgent"),
    ]);
    const items = modelPickerAgentItems({
      agents: [reviewer, writer],
      activeInstanceId: claudeAgent,
      instanceEntries: entries,
      modelOptionsByInstance: optionsOf(entries),
      lockedProvider: null,
    });
    const names = (query: string) => searchModelPickerAgents(items, query).map((item) => item.name);
    expect(names("")).toEqual(["Code reviewer", "Writer"]);
    expect(names("writ")).toEqual(["Writer"]);
    expect(names("release notes")).toEqual(["Writer"]);
    // Not by base model: every agent here runs on Claude.
    expect(names("claude")).toEqual([]);

    const blocked = (_instanceId: ProviderInstanceId, model: string) =>
      model === "claude-opus-5-5" ? "Start a new thread to use this model." : null;
    const refused = withAgentDisabledReasons(blocked, [
      { ...items[0]!, nablaAgent: { ...items[0]!.nablaAgent, unavailableReason: "Refused." } },
      items[1]!,
    ]);
    expect(refused?.(reviewerId, "claude-sonnet-5-5")).toBe("Refused.");
    expect(refused?.(writerId, "claude-opus-5-5")).toBe("Start a new thread to use this model.");
    expect(refused?.(claudeAgent, "claude-sonnet-5-5")).toBeNull();
    // A picker without the tab keeps its own reasons; with it, an agent no row shows yet (Nabla's
    // list has not arrived) offers no model, since a pick would run it without its settings.
    expect(withAgentDisabledReasons(blocked, undefined)).toBe(blocked);
    const unlisted = withAgentDisabledReasons(blocked, []);
    expect(unlisted?.(reviewerId, "claude-sonnet-5-5")).toBe("Not available in chat yet.");
    expect(unlisted?.(claudeAgent, "claude-opus-5-5")).toBe(
      "Start a new thread to use this model.",
    );
  });
});

describe("A chat whose agent runs on another model now", () => {
  const moved = [provider(reviewerId, "claudeAgent"), provider(codex, "codex")];
  const own = {
    instanceId: reviewerId,
    model: "claude-sonnet-5-5",
    options: [
      { id: "effort", value: "high" },
      { id: "fastMode", value: false },
    ],
  };
  const former = {
    instanceId: reviewerId,
    model: "gpt-6.2-sol",
    options: [{ id: "reasoningEffort", value: "xhigh" }],
  };

  it("goes on with the agent's own model and effort", () => {
    expect(agentSelectionNow(former, [reviewer], moved)).toEqual(own);
    // Also when only its model changed: the instance still lists the former one.
    const other = { instanceId: reviewerId, model: "claude-opus-5-5" };
    expect(agentSelectionNow(other, [reviewer], moved)).toEqual(own);

    const draft = { activeProvider: null, modelSelectionByProvider: { [reviewerId]: former } };
    expect(agentDraftNow(draft, [reviewer], moved)).toEqual({
      activeProvider: null,
      modelSelectionByProvider: { [reviewerId]: own },
    });
  });

  it("leaves every other selection as it is", () => {
    // The person's own level for this chat stays while the model is the agent's.
    const low = { ...own, options: [{ id: "effort", value: "low" }] };
    expect(agentSelectionNow(low, [reviewer], moved)).toBe(low);
    expect(agentSelectionNow(null, [reviewer], moved)).toBeNull();
    const basic = { instanceId: codex, model: "gpt-6.2-sol" };
    expect(agentSelectionNow(basic, [reviewer], moved)).toBe(basic);
    // The engine has not moved the agent's instance yet, or does not list it.
    expect(agentSelectionNow(former, [reviewer], [provider(reviewerId, "codex")])).toBe(former);
    expect(agentSelectionNow(former, [reviewer], [])).toBe(former);
    expect(agentSelectionNow(former, [], moved)).toBe(former);

    const draft = { modelSelectionByProvider: { [reviewerId]: low, [codex]: basic } };
    expect(agentDraftNow(draft, [reviewer], moved)).toBe(draft);
  });
});

describe("Picking an agent", () => {
  it("selects its bound model, else its instance's default, with its effort and standard speed", () => {
    // Agent Hub's open-agent request reads the bound model as a selection too.
    expect(agentSelection(reviewer)).toEqual({
      instanceId: reviewerId,
      model: "claude-sonnet-5-5",
    });
    expect(agentSelection(writer)).toEqual({ instanceId: writerId, model: "" });

    const [entry] = deriveProviderInstanceEntries([provider(writerId, "claudeAgent")]);
    const options = entry!.models;
    const agentOptions = [
      { id: "effort", value: "high" },
      { id: "fastMode", value: false },
    ];
    expect(agentPickSelection(reviewer, entry!, options)).toEqual({
      model: "claude-sonnet-5-5",
      modelOptions: agentOptions,
    });
    // No model: the instance's default stands in before the options are read, so the effort holds.
    expect(agentPickSelection(writer, entry!, options)).toEqual({
      model: "claude-opus-5-5",
      modelOptions: agentOptions,
    });
    expect(
      agentPickSelection({ ...writer, model: "Claude Sonnet 5.5" }, entry!, options).model,
    ).toBe("claude-sonnet-5-5");
    expect(agentPickSelection({ ...writer, model: "claude-retired" }, entry!, options).model).toBe(
      "claude-opus-5-5",
    );
  });

  it("writes the agent's effort as its model's level and locks the levels while it is picked", () => {
    const level = (id: string, label: string, isDefault?: boolean) => ({
      id,
      label,
      ...(isDefault ? { isDefault } : {}),
    });
    const claudeOptions: ReadonlyArray<ProviderOptionDescriptor> = [
      { type: "boolean", id: "fastMode", label: "Fast mode" },
      {
        type: "select",
        id: "effort",
        label: "Effort",
        options: [level("low", "Low"), level("high", "High", true), level("ultrathink", "Ultra")],
        promptInjectedValues: ["ultrathink"],
      },
    ];
    // An agent always runs at standard speed: Fast mode off.
    const standard = { id: "fastMode", value: false };
    expect(agentModelOptions(reviewer, claudeOptions)).toEqual([
      { id: "effort", value: "high" },
      standard,
    ]);
    // Codex names its level reasoningEffort, and its speed a service tier: standard is `default`.
    const codexOptions: ReadonlyArray<ProviderOptionDescriptor> = [
      {
        type: "select",
        id: "reasoningEffort",
        label: "Reasoning",
        options: [level("high", "High")],
      },
      {
        type: "select",
        id: "serviceTier",
        label: "Service Tier",
        options: [level("default", "Standard"), level("fast", "Fast", true)],
        currentValue: "fast",
      },
    ];
    expect(agentModelOptions(reviewer, codexOptions)).toEqual([
      { id: "reasoningEffort", value: "high" },
      { id: "serviceTier", value: "default" },
    ]);
    // No effort, a level the model does not offer, or a prompt-only one: the model's default.
    expect(agentModelOptions({ ...reviewer, effort: null }, claudeOptions)).toEqual([standard]);
    expect(agentModelOptions({ ...reviewer, effort: "max" }, claudeOptions)).toEqual([standard]);
    expect(agentModelOptions({ ...reviewer, effort: "ultrathink" }, claudeOptions)).toEqual([
      standard,
    ]);
    expect(agentModelOptions(reviewer, [])).toEqual([]);

    // A pick made before the speed was pinned still shows, and sends, standard speed.
    const stored = [
      { id: "reasoningEffort", value: "high" },
      { id: "serviceTier", value: "fast" },
    ];
    expect(withAgentSpeed(stored, codexOptions, reviewer)).toEqual([
      { id: "reasoningEffort", value: "high" },
      { id: "serviceTier", value: "default" },
    ]);
    expect(withAgentSpeed(undefined, codexOptions, reviewer)).toEqual([
      { id: "serviceTier", value: "default" },
    ]);
    expect(withAgentSpeed(stored, codexOptions, null)).toBe(stored);

    // Specialized agents let the user change effort, while fixed built-in Del stays locked;
    // speed stays locked for every specialized agent.
    const del: NablaEngineAgent = {
      ...reviewer,
      agentId: "del",
      instanceId: NablaInstanceId.make("nabla-del"),
      name: "Del",
      builtIn: true,
    };
    expect(agentEffortLock(reviewer)).toBeNull();
    expect(agentEffortLock(writer)).toBeNull();
    expect(agentEffortLock(del)).toBe("Set by Del");
    expect(agentEffortLock(null)).toBeNull();

    expect(agentSpeedLock(reviewer)).toBe("Set by Code reviewer");
    expect(agentSpeedLock(writer)).toBe("Set by Writer");
    expect(agentSpeedLock(del)).toBe("Set by Del");
    expect(agentSpeedLock(null)).toBeNull();
  });

  it("clamps the mode to the agent's ceiling, below any administrator's", () => {
    expect(clampRuntimeModeToAgent("full-access", reviewer, ALL_MODES)).toBe("auto-accept-edits");
    expect(clampRuntimeModeToAgent("approval-required", reviewer, ALL_MODES)).toBe(
      "approval-required",
    );
    expect(clampRuntimeModeToAgent("full-access", writer, ALL_MODES)).toBe("full-access");

    const ceiling = withAgentModeCeiling(undefined, reviewer);
    expect(managedRuntimeModeDenial(ceiling, "full-access")).toBe(
      "Code reviewer limits threads to Auto-accept edits.",
    );
    expect(managedRuntimeModeDenial(ceiling, "auto-accept-edits")).toBeUndefined();
    const strict: ManagedPolicySummary = {
      organization: "Example Corp",
      lockedSettings: ["defaultRuntimeMode"],
      limits: { maxRuntimeMode: "approval-required" },
    };
    expect(withAgentModeCeiling(strict, reviewer)).toBe(strict);
    expect(
      withAgentModeCeiling({ ...strict, limits: { maxRuntimeMode: "full-access" } }, reviewer),
    ).toEqual({
      organization: "Code reviewer",
      lockedSettings: ["defaultRuntimeMode"],
      limits: { maxRuntimeMode: "auto-accept-edits" },
    });
    expect(withAgentModeCeiling(strict, writer)).toBe(strict);
    expect(withAgentModeCeiling(strict, null)).toBe(strict);
  });

  it("remembers the mode from before the first agent and restores it on a basic model", () => {
    const modes = (input: {
      from: ProviderInstanceId;
      to: NablaEngineAgent | null;
      runtimeMode: RuntimeMode;
      remembered?: RuntimeMode;
    }) =>
      agentPickModes({
        ...input,
        runtimeModes: ALL_MODES,
        remembered: input.remembered,
        defaultRuntimeMode: "auto",
      });
    // Onto an agent from a basic model: the mode it left is remembered, and lowered to the ceiling.
    expect(modes({ from: claudeAgent, to: reviewer, runtimeMode: "full-access" })).toEqual({
      runtimeMode: "auto-accept-edits",
      remembered: "full-access",
    });
    // On to another agent: the memory stays, and the new ceiling applies.
    expect(
      modes({
        from: reviewerId,
        to: { ...writer, runtimeModeCeiling: "approval-required" },
        runtimeMode: "auto-accept-edits",
        remembered: "full-access",
      }),
    ).toEqual({ runtimeMode: "approval-required", remembered: "full-access" });
    // Back on a basic model: the remembered mode returns and is forgotten.
    expect(
      modes({
        from: writerId,
        to: null,
        runtimeMode: "approval-required",
        remembered: "full-access",
      }),
    ).toEqual({ runtimeMode: "full-access", remembered: undefined });
    // Nothing remembered (after a reload, or a draft Nabla opened on the agent): the default mode.
    expect(modes({ from: reviewerId, to: null, runtimeMode: "approval-required" })).toEqual({
      runtimeMode: "auto",
      remembered: undefined,
    });
    // Between basic models nothing changes.
    expect(
      modes({ from: claudeAgent, to: null, runtimeMode: "full-access", remembered: "auto" }),
    ).toEqual({ runtimeMode: "full-access", remembered: "auto" });
  });
});
