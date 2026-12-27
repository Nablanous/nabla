import {
  ProviderDriverKind,
  ProviderInstanceId,
  type ServerProvider,
  type ServerProviderReconnectNeededModel,
} from "@nabla-engine/contracts";
import { type ComponentProps, useState } from "react";
import { expect, it, vi } from "vite-plus/test";
import { userEvent } from "vite-plus/test/browser";

import { act, render } from "../../../test/render";
import { runLabsReconnect } from "../../nabla/labsReconnect";
import { ProviderModelsSection } from "./ProviderModelsSection";

function section(props: Partial<ComponentProps<typeof ProviderModelsSection>>) {
  return (
    <ProviderModelsSection
      instanceId={ProviderInstanceId.make("claude")}
      driverKind={ProviderDriverKind.make("claude")}
      models={[]}
      customModels={[]}
      canManageCustomModels
      hiddenModels={[]}
      favoriteModels={[]}
      modelOrder={[]}
      onChange={async () => true}
      onHiddenModelsChange={() => {}}
      onFavoriteModelsChange={() => {}}
      onToggleFavorite={() => {}}
      onModelOrderChange={() => {}}
      {...props}
    />
  );
}

it("lists favorites the provider no longer reports, or reports under a new key, so they can be unstarred", async () => {
  const onToggleFavorite = vi.fn();
  const slug = "labs:ep_1111111111111111@r7";
  await using screen = await render(
    section({
      models: [{ slug, name: "Demo", aliases: ["demo@r7"], isCustom: false, capabilities: null }],
      favoriteModels: ["retired-model", "demo@r7"],
      onToggleFavorite,
    }),
  );
  await screen.getByRole("button", { name: "Remove retired-model from favorites" }).click();
  await screen.getByRole("button", { name: "Remove Demo from favorites" }).click();
  expect(onToggleFavorite.mock.calls).toEqual([
    ["retired-model", []],
    [slug, ["demo@r7"]],
  ]);
  await expect
    .element(screen.getByRole("button", { name: "Remove demo@r7 from favorites" }))
    .not.toBeInTheDocument();
});

it("keeps custom model drafts until they save, so a failed save can be retried", async () => {
  const saves: Array<(saved: boolean) => void> = [];
  const onChange = () => new Promise<boolean>((resolve) => saves.push(resolve));
  const kept = { slug: "kept-model", name: "kept-model", capabilities: null };
  await using screen = await render(
    section({ onChange, models: [{ ...kept, isCustom: true }], customModels: [kept] }),
  );
  const addCustomModel = screen.getByRole("button", { name: "Add custom model" });
  const input = screen.getByRole("textbox");
  const add = screen.getByRole("button", { name: "Add", exact: true });

  await userEvent.click(addCustomModel);
  await userEvent.type(input, "my-model{Enter}");
  await expect.element(add).toBeDisabled();
  await userEvent.keyboard("{Enter}");
  expect(saves).toHaveLength(1);
  await act(() => saves[0]!(false));
  await expect.element(add).toBeEnabled();
  await expect.element(input).toHaveValue("my-model");

  await userEvent.click(add);
  await act(() => saves[1]!(true));
  await expect.element(input).not.toBeInTheDocument();

  // A save the user cancelled must not close the draft opened after it.
  await userEvent.click(addCustomModel);
  await userEvent.type(input, "other-model{Enter}");
  await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
  await userEvent.click(addCustomModel);
  await act(() => saves[2]!(true));
  await expect.element(add).toBeEnabled();

  await userEvent.click(screen.getByRole("button", { name: "Edit kept-model", exact: true }));
  const displayName = screen.getByRole("textbox", { name: "Display name", exact: true });
  await userEvent.fill(displayName, "Renamed");
  await userEvent.click(screen.getByRole("button", { name: "Save", exact: true }));
  await act(() => saves[3]!(false));
  await expect.element(displayName).toHaveValue("Renamed");
  await userEvent.click(screen.getByRole("button", { name: "Save", exact: true }));
  await act(() => saves[4]!(true));
  await expect.element(displayName).not.toBeInTheDocument();
});

it("keeps changes typed while an earlier save succeeds", async () => {
  const saves: Array<(saved: boolean) => void> = [];
  const onChange = () => new Promise<boolean>((resolve) => saves.push(resolve));
  const kept = { slug: "kept-model", name: "kept-model", capabilities: null };
  await using screen = await render(
    section({ onChange, models: [{ ...kept, isCustom: true }], customModels: [kept] }),
  );
  await screen.getByRole("button", { name: "Edit kept-model", exact: true }).click();
  const displayName = screen.getByRole("textbox", { name: "Display name", exact: true });
  const save = screen.getByRole("button", { name: "Save", exact: true });
  await userEvent.fill(displayName, "Submitted draft");
  await save.click();
  await userEvent.fill(displayName, "New draft");
  await act(() => saves[0]!(true));
  await expect.element(displayName).toHaveValue("New draft");
  await save.click();
  await act(() => saves[1]!(true));
  await expect.element(displayName).not.toBeInTheDocument();
});

