// @effect-diagnostics nodeBuiltinImport:off - NodePath inspects spawned git binary names in test spies.
import * as NodePath from "node:path";

import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { it, describe } from "@effect/vitest";
import * as Context from "effect/Context";
import * as Deferred from "effect/Deferred";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Stream from "effect/Stream";
import * as TestClock from "effect/testing/TestClock";
import { ChildProcessSpawner } from "effect/process";
import { expect } from "vite-plus/test";
import {
  GitCommandError,
  SourceControlProviderKind,
  type ChangeRequest,
} from "@nabla-engine/contracts";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import type { SourceControlProvider } from "@nabla-engine/source-control-core/server/SourceControlProvider";

import * as BackgroundPolicy from "../background/BackgroundPolicy.ts";
import * as ServerConfig from "../config.ts";
import * as GitManager from "../git/GitManager.ts";
import * as GitWorkflowService from "../git/GitWorkflowService.ts";
import * as ProjectionStore from "../orchestration-v2/ProjectionStore.ts";
import * as ProjectStore from "../orchestration-v2/ProjectStore.ts";
import * as SqlitePersistence from "../persistence/Sqlite.ts";
import * as ProjectSetupScriptRunner from "../project/ProjectSetupScriptRunner.ts";
import * as ProviderRegistry from "../provider/ProviderRegistry.ts";
import * as ServerSettings from "../serverSettings.ts";
import * as SourceControlProviderRegistry from "../sourceControl/SourceControlProviderRegistry.ts";
import * as TextGeneration from "../textGeneration/TextGeneration.ts";
import * as GitVcsDriver from "../vcs/GitVcsDriver.ts";
import * as VcsAutomaticFetchInterval from "../vcs/VcsAutomaticFetchInterval.ts";
import * as VcsDriverRegistry from "../vcs/VcsDriverRegistry.ts";
import * as VcsProcess from "../vcs/VcsProcess.ts";
import * as VcsProjectConfig from "../vcs/VcsProjectConfig.ts";
import * as VcsStatusBroadcaster from "../vcs/VcsStatusBroadcaster.ts";
import {
  invalidateGitConfigSnapshot,
  readGitConfigFirstValue,
  readGitConfigLastValue,
  withGitConfigSnapshot,
} from "./gitConfigSnapshot.ts";

const isActionTargetConfigCommand = (argsLine: string) =>
  argsLine.startsWith("config --null --get-regexp ") && argsLine.includes("filter\\..+\\.");

const isGitConfigCommand = (argsLine: string) => argsLine.startsWith("config ");

const makeIsolatedGitEnv = (tempDir: string) =>
  Effect.map(HostProcess.Environment, (env) => ({
    ...env,
    GIT_CONFIG_GLOBAL: NodePath.join(tempDir, "empty.gitconfig"),
    GIT_CONFIG_NOSYSTEM: "1",
  }));

const runGit = (
  driver: GitVcsDriver.GitVcsDriver["Service"],
  cwd: string,
  args: ReadonlyArray<string>,
) =>
  driver.execute({
    operation: "gitConfigSnapshot.test.runGit",
    cwd,
    args,
  });

