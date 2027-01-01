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
import { AppAtomRegistryProvider } from "../rpc/atomRegistry";
import { setNablaEmbedded } from "./nablaEmbedded";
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
  /** Every instance the picker knows, where a test brings its own. */
  readonly providers?: ReadonlyArray<ServerProvider>;
}) {
  const [listed] = useState(() => {
    if (props.providers === undefined) return { entries, options };
    const own = deriveProviderInstanceEntries(props.providers);
    return { entries: own, options: new Map(own.map((entry) => [entry.instanceId, entry.models])) };
  });
  const [selection, setSelection] = useState(props.selection);
  const [runtimeMode, setRuntimeMode] = useState(props.runtimeMode);
  const pick = useNablaAgentPick({
    composerKey: props.composerKey,
    agents: props.agents ?? AGENTS,
    selectedInstanceId: selection.instanceId,
    instanceEntries: listed.entries,
    modelOptionsByInstance: listed.options,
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
      instanceEntries={listed.entries}
      modelOptionsByInstance={listed.options}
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
  await page.viewport(1280, 800);
  await page.getByRole("button", { name: "Claude Opus 5.5" }).click();
  await page.getByRole("button", { name: "Agents" }).click();
  // A team shows its size, not the one model its lead runs on. Who answers stands in its tooltip,
  // and in the row for a screen reader.
  const team = page.getByRole("option", { name: /^Team: Launch crew/ });
  await expect
    .element(team)
    .toHaveAccessibleName(/^Team: Launch crew ?, 3 agents ?, Writer answers$/);
  await expect.element(team.getByText("3 agents")).toBeVisible();
  await expect.element(team).not.toMatchTextContent("Sonnet 5.5");
  await userEvent.hover(team);
  await vi.waitFor(() =>
    expect(document.querySelector('[data-slot="tooltip-popup"]')?.textContent).toBe(
      "Writer answers",
    ),
  );
  await userEvent.unhover(team);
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
  await expect.element(page.getByTestId("hub-team-icon")).toHaveTextContent("launch 28");
  expect(document.querySelectorAll('[data-testid="hub-team-icon"]')).toHaveLength(1);
  // Three small faces take a little more room than one, and move neither the line nor the names.
  const [agent, team] = [...document.querySelectorAll('[role="option"]')].map((row) => [
    row.getBoundingClientRect().height,
    row.querySelector("[data-nabla-agent-name]")!.getBoundingClientRect().left,
  ]);
  expect(team).toEqual(agent);
});

it("shows every name whole, and gives up the fact beside it first", async () => {
  using stack = new DisposableStack();
  stack.defer(() => setNablaEmbedded(false));
  setNablaEmbedded(true);
  const named = (id: string, name: string, extra: Partial<NablaEngineAgent> = {}) => ({
    ...reviewer,
    agentId: id,
    instanceId: NablaInstanceId.make(`nabla-${id}`),
    name,
    ...extra,
  });
  const lead = named("lead", "Nabla Connections Lead");
  const team = named("team--connect", "Nabla Connections", {
    kind: "team",
    teamId: "connect",
    memberCount: 6,
    leadName: lead.name,
    mode: "dynamic",
  });
  const developer = named("developer", "Nabla Experiment Developer", {
    modelLabel: "A model with a very long name",
  });
  const agents = [developer, lead, team];
  await using _screen = await render(
    <AppAtomRegistryProvider>
      <Composer
        composerKey="composer-names"
        selection={opus}
        runtimeMode="full-access"
        calls={[]}
        agents={agents}
        providers={[
          provider(claudeAgent, "claudeAgent", "Claude Code (Account 2)", claudeModels),
          ...agents.map((agent) =>
            provider(agent.instanceId, "claudeAgent", agent.name, claudeModels),
          ),
        ]}
      />
    </AppAtomRegistryProvider>,
  );
  await page.viewport(1280, 800);
  await page.getByRole("button", { name: "Claude Opus 5.5" }).click();
  await page.getByRole("button", { name: "Agents", exact: true }).click();
  await expect.element(page.getByRole("option", { name: /^Team: Nabla Conn/ })).toBeVisible();
  const cut = (selector: string) =>
    [...document.querySelectorAll<HTMLElement>(`[data-model-picker-content] ${selector}`)]
      .filter((text) => text.scrollWidth > text.clientWidth)
      .map((text) => text.textContent);
  const names = "[data-nabla-agent-name]";
  const fact = page.getByText("A model with a very long name");
  expect(document.querySelectorAll(names)).toHaveLength(agents.length);
  // The list and the column of providers beside it: only the model's name is cut.
  expect([...cut(names), ...cut("[data-model-picker-sidebar] .truncate")]).toEqual([]);
  await expect.element(fact).toBeVisible();
  const room = fact.element().parentElement!;
  expect(room.scrollWidth).toBeGreaterThan(room.clientWidth);

  // The quick window: no room for a fact, so it is only read out.
  await page.viewport(390, 800);
  await vi.waitFor(() => expect(fact.element().getBoundingClientRect().width).toBe(1));
  const picker = document.querySelector("[data-model-picker-content]")!.getBoundingClientRect();
  expect(picker.right).toBeLessThanOrEqual(window.innerWidth);
  expect(cut(names)).not.toContain(expect.stringContaining(team.name));
});

it("wraps long agent names without clipping or overlap across viewports, keyboard navigation, and search", async () => {
  using stack = new DisposableStack();
  stack.defer(() => setNablaEmbedded(false));
  setNablaEmbedded(true);
  const named = (id: string, name: string, extra: Partial<NablaEngineAgent> = {}) => ({
    ...reviewer,
    agentId: id,
    instanceId: NablaInstanceId.make(`nabla-${id}`),
    name,
    ...extra,
  });
  const spacedLong = named(
    "spaced-long",
    "Release Engineering Security Audit and Launch Readiness Reviewer",
    { modelLabel: "Claude Sonnet 5.5 Extended Context Model Name" },
  );
  const unbrokenLong = named(
    "unbroken-long",
    "SuperLongAgentNameWithoutAnySpacesAtAllInOneSingleWord12345",
  );
  const shortOne = named("short-one", "Writer", { modelLabel: "Sonnet 5.5" });
  const fillers = Array.from({ length: 10 }, (_, index) =>
    named(`helper-${index + 1}`, `Helper ${index + 1}`, { modelLabel: "Opus 5.5" }),
  );
  const bottomLong = named(
    "bottom-long",
    "Platform Infrastructure Reliability Verification Coordinator",
    { modelLabel: "Sonnet 5.5" },
  );
  const agents = [spacedLong, shortOne, unbrokenLong, ...fillers, bottomLong];
  await using _screen = await render(
    <AppAtomRegistryProvider>
      <Composer
        composerKey="composer-wrap-names"
        selection={opus}
        runtimeMode="full-access"
        calls={[]}
        agents={agents}
        providers={[
          provider(claudeAgent, "claudeAgent", "Claude", claudeModels),
          ...agents.map((agent) =>
            provider(agent.instanceId, "claudeAgent", agent.name, claudeModels),
          ),
        ]}
      />
    </AppAtomRegistryProvider>,
  );

  await page.viewport(1280, 800);
  await page.getByRole("button", { name: "Claude Opus 5.5" }).click();
  await page.getByRole("button", { name: "Agents", exact: true }).click();
  await expect
    .element(page.getByRole("option", { name: new RegExp(`^${spacedLong.name}`) }))
    .toBeVisible();

  const assertVisibleRowsWholeAndNonOverlapping = async () => {
    await vi.waitFor(() => {
      const rows = [
        ...document.querySelectorAll<HTMLElement>('[data-model-picker-content] [role="option"]'),
      ];
      expect(rows.length).toBeGreaterThanOrEqual(3);
      for (const row of rows) {
        const nameEl = row.querySelector<HTMLElement>("[data-nabla-agent-name]")!;
        expect(nameEl.scrollWidth, nameEl.textContent ?? "").toBeLessThanOrEqual(
          nameEl.clientWidth + 1,
        );
      }
      const ordered = rows
        .map((row) => ({ name: row.textContent ?? "", box: row.getBoundingClientRect() }))
        .toSorted((left, right) => left.box.top - right.box.top);
      for (let i = 0; i < ordered.length - 1; i += 1) {
        expect(
          ordered[i]!.box.bottom,
          `${ordered[i]!.name} vs ${ordered[i + 1]!.name}`,
        ).toBeLessThanOrEqual(ordered[i + 1]!.box.top + 0.5);
      }
    });
  };

  // Wide viewport: wrapped long names stay whole and non-overlapping, short row stays 32px.
  await assertVisibleRowsWholeAndNonOverlapping();
  const shortRow = page.getByRole("option", { name: /^Writer\b/ }).element();
  const helperRow = page.getByRole("option", { name: /^Helper 1\b/ }).element();
  const spacedRow = page.getByRole("option", { name: new RegExp(`^${spacedLong.name}`) }).element();
  const unbrokenRow = page
    .getByRole("option", { name: new RegExp(`^${unbrokenLong.name}`) })
    .element();
  expect(Math.round(shortRow.getBoundingClientRect().height)).toBe(32);
  expect(Math.round(helperRow.getBoundingClientRect().height)).toBe(32);
  expect(
    Math.round(shortRow.querySelector("[data-nabla-agent-name]")!.getBoundingClientRect().left),
  ).toBe(
    Math.round(spacedRow.querySelector("[data-nabla-agent-name]")!.getBoundingClientRect().left),
  );
  expect(spacedRow.getBoundingClientRect().height).toBeGreaterThan(32);
  expect(unbrokenRow.getBoundingClientRect().height).toBeGreaterThan(32);

  // Model label truncates while the long name wraps whole beside it.
  const longModelText = page.getByText("Claude Sonnet 5.5 Extended Context Model Name").element();
  const longModelBox = longModelText.parentElement!;
  expect(longModelBox.scrollWidth).toBeGreaterThan(longModelBox.clientWidth);

  // ArrowDown through the virtualized list keeps the highlighted bottom multi-line row in view.
  const search = page.getByPlaceholder("Search agents...");
  await search.click();
  for (let step = 0; step < agents.length - 1; step += 1) {
    await userEvent.keyboard("{ArrowDown}");
  }
  const bottomOption = page.getByRole("option", { name: new RegExp(`^${bottomLong.name}`) });
  await expect.element(bottomOption).toHaveAttribute("data-highlighted");
  const scrollContainer = document.querySelector<HTMLElement>(
    "[data-model-picker-content] [data-slot='combobox-list'] > div",
  )!;
  await vi.waitFor(() => {
    const listRect = scrollContainer.getBoundingClientRect();
    const rowRect = bottomOption.element().getBoundingClientRect();
    expect(rowRect.top).toBeGreaterThanOrEqual(listRect.top - 1);
    expect(rowRect.bottom).toBeLessThanOrEqual(listRect.bottom + 1);
  });
  await assertVisibleRowsWholeAndNonOverlapping();

  // Narrow viewport (414px): long spaced and unbroken names wrap whole without overlap.
  await page.viewport(414, 800);
  await search.fill("");
  await expect
    .element(page.getByRole("option", { name: new RegExp(`^${spacedLong.name}`) }))
    .toBeVisible();
  await assertVisibleRowsWholeAndNonOverlapping();

  // Search reveals the unbroken long name whole and within the viewport.
  await search.fill("WithoutAnySpaces");
  const found = page.getByRole("option", { name: new RegExp(`^${unbrokenLong.name}`) });
  await expect.element(found).toBeVisible();
  const foundName = found.element().querySelector<HTMLElement>("[data-nabla-agent-name]")!;
  expect(foundName.scrollWidth).toBeLessThanOrEqual(foundName.clientWidth + 1);
  const pickerBox = document.querySelector("[data-model-picker-content]")!.getBoundingClientRect();
  expect(pickerBox.right).toBeLessThanOrEqual(window.innerWidth);
});

it("opens each tab and a search at the top, whatever the tab before was scrolled to", async () => {
  using stack = new DisposableStack();
  stack.defer(() => setNablaEmbedded(false));
  setNablaEmbedded(true);
  const manyModels = [
    ...claudeModels,
    ...Array.from({ length: 16 }, (_, index) => ({
      slug: `claude-lab-${index + 1}`,
      name: `Claude Lab ${index + 1}`,
      isCustom: false,
      capabilities: effort,
    })),
  ];
  const agents = [
    { ...reviewer, name: "Harbor keeper of the Security Audit and Launch Readiness" },
    ...Array.from({ length: 12 }, (_, index) => ({
      ...reviewer,
      agentId: `helper-${index + 1}`,
      instanceId: NablaInstanceId.make(`nabla-helper-${index + 1}`),
      name: `Helper ${index + 1}`,
    })),
  ];
  await using _screen = await render(
    <AppAtomRegistryProvider>
      <Composer
        composerKey="composer-tab-top"
        selection={opus}
        runtimeMode="full-access"
        calls={[]}
        agents={agents}
        providers={[
          provider(claudeAgent, "claudeAgent", "Claude", manyModels),
          ...agents.map((agent) =>
            provider(agent.instanceId, "claudeAgent", agent.name, claudeModels),
          ),
        ]}
      />
    </AppAtomRegistryProvider>,
  );
  const list = () =>
    document.querySelector<HTMLElement>(
      "[data-model-picker-content] [data-slot='combobox-list'] > div",
    )!;
  const scrollDown = () =>
    vi.waitFor(() => {
      list().scrollTop = 90;
      expect(list().scrollTop).toBe(90);
    });
  const first = (name: RegExp) =>
    vi.waitFor(() => {
      expect(list().scrollTop).toBe(0);
      const row = page.getByRole("option", { name }).element().getBoundingClientRect();
      expect(row.top).toBeGreaterThanOrEqual(list().getBoundingClientRect().top);
    });

  await page.viewport(414, 800);
  await page.getByRole("button", { name: "Claude Opus 5.5" }).click();
  await scrollDown();
  await page.getByRole("button", { name: "Agents", exact: true }).click();
  await first(/^Harbor keeper/);

  await scrollDown();
  const search = page.getByPlaceholder("Search agents...");
  await search.fill("e");
  await first(/^Harbor keeper/);

  await scrollDown();
  await search.fill("");
  await first(/^Harbor keeper/);

  await scrollDown();
  await page.getByRole("button", { name: "Claude", exact: true }).click();
  await first(/^Claude Opus 5\.5/);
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
