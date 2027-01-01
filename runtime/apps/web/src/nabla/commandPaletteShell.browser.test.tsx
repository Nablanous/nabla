import { expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { act, render } from "../../test/render";
import { openCommandPalette } from "../commandPaletteBus";
import { useCommandPaletteStore } from "../commandPaletteStore";
import { CommandPaletteShell } from "./CommandPaletteShell";

vi.mock("../state/entities", async (original) => ({
  ...(await original<typeof import("../state/entities")>()),
  useProjects: () => [],
  useVisibleThreadShells: () => [],
  useDelegatedUnderParent: () => new Set<string>(),
}));

it("loads the palette when it is first opened and holds the page still while it is open", async () => {
  useCommandPaletteStore.setState(useCommandPaletteStore.getInitialState(), true);
  await using screen = await render(
    <CommandPaletteShell>
      <button type="button">Behind</button>
    </CommandPaletteShell>,
  );
  const behind = screen.container.querySelector("button")!;
  const palette = page.getByTestId("command-palette");
  for (const _time of ["first", "second"]) {
    expect(behind.closest("[inert]")).toBeNull();
    await act(() => openCommandPalette());
    await expect.element(palette).toBeVisible();
    expect(behind.closest("[inert]")).not.toBeNull();
    await userEvent.keyboard("{Escape}");
    await expect.element(palette).not.toBeInTheDocument();
  }
  expect(behind.closest("[inert]")).toBeNull();
});
