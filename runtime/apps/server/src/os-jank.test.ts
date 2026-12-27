import * as NodeServices from "@effect/platform-node/NodeServices";
import { it as effectIt } from "@effect/vitest";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import { CommandAvailability, WindowsShellEnvironment } from "@nabla-engine/shared/shell";
import * as Effect from "effect/Effect";
// @effect-diagnostics-next-line nodeBuiltinImport:off -- Observe the existing synchronous shell probe without launching the user's login shell.
import * as NodeChildProcess from "node:child_process";
import * as NodeOS from "node:os";
import { assert, it, vi } from "vite-plus/test";

import { fixPath, hydratePosixHome } from "./os-jank.ts";

vi.mock("node:child_process", { spy: true });

it("hydrates HOME independently of a blank process HOME", () => {
  const originalHome = process.env.HOME;
  const env: NodeJS.ProcessEnv = { HOME: " " };

  try {
    process.env.HOME = " ";
    hydratePosixHome(env);
  } finally {
    if (originalHome === undefined) {
      delete process.env.HOME;
    } else {
      process.env.HOME = originalHome;
    }
  }

  assert.equal(env.HOME, NodeOS.userInfo().homedir);
});

it("preserves an explicitly configured HOME", () => {
  const env: NodeJS.ProcessEnv = { HOME: "/custom/home" };

  hydratePosixHome(env, () => {
    throw new Error("HOME lookup should not run");
  });

  assert.equal(env.HOME, "/custom/home");
});

effectIt.effect("hydrates PATH when the desktop handoff is absent", () =>
  Effect.acquireUseRelease(
    Effect.sync(() =>
      vi
        .spyOn(NodeChildProcess, "execFileSync")
        .mockReturnValue(
          "__NABLAENGINE_ENV_PATH_START__\n/opt/tools/bin\n__NABLAENGINE_ENV_PATH_END__\n",
        ),
    ),
    (probe) =>
      Effect.gen(function* () {
        const env: NodeJS.ProcessEnv = { SHELL: "/bin/bash", PATH: "/usr/bin" };

        yield* fixPath().pipe(
          Effect.provideService(HostProcess.Platform, "linux"),
          Effect.provideService(HostProcess.Environment, env),
          Effect.provide(NodeServices.layer),
        );

        assert.equal(probe.mock.calls.length, 1);
        assert.equal(env.PATH, "/opt/tools/bin:/usr/bin");
      }),
    (probe) => Effect.sync(() => probe.mockRestore()),
  ),
);

const timedOut = (file: string) =>
  Object.assign(new Error(`spawnSync ${file} ETIMEDOUT`), { code: "ETIMEDOUT" });

effectIt.effect("waits longer for a login shell that times out at startup", () =>
  Effect.acquireUseRelease(
    Effect.sync(() =>
      vi.spyOn(NodeChildProcess, "execFileSync").mockImplementation((file, _args, options) => {
        // This profile takes 8 seconds while the machine is under load.
        if ((options?.timeout ?? 0) < 8_000) throw timedOut(String(file));
        return "__NABLAENGINE_ENV_PATH_START__\n/opt/tools/bin\n__NABLAENGINE_ENV_PATH_END__\n";
      }),
    ),
    () =>
      Effect.gen(function* () {
        const env: NodeJS.ProcessEnv = { SHELL: "/bin/zsh", PATH: "/usr/bin" };

        yield* fixPath().pipe(
          Effect.provideService(HostProcess.Platform, "linux"),
          Effect.provideService(HostProcess.Environment, env),
          Effect.provide(NodeServices.layer),
        );

        assert.equal(env.PATH, "/opt/tools/bin:/usr/bin");
      }),
    (probe) => Effect.sync(() => probe.mockRestore()),
  ),
);

effectIt.effect("waits longer for only one hung login shell", () =>
  Effect.acquireUseRelease(
    Effect.sync(() =>
      vi.spyOn(NodeChildProcess, "execFileSync").mockImplementation((file) => {
        throw timedOut(String(file));
      }),
    ),
    (probe) =>
      Effect.gen(function* () {
        const env: NodeJS.ProcessEnv = { SHELL: "/bin/zsh", PATH: "/usr/bin" };

        yield* fixPath().pipe(
          Effect.provideService(HostProcess.Platform, "linux"),
          Effect.provideService(HostProcess.Environment, env),
          Effect.provide(NodeServices.layer),
        );

        const timeouts = probe.mock.calls.map(([, , options]) => options?.timeout);
        assert.equal(timeouts.filter((timeout) => (timeout ?? 0) > 5_000).length, 1);
        assert.equal(env.PATH, "/usr/bin");
      }),
    (probe) => Effect.sync(() => probe.mockRestore()),
  ),
);

effectIt.effect("keeps mise's PATH record with the login shell PATH", () =>
  Effect.acquireUseRelease(
    Effect.sync(() =>
      vi
        .spyOn(NodeChildProcess, "execFileSync")
        .mockReturnValue(
          [
            "__NABLAENGINE_ENV_PATH_START__",
            "/home/me/.local/bin:/mise/installs/claude/latest:/mise/shims",
            "__NABLAENGINE_ENV_PATH_END__",
            "__NABLAENGINE_ENV___MISE_DIFF_START__",
            "mise-diff",
            "__NABLAENGINE_ENV___MISE_DIFF_END__",
          ].join("\n"),
        ),
    ),
    () =>
      Effect.gen(function* () {
        const env: NodeJS.ProcessEnv = { SHELL: "/bin/bash", PATH: "/usr/bin" };

        yield* fixPath().pipe(
          Effect.provideService(HostProcess.Platform, "linux"),
          Effect.provideService(HostProcess.Environment, env),
          Effect.provide(NodeServices.layer),
        );

        assert.equal(env.__MISE_DIFF, "mise-diff");
      }),
    (probe) => Effect.sync(() => probe.mockRestore()),
  ),
);

