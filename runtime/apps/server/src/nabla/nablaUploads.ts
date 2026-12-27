// @effect-diagnostics nodeBuiltinImport:off - Effect's realPath keeps Windows short names.
import * as NodeFSP from "node:fs/promises";

import { OrchestratorMcpFailure } from "@nabla-engine/contracts";
import { isNetworkPath } from "@nabla-engine/shared/path";
import * as Effect from "effect/Effect";
import * as Path from "effect/Path";

import { makeIsServerInternalPath } from "../auth/serverInternalPaths.ts";
import * as ServerConfig from "../config.ts";
import { loadCaller } from "../mcp/threadAccess.ts";
import { threadWorkspaceRoot } from "../project/threadWorkspaceRoot.ts";
import { isWithinRoot } from "../workspace/KnownWorkspaces.ts";
import { mayHoldKeys } from "./NablaToolFiles.ts";

const realPath = (file: string) =>
  Effect.promise(() => NodeFSP.realpath(file).catch(() => undefined));

/**
 * Refuses the files an agent may not put on a web page (Nabla D822). The page gives their contents
 * to the agent and to its site, so an upload reads files like any other tool: only a thread with
 * full access reads outside its folder without asking.
 */
export const assertUploadable = Effect.fn("nabla.assertUploadable")(function* (
  files: ReadonlyArray<string>,
) {
  const { caller, limits } = yield* loadCaller();
  if (limits.runtimeMode === "full-access" && limits.interactionMode === "default") return;
  const config = yield* ServerConfig.ServerConfig;
  const path = yield* Path.Path;
  const isServerInternalPath = yield* makeIsServerInternalPath;
  const folder = caller && (yield* threadWorkspaceRoot(caller.id));
  const root = folder === undefined ? undefined : yield* realPath(folder);
  // The user's attachments and what the browser itself saved for the agent.
  const given = yield* Effect.forEach(
    [
      config.attachmentsDir,
      config.browserArtifactsDir,
      path.join(config.stateDir, "server-browser", "downloads"),
    ],
    realPath,
  );
  for (const file of files) {
    const refused = (reason: string) =>
      new OrchestratorMcpFailure({ code: "capability_denied", message: `\`${file}\` ${reason}` });
    // Before anything opens the path: Windows signs in to the computer it names.
    if (isNetworkPath(file)) return yield* refused("is on another computer.");
    const real = yield* realPath(file);
    if (real === undefined) return yield* refused("can't be read. Check its path.");
    if (given.some((dir) => dir !== undefined && isWithinRoot(path, real, dir))) continue;
    if (root === undefined || !isWithinRoot(path, real, root)) {
      return yield* refused(
        "is outside this thread's folder, and only a thread with full access uploads from there. Copy it into the folder, or ask the user to choose it in the browser panel.",
      );
    }
    if (
      mayHoldKeys(path.relative(root, real)) ||
      mayHoldKeys(path.basename(file)) ||
      (yield* isServerInternalPath(real))
    ) {
      return yield* refused(
        "may hold keys, so no agent uploads it here. The user can choose it in the browser panel.",
      );
    }
    const isFolder = yield* Effect.promise(() =>
      NodeFSP.stat(real).then(
        (info) => info.isDirectory(),
        () => false,
      ),
    );
    if (isFolder) return yield* refused("is a folder. Give its files.");
  }
});
