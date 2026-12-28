import "~/index.css";

import {
  EnvironmentId,
  ProviderDriverKind,
  ProviderInstanceId,
  type ServerProvider,
} from "@nabla-engine/contracts";
import { expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { makeTestNablaHost } from "../../test/nablaHost";
import { render } from "../../test/render";
import { ModelPickerSidebar } from "../components/chat/ModelPickerSidebar";
import { ProviderModelPicker } from "../components/chat/ProviderModelPicker";
import { deriveProviderInstanceEntries } from "../providerInstances";
import { AppAtomRegistryProvider } from "../rpc/atomRegistry";
import { setNablaEmbedded } from "./nablaEmbedded";
import { setNablaHost } from "./native/host";

const provider = (driver: string, displayName: string, ready: boolean): ServerProvider => ({
  instanceId: ProviderInstanceId.make(driver),
  driver: ProviderDriverKind.make(driver),
  displayName,
  enabled: true,
  installed: true,
  version: null,
  status: ready ? "ready" : "error",
  auth: { status: ready ? "authenticated" : "unauthenticated" },
  checkedAt: "2026-01-01T00:00:00.000Z",
  models: [],
  slashCommands: [],
  skills: [],
});

it("stands a signed-out program after the providers, once, and opens its sign-in", async () => {
  const host = makeTestNablaHost();
  setNablaHost(host);
  setNablaEmbedded(true);
  using _nabla = {
    [Symbol.dispose]: () => {
      setNablaHost(null);
      setNablaEmbedded(false);
    },
  };
  const onRequestClose = vi.fn();
  await using _picker = await render(
    <AppAtomRegistryProvider>
      <ModelPickerSidebar
        selectedInstanceId={ProviderInstanceId.make("claudeAgent")}
        onSelectInstance={vi.fn()}
        onFocusSearch={vi.fn()}
        onRequestClose={onRequestClose}
        instanceEntries={deriveProviderInstanceEntries([
          provider("codex", "Codex", false),
          provider("claudeAgent", "Claude", true),
        ])}
        signIns={[
          {
            agentId: "codex",
            name: "Codex",
            driver: ProviderDriverKind.make("codex"),
            instanceId: ProviderInstanceId.make("codex"),
          },
          {
            agentId: "claude-work",
            name: "Claude Work",
            driver: ProviderDriverKind.make("claudeAgent"),
            instanceId: null,
            computer: { environmentId: EnvironmentId.make("e-laptop"), name: "Laptop" },
          },
        ]}
      />
    </AppAtomRegistryProvider>,
  );

  const rail = page.getByRole("toolbar", { name: "Providers" });
  const names = rail
    .getByRole("button")
    .elements()
    .map((row) => row.textContent);
  expect(names).toEqual(["Favorites", "Claude", "Codex", "Claude Work", "Manage agents"]);

  await userEvent.click(rail.getByRole("button", { name: "Sign in to Codex" }));
  expect(onRequestClose).toHaveBeenCalledOnce();
  // One on another computer says which before the press, and asks for that one.
  await userEvent.click(rail.getByRole("button", { name: "Sign in to Claude Work on Laptop" }));
  expect(host.openPlace.mock.calls).toEqual([
    [{ place: "agents", agentId: "codex", signIn: true }],
    [{ place: "agents", agentId: "claude-work", signIn: true, environmentId: "e-laptop" }],
  ]);
});

it("opens the picker of a chat on a signed-out program where a model can be picked", async () => {
  const codex = ProviderInstanceId.make("codex");
  const claude = provider("claudeAgent", "Claude", true);
  const entries = deriveProviderInstanceEntries([
    { ...provider("codex", "Codex", false), enabled: false, status: "disabled" },
    {
      ...claude,
      models: [
        { slug: "claude-opus-5-6", name: "Claude Opus 5.6", isCustom: false, capabilities: {} },
      ],
    },
  ]);
  await using screen = await render(
    <ProviderModelPicker
      environmentId={null}
      activeInstanceId={codex}
      model="gpt-6.3-astra"
      lockedProvider={null}
      instanceEntries={entries}
      modelOptionsByInstance={new Map(entries.map((entry) => [entry.instanceId, entry.models]))}
      triggerAriaLabel="Choose model"
      onInstanceModelChange={vi.fn()}
    />,
  );
  await screen.getByRole("button", { name: "Choose model" }).click();
  await expect.element(page.getByRole("option", { name: /Claude Opus 5\.6/ })).toBeVisible();
});
