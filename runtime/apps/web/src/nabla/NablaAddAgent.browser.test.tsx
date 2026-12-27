import { EnvironmentId, type AcpRegistrySearchAgent } from "@nabla-engine/contracts";
import { describe, expect, it, vi } from "vite-plus/test";

import { act, render } from "../../test/render";

const actions = vi.hoisted(() => ({ toast: vi.fn(), onOpenChange: vi.fn() }));
const settingsHooks = vi.hoisted(() => ({
  read: vi.fn(() => ({ providerInstances: {} })),
  mutate: vi.fn(),
}));
const preparedAgent = vi.hoisted((): AcpRegistrySearchAgent => ({
  id: "kilo",
  name: "Kilo Code",
  version: "4.2.0",
  description: "Kilo ACP agent",
  authors: ["Kilo"],
  license: "Apache-2.0",
  website: null,
  repository: null,
  icon: null,
  distribution: "binary",
  integrity: "sha256",
}));

vi.mock(import("../hooks/useSettings"), async (original) => ({
  ...(await original()),
  useEnvironmentSettings: settingsHooks.read as never,
  usePersistEnvironmentProviderInstanceMutation: (() => settingsHooks.mutate) as never,
}));
vi.mock(import("../state/session"), async (original) => {
  const hasScope = () => true;
  return {
    ...(await original()),
    useEnvironmentScope: hasScope as never,
    readEnvironmentScope: hasScope as never,
  };
});
vi.mock(import("../components/ui/toast"), async (original) => {
  const actual = await original();
  return { ...actual, toastManager: { ...actual.toastManager, add: actions.toast } };
});
vi.mock(import("../components/settings/AcpRegistrySearchStep"), async (original) => ({
  ...(await original()),
  AcpRegistrySearchStep: ((props: { onPrepared: (agent: AcpRegistrySearchAgent) => void }) => (
    <button type="button" onClick={() => props.onPrepared(preparedAgent)}>
      Use Kilo Code
    </button>
  )) as never,
}));
vi.mock(import("../components/settings/ProviderWizardAuthenticationStep"), async (original) => ({
  ...(await original()),
  ProviderWizardAuthenticationStep: () => <section aria-label="Sign-in step" />,
}));

import { AddProviderInstanceDialog } from "../components/settings/AddProviderInstanceDialog";

const environmentId = EnvironmentId.make("primary");

const radio = (label: string) =>
  [...document.querySelectorAll<HTMLElement>('[role="radio"]')].find(
    (element) => element.textContent?.trim() === label,
  );
const click = (label: string) =>
  act(async () =>
    [...document.querySelectorAll("button")]
      .find((element) => element.textContent?.trim() === label)!
      .click(),
  );

describe("Agent Hub's add page (interface 6c)", () => {
  it("leaves Claude Code and Codex to Agent Hub and adds an agent switched off", async () => {
    settingsHooks.mutate.mockReset().mockResolvedValue({ _tag: "Success", value: {} });
    await using _screen = await render(
      <AddProviderInstanceDialog
        open
        environmentId={environmentId}
        environmentLabel="This computer"
        showMoreProviders
        nablaAgentHub
        onOpenChange={actions.onOpenChange}
      />,
    );

    expect(document.body.textContent).toContain("Add an agent");
    expect(document.body.textContent).not.toContain("Add provider");
    expect(radio("Codex")).toBeUndefined();
    expect(radio("Claude")).toBeUndefined();
    expect(radio("OpenCode")).toBeDefined();

    await click("Use Kilo Code");
    await click("Continue to sign-in");
    expect(settingsHooks.mutate).toHaveBeenCalledWith({
      operation: "create",
      instanceId: "acpRegistry_kilo_code",
      instance: expect.objectContaining({ driver: "acpRegistry", enabled: false }),
    });
  });

  it("keeps upstream's dialog as it was outside Agent Hub", async () => {
    await using _screen = await render(
      <AddProviderInstanceDialog
        open
        environmentId={environmentId}
        environmentLabel="This computer"
        onOpenChange={actions.onOpenChange}
      />,
    );
    expect(document.body.textContent).toContain("Add provider");
    expect(radio("Codex")).toBeDefined();
  });
});
