import {
  DEFAULT_CLIENT_SETTINGS,
  EnvironmentId,
  NablaInstanceId,
  ProviderDriverKind,
  ProviderInstanceId,
  ThreadId,
  type ModelSelection,
  type NablaEngineAgent,
  type ServerProvider,
} from "@nabla-engine/contracts";
import { scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import { useState } from "react";
import { expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import "~/index.css";

import { render } from "../../../test/render";
import {
  getLabsReselectInstancesForEnvironment,
  useComposerDraftStore,
} from "../../composerDraftStore";
import { __setClientSettingsForTests } from "../../hooks/useSettings";
import { runLabsReconnect } from "../../nabla/labsReconnect";
import { deriveProviderInstanceEntries } from "../../providerInstances";
import { ProviderModelPicker } from "./ProviderModelPicker";

it("keeps each registry image when adding a model from another ACP agent", async () => {
  const icons = [
    "https://cdn.agentclientprotocol.com/registry/icons/picker-explicit.svg",
    "https://cdn.agentclientprotocol.com/registry/v1/latest/picker-by-id.svg",
  ];
  const cache = await caches.open("nabla-engine-acp-registry-icons-v1");
  await using _cachedIcons = {
    async [Symbol.asyncDispose]() {
      await Promise.all(icons.map((url) => cache.delete(url)));
    },
  };
  for (const [index, url] of icons.entries()) {
    await cache.put(
      url,
      new Response(
        `<svg xmlns="http://www.w3.org/2000/svg" width="${11 + index * 6}" height="10"><path d="M0 0h10v10H0z"/></svg>`,
        { headers: { "content-type": "image/svg+xml" } },
      ),
    );
  }
  const entries = deriveProviderInstanceEntries(
    ["First", "Second"].map((name) => ({
      instanceId: ProviderInstanceId.make(name.toLowerCase()),
      driver: ProviderDriverKind.make("acpRegistry"),
      displayName: `${name} agent`,
      enabled: true,
      installed: true,
      version: null,
      status: "ready" as const,
      auth: { status: "authenticated" as const },
      checkedAt: "2026-01-01T00:00:00.000Z",
      models: [
        { slug: name.toLowerCase(), name: `${name} model`, isCustom: false, capabilities: {} },
      ],
      slashCommands: [],
      skills: [],
    })),
  ).map((entry, index) => ({
    ...entry,
    ...(index === 0 ? { acpRegistryIconUrl: icons[0] } : { acpRegistryAgentId: "picker-by-id" }),
  }));
  const first = { instanceId: entries[0]!.instanceId, model: "first" };
  const options = new Map(entries.map((entry) => [entry.instanceId, entry.models]));

  function Picker() {
    const [selection, setSelection] = useState<ReadonlyArray<ModelSelection>>([first]);
    return (
      <ProviderModelPicker
        environmentId={null}
        activeInstanceId={first.instanceId}
        model={first.model}
        {...(selection.length > 1 ? { selectedModels: selection } : {})}
        lockedProvider={null}
        instanceEntries={entries}
        modelOptionsByInstance={options}
        onToggleModel={(instanceId, model) => setSelection([...selection, { instanceId, model }])}
        onInstanceModelChange={(instanceId, model) => setSelection([{ instanceId, model }])}
      />
    );
  }

  await using screen = await render(<Picker />);
  const imageWidths = () =>
    Array.from(
      screen.container.querySelectorAll<HTMLImageElement>("[data-chat-provider-model-picker] img"),
      (image) => image.naturalWidth,
    );
  await vi.waitFor(() => expect(imageWidths()).toEqual([11]));
  await screen.getByRole("button", { name: "First model", exact: true }).click();
  await page.getByRole("button", { name: "Second agent", exact: true }).click();
  await userEvent.keyboard("{Shift>}");
  try {
    await page.getByRole("option", { name: /Second model/ }).click();
  } finally {
    await userEvent.keyboard("{/Shift}");
  }
  await userEvent.keyboard("{Escape}");
  await vi.waitFor(() => expect(imageWidths()).toEqual([11, 17]));
});

it("keeps a docked picker open after a pick and hands focus to that model's effort", async () => {
  const instanceId = ProviderInstanceId.make("codex");
  const entries = deriveProviderInstanceEntries([
    {
      instanceId,
      driver: ProviderDriverKind.make("codex"),
      enabled: true,
      installed: true,
      version: null,
      status: "ready",
      auth: { status: "authenticated" },
      checkedAt: "2026-01-01T00:00:00.000Z",
      models: [],
      slashCommands: [],
      skills: [],
    },
  ]);
  const options = new Map([
    [
      instanceId,
      [
        { slug: "original", name: "Original model" },
        { slug: "second", name: "Second model" },
        { slug: "plain", name: "Plain model" },
      ],
    ],
  ]);
  // The last level is the selected one; "plain" has no effort to pick.
  const levels: Record<string, ReadonlyArray<string>> = {
    original: ["Low", "High"],
    second: ["Medium"],
    plain: [],
  };

  function Picker() {
    const [model, setModel] = useState("original");
    return (
      <ProviderModelPicker
        environmentId={null}
        activeInstanceId={instanceId}
        model={model}
        lockedProvider={null}
        instanceEntries={entries}
        modelOptionsByInstance={options}
        triggerAriaLabel="Choose model"
        onInstanceModelChange={(_, selected) => setModel(selected)}
        effortColumn={(levels[model] ?? []).map((level, index, all) => (
          <button
            key={level}
            type="button"
            role="radio"
            aria-checked={index === all.length - 1}
            data-effort-row
            data-effort-level
          >
            {level}
          </button>
        ))}
      />
    );
  }

  await using screen = await render(<Picker />);
  await screen.getByRole("button", { name: "Choose model" }).click();
  const search = page.getByPlaceholder("Search models...");
  await expect.element(search).toHaveFocus();
  await userEvent.keyboard("{ArrowRight}");
  await expect.element(page.getByRole("radio", { name: "High" })).toHaveFocus();
  await userEvent.keyboard("{ArrowLeft}");
  await expect.element(search).toHaveFocus();

  await page.getByRole("option", { name: /Second model/ }).click();
  await expect.element(page.getByRole("radio", { name: "Medium" })).toHaveFocus();

  await page.getByRole("option", { name: /Plain model/ }).click();
  await page.getByRole("option", { name: /Second model/ }).click();
  await expect.element(page.getByRole("radio", { name: "Medium" })).toHaveFocus();
  await userEvent.keyboard("{Escape}");
  await expect.element(search).not.toBeInTheDocument();
});

it("opens on the active provider when every favorite belongs to a disabled provider", async () => {
  const entries = deriveProviderInstanceEntries(
    ["Codex", "Claude"].map((name) => ({
      instanceId: ProviderInstanceId.make(name.toLowerCase()),
      driver: ProviderDriverKind.make(name.toLowerCase()),
      enabled: name === "Codex",
      installed: true,
      version: null,
      status: "ready" as const,
      auth: { status: "authenticated" as const },
      checkedAt: "2026-01-01T00:00:00.000Z",
      models: [
        { slug: name.toLowerCase(), name: `${name} model`, isCustom: false, capabilities: {} },
      ],
      slashCommands: [],
      skills: [],
    })),
  );
  const [codex, claude] = entries;
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    favorites: [{ provider: claude!.instanceId, model: "claude" }],
  });
  using _settings = {
    [Symbol.dispose]: () => __setClientSettingsForTests(DEFAULT_CLIENT_SETTINGS),
  };

  await using screen = await render(
    <ProviderModelPicker
      environmentId={null}
      activeInstanceId={codex!.instanceId}
      model="codex"
      lockedProvider={null}
      instanceEntries={entries}
      modelOptionsByInstance={new Map(entries.map((entry) => [entry.instanceId, entry.models]))}
      triggerAriaLabel="Choose model"
      onInstanceModelChange={() => {}}
    />,
  );
  await screen.getByRole("button", { name: "Choose model" }).click();
  await expect.element(page.getByRole("option", { name: /Codex model/ })).toBeVisible();
});

