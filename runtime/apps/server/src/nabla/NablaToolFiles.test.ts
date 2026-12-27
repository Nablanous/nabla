// @effect-diagnostics nodeBuiltinImport:off - Effect's symlink makes no junctions.
import * as NodeFSP from "node:fs/promises";

import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import { ThreadId } from "@nabla-engine/contracts";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import { symlinksSupported } from "@nabla-engine/shared/testing/symlinks";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";

import * as ServerConfig from "../config.ts";
import { liveThreadShell } from "../mcp/McpToolAccess.testkit.ts";
import * as ThreadManagementService from "../orchestration-v2/ThreadManagementService.ts";
import * as ProjectService from "../project/ProjectService.ts";
import * as VcsDriverRegistry from "../vcs/VcsDriverRegistry.ts";
import * as VcsProcess from "../vcs/VcsProcess.ts";
import * as KnownWorkspaces from "../workspace/KnownWorkspaces.ts";
import * as WorkspaceEntries from "../workspace/WorkspaceEntries.ts";
import * as WorkspaceFileSystem from "../workspace/WorkspaceFileSystem.ts";
import * as WorkspacePaths from "../workspace/WorkspacePaths.ts";
import * as NablaToolFiles from "./NablaToolFiles.ts";

const layerFiles = WorkspaceFileSystem.layer.pipe(
  Layer.provide(Layer.mock(KnownWorkspaces.KnownWorkspaces)({})),
  Layer.provide(WorkspaceEntries.layer),
  Layer.provide(WorkspacePaths.layer),
  Layer.provide(VcsDriverRegistry.layer.pipe(Layer.provide(VcsProcess.layer))),
  Layer.provide(ServerConfig.ServerConfig.layerTest(process.cwd(), { prefix: "tool-files-" })),
  Layer.provideMerge(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)),
);

const threadId = ThreadId.make("thread:tool-files");

