import { expect, it, vi } from "vite-plus/test";

import { useSettingsScope } from "../components/settings/SettingsScopeContext";
import { useEnvironmentQuery } from "../state/query";
import { act, fakeTimers, render } from "../../test/render";
import { AfterToolScan } from "./AfterToolScan";

vi.mock("../components/settings/SettingsScopeContext", { spy: true });
vi.mock("../state/query", { spy: true });

it("holds the settings below the tools two seconds at most for a tool that never answers", async () => {
  vi.mocked(useSettingsScope).mockReturnValue({
    environment: null,
  } as ReturnType<typeof useSettingsScope>);
  vi.mocked(useEnvironmentQuery).mockReturnValue({
    data: null,
    isPending: true,
  } as ReturnType<typeof useEnvironmentQuery>);
  using _timers = fakeTimers();
  await using screen = await render(<AfterToolScan>Worktrees</AfterToolScan>, { router: false });
  await act(() => vi.advanceTimersByTime(1_999));
  expect(screen.container.textContent).toBe("");
  await act(() => vi.advanceTimersByTime(1));
  expect(screen.container.textContent).toBe("Worktrees");
});
