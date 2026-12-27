import "~/index.css";
import { RunId } from "@nabla-engine/contracts";
import { expect, it, vi } from "vite-plus/test";
import { page } from "vite-plus/test/browser";

import { ChangedFilesCard } from "../components/chat/ChangedFilesTree";
import { render } from "../../test/render";

const changed = (path: string, additions: number) => ({
  path,
  kind: "modified",
  additions,
  deletions: 0,
});
const totals = { count: 233, additions: 11_000, deletions: 361 };

it("counts a chat's own changes and keeps the folder's apart from them", async () => {
  const openDiff = vi.fn();
  const runId = RunId.make("run-1");
  await using _card = await render(
    <ChangedFilesCard
      runId={runId}
      files={[changed("reviews/film.md", 12)]}
      totals={totals}
      own={{ count: 1, additions: 12, deletions: 0 }}
      allDirectoriesExpanded
      resolvedTheme="light"
      onToggleAllDirectories={() => {}}
      onOpenTurnDiff={openDiff}
    />,
  );
  await expect.element(page.getByText("1 changed file", { exact: true })).toBeVisible();
  await expect.element(page.getByText("film.md")).toBeVisible();
  await page.getByRole("button", { name: "232 more changed in this folder" }).click();
  expect(openDiff).toHaveBeenCalledWith(runId, "reviews/film.md");
});

it("does not call the folder's changes the chat's when none is", async () => {
  await using _card = await render(
    <ChangedFilesCard
      runId={RunId.make("run-1")}
      files={[changed("scenes/one.ts", 9)]}
      totals={totals}
      own={{ count: 0, additions: 0, deletions: 0 }}
      allDirectoriesExpanded
      resolvedTheme="light"
      onToggleAllDirectories={() => {}}
      onOpenTurnDiff={() => {}}
    />,
  );
  await expect.element(page.getByText("233 files changed in this folder")).toBeVisible();
});
