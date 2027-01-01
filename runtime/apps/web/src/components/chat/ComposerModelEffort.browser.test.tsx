import {
  type ModelSelection,
  ProviderDriverKind,
  ProviderInstanceId,
  type ProviderOptionSelection,
  type ServerProviderModel,
} from "@nabla-engine/contracts";
import { createModelCapabilities } from "@nabla-engine/shared/model";
import { useState } from "react";
import { expect, it } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { render } from "../../../test/render";
import { deriveProviderInstanceEntries } from "../../providerInstances";
import {
  ComposerEffortColumn,
  ComposerPickerFooter,
  describeComposerEffort,
} from "./ComposerModelEffort";
import { ProviderModelPicker } from "./ProviderModelPicker";
import { TraitsPicker, type TraitsSelectionInput } from "./TraitsPicker";

// Shaped like Devin over ACP: its session mode comes first, and its reasoning id is its own.
const models: ReadonlyArray<ServerProviderModel> = [
  {
    slug: "fusion",
    name: "Fusion (Claude Opus 5.5 Medium + SWE-2 High)",
    isCustom: false,
    capabilities: createModelCapabilities({
      optionDescriptors: [
        {
          id: "mode",
          label: "Session Mode",
          type: "select",
          currentValue: "bypass",
          options: [
            { id: "code", label: "Code" },
            { id: "plan", label: "Plan" },
            { id: "bypass", label: "Bypass Permissions" },
          ],
        },
        {
          id: "thought_level",
          label: "Thinking",
          type: "select",
          role: "reasoning",
          currentValue: "medium",
          options: [
            { id: "low", label: "Low" },
            { id: "medium", label: "Medium" },
            { id: "high", label: "High" },
          ],
        },
        {
          id: "speed",
          label: "Speed",
          type: "select",
          currentValue: "standard",
          options: [
            { id: "standard", label: "Standard" },
            { id: "fast", label: "Fast" },
          ],
        },
        { id: "auto_approve", label: "Auto-approve tools", type: "boolean", currentValue: false },
      ],
    }),
  },
];

function traitsInput(
  modelOptions: ReadonlyArray<ProviderOptionSelection>,
  onModelOptionsChange: (next: ReadonlyArray<ProviderOptionSelection> | undefined) => void,
): TraitsSelectionInput {
  return {
    provider: ProviderDriverKind.make("acpRegistry"),
    instanceId: ProviderInstanceId.make("devin"),
    models,
    model: "fusion",
    modelOptions,
    onModelOptionsChange,
  };
}

function Column() {
  const [options, setOptions] = useState<ReadonlyArray<ProviderOptionSelection>>([]);
  const traits = traitsInput(options, (next) => setOptions(next ?? []));
  return (
    <>
      <div data-model-picker-effort>
        <ComposerEffortColumn traits={traits} />
      </div>
      <p role="status">{describeComposerEffort(traits, "bars", "sm").suffix}</p>
    </>
  );
}

it("draws an agent's reasoning as bars and keeps its mode out of the levels", async () => {
  await using screen = await render(<Column />, { router: false }); // no routes involved
  const status = screen.getByRole("status");
  expect(status.element().querySelector("[data-composer-effort-glyph]")).not.toBeNull();
  await expect.element(status).toHaveTextContent("");

  const levels = screen.getByRole("radiogroup", { name: "Thinking" });
  await expect.element(levels.getByRole("radio")).toHaveLength(3);
  await expect.element(screen.getByRole("radio", { name: "Plan" })).not.toBeInTheDocument();

  // Up and Down walk from the levels through the option rows without opening their menus.
  await userEvent.tab();
  await expect.element(screen.getByRole("radio", { name: "Medium" })).toHaveFocus();
  await userEvent.keyboard("{ArrowDown}{ArrowDown}{ArrowDown}");
  const speed = screen.getByRole("button", { name: "Speed: Standard" });
  await expect.element(speed).toHaveFocus();
  await expect.element(page.getByRole("menuitemradio")).not.toBeInTheDocument();
  await userEvent.keyboard("{ArrowRight}");
  await expect.element(page.getByRole("menuitemradio", { name: "Standard" })).toHaveFocus();
  await userEvent.keyboard("{ArrowLeft}");
  await expect.element(page.getByRole("menuitemradio")).not.toBeInTheDocument();
  await expect.element(speed).toHaveFocus();

  await userEvent.click(screen.getByText("Auto-approve tools"));
  await expect
    .element(screen.getByRole("switch", { name: "Auto-approve tools" }))
    .toHaveAttribute("aria-checked", "true");

  await userEvent.click(screen.getByRole("button", { name: "Session Mode: Bypass Permissions" }));
  await userEvent.click(page.getByRole("menuitemradio", { name: "Plan" }));
  await expect
    .element(screen.getByRole("button", { name: "Session Mode: Plan" }))
    .toBeInTheDocument();
  await expect.element(page.getByRole("menuitemradio")).not.toBeInTheDocument();
});