const makeRealBroadcasterStack = (input: {
  readonly env: NodeJS.ProcessEnv;
  readonly gitCommands: Array<string>;
  readonly defaultBranch?: () => string;
  readonly pullRequests?: () => ReadonlyArray<ChangeRequest>;
  readonly onGitStdout?: (args: ReadonlyArray<string>, stdout: string) => void;
}) =>
  Effect.gen(function* () {
    const cwd = yield* HostProcess.WorkingDirectory;
    const layerServerConfig = ServerConfig.layerTest(cwd, {
      prefix: "nabla-engine-git-config-snapshot-test-",
    });
    const basePlatform = Layer.mergeAll(NodeServices.layer, NodeCrypto.layer);
    const layerSpawner = Layer.effect(
      ChildProcessSpawner.ChildProcessSpawner,
      Effect.gen(function* () {
        const spawner = yield* ChildProcessSpawner.ChildProcessSpawner;
        return ChildProcessSpawner.make((command) => {
          const args =
            command._tag === "StandardCommand" &&
            NodePath.parse(command.command).name.toLowerCase() === "git"
              ? command.args.map(String)
              : null;
          if (args !== null) input.gitCommands.push(args.join(" "));
          if (args === null || input.onGitStdout === undefined) {
            return spawner.spawn(command);
          }
          const onGitStdout = input.onGitStdout;
          return spawner.spawn(command).pipe(
            Effect.map((handle) => {
              const chunks: Array<Uint8Array> = [];
              return ChildProcessSpawner.makeHandle({
                ...handle,
                stdout: handle.stdout.pipe(
                  Stream.tap((chunk) =>
                    Effect.sync(() => {
                      chunks.push(chunk);
                    }),
                  ),
                  Stream.ensuring(
                    Effect.sync(() => {
                      onGitStdout(args, Buffer.concat(chunks).toString("utf8"));
                    }),
                  ),
                ),
              });
            }),
          );
        });
      }),
    ).pipe(Layer.provide(basePlatform));

    const layerGitDriver = Layer.fresh(GitVcsDriver.layer).pipe(
      Layer.provide(layerSpawner),
      Layer.provideMerge(VcsProcess.layer),
      Layer.provideMerge(basePlatform),
      Layer.provideMerge(layerServerConfig),
    );

    const providerKind = SourceControlProviderKind.make("github");
    const fakeProvider: SourceControlProvider["Service"] = {
      kind: providerKind,
      listChangeRequests: () => Effect.sync(() => input.pullRequests?.() ?? []),
      getChangeRequest: () =>
        Effect.die(new Error("getChangeRequest unused in gitConfigSnapshot.test")),
      createChangeRequest: () =>
        Effect.die(new Error("createChangeRequest unused in gitConfigSnapshot.test")),
      getDefaultBranch: () => Effect.sync(() => input.defaultBranch?.() ?? "main"),
      getRepositoryCloneUrls: () =>
        Effect.die(new Error("getRepositoryCloneUrls unused in gitConfigSnapshot.test")),
      createRepository: () =>
        Effect.die(new Error("createRepository unused in gitConfigSnapshot.test")),
      checkoutChangeRequest: () =>
        Effect.die(new Error("checkoutChangeRequest unused in gitConfigSnapshot.test")),
    };

    const layerSourceControlRegistry = Layer.succeed(
      SourceControlProviderRegistry.SourceControlProviderRegistry,
      SourceControlProviderRegistry.SourceControlProviderRegistry.of({
        resolveLink: () => undefined,
        get: () => Effect.succeed(fakeProvider),
        resolveHandle: () => Effect.succeed({ provider: fakeProvider, context: null }),
        resolve: () => Effect.succeed(fakeProvider),
        discover: Effect.succeed([]),
      }),
    );

    const layerStores = Layer.merge(ProjectionStore.layer, ProjectStore.layer).pipe(
      Layer.provideMerge(SqlitePersistence.layerMemory),
    );
    const layerGitManager = Layer.effect(GitManager.GitManager, GitManager.make).pipe(
      Layer.provide(
        Layer.mergeAll(
          Layer.mock(TextGeneration.TextGeneration)({}),
          Layer.mock(ProviderRegistry.ProviderRegistry)({ getProviders: Effect.succeed([]) }),
          Layer.succeed(ProjectSetupScriptRunner.ProjectSetupScriptRunner, {
            runForThread: () => Effect.succeed({ status: "no-script" as const }),
          }),
          ServerSettings.ServerSettingsService.layerTest(),
          layerSourceControlRegistry,
          layerStores,
        ),
      ),
      Layer.provideMerge(layerGitDriver),
    );
    const layerWorkflow = GitWorkflowService.layer.pipe(
      Layer.provideMerge(layerGitManager),
      Layer.provide(
        VcsDriverRegistry.layer.pipe(
          Layer.provide(VcsProjectConfig.layer),
          Layer.provide(VcsProcess.layer),
        ),
      ),
      Layer.provideMerge(basePlatform),
    );
    const layerBroadcaster = VcsStatusBroadcaster.layer.pipe(
      Layer.provideMerge(layerWorkflow),
      Layer.provide(
        Layer.succeed(
          VcsAutomaticFetchInterval.VcsAutomaticFetchInterval,
          Effect.succeed(Duration.seconds(30)),
        ),
      ),
      Layer.provide(
        Layer.mock(BackgroundPolicy.BackgroundPolicy)({
          shouldRunScopeWork: () => Effect.succeed(true),
        }),
      ),
    );

    const context = yield* Layer.build(layerBroadcaster).pipe(
      Effect.provideService(HostProcess.Environment, input.env),
    );
    return {
      broadcaster: Context.get(context, VcsStatusBroadcaster.VcsStatusBroadcaster),
      manager: Context.get(context, GitManager.GitManager),
      driver: Context.get(context, GitVcsDriver.GitVcsDriver),
    };
  });