it("opens on a favorite saved under a local model's older key", async () => {
  const entries = deriveProviderInstanceEntries(
    [
      { id: "codex", model: { slug: "gpt-6-luna", name: "Luna" } },
      {
        id: "localModel",
        model: {
          slug: "labs:ep_1111111111111111@r7",
          name: "Demo",
          aliases: ["default", "demo@r7"],
        },
      },
    ].map(({ id, model }) => ({
      instanceId: ProviderInstanceId.make(id),
      driver: ProviderDriverKind.make(id),
      enabled: true,
      installed: true,
      version: null,
      status: "ready" as const,
      auth: { status: "authenticated" as const },
      checkedAt: "2026-01-01T00:00:00.000Z",
      models: [{ ...model, isCustom: false, capabilities: {} }],
      slashCommands: [],
      skills: [],
    })),
  );
  const [codex, local] = entries;
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    favorites: [{ provider: local!.instanceId, model: "demo@r7" }],
  });
  using _settings = {
    [Symbol.dispose]: () => __setClientSettingsForTests(DEFAULT_CLIENT_SETTINGS),
  };

  await using screen = await render(
    <ProviderModelPicker
      environmentId={null}
      activeInstanceId={codex!.instanceId}
      model="gpt-6-luna"
      lockedProvider={null}
      instanceEntries={entries}
      modelOptionsByInstance={new Map(entries.map((entry) => [entry.instanceId, entry.models]))}
      triggerAriaLabel="Choose model"
      onInstanceModelChange={() => {}}
    />,
  );
  await screen.getByRole("button", { name: "Choose model" }).click();
  await expect.element(page.getByRole("option", { name: /Demo/ })).toBeVisible();
  await expect
    .element(page.getByRole("button", { name: "Remove from favorites" }))
    .toBeInTheDocument();
});

