// @effect-diagnostics nodeBuiltinImport:off - builds a junction, which needs no privilege on Windows.
import * as NodeFS from "node:fs";

import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, describe, expect, it } from "@effect/vitest";
import * as HostProcess from "./HostProcess.ts";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Path from "effect/Path";

import { ENGINE_ENV_PREFIX, LIVE_INSTALL_ENV_PREFIX } from "./nablaIdentity.ts";
import {
  assertNotLiveInstall,
  DEV_RUNNER_HANDOFF_ENV,
  scrubInheritedEnvironment,
} from "./nablaLiveInstallGuard.ts";

describe("scrubInheritedEnvironment", () => {
  it("drops what a live T3 server hands its agent shells and keeps everything else", () => {
    const env: NodeJS.ProcessEnv = {
      T3CODE_CLI_PATH: "C:\\live\\bin\\t3.cmd",
      T3CODE_THREAD_ID: "thread-1",
      T3CODE_DESKTOP_HOST_SCOPE: "scope",
      T3CODE_HOME: "C:\\Users\\me\\.t3",
      T3CODE_PORT: "3773",
      T3CODE_HOST: "0.0.0.0",
      T3CODE_LAN: "true",
      T3CODE_LOG_LEVEL: "Debug",
      PATH: "C:\\bin",
    };

    expect(scrubInheritedEnvironment(env)).toEqual([
      "T3CODE_CLI_PATH",
      "T3CODE_THREAD_ID",
      "T3CODE_DESKTOP_HOST_SCOPE",
      "T3CODE_HOME",
      "T3CODE_PORT",
      "T3CODE_HOST",
      "T3CODE_LAN",
    ]);
    expect(env).toEqual({ T3CODE_LOG_LEVEL: "Debug", PATH: "C:\\bin" });
  });

  it("keeps only the home, port and host the dev runner handed off, then drops the marker", () => {
    const [home, port, cliPath, threadId] = ["HOME", "PORT", "CLI_PATH", "THREAD_ID"].map(
      (suffix) => `${ENGINE_ENV_PREFIX}${suffix}`,
    ) as [string, string, string, string];
    const env: NodeJS.ProcessEnv = {
      [DEV_RUNNER_HANDOFF_ENV]: `${home}, ${port},${cliPath},${threadId}`,
      [home]: "C:\\Users\\me\\.nabla-engine-dev",
      [port]: "43773",
      [cliPath]: "C:\\engine\\bin\\engine.cmd",
      [threadId]: "thread-1",
    };

    expect(scrubInheritedEnvironment(env)).toEqual([cliPath, threadId]);
    expect(env).toEqual({ [home]: "C:\\Users\\me\\.nabla-engine-dev", [port]: "43773" });
    // The marker is gone, so a second entry (a child of this server) drops them too.
    expect(scrubInheritedEnvironment(env)).toEqual([home, port]);
  });

  it.skipIf(ENGINE_ENV_PREFIX === LIVE_INSTALL_ENV_PREFIX)(
    "never keeps a live T3 name, even one the hand-off marker names",
    () => {
      const env: NodeJS.ProcessEnv = {
        [DEV_RUNNER_HANDOFF_ENV]: "T3CODE_HOME,T3CODE_PORT",
        T3CODE_HOME: "C:\\Users\\me\\.t3",
        T3CODE_PORT: "3773",
      };

      expect(scrubInheritedEnvironment(env)).toEqual(["T3CODE_HOME", "T3CODE_PORT"]);
      expect(env).toEqual({});
    },
  );
});

