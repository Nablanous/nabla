import {
  NablaInstanceId,
  ProviderDriverKind,
  ProviderInstanceId,
  type ServerProvider,
} from "@nabla-engine/contracts";
import { DEFAULT_UNIFIED_SETTINGS, type UnifiedSettings } from "@nabla-engine/contracts/settings";
import { describe, expect, it } from "vite-plus/test";

import { resolveDefaultModelSettingsPresentation } from "../components/settings/ProjectDefaultsSettings.logic";
import { providerInstanceEntriesFor } from "../providerInstances";
import { modelPickerInstanceEntries } from "./agentPicker.logic";

const reviewerId = NablaInstanceId.make("nabla-code_reviewer");

const provider = (instanceId: string, driver: string, model: string): ServerProvider => ({
  instanceId: ProviderInstanceId.make(instanceId),
  driver: ProviderDriverKind.make(driver),
  enabled: true,
  installed: true,
  version: null,
  status: "ready",
  auth: { status: "authenticated" },
  checkedAt: "2026-01-01T00:00:00.000Z",
  models: [{ slug: model, name: model, isCustom: false, isDefault: true, capabilities: {} }],
  slashCommands: [],
  skills: [],
});

const providers = [
  provider("codex", "codex", "gpt-5.6"),
  provider("claudeAgent", "claudeAgent", "claude-opus-4-8"),
  provider(reviewerId, "claudeAgent", "claude-sonnet-5-5"),
];

const present = (defaultModelSelection: UnifiedSettings["defaultModelSelection"]) => {
  const settings: UnifiedSettings = {
    ...DEFAULT_UNIFIED_SETTINGS,
    defaultModelSelection,
    // The engine's agent registry registers each agent as an enabled provider instance.
    providerInstances: {
      [reviewerId]: { driver: ProviderDriverKind.make("claudeAgent"), enabled: true },
    },
  };
  const entries = providerInstanceEntriesFor(providers, settings, null);
  return {
    entries,
    presentation: resolveDefaultModelSettingsPresentation({
      entries,
      providers,
      settings,
      projectId: null,
    }),
  };
};

describe("The default model setting and Nabla agents", () => {
  it("ignores a stored default that names an agent and offers no agent to pick", () => {
    const automatic = present(null).presentation;
    // An older build, the settings file or an MCP project update can store one.
    const { entries, presentation } = present({
      instanceId: reviewerId,
      model: "claude-sonnet-5-5",
    });

    expect(presentation.selection).toEqual(automatic.selection);
    expect(presentation.selection?.instanceId).toBe("claudeAgent");
    expect(presentation.providerNote).toBe(
      "New threads never start on an agent, so they ignore this saved default.",
    );
    // The picker shows only basic instances while the shown selection is basic.
    expect(
      modelPickerInstanceEntries(entries, presentation.selection?.instanceId ?? null).map(
        (entry) => entry.instanceId,
      ),
    ).toEqual(["codex", "claudeAgent"]);
  });

  it("keeps a basic stored default as Nabla shows it", () => {
    const saved = { instanceId: ProviderInstanceId.make("codex"), model: "gpt-5.6" };
    expect(present(saved).presentation).toEqual({ selection: saved, providerNote: null });
  });
});