it("keeps only the saved entries the server holds for reconnecting out of the list, and removes them on request", async () => {
  const onChange = vi.fn(async () => true);
  const onModelOrderChange = vi.fn();
  const onFavoriteModelsChange = vi.fn();
  const saved = { slug: "helper@r1", name: "helper@r1", capabilities: null };
  const plain = { slug: "foo@r1", name: "foo@r1", capabilities: null };
  await using screen = await render(
    section({
      instanceId: ProviderInstanceId.make("localModel"),
      driverKind: ProviderDriverKind.make("localModel"),
      models: [saved, plain].map((entry) => ({ ...entry, isCustom: true })),
      customModels: [saved, plain],
      favoriteModels: [saved.slug, plain.slug],
      modelOrder: [plain.slug, saved.slug],
      reconnectNeededModels: [
        { id: "labs-reconnect:saved:0", name: "helper", savedSlugs: [saved.slug] },
      ],
      onChange,
      onModelOrderChange,
      onFavoriteModelsChange,
    }),
  );

  const remove = screen.getByRole("button", { name: "Remove helper", exact: true });
  await expect.element(remove).toBeVisible();
  expect(screen.container.querySelectorAll("[data-labs-reconnect-entry]")).toHaveLength(1);
  // A favorite gets no stand-in row either: the reconnect row is its only row.
  const rowOf = (slug: string) => screen.container.querySelector(`[data-model-slug="${slug}"]`);
  expect(rowOf(saved.slug)).toBeNull();
  expect(rowOf(plain.slug)).not.toBeNull();

  await remove.click();
  expect(onChange).toHaveBeenCalledWith([plain]);
  expect(onModelOrderChange).toHaveBeenCalledWith([plain.slug]);
  expect(onFavoriteModelsChange).toHaveBeenCalledWith([plain.slug]);
});