it("keeps the touch keyboard down while choosing a provider", async () => {
  const entries = deriveProviderInstanceEntries(
    ["Codex", "Claude"].map((name) => ({
      instanceId: ProviderInstanceId.make(name.toLowerCase()),
      driver: ProviderDriverKind.make(name.toLowerCase()),
      enabled: true,
      installed: true,
      version: null,
      status: "ready" as const,
      auth: { status: "authenticated" as const },
      checkedAt: "2026-01-01T00:00:00.000Z",
      models: [
        { slug: name.toLowerCase(), name: `${name} model`, isCustom: false, capabilities: {} },
      ],
      slashCommands: [],
      skills: [],
    })),
  );
  const [codex] = entries;
  const matchMedia = window.matchMedia.bind(window);
  using _touch = vi.spyOn(window, "matchMedia").mockImplementation((query) =>
    query === "(pointer: coarse)"
      ? ({
          matches: true,
          media: query,
          onchange: null,
          addEventListener: () => {},
          removeEventListener: () => {},
          addListener: () => {},
          removeListener: () => {},
          dispatchEvent: () => false,
        } as MediaQueryList)
      : matchMedia(query),
  );

  await using screen = await render(
    <ProviderModelPicker
      environmentId={null}
      activeInstanceId={codex!.instanceId}
      model="codex"
      lockedProvider={null}
      instanceEntries={entries}
      modelOptionsByInstance={new Map(entries.map((entry) => [entry.instanceId, entry.models]))}
      triggerAriaLabel="Choose model"
      onInstanceModelChange={() => {}}
    />,
  );
  await screen.getByRole("button", { name: "Choose model" }).click();
  const search = page.getByPlaceholder("Search models...");
  const popup = search.element().closest('[data-slot="popover-popup"]');
  await vi.waitFor(() => expect(document.activeElement).toBe(popup));

  await page.getByRole("button", { name: /^Claude/ }).click();
  await expect.element(page.getByRole("option", { name: /Claude model/ })).toBeVisible();
  await expect.element(search).not.toHaveFocus();
});

