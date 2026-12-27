import { scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import {
  EnvironmentId,
  NablaInstanceId,
  ProviderDriverKind,
  ProviderInstanceId,
  ThreadId,
} from "@nabla-engine/contracts";
import { beforeEach, describe, expect, it } from "vite-plus/test";

import { partializeComposerDraftStoreState, useComposerDraftStore } from "../composerDraftStore";
import { resolveNewThreadModelSelectionOverride } from "../lib/chatThreadActions";

const environmentId = EnvironmentId.make("environment-local");
const claudeDriver = ProviderDriverKind.make("claudeAgent");
const claude = {
  instanceId: ProviderInstanceId.make("claudeAgent"),
  model: "claude-opus-5-5",
  options: [{ id: "effort", value: "high" }],
};
const reviewer = {
  instanceId: NablaInstanceId.make("nabla-code_reviewer"),
  model: "claude-sonnet-5-5",
};

const resetStore = () =>
  useComposerDraftStore.setState({
    draftsByThreadKey: {},
    draftThreadsByThreadKey: {},
    logicalProjectDraftThreadKeyByLogicalProjectKey: {},
    stickyModelSelectionByProvider: {},
    stickyOptionsByModelByProvider: {},
    stickyActiveProvider: null,
  });

describe("New drafts and Nabla agents", () => {
  beforeEach(resetStore);

  it("never carry an agent over from the thread a new draft starts beside", () => {
    const override = (input: {
      readonly projectDefaultSelection?: typeof reviewer | typeof claude | null;
      readonly carrySelection?: typeof reviewer | typeof claude | null;
    }) =>
      resolveNewThreadModelSelectionOverride({
        projectDefaultSelection: input.projectDefaultSelection ?? null,
        carrySelection: input.carrySelection ?? null,
        carrySourceDraftId: null,
        destinationDraftId: "draft-new",
      });

    expect(override({ carrySelection: claude })).toEqual(claude);
    expect(override({ carrySelection: reviewer })).toBeNull();
    // A project default that names an agent counts no more than a carried one.
    expect(override({ projectDefaultSelection: reviewer, carrySelection: claude })).toEqual(claude);
  });

  it("start a new draft on the last basic pick, never on a picked agent", () => {
    const store = useComposerDraftStore.getState();
    const agentThread = scopeThreadRef(environmentId, ThreadId.make("thread-agent"));
    const newDraft = scopeThreadRef(environmentId, ThreadId.make("thread-new"));

    store.setStickyModelSelection(claude);
    store.setStickyModelSelection(reviewer);
    // Traits changed while the agent is picked stay with that composer, not the memory.
    store.setProviderModelOptions(agentThread, claudeDriver, [{ id: "effort", value: "low" }], {
      instanceId: reviewer.instanceId,
      model: reviewer.model,
      persistSticky: true,
    });

    const state = useComposerDraftStore.getState();
    expect(state.stickyActiveProvider).toBe(claude.instanceId);
    expect(state.stickyModelSelectionByProvider).toEqual({ [claude.instanceId]: claude });
    expect(state.stickyOptionsByModelByProvider[reviewer.instanceId]).toBeUndefined();

    store.applyStickyState(newDraft);
    expect(useComposerDraftStore.getState().getComposerDraft(newDraft)?.activeProvider).toBe(
      claude.instanceId,
    );
    // The agent's own composer keeps its agent.
    expect(useComposerDraftStore.getState().getComposerDraft(agentThread)?.activeProvider).toBe(
      reviewer.instanceId,
    );
  });

  it("forget an agent that a stored sticky pick from before still names", () => {
    useComposerDraftStore.setState({
      stickyModelSelectionByProvider: {
        [claude.instanceId]: claude,
        [reviewer.instanceId]: reviewer,
      },
      stickyOptionsByModelByProvider: {
        [reviewer.instanceId]: { [reviewer.model]: [{ id: "effort", value: "high" }] },
      },
      stickyActiveProvider: reviewer.instanceId,
    });
    const merge = useComposerDraftStore.persist.getOptions().merge!;
    const hydrated = merge(
      JSON.parse(
        JSON.stringify(partializeComposerDraftStoreState(useComposerDraftStore.getState())),
      ),
      useComposerDraftStore.getInitialState(),
    );

    expect(hydrated.stickyActiveProvider).toBeNull();
    expect(hydrated.stickyModelSelectionByProvider).toEqual({ [claude.instanceId]: claude });
    expect(hydrated.stickyOptionsByModelByProvider[reviewer.instanceId]).toBeUndefined();
  });
});
