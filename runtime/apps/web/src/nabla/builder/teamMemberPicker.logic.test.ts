import {
  NablaInstanceId,
  ProviderDriverKind,
  ProviderInstanceId,
  type NablaEngineAgent,
  type NablaInstalledAgent,
} from "@nabla-engine/contracts";
import { describe, expect, it } from "vite-plus/test";

import type { BuilderBase } from "./builderHost";
import {
  agentPickKey,
  buildTeamPickerCandidates,
  choicePickKey,
  extractTeamPickerSelection,
  formatTeamPickerReply,
  groupTeamPickerCandidates,
  leadPickKey,
  parseTeamPickerReply,
  toggleTeamPickerAgent,
  toggleTeamPickerChoice,
  toggleTeamPickerLead,
} from "./teamMemberPicker.logic";

const specialized = (
  agentId: string,
  name: string,
  extra: Partial<NablaEngineAgent> = {},
): NablaEngineAgent => ({
  agentId,
  instanceId: NablaInstanceId.make(`nabla-${agentId}`),
  name,
  description: `${name} description`,
  accentColor: "#7c5cff",
  baseDriver: "claudeAgent",
  homePath: null,
  model: "claude-sonnet-4-6",
  modelLabel: "Claude Sonnet 4.6",
  allowedModels: ["claude-sonnet-4-6"],
  effort: "high",
  runtimeModeCeiling: "auto-accept-edits",
  delegatable: true,
  enabled: true,
  builtIn: false,
  revision: 1,
  refusal: null,
  ...extra,
});

const installed = (
  agentId: string,
  name: string,
  extra: Partial<NablaInstalledAgent> = {},
): NablaInstalledAgent => ({
  agentId,
  name,
  instanceId: ProviderInstanceId.make("claudeAgent"),
  driver: ProviderDriverKind.make("claudeAgent"),
  refusal: null,
  ...extra,
});

const base = (id: string, name: string, extra: Partial<BuilderBase> = {}): BuilderBase => ({
  id,
  name,
  driver: "codex",
  kind: "engine",
  provider: "codex",
  ready: true,
  models: [{ id: "gpt-5.4", name: "GPT-5.4" }],
  ...extra,
});

