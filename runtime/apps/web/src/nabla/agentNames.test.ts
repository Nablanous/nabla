import { resolveModelSwitchChange } from "@nabla-engine/client-runtime/handoff";
import {
  EnvironmentId,
  NablaEngineAgent,
  NablaInstanceId,
  ProviderDriverKind,
  ProviderInstanceId,
  RunId,
  type ModelSelection,
  type OrchestrationV2ModelSwitch,
  type ProviderOptionDescriptor,
  type ServerProvider,
} from "@nabla-engine/contracts";
import * as Schema from "effect/Schema";
import { describe, expect, it } from "vite-plus/test";

import { NO_PROVIDER_MODEL_SELECTION } from "../providerInstances";
import {
  nablaAgentIdentity,
  nablaChatAgent,
  nablaAgentLook,
  nablaAgentNameForInstance,
  nablaAgentSwitchLabel,
  nablaDraftAgent,
  nablaFormerProvider,
  nablaGoneAgentModelName,
  nablaHandoffEndpoints,
  nablaMovedModelSwitch,
  nablaMoveLabel,
  nablaRowLines,
  nablaRowTeam,
  nablaRowTitle,
  nablaTeamLead,
  nablaThreadAgent,
  nablaThreadAgentName,
} from "./agentNames";
import { unlistedModelLabel } from "./unlistedModel";

const decodeAgent = Schema.decodeSync(NablaEngineAgent);
const CODEX = ProviderDriverKind.make("codex");
const CLAUDE = ProviderDriverKind.make("claudeAgent");
const codex = ProviderInstanceId.make("codex");
const reviewerId = NablaInstanceId.make("nabla-m2_codex_reviewer");
const goneId = NablaInstanceId.make("nabla-gone_reviewer");
const STUDIO = EnvironmentId.make("studio");
const deletedId = NablaInstanceId.make("nabla-deleted_writer");

const agent = (
  instanceId: NablaInstanceId,
  name: string,
  overrides: Partial<NablaEngineAgent> = {},
): NablaEngineAgent => ({
  agentId: instanceId.slice("nabla-".length),
  instanceId,
  name,
  description: "",
  accentColor: null,
  baseDriver: "codex",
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
  ...overrides,
});
const reviewer = agent(reviewerId, "M2 Codex Reviewer");
// Turned off in Agent Hub: the registry removed its instance, the agent list still holds it.
const gone = agent(goneId, "  Gone reviewer ", { baseDriver: "claudeAgent", enabled: false });
const agents = [reviewer, gone];
const reviewerEntry = { displayName: "M2 Codex Reviewer", driverKind: CODEX };
const entries = new Map([[reviewerId as string, reviewerEntry]]);
/** An agent whose face is not known: an older engine's row, or no row at all. */
const faceless = { kind: "agent", profileIcon: null, profileColor: null, profileHead: null };