it("says what Fast costs before it is picked", async () => {
  const cost = "Faster, billed to usage credits";
  const fast: ServerProviderModel = {
    slug: "fast",
    name: "Fast model",
    isCustom: false,
    capabilities: createModelCapabilities({
      optionDescriptors: [
        { id: "fastMode", label: "Fast Mode", type: "boolean", description: cost },
      ],
    }),
  };
  await using screen = await render(
    <ComposerPickerFooter
      traits={{ ...traitsInput([], () => {}), models: [fast], model: fast.slug }}
      runtimeMode="full-access"
      runtimeModeOptions={[]}
      onRuntimeModeChange={() => {}}
    />,
    { router: false }, // no routes involved
  );
  await userEvent.hover(screen.getByRole("radio", { name: "Fast" }));
  await expect.element(page.getByText(cost)).toBeVisible();
});

it("omits unknown OpenCode variant on the trigger while keeping known and reported values", async () => {
  const opencodeInstance = ProviderInstanceId.make("opencode");
  const openCodeModels: ReadonlyArray<ServerProviderModel> = [
    {
      slug: "opencode/ling",
      name: "Ling",
      isCustom: false,
      capabilities: createModelCapabilities({
        optionDescriptors: [
          {
            id: "variant",
            label: "Reasoning",
            type: "select",
            options: [
              { id: "none", label: "None" },
              { id: "thinking", label: "Thinking" },
              { id: "literal-unknown", label: "Unknown" },
            ],
          },
        ],
      }),
    },
    {
      slug: "opencode/with-window",
      name: "Windowed",
      isCustom: false,
      capabilities: createModelCapabilities({
        optionDescriptors: [
          {
            id: "variant",
            label: "Reasoning",
            type: "select",
            options: [
              { id: "low", label: "Low" },
              { id: "medium", label: "Medium", isDefault: true },
              { id: "high", label: "High" },
            ],
            currentValue: "medium",
          },
          {
            id: "contextWindow",
            label: "Context",
            type: "select",
            options: [{ id: "1m", label: "1M" }],
          },
        ],
      }),
    },
  ];
  const entries = deriveProviderInstanceEntries([
    {
      instanceId: opencodeInstance,
      driver: ProviderDriverKind.make("opencode"),
      displayName: "OpenCode",
      enabled: true,
      installed: true,
      version: null,
      status: "ready",
      auth: { status: "authenticated" },
      checkedAt: "2026-01-01T00:00:00.000Z",
      models: openCodeModels,
      slashCommands: [],
      skills: [],
    },
  ]);
  const optionsByInstance = new Map(entries.map((entry) => [entry.instanceId, entry.models]));
  const openCodeTraits = (
    model: string,
    modelOptions: ReadonlyArray<ProviderOptionSelection>,
    reportedModelSelection?: ModelSelection | null,
  ): TraitsSelectionInput => ({
    provider: ProviderDriverKind.make("opencode"),
    instanceId: opencodeInstance,
    models: openCodeModels,
    model,
    modelOptions,
    reportedModelSelection: reportedModelSelection ?? null,
    onModelOptionsChange: () => {},
  });

  function TriggerProbe(props: {
    readonly model?: string;
    readonly modelOptions: ReadonlyArray<ProviderOptionSelection>;
    readonly reported?: ModelSelection | null;
    readonly effortDisplay?: "bars" | "label";
  }) {
    const model = props.model ?? "opencode/ling";
    const traits = openCodeTraits(model, props.modelOptions, props.reported);
    const effort = describeComposerEffort(traits, props.effortDisplay ?? "label", "sm");
    return (
      <ProviderModelPicker
        environmentId={null}
        activeInstanceId={opencodeInstance}
        model={model}
        lockedProvider={null}
        instanceEntries={entries}
        modelOptionsByInstance={optionsByInstance}
        triggerSuffix={effort.suffix}
        triggerDetail={effort.detail}
        onInstanceModelChange={() => {}}
      />
    );
  }

  // No picked value and no reported value: model name only, no Unknown in text or aria-label.
  const emptyEffort = describeComposerEffort(openCodeTraits("opencode/ling", []), "label", "sm");
  expect(emptyEffort.suffix).toBeNull();
  expect(emptyEffort.detail).toBeNull();
  const emptyDefaultCatalog = describeComposerEffort(
    openCodeTraits("opencode/with-window", []),
    "label",
    "sm",
  );
  expect(emptyDefaultCatalog.suffix).toBeNull();
  expect(emptyDefaultCatalog.detail).toBeNull();

  await using emptyScreen = await render(<TriggerProbe modelOptions={[]} />, { router: false });
  const emptyTrigger = emptyScreen.getByRole("button", { name: "Ling" });
  await expect.element(emptyTrigger).toBeVisible();
  expect(emptyTrigger.element().textContent).toBe("Ling");
  expect(emptyTrigger.element().getAttribute("aria-label")).toBe("Ling");

  // Explicitly chosen option, including one genuinely labeled "Unknown", is shown.
  await using pickedScreen = await render(
    <TriggerProbe modelOptions={[{ id: "variant", value: "thinking" }]} />,
    { router: false },
  );
  const pickedTrigger = pickedScreen.getByRole("button", { name: "Ling, Thinking" });
  await expect.element(pickedTrigger).toHaveTextContent("LingThinking");

  await using literalUnknownScreen = await render(
    <TriggerProbe modelOptions={[{ id: "variant", value: "literal-unknown" }]} />,
    { router: false },
  );
  const literalTrigger = literalUnknownScreen.getByRole("button", { name: "Ling, Unknown" });
  await expect.element(literalTrigger).toHaveTextContent("LingUnknown");

  // Provider-reported variant value and reported "default" are both shown.
  const reportedThinking: ModelSelection = {
    instanceId: opencodeInstance,
    model: "opencode/ling",
    options: [{ id: "variant", value: "thinking" }],
  };
  await using reportedScreen = await render(
    <TriggerProbe modelOptions={[]} reported={reportedThinking} />,
    { router: false },
  );
  const reportedTrigger = reportedScreen.getByRole("button", { name: "Ling, Thinking" });
  await expect.element(reportedTrigger).toHaveTextContent("LingThinking");

  const reportedDefault: ModelSelection = {
    instanceId: opencodeInstance,
    model: "opencode/ling",
    options: [{ id: "variant", value: "default" }],
  };
  await using defaultScreen = await render(
    <TriggerProbe modelOptions={[]} reported={reportedDefault} effortDisplay="bars" />,
    { router: false },
  );
  const defaultTrigger = defaultScreen.getByRole("button", { name: "Ling, Default" });
  await expect.element(defaultTrigger).toHaveTextContent("LingDefault");

  // Context window with a selected value shows its label while an unset variant stays hidden.
  await using windowScreen = await render(
    <TriggerProbe
      model="opencode/with-window"
      modelOptions={[{ id: "contextWindow", value: "1m" }]}
    />,
    { router: false },
  );
  const windowTrigger = windowScreen.getByRole("button", { name: "Windowed, 1M" });
  await expect.element(windowTrigger).toHaveTextContent("Windowed1M");

  // Settings TraitsPicker omits "Unknown" when no variant value is selected or defaulted.
  await using settingsScreen = await render(
    <TraitsPicker
      provider={ProviderDriverKind.make("opencode")}
      models={openCodeModels}
      model="opencode/ling"
      modelOptions={[]}
      allowPromptInjectedEffort={false}
      onModelOptionsChange={() => {}}
    />,
    { router: false },
  );
  const settingsTrigger = settingsScreen.getByRole("button", { name: "Reasoning" });
  await expect.element(settingsTrigger).toBeVisible();
  expect(settingsTrigger.element().textContent).toBe("Reasoning");
  expect(settingsTrigger.element().textContent).not.toContain("Unknown");
});