it("shows a calm re-choose prompt when a Labs selection is cleared, exposes no raw keys or errors, and surfaces reconnect-needed Labs entries", async () => {
  const localInstanceId = ProviderInstanceId.make("localModel");
  const localDriver = ProviderDriverKind.make("localModel");
  const ep1 = "labs:ep_1111111111111111@r7";
  const ep2 = "labs:ep_2222222222222222@r7";
  const openExternal = vi.fn();
  let republished = false;
  const failingEntry = {
    id: "labs-reconnect:ep_3333333333333333",
    name: "legacy-helper",
    reconnectUrl: "http://127.0.0.1:47600/publish",
  };
  const keyLeakEntry = {
    id: "labs-reconnect:ep_4444444444444444",
    name: "Model labs:ep_4444444444444444@r1",
    reconnectUrl: "http://127.0.0.1:47600/publish",
  };

  const makeSnapshot = (isRepublished: boolean): ServerProvider => ({
    instanceId: localInstanceId,
    driver: localDriver,
    displayName: "Local Models",
    enabled: true,
    installed: true,
    version: null,
    status: "ready",
    auth: { status: "authenticated", label: "Nabla Labs" },
    checkedAt: "2026-01-01T00:00:00.000Z",
    labsCatalogVerified: true,
    models: [
      {
        slug: ep1,
        name: "cad-qwen-4b (Labs · #1)",
        isCustom: false,
        isDefault: true,
        capabilities: {},
      },
      {
        slug: ep2,
        name: "coder-qwen-8b (Labs)",
        isCustom: false,
        capabilities: {},
      },
      ...(isRepublished
        ? [
            {
              slug: "labs:ep_3333333333333333@r2",
              name: "legacy-helper (Labs)",
              isCustom: false,
              capabilities: {},
            },
          ]
        : []),
    ],
    ...(isRepublished ? {} : { reconnectNeededModels: [failingEntry, keyLeakEntry] }),
    slashCommands: [],
    skills: [],
  });

  function RechoosePicker() {
    const [model, setModel] = useState("");
    const [needsReselection, setNeedsReselection] = useState(true);
    const [snapshot, setSnapshot] = useState<ServerProvider>(() => makeSnapshot(false));
    const entries = deriveProviderInstanceEntries([snapshot]);
    const options = new Map(entries.map((entry) => [entry.instanceId, entry.models]));
    return (
      <ProviderModelPicker
        environmentId={null}
        activeInstanceId={localInstanceId}
        model={model}
        needsModelReselection={needsReselection}
        onReconnectLabs={async (instanceId, entry) => {
          await runLabsReconnect({
            instanceId,
            entry,
            openExternal,
            refresh: async () => {
              const next = makeSnapshot(republished);
              setSnapshot(next);
              return [next];
            },
          });
        }}
        lockedProvider={null}
        instanceEntries={entries}
        modelOptionsByInstance={options}
        onInstanceModelChange={(_instanceId, nextModel) => {
          setModel(nextModel);
          setNeedsReselection(false);
        }}
      />
    );
  }

  await using screen = await render(<RechoosePicker />);
  const trigger = screen.getByRole("button", { name: "Choose model", exact: true });
  await expect.element(trigger).toBeVisible();
  await trigger.click();

  await expect.element(page.getByText("Choose a model to continue.")).toBeVisible();
  await expect.element(page.getByText("legacy-helper")).toBeVisible();
  await expect.element(page.getByText("Nabla Labs model")).toBeVisible();
  await expect.element(page.getByText("Reconnect needed", { exact: true }).first()).toBeVisible();

  // Design standard (docs/design-standard.md): the re-choose prompt and the Reconnect rows stay neutral - no warning colour.
  const rechoosePrompt = document.querySelector("[data-model-picker-rechoose-prompt]");
  expect(rechoosePrompt?.querySelector("svg")?.getAttribute("class") ?? "").not.toMatch(
    /text-warning/,
  );
  expect(rechoosePrompt?.querySelector("svg")?.getAttribute("class") ?? "").toMatch(
    /text-muted-foreground/,
  );
  const reconnectBadge = page.getByText("Reconnect needed", { exact: true }).first().element();
  expect(reconnectBadge.className).not.toMatch(/warning/);
  expect(reconnectBadge.className).toMatch(/bg-secondary/);
  expect(
    reconnectBadge.closest("div")?.querySelector("svg")?.getAttribute("class") ?? "",
  ).not.toMatch(/text-warning/);

  // Reconnect-needed entry is NOT a selectable combobox option.
  await expect.element(page.getByRole("option", { name: /legacy-helper/ })).not.toBeInTheDocument();

  // First click before republish opens the fixed loopback Labs publish screen.
  const firstReconnectButton = page.getByRole("button", { name: "Reconnect", exact: true }).first();
  await expect.element(firstReconnectButton).toBeVisible();
  await firstReconnectButton.click();
  await vi.waitFor(() =>
    expect(openExternal).toHaveBeenCalledWith("http://127.0.0.1:47600/publish"),
  );

  // Rendered UI never exposes raw keys, endpoint IDs, or error messages.
  const fullText = document.body.textContent ?? "";
  expect(fullText).not.toMatch(/labs:/i);
  expect(fullText).not.toMatch(/ep_[0-9a-f]{16}/i);
  expect(fullText).not.toMatch(/@labs/i);
  expect(fullText).not.toMatch(/ECONNREFUSED|Error:|Exception/i);

  // Second click after republish brings the validated model back into the selectable options.
  republished = true;
  await firstReconnectButton.click();
  await expect.element(page.getByRole("option", { name: /legacy-helper/ })).toBeVisible();
  await expect
    .element(page.getByRole("button", { name: "Reconnect", exact: true }))
    .not.toBeInTheDocument();

  // Choosing the newly reconnected model clears the re-choose prompt and updates the trigger cleanly.
  await page.getByRole("option", { name: /legacy-helper/ }).click();
  await expect.element(screen.getByRole("button", { name: /legacy-helper/ })).toBeVisible();
  await expect.element(page.getByText("Choose a model to continue.")).not.toBeInTheDocument();
});

