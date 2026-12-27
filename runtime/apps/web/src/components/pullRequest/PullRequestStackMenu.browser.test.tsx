import { sourceControlClients } from "@nabla-engine/client-runtime/source-control-clients";
import { EnvironmentId, ProjectId } from "@nabla-engine/contracts";
import { expect, it, vi } from "vite-plus/test";
import { page } from "vite-plus/test/browser";

const state = vi.hoisted(() => ({ detail: "", runAction: vi.fn() }));

vi.mock(import("~/state/use-atom-command"), async () => {
  const { PullRequestOperationError } = await import("@nabla-engine/contracts");
  const { Cause } = await import("effect");
  const { AsyncResult } = await import("effect/reactivity");
  return {
    useAtomCommand: (() =>
      state.runAction.mockImplementation(async () =>
        AsyncResult.failure(
          Cause.fail(
            new PullRequestOperationError({ operation: "runAction", detail: state.detail }),
          ),
        ),
      )) as never,
  };
});

import "~/index.css";
import { render } from "../../../test/render";
import { ToastProvider } from "../ui/toast";
import { PullRequestStackMenu } from "./PullRequestStackMenu";

function setup(detail: string) {
  state.detail = detail;
  state.runAction.mockReset();
}

const StackMenu = ({ headSha = "abc123" }: { headSha?: string }) => (
  <ToastProvider>
    <PullRequestStackMenu
      environmentId={EnvironmentId.make("environment")}
      reference={{
        projectId: ProjectId.make("project"),
        repository: "owner/repository",
        number: 2,
      }}
      hostLabel="GitHub"
      terminology={sourceControlClients.get("github").changeRequest}
      stack={{
        id: "stack",
        number: 1,
        url: "https://github.com/owner/repository/stack/1",
        base: "main",
        layers: [{ number: 2, headBranch: "feature", headSha, state: "open" }],
      }}
      canMerge
      stale={false}
      canRebase
      pullRequestUrl="https://github.com/owner/repository/pull/2"
      onActed={() => {}}
    />
  </ToastProvider>
);

const HEAD_MOVED = "The stack head moved. Refresh the stack before trying again.";

it.each([
  { label: "Rebase stack", detail: HEAD_MOVED, description: HEAD_MOVED },
  {
    label: "Rebase stack",
    detail: "GitHub CLI command failed.",
    description: "The host refused the rebase. Resolve the first conflicting layer and try again.",
  },
])("$label refused with $detail shows $description", async (row) => {
  setup(row.detail);
  await using screen = await render(<StackMenu />);
  if (row.label === "Rebase stack") {
    await screen.getByRole("button", { name: "Stack 1, layer 1 of 1" }).click();
    await page.getByRole("menuitem", { name: row.label }).click();
  } else {
    await screen.getByRole("button", { name: row.label, exact: true }).click();
  }
  await page.getByRole("dialog").getByRole("button", { name: row.label, exact: true }).click();
  await page.getByRole("button", { name: "Show details" }).click();
  await expect.element(page.getByText(row.description, { exact: true })).toBeInTheDocument();
});

it("offers to review the stack on GitHub instead of merging unseen layers", async () => {
  setup(HEAD_MOVED);
  await using screen = await render(<StackMenu />);
  await expect
    .element(screen.getByRole("button", { name: "Review and merge on GitHub" }))
    .toBeVisible();
  expect(state.runAction).not.toHaveBeenCalled();
});

it("warns about rewritten history and partial rebase results before confirming", async () => {
  setup(HEAD_MOVED);
  await using screen = await render(<StackMenu />);
  await screen.getByRole("button", { name: "Stack 1, layer 1 of 1" }).click();
  await page.getByRole("menuitem", { name: "Rebase stack" }).click();
  const dialog = page.getByRole("dialog");
  await expect.element(dialog.getByText(/rewrites branch history/i)).toBeVisible();
  await expect.element(dialog.getByText(/earlier layers may already be updated/i)).toBeVisible();
  expect(state.runAction).not.toHaveBeenCalled();
});

it("uses shared borderless secondary and token-driven primary buttons without hardcoded colors", async () => {
  const hardcoded =
    /(?:^|\s)(?:bg|border|text)-(?:blue|sky|indigo|slate|gray|zinc|neutral)-\d|\bborder-input\b/;
  setup(HEAD_MOVED);
  await using screen = await render(<StackMenu />);

  const reviewBtn = (await screen
    .getByRole("button", { name: "Review and merge on GitHub" })
    .element()) as HTMLElement;
  expect(reviewBtn.dataset.slot).toBe("button");
  expect(reviewBtn.className).not.toMatch(hardcoded);
  expect(reviewBtn.className).toContain("bg-secondary");
  expect(reviewBtn.className).toContain("border-transparent");
  expect(getComputedStyle(reviewBtn).borderTopColor).toBe("rgba(0, 0, 0, 0)");
  expect(getComputedStyle(reviewBtn).boxShadow).toBe("none");

  await screen.getByRole("button", { name: "Stack 1, layer 1 of 1" }).click();
  await page.getByRole("menuitem", { name: "Rebase stack" }).click();
  const dialog = page.getByRole("dialog");
  const cancelBtn = (await dialog
    .getByRole("button", { name: "Cancel", exact: true })
    .element()) as HTMLElement;
  expect(cancelBtn.dataset.slot).toBe("button");
  expect(cancelBtn.className).not.toMatch(hardcoded);
  expect(cancelBtn.className).toContain("bg-secondary");
  expect(cancelBtn.className).toContain("border-transparent");
  expect(getComputedStyle(cancelBtn).borderTopColor).toBe("rgba(0, 0, 0, 0)");
  expect(getComputedStyle(cancelBtn).boxShadow).toBe("none");

  const rebaseBtn = (await dialog
    .getByRole("button", { name: "Rebase stack", exact: true })
    .element()) as HTMLElement;
  expect(rebaseBtn.dataset.slot).toBe("button");
  expect(rebaseBtn.className).not.toMatch(hardcoded);
  expect(rebaseBtn.className).toContain("bg-primary");
  document.documentElement.style.setProperty("--primary", "#1d1d1f");
  try {
    expect(getComputedStyle(rebaseBtn).backgroundColor).toBe("rgb(29, 29, 31)");
  } finally {
    document.documentElement.style.removeProperty("--primary");
  }
});
