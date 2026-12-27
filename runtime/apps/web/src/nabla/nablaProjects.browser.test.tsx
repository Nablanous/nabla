import "~/index.css";

import { scopeProjectRef } from "@nabla-engine/client-runtime/environment";
import { ProjectId, WS_METHODS } from "@nabla-engine/contracts";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import { createMemoryHistory } from "@tanstack/react-router";
import type * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import { expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { AppRoot } from "~/AppRoot";
// The draft route loads ChatView lazily; importing it here keeps its first transform out of the test's timeout.
import "~/components/ChatView";
import { DraftId, useComposerDraftStore } from "~/composerDraftStore";
import { __setClientSettingsForTests, getClientSettings } from "~/hooks/useSettings";
import { getRouter } from "~/router";
import {
  CODEX_PROVIDER,
  ENVIRONMENT_ID,
  PROJECT_ID,
  answerRpc,
  installFakeEnvironment,
  type FakeDriver,
} from "../../test/fakeEnvironment";
import { makeTestNablaHost } from "../../test/nablaHost";
import { act, render } from "../../test/render";
import { setNablaEmbedded } from "./nablaEmbedded";
import { followNablaProjectNames } from "./nablaProjectNames";
import { setNablaProjects } from "./nablaProjects";
import { setNablaHost } from "./native/host";

// The socket is the only fake layer; see test/appScenarios.renders.tsx.
vi.mock("../../../../packages/client-runtime/src/connection/driver.ts", async (importOriginal) => {
  const [actual, { fakeDriver }, Layer] = await Promise.all([
    importOriginal<{ readonly ConnectionDriver: Context.Key<unknown, FakeDriver> }>(),
    import("../../test/fakeEnvironment"),
    import("effect/Layer"),
  ]);
  return { ...actual, layer: Layer.succeed(actual.ConnectionDriver, fakeDriver) };
});

vi.mock(import("~/rpc/requestLatencyState"), async (original) => ({
  ...(await original()),
  trackRpcRequestSent: () => {},
}));

const MADE_FOLDER = "/data/managed-projects/574bba9400565b1890080e5cf5f586ea";

it("lists the projects Chat has not opened yet under Nabla's names, and keeps the names in step", async () => {
  using stack = new DisposableStack();
  const previousSettings = getClientSettings();
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    onboardingCompletedAt: "2026-01-01T00:00:00.000Z",
  });
  setNablaHost(makeTestNablaHost());
  setNablaEmbedded(true);
  stack.defer(() => {
    setNablaProjects(null);
    setNablaEmbedded(false);
    setNablaHost(null);
    localStorage.removeItem("nabla-engine:nabla-project-names:v1");
    __setClientSettingsForTests(previousSettings);
  });
  stack.use(
    installFakeEnvironment([], {
      providers: [CODEX_PROVIDER],
      extraProjects: [
        { id: ProjectId.make("project-other"), title: "other" },
        { id: ProjectId.make("project-mine"), title: "mine" },
      ],
    }),
  );
  // What the page asks the engine to change; nothing answers, so the list stays as it is.
  const changes: Array<{ readonly [key: string]: unknown }> = [];
  stack.use(
    answerRpc(WS_METHODS.projectsMutate, (change: never) => {
      changes.push(change);
      return Effect.never;
    }),
  );
  await page.viewport(1440, 900);
  const draftId = DraftId.make("draft-nabla-projects");
  useComposerDraftStore
    .getState()
    .setProjectDraftThreadId(scopeProjectRef(ENVIRONMENT_ID, PROJECT_ID), draftId);
  stack.defer(() => useComposerDraftStore.getState().clearDraftThread(draftId));

  const router = getRouter(createMemoryHistory({ initialEntries: [`/draft/${draftId}`] }));
  await router.load();
  await using _app = await render(<AppRoot router={router} />, { router: false });
  await expect.element(page.getByText("render", { exact: true }).first()).toBeVisible();
  stack.defer(followNablaProjectNames());

  // Workspace calls the folder of `other` something else; `mine` already has the same name there.
  await act(() =>
    setNablaProjects([
      { projectId: "n-other", name: "Other shop", folders: ["/workspace/other"] },
      { projectId: "n-mine", name: "mine", folders: ["/workspace/mine"] },
      { projectId: "n-maps", name: "Street maps", folders: ["/work/city/street-maps"] },
      { projectId: "n-bakery", name: "Make a page for my bakery", folders: [MADE_FOLDER] },
    ]),
  );
  await vi.waitFor(() =>
    expect(changes).toMatchObject([
      { type: "project.update", projectId: "project-other", title: "Other shop" },
    ]),
  );

  await userEvent.click(
    page.elementLocator(document.querySelector<HTMLElement>("[data-draft-project-trigger]")!),
  );
  const bakery = page.getByRole("option", { name: /^Make a page for my bakery/ });
  await expect.element(bakery).toBeVisible();
  const rows = [...document.querySelectorAll<HTMLElement>("[role='option']")].map((row) =>
    row.innerText.replaceAll(/\s+/g, " ").trim(),
  );
  // After the engine's own, the newest first; the ones it has stand there once.
  const from = rows.findIndex((row) => row.includes("bakery"));
  expect(rows[from + 1]).toContain("Street maps");
  expect(rows[from + 1]).toContain("city/street-maps");
  expect(rows.filter((row) => /other|mine/.test(row))).toHaveLength(2);
  // The id that names a folder Nabla made is no use to a person.
  expect(rows.join(" ")).not.toContain("574bba94");

  await userEvent.click(bakery);
  await vi.waitFor(() =>
    expect(changes.at(-1)).toMatchObject({
      type: "project.create",
      title: "Make a page for my bakery",
      workspaceRoot: MADE_FOLDER,
    }),
  );
  await expect.element(page.getByText("Adding project…")).toBeVisible();
});
