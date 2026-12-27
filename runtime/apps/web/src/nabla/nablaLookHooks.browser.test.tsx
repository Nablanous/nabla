import "~/index.css";

import { EnvironmentId, ProjectId, ThreadId, type ScopedThreadRef } from "@nabla-engine/contracts";
import { compileResolvedKeybindingsConfig } from "@nabla-engine/shared/keybindings";
import { AsyncResult, Atom } from "effect/reactivity";
import { describe, expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

// The details panel reads one project and thread; neither folder is a repository.
vi.mock(import("~/state/entities"), async (importOriginal) => ({
  ...(await importOriginal()),
  useProject: ((ref: unknown) =>
    ref === null
      ? null
      : {
          id: "project",
          environmentId: "environment",
          title: "plain",
          workspaceRoot: "/work/plain",
          scripts: [],
        }) as never,
  useProjects: (() => []) as never,
  useQuietThreadShell: ((ref: unknown) =>
    ref === null
      ? null
      : {
          id: "thread",
          environmentId: "environment",
          projectId: "project",
          worktreePath: "/work/plain",
          branch: null,
          pullRequests: [],
        }) as never,
  useServerConfigs: (() =>
    new Map([
      [
        EnvironmentId.make("environment"),
        {
          scratchWorkspaceRoot: "/home/user/.nabla-engine/scratch",
          environment: { capabilities: { pullRequests: true } },
        },
      ],
    ])) as never,
}));
vi.mock(import("~/state/vcs"), async (importOriginal) => {
  const actual = await importOriginal();
  const notARepo = Atom.make(
    AsyncResult.success({
      isRepo: false,
      hasPrimaryRemote: false,
      isDefaultRef: false,
      refName: null,
      hasWorkingTreeChanges: false,
      workingTree: { files: [], insertions: 0, deletions: 0 },
      hasUpstream: false,
      aheadCount: 0,
      behindCount: 0,
      aheadOfDefaultCount: 0,
      pr: null,
    }),
  );
  return {
    ...actual,
    vcsEnvironment: { ...actual.vcsEnvironment, status: (() => notARepo) as never },
  };
});

import { render } from "../../test/render";
import { useCommandPaletteMount, useCommandPaletteStore } from "~/commandPaletteStore";
import { ChatCanvasContext } from "~/components/chat/ChatCanvasContext";
import { resolveChatCanvasLayout } from "~/components/chat/chatCanvasLayout";
import { DraftHeroProjectHeading } from "~/components/chat/DraftHeroProjectHeading";
import { ThreadDetailsPanel } from "~/components/chat/ThreadDetailsPanel";
import { useThemeEditorStore } from "~/components/settings/themeEditorStore";
import { PopoverCreateHandle } from "~/components/ui/popover";
import {
  refreshTheme,
  setNablaShellAppearance,
  subscribeRenderedAppearance,
} from "~/hooks/useTheme";
import { useRightPanelStore } from "~/rightPanelStore";
import { AppAtomRegistryProvider } from "~/rpc/atomRegistry";
import { installCommandPaletteCommands } from "~/shortcuts/commandPaletteCommands";
import { setNablaEmbedded } from "./nablaEmbedded";
import { setNablaViews } from "./nablaViews";
import { setNablaHost } from "./native/host";
import { makeTestNablaHost } from "../../test/nablaHost";

// The upstream hooks of Nabla's look (interface 6): each case runs inside and outside Nabla, so a
// guard the rename or an upstream sync drops fails here.

const APPEARANCE_MODE_KEY = "nabla-engine:theme-appearance-mode";

function inside(stack: DisposableStack, insideNabla: boolean) {
  const reset = () => {
    setNablaViews(null);
    setNablaHost(null);
    setNablaEmbedded(false);
  };
  reset();
  stack.defer(reset);
  if (insideNabla) {
    setNablaHost(makeTestNablaHost());
    setNablaEmbedded(true);
  }
}

const isDark = () => document.documentElement.classList.contains("dark");

describe("the upstream hooks of Nabla's look", () => {
  it.each([false, true])(
    "inside Nabla %s: the appearance the standalone web stores",
    async (insideNabla) => {
      using stack = new DisposableStack();
      inside(stack, insideNabla);
      // The storage listener is live while something follows the theme, as the app does.
      stack.defer(subscribeRenderedAppearance(() => undefined));
      localStorage.setItem(APPEARANCE_MODE_KEY, "light");
      stack.defer(() => {
        localStorage.removeItem(APPEARANCE_MODE_KEY);
        refreshTheme();
      });
      refreshTheme();
      if (insideNabla) setNablaShellAppearance("light");
      expect(isDark()).toBe(false);

      // The standalone web in another tab turns dark.
      localStorage.setItem(APPEARANCE_MODE_KEY, "dark");
      window.dispatchEvent(
        new StorageEvent("storage", { key: APPEARANCE_MODE_KEY, newValue: "dark" }),
      );
      // Inside Nabla the frame stays on the shell's light theme.
      expect(isDark()).toBe(!insideNabla);

      if (insideNabla) {
        // The shell turns dark: the frame follows and the standalone web's mode is left alone.
        localStorage.setItem(APPEARANCE_MODE_KEY, "light");
        setNablaShellAppearance("dark");
        expect(isDark()).toBe(true);
        expect(localStorage.getItem(APPEARANCE_MODE_KEY)).toBe("light");
        setNablaShellAppearance("light");
      }
    },
  );

  it.each([false, true])("inside Nabla %s: the theme shortcuts", async (insideNabla) => {
    using stack = new DisposableStack();
    inside(stack, insideNabla);
    useCommandPaletteStore.setState(useCommandPaletteStore.getInitialState(), true);
    useThemeEditorStore.setState({ session: null });
    stack.defer(() => {
      useCommandPaletteStore.setState(useCommandPaletteStore.getInitialState(), true);
      useThemeEditorStore.setState({ session: null });
      localStorage.removeItem(APPEARANCE_MODE_KEY);
      refreshTheme();
    });
    localStorage.setItem(APPEARANCE_MODE_KEY, "light");
    refreshTheme();
    using _platform = vi.spyOn(navigator, "platform", "get").mockReturnValue("Linux x86_64");
    function MountedPalette() {
      useCommandPaletteMount();
      return null;
    }
    await using screen = await render(<MountedPalette />, { router: "/" });
    const keybindings = compileResolvedKeybindingsConfig([
      { key: "mod+shift+1", command: "appearance.cycle" },
      { key: "mod+shift+2", command: "theme.select" },
      { key: "mod+shift+3", command: "themeEditor.toggle" },
    ]);
    stack.defer(installCommandPaletteCommands(screen.router!, { keybindings: () => keybindings }));

    await userEvent.keyboard("{Control>}{Shift>}1{/Shift}{/Control}");
    expect(localStorage.getItem(APPEARANCE_MODE_KEY)).toBe(insideNabla ? "light" : "dark");

    await userEvent.keyboard("{Control>}{Shift>}2{/Shift}{/Control}");
    expect(useCommandPaletteStore.getState().openIntent).toEqual(
      insideNabla ? null : { kind: "change-theme" },
    );
    useCommandPaletteStore.setState(useCommandPaletteStore.getInitialState(), true);

    await userEvent.keyboard("{Control>}{Shift>}3{/Shift}{/Control}");
    expect(useThemeEditorStore.getState().session === null).toBe(insideNabla);
  });

  it.each([false, true])("inside Nabla %s: the details card's machine row", async (insideNabla) => {
    using stack = new DisposableStack();
    inside(stack, insideNabla);
    useRightPanelStore.setState({ threadPanelVisibilityByThreadKey: {} });
    const anchor = document.createElement("div");
    document.body.append(anchor);
    stack.defer(() => anchor.remove());
    const threadRef: ScopedThreadRef = {
      environmentId: EnvironmentId.make("environment"),
      threadId: ThreadId.make("thread"),
    };
    const container = { width: 1200, height: 800 };
    const placement = { x: 908, y: 0, right: 12, width: 280, height: 400 } as const;
    const noop = () => {};
    const scriptResult = async () => ({ ok: true }) as never;

    await using _screen = await render(
      <AppAtomRegistryProvider>
        <ChatCanvasContext
          value={{
            container,
            lane: { padding: 48, minChatWidth: 640 },
            layout: resolveChatCanvasLayout({ container, preview: null }),
            previewKey: null,
            registerTimeline: noop,
            measureDetailsCard: noop,
            detailsCardTopInset: 0,
            preferredDetailsCard: placement,
            detailsCardPlacement: placement,
          }}
        >
          <ThreadDetailsPanel
            anchor={{ current: anchor }}
            handle={PopoverCreateHandle()}
            environmentId={threadRef.environmentId}
            threadId={threadRef.threadId}
            projectId={ProjectId.make("project")}
            composerDraftTarget={threadRef}
            worktreePath="/work/plain"
            isServerThread
            activeProjectName="plain"
            activeProjectScripts={undefined}
            preferredScriptId={null}
            keybindings={[]}
            availableEditors={[]}
            showOpenInPicker={false}
            openInShortcutEnabled={false}
            gitCwd="/work/plain"
            workspaceMutationId={null}
            isGitRepo={false}
            envLocked
            availableEnvironments={[]}
            onEnvModeChange={noop}
            envMode="local"
            startFromOrigin={false}
            onStartFromOriginChange={noop}
            onComposerFocusRequest={noop}
            onRunProjectScript={noop}
            onAddProjectScript={scriptResult}
            onUpdateProjectScript={scriptResult}
            onDeleteProjectScript={scriptResult}
            usage={{ providerInstanceId: null, providers: [], sources: [], contextWindow: null }}
          />
        </ChatCanvasContext>
      </AppAtomRegistryProvider>,
    );
    // The panel itself renders either way; only the machine row (the Workspace section) differs.
    await expect.element(page.getByRole("button", { name: "Initialize Git" })).toBeVisible();
    const workspace = page.getByRole("region", { name: "Workspace" });
    if (insideNabla) await expect.element(workspace).not.toBeInTheDocument();
    else await expect.element(workspace).toBeVisible();
  });

  it.each([false, true])("inside Nabla %s: the draft heading", async (insideNabla) => {
    using stack = new DisposableStack();
    inside(stack, insideNabla);
    // Narrower than the lg breakpoint: the stacked layout most Chat frames show.
    await page.viewport(900, 800);
    await using _screen = await render(
      <AppAtomRegistryProvider>
        <DraftHeroProjectHeading projectName="web-app">
          <span>web-app</span>
        </DraftHeroProjectHeading>
      </AppAtomRegistryProvider>,
    );
    const heading = page.getByRole("heading", { level: 1 });
    await expect.element(heading).toBeVisible();
    const text = (heading.element() as HTMLElement).innerText.replace(/\s+/g, " ").trim();
    expect(text).toBe(insideNabla ? "New thread in web-app" : "What should we build? web-app");
  });
});