it.layer(layerFiles, { excludeTestServices: true })("NablaToolFiles", (it) => {
  /** Two threads: one works in a folder with these files, one has no folder. */
  const make = Effect.gen(function* () {
    const fs = yield* FileSystem.FileSystem;
    const path = yield* Path.Path;
    const outside = yield* fs.makeTempDirectoryScoped({ prefix: "tool-files-" });
    const root = path.join(outside, "project");
    const write = (file: string, content: string | Uint8Array) =>
      Effect.gen(function* () {
        const target = path.join(root, file);
        yield* fs.makeDirectory(path.dirname(target), { recursive: true });
        yield* fs.writeFile(
          target,
          typeof content === "string" ? new TextEncoder().encode(content) : content,
        );
      });
    yield* write("cut/cues.srt", "1\n00:00:01,000 --> 00:00:02,500\n안녕\n");
    yield* write("../beside.txt", "beside");
    const { read } = yield* NablaToolFiles.NablaToolFiles.pipe(
      Effect.provide(
        NablaToolFiles.layer.pipe(
          Layer.provide(
            Layer.mock(ThreadManagementService.ThreadManagementService)({
              getThreadShell: (id) =>
                Effect.succeed(
                  id === threadId ? { ...liveThreadShell(id), worktreePath: root } : null,
                ),
            }),
          ),
          Layer.provide(
            Layer.mock(ProjectService.ProjectService)({
              getById: () => Effect.succeedNone,
            }),
          ),
        ),
      ),
    );
    return { fs, path, root, outside, write, read };
  });

  it.effect("reads a text file in the thread's folder, by either kind of path", () =>
    Effect.gen(function* () {
      const { path, root, read } = yield* make;
      const cues = "1\n00:00:01,000 --> 00:00:02,500\n안녕\n";
      expect(yield* read(threadId, "cut/cues.srt")).toBe(cues);
      expect(yield* read(threadId, path.join(root, "cut", "cues.srt"))).toBe(cues);
    }).pipe(Effect.scoped),
  );

  it.effect("refuses what it can't hand to a tool, and says why", () =>
    Effect.gen(function* () {
      const { path, outside, write, read } = yield* make;
      yield* write(".env.local", "KEY=fixture");
      yield* write(".ssh/config", "Host fixture");
      yield* write("clip.mp4", new Uint8Array([0, 1, 2, 0, 255, 254]));
      yield* write("long.csv", "a,b\n".repeat(300_000));
      const refused = (file: string) =>
        Effect.map(Effect.flip(read(threadId, file)), ({ message }) => message);
      for (const file of ["../beside.txt", path.join(outside, "beside.txt"), "~/notes.txt"]) {
        expect(yield* refused(file)).toBe(`\`${file}\` is outside this thread's folder.`);
      }
      expect(yield* refused(".env.local")).toContain("may hold keys");
      expect(yield* refused(".ssh/config")).toContain("may hold keys");
      expect(yield* refused("clip.mp4")).toContain("is not text");
      expect(yield* refused("cut")).toContain("is a folder");
      expect(yield* refused("cut/none.srt")).toContain("can't be read");
      expect(yield* refused("long.csv")).toContain("is over 1 MB");
      expect(
        (yield* Effect.flip(read(ThreadId.make("thread:gone"), "cut/cues.srt"))).message,
      ).toContain("no folder");
    }).pipe(Effect.scoped),
  );

  it.effect.skipIf(!symlinksSupported)("follows no link out of the folder", () =>
    Effect.gen(function* () {
      const { fs, path, root, outside, read } = yield* make;
      yield* fs.symlink(path.join(outside, "beside.txt"), path.join(root, "link.txt"));
      expect((yield* Effect.flip(read(threadId, "link.txt"))).message).toContain("outside");
    }).pipe(Effect.scoped),
  );

  it.effect.skipIf(!symlinksSupported)("reads no file with keys through another name", () =>
    Effect.gen(function* () {
      const { fs, path, root, write, read } = yield* make;
      yield* write(".env", "KEY=fixture");
      yield* write("safe/config", "Host fixture");
      yield* fs.symlink(path.join(root, ".env"), path.join(root, "notes.txt"));
      yield* fs.rename(path.join(root, "safe"), path.join(root, ".ssh"));
      yield* fs.symlink(path.join(root, ".ssh"), path.join(root, "docs"));
      for (const file of ["notes.txt", "docs/config"]) {
        expect((yield* Effect.flip(read(threadId, file))).message, file).toContain("may hold keys");
      }
    }).pipe(Effect.scoped),
  );

  it.effect("knows Windows' other names for a file", () =>
    Effect.gen(function* () {
      if ((yield* HostProcess.Platform) !== "win32") return;
      const { path, root, write, read } = yield* make;
      yield* write(".env", "KEY=fixture");
      yield* write(".ssh/config", "Host fixture");
      // Unlike a link, a junction needs no permission.
      yield* Effect.promise(() =>
        NodeFSP.symlink(path.join(root, ".ssh"), path.join(root, "docs"), "junction"),
      );
      const refused = (file: string) =>
        Effect.map(Effect.flip(read(threadId, file)), ({ message }) => message);
      for (const file of [".env::$DATA", ".env.", "docs/config"]) {
        expect(yield* refused(file), file).toContain("may hold keys");
      }
      // Only some drives keep short names. Without them there is no such file.
      expect(yield* refused("ENV~1")).toMatch(/may hold keys|can't be read/u);
    }).pipe(Effect.scoped),
  );

  it("knows the files that hold keys by their names", () => {
    const names = [
      ".env",
      ".npmrc",
      "id_ed25519",
      "tls/server.pem",
      "credentials.json",
      "my-secrets.json",
      ".env::$DATA",
      ".env.",
      "tls/server.pem ",
      ".ssh::$INDEX_ALLOCATION/config",
      "backup-10:00.key",
      "HEAD:server.pem",
    ];
    for (const name of names) expect(NablaToolFiles.mayHoldKeys(name), name).toBe(true);
    for (const name of [
      "secretary.txt",
      "environment.md",
      "tokens.csv",
      "keynote.txt",
      "a.txt:b",
    ]) {
      expect(NablaToolFiles.mayHoldKeys(name), name).toBe(false);
    }
  });
});
