import { DEFAULT_THEMES, preloadHighlighter } from "@pierre/diffs";
import {
  EnvironmentId,
  ThreadId,
  ProjectWriteFileError,
  type ProjectReadFileResult,
} from "@nabla-engine/contracts";
import { fileContentRevision } from "@nabla-engine/shared/fileContentRevision";
import { AsyncResult, Atom } from "effect/reactivity";
import { Cause } from "effect";
import { updateClientSettings } from "~/hooks/useSettings";
import { I18nProvider } from "~/i18n/I18nProvider";
import { startI18n, whenLocaleReady } from "~/i18n/runtime";
import ko from "~/i18n/translations/ko.json";
import { StrictMode, type ReactNode } from "react";
import { describe, expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";
import { act, fakeTimers, render } from "../../../test/render";
import appCss from "~/index.css?inline";
import { isMacPlatform } from "~/lib/utils";
import {
  createWorkspaceFocusController,
  startWorkspaceFocus,
  workspaceAreaProps,
} from "~/lib/workspaceFocus";

const state = vi.hoisted(() => ({
  file: null as ProjectReadFileResult | null,
  readFile: vi.fn(),
  writeFile: vi.fn(),
  canWriteFiles: true,
  assetUrl: { _tag: "Loading" } as import("~/assets/assetUrls").AssetUrlState,
  resolvedTheme: "dark" as "light" | "dark",
  mintUrl: vi.fn<() => Promise<string | null>>(),
}));

vi.mock(import("@nabla-engine/client-runtime/state/runtime"), async (original) => ({
  ...(await original()),
  runAtomCommand: ((_registry: unknown, _command: unknown, request: unknown) =>
    state.writeFile(request)) as never,
}));
vi.mock(import("~/state/session"), async (original) => ({
  ...(await original()),
  readEnvironmentScope: () => state.canWriteFiles,
  useEnvironmentScope: () => true,
}));
vi.mock(import("~/state/filesystem"), async (original) => ({
  ...(await original()),
  useFilesystemReadAccess: () => ({ canReadFiles: true, isPending: false, error: null }),
}));
vi.mock(import("~/state/use-atom-command"), async (original) => ({
  ...(await original()),
  useAtomCommand: (() => state.writeFile) as never,
}));
vi.mock(import("~/state/server"), async (original) => {
  const actual = await original();
  const { Atom } = await import("effect/reactivity");
  const noConfig = Atom.make(null);
  return {
    ...actual,
    serverEnvironment: { ...actual.serverEnvironment, configValueAtom: (() => noConfig) as never },
  };
});
vi.mock(import("~/remoteOpen"), async (original) => ({
  ...(await original()),
  useRemoteOpenState: () => ({ mode: "local-exec" }) as never,
  useRemoteOpenResolution: () => ({ state: { mode: "local-exec" }, isResolved: true }) as never,
}));
vi.mock(import("~/hooks/useTheme"), async (original) => ({
  ...(await original()),
  useTheme: () => ({ resolvedTheme: state.resolvedTheme }) as never,
}));
vi.mock(import("~/hooks/useWorkspaceMutationRefresh"), () => ({
  useWorkspaceMutationRefresh: vi.fn(),
}));
vi.mock(import("~/assets/assetUrls"), async (original) => ({
  ...(await original()),
  useAssetUrlRefresh: () => state.mintUrl,
  useAssetUrlState: () => state.assetUrl,
}));
// The Word engine compiles a large WebAssembly bundle; these tests only need the URL it loads.
vi.mock(import("./OfficeFilePreview"), () => ({
  OfficeFilePreview: ({ src }: { src: string }) => <div data-testid="office-preview">{src}</div>,
}));
vi.mock(import("./FileBreadcrumbs"), () => ({ FileBreadcrumbs: () => <></> }));
vi.mock(import("./FileBrowserPanel"), () => ({
  default: () => (
    <div role="tree">
      <button type="button" role="treeitem" data-item-path="src/">
        src
      </button>
      <button type="button" role="treeitem" data-item-path="server.ts">
        server.ts
      </button>
    </div>
  ),
}));
vi.mock(import("../DiffWorkerPoolProvider"), () => ({
  DiffWorkerPoolProvider: ({ children }: { children?: ReactNode }) => <>{children}</>,
}));
vi.mock(import("~/state/projects"), async (original) => {
  const actual = await original();
  return {
    ...actual,
    projectEnvironment: {
      ...actual.projectEnvironment,
      readFile: state.readFile as never,
    },
  };
});

import {
  clearProjectFileQueryData,
  getProjectFileQueryAtom,
  getOptimisticProjectFileQueryData,
} from "./projectFilesQueryState";
import { AppAtomRegistryProvider, appAtomRegistry } from "~/rpc/atomRegistry";
import FilePreviewPanel from "./FilePreviewPanel";
import { ToastProvider } from "../ui/toast";

const environmentId = EnvironmentId.make("markdown-preview-test");
const threadRef = { environmentId, threadId: ThreadId.make("thread") };
function setup() {
  const keys = ["nabla-engine.fileExplorerOpen", "nabla-engine.renderMarkdown"];
  const previous = keys.map((key) => localStorage.getItem(key));
  localStorage.setItem(keys[0]!, "false");
  localStorage.setItem(keys[1]!, "true");
  state.file = null;
  state.canWriteFiles = true;
  state.assetUrl = { _tag: "Loading" };
  state.resolvedTheme = "dark";
  let mints = 0;
  state.mintUrl.mockReset().mockImplementation(async () => `/assets/report.docx?mint=${++mints}`);
  // One query per path for this test. A workspace refresh reads the latest disk contents.
  const read = Atom.family((_path: string) =>
    Atom.make(() => (state.file ? AsyncResult.success(state.file) : AsyncResult.initial())),
  );
  state.readFile.mockReset().mockImplementation(({ input }) => read(input.relativePath));
  state.writeFile.mockReset().mockResolvedValue(AsyncResult.success(undefined));
  return {
    [Symbol.dispose]() {
      if (state.file)
        clearProjectFileQueryData(environmentId, "/workspace", state.file.relativePath);
      for (const [index, key] of keys.entries()) {
        const value = previous[index];
        if (value == null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
      }
    },
  };
}

function markdownPreview(
  truncated: boolean,
  contents = "- [ ] Keep the rest of this file\n",
  mutation: string | null = null,
) {
  state.file = {
    relativePath: "tasks.md",
    contents,
    byteLength: truncated ? 1_200_000 : contents.length,
    truncated,
  };
  return filePreview("tasks.md", mutation);
}

function filePreview(relativePath: string, workspaceMutationId: string | null = null) {
  return (
    <FilePreviewPanel
      environmentId={environmentId}
      cwd="/workspace"
      projectName="Project"
      relativePath={relativePath}
      threadRef={threadRef}
      composerDraftTarget={threadRef}
      keybindings={[]}
      availableEditors={[]}
      openInShortcutEnabled={false}
      revealLine={null}
      revealRequestId={0}
      onOpenFile={vi.fn()}
      onNavigateFolder={vi.fn()}
      folderTrail={undefined}
      onPendingChange={vi.fn()}
      selectedFilePending={false}
      workspaceMutationId={workspaceMutationId}
    />
  );
}

function documentPreview(workspaceMutationId: string, fileRevision: string) {
  state.file = null;
  state.assetUrl = {
    _tag: "Success",
    url: "/assets/report.docx",
    expiresAt: Number.MAX_SAFE_INTEGER,
    fileRevision,
  };
  return filePreview("report.docx", workspaceMutationId);
}

function deepActiveElement() {
  let active = document.activeElement;
  while (active?.shadowRoot?.activeElement) active = active.shadowRoot.activeElement;
  return active;
}

describe("file changed on disk", () => {
  it.each(["save", "load"])(
    "guards a single keystroke with the text the editor opened (%s)",
    async (choice) => {
      using _settings = setup();
      const style = document.createElement("style");
      style.textContent = appCss;
      document.head.append(style);
      using _style = { [Symbol.dispose]: () => style.remove() };
      await preloadHighlighter({ themes: Object.values(DEFAULT_THEMES), langs: ["typescript"] });
      const relativePath = "notes.ts";
      const opened = "const total = 1;\r\n";
      let disk = opened;
      state.file = { relativePath, contents: opened, byteLength: opened.length, truncated: false };
      state.writeFile.mockImplementation(async ({ input }) => {
        if (
          disk !== input.contents &&
          input.ifRevisions &&
          !input.ifRevisions.includes(fileContentRevision(disk))
        ) {
          state.file = { relativePath, contents: disk, byteLength: disk.length, truncated: false };
          return AsyncResult.failure(
            Cause.fail(
              new ProjectWriteFileError({
                cwd: "/workspace",
                relativePath,
                failure: "changed_on_disk",
              }),
            ),
          );
        }
        disk = input.contents;
        return AsyncResult.success(undefined);
      });
      const panel = () => (
        <div {...workspaceAreaProps("panel", 1, "Workspace panel")}>
          <div
            data-right-panel-surface-content
            className="flex flex-col bg-background text-foreground"
            style={{ width: 760, height: 360 }}
          >
            <AppAtomRegistryProvider>{filePreview(relativePath)}</AppAtomRegistryProvider>
          </div>
        </div>
      );
      await using screen = await render(panel());
      const focus = createWorkspaceFocusController(document);
      using _focus = { [Symbol.dispose]: focus.dispose };
      expect(focus.focus("panel")).toBe(true);
      await vi.waitFor(() => expect(deepActiveElement()?.matches("[data-content]")).toBe(true));

      disk = "const total = 2;\r\n";
      await userEvent.keyboard("x");
      await vi.waitFor(() => expect(state.writeFile).toHaveBeenCalledOnce());
      expect(state.writeFile.mock.calls[0]![0].input.ifRevisions).toEqual([
        fileContentRevision(opened),
      ]);
      expect(disk).toBe("const total = 2;\r\n");
      const save = screen.getByRole("button", { name: "Save", exact: true });
      const load = screen.getByRole("button", { name: "Load the file and drop my changes" });
      await expect.element(save).toBeVisible();
      await expect.element(load).toBeVisible();
      expect(screen.getByText("File changed on disk").query()).not.toBeNull();
      expect(state.writeFile).toHaveBeenCalledOnce();
      (save.element() as HTMLElement).focus();
      if (choice === "load") {
        await userEvent.keyboard("{Tab}");
        expect(document.activeElement).toBe(load.element());
      }
      await userEvent.keyboard("{Enter}");
      await expect.element(save).not.toBeInTheDocument();
      if (choice === "save") {
        expect(state.writeFile).toHaveBeenCalledTimes(2);
        expect(state.writeFile.mock.calls[1]![0].input).not.toHaveProperty("ifRevisions");
        expect(disk).toBe(state.writeFile.mock.calls[0]![0].input.contents);
        expect(disk).toContain("xconst total = 1;");
      } else {
        expect(state.writeFile).toHaveBeenCalledOnce();
        expect(disk).toBe("const total = 2;\r\n");
        const editor = screen.getByRole("textbox", { name: relativePath });
        await expect.element(editor).toBeVisible();
        await vi.waitFor(() => expect(editor.element().textContent).toContain("const total = 2;"));
      }
    },
  );

  it("shows an agent's new text without asking when the panel has no edits", async () => {
    using _settings = setup();
    const panel = (contents: string) => (
      <AppAtomRegistryProvider>
        {markdownPreview(false, contents, contents)}
      </AppAtomRegistryProvider>
    );
    await using screen = await render(panel("First draft"));
    await expect.element(screen.getByText("First draft")).toBeVisible();
    await screen.rerender(panel("Edited elsewhere"));
    await expect.element(screen.getByText("Edited elsewhere")).toBeVisible();
    expect(screen.getByRole("button", { name: "Save", exact: true }).query()).toBeNull();
    expect(state.writeFile).not.toHaveBeenCalled();
  });

  it.each(["en", "ko"] as const)(
    "names a closed file once and asks on reopening without another write (%s)",
    async (locale) => {
      using _settings = setup();
      let refuse!: () => void;
      state.writeFile.mockImplementation(
        () =>
          new Promise((resolve) => {
            refuse = () =>
              resolve(
                AsyncResult.failure(
                  Cause.fail(
                    new ProjectWriteFileError({
                      cwd: "/workspace",
                      relativePath: "tasks.md",
                      failure: "changed_on_disk",
                    }),
                  ),
                ),
              );
          }),
      );
      // The app sets the language, so English runs without `gt-react`, as it does for a person.
      const speak = (language: "en" | "ko") =>
        act(async () => {
          await updateClientSettings({ language });
          await whenLocaleReady();
        });
      startI18n();
      await speak(locale);
      await using _language = { [Symbol.asyncDispose]: () => speak("en") };
      const panel = (open: boolean) => (
        <AppAtomRegistryProvider>
          <I18nProvider>
            <ToastProvider>{open ? markdownPreview(false) : null}</ToastProvider>
          </I18nProvider>
        </AppAtomRegistryProvider>
      );
      await using screen = await render(panel(true));
      await act(async () =>
        screen.container.querySelector<HTMLInputElement>('input[type="checkbox"]')!.click(),
      );
      await screen.rerender(panel(false));
      expect(state.writeFile).toHaveBeenCalledOnce();
      await act(async () => refuse());
      const notice = page.getByText(
        locale === "ko"
          ? ko["5f1a879a6dbe1b62"].replace("{path}", "tasks.md")
          : "tasks.md changed on disk",
        { exact: true },
      );
      await expect.element(notice).toBeVisible();
      expect(notice.all()).toHaveLength(1);
      expect(page.getByRole("button", { name: "Retry" }).query()).toBeNull();
      await screen.rerender(panel(true));
      await expect.element(notice).not.toBeInTheDocument();
      const save = locale === "ko" ? ko["762fcce45b65eea9"] : "Save";
      await expect.element(screen.getByRole("button", { name: save, exact: true })).toBeVisible();
      if (locale === "ko") {
        await expect.element(screen.getByText(ko["ad09a5931fdc7dc4"])).toBeVisible();
        await expect
          .element(screen.getByRole("button", { name: ko["c33e31fc55a34391"] }))
          .toBeVisible();
      }
      expect(
        screen.container.querySelector<HTMLInputElement>('input[type="checkbox"]')!.checked,
      ).toBe(true);
      await screen.rerender(panel(false));
      expect(state.writeFile).toHaveBeenCalledOnce();
    },
  );
});

describe("source file focus", () => {
  it("hands panel focus to the file's editor, which owns mod+f", async () => {
    using _settings = setup();
    const style = document.createElement("style");
    style.textContent = appCss;
    document.head.append(style);
    using _style = { [Symbol.dispose]: () => style.remove() };
    await preloadHighlighter({ themes: Object.values(DEFAULT_THEMES), langs: ["typescript"] });
    const panel = () => (
      <div {...workspaceAreaProps("panel", 1, "Workspace panel")}>
        <div data-right-panel-surface-content>
          <AppAtomRegistryProvider>{filePreview("server.ts")}</AppAtomRegistryProvider>
        </div>
      </div>
    );
    const editorHasFocus = () => expect(deepActiveElement()?.matches("[data-content]")).toBe(true);

    await using screen = await render(panel());
    const focus = createWorkspaceFocusController(document);
    using _focus = { [Symbol.dispose]: focus.dispose };
    expect(focus.focus("panel")).toBe(true);
    state.file = {
      relativePath: "server.ts",
      contents: "const server = 1;\n",
      byteLength: 18,
      truncated: false,
    };
    await act(async () =>
      appAtomRegistry.refresh(getProjectFileQueryAtom(environmentId, "/workspace", "server.ts")),
    );
    await screen.rerender(panel());
    await vi.waitFor(editorHasFocus);
    await userEvent.keyboard("x");
    await vi.waitFor(() => expect(deepActiveElement()?.textContent).toContain("xconst server"));

    (deepActiveElement() as HTMLElement).blur();
    expect(focus.focus("panel", false)).toBe(true);
    await vi.waitFor(editorHasFocus);
    await userEvent.keyboard(
      isMacPlatform(navigator.platform) ? "{Meta>}f{/Meta}" : "{Control>}f{/Control}",
    );
    await vi.waitFor(() => expect(deepActiveElement()).toBeInstanceOf(HTMLInputElement));
  });

  it("focuses the editor when a file row is clicked or activated with Enter", async () => {
    using _settings = setup();
    localStorage.setItem("nabla-engine.fileExplorerOpen", "true");
    const style = document.createElement("style");
    style.textContent = appCss;
    document.head.append(style);
    using _style = { [Symbol.dispose]: () => style.remove() };
    await preloadHighlighter({ themes: Object.values(DEFAULT_THEMES), langs: ["typescript"] });
    state.file = {
      relativePath: "server.ts",
      contents: "const server = 1;\n",
      byteLength: 18,
      truncated: false,
    };
    await using screen = await render(
      <div {...workspaceAreaProps("panel", 1, "Workspace panel")} style={{ width: 900 }}>
        <div data-right-panel-surface-content>
          <AppAtomRegistryProvider>{filePreview("server.ts")}</AppAtomRegistryProvider>
        </div>
      </div>,
    );
    using _focus = {
      [Symbol.dispose]: startWorkspaceFocus({ subscribe: () => () => {} } as never),
    };
    const editorHasFocus = () => expect(deepActiveElement()?.matches("[data-content]")).toBe(true);
    // The explorer measures its parent row; a wrapper without a box would cap it at the minimum.
    await expect
      .element(screen.getByRole("separator", { name: "Resize file explorer" }))
      .toHaveAttribute("aria-valuemax", "560");
    const folderRow = screen.getByRole("treeitem", { name: "src" });
    const fileRow = screen.getByRole("treeitem", { name: "server.ts" });

    (folderRow.element() as HTMLElement).focus();
    await userEvent.keyboard("{Enter}");
    expect(document.activeElement).toBe(folderRow.element());

    await userEvent.click(fileRow);
    await vi.waitFor(editorHasFocus);

    (fileRow.element() as HTMLElement).focus();
    await userEvent.keyboard("{Enter}");
    await vi.waitFor(editorHasFocus);
  });
});

describe("source file scroll", () => {
  it("returns a file tab to where it was scrolled after another file was shown", async () => {
    using _settings = setup();
    const style = document.createElement("style");
    style.textContent = appCss;
    document.head.append(style);
    using _style = { [Symbol.dispose]: () => style.remove() };
    await preloadHighlighter({ themes: Object.values(DEFAULT_THEMES), langs: ["typescript"] });
    const sourceFile = (relativePath: string, lines: number) => {
      const contents = Array.from({ length: lines }, (_, i) => `const line${i} = ${i};`).join("\n");
      state.file = { relativePath, contents, byteLength: contents.length, truncated: false };
      // The app mounts under StrictMode, whose remount must not wipe the saved offset.
      return (
        <StrictMode>
          <div style={{ height: 400, display: "flex", flexDirection: "column" }}>
            {filePreview(relativePath)}
          </div>
        </StrictMode>
      );
    };
    const scroller = () => document.querySelector<HTMLElement>(".file-preview-virtualizer");

    await using screen = await render(sourceFile("a.ts", 2000));
    await vi.waitFor(() => expect(scroller()?.scrollHeight).toBeGreaterThan(5000));
    scroller()!.scrollTop = 4200;
    await vi.waitFor(() => expect(scroller()?.scrollTop).toBe(4200));

    await screen.rerender(sourceFile("b.ts", 1500));
    await vi.waitFor(() => expect(scroller()?.scrollTop).toBe(0));
    await screen.rerender(sourceFile("a.ts", 2000));

    await vi.waitFor(() => expect(scroller()?.scrollTop).toBe(4200));
  });
});

describe("source file comments", () => {
  it("keeps an unsent line comment when the appearance changes", async () => {
    using _settings = setup();
    const style = document.createElement("style");
    style.textContent = appCss;
    document.head.append(style);
    using _style = { [Symbol.dispose]: () => style.remove() };
    await preloadHighlighter({ themes: Object.values(DEFAULT_THEMES), langs: ["typescript"] });
    state.file = {
      relativePath: "server.ts",
      contents: "const server = 1;\n",
      byteLength: 18,
      truncated: false,
    };
    const panel = () => (
      <div style={{ height: 400, display: "flex", flexDirection: "column" }}>
        {filePreview("server.ts")}
      </div>
    );
    await using screen = await render(panel());
    const lineNumber = () =>
      screen.container
        .querySelector("diffs-container")
        ?.shadowRoot?.querySelector<HTMLElement>('[data-column-number="1"]');
    await vi.waitFor(() => expect(lineNumber()).toBeInstanceOf(HTMLElement));
    await userEvent.click(lineNumber()!);
    const comment = screen.getByRole("textbox", { name: /^Comment on lines/ });
    await comment.fill("Keep this comment");

    state.resolvedTheme = "light";
    await screen.rerender(panel());
    await expect.element(comment).toHaveValue("Keep this comment");
  });
});

describe("rendered Markdown task saves", () => {
  it("shows an error when the workspace rejects an autosave", async () => {
    using _settings = setup();
    state.writeFile.mockResolvedValue(AsyncResult.failure(Cause.fail("temporary write failure")));
    await using screen = await render(<ToastProvider>{markdownPreview(false)}</ToastProvider>);
    const error = page.getByText("Could not save tasks.md", { exact: true });
    {
      using _timers = fakeTimers();
      const checkbox = screen.container.querySelector<HTMLInputElement>('input[type="checkbox"]')!;

      await act(async () => checkbox.click());
      await act(async () => vi.advanceTimersByTimeAsync(500));
      expect(state.writeFile).toHaveBeenCalledOnce();
      expect(
        getOptimisticProjectFileQueryData(environmentId, "/workspace", "tasks.md")?.contents,
      ).toBe("- [x] Keep the rest of this file\n");
      expect(error.query()).not.toBeNull();
    }

    const retry = page.getByRole("button", { name: "Retry", exact: true });
    state.canWriteFiles = false;
    await retry.click();
    state.canWriteFiles = true;
    state.writeFile.mockResolvedValue(AsyncResult.success(undefined));
    await retry.click();
    await expect.element(error).not.toBeInTheDocument();
    expect(state.writeFile).toHaveBeenCalledTimes(2);
  });

  it("asks again if an explicit overwrite fails, without a second retry action", async () => {
    using _settings = setup();
    const conflict = new ProjectWriteFileError({
      cwd: "/workspace",
      relativePath: "tasks.md",
      failure: "changed_on_disk",
    });
    state.writeFile
      .mockResolvedValueOnce(AsyncResult.failure(Cause.fail(conflict)))
      .mockResolvedValueOnce(AsyncResult.failure(Cause.fail("temporary write failure")));
    await using screen = await render(
      <AppAtomRegistryProvider>
        <ToastProvider>{markdownPreview(false)}</ToastProvider>
      </AppAtomRegistryProvider>,
    );
    {
      using _timers = fakeTimers();
      const checkbox = screen.container.querySelector<HTMLInputElement>('input[type="checkbox"]')!;
      expect(checkbox.checked).toBe(false);
      await act(async () => checkbox.click());
      await act(async () => vi.advanceTimersByTimeAsync(500));
      expect(state.writeFile).toHaveBeenCalledOnce();
      expect(screen.getByText("File changed on disk").query()).not.toBeNull();
    }
    const save = screen.getByRole("button", { name: "Save", exact: true });
    await save.click();
    const error = page.getByText("Could not save tasks.md", { exact: true });
    await expect.element(error).toBeVisible();
    expect(page.getByRole("button", { name: "Retry" }).query()).toBeNull();
    expect(state.writeFile).toHaveBeenCalledTimes(2);
    await save.click();
    await expect.element(save).not.toBeInTheDocument();
    await expect.element(error).not.toBeInTheDocument();
    expect(state.writeFile).toHaveBeenCalledTimes(3);
  });

  it("keeps a truncated read read-only without queuing a replacement", async () => {
    using _settings = setup();
    await using screen = await render(markdownPreview(true));
    using _timers = fakeTimers();
    const checkbox = screen.container.querySelector<HTMLInputElement>('input[type="checkbox"]')!;
    expect(checkbox).not.toBeNull();
    expect(checkbox.disabled).toBe(true);
    expect(checkbox.readOnly).toBe(true);
    await act(async () => checkbox.click());
    await vi.advanceTimersByTimeAsync(500);
    expect(checkbox.checked).toBe(false);
    expect(getOptimisticProjectFileQueryData(environmentId, "/workspace", "tasks.md")).toBeNull();
    expect(state.writeFile).not.toHaveBeenCalled();
  });

  it("still toggles and saves tasks from a complete read", async () => {
    using _settings = setup();
    await using screen = await render(markdownPreview(false));
    using _timers = fakeTimers();
    const checkbox = screen.container.querySelector<HTMLInputElement>('input[type="checkbox"]')!;
    expect(checkbox).not.toBeNull();
    expect(checkbox.disabled).toBe(false);
    await act(async () => checkbox.click());
    await vi.advanceTimersByTimeAsync(500);
    expect(state.writeFile).toHaveBeenCalledExactlyOnceWith({
      environmentId,
      input: {
        cwd: "/workspace",
        relativePath: "tasks.md",
        contents: "- [x] Keep the rest of this file\n",
        ifRevisions: [fileContentRevision("- [ ] Keep the rest of this file\n")],
      },
    });
  });
});

describe("workspace document previews", () => {
  it("keeps an unchanged document loaded when another workspace change lands", async () => {
    using _settings = setup();
    await using screen = await render(documentPreview("mutation-1", "revision-1"));
    const preview = screen.getByTestId("office-preview");
    await expect.element(preview).toHaveTextContent("/assets/report.docx?mint=1");
    const loaded = preview.element();

    await screen.rerender(documentPreview("mutation-2", "revision-1"));

    expect(state.mintUrl, "an unchanged document re-minted its URL").toHaveBeenCalledOnce();
    expect(screen.container.contains(loaded), "an unchanged document was remounted").toBe(true);
  });

  it("keeps an unchanged document mounted while its revision check reloads", async () => {
    using _settings = setup();
    await using screen = await render(documentPreview("mutation-1", "revision-1"));
    const preview = screen.getByTestId("office-preview");
    await expect.element(preview).toHaveTextContent("/assets/report.docx?mint=1");
    const loaded = preview.element();

    state.assetUrl = { _tag: "Loading" };
    await screen.rerender(filePreview("report.docx", "mutation-1"));
    await screen.rerender(documentPreview("mutation-1", "revision-1"));

    expect(
      state.mintUrl,
      "a reloading revision check re-minted the document URL",
    ).toHaveBeenCalledOnce();
    expect(
      screen.container.contains(loaded),
      "a reloading revision check remounted the document",
    ).toBe(true);
  });

  it("reloads the document when its URL can no longer be minted", async () => {
    using _settings = setup();
    await using screen = await render(documentPreview("mutation-1", "revision-1"));
    const preview = screen.getByTestId("office-preview");
    await expect.element(preview).toHaveTextContent("/assets/report.docx?mint=1");

    state.assetUrl = { _tag: "Failure" };
    await screen.rerender(filePreview("report.docx", "mutation-2"));

    await expect.element(preview).toHaveTextContent("/assets/report.docx?mint=2");
  });

  it("loads the new bytes when the document itself changes", async () => {
    using _settings = setup();
    await using screen = await render(documentPreview("mutation-1", "revision-1"));
    const preview = screen.getByTestId("office-preview");
    await expect.element(preview).toHaveTextContent("/assets/report.docx?mint=1");

    await screen.rerender(documentPreview("mutation-2", "revision-2"));

    await expect.element(preview).toHaveTextContent("/assets/report.docx?mint=2");
  });
});

describe("rendered Markdown select all", () => {
  it("selects only the rendered file, including after a task toggle", async () => {
    using _settings = setup();
    await using screen = await render(
      <>
        <p>Transcript text from the chat thread.</p>
        {markdownPreview(false, "- [ ] Task item\n\nRendered file body.\n")}
      </>,
    );
    const expectFileOnlySelection = async () => {
      await userEvent.keyboard(
        isMacPlatform(navigator.platform) ? "{Meta>}a{/Meta}" : "{Control>}a{/Control}",
      );
      const selection = window.getSelection()?.toString() ?? "";
      expect(selection).toContain("Rendered file body.");
      expect(selection).not.toContain("Transcript text from the chat thread.");
    };

    await userEvent.click(screen.getByText("Rendered file body."));
    await expectFileOnlySelection();
    // A toggled checkbox keeps focus on an input inside the preview.
    await userEvent.click(screen.getByRole("checkbox"));
    await expectFileOnlySelection();
  });
});
