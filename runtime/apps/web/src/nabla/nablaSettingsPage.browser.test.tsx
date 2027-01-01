import "~/index.css";

import { createMemoryHistory } from "@tanstack/react-router";
import {
  WS_METHODS,
  type NablaSettingsPage,
  type SourceControlDiscoveryResult,
} from "@nabla-engine/contracts";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import type * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import * as Option from "effect/Option";
import { describe, expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { AppRoot } from "~/AppRoot";
import { __setClientSettingsForTests, getClientSettings } from "~/hooks/useSettings";
import { getRouter, type AppRouter } from "~/router";
import { answerRpc, installFakeEnvironment, threadWithHistory } from "../../test/fakeEnvironment";
import { render } from "../../test/render";
// The framed settings route loads its panels lazily; importing it here keeps its first transform out of waitFor.
import "./NablaSettingsPage";
import { setNablaEmbedded } from "./nablaEmbedded";
import { nablaSettingsSearch } from "./nablaSettingsSearch";
import { NABLA_SETTINGS_PAGE_SECTIONS } from "./nablaSettingsPages.logic";
import { setNablaViews } from "./nablaViews";
import { setNablaHost } from "./native/host";
import { makeTestNablaHost } from "../../test/nablaHost";

// The socket is the only fake layer; see test/appScenarios.renders.tsx.
vi.mock("../../../../packages/client-runtime/src/connection/driver.ts", async (importOriginal) => {
  const [actual, { fakeDriver }, Layer] = await Promise.all([
    importOriginal<{ readonly ConnectionDriver: Context.Key<unknown, unknown> }>(),
    import("../../test/fakeEnvironment"),
    import("effect/Layer"),
  ]);
  return { ...actual, layer: Layer.succeed(actual.ConnectionDriver, fakeDriver) };
});

vi.mock(import("~/rpc/requestLatencyState"), async (original) => ({
  ...(await original()),
  trackRpcRequestSent: () => {},
}));

// The app's atom registry outlives each test, so the server config from the first test stays:
// every test gets the capabilities that draw the worktree cleanup rows.
const capabilities = {
  storageCleanup: true,
  storageCleanupRun: true,
  settledWorktreeCleanup: true,
  worktreesDirectory: true,
};

function setup(stack: DisposableStack) {
  stack.use(
    installFakeEnvironment([threadWithHistory("thread-framed-settings", 1)], { capabilities }),
  );
  const previousSettings = getClientSettings();
  stack.defer(() => __setClientSettingsForTests(previousSettings));
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    onboardingCompletedAt: "2026-01-01T00:00:00.000Z",
  });
  const host = makeTestNablaHost();
  const reset = () => {
    setNablaViews(null);
    setNablaHost(null);
    setNablaEmbedded(false);
  };
  reset();
  stack.defer(reset);
  // Inside Nabla, with Nabla's native host.
  setNablaHost(host);
  setNablaEmbedded(true);
  return host;
}

async function openFramedPage(name: NablaSettingsPage): Promise<AppRouter> {
  await page.viewport(1200, 900);
  const router = getRouter(createMemoryHistory({ initialEntries: [`/nabla/settings/${name}`] }));
  await router.load();
  return router;
}

async function waitForFramedPage(name: NablaSettingsPage) {
  await expect.element(page.getByRole("main")).toHaveAttribute("data-nabla-settings-page", name);
}

const opened = (host: ReturnType<typeof makeTestNablaHost>) =>
  host.openPlace.mock.calls.map(([place]) => place);

// Settings search ids each page must draw, and those another Nabla place owns, which it must not.
const PAGES: ReadonlyArray<
  readonly [NablaSettingsPage, ReadonlyArray<string>, ReadonlyArray<string>, string?]