effectIt.effect("hydrates a missing JAVA_HOME from the login shell and keeps an explicit one", () =>
  Effect.acquireUseRelease(
    Effect.sync(() =>
      vi
        .spyOn(NodeChildProcess, "execFileSync")
        .mockReturnValue(
          [
            "__NABLAENGINE_ENV_PATH_START__",
            "/opt/homebrew/bin",
            "__NABLAENGINE_ENV_PATH_END__",
            "__NABLAENGINE_ENV_JAVA_HOME_START__",
            "/opt/homebrew/opt/openjdk@17",
            "__NABLAENGINE_ENV_JAVA_HOME_END__",
          ].join("\n"),
        ),
    ),
    () =>
      Effect.gen(function* () {
        const missing: NodeJS.ProcessEnv = { SHELL: "/bin/zsh", PATH: "/usr/bin" };
        const explicit: NodeJS.ProcessEnv = {
          SHELL: "/bin/zsh",
          PATH: "/usr/bin",
          JAVA_HOME: "/custom/jdk",
        };

        for (const env of [missing, explicit]) {
          yield* fixPath().pipe(
            Effect.provideService(HostProcess.Platform, "darwin"),
            Effect.provideService(HostProcess.Environment, env),
            Effect.provide(NodeServices.layer),
          );
        }

        assert.equal(missing.JAVA_HOME, "/opt/homebrew/opt/openjdk@17");
        assert.equal(explicit.JAVA_HOME, "/custom/jdk");
      }),
    (probe) => Effect.sync(() => probe.mockRestore()),
  ),
);

effectIt.effect("replaces a Path-spelled Windows PATH instead of adding a second key", () =>
  Effect.gen(function* () {
    const env: NodeJS.ProcessEnv = { Path: "C:\\Windows" };

    yield* fixPath().pipe(
      Effect.provideService(HostProcess.Platform, "win32"),
      Effect.provideService(HostProcess.Environment, env),
      Effect.provideService(WindowsShellEnvironment, () => Effect.succeed({ PATH: "C:\\Tools" })),
      Effect.provideService(CommandAvailability, () => Effect.succeed(true)),
      Effect.provide(NodeServices.layer),
    );

    assert.deepEqual(env, { PATH: "C:\\Tools;C:\\Windows" });
  }),
);

effectIt.effect(
  "merges known Windows CLI directories without spawning PowerShell when shellEnvironmentPrepared is true",
  () =>
    Effect.gen(function* () {
      const env: NodeJS.ProcessEnv = {
        Path: "C:\\Windows",
        APPDATA: "C:\\Users\\me\\AppData\\Roaming",
        LOCALAPPDATA: "C:\\Users\\me\\AppData\\Local",
        USERPROFILE: "C:\\Users\\me",
      };

      yield* fixPath({ shellEnvironmentPrepared: true }).pipe(
        Effect.provideService(HostProcess.Platform, "win32"),
        Effect.provideService(HostProcess.Environment, env),
        Effect.provideService(WindowsShellEnvironment, () =>
          Effect.die(new Error("PowerShell probe should not run when shellEnvironmentPrepared is true")),
        ),
        Effect.provideService(CommandAvailability, () => Effect.succeed(true)),
        Effect.provide(NodeServices.layer),
      );

      assert.equal(env.Path, undefined);
      assert.equal(
        env.PATH,
        [
          "C:\\Windows",
          "C:\\Users\\me\\AppData\\Roaming\\npm",
          "C:\\Users\\me\\AppData\\Local\\Programs\\nodejs",
          "C:\\Users\\me\\AppData\\Local\\Volta\\bin",
          "C:\\Users\\me\\AppData\\Local\\pnpm",
          "C:\\Users\\me\\.local\\bin",
          "C:\\Users\\me\\.bun\\bin",
          "C:\\Users\\me\\scoop\\shims",
        ].join(";"),
      );
    }),
);

effectIt.effect(
  "still runs the Windows PowerShell profile fallback when shellEnvironmentPrepared is true but node is missing",
  () =>
    Effect.gen(function* () {
      const probes: Array<boolean | undefined> = [];
      const env: NodeJS.ProcessEnv = {
        Path: "C:\\Windows",
        APPDATA: "C:\\Users\\me\\AppData\\Roaming",
      };

      yield* fixPath({ shellEnvironmentPrepared: true }).pipe(
        Effect.provideService(HostProcess.Platform, "win32"),
        Effect.provideService(HostProcess.Environment, env),
        Effect.provideService(WindowsShellEnvironment, (_names, options) => {
          probes.push(options?.loadProfile);
          return Effect.succeed({
            PATH: "C:\\Users\\me\\AppData\\Local\\fnm_multishells\\123",
            FNM_DIR: "C:\\Users\\me\\AppData\\Roaming\\fnm",
            FNM_MULTISHELL_PATH: "C:\\Users\\me\\AppData\\Local\\fnm_multishells\\123",
          });
        }),
        Effect.provideService(CommandAvailability, () => Effect.succeed(false)),
        Effect.provide(NodeServices.layer),
      );

      assert.deepEqual(probes, [true]);
      assert.equal(
        env.PATH,
        "C:\\Users\\me\\AppData\\Local\\fnm_multishells\\123;C:\\Windows;C:\\Users\\me\\AppData\\Roaming\\npm",
      );
      assert.equal(env.FNM_DIR, "C:\\Users\\me\\AppData\\Roaming\\fnm");
      assert.equal(env.FNM_MULTISHELL_PATH, "C:\\Users\\me\\AppData\\Local\\fnm_multishells\\123");
    }),
);