it.layer(NodeServices.layer)("assertNotLiveInstall", (it) => {
  const makeHome = Effect.gen(function* () {
    const fs = yield* FileSystem.FileSystem;
    const path = yield* Path.Path;
    const home = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-live-guard-" });
    const liveHome = path.join(home, ".t3");
    yield* fs.makeDirectory(path.join(liveHome, "userdata"), { recursive: true });
    return { home, liveHome, path };
  });

  const check = (
    home: string,
    input: { readonly baseDir: string; readonly port?: number },
    platform: NodeJS.Platform = "linux",
  ) =>
    assertNotLiveInstall({ baseDir: input.baseDir, port: input.port }).pipe(
      Effect.provideService(HostProcess.HomeDirectory, home),
      Effect.provideService(HostProcess.Platform, platform),
      Effect.flip,
      Effect.map((error) => error._tag),
      Effect.orElseSucceed(() => "allowed"),
    );

  it.effect("refuses the live install's ports whatever the home", () =>
    Effect.gen(function* () {
      const { home, path } = yield* makeHome;
      const safeHome = path.join(home, ".nabla-engine");
      expect(yield* check(home, { baseDir: safeHome, port: 3773 })).toBe(
        "LiveInstallPortRefusedError",
      );
      expect(yield* check(home, { baseDir: safeHome, port: 13773 })).toBe(
        "LiveInstallPortRefusedError",
      );
      expect(yield* check(home, { baseDir: safeHome, port: 43773 })).toBe("allowed");
      expect(yield* check(home, { baseDir: safeHome })).toBe("allowed");
    }).pipe(Effect.scoped),
  );

  it.effect("refuses the live home and anything inside it, but not its look-alikes", () =>
    Effect.gen(function* () {
      const { home, liveHome, path } = yield* makeHome;
      for (const baseDir of [
        liveHome,
        `${liveHome}${path.sep}`,
        path.join(liveHome, "userdata"),
        path.join(liveHome, "worktrees", "not-created-yet"),
        path.join(home, "elsewhere", "..", ".t3"),
      ]) {
        expect(yield* check(home, { baseDir, port: 43773 }), baseDir).toBe(
          "LiveInstallHomeRefusedError",
        );
      }
      for (const baseDir of [
        path.join(home, ".t3x"),
        path.join(home, ".t3-dev"),
        path.join(home, ".nabla-engine"),
        path.join(home, "projects", ".t3"),
      ]) {
        expect(yield* check(home, { baseDir, port: 43773 }), baseDir).toBe("allowed");
      }
    }).pipe(Effect.scoped),
  );

  it.effect("compares case-insensitively where the file system does", () =>
    Effect.gen(function* () {
      const { home, liveHome } = yield* makeHome;
      const shouted = liveHome.toUpperCase();
      expect(yield* check(home, { baseDir: shouted }, "win32")).toBe("LiveInstallHomeRefusedError");
      expect(yield* check(home, { baseDir: shouted }, "darwin")).toBe(
        "LiveInstallHomeRefusedError",
      );
    }).pipe(Effect.scoped),
  );

  it.effect("follows a link into the live home, also to a folder that does not exist yet", () =>
    Effect.gen(function* () {
      const { home, liveHome, path } = yield* makeHome;
      const link = path.join(home, "innocent-looking");
      NodeFS.symlinkSync(liveHome, link, "junction");
      expect(yield* check(home, { baseDir: link })).toBe("LiveInstallHomeRefusedError");
      expect(yield* check(home, { baseDir: path.join(link, "new", "home") })).toBe(
        "LiveInstallHomeRefusedError",
      );
    }).pipe(Effect.scoped),
  );

  it.effect("never resolves paths inside a home it refuses lexically", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const { home, liveHome, path } = yield* makeHome;
      const resolved: Array<string> = [];
      const outcome = yield* check(home, { baseDir: path.join(liveHome, "userdata") }).pipe(
        Effect.provideService(FileSystem.FileSystem, {
          ...fs,
          realPath: (target) => {
            resolved.push(target);
            return fs.realPath(target);
          },
        }),
      );
      expect(outcome).toBe("LiveInstallHomeRefusedError");
      assert.notInclude(
        resolved.map((target) => path.resolve(target).startsWith(liveHome)),
        true,
      );
    }).pipe(Effect.scoped),
  );
});