> = [
  ["notifications", ["thread-notifications", "in-app-notifications"], ["sidebar", "language"]],
  [
    "chat",
    [
      "composer-rich-text",
      "send-shortcut",
      "follow-up-behavior",
      "screen-reader-announcements",
      "project-order",
      "delete-confirmation",
    ],
    [
      "language",
      "display",
      "theme",
      "appearance-interface",
      "setting-appearance-contrast",
      "setting-glass-opacity",
      "interface-font",
      "thread-notifications",
      // Retired settings (D750): no row is left behind for them.
      "skills-in-slash-menu",
      "tool-call-visibility",
      "chat-width",
      "thread-details-items",
      "effort-display",
      "math-rendering",
      "composer-context",
      "project-grouping",
      "working-shelf",
      "unpin-confirmation",
      "archive-confirmation",
      "time-format",
    ],
    "Confirmations",
  ],
  [
    "voice",
    [
      "voice-microphone",
      "microphone-test",
      "dictation-shortcut-mode",
      "voice-transcription-destination",
      "speech-dictionary",
      "speech-post-processing",
    ],
    // Without a computer chosen for speech there is no model to pick yet.
    ["speech-models", "send-shortcut"],
    "Where your speech is turned into text.",
  ],
  [
    "threads",
    [
      "default-model",
      "default-permissions",
      "new-threads",
      "snooze-options",
      "text-generation-model",
      "prompt-suggestions-beta",
      "continue-threads-after-server-update",
    ],
    [
      "add-project-starts-in",
      "ghq-clone-layout",
      "provider-update-checks",
      "keep-awake-while-agents-work",
      "background-activity",
      "diagnostics",
      "storage-database",
      "response-streaming",
      // Retired settings (D752): the server reads fixed values, and no row is left behind.
      "compact-idle-threads",
      "auto-resume-limited-threads",
      "snooze-limited-threads",
      "auto-settle-merged-threads",
      "auto-settle-inactive-threads",
    ],
    "Default permission for new threads",
  ],
  [
    "diffs",
    ["diff-color-scheme", "pull-request-links-open-in-app"],
    [
      "interface-font",
      "diff-layout",
      "hide-whitespace-changes",
      "default-diff-file-state",
      "proactive-panels",
      "word-wrap",
      "nabla-wrapping",
    ],
  ],
  [
    "projects-git",
    ["automatic-pull", "pull-request-merge-method", "start-from-origin", "worktree-branch-naming"],
    [],
  ],
  ["scheduled", ["scheduled-tasks"], []],
  ["keybindings", ["keybindings", "keybinding-chat.new"], []],
  [
    "browser",
    ["agent-browser-access", "browser-search-engine"],
    ["browser-profiles", "browser-default-viewport", "browser-recording-frame-rate"],
  ],
  // No app is allowed for good yet, so there is no list of them.
  ["computer-use", ["agent-computer-access"], ["agent-browser-access", "computer-use-apps"]],
  ["connections", ["remote-environments"], [], "Add environment"],
  [
    "maintenance",
    ["background-activity", "diagnostics"],
    [
      "provider-update-checks",
      "continue-threads-after-server-update",
      "keep-awake-while-agents-work",
    ],
  ],
  ["diagnostics", [], [], "Resource monitor"],
  ["licenses", [], [], "Third-party notices"],
];