it("surfaces failing Labs entries as reconnect-needed without deleting them or exposing raw key strings, and recovers after reconnect", async () => {
  const openExternal = vi.fn();
  const localInstanceId = ProviderInstanceId.make("localModel");
  const localDriver = ProviderDriverKind.make("localModel");
  const passingSlug = "labs:ep_2222222222222222@r4";
  const failingCustom = {
    slug: "labs:ep_3333333333333333@r1",
    name: "labs:ep_3333333333333333@r1",
    capabilities: null,
  };
  const reconnectEntry: ServerProviderReconnectNeededModel = {
    id: "labs-reconnect:ep_3333333333333333",
    name: "legacy-helper",
    savedSlugs: [failingCustom.slug],
    reconnectUrl: "http://127.0.0.1:47600/publish",
  };
  const failingKeyLeakEntry: ServerProviderReconnectNeededModel = {
    id: "labs-reconnect:ep_4444444444444444",
    name: "Model labs:ep_4444444444444444@r1",
    reconnectUrl: "http://127.0.0.1:9999/arbitrary/path",
  };

  let republished = false;
  function ReconnectHarness() {
    const [models, setModels] = useState<ServerProvider["models"]>([
      {
        slug: passingSlug,
        name: "steady-coder (Labs)",
        isCustom: false,
        capabilities: null,
      },
      {
        slug: "labs:ep_5555555555555555@r1",
        name: "Model labs:ep_5555555555555555@r1",
        isCustom: false,
        capabilities: null,
      },
      {
        slug: "broken-local",
        name: "Error: ECONNREFUSED 127.0.0.1:11434",
        isCustom: false,
        capabilities: null,
      },
    ]);
    const [reconnectNeeded, setReconnectNeeded] = useState<
      ReadonlyArray<ServerProviderReconnectNeededModel>
    >([reconnectEntry, failingKeyLeakEntry]);

    return section({
      instanceId: localInstanceId,
      driverKind: localDriver,
      models,
      customModels: [failingCustom],
      reconnectNeededModels: reconnectNeeded,
      onReconnectLabs: async (entry) => {
        await runLabsReconnect({
          instanceId: localInstanceId,
          entry,
          openExternal,
          refresh: async () => {
            const nextModels: ServerProvider["models"] = republished
              ? [
                  {
                    slug: passingSlug,
                    name: "steady-coder (Labs)",
                    isCustom: false,
                    capabilities: null,
                  },
                  {
                    slug: "labs:ep_3333333333333333@r2",
                    name: "legacy-helper (Labs)",
                    isCustom: false,
                    capabilities: null,
                  },
                ]
              : models;
            const nextReconnect = republished ? [] : reconnectNeeded;
            setModels(nextModels);
            setReconnectNeeded(nextReconnect);
            return [
              {
                instanceId: localInstanceId,
                driver: localDriver,
                enabled: true,
                installed: true,
                version: null,
                status: "ready",
                auth: { status: "authenticated" },
                checkedAt: "2026-01-01T00:00:00.000Z",
                models: nextModels,
                labsCatalogVerified: true,
                ...(nextReconnect.length > 0 ? { reconnectNeededModels: nextReconnect } : {}),
                slashCommands: [],
                skills: [],
              },
            ];
          },
        });
      },
    });
  }

  await using screen = await render(<ReconnectHarness />);

  await expect.element(screen.getByText("steady-coder (Labs)")).toBeVisible();
  await expect.element(screen.getByText("legacy-helper")).toBeVisible();
  // Embedded key string on failing entry falls back cleanly to default display label.
  await expect.element(screen.getByText("Nabla Labs model").first()).toBeVisible();
  await expect.element(screen.getByText("Reconnect needed", { exact: true }).first()).toBeVisible();

  // Design standard (docs/design-standard.md): the Reconnect rows stay neutral - no warning colour on the badge or icon.
  const reconnectRow = screen.container.querySelector("[data-labs-reconnect-entry]");
  const reconnectBadge = [...(reconnectRow?.querySelectorAll("span") ?? [])].find((el) => el.textContent === "Reconnect needed");
  expect(reconnectBadge?.className ?? "").not.toMatch(/warning/);
  expect(reconnectBadge?.className ?? "").toMatch(/bg-secondary/);
  expect(reconnectRow?.querySelector("svg")?.getAttribute("class") ?? "").not.toMatch(/text-warning/);

  // Favorite, move, and visibility aria-labels use sanitized display names, never raw keys or raw errors.
  for (const el of screen.container.querySelectorAll("[aria-label]")) {
    const aria = el.getAttribute("aria-label") ?? "";
    expect(aria).not.toMatch(/labs:|ep_[0-9a-f]{16}|@labs|ECONNREFUSED|Error:/i);
  }
  await expect
    .element(screen.getByRole("button", { name: "Add Nabla Labs model to favorites", exact: true }))
    .toBeVisible();
  await expect
    .element(screen.getByRole("button", { name: "Add Local model to favorites", exact: true }))
    .toBeVisible();
  await expect
    .element(screen.getByRole("button", { name: "Move Nabla Labs model up", exact: true }))
    .toBeInTheDocument();
  await expect
    .element(screen.getByRole("button", { name: "Move Nabla Labs model down", exact: true }))
    .toBeInTheDocument();
  await expect
    .element(
      screen.getByRole("switch", {
        name: "Show Nabla Labs model in the model picker",
        exact: true,
      }),
    )
    .toBeInTheDocument();

  // Entry with mismatched/arbitrary descriptor URL opens nothing extra (stays in reconnect-needed).
  const reconnectButtons = screen.getByRole("button", { name: "Reconnect", exact: true });
  await reconnectButtons.nth(1).click();
  expect(openExternal).not.toHaveBeenCalled();

  // Entry with server-provided verified publish URL opens verified origin + /publish before republish.
  const firstReconnectButton = reconnectButtons.first();
  await expect.element(firstReconnectButton).toBeVisible();
  await firstReconnectButton.click();
  await vi.waitFor(() =>
    expect(openExternal).toHaveBeenCalledWith("http://127.0.0.1:47600/publish"),
  );

  // Rendered DOM never exposes raw Labs keys, endpoint IDs, or raw error text.
  const textContent = screen.container.textContent ?? "";
  expect(textContent).not.toMatch(/labs:/i);
  expect(textContent).not.toMatch(/ep_[0-9a-f]{16}/i);
  expect(textContent).not.toMatch(/@labs/i);
  expect(textContent).not.toMatch(/ECONNREFUSED|Error:|Exception/i);

  // Failing entry has no active toggle switch or favorite star button.
  await expect
    .element(screen.getByRole("button", { name: /legacy-helper.*favorites/i }))
    .not.toBeInTheDocument();

  // Second click after republish: validated model reappears live and reconnect-needed clears without opening a tab.
  republished = true;
  await firstReconnectButton.click();

  await expect.element(screen.getByText("legacy-helper (Labs)")).toBeVisible();
  await expect
    .element(screen.getByRole("button", { name: "Reconnect", exact: true }))
    .not.toBeInTheDocument();
  expect(openExternal).toHaveBeenCalledTimes(1);
  expect(screen.container.textContent ?? "").not.toMatch(/labs:|ep_[0-9a-f]{16}/i);
});
