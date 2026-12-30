import "~/index.css";

import {
  NablaInstanceId,
  ProviderDriverKind,
  ProviderInstanceId,
  type NablaEngineAgent,
  type ProviderOptionSelection,
  type RuntimeMode,
  type ServerProvider,
} from "@nabla-engine/contracts";
import { compileResolvedKeybindingsConfig } from "@nabla-engine/shared/keybindings";
import { createModelCapabilities } from "@nabla-engine/shared/model";
import { useState } from "react";
import { expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { makeTestNablaHost } from "../../test/nablaHost";
import { render } from "../../test/render";
import { ProviderModelPicker } from "../components/chat/ProviderModelPicker";
import { deriveProviderInstanceEntries } from "../providerInstances";
import { setNablaHost } from "./native/host";
import { useNablaAgentPick } from "./useNablaAgentPick";

const claudeAgent = ProviderInstanceId.make("claudeAgent");
const codex = ProviderInstanceId.make("codex");

// A plan agent: Nabla's plan and research ceilings read as `approval-required` (interface 4.1).
const reviewer: NablaEngineAgent = {
  agentId: "code_reviewer",
  instanceId: NablaInstanceId.make("nabla-code_reviewer"),
  name: "Code reviewer",
  description: "Reviews diffs for correctness",
  accentColor: null,
  baseDriver: "claudeAgent",
  homePath: null,
  model: "claude-sonnet-5-5",
  allowedModels: [],
  effort: null,
  runtimeModeCeiling: "approval-required",
  delegatable: false,
  enabled: true,
  builtIn: false,
  revision: 1,
  refusal: null,
};
// No model of its own: it runs on its instance's default, at its own effort.
const writer: NablaEngineAgent = {
  ...reviewer,
  agentId: "writer",
  instanceId: NablaInstanceId.make("nabla-writer"),
  name: "Writer",
  description: "Drafts release notes",
  model: null,
  effort: "high",
  runtimeModeCeiling: "auto",
};
const translator: NablaEngineAgent = {
  ...reviewer,
  agentId: "translator",
  instanceId: NablaInstanceId.make("nabla-translator"),
  name: "Translator",
  description: "Translates the docs",
  enabled: false,
  refusal: {
    code: "disabled",
    message: "Turn on Use in chat for this agent in Agent Hub to use it in chat.",
  },
};
// `release.notes` and `release_notes` map to one instance id, so Nabla refuses both (4.1).
const clash = {
  code: "instance_conflict",
  message: "Another agent maps to the same chat instance id. Rename one of them.",
};
const notesWriter: NablaEngineAgent = {
  ...reviewer,
  agentId: "release.notes",
  instanceId: NablaInstanceId.make("nabla-release_notes"),
  name: "Notes writer",
  description: "Drafts the changelog",
  refusal: clash,
};
const notesEditor: NablaEngineAgent = {
  ...notesWriter,
  agentId: "release_notes",
  name: "Notes editor",
  description: "Edits the changelog",
};
const AGENTS = [reviewer, writer, translator, notesWriter, notesEditor];
const del: NablaEngineAgent = {
  ...reviewer,
  agentId: "del",
  instanceId: NablaInstanceId.make("nabla-del"),
  name: "Del",
  description: "Design single agents, multi-agent workflows and scheduled routines",
  baseDriver: "codex",
  model: "gpt-5.5",
  builtIn: true,
};

const crew: NablaEngineAgent = {
  ...reviewer,
  agentId: "team--launch",
  instanceId: NablaInstanceId.make("nabla-team--launch"),
  name: "Launch crew",
  description: "Ships a release",
  kind: "team",
  teamId: "launch",
  memberCount: 3,
  leadName: "Writer",
};

const effort = createModelCapabilities({
  optionDescriptors: [
    { type: "boolean", id: "fastMode", label: "Fast mode" },
    {
      type: "select",
      id: "effort",
      label: "Effort",
      options: [
        { id: "low", label: "Low" },
        { id: "high", label: "High" },
      ],
    },
  ],
});
const claudeModels = [
  { slug: "claude-opus-5-5", name: "Claude Opus 5.5", isCustom: false, isDefault: true },
  { slug: "claude-sonnet-5-5", name: "Claude Sonnet 5.5", isCustom: false },
].map((model) => ({ ...model, capabilities: effort }));

const provider = (
  instanceId: ProviderInstanceId,
  driver: string,
  displayName: string,
  models: ServerProvider["models"],
): ServerProvider => ({
  instanceId,
  driver: ProviderDriverKind.make(driver),
  displayName,
  enabled: true,
  installed: true,
  version: null,
  status: "ready",
  auth: { status: "authenticated" },
  checkedAt: "2026-01-01T00:00:00.000Z",
  models,
  slashCommands: [],
  skills: [],
});
// The engine registers an agent as an instance of its base driver; the translator is not.
const entries = deriveProviderInstanceEntries([
  provider(claudeAgent, "claudeAgent", "Claude", claudeModels),
  provider(codex, "codex", "Codex", [
    { slug: "gpt-5.5", name: "GPT-5.5", isCustom: false, capabilities: null },
  ]),
  provider(reviewer.instanceId, "claudeAgent", reviewer.name, claudeModels),
  provider(writer.instanceId, "claudeAgent", writer.name, claudeModels),
  provider(crew.instanceId, "claudeAgent", crew.name, claudeModels),
]);
const options = new Map(entries.map((entry) => [entry.instanceId, entry.models]));
const MODES: ReadonlyArray<RuntimeMode> = [
  "approval-required",
  "auto-accept-edits",
  "auto",
  "full-access",
];
const opus = { instanceId: claudeAgent, model: "claude-opus-5-5" };
const standard = { id: "fastMode", value: false };

type Call =
  | readonly ["select", ProviderInstanceId, string, ReadonlyArray<ProviderOptionSelection>?]
  | readonly ["mode", RuntimeMode];

/** The composer's model picker in a composer that applies what it asks for, as ChatView does. */
function Composer(props: {
  readonly composerKey: string;
  readonly selection: { readonly instanceId: ProviderInstanceId; readonly model: string };
  readonly runtimeMode: RuntimeMode;
  readonly calls: Call[];
  /** Instances the composer refuses, as a started thread does another provider. */
  readonly refuse?: ReadonlyArray<ProviderInstanceId>;
  readonly agents?: ReadonlyArray<NablaEngineAgent>;
}) {
  const [selection, setSelection] = useState(props.selection);
  const [runtimeMode, setRuntimeMode] = useState(props.runtimeMode);
  const pick = useNablaAgentPick({
    composerKey: props.composerKey,
    agents: props.agents ?? AGENTS,
    selectedInstanceId: selection.instanceId,
    instanceEntries: entries,
    modelOptionsByInstance: options,
    runtimeMode,
    runtimeModes: MODES,
    defaultRuntimeMode: "auto-accept-edits",
    onProviderModelSelect: (instanceId, model, pickOptions) => {
      props.calls.push(
        pickOptions?.modelOptions === undefined
          ? ["select", instanceId, model]
          : ["select", instanceId, model, pickOptions.modelOptions],
      );
      if (props.refuse?.includes(instanceId)) return false;
      setSelection({ instanceId, model });
      return true;
    },
    onRuntimeModeChange: (mode) => {
      props.calls.push(["mode", mode]);
      setRuntimeMode(mode);
    },
  });
  return (
    <ProviderModelPicker
      environmentId={null}
      activeInstanceId={selection.instanceId}
      model={selection.model}
      lockedProvider={null}
      instanceEntries={entries}
      modelOptionsByInstance={options}
      keybindings={compileResolvedKeybindingsConfig([
        {
          key: "mod+shift+arrowup", // gitleaks:allow keyboard shortcut binding
          command: "modelPicker.previousProvider",
          when: "modelPickerOpen",
        },
      ])}
      nablaAgents={props.agents ?? AGENTS}
      onInstanceModelChange={pick}
      // Docked, as in the composer: the picker stays open after a pick.
      effortColumn={<div />}
    />
  );
}

async function pickAgent(name: string) {
  await page.getByRole("button", { name: "Agents" }).click();
  await page.getByRole("option", { name: new RegExp(`^${name}`) }).click();
}

async function pickModel(provider: string, name: string) {
  await page.getByRole("button", { name: provider, exact: true }).click();
  await page.getByRole("option", { name: new RegExp(`^${name}`) }).click();
}

it("lists the agents on a tab after Favorites, disables one that cannot run, and searches them", async () => {
  await using _screen = await render(
    <Composer composerKey="composer-tab" selection={opus} runtimeMode="auto" calls={[]} />,
  );
  using _platform = vi.spyOn(navigator, "platform", "get").mockReturnValue("Linux x86_64");
  await page.getByRole("button", { name: "Claude Opus 5.5" }).click();

  // No agent is a provider: the Nabla mark's tab follows Favorites.
  const rail = () =>
    Array.from(
      document.querySelectorAll<HTMLElement>(
        "[data-model-picker-sidebar] [data-model-picker-provider]",
      ),
      (item) => item.dataset.modelPickerProvider,
    );
  expect(rail()).toEqual(["favorites", "nabla:agents", "claudeAgent", "codex"]);
  const agentsTab = page.getByRole("button", { name: "Agents" });
  await expect.element(agentsTab).toHaveAttribute("aria-pressed", "false");
  await userEvent.keyboard("{Control>}{Shift>}{ArrowUp}{/Shift}{/Control}");
  await expect.element(agentsTab).toHaveAttribute("aria-pressed", "true");

  await expect.element(page.getByRole("option", { name: /^Code reviewer/ })).toBeVisible();
  await expect.element(page.getByRole("option", { name: /^Writer/ })).toBeVisible();
  // One line per agent: no description; one that cannot run ends with a short word, and its
  // full reason is the row's description (and tooltip), not a line under its name.
  const translatorRow = page.getByRole("option", { name: /^Translator/ });
  await expect.element(translatorRow).toHaveAttribute("aria-disabled", "true");
  await expect.element(translatorRow).not.toMatchTextContent("Translates the docs");
  await expect.element(translatorRow).toMatchTextContent(/,Off/);
  await expect
    .element(translatorRow)
    .toHaveAccessibleDescription(
      "Turn on Use in chat for this agent in Agent Hub to use it in chat.",
    );
  // Two agents refused for sharing an instance id are two rows, so the person sees which clash.
  for (const [name, description] of [
    ["Notes writer", "Drafts the changelog"],
    ["Notes editor", "Edits the changelog"],
  ] as const) {
    const row = page.getByRole("option", { name: new RegExp(`^${name}`) });
    await expect.element(row).not.toMatchTextContent(description);
    await expect.element(row).toMatchTextContent(/,Off/);
    await expect.element(row).toHaveAccessibleDescription(clash.message);
    await expect.element(row).toHaveAttribute("aria-disabled", "true");
  }
  // The base model's name, and no favorite star.
  await expect
    .element(page.getByRole("option", { name: /^Writer/ }))
    .toMatchTextContent("Opus 5.5");
  expect(
    document.querySelector('[data-model-picker-content] [aria-label="Add to favorites"]'),
  ).toBe(null);

  // Without a team the tab is agents only, and names no section.
  expect(document.querySelector("[data-nabla-agent-section]")).toBeNull();

  // Left from the empty search reaches the tab's own button.
  const search = page.getByPlaceholder("Search agents...");
  await expect.element(search).toHaveFocus();
  await userEvent.keyboard("{ArrowLeft}");
  await expect.element(agentsTab).toHaveFocus();

  await search.fill("diffs");
  await expect.element(page.getByRole("option", { name: /^Code reviewer/ })).toBeVisible();
  await expect.element(page.getByRole("option", { name: /^Writer/ })).not.toBeInTheDocument();
  await search.fill("nothing like it");
  await expect.element(page.getByText("No agents found")).toBeVisible();
});

it("shows Del, then a custom agent, without Del's description", async () => {
  await using _screen = await render(
    <Composer
      composerKey="composer-del-directory"
      selection={{ instanceId: reviewer.instanceId, model: "claude-sonnet-5-5" }}
      runtimeMode="approval-required"
      calls={[]}
      agents={[reviewer, del]}
    />,
  );
  await page.getByRole("button", { name: "Code reviewer, Claude Sonnet 5.5" }).click();
  const row = (name: string) => page.getByRole("option", { name: new RegExp(`^${name}`) });
  await expect.element(row("Del")).toBeVisible();
  // Del leads whatever order Nabla lists, then the custom agents.
  const options = () =>
    Array.from(document.querySelectorAll<HTMLElement>('[role="option"]'), (option) =>
      option.textContent?.trim(),
    );
  expect(options()[0]).toMatch(/^Del/);
  expect(options()[1]).toMatch(/^Code reviewer/);
  await expect.element(row("Del")).not.toMatchTextContent(del.description);
  await expect.element(row("Code reviewer")).not.toMatchTextContent(reviewer.description);
  await expect.element(row("Code reviewer")).toMatchTextContent("Sonnet 5.5");
});

it("shows teams under their own heading, apart from the agents, also in a search", async () => {
  using stack = new DisposableStack();
  setNablaHost(null);
  stack.defer(() => setNablaHost(null));
  const calls: Call[] = [];
  await using _screen = await render(
    <Composer
      composerKey="composer-teams"
      selection={opus}
      runtimeMode="full-access"
      calls={calls}
      agents={[crew, reviewer, writer]}
    />,
  );
  await page.getByRole("button", { name: "Claude Opus 5.5" }).click();
  await page.getByRole("button", { name: "Agents" }).click();
  // A team tells its size, not the one model its lead runs on.
  const team = page.getByRole("option", { name: /^Team: Launch crew/ });
  await expect.element(team.getByText("Writer answers")).toBeVisible();
  await expect.element(team).toMatchTextContent("3 agents");
  await expect.element(team).not.toMatchTextContent("Sonnet 5.5");
  // What the list reads as, top to bottom.
  const list = () =>
    Array.from(
      document.querySelectorAll<HTMLElement>(
        "[data-model-picker-content] :is([data-nabla-agent-section], [role='option'])",
      ),
      (item) =>
        item.dataset.nablaAgentSection === undefined
          ? item.textContent.split(",")[0]
          : `# ${item.textContent}`,
    );
  expect(list()).toEqual(["# Agents2", "Code reviewer", "Writer", "# Teams1", "Team: Launch crew"]);

  // The headings are not rows: the arrow keys go from the last agent to the first team.
  const search = page.getByPlaceholder("Search agents...");
  await expect.element(search).toHaveFocus();
  await search.fill("writer");
  await vi.waitFor(() =>
    expect(list()).toEqual(["# Agents1", "Writer", "# Teams1", "Team: Launch crew"]),
  );
  await userEvent.keyboard("{ArrowDown}");
  await expect.element(team).toHaveAttribute("data-highlighted");
  await userEvent.keyboard("{Enter}");
  await vi.waitFor(() =>
    expect(calls[0]).toEqual(["select", crew.instanceId, "claude-sonnet-5-5", [standard]]),
  );
});

it("draws a team with the icon Agent Hub gives it", async () => {
  using stack = new DisposableStack();
  stack.defer(() => setNablaHost(null));
  setNablaHost(
    makeTestNablaHost({
      views: {
        inbox: () => null,
        tasks: () => null,
        team: null,
        teamIcon: ({ teamId, size }) => <i data-testid="hub-team-icon">{`${teamId} ${size}`}</i>,
      },
    }),
  );
  await using _screen = await render(
    <Composer
      composerKey="composer-team-icon"
      selection={opus}
      runtimeMode="full-access"
      calls={[]}
      agents={[reviewer, crew]}
    />,
  );
  await page.getByRole("button", { name: "Claude Opus 5.5" }).click();
  await page.getByRole("button", { name: "Agents" }).click();
  await expect.element(page.getByTestId("hub-team-icon")).toHaveTextContent("launch 24");
  expect(document.querySelectorAll('[data-testid="hub-team-icon"]')).toHaveLength(1);
});

it("a basic model leaves the agent for the mode from before it, and an agent pick clamps again", async () => {
  const calls: Call[] = [];
  await using _screen = await render(
    <Composer
      composerKey="composer-leave"
      selection={opus}
      runtimeMode="full-access"
      calls={calls}
    />,
  );
  await page.getByRole("button", { name: "Claude Opus 5.5" }).click();

  await pickAgent("Code reviewer");
  await vi.waitFor(() =>
    expect(calls).toEqual([
      ["select", reviewer.instanceId, "claude-sonnet-5-5", [standard]],
      ["mode", "approval-required"],
    ]),
  );
  // The trigger names the agent beside its base model's logo.
  await expect
    .element(page.getByRole("button", { name: "Code reviewer, Claude Sonnet 5.5" }))
    .toHaveTextContent("Code reviewer");

  calls.length = 0;
  await pickModel("Claude", "Claude Opus 5.5");
  await vi.waitFor(() =>
    expect(calls).toEqual([
      ["select", claudeAgent, "claude-opus-5-5"],
      ["mode", "full-access"],
    ]),
  );

  calls.length = 0;
  await pickAgent("Code reviewer");
  await vi.waitFor(() =>
    expect(calls).toEqual([
      ["select", reviewer.instanceId, "claude-sonnet-5-5", [standard]],
      ["mode", "approval-required"],
    ]),
  );
});

it("a basic model falls back to the project's default mode when the mode before is not known", async () => {
  const calls: Call[] = [];
  // A draft opened on the agent, or one from before a reload: nothing was remembered.
  await using _screen = await render(
    <Composer
      composerKey="composer-unknown"
      selection={{ instanceId: reviewer.instanceId, model: "claude-sonnet-5-5" }}
      runtimeMode="approval-required"
      calls={calls}
    />,
  );
  await page.getByRole("button", { name: "Code reviewer, Claude Sonnet 5.5" }).click();
  // The picked agent opens its own tab.
  await expect
    .element(page.getByRole("button", { name: "Agents" }))
    .toHaveAttribute("aria-pressed", "true");

  await pickModel("Claude", "Claude Opus 5.5");
  await vi.waitFor(() =>
    expect(calls).toEqual([
      ["select", claudeAgent, "claude-opus-5-5"],
      ["mode", "auto-accept-edits"],
    ]),
  );
});

it("a pick the composer refuses changes neither the mode nor the mode it remembers", async () => {
  const calls: Call[] = [];
  await using _screen = await render(
    <Composer
      composerKey="composer-refused"
      selection={opus}
      runtimeMode="full-access"
      calls={calls}
      refuse={[reviewer.instanceId, codex]}
    />,
  );
  await page.getByRole("button", { name: "Claude Opus 5.5" }).click();

  await pickAgent("Code reviewer");
  await vi.waitFor(() =>
    expect(calls).toEqual([["select", reviewer.instanceId, "claude-sonnet-5-5", [standard]]]),
  );

  // An agent without a model runs on its instance's default model, at its own effort.
  calls.length = 0;
  await pickAgent("Writer");
  await vi.waitFor(() =>
    expect(calls).toEqual([
      ["select", writer.instanceId, "claude-opus-5-5", [{ id: "effort", value: "high" }, standard]],
      ["mode", "auto"],
    ]),
  );

  calls.length = 0;
  await pickModel("Codex", "GPT-5.5");
  await vi.waitFor(() => expect(calls).toEqual([["select", codex, "gpt-5.5"]]));

  calls.length = 0;
  await pickModel("Claude", "Claude Opus 5.5");
  await vi.waitFor(() =>
    expect(calls).toEqual([
      ["select", claudeAgent, "claude-opus-5-5"],
      ["mode", "full-access"],
    ]),
  );
});

it("keeps a picked agent in view until Nabla lists it, and a picker given no agents has no tab", async () => {
  await using screen = await render(
    <>
      {/* The composer before Nabla's list arrives: no Agents tab row shows its agent yet. */}
      <ProviderModelPicker
        environmentId={null}
        activeInstanceId={reviewer.instanceId}
        model="claude-sonnet-5-5"
        lockedProvider={null}
        instanceEntries={entries}
        modelOptionsByInstance={options}
        nablaAgents={[]}
        triggerAriaLabel="Composer model"
        onInstanceModelChange={() => {}}
      />
      {/* Settings pickers pass no agents, though the registered agents are among the instances. */}
      <ProviderModelPicker
        environmentId={null}
        activeInstanceId={claudeAgent}
        model="claude-opus-5-5"
        lockedProvider={null}
        instanceEntries={entries}
        modelOptionsByInstance={options}
        triggerAriaLabel="Default model"
        onInstanceModelChange={() => {}}
      />
    </>,
  );
  // It opens on its agent's models, which wait for the list: a pick would skip its settings.
  await screen.getByRole("button", { name: "Code reviewer, Composer model" }).click();
  await expect
    .element(page.getByRole("option", { name: /^Claude Sonnet 5\.5/ }))
    .toHaveAttribute("aria-disabled", "true");
  await expect.element(page.getByRole("button", { name: "Agents" })).not.toBeInTheDocument();
  await userEvent.keyboard("{Escape}");

  await screen.getByRole("button", { name: "Default model" }).click();
  await expect.element(page.getByPlaceholder("Search models...")).toBeVisible();
  expect(
    Array.from(
      document.querySelectorAll<HTMLElement>(
        "[data-model-picker-sidebar] [data-model-picker-provider]",
      ),
      (item) => item.dataset.modelPickerProvider,
    ),
  ).toEqual(["favorites", "claudeAgent", "codex"]);
  await expect
    .element(page.getByRole("option", { name: /^Code reviewer/ }))
    .not.toBeInTheDocument();
});
