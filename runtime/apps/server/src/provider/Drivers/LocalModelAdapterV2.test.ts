// @effect-diagnostics nodeBuiltinImport:off - the workspace tools under test use Node fs directly.
import * as NodeFS from "node:fs";
import * as NodeFSP from "node:fs/promises";
import * as NodeOS from "node:os";
import * as NodePath from "node:path";

import { describe, expect, it } from "vite-plus/test";

import {
  createCheckedFile,
  execWorkspaceReadTool,
  execWorkspaceWriteTool,
  makeCheckedFolder,
  makeWorkspaceFolders,
  offeredToolNames,
  openResolvedWorkspaceFile,
  resolveWorkspacePath,
  toolCallPolicy,
  writeResolvedWorkspaceFile,
  writesGuardedFile,
} from "./LocalModelAdapterV2.ts";

const READ_ONLY = offeredToolNames([
  { function: { name: "list_files" } },
  { function: { name: "read_file" } },
  { function: { name: "search_files" } },
]);
const ALL = offeredToolNames([
  ...[...READ_ONLY].map((name) => ({ function: { name } })),
  { function: { name: "write_file" } },
  { function: { name: "edit_file" } },
  { function: { name: "run_command" } },
]);

describe("toolCallPolicy", () => {
  it("never runs a tool the request did not offer", () => {
    const none = offeredToolNames([]);
    for (const name of ["read_file", "write_file", "run_command", "delete_everything"]) {
      expect(toolCallPolicy(name, none, "full-access", "default").kind).toBe("refuse");
    }
    // Plan mode offers only the read tools: a write call is refused before any approval.
    expect(toolCallPolicy("write_file", READ_ONLY, "full-access", "plan")).toEqual({
      kind: "refuse",
      reason: "Refused: write_file is not a tool offered in this request.",
    });
    expect(toolCallPolicy("unknown_tool", ALL, "full-access", "default").kind).toBe("refuse");
  });

  it("keeps the approval rules for offered tools", () => {
    expect(toolCallPolicy("read_file", READ_ONLY, "approval-required", "plan").kind).toBe("allow");
    expect(toolCallPolicy("write_file", ALL, "approval-required", "default").kind).toBe("ask");
    expect(toolCallPolicy("run_command", ALL, "auto-accept-edits", "default").kind).toBe("ask");
    expect(toolCallPolicy("run_command", ALL, "full-access", "default").kind).toBe("allow");
    expect(toolCallPolicy("run_command", ALL, "full-access", "plan").kind).toBe("refuse");
  });

  it("asks before it writes a file that starts programs, unless commands run unasked too", () => {
    for (const name of ["write_file", "edit_file"]) {
      const policy = (mode: "auto-accept-edits" | "full-access", guardedFile?: boolean) =>
        toolCallPolicy(name, ALL, mode, "default", guardedFile).kind;
      expect(policy("auto-accept-edits", false)).toBe("allow");
      expect(policy("auto-accept-edits", true)).toBe("ask");
      expect(policy("auto-accept-edits")).toBe("ask");
      expect(policy("full-access", true)).toBe("allow");
    }
  });

  it("saves memory without asking, but not in Plan mode", () => {
    const memory = offeredToolNames([
      { function: { name: "nabla_memory_search" } },
      { function: { name: "nabla_memory_write" } },
    ]);
    const policy = (name: string, mode: "default" | "plan") =>
      toolCallPolicy(name, memory, "approval-required", mode).kind;
    expect(policy("nabla_memory_search", "default")).toBe("allow");
    expect(policy("nabla_memory_write", "default")).toBe("allow");
    expect(policy("nabla_memory_search", "plan")).toBe("allow");
    expect(policy("nabla_memory_write", "plan")).toBe("refuse");
  });
});

/** A workspace and a sibling `outside` folder, both under one temp root, with `workspace/link` → `outside`. */
async function withEscapingLink(run: (cwd: string, outside: string) => Promise<void>) {
  const root = await NodeFSP.mkdtemp(NodePath.join(NodeOS.tmpdir(), "nabla-engine-local-model-"));
  try {
    const cwd = NodePath.join(root, "workspace");
    const outside = NodePath.join(root, "outside");
    await NodeFSP.mkdir(cwd);
    await NodeFSP.mkdir(outside);
    await NodeFSP.writeFile(NodePath.join(outside, "secret.txt"), "outside secret", "utf8");
    await NodeFSP.writeFile(NodePath.join(cwd, "inside.txt"), "inside text", "utf8");
    // A directory junction on Windows (no privilege needed), a directory symlink elsewhere.
    await NodeFSP.symlink(outside, NodePath.join(cwd, "link"), "junction");
    await run(cwd, outside);
  } finally {
    await NodeFSP.rm(root, { recursive: true, force: true });
  }
}