describe("framed settings pages inside Nabla", () => {
  it("draws the settings below the Git tools once their first scan has sized the list", async () => {
    using stack = new DisposableStack();
    setup(stack);
    let resolveDiscovery: ((result: SourceControlDiscoveryResult) => void) | null = null;
    stack.use(
      answerRpc(WS_METHODS.serverDiscoverSourceControl, () =>
        Effect.promise<SourceControlDiscoveryResult>(
          () =>
            new Promise((resolve) => {
              resolveDiscovery = resolve;
            }),
        ),
      ),
    );
    const router = await openFramedPage("projects-git");
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await waitForFramedPage("projects-git");
    await vi.waitFor(() => expect(resolveDiscovery).not.toBeNull());
    // Drawn beside the skeletons, the sections below would move when the tools' rows land.
    expect(document.getElementById("source-control-writing-style")).toBeNull();
    expect(document.getElementById("storage-worktrees")).toBeNull();

    resolveDiscovery!({
      versionControlSystems: [
        {
          kind: "git",
          implemented: true,
          label: "Git",
          status: "available",
          version: Option.some("git version 2.50.0"),
          installHint: "Install Git",
          detail: Option.none(),
        },
      ],
      sourceControlProviders: [],
    });
    await vi.waitFor(() => {
      expect(document.getElementById("source-control-writing-style")).not.toBeNull();
      expect(document.getElementById("storage-worktrees")).not.toBeNull();
    });
  });

  it.for(PAGES)(
    "%s draws its rows without the engine's navigation",
    async ([name, shown, hidden, text]) => {
      using stack = new DisposableStack();
      setup(stack);
      const router = await openFramedPage(name);
      await using _app = await render(<AppRoot router={router} />, { router: false });
      await waitForFramedPage(name);
      const framed = document.querySelector(`[data-nabla-settings-page="${name}"]`)!;
      for (const id of shown) {
        await vi.waitFor(() => expect(framed.querySelector(`[id="${id}"]`), id).not.toBeNull());
      }
      if (text !== undefined) {
        await vi.waitFor(() => expect(framed.textContent).toContain(text));
      }
      for (const id of hidden) {
        expect(document.getElementById(id), id).toBeNull();
      }
      // No thread list, no Settings modal or its navigation, no scope picker.
      expect(document.querySelector("[data-app-sidebar]")).toBeNull();
      expect(document.querySelector("[data-app-modal]")).toBeNull();
      expect(document.body.textContent).not.toContain("Applying settings for");
      expect(router.state.location.pathname).toBe(`/nabla/settings/${name}`);
    },
  );

  // Nabla's Settings search (D879) jumps to a row by its id, so each one it offers must be there.
  it.for([
    "notifications",
    "chat",
    "voice",
    "threads",
    "diffs",
    "projects-git",
    "keybindings",
    "browser",
    "computer-use",
    "connections",
    "maintenance",
  ] as const)("%s draws every setting Nabla's search can find on it", async (name) => {
    using stack = new DisposableStack();
    setup(stack);
    const entries = nablaSettingsSearch().filter(
      (entry) => entry.section === NABLA_SETTINGS_PAGE_SECTIONS[name],
    );
    expect(entries.length).toBeGreaterThan(0);
    const router = await openFramedPage(name);
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await waitForFramedPage(name);
    const framed = document.querySelector(`[data-nabla-settings-page="${name}"]`)!;
    const at = (id: string | undefined) =>
      id === undefined ? null : framed.querySelector(`[id="${id}"]`);
    // The shell opens a section's closed "Advanced" fold for a row inside it.
    const fold = (near: string | undefined) =>
      [...(at(near)?.querySelectorAll("button[aria-expanded]") ?? [])].find(
        (button) => button.textContent?.trim() === "Advanced",
      );
    // The rows that the server's own settings fill come last.
    await vi.waitFor(
      () => {
        for (const { near } of entries.filter((entry) => entry.folded)) {
          const closed = fold(near);
          if (closed instanceof HTMLElement && closed.ariaExpanded === "false") closed.click();
        }
        const missing = entries.filter(
          ({ id, near, folded }) =>
            at(id) === null && (at(near) === null || (folded && fold(near))),
        );
        expect(missing.map(({ id }) => id).join(", ")).toBe("");
      },
      { timeout: 8_000 },
    );
  });

  it("reads out, and does not draw, a heading that repeats the page's name", async () => {
    using stack = new DisposableStack();
    setup(stack);
    const router = await openFramedPage("threads");
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await waitForFramedPage("threads");
    const head = (id: string) => document.querySelector(`[id="${id}"] h2`);
    await vi.waitFor(() => expect(head("project-defaults")).not.toBeNull());
    expect(head("project-defaults")?.textContent).toBe("New threads");
    expect(head("project-defaults")?.classList.contains("sr-only")).toBe(true);
    expect(head("nabla-suggestions")?.classList.contains("sr-only")).toBe(false);
  });

  it("shows a kept description behind the row's info button", async () => {
    using stack = new DisposableStack();
    setup(stack);
    const router = await openFramedPage("threads");
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await waitForFramedPage("threads");
    const tip = "Used for new threads when the default model's provider is out of usage.";
    const info = page.getByRole("button", { name: "About Fallback model" });
    await expect.element(info).toBeVisible();
    expect(document.getElementById("fallback-model")?.textContent).not.toContain(tip);
    await userEvent.click(info);
    await expect.element(page.getByText(tip)).toBeVisible();
  });

  it("tips worktree cleanup and what it deletes where Projects & Git draws it", async () => {
    using stack = new DisposableStack();
    setup(stack);
    const router = await openFramedPage("projects-git");
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await waitForFramedPage("projects-git");
    const tipped = (title: string) =>
      expect.element(page.getByRole("button", { name: `About ${title}` })).toBeVisible();
    for (const title of [
      "Worktree location",
      "Delete worktrees with deleted threads",
      "Delete merged worktrees",
      "Delete inactive worktrees",
    ]) {
      await tipped(title);
    }
    // The rest of the cleanup rules sit in the section's Advanced fold.
    const advanced = Array.from(
      document.querySelectorAll<HTMLElement>("#storage-worktrees button"),
    ).find((button) => button.textContent === "Advanced");
    expect(advanced).toBeDefined();
    await userEvent.click(advanced!);
    await tipped("Delete settled worktrees");
    await tipped("Delete unchanged worktrees");
    await tipped("Keep worktrees with local changes");
    const location = "Folder where new worktrees are created";
    for (const text of ["Remove worktrees", "Deletes ignored files"]) {
      expect(document.getElementById("storage-worktrees")?.textContent).not.toContain(text);
    }
    expect(document.getElementById("storage-worktrees-location")?.textContent).not.toContain(
      location,
    );
    await userEvent.click(page.getByRole("button", { name: "About Worktree location" }));
    await expect.element(page.getByText(new RegExp(location))).toBeVisible();
    await userEvent.click(
      page.getByRole("button", { name: "About Keep worktrees with local changes" }),
    );
    await expect.element(page.getByText(/Deletes ignored files, including \.env\./)).toBeVisible();
  });

  it("keeps a keybinding's When editor, which sits in the description", async () => {
    using stack = new DisposableStack();
    setup(stack);
    const router = await openFramedPage("keybindings");
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await waitForFramedPage("keybindings");
    await vi.waitFor(() =>
      expect(document.getElementById("keybinding-chat.new")?.textContent).toContain("When"),
    );
  });

  it("writes the engine's own value", async () => {
    using stack = new DisposableStack();
    setup(stack);
    const before = getClientSettings().composerRichTextEnabled;
    const router = await openFramedPage("chat");
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await waitForFramedPage("chat");
    await userEvent.click(page.getByRole("switch", { name: "Rich text composer" }));
    await vi.waitFor(() => expect(getClientSettings().composerRichTextEnabled).toBe(!before));
  });

  it("stays in its section and asks the shell for every other place", async () => {
    using stack = new DisposableStack();
    const host = setup(stack);
    const router = await openFramedPage("maintenance");
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await waitForFramedPage("maintenance");

    // Diagnostics is part of Maintenance: it opens in the frame, and Back returns.
    await userEvent.click(page.getByRole("link", { name: "View diagnostics" }));
    await waitForFramedPage("diagnostics");
    expect(router.state.location.pathname).toBe("/nabla/settings/diagnostics");
    await userEvent.click(page.getByRole("button", { name: "Back" }));
    await waitForFramedPage("maintenance");

    // Another engine page opens its Nabla place; the frame stays where it is.
    for (const [to, request] of [
      ["/settings/providers", { place: "agents" }],
      ["/settings/access", { place: "settings", section: "connect" }],
      ["/usage", { place: "usage" }],
    ] as const) {
      const count = opened(host).length;
      void router.navigate({ to });
      await vi.waitFor(() => expect(opened(host).slice(count), to).toEqual([request]));
      expect(router.state.location.pathname, to).toBe("/nabla/settings/maintenance");
    }
    // A thread, the start page or another section's page never replaces the page.
    const count = opened(host).length;
    void router.navigate({ to: "/" });
    void router.navigate({ to: "/nabla/settings/$page", params: { page: "chat" } });
    // Navigations settle in order, so once a later one in the section lands the two were refused.
    void router.navigate({ to: "/nabla/settings/$page", params: { page: "diagnostics" } });
    await waitForFramedPage("diagnostics");
    expect(document.querySelector('[data-nabla-settings-page="chat"]')).toBeNull();
    expect(opened(host)).toHaveLength(count);
  });
});