describe("teamMemberPicker.logic", () => {
  it("leaves out DeepSeek and the agents on it, which only a person gives work in Chat", () => {
    const acp = { driver: ProviderDriverKind.make("acpRegistry"), refusal: null };
    const instanceId = ProviderInstanceId.make("hub-deepseek");
    const onDeepSeek = { baseDriver: "acpRegistry", harness: "dsh", delegatable: false };
    const candidates = buildTeamPickerCandidates(
      [
        specialized("writer", "Writer"),
        specialized("thinker", "Thinker", onDeepSeek),
        specialized("closed", "Closed", { ...onDeepSeek, enabled: false }),
      ],
      [
        installed("claude", "Claude Code"),
        installed("deepseek", "DeepSeek", { ...acp, instanceId }),
      ],
      // The page also lists it before the engine does.
      [
        base("codex", "Codex"),
        base("dsh", "DeepSeek", { driver: "acpRegistry", personOnly: true }),
      ],
      () => "",
    );
    expect(candidates.map(({ name }) => name)).toEqual(["Writer", "Claude Code", "Codex"]);
  });

  it("lists specialized agents first, then ready base providers, excluding teams, Del, refused, and API rows", () => {
    const candidates = buildTeamPickerCandidates(
      [
        specialized("code_reviewer", "Code reviewer"),
        specialized("del", "Del"),
        specialized("squad--alpha", "Alpha team", { kind: "team" } as Partial<NablaEngineAgent>),
      ],
      [
        installed("claude", "Claude Code"),
        installed("broken", "Broken CLI", {
          refusal: { code: "not_installed", message: "missing" },
        }),
        installed("code_reviewer", "Duplicate"),
      ],
      [
        base("codex", "Codex"),
        base("claude", "Claude duplicate"),
        base("disabled_cli", "Disabled", { disabled: true }),
        base("openai-api", "OpenAI", { kind: "api" }),
      ],
      (_driver, model) => model ?? "Default",
    );

    expect(candidates.map((candidate) => [candidate.id, candidate.kind])).toEqual([
      ["code_reviewer", "specialized"],
      ["claude", "base"],
      ["codex", "base"],
    ]);

    const grouped = groupTeamPickerCandidates(candidates);
    expect(grouped.specialized.map((c) => c.id)).toEqual(["code_reviewer"]);
    expect(grouped.providers.map((c) => c.id)).toEqual(["claude", "codex"]);
  });

  it("offers only agents the engine lets into a team, and says which can only lead", () => {
    const refusal = (code: string) => ({ refusal: { code, message: code } });
    const candidates = buildTeamPickerCandidates(
      [
        specialized("ready", "Ready"),
        specialized("alone", "Alone", { delegatable: false }),
        specialized("closed", "Closed", { enabled: false, ...refusal("disabled") }),
        specialized("api", "API", {
          baseDriver: null,
          delegatable: false,
          ...refusal("no_engine"),
        }),
        specialized("off", "Off", refusal("disabled")),
        specialized("gone", "Gone", refusal("not_installed")),
        specialized("signed_out", "Signed out", refusal("signed_out")),
        specialized("helper", "Helper", { builtIn: true }),
      ],
      [
        installed("claude", "Claude Code", refusal("account_unverified")),
        installed("gemini", "Gemini CLI", refusal("signed_out")),
      ],
      null,
      (_driver, model) => model ?? "Default",
    );
    expect(candidates.map(({ id, leadsOnly }) => [id, leadsOnly === true])).toEqual([
      ["ready", false],
      ["alone", false],
      ["closed", true],
      ["api", false],
      ["claude", false],
    ]);
  });

  it("keeps a specialized agent's face for the icon Agent Hub draws", () => {
    const saved = { profile_icon: "compass", profile_color: "blue", profile_head: "helmet" };
    const candidates = buildTeamPickerCandidates(
      [specialized("cad_agent", "Cad agent", saved)],
      [installed("claude", "Claude Code")],
      null,
      (_driver, model) => model ?? "Default",
    );
    expect(candidates[0]).toMatchObject({
      profileIcon: "compass",
      profileColor: "blue",
      profileHead: "helmet",
    });
  });

  it("toggles members, keeps at most one lead, clears lead when unchecked, and round-trips reply text", () => {
    const candidates = buildTeamPickerCandidates(
      [specialized("code_reviewer", "Code reviewer"), specialized("qa_bot", "QA Bot")],
      [installed("claude", "Claude Code")],
      null,
      (_driver, model) => model ?? "Default",
    );
    const choices = ["Create new specialized agents"];

    let picked: ReadonlySet<string> = new Set();
    picked = toggleTeamPickerAgent(picked, "code_reviewer", true);
    picked = toggleTeamPickerAgent(picked, "claude", true);
    picked = toggleTeamPickerLead(picked, "claude");
    picked = toggleTeamPickerChoice(picked, "Create new specialized agents");

    const reply = formatTeamPickerReply(candidates, choices, picked);
    expect(reply).toBe(
      "Members: Code reviewer (code_reviewer), Claude Code (claude) · Lead: Claude Code (claude) · Also: Create new specialized agents",
    );

    const parsed = parseTeamPickerReply(reply, candidates, choices);
    expect(extractTeamPickerSelection(parsed)).toEqual({
      agentIds: new Set(["code_reviewer", "claude"]),
      leadId: "claude",
      choiceLabels: new Set(["Create new specialized agents"]),
    });

    // Switching lead replaces the old lead; unchecking the lead clears lead status.
    picked = toggleTeamPickerLead(picked, "qa_bot");
    expect(extractTeamPickerSelection(picked).leadId).toBe("qa_bot");
    expect(picked.has(agentPickKey("qa_bot"))).toBe(true);
    expect(picked.has(leadPickKey("claude"))).toBe(false);

    picked = toggleTeamPickerAgent(picked, "qa_bot", true);
    expect(extractTeamPickerSelection(picked).leadId).toBe(null);
    expect(picked.has(choicePickKey("Create new specialized agents"))).toBe(true);
  });

  it("supports single-select mode and extra-choice-only replies", () => {
    const candidates = buildTeamPickerCandidates(
      [specialized("reviewer", "Reviewer"), specialized("writer", "Writer")],
      [],
      null,
      (_driver, model) => model ?? "Default",
    );
    const choices = ["Create new specialized agents"];

    let picked = toggleTeamPickerAgent(new Set(), "reviewer", false);
    picked = toggleTeamPickerAgent(picked, "writer", false);
    expect(extractTeamPickerSelection(picked).agentIds).toEqual(new Set(["writer"]));

    const onlyChoice = toggleTeamPickerChoice(new Set(), "Create new specialized agents");
    const reply = formatTeamPickerReply(candidates, choices, onlyChoice);
    expect(reply).toBe("Create new specialized agents");
    expect(extractTeamPickerSelection(parseTeamPickerReply(reply, candidates, choices))).toEqual({
      agentIds: new Set(),
      leadId: null,
      choiceLabels: new Set(["Create new specialized agents"]),
    });
  });
});