// libuv's exclusive open (UV_FS_O_EXLOCK), which Node does not export: Windows refuses it while
// any handle to the file is open.
const UV_FS_O_EXLOCK = 0x1000_0000;

/** Whether this process still holds `file` open: Linux lists it in /proc, Windows refuses EXLOCK. */
async function holdsOpen(file: string): Promise<boolean> {
  const fds = await NodeFSP.readdir("/proc/self/fd").catch(() => null);
  if (fds !== null) {
    const real = await NodeFSP.realpath(file);
    for (const fd of fds) {
      if ((await NodeFSP.readlink(`/proc/self/fd/${fd}`).catch(() => "")) === real) return true;
    }
    return false;
  }
  try {
    await (await NodeFSP.open(file, NodeFS.constants.O_RDONLY | UV_FS_O_EXLOCK)).close();
    return false;
  } catch (err) {
    // Any other refusal (an OS without the flag) cannot tell, so it does not claim a held handle.
    return (err as NodeJS.ErrnoException).code === "EBUSY";
  }
}

describe("workspace boundary", () => {
  it("refuses reads, listings and searches through a link that leaves the workspace", () =>
    withEscapingLink(async (cwd) => {
      expect(await resolveWorkspacePath(cwd, "link/secret.txt")).toBeNull();
      const read = await execWorkspaceReadTool(cwd, "read_file", { path: "link/secret.txt" });
      expect(read.ok).toBe(false);
      expect(read.output).not.toContain("outside secret");
      expect((await execWorkspaceReadTool(cwd, "list_files", { path: "link" })).ok).toBe(false);
      const search = await execWorkspaceReadTool(cwd, "search_files", { query: "secret" });
      expect(search.output).not.toContain("outside secret");

      const inside = await execWorkspaceReadTool(cwd, "read_file", { path: "inside.txt" });
      expect(inside).toEqual({ ok: true, output: "1: inside text" });
    }));

  it("knows a write to a file that starts programs, by any name that opens it", () =>
    withEscapingLink(async (cwd) => {
      await NodeFSP.mkdir(NodePath.join(cwd, ".git"));
      await NodeFSP.symlink(NodePath.join(cwd, ".git"), NodePath.join(cwd, "docs"), "junction");
      const guarded = (path: string, name = "write_file") =>
        writesGuardedFile(cwd, name, { path, content: "x" });
      for (const path of [
        ".git/config",
        "./sub/../.git/hooks/pre-commit",
        "docs/config",
        ".claude/settings.json",
        ...(NodePath.sep === "\\" ? ["GIT~1/config", ".git::$INDEX_ALLOCATION/config"] : []),
      ]) {
        expect(await guarded(path), path).toBe(true);
        expect(await guarded(path, "edit_file"), path).toBe(true);
      }
      expect(await guarded("inside.txt")).toBe(false);
      expect(await guarded("new/notes.md")).toBe(false);
      // The tool itself refuses these, so nobody is asked first.
      expect(await guarded("link/new.txt")).toBe(false);
      expect(await guarded("../outside/new.txt")).toBe(false);
      expect(await guarded(".git/config", "read_file")).toBe(false);
    }));

  it("refuses writes and edits through a link, also below a folder that does not exist yet", () =>
    withEscapingLink(async (cwd, outside) => {
      const signal = new AbortController().signal;
      for (const path of ["link/new.txt", "link/deeper/new.txt"]) {
        const result = await execWorkspaceWriteTool(
          cwd,
          "write_file",
          { path, content: "x" },
          signal,
        );
        expect(result).toEqual({ ok: false, output: "Refused: path escapes the workspace root." });
      }
      const edit = await execWorkspaceWriteTool(
        cwd,
        "edit_file",
        { path: "link/secret.txt", target: "outside", replacement: "changed" },
        signal,
      );
      expect(edit.ok).toBe(false);
      expect(await NodeFSP.readdir(outside)).toEqual(["secret.txt"]);
      expect(await NodeFSP.readFile(NodePath.join(outside, "secret.txt"), "utf8")).toBe(
        "outside secret",
      );

      const created = await execWorkspaceWriteTool(
        cwd,
        "write_file",
        { path: "notes/new.txt", content: "kept inside" },
        signal,
      );
      expect(created.ok).toBe(true);
      expect(await NodeFSP.readFile(NodePath.join(cwd, "notes", "new.txt"), "utf8")).toBe(
        "kept inside",
      );
    }));

  it("refuses a lexical escape", () =>
    withEscapingLink(async (cwd) => {
      expect(await resolveWorkspacePath(cwd, "../outside/secret.txt")).toBeNull();
      expect(await resolveWorkspacePath(cwd, NodePath.join(cwd, "inside.txt"))).toBe(
        NodePath.join(await NodeFSP.realpath(cwd), "inside.txt"),
      );
    }));

  it("refuses writes through a dangling link, which would create its target outside", () =>
    withEscapingLink(async (cwd, outside) => {
      const signal = new AbortController().signal;
      await NodeFSP.symlink(
        NodePath.join(outside, "created.txt"),
        NodePath.join(cwd, "dangle.txt"),
        "file",
      );
      await NodeFSP.symlink(
        NodePath.join(outside, "not-yet"),
        NodePath.join(cwd, "dangle-dir"),
        "junction",
      );
      for (const path of ["dangle.txt", "dangle-dir/new.txt", "dangle-dir/deeper/new.txt"]) {
        expect(await resolveWorkspacePath(cwd, path)).toBeNull();
        const result = await execWorkspaceWriteTool(
          cwd,
          "write_file",
          { path, content: "x" },
          signal,
        );
        expect(result).toEqual({ ok: false, output: "Refused: path escapes the workspace root." });
      }
      expect(await NodeFSP.readdir(outside)).toEqual(["secret.txt"]);
    }));

  it("drops a handle when a link replaced the checked file before it was opened", () =>
    withEscapingLink(async (cwd, outside) => {
      const swapped = NodePath.join(cwd, "swap.txt");
      await NodeFSP.writeFile(swapped, "checked", "utf8");
      const checked = await resolveWorkspacePath(cwd, "swap.txt");
      expect(checked).not.toBeNull();
      for (const [linkTarget, flags] of [
        [NodePath.join(outside, "secret.txt"), NodeFS.constants.O_RDONLY],
        [NodePath.join(outside, "secret.txt"), NodeFS.constants.O_RDWR],
        // A link to another file inside is still not the file that was checked.
        [NodePath.join(cwd, "inside.txt"), NodeFS.constants.O_RDWR],
      ] as const) {
        await NodeFSP.rm(swapped, { force: true });
        await NodeFSP.symlink(linkTarget, swapped, "file");
        expect(await openResolvedWorkspaceFile(cwd, "swap.txt", checked!, flags)).toBeNull();
      }
      expect(await NodeFSP.readFile(NodePath.join(outside, "secret.txt"), "utf8")).toBe(
        "outside secret",
      );

      await NodeFSP.rm(swapped, { force: true });
      await NodeFSP.writeFile(swapped, "checked again", "utf8");
      const handle = await openResolvedWorkspaceFile(
        cwd,
        "swap.txt",
        checked!,
        NodeFS.constants.O_RDONLY,
      );
      expect(handle).not.toBeNull();
      expect(await handle!.readFile("utf8")).toBe("checked again");
      await handle!.close();
    }));

  it("makes nothing outside when a link replaced a missing parent folder after the check", () =>
    withEscapingLink(async (cwd, outside) => {
      for (const rel of ["made/new.txt", "made/deeper/new.txt"]) {
        const checked = await resolveWorkspacePath(cwd, rel);
        expect(checked).not.toBeNull();
        // The folder the check found missing now exists as a link out of the workspace.
        await NodeFSP.symlink(outside, NodePath.join(cwd, "made"), "junction");
        expect(await writeResolvedWorkspaceFile(cwd, rel, checked!, "x")).toEqual({
          ok: false,
          output: "Refused: path escapes the workspace root.",
        });
        expect(await NodeFSP.readdir(outside)).toEqual(["secret.txt"]);
        await NodeFSP.rm(NodePath.join(cwd, "made"), { force: true });
      }

      const checked = await resolveWorkspacePath(cwd, "made/deeper/new.txt");
      expect(await writeResolvedWorkspaceFile(cwd, "made/deeper/new.txt", checked!, "x")).toEqual({
        ok: true,
        output: "Wrote 1 characters to made/deeper/new.txt.",
      });
      expect(await NodeFSP.readFile(NodePath.join(cwd, "made", "deeper", "new.txt"), "utf8")).toBe(
        "x",
      );
    }));

  it("makes no folder or file through a checked folder swapped before something is made in it", () =>
    withEscapingLink(async (cwd, outside) => {
      const realRoot = (await resolveWorkspacePath(cwd, "."))!;
      const made = await makeWorkspaceFolders(realRoot, ["made"]);
      expect(made).not.toBeNull();
      // Mid-write: the folder just checked and made becomes a link out of the workspace.
      await NodeFSP.rmdir(made!.path);
      await NodeFSP.symlink(outside, made!.path, "junction");
      expect(await makeCheckedFolder(realRoot, made!, "deeper")).toBeNull();
      const target = NodePath.join(made!.path, "new.txt");
      expect(await createCheckedFile(cwd, "made/new.txt", target, realRoot, made!)).toBeNull();
      expect(await NodeFSP.readdir(outside)).toEqual(["secret.txt"]);
    }));

  it("on a failed creation check closes the handle and never deletes or writes the file there", () =>
    withEscapingLink(async (cwd) => {
      const realRoot = (await resolveWorkspacePath(cwd, "."))!;
      const root = (await makeWorkspaceFolders(realRoot, []))!;
      // `elsewhere.txt` never resolves to the target, so the check after creating it fails.
      for (const [name, before] of [
        ["made.txt", null],
        ["theirs.txt", "theirs"],
      ] as const) {
        const target = NodePath.join(realRoot, name);
        if (before !== null) await NodeFSP.writeFile(target, before, "utf8");
        expect(await createCheckedFile(cwd, "elsewhere.txt", target, realRoot, root)).toBeNull();
        expect(await NodeFSP.readFile(target, "utf8")).toBe(before ?? "");
        expect(await holdsOpen(target)).toBe(false);
      }
    }));

  it("writes an in-workspace link to its real file in another folder, never one leaving", () =>
    withEscapingLink(async (cwd, outside) => {
      const signal = new AbortController().signal;
      await NodeFSP.mkdir(NodePath.join(cwd, "src"));
      await NodeFSP.mkdir(NodePath.join(cwd, "docs"));
      await NodeFSP.writeFile(NodePath.join(cwd, "src", "real.txt"), "old", "utf8");
      await NodeFSP.symlink(
        NodePath.join(cwd, "src", "real.txt"),
        NodePath.join(cwd, "docs", "alias.txt"),
        "file",
      );
      const written = await execWorkspaceWriteTool(
        cwd,
        "write_file",
        { path: "docs/alias.txt", content: "new" },
        signal,
      );
      expect(written.ok).toBe(true);
      expect(await NodeFSP.readFile(NodePath.join(cwd, "src", "real.txt"), "utf8")).toBe("new");
      expect((await NodeFSP.lstat(NodePath.join(cwd, "docs", "alias.txt"))).isSymbolicLink()).toBe(
        true,
      );

      await NodeFSP.symlink(
        NodePath.join(outside, "secret.txt"),
        NodePath.join(cwd, "docs", "out.txt"),
        "file",
      );
      expect(
        await execWorkspaceWriteTool(
          cwd,
          "write_file",
          { path: "docs/out.txt", content: "x" },
          signal,
        ),
      ).toEqual({ ok: false, output: "Refused: path escapes the workspace root." });
      expect(await NodeFSP.readFile(NodePath.join(outside, "secret.txt"), "utf8")).toBe(
        "outside secret",
      );
    }));

  it("edits and rewrites through one handle, cutting a shorter result's old tail", () =>
    withEscapingLink(async (cwd) => {
      const signal = new AbortController().signal;
      const file = NodePath.join(cwd, "inside.txt");
      const edit = (target: string, replacement: string) =>
        execWorkspaceWriteTool(
          cwd,
          "edit_file",
          { path: "inside.txt", target, replacement },
          signal,
        );
      expect((await edit("inside", "a much longer inside")).ok).toBe(true);
      expect(await NodeFSP.readFile(file, "utf8")).toBe("a much longer inside text");
      expect((await edit("a much longer inside text", "x")).ok).toBe(true);
      expect(await NodeFSP.readFile(file, "utf8")).toBe("x");

      const written = await execWorkspaceWriteTool(
        cwd,
        "write_file",
        { path: "inside.txt", content: "y" },
        signal,
      );
      expect(written.ok).toBe(true);
      expect(await NodeFSP.readFile(file, "utf8")).toBe("y");
    }));

  it("writes through a link that stays inside to the real folder it names", () =>
    withEscapingLink(async (cwd) => {
      await NodeFSP.mkdir(NodePath.join(cwd, "real"));
      await NodeFSP.symlink(NodePath.join(cwd, "real"), NodePath.join(cwd, "alias"), "junction");
      const target = NodePath.join(await NodeFSP.realpath(cwd), "real", "new.txt");
      expect(await resolveWorkspacePath(cwd, "alias/new.txt")).toBe(target);
      const result = await execWorkspaceWriteTool(
        cwd,
        "write_file",
        { path: "alias/new.txt", content: "kept inside" },
        new AbortController().signal,
      );
      expect(result.ok).toBe(true);
      expect(await NodeFSP.readFile(target, "utf8")).toBe("kept inside");
    }));
});