const initTempRepoWithRemote = (
  driver: GitVcsDriver.GitVcsDriver["Service"],
  fs: FileSystem.FileSystem,
  repoDir: string,
  remoteDir: string,
) =>
  Effect.gen(function* () {
    yield* runGit(driver, repoDir, ["init", "--initial-branch=main", "--template="]);
    yield* runGit(driver, repoDir, ["config", "user.email", "test@example.com"]);
    yield* runGit(driver, repoDir, ["config", "user.name", "Test User"]);
    yield* fs.writeFileString(NodePath.join(repoDir, "README.md"), "hello\n");
    yield* runGit(driver, repoDir, ["add", "README.md"]);
    yield* runGit(driver, repoDir, ["commit", "-m", "Initial commit"]);

    yield* runGit(driver, remoteDir, ["init", "--bare", "--template="]);
    yield* runGit(driver, repoDir, ["remote", "add", "origin", remoteDir]);
    yield* runGit(driver, repoDir, ["push", "-u", "origin", "main"]);
    yield* runGit(driver, repoDir, ["remote", "set-head", "origin", "main"]);

    yield* runGit(driver, repoDir, ["checkout", "-b", "feature/status-budget"]);
    yield* fs.writeFileString(NodePath.join(repoDir, "feature.txt"), "change\n");
    yield* runGit(driver, repoDir, ["add", "feature.txt"]);
    yield* runGit(driver, repoDir, ["commit", "-m", "Feature commit"]);
    yield* runGit(driver, repoDir, ["push", "-u", "origin", "feature/status-budget"]);
  });

