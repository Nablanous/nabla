import {
  DEFAULT_MODEL_BY_PROVIDER,
  DEFAULT_SERVER_SETTINGS,
  ProviderDriverKind,
  ProviderInstanceId,
  type ServerProvider,
} from "@nabla-engine/contracts";
import { describe, expect, it } from "vite-plus/test";

import { resolveComposerProviderSelection } from "../components/ChatView.logic";
import {
  deriveProviderInstanceEntries,
  resolveProjectDefaultProviderModelSelection,
} from "../providerInstances";

const provider = (
  driver: string,
  instanceId: string = driver,
  overrides: Partial<ServerProvider> = {},
): ServerProvider => ({
  driver: ProviderDriverKind.make(driver),
  instanceId: ProviderInstanceId.make(instanceId),
  enabled: true,
  installed: true,
  status: "ready",
  auth: { status: "authenticated" },
  version: null,
  checkedAt: "2026-11-17T00:00:00.000Z",
  models: [],
  slashCommands: [],
  skills: [],
  ...overrides,
});
const notInstalled = { installed: false, status: "error" } as const;

// Nabla registers its agents as enabled provider instances.
const settings = {
  ...DEFAULT_SERVER_SETTINGS,
  providerInstances: {
    [ProviderInstanceId.make("nabla-code_reviewer")]: {
      driver: ProviderDriverKind.make("claudeAgent"),
      enabled: true,
      config: {},
    },
    [ProviderInstanceId.make("nabla-builder")]: {
      driver: ProviderDriverKind.make("codex"),
      enabled: true,
      config: {},
    },
  },
};

// What a new thread with no remembered pick and no project default starts on.
const newThreadDefault = (providers: ReadonlyArray<ServerProvider>) => ({
  project: resolveProjectDefaultProviderModelSelection(providers, settings, null),
  composer:
    resolveComposerProviderSelection({
      entries: deriveProviderInstanceEntries(providers),
      candidateInstanceIds: [null],
      lockedProvider: null,
      lockedInstanceId: null,
    }).selectedProviderEntry?.instanceId ?? null,
});

describe("The engine's default for a new thread", () => {
  it("is Claude on its default model when Claude can run, ahead of Nabla's order", () => {
    // The server lists Codex first, as upstream orders its drivers.
    expect(newThreadDefault([provider("codex"), provider("claudeAgent")])).toEqual({
      project: {
        instanceId: "claudeAgent",
        model: DEFAULT_MODEL_BY_PROVIDER[ProviderDriverKind.make("claudeAgent")],
      },
      composer: "claudeAgent",
    });
  });

  it("follows Nabla's order when Claude is not installed", () => {
    expect(
      newThreadDefault([provider("codex"), provider("claudeAgent", "claudeAgent", notInstalled)]),
    ).toEqual({
      project: {
        instanceId: "codex",
        model: DEFAULT_MODEL_BY_PROVIDER[ProviderDriverKind.make("codex")],
      },
      composer: "codex",
    });
  });

  it("never lands on a specialized agent, even one that can run where no basic one can", () => {
    const providers = [
      provider("codex", "codex", notInstalled),
      provider("claudeAgent", "claudeAgent", notInstalled),
      provider("claudeAgent", "nabla-code_reviewer"),
      provider("codex", "nabla-builder"),
    ];
    expect(newThreadDefault(providers)).toEqual({ project: null, composer: null });
  });

  it("keeps a remembered pick", () => {
    expect(
      resolveComposerProviderSelection({
        entries: deriveProviderInstanceEntries([provider("codex"), provider("claudeAgent")]),
        candidateInstanceIds: [ProviderInstanceId.make("codex")],
        lockedProvider: null,
        lockedInstanceId: null,
      }).selectedProviderEntry?.instanceId,
    ).toBe("codex");
  });
});