it("closes the re-choose prompt via the draft store when choosing an already-available model while a failing Labs entry still exists", async () => {
  const envId = EnvironmentId.make("env-picker-rechoose");
  const threadRef = scopeThreadRef(envId, ThreadId.make("thread-picker-rechoose"));
  const localInstanceId = ProviderInstanceId.make("localModel");
  const localDriver = ProviderDriverKind.make("localModel");
  const ep1 = "labs:ep_1111111111111111@r7";
  const ep2 = "labs:ep_2222222222222222@r7";

  const entries = deriveProviderInstanceEntries([
    {
      instanceId: localInstanceId,
      driver: localDriver,
      displayName: "Local Models",
      enabled: true,
      installed: true,
      version: null,
      status: "ready",
      auth: { status: "authenticated", label: "Nabla Labs" },
      checkedAt: "2026-01-01T00:00:00.000Z",
      labsCatalogVerified: true,
      models: [
        {
          slug: ep1,
          name: "cad-qwen-4b (Labs)",
          isCustom: false,
          isDefault: true,
          capabilities: {},
        },
        {
          slug: ep2,
          name: "coder-qwen-8b (Labs)",
          isCustom: false,
          capabilities: {},
        },
        {
          slug: "err-local",
          name: "Error: ECONNREFUSED 127.0.0.1:11434",
          isCustom: false,
          capabilities: {},
        },
      ],
      reconnectNeededModels: [
        {
          id: "labs-reconnect:ep_3333333333333333",
          name: "legacy-helper",
          reconnectUrl: "http://127.0.0.1:47600/publish",
        },
      ],
      slashCommands: [],
      skills: [],
    },
  ]);
  const options = new Map(entries.map((entry) => [entry.instanceId, entry.models]));

  useComposerDraftStore.setState({
    draftsByThreadKey: {},
    stickyModelSelectionByEnvironment: {},
    labsReselectInstancesByEnvironment: {
      [envId]: [localInstanceId],
    },
  });

  function RechooseWithFailingEntry() {
    const model = useComposerDraftStore(
      (state) =>
        state.getComposerDraft(threadRef)?.modelSelectionByProvider[localInstanceId]?.model ?? "",
    );
    const needsReselection = useComposerDraftStore((state) =>
      getLabsReselectInstancesForEnvironment(state, envId).includes(localInstanceId),
    );
    return (
      <ProviderModelPicker
        environmentId={envId}
        activeInstanceId={localInstanceId}
        model={model}
        needsModelReselection={needsReselection}
        lockedProvider={null}
        instanceEntries={entries}
        modelOptionsByInstance={options}
        onInstanceModelChange={(nextInstanceId, nextModel) => {
          const store = useComposerDraftStore.getState();
          const selection = { instanceId: nextInstanceId, model: nextModel };
          store.setModelSelection(threadRef, selection, { explicit: true });
          store.setStickyModelSelection(selection, envId);
        }}
      />
    );
  }

  try {
    await using screen = await render(<RechooseWithFailingEntry />);
    await screen.getByRole("button", { name: "Choose model", exact: true }).click();
    await expect.element(page.getByText("Choose a model to continue.")).toBeVisible();
    await expect.element(page.getByText("legacy-helper")).toBeVisible();
    await expect.element(page.getByText("Reconnect needed", { exact: true })).toBeVisible();
    // Key-less error string on a local model row is redacted in the picker.
    await expect.element(page.getByText(/ECONNREFUSED/)).not.toBeInTheDocument();

    // Choosing an already-available live model clears the store's reselect flag and closes the prompt.
    await page.getByRole("option", { name: /coder-qwen-8b/ }).click();
    await expect.element(screen.getByRole("button", { name: /coder-qwen-8b/ })).toBeVisible();
    await expect.element(page.getByText("Choose a model to continue.")).not.toBeInTheDocument();
    expect(getLabsReselectInstancesForEnvironment(useComposerDraftStore.getState(), envId)).toEqual(
      [],
    );

    // Reopening the picker confirms the re-choose prompt stays gone while the failing entry remains surfaced.
    await screen.getByRole("button", { name: /coder-qwen-8b/ }).click();
    await expect.element(page.getByText("legacy-helper")).toBeVisible();
    await expect.element(page.getByText("Reconnect needed", { exact: true })).toBeVisible();
    await expect.element(page.getByText("Choose a model to continue.")).not.toBeInTheDocument();
  } finally {
    useComposerDraftStore.setState({
      draftsByThreadKey: {},
      stickyModelSelectionByEnvironment: {},
      labsReselectInstancesByEnvironment: {},
    });
  }
});

