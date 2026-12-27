import "~/index.css";

import {
  EnvironmentId,
  GitCommandError,
  ThreadId,
  type VcsStatusResult,
} from "@nabla-engine/contracts";
import * as Cause from "effect/Cause";
import { AsyncResult, Atom } from "effect/reactivity";
import { expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

const runAction = vi.hoisted(() => vi.fn());
const refresh = vi.hoisted(() => vi.fn());
const showScopedToast = vi.hoisted(() => ({ current: false }));

vi.mock(import("~/hooks/useThreadRouteTarget"), async (original) => ({
  ...(await original()),
  useThreadRouteTarget: () =>
    showScopedToast.current
      ? {
          kind: "server",
          threadRef: {
            environmentId: EnvironmentId.make("environment"),
            threadId: ThreadId.make("thread"),
          },
        }
      : null,
}));

vi.mock(import("~/state/vcs"), async (importOriginal) => {
  const actual = await importOriginal();
  return {
    ...actual,
    vcsEnvironment: {
      ...actual.vcsEnvironment,
      status: (() => statusAtom) as never,
      refreshLocalStatusForPicker: { label: "refresh", run: () => refresh() } as never,
    },
    vcsActionManager: {
      ...actual.vcsActionManager,
      runStackedAction: () => ({ label: "run", run: async (_registry, input) => runAction(input) }),
    },
  };
});
vi.mock(import("~/state/session"), async (importOriginal) => ({
  ...(await importOriginal()),
  useEnvironmentScope: () => true,
  readEnvironmentScope: () => true,
}));

import { act, render } from "../../test/render";
import GitActionsControl from "../components/GitActionsControl";
import { ToastProvider } from "../components/ui/toast";
import { appAtomRegistry, AppAtomRegistryProvider } from "../rpc/atomRegistry";
import { NablaNewCommitsNotice } from "./NablaNewCommits";

const changed = (...paths: string[]) =>
  AsyncResult.success({
    isRepo: true,
    hasPrimaryRemote: true,
    isDefaultRef: false,
    refName: "feature",
    revision: "feature as shown",
    hasWorkingTreeChanges: true,
    prReview: {
      refName: "feature",
      defaultBranch: "main",
      baseBranch: "main",
      featureBaseBranch: "main",
    },
    workingTree: {
      reviewTree: `${paths.join(",")} tree`,
      files: paths.map((path) => ({
        path,
        insertions: 1,
        deletions: 0,
        revision: `${path} as shown`,
      })),
      insertions: paths.length,
      deletions: 0,
    },
    hasUpstream: true,
    aheadCount: 0,
    behindCount: 0,
    pr: null,
  } satisfies VcsStatusResult);
const statusAtom = Atom.make<AsyncResult.AsyncResult<VcsStatusResult>>(changed()).pipe(
  Atom.keepAlive,
);

function setup(...paths: string[]) {
  showScopedToast.current = false;
  appAtomRegistry.set(statusAtom, changed(...paths));
  refresh.mockReset().mockImplementation(async () => appAtomRegistry.get(statusAtom));
  runAction
    .mockReset()
    .mockReturnValue(AsyncResult.failure(Cause.fail(new Error("A commit hook failed."))));
}

const Panel = ({ cwd = "/repository" }: { cwd?: string }) => (
  <AppAtomRegistryProvider>
    <ToastProvider>
      <GitActionsControl
        gitCwd={cwd}
        activeThreadRef={{
          environmentId: EnvironmentId.make("environment"),
          threadId: ThreadId.make("thread"),
        }}
        showChanges={false}
      />
    </ToastProvider>
  </AppAtomRegistryProvider>
);

const dialog = page.getByRole("dialog", { name: "Commit changes" });
const file = (path: string) => dialog.getByRole("button", { name: `Open ${path} in editor` });
const openCommitDialog = async () => {
  await userEvent.click(page.getByRole("button", { name: "Git action options" }));
  await userEvent.click(page.getByRole("menuitem", { name: "Commit" }));
};
const commit = () => userEvent.click(dialog.getByRole("button", { name: "Commit", exact: true }));

it("confirms only what the dialog showed when the checkout changes under it", async () => {
  setup("shown.txt");
  await using _screen = await render(<Panel />);
  await openCommitDialog();
  await expect.element(file("shown.txt")).toBeVisible();

  await act(() => appAtomRegistry.set(statusAtom, changed("late.txt", "shown.txt")));
  await commit();
  expect(runAction).toHaveBeenCalledExactlyOnceWith(
    expect.objectContaining({
      expected: {
        revision: "feature as shown",
        reviewTree: "shown.txt tree",
        files: [{ path: "shown.txt", revision: "shown.txt as shown" }],
      },
    }),
  );
});

it("commits what the dialog shows while its fresh read is still out", async () => {
  setup("shown.txt");
  refresh.mockReturnValue(new Promise(() => {}));
  await using _screen = await render(<Panel />);
  await openCommitDialog();
  await expect.element(file("shown.txt")).toBeVisible();
  await act(() => appAtomRegistry.set(statusAtom, changed("late.txt", "shown.txt")));
  await commit();

  expect(runAction).toHaveBeenCalledExactlyOnceWith(
    expect.objectContaining({
      expected: {
        revision: "feature as shown",
        reviewTree: "shown.txt tree",
        files: [{ path: "shown.txt", revision: "shown.txt as shown" }],
      },
    }),
  );
});

it("passes the reviewed tree and base with the quick PR action", async () => {
  setup("shown.txt");
  await using _screen = await render(<Panel cwd="/review-base" />);
  await userEvent.click(page.getByRole("button", { name: "Commit, push & PR" }));
  expect(runAction).toHaveBeenCalledExactlyOnceWith(
    expect.objectContaining({
      expected: {
        revision: "feature as shown",
        reviewTree: "shown.txt tree",
        prReview: {
          refName: "feature",
          defaultBranch: "main",
          baseBranch: "main",
          featureBaseBranch: "main",
        },
        files: [{ path: "shown.txt", revision: "shown.txt as shown" }],
      },
    }),
  );
});

it("closes the dialog when the panel moves to another repository", async () => {
  setup("shown.txt");
  await using screen = await render(<Panel />);
  await openCommitDialog();
  await expect.element(dialog).toBeVisible();

  await screen.rerender(<Panel cwd="/other" />);
  await expect.element(dialog).not.toBeInTheDocument();
});

it("asks again with the same message and files after a failed commit", async () => {
  setup("private.txt", "shown.txt");
  await using screen = await render(<Panel key="first" />);
  await openCommitDialog();
  await userEvent.click(dialog.getByRole("button", { name: "Edit", exact: true }));
  await userEvent.click(dialog.getByRole("checkbox").nth(1));
  await userEvent.fill(dialog.getByRole("textbox"), "Add shown.txt");
  await commit();

  await screen.rerender(<Panel key="reopened" />);
  await openCommitDialog();
  await commit();
  await userEvent.click(page.getByRole("button", { name: "Commit, push & PR" }));
  await expect.element(dialog.getByText("(1 of 2)")).toBeVisible();
  const confirmed = [
    expect.objectContaining({ commitMessage: "Add shown.txt", filePaths: ["shown.txt"] }),
  ];
  expect(runAction.mock.calls).toEqual([confirmed, confirmed]);
});

it.each([
  {
    entry: "Commit",
    cwd: "/repository",
    message: "Add shown.txt",
    start: async () => {
      await openCommitDialog();
      await userEvent.fill(dialog.getByRole("textbox"), "Add shown.txt");
      await commit();
    },
  },
  {
    entry: "Commit, push & PR",
    cwd: "/quick",
    message: "",
    start: () => userEvent.click(page.getByRole("button", { name: "Commit, push & PR" })),
  },
])(
  "asks again with the new list when the repository changed before $entry",
  async ({ cwd, message, start }) => {
    setup("shown.txt");
    runAction.mockImplementation(() => {
      appAtomRegistry.set(statusAtom, changed("late.txt", "shown.txt"));
      return AsyncResult.failure(
        Cause.fail(
          new GitCommandError({
            operation: "runStackedAction",
            command: "git",
            cwd: "/repository",
            detail: "The checkout is not the confirmed one.",
            reason: "target_changed",
          }),
        ),
      );
    });
    await using _screen = await render(<Panel cwd={cwd} />);
    await start();

    await expect.element(file("late.txt")).toBeVisible();
    await expect.element(dialog.getByRole("textbox")).toHaveValue(message);
  },
);

it("explains how to proceed when too many changes prevent a complete review", async () => {
  setup("shown.txt");
  showScopedToast.current = true;
  const failure = AsyncResult.failure(
    Cause.fail(
      new GitCommandError({
        operation: "statusDetails",
        command: "git",
        cwd: "/repository",
        detail: "Too many changes to review. Reduce the changes and try again.",
        reason: "target_changed",
      }),
    ),
  );
  runAction.mockImplementation(() => {
    refresh.mockReturnValue(failure);
    return failure;
  });
  await using _screen = await render(<Panel cwd="/truncated" />);
  await openCommitDialog();
  await commit();
  await expect
    .element(page.getByText("Too many changes to review. Reduce the changes and try again."))
    .toBeVisible();
  expect(runAction).toHaveBeenCalledTimes(1);
});

const HARDCODED_BUTTON_STYLE =
  /(?:^|\s)(?:bg|border|text)-(?:blue|sky|indigo|slate|gray|zinc|neutral)-\d|\bborder-input\b/;

function expectBorderlessSecondary(button: HTMLElement) {
  expect(button.dataset.slot).toBe("button");
  expect(button.className).not.toMatch(HARDCODED_BUTTON_STYLE);
  expect(button.className).toContain("bg-secondary");
  expect(button.className).toContain("border-transparent");
  const style = getComputedStyle(button);
  expect(style.borderTopColor).toBe("rgba(0, 0, 0, 0)");
  expect(style.boxShadow).toBe("none");
}

function expectTokenPrimary(button: HTMLElement) {
  expect(button.dataset.slot).toBe("button");
  expect(button.className).not.toMatch(HARDCODED_BUTTON_STYLE);
  expect(button.className).toContain("bg-primary");
  const previous = document.documentElement.style.getPropertyValue("--primary");
  document.documentElement.style.setProperty("--primary", "#1d1d1f");
  try {
    expect(getComputedStyle(button).backgroundColor).toBe("rgb(29, 29, 31)");
  } finally {
    if (previous) document.documentElement.style.setProperty("--primary", previous);
    else document.documentElement.style.removeProperty("--primary");
  }
}

it("uses shared borderless secondary and token-driven primary buttons in Commit, default-branch, and new-commits UI", async () => {
  setup("shown.txt");
  await using screen = await render(<Panel cwd="/dialog-buttons" />);
  await openCommitDialog();
  const commitDialogEl = (await dialog.element()) as HTMLElement;
  const commitButtons = [...commitDialogEl.querySelectorAll<HTMLElement>('[data-slot="button"]')];
  const byLabel = (buttons: HTMLElement[], label: string) => {
    const match = buttons.find((btn) => btn.textContent?.trim() === label);
    expect(match, `missing button "${label}"`).toBeDefined();
    return match!;
  };
  expectBorderlessSecondary(byLabel(commitButtons, "Cancel"));
  expectBorderlessSecondary(byLabel(commitButtons, "Commit on new branch"));
  expectTokenPrimary(byLabel(commitButtons, "Commit"));

  await userEvent.click(dialog.getByRole("button", { name: "Cancel", exact: true }));

  const defaultBranchStatus = changed("shown.txt");
  if (defaultBranchStatus._tag === "Success") {
    await act(() =>
      appAtomRegistry.set(
        statusAtom,
        AsyncResult.success({ ...defaultBranchStatus.value, isDefaultRef: true, refName: "main" }),
      ),
    );
  }
  await userEvent.click(page.getByRole("button", { name: "Commit & push" }));
  const defaultDialogEl = (await page.getByRole("dialog").element()) as HTMLElement;
  const defaultButtons = [...defaultDialogEl.querySelectorAll<HTMLElement>('[data-slot="button"]')];
  expectBorderlessSecondary(byLabel(defaultButtons, "Abort"));
  expectBorderlessSecondary(byLabel(defaultButtons, "Commit & push to main"));
  expectTokenPrimary(byLabel(defaultButtons, "Check out feature branch & continue"));

  await screen.rerender(<NablaNewCommitsNotice onReview={() => {}} />);
  const reviewButton = (await page
    .getByRole("button", { name: "Review changes", exact: true })
    .element()) as HTMLElement;
  expectBorderlessSecondary(reviewButton);
});