describe("agent names (interface 12c)", () => {
  it("names an agent by its entry, then the agent list, then its id, and a basic instance never", () => {
    expect(nablaAgentNameForInstance(codex, { displayName: "Codex" }, agents)).toBeNull();
    // A rename reaches the registered entry first, so the entry wins over the list.
    const renamed = { displayName: "Strict reviewer" };
    expect(nablaAgentNameForInstance(reviewerId, renamed, agents)).toBe("Strict reviewer");
    expect(nablaAgentNameForInstance(goneId, undefined, agents)).toBe("Gone reviewer");
    // Deleted from Nabla: only the id is left, which reads as words without its `nabla-` prefix.
    expect(nablaAgentNameForInstance(deletedId, null, agents)).toBe("Deleted writer");
    expect(nablaAgentNameForInstance(deletedId, undefined)).toBe("Deleted writer");
    for (const id of ["nabla-team--shop_check", "nabla-squad--shop_check"]) {
      expect(nablaAgentNameForInstance(NablaInstanceId.make(id), null, agents)).toBe("Shop check");
    }
  });

  it("gives the placeholder of a draft without an agent no name", () => {
    const { instanceId } = NO_PROVIDER_MODEL_SELECTION;
    expect(nablaAgentNameForInstance(instanceId, null, agents)).toBeNull();
    expect(nablaAgentIdentity(instanceId, null, agents)).toBeNull();
  });

  it("keeps the base model's logo once the instance is gone, and never guesses one", () => {
    expect(nablaAgentIdentity(reviewerId, reviewerEntry, [])).toEqual({
      ...faceless,
      agentId: "m2_codex_reviewer",
      name: "M2 Codex Reviewer",
      driverKind: CODEX,
    });
    expect(nablaAgentIdentity(goneId, undefined, agents)).toEqual({
      ...faceless,
      agentId: "gone_reviewer",
      name: "Gone reviewer",
      driverKind: CLAUDE,
    });
    for (const baseDriver of ["claudeAgent", "codex", "antigravity", "localModel", "acpRegistry"]) {
      const stopped = agent(goneId, "Gone reviewer", { baseDriver, enabled: false });
      expect(nablaAgentIdentity(goneId, undefined, [stopped])?.driverKind).toBe(baseDriver);
    }
    // Another base arrives refused and never ran here; its logo would be an unknown driver's.
    const refusal = { code: "unsupported_base", message: "This agent's base cannot run here." };
    for (const baseDriver of ["gemini", null]) {
      const refused = agent(goneId, "Gone reviewer", { baseDriver, refusal });
      expect(nablaAgentIdentity(goneId, undefined, [refused])?.driverKind).toBeNull();
    }
    expect(nablaAgentIdentity(deletedId, undefined, agents)).toEqual({
      ...faceless,
      agentId: "deleted_writer",
      name: "Deleted writer",
      driverKind: null,
    });
    const codexEntry = { displayName: "Codex", driverKind: CODEX };
    expect(nablaAgentIdentity(codex, codexEntry, agents)).toBeNull();
  });

  it("knows which coding agent Nabla starts for an agent, since they share one driver", () => {
    const onDeepSeek = agent(reviewerId, "Reviewer", { baseDriver: "acpRegistry", harness: "dsh" });
    expect(nablaAgentIdentity(reviewerId, undefined, [onDeepSeek])).toEqual({
      ...faceless,
      agentId: "m2_codex_reviewer",
      name: "Reviewer",
      driverKind: "acpRegistry",
      harness: "dsh",
    });
  });

  it("carries the faces of a team's picture, for a computer that has no such team", () => {
    const crew = agent(reviewerId, "Crew", {
      kind: "team",
      teamId: "crew",
      faces: [
        { agentId: "codex", harness: "codex" },
        {
          agentId: "reviewer",
          profile_icon: "review",
          profile_color: "teal",
          profile_head: "twin",
        },
      ],
    });
    expect(nablaAgentIdentity(reviewerId, null, [crew], STUDIO)).toMatchObject({
      kind: "team",
      teamId: "crew",
      faces: [
        {
          agentId: "codex",
          driver: "codex",
          profileIcon: null,
          profileColor: null,
          profileHead: null,
        },
        {
          agentId: "reviewer",
          driver: null,
          profileIcon: "review",
          profileColor: "teal",
          profileHead: "twin",
        },
      ],
    });
  });

  it("carries the face Nabla picked, also by a name this build does not know", () => {
    const row = {
      ...reviewer,
      profile_icon: "telescope",
      profile_color: "teal",
      profile_head: "jar",
      // The closed keys beside them read as null for a name outside their lists.
      profileIcon: "telescope",
      profileColor: "teal",
    };
    const decoded = decodeAgent(row);
    expect(nablaAgentIdentity(reviewerId, reviewerEntry, [decoded])).toMatchObject({
      agentId: "m2_codex_reviewer",
      profileIcon: "telescope",
      profileColor: "teal",
      profileHead: "jar",
    });
    // An older engine sends the closed keys alone and no head; an agent with a photo has none.
    const older = agent(reviewerId, "Reviewer", { profileIcon: "chart", profileColor: "green" });
    expect(nablaAgentLook(older)).toEqual({
      profileIcon: "chart",
      profileColor: "green",
      profileHead: null,
    });
    expect(nablaAgentLook(reviewer)).toEqual({
      profileIcon: null,
      profileColor: null,
      profileHead: null,
    });
  });

  it("tells a team and Del from an agent with a face", () => {
    const team = agent(NablaInstanceId.make("nabla-team--parser"), "Parser team", {
      kind: "team",
      teamId: "parser",
    });
    expect(nablaAgentIdentity(team.instanceId, undefined, [team])).toMatchObject({
      kind: "team",
      teamId: "parser",
    });
    // Teams saved under the older name keep their threads, whose instance the list no longer has.
    const renamed = NablaInstanceId.make("nabla-squad--parser");
    expect(nablaAgentIdentity(renamed, undefined, [team])).toMatchObject({
      name: "Parser team",
      kind: "team",
      teamId: "parser",
    });
    const del = agent(NablaInstanceId.make("nabla-del"), "Del", { builtIn: true });
    expect(nablaAgentIdentity(del.instanceId, undefined, [del])?.kind).toBe("del");
    expect(nablaAgentIdentity(del.instanceId, undefined, [])?.kind).toBe("del");
  });

  it("shows the unique lead's face in chat without changing the team instance", () => {
    const team = agent(NablaInstanceId.make("nabla-team--app"), "Nabla App", {
      kind: "team",
      teamId: "app",
      leadName: "Nabla App Lead",
    });
    const lead = agent(NablaInstanceId.make("nabla-app_lead"), "Nabla App Lead", {
      baseDriver: "claudeAgent",
      profile_icon: "code",
      profile_color: "violet",
    });
    const twin = agent(NablaInstanceId.make("nabla-twin"), lead.name);
    const listed = [team, lead];
    expect(nablaChatAgent(team.instanceId, null, listed)).toMatchObject({
      name: lead.name,
      agentId: lead.agentId,
      teamName: team.name,
      driverKind: CLAUDE,
      profileIcon: "code",
      profileColor: "violet",
      kind: "agent",
    });
    expect(nablaAgentIdentity(team.instanceId, null, listed)?.kind).toBe("team");
    for (const agents of [[team], [...listed, twin]]) {
      expect(nablaChatAgent(team.instanceId, null, agents)).toMatchObject({
        kind: "team",
        name: team.name,
      });
    }
    expect(nablaChatAgent(lead.instanceId, null, listed)).toEqual(
      nablaAgentIdentity(lead.instanceId, null, listed),
    );
    expect(nablaChatAgent(codex, null, listed)).toBeNull();
  });

  it("knows the agent that speaks for a team, unless two go by that name", () => {
    const team = agent(NablaInstanceId.make("nabla-team--parser"), "Parser team", {
      kind: "team",
      teamId: "parser",
      leadName: "Parser lead",
    });
    const lead = agent(NablaInstanceId.make("nabla-parser_lead"), "Parser lead", {
      baseDriver: "claudeAgent",
    });
    expect(nablaTeamLead(team, [team, reviewer, lead])).toMatchObject({
      agentId: "parser_lead",
      name: "Parser lead",
      kind: "agent",
      driverKind: CLAUDE,
    });
    const twin = agent(NablaInstanceId.make("nabla-other_lead"), "Parser lead");
    const older = agent(team.instanceId, team.name, { kind: "team", teamId: "parser" });
    // A team may go by its lead's name; an older engine's row names no lead.
    const namesake = agent(NablaInstanceId.make("nabla-team--x"), "Parser lead", { kind: "team" });
    expect(nablaTeamLead(team, [team, namesake, lead])?.agentId).toBe("parser_lead");
    // On another computer, both are that computer's.
    const chat = nablaChatAgent(team.instanceId, undefined, [team, lead], STUDIO);
    expect(chat).toMatchObject({ name: "Parser lead", teamName: "Parser team" });
    expect(chat?.environmentId).toBe(STUDIO);
    for (const listed of [[team], [team, lead, twin], [older, lead], []]) {
      expect(nablaTeamLead(team, listed)).toBeNull();
    }
  });

  it("says a row's title and team only where the agent's name has not said them", () => {
    const lead = "Nabla Engine Lead";
    expect(nablaRowTitle("Nabla Engine", lead)).toBeNull();
    expect(nablaRowTitle(" nabla engine lead ", lead)).toBeNull();
    for (const title of ["Nabla Website", "Nabla Engine release", "Nabla Eng", "Engine", "엔진"]) {
      expect(nablaRowTitle(title, lead)).toBe(title);
    }
    expect(nablaRowTeam("Nabla App", "Nabla Website", "Nabla App Lead")).toBeNull();
    expect(nablaRowTeam("Launch crew", "Launch crew", "Editor")).toBeNull();
    expect(nablaRowTeam("Launch crew", "Make the film", "Editor")).toBe("Launch crew");
    expect(nablaRowTeam(undefined, "Make the film", "Editor")).toBeNull();
    expect([nablaRowLines(true, true), nablaRowLines(false, true)]).toEqual([
      {},
      { "data-nabla-two-lines": "" },
    ]);
    expect(nablaRowLines(false, false)).toEqual({ "data-nabla-one-line": "" });
  });

  it("names the agent on a thread's current instance and the agent a draft picked", () => {
    const thread = (
      instanceId: ProviderInstanceId,
      history: ReadonlyArray<ProviderInstanceId>,
    ) => ({
      environmentId: STUDIO,
      providerInstanceHistory: history,
      modelSelection: { instanceId, model: "gpt-5.5" },
      runtime: null,
    });
    expect(nablaThreadAgent(thread(reviewerId, [codex]), entries, agents)).toMatchObject({
      name: "M2 Codex Reviewer",
      driverKind: CODEX,
      environmentId: STUDIO,
    });
    expect(nablaThreadAgent(thread(goneId, []), entries, agents)?.name).toBe("Gone reviewer");
    // Handed off from the agent to a basic instance: the row shows the basic instance.
    expect(nablaThreadAgent(thread(codex, [reviewerId]), entries, agents)).toBeNull();
    // The accessible name's reading of the same agent.
    expect(nablaThreadAgentName(thread(goneId, []), entries, agents)).toBe("Gone reviewer");
    expect(nablaThreadAgentName(thread(codex, [reviewerId]), entries, agents)).toBeUndefined();

    const picked = { [reviewerId]: { instanceId: reviewerId, model: "gpt-5.5" } };
    const draft = (
      activeProvider: ProviderInstanceId | null,
      picks: Partial<Record<ProviderInstanceId, ModelSelection>>,
    ) => nablaDraftAgent({ activeProvider, modelSelectionByProvider: picks }, entries, agents);
    expect(draft(reviewerId, picked)).toMatchObject({
      name: "M2 Codex Reviewer",
      driverKind: CODEX,
    });
    // Without a pick under its active instance, the composer runs the thread's own selection.
    expect(draft(reviewerId, {})).toBeNull();
    expect(draft(null, picked)).toBeNull();
  });

  it("names a gone agent's model as its base's default instance does, listed or not", () => {
    const codexEntries = [{ instanceId: codex, models: provider(codex).models }];
    const goneOnCodex = { driverKind: CODEX };
    expect(nablaGoneAgentModelName(goneOnCodex, "gpt-5.5", codexEntries)).toBe("GPT-5.5");
    // A model the base does not list, a base without its default instance, no known base.
    expect(nablaGoneAgentModelName(goneOnCodex, "gpt-6", codexEntries)).toBe("GPT-6");
    const goneOnClaude = { driverKind: CLAUDE };
    expect(nablaGoneAgentModelName(goneOnClaude, "claude-opus-5-6", codexEntries)).toBe("Opus 5.6");
    const deleted = { driverKind: null };
    expect(nablaGoneAgentModelName(deleted, "gpt-5.5", codexEntries)).toBe("GPT-5.5");
    const labs = "labs:ep_1111111111111111@r1";
    expect(nablaGoneAgentModelName(deleted, labs, codexEntries)).toBe("Nabla Labs model");
  });
});

