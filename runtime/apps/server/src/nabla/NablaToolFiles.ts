// @effect-diagnostics nodeBuiltinImport:off - Effect's realPath keeps Windows short names.
import * as NodeFSP from "node:fs/promises";

import { NablaMcpFailure, type ThreadId } from "@nabla-engine/contracts";
import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";

import * as ThreadManagementService from "../orchestration-v2/ThreadManagementService.ts";
import * as ProjectService from "../project/ProjectService.ts";
import { threadWorkspaceRoot } from "../project/threadWorkspaceRoot.ts";
import { isWithinRoot } from "../workspace/KnownWorkspaces.ts";
import * as WorkspaceFileSystem from "../workspace/WorkspaceFileSystem.ts";

/** The text of a file in a thread's own folder, for a Studio tool that works on one. */
export class NablaToolFiles extends Context.Service<
  NablaToolFiles,
  {
    readonly read: (threadId: ThreadId, file: string) => Effect.Effect<string, NablaMcpFailure>;
  }
>()("@nabla-engine/server/nabla/NablaToolFiles") {}

const KEY_FOLDERS = new Set([".ssh", ".gnupg", ".aws", ".kube", ".codex", ".claude", ".grok"]);
const KEY_FILES =
  /^(?:\.env(?:\..*)?|\.(?:netrc|npmrc|pypirc|pgpass|htpasswd|git-credentials|dockercfg)|_netrc|api[-_]token|id_(?:rsa|dsa|ecdsa|ed25519).*|(?:auth|cookies|tokens?)\.json|cookies\.txt|(?:.*[._-])?(?:credentials?|secrets?)(?:\.json)?|service[-_]account.*|.*\.(?:pem|key|p12|pfx|jks|kdbx))$/iu;

/** Whether a file is named like the ones that hold keys. A tool's answer goes back to the model. */
export const mayHoldKeys = (relativePath: string) => {
  const written = relativePath.split(/[\\/]+/u);
  // Windows opens `.env::$DATA`, `.env.` and `.env ` as `.env`. Elsewhere `10:00.key` is a whole name.
  const opened = written.map((part) => part.replace(/:.*$/su, "").replace(/[. ]+$/u, ""));
  return [written, opened].some(
    (parts) =>
      parts.some((part) => KEY_FOLDERS.has(part.toLowerCase())) ||
      KEY_FILES.test(parts.at(-1) ?? ""),
  );
};

const reasonFor = (error: { readonly _tag: string }) => {
  switch (error._tag) {
    case "WorkspaceBinaryFileError":
      return "is not text in UTF-8.";
    case "WorkspacePathNotFileError":
      return "is a folder. Give one file.";
    case "WorkspacePathOutsideRootError":
    case "WorkspaceFilePathEscapeError":
      return "is outside this thread's folder.";
    default:
      return "can't be read. Check its path in this thread's folder.";
  }
};

const make = Effect.gen(function* () {
  const files = yield* WorkspaceFileSystem.WorkspaceFileSystem;
  const path = yield* Path.Path;
  const services = yield* Effect.context<
    ThreadManagementService.ThreadManagementService | ProjectService.ProjectService
  >();
  const read: NablaToolFiles["Service"]["read"] = Effect.fn("NablaToolFiles.read")(
    function* (threadId, file) {
      const refused = (reason: string) =>
        new NablaMcpFailure({ code: "invalid_request", message: `\`${file}\` ${reason}` });
      const root = yield* threadWorkspaceRoot(threadId).pipe(Effect.provide(services));
      if (root === undefined) {
        return yield* new NablaMcpFailure({
          code: "invalid_request",
          message: "This thread has no folder to read files from.",
        });
      }
      // The reader checks only relative paths against the folder, and expands `~`.
      const relativePath = path.isAbsolute(file) ? path.relative(root, file) : file;
      if (/^~[\\/]/u.test(file) || !isWithinRoot(path, path.resolve(root, relativePath), root)) {
        return yield* refused("is outside this thread's folder.");
      }
      // A link or a Windows short name (`ENV~1`) can stand for another file in the folder.
      const realPath = yield* Effect.promise(() =>
        Promise.all([
          NodeFSP.realpath(root),
          NodeFSP.realpath(path.resolve(root, relativePath)),
        ]).then(
          ([realRoot, realFile]) => path.relative(realRoot, realFile),
          () => relativePath,
        ),
      );
      if (mayHoldKeys(relativePath) || mayHoldKeys(realPath)) {
        return yield* refused("may hold keys, so no tool reads it.");
      }
      const { contents, truncated } = yield* files
        .readFile({ cwd: root, relativePath })
        .pipe(Effect.mapError((error) => refused(reasonFor(error))));
      if (truncated) return yield* refused("is over 1 MB. Give a smaller part of it.");
      return contents;
    },
  );
  return NablaToolFiles.of({ read });
});

export const layer = Layer.effect(NablaToolFiles, make);