describe("gitConfigSnapshot", () => {
  it.effect(
    "spawns one git config read for remote status and one for local status during a full refresh",
    () =>
      Effect.gen(function* () {
        const fs = yield* FileSystem.FileSystem;
        const tempRoot = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-git-cfg-budget-" });
        const repoDir = NodePath.join(tempRoot, "repo");
        const remoteDir = NodePath.join(tempRoot, "remote.git");
        yield* fs.makeDirectory(repoDir);
        yield* fs.makeDirectory(remoteDir);
        yield* fs.writeFileString(NodePath.join(tempRoot, "empty.gitconfig"), "");
        const env = yield* makeIsolatedGitEnv(tempRoot);

        let defaultBranchPoll = 0;
        const gitCommands: Array<string> = [];
        const { broadcaster, driver } = yield* makeRealBroadcasterStack({
          env,
          gitCommands,
          defaultBranch: () =>
            ++defaultBranchPoll === 1 ? "main" : `main-poll-${defaultBranchPoll}`,
        });
        yield* initTempRepoWithRemote(driver, fs, repoDir, remoteDir).pipe(
          Effect.provideService(HostProcess.Environment, env),
        );

        // Warm the broadcaster via streamStatus so static caches match a steady-state 30s poll.
        const initialPollDone = yield* Deferred.make<void>();
        const steadyPollDone = yield* Deferred.make<void>();
        let remoteUpdates = 0;
        const pollerFiber = yield* broadcaster.streamStatus({ cwd: repoDir }).pipe(
          Stream.runForEach((event) => {
            if (event._tag !== "remoteUpdated" || event.remote === null) return Effect.void;
            remoteUpdates += 1;
            if (remoteUpdates === 1) return Deferred.succeed(initialPollDone, undefined);
            if (remoteUpdates === 2) return Deferred.succeed(steadyPollDone, undefined);
            return Effect.void;
          }),
          Effect.provideService(HostProcess.Environment, env),
          Effect.forkScoped,
        );
        yield* Deferred.await(initialPollDone);
        yield* TestClock.adjust(Duration.zero);

        // Measure one steady-state 30s refreshRemoteStatus cycle (remote read + local read).
        gitCommands.length = 0;
        yield* TestClock.adjust("30 seconds");
        yield* Deferred.await(steadyPollDone);

        const pollConfigs = gitCommands.filter(
          (cmd) => isGitConfigCommand(cmd) && !isActionTargetConfigCommand(cmd),
        );
        const pollActionTargetConfigs = gitCommands.filter(isActionTargetConfigCommand);
        expect(pollConfigs).toHaveLength(2);
        expect(pollActionTargetConfigs).toHaveLength(1);
        expect(gitCommands.length).toBeLessThan(27);

        yield* Fiber.interrupt(pollerFiber);

        // Standalone local read spawns one git config command (excluding gitActionTarget).
        gitCommands.length = 0;
        yield* broadcaster
          .refreshStatus(repoDir, { localOnly: true })
          .pipe(Effect.provideService(HostProcess.Environment, env));
        const localConfigs = gitCommands.filter(
          (cmd) => isGitConfigCommand(cmd) && !isActionTargetConfigCommand(cmd),
        );
        expect(localConfigs).toHaveLength(1);

        // Standalone remote read spawns one git config command.
        yield* TestClock.adjust("31 seconds");
        gitCommands.length = 0;
        yield* broadcaster
          .refreshPullRequestStatus(repoDir)
          .pipe(Effect.provideService(HostProcess.Environment, env));
        const remoteConfigs = gitCommands.filter(
          (cmd) => isGitConfigCommand(cmd) && !isActionTargetConfigCommand(cmd),
        );
        expect(remoteConfigs).toHaveLength(1);
      }).pipe(Effect.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer))),
  );

  it.effect(
    "matches individual git config reads for case-sensitive branches, multi-value URLs, valueless, empty, and missing keys",
    () =>
      Effect.gen(function* () {
        const fs = yield* FileSystem.FileSystem;
        const tempRoot = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-git-cfg-parity-" });
        const repoDir = NodePath.join(tempRoot, "repo");
        yield* fs.makeDirectory(repoDir);
        yield* fs.writeFileString(NodePath.join(tempRoot, "empty.gitconfig"), "");
        const env = yield* makeIsolatedGitEnv(tempRoot);

        const gitCommands: Array<string> = [];
        const { driver } = yield* makeRealBroadcasterStack({ env, gitCommands });
        yield* runGit(driver, repoDir, ["init", "--initial-branch=main", "--template="]).pipe(
          Effect.provideService(HostProcess.Environment, env),
        );

        const configPath = NodePath.join(repoDir, ".git", "config");
        const existingConfig = yield* fs.readFileString(configPath);
        yield* fs.writeFileString(
          configPath,
          `${existingConfig}
[STATUS]
\tShowUntrackedFiles
[BRANCH]
\tAutoSetupMerge = always
[REMOTE]
\tPushDefault =   fork-default  
[branch "Feature.V1"]
\tremote = origin
\tmerge = refs/heads/Feature.V1
\tpushRemote = fork-upper
\tnabla-engine-merge-base-ref = refs/remotes/origin/main
\tnabla-engine-merge-base = main
\tgh-merge-base =
[branch "feature.v1"]
\tremote = upstream
\tmerge = refs/heads/feature.v1
\tpushRemote = first-val
\tpushRemote =
\tnabla-engine-merge-base = develop
[remote "origin"]
\turl = "  https://example.com/first.git  "
\turl = https://example.com/second.git
[remote "empty-first"]
\turl =
\turl = https://example.com/later.git
[remote "valueless"]
\turl
[remote "My.Fork"]
\turl = https://example.com/my-fork.git
`,
        );

        const readRemoteUrlDirect = (remoteName: string) =>
          driver
            .execute({
              operation: "gitConfigSnapshot.test.readRemoteUrl",
              cwd: repoDir,
              args: ["config", "--get-all", `remote.${remoteName}.url`],
              allowNonZeroExit: true,
            })
            .pipe(Effect.map((result) => result.stdout.split("\n", 1)[0]?.trim() || null));

        const readRemoteUrlSnap = (remoteName: string) =>
          readGitConfigFirstValue(
            repoDir,
            `remote.${remoteName}.url`,
            driver.execute,
            readRemoteUrlDirect(remoteName),
          );

        const lastKeys = [
          "status.showUntrackedFiles",
          "STATUS.ShowUntrackedFiles",
          "branch.autoSetupMerge",
          "remote.pushDefault",
          "branch.Feature.V1.remote",
          "branch.feature.v1.remote",
          "branch.Feature.V1.merge",
          "branch.feature.v1.merge",
          "branch.Feature.V1.pushRemote",
          "BRANCH.Feature.V1.PUSHREMOTE",
          "branch.feature.v1.pushRemote",
          "branch.Feature.V1.nabla-engine-merge-base-ref",
          "branch.Feature.V1.nabla-engine-merge-base",
          "branch.feature.v1.nabla-engine-merge-base",
          "branch.Feature.V1.gh-merge-base",
          "branch.missing.remote",
          "remote.origin.url",
          "remote.My.Fork.url",
          "remote.my.fork.url",
          "remote.valueless.url",
          "remote.missing.url",
        ] as const;

        const remoteNames = ["origin", "empty-first", "valueless", "My.Fork", "my.fork", "missing"];

        const readAll = (useFirstHelper: boolean) =>
          Effect.gen(function* () {
            const lastEntries: Array<readonly [string, string | null]> = [];
            for (const key of lastKeys) {
              lastEntries.push([key, yield* driver.readConfigValue(repoDir, key)]);
            }
            const firstEntries: Array<readonly [string, string | null]> = [];
            for (const remoteName of remoteNames) {
              firstEntries.push([
                remoteName,
                yield* useFirstHelper
                  ? readRemoteUrlSnap(remoteName)
                  : readRemoteUrlDirect(remoteName),
              ]);
            }
            return {
              last: Object.fromEntries(lastEntries),
              first: Object.fromEntries(firstEntries),
            };
          });

        const direct = yield* readAll(false).pipe(
          Effect.provideService(HostProcess.Environment, env),
        );

        gitCommands.length = 0;
        const snapped = yield* withGitConfigSnapshot(readAll(true)).pipe(
          Effect.provideService(HostProcess.Environment, env),
        );

        expect(snapped).toEqual(direct);
        expect(snapped.last["branch.Feature.V1.remote"]).toBe("origin");
        expect(snapped.last["branch.feature.v1.remote"]).toBe("upstream");
        expect(snapped.last["branch.Feature.V1.pushRemote"]).toBe("fork-upper");
        expect(snapped.last["branch.feature.v1.pushRemote"]).toBeNull();
        expect(snapped.last["status.showUntrackedFiles"]).toBeNull();
        expect(snapped.last["branch.Feature.V1.gh-merge-base"]).toBeNull();
        expect(snapped.last["branch.missing.remote"]).toBeNull();
        expect(snapped.first["origin"]).toBe("https://example.com/first.git");
        expect(snapped.last["remote.origin.url"]).toBe("https://example.com/second.git");
        expect(snapped.first["empty-first"]).toBeNull();
        expect(snapped.first["valueless"]).toBeNull();
        expect(snapped.first["My.Fork"]).toBe("https://example.com/my-fork.git");
        expect(snapped.first["my.fork"]).toBeNull();
        expect(gitCommands.filter(isGitConfigCommand)).toHaveLength(1);
      }).pipe(Effect.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer))),
  );

  it.effect(
    "discards the snapshot after a read ends and stops using it after an in-snapshot shared config write",
    () =>
      Effect.gen(function* () {
        const fs = yield* FileSystem.FileSystem;
        const tempRoot = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-git-cfg-fresh-" });
        const repoDir = NodePath.join(tempRoot, "repo");
        yield* fs.makeDirectory(repoDir);
        yield* fs.writeFileString(NodePath.join(tempRoot, "empty.gitconfig"), "");
        const env = yield* makeIsolatedGitEnv(tempRoot);

        const gitCommands: Array<string> = [];
        const { driver } = yield* makeRealBroadcasterStack({ env, gitCommands });
        yield* runGit(driver, repoDir, ["init", "--initial-branch=main", "--template="]).pipe(
          Effect.provideService(HostProcess.Environment, env),
        );
        yield* runGit(driver, repoDir, ["config", "branch.main.remote", "origin"]).pipe(
          Effect.provideService(HostProcess.Environment, env),
        );

        const readOnce = withGitConfigSnapshot(
          Effect.gen(function* () {
            const first = yield* driver.readConfigValue(repoDir, "branch.main.remote");
            const second = yield* driver.readConfigValue(repoDir, "branch.main.remote");
            return { first, second };
          }),
        );

        expect(yield* readOnce.pipe(Effect.provideService(HostProcess.Environment, env))).toEqual({
          first: "origin",
          second: "origin",
        });

        // External git config change between snapshots is seen on the next read.
        yield* runGit(driver, repoDir, ["config", "branch.main.remote", "upstream"]).pipe(
          Effect.provideService(HostProcess.Environment, env),
        );
        expect(yield* readOnce.pipe(Effect.provideService(HostProcess.Environment, env))).toEqual({
          first: "upstream",
          second: "upstream",
        });

        // A shared config write inside the snapshot invalidates it for subsequent reads.
        gitCommands.length = 0;
        const afterWrite = yield* withGitConfigSnapshot(
          Effect.gen(function* () {
            const before = yield* driver.readConfigValue(repoDir, "branch.main.remote");
            yield* driver.writeConfigValue({
              cwd: repoDir,
              key: "branch.main.remote",
              value: "fork",
            });
            const after = yield* driver.readConfigValue(repoDir, "branch.main.remote");
            const afterSecond = yield* driver.readConfigValue(repoDir, "branch.main.remote");
            return { before, after, afterSecond };
          }),
        ).pipe(Effect.provideService(HostProcess.Environment, env));

        expect(afterWrite).toEqual({ before: "upstream", after: "fork", afterSecond: "fork" });
        expect(gitCommands.filter((cmd) => cmd === "config --get branch.main.remote")).toHaveLength(
          2,
        );

        // External git config mutation between VcsStatusBroadcaster refreshes is visible immediately.
        const { broadcaster } = yield* makeRealBroadcasterStack({ env, gitCommands });
        yield* runGit(driver, repoDir, ["config", "user.email", "test@example.com"]).pipe(
          Effect.provideService(HostProcess.Environment, env),
        );
        yield* runGit(driver, repoDir, ["config", "user.name", "Test User"]).pipe(
          Effect.provideService(HostProcess.Environment, env),
        );
        yield* fs.writeFileString(NodePath.join(repoDir, "README.md"), "hello\n");
        yield* runGit(driver, repoDir, ["add", "README.md"]).pipe(
          Effect.provideService(HostProcess.Environment, env),
        );
        yield* runGit(driver, repoDir, ["commit", "-m", "Initial"]).pipe(
          Effect.provideService(HostProcess.Environment, env),
        );
        yield* runGit(driver, repoDir, [
          "remote",
          "add",
          "origin",
          "https://example.invalid/org/repo.git",
        ]).pipe(Effect.provideService(HostProcess.Environment, env));

        const firstStatus = yield* broadcaster
          .refreshStatus(repoDir, { localOnly: true })
          .pipe(Effect.provideService(HostProcess.Environment, env));
        expect(firstStatus.sourceControlProvider?.kind).toBe("unknown");

        yield* runGit(driver, repoDir, [
          "config",
          "remote.origin.url",
          "https://github.com/example-org/example-repo.git",
        ]).pipe(Effect.provideService(HostProcess.Environment, env));
        const secondStatus = yield* broadcaster
          .refreshStatus(repoDir, { localOnly: true })
          .pipe(Effect.provideService(HostProcess.Environment, env));
        expect(secondStatus.sourceControlProvider?.kind).toBe("github");
      }).pipe(Effect.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer))),
  );

  it.effect("never reads keys outside the allowlist such as http.*.extraheader", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const tempRoot = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-git-cfg-secret-" });
      const repoDir = NodePath.join(tempRoot, "repo");
      yield* fs.makeDirectory(repoDir);
      yield* fs.writeFileString(NodePath.join(tempRoot, "empty.gitconfig"), "");
      const env = yield* makeIsolatedGitEnv(tempRoot);

      const extraHeaderKey = "http.https://example.com/.extraheader";
      const probeHeaderValue = ["X-Test-Header", "probe-value-9f2a"].join(": ");
      const gitCommands: Array<string> = [];
      const snapshotStdouts: Array<string> = [];
      const { driver } = yield* makeRealBroadcasterStack({
        env,
        gitCommands,
        onGitStdout: (args, stdout) => {
          if (args[0] === "config" && args.includes("--get-regexp")) {
            snapshotStdouts.push(stdout);
          }
        },
      });
      yield* runGit(driver, repoDir, ["init", "--initial-branch=main", "--template="]).pipe(
        Effect.provideService(HostProcess.Environment, env),
      );
      yield* runGit(driver, repoDir, ["config", "branch.main.remote", "origin"]).pipe(
        Effect.provideService(HostProcess.Environment, env),
      );
      yield* runGit(driver, repoDir, ["config", extraHeaderKey, probeHeaderValue]).pipe(
        Effect.provideService(HostProcess.Environment, env),
      );

      gitCommands.length = 0;
      const result = yield* withGitConfigSnapshot(
        Effect.gen(function* () {
          const remote = yield* driver.readConfigValue(repoDir, "branch.main.remote");
          const header = yield* driver.readConfigValue(repoDir, extraHeaderKey);
          return { remote, header };
        }),
      ).pipe(Effect.provideService(HostProcess.Environment, env));

      expect(result).toEqual({ remote: "origin", header: probeHeaderValue });
      expect(snapshotStdouts).toHaveLength(1);
      expect(snapshotStdouts[0]).not.toContain("extraheader");
      expect(snapshotStdouts[0]).not.toContain(probeHeaderValue);
      expect(gitCommands).toContain(`config --get ${extraHeaderKey}`);
    }).pipe(Effect.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer))),
  );

  it.effect(
    "falls back to individual reads when the batch command fails, exits non-0/1, or returns truncated output",
    () =>
      Effect.gen(function* () {
        const cases: ReadonlyArray<{
          readonly name: string;
          readonly batch: Effect.Effect<GitVcsDriver.ExecuteGitResult, GitCommandError>;
        }> = [
          {
            name: "exit code 2",
            batch: Effect.succeed({
              exitCode: ChildProcessSpawner.ExitCode(2),
              stdout: "",
              stderr: "bad regexp",
              stdoutTruncated: false,
              stderrTruncated: false,
            }),
          },
          {
            name: "exit code 128",
            batch: Effect.succeed({
              exitCode: ChildProcessSpawner.ExitCode(128),
              stdout: "",
              stderr: "fatal: bad config line",
              stdoutTruncated: false,
              stderrTruncated: false,
            }),
          },
          {
            name: "stdoutTruncated",
            batch: Effect.succeed({
              exitCode: ChildProcessSpawner.ExitCode(0),
              stdout: "branch.main.remote\norigin\0",
              stderr: "",
              stdoutTruncated: true,
              stderrTruncated: false,
            }),
          },
          {
            name: "missing trailing NUL",
            batch: Effect.succeed({
              exitCode: ChildProcessSpawner.ExitCode(0),
              stdout: "branch.main.remote\norigin",
              stderr: "",
              stdoutTruncated: false,
              stderrTruncated: false,
            }),
          },
          {
            name: "GitCommandError",
            batch: Effect.fail(
              new GitCommandError({
                operation: "GitConfigSnapshot.load",
                command: "git",
                cwd: "/repo",
                detail: "Git output exceeded limit.",
              }),
            ),
          },
        ];

        for (const testCase of cases) {
          let batchCalls = 0;
          let fallbackCalls = 0;
          const execute: GitVcsDriver.GitVcsDriver["Service"]["execute"] = () => {
            batchCalls += 1;
            return testCase.batch;
          };
          const fallback = (value: string) =>
            Effect.sync(() => {
              fallbackCalls += 1;
              return value;
            });

          const [lastVal, firstVal] = yield* withGitConfigSnapshot(
            Effect.gen(function* () {
              const last = yield* readGitConfigLastValue(
                "/repo",
                "branch.main.remote",
                execute,
                fallback("origin"),
              );
              const first = yield* readGitConfigFirstValue(
                "/repo",
                "remote.origin.url",
                execute,
                fallback("https://example.com/repo.git"),
              );
              return [last, first] as const;
            }),
          );

          expect(lastVal, testCase.name).toBe("origin");
          expect(firstVal, testCase.name).toBe("https://example.com/repo.git");
          expect(batchCalls, testCase.name).toBe(1);
          expect(fallbackCalls, testCase.name).toBe(2);
        }

        // Exit code 1 with empty stdout means zero matching keys, not a failure.
        let emptyBatchCalls = 0;
        let emptyFallbackCalls = 0;
        const emptyExecute: GitVcsDriver.GitVcsDriver["Service"]["execute"] = () => {
          emptyBatchCalls += 1;
          return Effect.succeed({
            exitCode: ChildProcessSpawner.ExitCode(1),
            stdout: "",
            stderr: "",
            stdoutTruncated: false,
            stderrTruncated: false,
          });
        };
        const emptyResult = yield* withGitConfigSnapshot(
          readGitConfigLastValue(
            "/repo",
            "branch.main.remote",
            emptyExecute,
            Effect.sync(() => {
              emptyFallbackCalls += 1;
              return "should-not-run";
            }),
          ),
        );
        expect(emptyResult).toBeNull();
        expect(emptyBatchCalls).toBe(1);
        expect(emptyFallbackCalls).toBe(0);
      }),
  );

  it.effect("runs only one batch command when concurrent first reads race", () =>
    Effect.gen(function* () {
      const started = yield* Deferred.make<void>();
      const release = yield* Deferred.make<void>();
      let batchCalls = 0;
      const execute: GitVcsDriver.GitVcsDriver["Service"]["execute"] = () =>
        Effect.gen(function* () {
          batchCalls += 1;
          yield* Deferred.succeed(started, undefined);
          yield* Deferred.await(release);
          return {
            exitCode: ChildProcessSpawner.ExitCode(0),
            stdout:
              "branch.main.remote\norigin\0remote.origin.url\nhttps://example.com/a.git\0status.showuntrackedfiles\nnormal\0",
            stderr: "",
            stdoutTruncated: false,
            stderrTruncated: false,
          };
        });
      const unexpectedFallback = Effect.die(new Error("fallback should not run"));

      const fiber = yield* withGitConfigSnapshot(
        Effect.all(
          [
            readGitConfigLastValue("/repo", "branch.main.remote", execute, unexpectedFallback),
            readGitConfigFirstValue("/repo", "remote.origin.url", execute, unexpectedFallback),
            readGitConfigLastValue(
              "/repo",
              "status.showUntrackedFiles",
              execute,
              unexpectedFallback,
            ),
            readGitConfigLastValue("/repo", "remote.pushDefault", execute, unexpectedFallback),
          ],
          { concurrency: "unbounded" },
        ),
      ).pipe(Effect.forkChild);

      yield* Deferred.await(started);
      yield* Deferred.succeed(release, undefined);
      const values = yield* Fiber.join(fiber);
      expect(values).toEqual(["origin", "https://example.com/a.git", "normal", null]);
      expect(batchCalls).toBe(1);
    }),
  );

  it.effect("discards an in-flight batch load if invalidateGitConfigSnapshot runs mid-load", () =>
    Effect.gen(function* () {
      const started = yield* Deferred.make<void>();
      const release = yield* Deferred.make<void>();
      const execute: GitVcsDriver.GitVcsDriver["Service"]["execute"] = () =>
        Effect.gen(function* () {
          yield* Deferred.succeed(started, undefined);
          yield* Deferred.await(release);
          return {
            exitCode: ChildProcessSpawner.ExitCode(0),
            stdout: "branch.main.remote\nstale\0",
            stderr: "",
            stdoutTruncated: false,
            stderrTruncated: false,
          };
        });

      const result = yield* withGitConfigSnapshot(
        Effect.gen(function* () {
          const readFiber = yield* readGitConfigLastValue(
            "/repo",
            "branch.main.remote",
            execute,
            Effect.succeed("fresh"),
          ).pipe(Effect.forkChild);
          yield* Deferred.await(started);
          yield* invalidateGitConfigSnapshot;
          yield* Deferred.succeed(release, undefined);
          const first = yield* Fiber.join(readFiber);
          const second = yield* readGitConfigLastValue(
            "/repo",
            "branch.main.remote",
            execute,
            Effect.succeed("fresh-2"),
          );
          return { first, second };
        }),
      );

      expect(result).toEqual({ first: "fresh", second: "fresh-2" });
    }),
  );
});