it("names a local model in the trigger without error text, keeping names that only contain an error word", async () => {
  const localInstanceId = ProviderInstanceId.make("localModel");
  const entries = deriveProviderInstanceEntries([
    {
      instanceId: localInstanceId,
      driver: ProviderDriverKind.make("localModel"),
      enabled: true,
      installed: true,
      version: null,
      status: "ready",
      auth: { status: "authenticated" },
      checkedAt: "2026-01-01T00:00:00.000Z",
      models: [
        {
          slug: "err-local",
          name: "Error: ECONNREFUSED 127.0.0.1:11434",
          isCustom: false,
          capabilities: {},
        },
        {
          slug: "error-correction",
          name: "Error Correction Model",
          isCustom: false,
          capabilities: {},
        },
      ],
      slashCommands: [],
      skills: [],
    },
  ]);
  const picker = (model: string) => (
    <ProviderModelPicker
      environmentId={null}
      activeInstanceId={localInstanceId}
      model={model}
      lockedProvider={null}
      instanceEntries={entries}
      modelOptionsByInstance={new Map(entries.map((entry) => [entry.instanceId, entry.models]))}
      onInstanceModelChange={() => {}}
    />
  );

  await using screen = await render(picker("err-local"));
  await expect
    .element(screen.getByRole("button", { name: "Local model", exact: true }))
    .toBeVisible();
  expect(document.body.textContent).not.toMatch(/ECONNREFUSED|Error:/);

  await screen.rerender(picker("error-correction"));
  await expect
    .element(screen.getByRole("button", { name: "Error Correction Model", exact: true }))
    .toBeVisible();
});

it("shows the full agent name in a tooltip when a composer-owned trigger truncates it", async () => {
  const longName = "Cross Regional Logistics Compliance Audit And Quality Assurance Reviewer";
  const agentInstanceId = NablaInstanceId.make("nabla-long-reviewer");
  const entries = deriveProviderInstanceEntries([
    {
      instanceId: agentInstanceId,
      driver: ProviderDriverKind.make("claudeAgent"),
      displayName: longName,
      enabled: true,
      installed: true,
      version: null,
      status: "ready",
      auth: { status: "authenticated" },
      checkedAt: "2026-01-01T00:00:00.000Z",
      models: [
        { slug: "claude-opus-5-6", name: "Claude Opus 5.6", isCustom: false, capabilities: {} },
      ],
      slashCommands: [],
      skills: [],
    },
  ]);
  const nablaAgents: ReadonlyArray<NablaEngineAgent> = [
    {
      agentId: "long-reviewer",
      instanceId: agentInstanceId,
      name: longName,
      description: "Compliance audit reviewer",
      accentColor: null,
      baseDriver: "claudeAgent",
      homePath: null,
      model: "claude-opus-5-6",
      allowedModels: ["claude-opus-5-6"],
      effort: "medium",
      runtimeModeCeiling: null,
      delegatable: false,
      enabled: true,
      builtIn: false,
      revision: 1,
      refusal: null,
    },
  ];

  await using screen = await render(
    <ProviderModelPicker
      environmentId={null}
      activeInstanceId={agentInstanceId}
      model="claude-opus-5-6"
      lockedProvider={null}
      isComposerOwned
      nablaAgents={nablaAgents}
      instanceEntries={entries}
      modelOptionsByInstance={new Map(entries.map((entry) => [entry.instanceId, entry.models]))}
      onInstanceModelChange={() => {}}
    />,
  );
  const label = screen.container.querySelector<HTMLElement>(
    "[data-chat-provider-model-picker-label]",
  )!;
  expect(label).not.toBeNull();
  expect(label.scrollWidth).toBeGreaterThan(label.clientWidth);
  await userEvent.hover(label);
  await vi.waitFor(() => {
    expect(document.querySelector('[data-slot="tooltip-popup"]')?.textContent).toContain(longName);
  });
});
