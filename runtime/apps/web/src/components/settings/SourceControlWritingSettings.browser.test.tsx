import { render } from "../../../test/render";
import {
  EnvironmentId,
  ProjectId,
  ProviderDriverKind,
  ProviderInstanceId,
  type ServerProvider,
  type UnifiedSettings,
} from "@nabla-engine/contracts";
import { DEFAULT_UNIFIED_SETTINGS } from "@nabla-engine/contracts/settings";
import { StrictMode, type ReactNode } from "react";
import { describe, expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import "../../index.css";
import type { ScopedSettingsPatch } from "./scopedSettings";

type WritingStyle = typeof DEFAULT_UNIFIED_SETTINGS.sourceControlWritingStyle;
const state = vi.hoisted(() => ({
  styles: [] as WritingStyle[],
  /** One project's settings and its environment's providers; null for no environment. */
  project: null as {
    readonly settings: Partial<UnifiedSettings>;
    readonly providers: ReadonlyArray<ServerProvider>;
  } | null,
  updateSettings: vi.fn<(patch: ScopedSettingsPatch) => void>(),
}));

vi.mock(import("@tanstack/react-router"), async (original) => ({
  ...(await original()),
  useNavigate: (() => vi.fn()) as never,
}));
vi.mock(import("./useScopedSettings"), async (original) => ({
  ...(await original()),
  useScopedSettings: (() => ({
    ...DEFAULT_UNIFIED_SETTINGS,
    sourceControlWritingStyle: state.styles[0],
    ...state.project?.settings,
  })) as never,
  useScopedSettingsMixed: (keys) =>
    !keys.includes("reviewGuidesEnabled") &&
    JSON.stringify(state.styles[0]) !== JSON.stringify(state.styles[1]),
  useUpdateScopedSettings: () => state.updateSettings,
}));
vi.mock(import("./SettingsScopeContext"), async (original) => ({
  ...(await original()),
  useSettingsScope: (() => {
    const environment = state.project && { environmentId, serverConfig: {} };
    return {
      scope: { kind: "all", environmentIds: [] },
      environment,
      connectedEnvironments: environment ? [environment] : [],
      targets: state.styles.map((style) => ({
        settings: { ...DEFAULT_UNIFIED_SETTINGS, sourceControlWritingStyle: style },
      })),
      target: environment && { environmentId, projectId },
    };
  }) as never,
}));
vi.mock(import("../../state/environments"), async (original) => ({
  ...(await original()),
  useEnvironmentProviders: () => new Map([[environmentId, state.project?.providers ?? []]]),
}));
vi.mock(import("./settingsLayout"), async (original) => ({
  ...(await original()),
  SettingsRow: ({ title, control, resetAction, children }) => (
    <div>
      <h3>{title}</h3>
      {control}
      {resetAction}
      {children}
    </div>
  ),
  SettingsSection: (({ children }: { children: ReactNode }) => children) as never,
}));

import { SourceControlWritingSettingsSection } from "./SourceControlWritingSettings";

const environmentId = EnvironmentId.make("environment-1");
const projectId = ProjectId.make("project-1");

const resetButton = (label: string) =>
  page.getByRole("button", { name: `Reset ${label} to default` });

const content = () => (
  <StrictMode>
    <SourceControlWritingSettingsSection />
  </StrictMode>
);

async function setup() {
  state.project = null;
  state.styles = [
    {
      ...DEFAULT_UNIFIED_SETTINGS.sourceControlWritingStyle,
      mode: "custom",
      customInstructions: "First environment instructions",
      followChangeRequestTemplates: true,
    },
    {
      ...DEFAULT_UNIFIED_SETTINGS.sourceControlWritingStyle,
      mode: "custom",
      customInstructions: "Second environment instructions",
      followChangeRequestTemplates: false,
    },
  ];
  const screen = await render(content());
  state.updateSettings.mockReset().mockImplementation((patch) => {
    state.styles = state.styles.map((style) => ({ ...style, ...patch.sourceControlWritingStyle }));
    void screen.rerender(content());
  });
  return screen;
}

describe("mixed source control instructions", () => {
  it("resets mixed template preferences without replacing each environment's instructions", async () => {
    await using _screen = await setup();
    const initialInstructions = state.styles.map(({ mode, customInstructions }) => ({
      mode,
      customInstructions,
    }));

    await userEvent.click(page.getByRole("button", { name: "Advanced" }));
    // Mid-open, Playwright scrolls the clipped panel to reach the button, then the growing panel
    // shifts it between press and release and the click misses. Wait until the panel shows it.
    await expect.element(resetButton("pull request templates")).toBeInViewport({ ratio: 1 });
    await userEvent.click(resetButton("pull request templates"));

    expect(state.updateSettings).toHaveBeenCalledTimes(1);
    expect(state.styles.map((style) => style.followChangeRequestTemplates)).toEqual([
      DEFAULT_UNIFIED_SETTINGS.sourceControlWritingStyle.followChangeRequestTemplates,
      DEFAULT_UNIFIED_SETTINGS.sourceControlWritingStyle.followChangeRequestTemplates,
    ]);
    expect(
      state.styles.map(({ mode, customInstructions }) => ({ mode, customInstructions })),
    ).toEqual(initialInstructions);
  });
});

describe("writer and review guide models with the text generation default turned off for the project", () => {
  const instance = (id: string, driver: string, slug: string): ServerProvider => ({
    instanceId: ProviderInstanceId.make(id),
    driver: ProviderDriverKind.make(driver),
    enabled: true,
    installed: true,
    version: null,
    status: "ready",
    auth: { status: "authenticated" },
    checkedAt: "2026-01-01T00:00:00.000Z",
    models: [{ slug, name: slug, isCustom: false, isDefault: true, capabilities: {} }],
    slashCommands: [],
    skills: [],
  });
  const local = instance("localModel", "localModel", "labs:ep_1111111111111111@r7");
  const codex = instance("codex", "codex", "gpt-6-luna");
  const onCodex = { instanceId: codex.instanceId, model: "gpt-6-luna" };

  async function setupProject(settings: Partial<UnifiedSettings>) {
    state.styles = [DEFAULT_UNIFIED_SETTINGS.sourceControlWritingStyle];
    state.project = {
      providers: [local, codex],
      settings: {
        providerInstances: {
          [local.instanceId]: { driver: local.driver },
          [codex.instanceId]: { driver: codex.driver },
        },
        projectSettingsOverrides: {
          [projectId]: { providerInstances: { [local.instanceId]: { enabled: false } } },
        },
        textGenerationModelSelection: {
          instanceId: local.instanceId,
          model: local.models[0]!.slug,
        },
        reviewGuidesEnabled: true,
        ...settings,
      },
    };
    state.updateSettings.mockReset();
    const screen = await render(content());
    await userEvent.click(page.getByRole("button", { name: "Advanced" }));
    return screen;
  }

  it("keeps the pickers of models that run on another instance", async () => {
    await using _screen = await setupProject({
      sourceControlWriterModelSelection: onCodex,
      reviewGuideModelSelection: onCodex,
    });
    await expect
      .element(page.getByRole("button", { name: "Source control writer model" }))
      .toBeVisible();
    await expect.element(page.getByRole("button", { name: "Review guide model" })).toBeVisible();
    await expect
      .element(page.getByText("No text generation providers available."))
      .not.toBeInTheDocument();
  });

  it("starts a separate model on an instance that runs", async () => {
    await using _screen = await setupProject({});
    await page.getByRole("switch", { name: "Use a separate source control writer model" }).click();
    await page.getByRole("switch", { name: "Use a separate review guide model" }).click();
    expect(state.updateSettings.mock.calls).toEqual([
      [{ sourceControlWriterModelSelection: expect.objectContaining(onCodex) }],
      [{ reviewGuideModelSelection: expect.objectContaining(onCodex) }],
    ]);
  });
});