const effort: ProviderOptionDescriptor = {
  id: "reasoningEffort",
  label: "Reasoning",
  type: "select",
  options: [
    { id: "medium", label: "Medium", isDefault: true },
    { id: "high", label: "High" },
  ],
};
const provider = (instanceId: ProviderInstanceId, displayName?: string): ServerProvider => ({
  instanceId,
  driver: CODEX,
  ...(displayName === undefined ? {} : { displayName }),
  enabled: true,
  installed: true,
  version: "1.0.0",
  status: "ready",
  auth: { status: "authenticated" },
  checkedAt: "2026-11-18T00:00:00.000Z",
  models: [
    { slug: "gpt-5.5", name: "GPT-5.5" },
    { slug: "gpt-5.4", name: "GPT-5.4" },
  ].map((model) => ({
    ...model,
    isCustom: false,
    capabilities: { optionDescriptors: [effort] },
  })),
  slashCommands: [],
  skills: [],
});
const providers = [provider(codex), provider(reviewerId, "M2 Codex Reviewer")];
const switchLabel = (modelSwitch: OrchestrationV2ModelSwitch) =>
  nablaAgentSwitchLabel(
    modelSwitch,
    providers,
    agents,
    resolveModelSwitchChange(modelSwitch, providers),
  );

describe("model switch rows (interface 12c)", () => {
  const onCodex = { instanceId: codex, model: "gpt-5.5" };
  const onReviewer = { instanceId: reviewerId, model: "gpt-5.5" };

  it("shows a switch to or from an agent, also one that changed only the instance", () => {
    // upstream's own row leaves this one out: neither the model nor the effort changed.
    expect(resolveModelSwitchChange({ from: onCodex, to: onReviewer }, providers)).toBeNull();
    expect(switchLabel({ from: onCodex, to: onReviewer })).toBe("GPT-5.5 → M2 Codex Reviewer");
    expect(switchLabel({ from: onReviewer, to: onCodex })).toBe("M2 Codex Reviewer → GPT-5.5");
    // The agent side reads as the agent whatever model it runs.
    expect(switchLabel({ from: onCodex, to: { ...onReviewer, model: "gpt-5.4" } })).toBe(
      "GPT-5.5 → M2 Codex Reviewer",
    );
    expect(switchLabel({ from: onReviewer, to: { instanceId: goneId, model: "gpt-5.5" } })).toBe(
      "M2 Codex Reviewer → Gone reviewer",
    );
  });

  it("adds each side's effort only when the effort changed", () => {
    const highOnCodex = { ...onCodex, options: [{ id: "reasoningEffort", value: "high" }] };
    expect(switchLabel({ from: highOnCodex, to: onReviewer })).toBe(
      "GPT-5.5 High → M2 Codex Reviewer Medium",
    );
  });

  it("leaves a switch with no agent, or within one agent, to Nabla's row", () => {
    const onPersonal = { instanceId: ProviderInstanceId.make("codex_personal"), model: "gpt-5.5" };
    expect(switchLabel({ from: onCodex, to: onPersonal })).toBeNull();
    expect(switchLabel({ from: onReviewer, to: { ...onReviewer, model: "gpt-5.4" } })).toBeNull();
  });
});

describe("an agent that moved to another company (Nabla D848)", () => {
  const formerly: ServerProvider = {
    ...provider(codex),
    models: [
      {
        slug: "gpt-6",
        name: "GPT-6",
        isCustom: false,
        capabilities: { optionDescriptors: [effort] },
      },
    ],
  };
  const now = [formerly, provider(reviewerId, "M2 Codex Reviewer")];
  const on = (model: string, instanceId: ProviderInstanceId = reviewerId) => ({
    instanceId,
    model,
  });

  it("finds who ran a model that its own instance no longer lists", () => {
    expect(nablaFormerProvider(now, on("gpt-6"))?.instanceId).toBe(codex);
    expect(nablaFormerProvider(now, on("gpt-5.5"))).toBeUndefined();
    expect(nablaFormerProvider(now, on("gpt-6", codex))).toBeUndefined();
    expect(nablaFormerProvider([formerly], on("gpt-6"))).toBeUndefined();
  });

  it("reads the former side of a model switch where that model is listed", () => {
    const options = [{ id: "reasoningEffort", value: "high" }];
    const change = { from: { ...on("gpt-6"), options }, to: on("gpt-5.5") };
    const moved = nablaMovedModelSwitch(change, now);
    expect(moved).toEqual({ from: { ...on("gpt-6", codex), options }, to: on("gpt-5.5") });
    expect(resolveModelSwitchChange(moved, now)?.effort).toEqual({ from: "High", to: "Medium" });
    const toCodex = { ...change, to: on("gpt-6", codex) };
    expect(nablaMovedModelSwitch(toCodex, now)).toBe(toCodex);
  });

  it("names the models of a handoff within one agent", () => {
    const label = (from: ReadonlyArray<ReturnType<typeof on>>, to: ReturnType<typeof on>) =>
      nablaMoveLabel({ from, to }, now);
    expect(label([on("gpt-6")], on("gpt-5.5"))).toBe("GPT-6 → GPT-5.5");
    // A first turn that failed after the move left its own model among the former ones.
    expect(label([on("gpt-6"), on("gpt-5.5")], on("gpt-5.5"))).toBe("GPT-6 → GPT-5.5");
    expect(label([on("left-the-catalog")], on("gpt-5.5"))).toBe("left-the-catalog → GPT-5.5");
    expect(label([on("gpt-5.5")], on("gpt-5.5"))).toBe("");
    expect(label([on("gpt-6"), on("gpt-6", codex)], on("gpt-5.5"))).toBeNull();
    expect(label([on("gpt-6", codex)], on("gpt-6", codex))).toBeNull();
    expect(label([], on("gpt-5.5"))).toBeNull();
  });

  it("goes over from the one model the agent ran last", () => {
    const run = (
      ordinal: number,
      model: string,
      instanceId = reviewerId as ProviderInstanceId,
    ) => ({
      id: RunId.make(`run-${ordinal}`),
      ordinal,
      providerInstanceId: instanceId,
      modelSelection: on(model, instanceId),
    });
    const handoff = (
      former: ReadonlyArray<ReturnType<typeof on>>,
      runs: ReturnType<typeof run>[],
    ) =>
      nablaHandoffEndpoints(
        {
          runId: RunId.make("run-4"),
          fromModelSelections: former,
          fromProviderInstanceIds: [...new Set(former.map(({ instanceId }) => instanceId))],
          toModel: "gpt-5.5",
          toProviderInstanceId: reviewerId,
        },
        runs,
      ).from;
    const both = [on("gpt-6"), on("claude-opus")];
    const now = run(4, "gpt-5.5");
    expect(handoff(both, [run(1, "gpt-6"), run(2, "claude-opus"), run(3, "gpt-6"), now])).toEqual([
      on("gpt-6"),
    ]);
    // Runs that are not loaded cannot say which came last.
    expect(handoff(both, [now])).toEqual(both);
    const fromCodex = [on("gpt-6", codex), on("gpt-6")];
    expect(handoff(fromCodex, [run(3, "gpt-6"), now])).toEqual(fromCodex);
  });
});

describe("unlistedModelLabel", () => {
  it.each([
    ["deepseek-official/deepseek-v4-pro", "DeepSeek V4 Pro"],
    ["deepseek-official/deepseek-flash", "DeepSeek Flash"],
    ["deepseek-v4-pro", "DeepSeek V4 Pro"],
  ])("names a model of DeepSeek Harness as people do: %s", (model, name) => {
    expect(unlistedModelLabel(model, ProviderDriverKind.make("acpRegistry"))).toBe(name);
  });
});
