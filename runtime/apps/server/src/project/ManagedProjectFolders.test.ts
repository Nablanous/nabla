import { assert, it } from "@effect/vitest";
import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import {
  CommandId,
  ProjectId,
  ThreadId,
  VcsProcessSpawnError,
  VcsProcessTimeoutError,
} from "@nabla-engine/contracts";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Logger from "effect/Logger";
import * as Option from "effect/Option";
import * as Path from "effect/Path";
import * as PlatformError from "effect/PlatformError";
import { ChildProcessSpawner } from "effect/process";
import * as Scope from "effect/Scope";
import * as Stream from "effect/Stream";

import * as ServerConfig from "../config.ts";
import * as GitManager from "../git/GitManager.ts";
import * as GitWorkflow from "../git/GitWorkflowService.ts";
import * as RuntimeLayer from "../orchestration-v2/runtimeLayer.ts";
import * as SqlitePersistence from "../persistence/Sqlite.ts";
import * as ProcessRunner from "../processRunner.ts";
import * as ServerSettings from "../serverSettings.ts";
import * as GitVcsDriver from "../vcs/GitVcsDriver.ts";
import * as VcsDriverRegistry from "../vcs/VcsDriverRegistry.ts";
import * as VcsProcess from "../vcs/VcsProcess.ts";
import * as WorkspacePaths from "../workspace/WorkspacePaths.ts";
import * as ProjectEnrichmentService from "./ProjectEnrichmentService.ts";
import * as ProjectFaviconResolver from "./ProjectFaviconResolver.ts";
import * as ProjectService from "./ProjectService.ts";
import * as RepositoryIdentityResolver from "./RepositoryIdentityResolver.ts";
import * as ManagedProjectFolders from "./ManagedProjectFolders.ts";

const layerGitWorkflow = (vcsProcess?: Layer.Layer<VcsProcess.VcsProcess>) =>
  GitWorkflow.layer.pipe(
    Layer.provide(VcsDriverRegistry.layer.pipe(Layer.provide(vcsProcess ?? VcsProcess.layer))),
    Layer.provide(Layer.mock(GitManager.GitManager)({})),
  );

const layerEnrichment = ProjectEnrichmentService.layer.pipe(
  Layer.provide(
    Layer.mergeAll(
      Layer.succeed(RepositoryIdentityResolver.RepositoryIdentityResolver, {
        resolve: () => Effect.succeed(null),
      }),
      Layer.succeed(ProjectFaviconResolver.ProjectFaviconResolver, {
        invalidate: () => Effect.void,
        resolvePath: () => Effect.succeed(null),
      }),
    ),
  ),
);

const layerRealGit = GitVcsDriver.layer.pipe(Layer.provide(VcsProcess.layer));

interface HarnessOptions {
  readonly vcsProcess?: Layer.Layer<VcsProcess.VcsProcess>;
  readonly git?: typeof layerRealGit;
  readonly projects?: (
    real: ProjectService.ProjectService["Service"],
  ) => ProjectService.ProjectService["Service"];
}

const layer = (baseDir: string, options?: HarnessOptions) =>
  ManagedProjectFolders.layer.pipe(
    Layer.provide(
      options?.projects === undefined
        ? Layer.empty
        : Layer.effect(
            ProjectService.ProjectService,
            ProjectService.ProjectService.pipe(Effect.map(options.projects)),
          ),
    ),
    Layer.provideMerge(RuntimeLayer.layerProjectService),
    Layer.provideMerge(layerEnrichment),
    Layer.provideMerge(WorkspacePaths.layer),
    Layer.provideMerge(layerGitWorkflow(options?.vcsProcess)),
    Layer.provideMerge(options?.git ?? layerRealGit),
    Layer.provideMerge(SqlitePersistence.layerMemory),
    Layer.provideMerge(ServerSettings.layerTest()),
    Layer.provideMerge(ServerConfig.layerTest(baseDir, baseDir)),
    Layer.provideMerge(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)),
  );

const withScratch = <A, E>(
  body: (input: {
    readonly baseDir: string;
  }) => Effect.Effect<
    A,
    E,
    | ManagedProjectFolders.ManagedProjectFolders
    | ProjectService.ProjectService
    | NodeServices.NodeServices
    | Scope.Scope
  >,
  options?: HarnessOptions,
) =>
  Effect.gen(function* () {
    const fileSystem = yield* FileSystem.FileSystem;
    const baseDir = yield* fileSystem.makeTempDirectoryScoped({
      prefix: "nabla-engine-managed-folders-",
    });
    return yield* body({ baseDir }).pipe(Effect.provide(layer(baseDir, options)));
  }).pipe(Effect.scoped, Effect.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)));

const git = (cwd: string, args: ReadonlyArray<string>) =>
  ProcessRunner.ProcessRunner.pipe(
    Effect.flatMap((runner) => runner.run({ command: "git", args: ["-C", cwd, ...args] })),
    Effect.provide(ProcessRunner.layer),
  );

const requireRoot = Effect.gen(function* () {
  const scratch = yield* ManagedProjectFolders.ManagedProjectFolders;
  return Option.getOrThrow(yield* scratch.scratchRoot);
});

it.effect("offers nothing, and says why once, when the data dir sits inside a Git checkout", () => {
  const warnings: string[] = [];
  const logger = Logger.make(({ logLevel, message }) => {
    if (logLevel === "Warn") warnings.push(String(message));
  });
  return Effect.gen(function* () {
    const fileSystem = yield* FileSystem.FileSystem;
    const path = yield* Path.Path;
    const checkout = yield* fileSystem.makeTempDirectoryScoped({
      prefix: "nabla-engine-scratch-repo-",
    });
    yield* git(checkout, ["init", "--quiet"]);
    const baseDir = path.join(checkout, ".nabla-engine");
    yield* fileSystem.makeDirectory(baseDir);
    const repositoryRoot = (yield* git(baseDir, ["rev-parse", "--show-toplevel"])).stdout.trim();
    yield* Effect.gen(function* () {
      const scratch = yield* ManagedProjectFolders.ManagedProjectFolders;
      const projects = yield* ProjectService.ProjectService;
      const existingRoot = path.resolve(baseDir, "nabla");
      yield* fileSystem.makeDirectory(existingRoot, { recursive: true });
      const existing = yield* projects.create({
        commandId: CommandId.make("command:existing-no-project"),
        projectId: ProjectId.make("project:existing-no-project"),
        title: "No project",
        workspaceRoot: existingRoot,
      });
      assert.isTrue(Option.isNone(yield* scratch.scratchRoot));
      assert.isFalse(yield* scratch.isScratchProject(ProjectId.make("project:any")));
      // A previously stored No project is still recognized even after an ancestor becomes a checkout.
      assert.isTrue(yield* scratch.isScratchProject(existing.id));
      const failure = yield* Effect.flip(scratch.ensureScratchProject);
      assert.equal(failure._tag, "ScratchUnavailableError");
      assert.include(failure.message, baseDir);
      // The root prefixes the data dir, so it must appear on its own.
      assert.include(failure.message.replaceAll(baseDir, ""), repositoryRoot);
      yield* Effect.flip(scratch.ensureScratchProject);
    }).pipe(
      Effect.provide(
        Layer.mergeAll(layer(baseDir), Logger.layer([logger], { mergeWithExisting: false })),
      ),
    );
    assert.equal(warnings.length, 1);
    assert.include(warnings[0], baseDir);
  }).pipe(Effect.scoped, Effect.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)));
});

it.effect("offers the No project folder when Git is not installed", () =>
  withScratch(
    ({ baseDir }) =>
      Effect.gen(function* () {
        const path = yield* Path.Path;
        assert.equal(yield* requireRoot, path.resolve(baseDir, "nabla"));
      }),
    {
      vcsProcess: Layer.succeed(VcsProcess.VcsProcess, {
        run: (input) =>
          Effect.fail(
            new VcsProcessSpawnError({
              operation: input.operation,
              command: input.command,
              cwd: input.cwd,
              cause: PlatformError.systemError({
                _tag: "NotFound",
                module: "ChildProcess",
                method: "spawn",
                syscall: `spawn ${input.command}`,
              }),
            }),
          ),
      }),
    },
  ),
);

it.effect("offers the No project folder once a Git check that timed out is asked again", () =>
  withScratch(
    ({ baseDir }) =>
      Effect.gen(function* () {
        const path = yield* Path.Path;
        const scratch = yield* ManagedProjectFolders.ManagedProjectFolders;
        assert.isTrue(Option.isNone(yield* scratch.scratchRoot));
        assert.equal(yield* requireRoot, path.resolve(baseDir, "nabla"));
      }),
    {
      vcsProcess: Layer.effect(
        VcsProcess.VcsProcess,
        Effect.map(VcsProcess.make, (real) => {
          let timedOut = false;
          return VcsProcess.VcsProcess.of({
            run: (input) =>
              Effect.suspend(() => {
                if (timedOut) return real.run(input);
                timedOut = true;
                return Effect.fail(
                  new VcsProcessTimeoutError({
                    operation: input.operation,
                    command: input.command,
                    cwd: input.cwd,
                    timeoutMs: 5_000,
                  }),
                );
              }),
          });
        }),
      ).pipe(
        Layer.provide(ProcessRunner.layer),
        Layer.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)),
      ),
    },
  ),
);

it.effect("creates one Scratch project, even for concurrent first requests", () =>
  withScratch(() =>
    Effect.gen(function* () {
      const scratch = yield* ManagedProjectFolders.ManagedProjectFolders;
      const projects = yield* ProjectService.ProjectService;
      const racers = yield* Effect.all(
        Array.from({ length: 8 }, () => scratch.ensureScratchProject),
        { concurrency: "unbounded" },
      );
      const again = yield* scratch.ensureScratchProject;
      assert.deepEqual(
        new Set(racers.map((result) => result.projectId)),
        new Set([again.projectId]),
      );

      const snapshot = yield* projects.snapshot;
      const root = yield* requireRoot;
      const scratchProjects = snapshot.projects.filter((project) => project.workspaceRoot === root);
      assert.lengthOf(scratchProjects, 1);
      assert.equal(scratchProjects[0]?.title, "No project");
      assert.deepEqual(scratchProjects[0]?.projectIcon, {
        kind: "lucide",
        name: "message-square-dashed",
        color: "gray",
      });
    }),
  ),
);

it.effect("recreates the No project folder after it is deleted", () =>
  withScratch(() =>
    Effect.gen(function* () {
      const scratch = yield* ManagedProjectFolders.ManagedProjectFolders;
      const fileSystem = yield* FileSystem.FileSystem;
      const { projectId } = yield* scratch.ensureScratchProject;
      const root = yield* requireRoot;
      yield* fileSystem.remove(root, { recursive: true });

      assert.equal((yield* scratch.ensureScratchProject).projectId, projectId);
      assert.isTrue(yield* fileSystem.exists(root));

      yield* fileSystem.remove(root, { recursive: true });
      const folder = yield* scratch.folderForThread({
        projectId,
        threadId: ThreadId.make("thread-after-delete"),
        text: "Still works",
      });
      assert.isTrue(Option.isNone(folder));
      assert.isTrue(yield* fileSystem.exists(root));
    }),
  ),
);

it.effect("runs every No project thread in the one nabla folder, making none of its own", () =>
  withScratch(({ baseDir }) =>
    Effect.gen(function* () {
      const scratch = yield* ManagedProjectFolders.ManagedProjectFolders;
      const projects = yield* ProjectService.ProjectService;
      const fileSystem = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const { projectId } = yield* scratch.ensureScratchProject;
      const root = yield* requireRoot;
      assert.equal(root, path.resolve(baseDir, "nabla"));
      assert.equal(Option.getOrThrow(yield* projects.getById(projectId)).workspaceRoot, root);
      for (const [threadId, text] of [
        ["thread:a:0123456789abcdef", "Convert these PNGs to WebP, please!"],
        ["thread:b:0123456789abcdef", "Convert these PNGs to WebP, please!"],
        ["thread-pasted", `${"word ".repeat(10_000)}../../etc`],
      ] as const) {
        const folder = yield* scratch.folderForThread({
          projectId,
          threadId: ThreadId.make(threadId),
          text,
        });
        assert.isTrue(Option.isNone(folder));
      }
      assert.deepEqual(yield* fileSystem.readDirectory(root), []);
      assert.isFalse(yield* fileSystem.exists(path.resolve(baseDir, "scratch")));
    }),
  ),
);

const createLegacyNoProject = (baseDir: string) =>
  Effect.gen(function* () {
    const projects = yield* ProjectService.ProjectService;
    const path = yield* Path.Path;
    return yield* projects.create({
      commandId: CommandId.make("command:legacy-scratch"),
      projectId: ProjectId.make("project:legacy-scratch"),
      title: "No project",
      workspaceRoot: path.resolve(baseDir, "scratch"),
      createWorkspaceRootIfMissing: true,
    });
  });

const noProjectIds = Effect.gen(function* () {
  const projects = yield* ProjectService.ProjectService;
  return (yield* projects.snapshot).projects
    .filter((project) => project.title === "No project")
    .map((project) => project.id);
});

it.effect(
  "moves an older No project to the nabla folder on the first read, keeping old folders",
  () =>
    withScratch(({ baseDir }) =>
      Effect.gen(function* () {
        const scratch = yield* ManagedProjectFolders.ManagedProjectFolders;
        const projects = yield* ProjectService.ProjectService;
        const fileSystem = yield* FileSystem.FileSystem;
        const path = yield* Path.Path;
        const legacyRoot = path.resolve(baseDir, "scratch");
        const legacy = yield* createLegacyNoProject(baseDir);
        const oldFolder = path.join(legacyRoot, "2026-11-24-a52255b0");
        yield* fileSystem.makeDirectory(oldFolder);
        yield* fileSystem.writeFileString(path.join(oldFolder, "notes.md"), "kept\n");
        assert.equal(yield* scratch.legacyThreadFoldersRoot, legacyRoot);

        // No reader, a connected client's config included, is ever told the old root; racing reads
        // move it once.
        const root = path.resolve(baseDir, "nabla");
        const reads = yield* Effect.all(
          Array.from({ length: 8 }, () => scratch.scratchRoot),
          { concurrency: "unbounded" },
        );
        for (const read of reads) assert.deepStrictEqual(read, Option.some(root));
        assert.equal(Option.getOrThrow(yield* projects.getById(legacy.id)).workspaceRoot, root);
        assert.isTrue(yield* scratch.isScratchProject(legacy.id));

        const folder = yield* scratch.folderForThread({
          projectId: legacy.id,
          threadId: ThreadId.make("thread-after-move"),
          text: "Hello",
        });
        assert.isTrue(Option.isNone(folder));
        assert.equal((yield* scratch.ensureScratchProject).projectId, legacy.id);
        assert.equal(yield* fileSystem.readFileString(path.join(oldFolder, "notes.md")), "kept\n");
        assert.deepEqual(yield* fileSystem.readDirectory(root), []);
        assert.deepEqual(yield* noProjectIds, [legacy.id]);
      }),
    ),
);

it.effect("moves an older No project whose scratch folder was deleted instead of adding one", () =>
  withScratch(({ baseDir }) =>
    Effect.gen(function* () {
      const scratch = yield* ManagedProjectFolders.ManagedProjectFolders;
      const projects = yield* ProjectService.ProjectService;
      const fileSystem = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const legacy = yield* createLegacyNoProject(baseDir);
      yield* fileSystem.remove(path.resolve(baseDir, "scratch"), { recursive: true });

      assert.equal((yield* scratch.ensureScratchProject).projectId, legacy.id);
      assert.equal(
        Option.getOrThrow(yield* projects.getById(legacy.id)).workspaceRoot,
        path.resolve(baseDir, "nabla"),
      );
      assert.deepEqual(yield* noProjectIds, [legacy.id]);
    }),
  ),
);

it.effect("refuses a nabla folder that is a link or a Git checkout, and starts nothing there", () =>
  withScratch(({ baseDir }) =>
    Effect.gen(function* () {
      const scratch = yield* ManagedProjectFolders.ManagedProjectFolders;
      const fileSystem = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const root = path.resolve(baseDir, "nabla");
      const elsewhere = path.join(baseDir, "elsewhere");
      yield* fileSystem.makeDirectory(elsewhere);

      yield* fileSystem.symlink(elsewhere, root);
      const linked = yield* Effect.flip(scratch.ensureScratchProject);
      assert.equal(linked._tag, "ScratchUnavailableError");
      assert.include(linked.message, `${root} is a link`);
      assert.deepEqual(yield* noProjectIds, []);

      yield* fileSystem.remove(root);
      yield* fileSystem.makeDirectory(root);
      yield* git(root, ["init", "--quiet"]);
      const checkout = yield* Effect.flip(scratch.ensureScratchProject);
      assert.equal(checkout._tag, "ScratchUnavailableError");
      assert.include(checkout.message, `${root} is inside the Git repository`);
      assert.deepEqual(yield* noProjectIds, []);

      // A `.git` Git would not read still refuses it: a file, an empty folder, one in the home.
      const brokenEntries = [
        { at: root, make: (entry: string) => fileSystem.writeFileString(entry, "gitdir: gone\n") },
        { at: root, make: (entry: string) => fileSystem.makeDirectory(entry) },
        { at: baseDir, make: (entry: string) => fileSystem.makeDirectory(entry) },
      ];
      for (const { at, make } of brokenEntries) {
        yield* fileSystem.remove(root, { recursive: true });
        yield* fileSystem.makeDirectory(root);
        yield* make(path.join(at, ".git"));
        const broken = yield* Effect.flip(scratch.ensureScratchProject);
        const repository = yield* fileSystem.realPath(at);
        assert.include(broken.message, `${root} is inside the Git repository ${repository}`);
        assert.deepEqual(yield* noProjectIds, []);
        yield* fileSystem.remove(path.join(at, ".git"), { recursive: true });
      }
      assert.isString((yield* scratch.ensureScratchProject).projectId);
    }),
  ),
);

it.effect(
  "redacts multiline quoted secrets in shared-folder git check warnings before picking the last line",
  () => {
    const capturedLogs: Array<string> = [];
    const captureLogger = Logger.make((options) => {
      capturedLogs.push(JSON.stringify(options.message));
    });
    return withScratch(
      () =>
        Effect.gen(function* () {
          const scratch = yield* ManagedProjectFolders.ManagedProjectFolders;
          const failure = yield* Effect.flip(scratch.ensureScratchProject);
          assert.equal(failure._tag, "ScratchUnavailableError");
          assert.equal(failure.message, "Could not check workspace folder. Try again.");
          const logged = capturedLogs.join("\n");
          assert.include(logged, "Git check for shared workspace folder failed");
          assert.notInclude(logged, "shared-head");
          assert.notInclude(logged, "SHARED_FOLDER_SYNTHETIC_MARKER");
          assert.include(logged, "[REDACTED]");
        }).pipe(Effect.provide(Logger.layer([captureLogger]))),
      {
        git: Layer.effect(
          GitVcsDriver.GitVcsDriver,
          Effect.gen(function* () {
            const real = yield* GitVcsDriver.GitVcsDriver;
            return {
              ...real,
              execute: (input) =>
                input.operation === "ManagedProjectFolders.checkSharedFolder"
                  ? Effect.succeed({
                      exitCode: ChildProcessSpawner.ExitCode(128),
                      stdout: "",
                      stderr: 'fatal: token="shared-head\\\nSHARED_FOLDER_SYNTHETIC_MARKER\n',
                      stdoutTruncated: false,
                      stderrTruncated: false,
                    })
                  : real.execute(input),
            } satisfies GitVcsDriver.GitVcsDriver["Service"];
          }),
        ).pipe(Layer.provide(layerRealGit)),
      },
    );
  },
);

it.effect("refuses the nabla folder when Git cannot say whether it is a repository", () =>
  withScratch(
    ({ baseDir }) =>
      Effect.gen(function* () {
        const scratch = yield* ManagedProjectFolders.ManagedProjectFolders;
        const path = yield* Path.Path;
        const failure = yield* Effect.flip(scratch.ensureScratchProject);
        assert.equal(failure._tag, "ScratchUnavailableError");
        if (failure._tag !== "ScratchUnavailableError") {
          assert.fail("Expected ScratchUnavailableError");
        }
        assert.equal(failure.message, "Could not check workspace folder. Try again.");
        assert.equal(failure.folder, path.resolve(baseDir, "nabla"));
        assert.include(failure.gitFailure ?? "", "detected dubious ownership");
        assert.deepEqual(yield* noProjectIds, []);
      }),
    {
      git: Layer.effect(
        GitVcsDriver.GitVcsDriver,
        Effect.gen(function* () {
          const real = yield* GitVcsDriver.GitVcsDriver;
          return {
            ...real,
            execute: (input) =>
              input.operation === "ManagedProjectFolders.checkSharedFolder"
                ? Effect.succeed({
                    exitCode: ChildProcessSpawner.ExitCode(128),
                    stdout: "",
                    stderr: "fatal: detected dubious ownership in repository at '/srv/nabla'\n",
                    stdoutTruncated: false,
                    stderrTruncated: false,
                  })
                : real.execute(input),
          } satisfies GitVcsDriver.GitVcsDriver["Service"];
        }),
      ).pipe(Layer.provide(layerRealGit)),
    },
  ),
);

it.effect("keeps an older No project where it is while the nabla folder cannot take it", () =>
  withScratch(({ baseDir }) =>
    Effect.gen(function* () {
      const scratch = yield* ManagedProjectFolders.ManagedProjectFolders;
      const projects = yield* ProjectService.ProjectService;
      const fileSystem = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const legacyRoot = path.resolve(baseDir, "scratch");
      const legacy = yield* createLegacyNoProject(baseDir);
      const root = path.resolve(baseDir, "nabla");
      yield* fileSystem.makeDirectory(root);
      yield* git(root, ["init", "--quiet"]);

      assert.deepStrictEqual(yield* scratch.scratchRoot, Option.some(legacyRoot));
      assert.isTrue(yield* scratch.isScratchProject(legacy.id));
      assert.equal(Option.getOrThrow(yield* projects.getById(legacy.id)).workspaceRoot, legacyRoot);
      const folder = yield* Effect.flip(
        scratch.folderForThread({
          projectId: legacy.id,
          threadId: ThreadId.make("thread-refused"),
          text: "Hello",
        }),
      );
      assert.equal(folder._tag, "ScratchFolderError");
      assert.include(folder.message, `${root} is inside the Git repository`);

      // Once the folder can take it, the next read moves it and tells subscribers to read again.
      const changes = yield* scratch.subscribeScratchRootChanges;
      yield* fileSystem.remove(path.join(root, ".git"), { recursive: true });
      assert.deepStrictEqual(yield* scratch.scratchRoot, Option.some(root));
      assert.lengthOf(yield* Stream.runCollect(Stream.take(changes, 1)), 1);
      assert.equal(Option.getOrThrow(yield* projects.getById(legacy.id)).workspaceRoot, root);
    }),
  ),
);

it.effect("leaves threads in other projects alone", () =>
  withScratch(({ baseDir }) =>
    Effect.gen(function* () {
      const scratch = yield* ManagedProjectFolders.ManagedProjectFolders;
      const projects = yield* ProjectService.ProjectService;
      const fileSystem = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const { projectId: scratchId } = yield* scratch.ensureScratchProject;
      const other = yield* projects.create({
        commandId: CommandId.make("command:other"),
        projectId: ProjectId.make("project:other"),
        title: "Other",
        workspaceRoot: path.join(baseDir, "other"),
        createWorkspaceRootIfMissing: true,
      });

      const folder = yield* scratch.folderForThread({
        projectId: other.id,
        threadId: ThreadId.make("thread-other"),
        text: "Hello",
      });
      assert.isTrue(Option.isNone(folder));
      assert.deepEqual(yield* fileSystem.readDirectory(yield* requireRoot), []);
      assert.isTrue(yield* scratch.isScratchProject(scratchId));
      assert.isFalse(yield* scratch.isScratchProject(other.id));
    }),
  ),
);

const GIT_IDENTITY_KEYS = [
  "GIT_AUTHOR_NAME",
  "GIT_AUTHOR_EMAIL",
  "GIT_COMMITTER_NAME",
  "GIT_COMMITTER_EMAIL",
  "EMAIL",
  "GIT_CONFIG_GLOBAL",
  "GIT_CONFIG_NOSYSTEM",
] as const;

const withGitEnv = <A, E, R>(
  env: Partial<Record<(typeof GIT_IDENTITY_KEYS)[number], string>>,
  effect: Effect.Effect<A, E, R>,
) =>
  Effect.gen(function* () {
    const fileSystem = yield* FileSystem.FileSystem;
    const emptyConfig = yield* fileSystem.makeTempFileScoped({ prefix: "nabla-engine-gitconfig-" });
    const hostEnv: NodeJS.ProcessEnv = { ...(yield* HostProcess.Environment) };
    for (const key of GIT_IDENTITY_KEYS) delete hostEnv[key];
    return yield* effect.pipe(
      Effect.provideService(HostProcess.Environment, {
        ...hostEnv,
        GIT_CONFIG_GLOBAL: emptyConfig,
        GIT_CONFIG_NOSYSTEM: "1",
        ...env,
      }),
    );
  });

const TEST_IDENTITY = {
  GIT_AUTHOR_NAME: "Test",
  GIT_AUTHOR_EMAIL: "test@test.com",
  GIT_COMMITTER_NAME: "Test",
  GIT_COMMITTER_EMAIL: "test@test.com",
};

const gitOutput = (cwd: string, args: ReadonlyArray<string>) =>
  git(cwd, args).pipe(Effect.map((result) => result.stdout.trim()));

it.effect("starts a named project as a committed repository, and suffixes a taken name", () =>
  withScratch(({ baseDir }) =>
    withGitEnv(
      TEST_IDENTITY,
      Effect.gen(function* () {
        const folders = yield* ManagedProjectFolders.ManagedProjectFolders;
        const projects = yield* ProjectService.ProjectService;
        const fileSystem = yield* FileSystem.FileSystem;
        const path = yield* Path.Path;
        const root = path.resolve(baseDir, "projects");
        assert.equal(folders.namedProjectsRoot, root);
        const attributes = path.join(baseDir, "crlf.gitattributes");
        const crlfConfig = path.join(baseDir, "crlf.gitconfig");
        yield* fileSystem.writeFileString(attributes, "* text=auto eol=crlf\n");
        yield* git(baseDir, ["config", "--file", crlfConfig, "core.safecrlf", "true"]);
        yield* git(baseDir, ["config", "--file", crlfConfig, "core.attributesFile", attributes]);
        (yield* HostProcess.Environment).GIT_CONFIG_GLOBAL = crlfConfig;

        const first = yield* folders.createNamedProject({ name: "Pinball Stats" });
        const second = yield* folders.createNamedProject({ name: "pinball stats" });

        assert.equal(first.workspaceRoot, path.join(root, "pinball-stats"));
        assert.equal(second.workspaceRoot, path.join(root, "pinball-stats-2"));
        assert.isUndefined(first.commitError);
        const project = Option.getOrThrow(yield* projects.getById(first.projectId));
        assert.equal(project.title, "Pinball Stats");
        assert.equal(project.workspaceRoot, first.workspaceRoot);

        const readme = yield* fileSystem.readFileString(
          path.join(first.workspaceRoot, "README.md"),
        );
        assert.include(readme, "# Pinball Stats");
        assert.include(readme, `src="assets/icon.svg"`);
        const icon = yield* fileSystem.readFileString(
          path.join(first.workspaceRoot, "assets", "icon.svg"),
        );
        assert.include(icon, ">PS</text>");
        assert.equal(
          yield* gitOutput(first.workspaceRoot, ["log", "--format=%s"]),
          "Initial commit",
        );
        assert.equal(
          yield* gitOutput(first.workspaceRoot, ["rev-parse", "--abbrev-ref", "HEAD"]),
          "main",
        );
        assert.equal(yield* gitOutput(first.workspaceRoot, ["status", "--porcelain"]), "");
      }),
    ),
  ),
);

it.effect("gives concurrent named projects with the same name distinct folders", () =>
  withScratch(() =>
    withGitEnv(
      TEST_IDENTITY,
      Effect.gen(function* () {
        const folders = yield* ManagedProjectFolders.ManagedProjectFolders;
        const projects = yield* ProjectService.ProjectService;
        const created = yield* Effect.all(
          Array.from({ length: 4 }, () => folders.createNamedProject({ name: "Race" })),
          { concurrency: "unbounded" },
        );

        assert.equal(new Set(created.map((result) => result.workspaceRoot)).size, 4);
        assert.equal(new Set(created.map((result) => result.projectId)).size, 4);
        const snapshot = yield* projects.snapshot;
        for (const result of created) {
          assert.isTrue(
            snapshot.projects.some((project) => project.workspaceRoot === result.workspaceRoot),
          );
        }
      }),
    ),
  ),
);

it.effect("keeps a named project and reports why when Git cannot commit", () =>
  withScratch(({ baseDir }) =>
    withGitEnv(
      {},
      Effect.gen(function* () {
        const folders = yield* ManagedProjectFolders.ManagedProjectFolders;
        const projects = yield* ProjectService.ProjectService;
        const fileSystem = yield* FileSystem.FileSystem;
        const path = yield* Path.Path;
        yield* fileSystem.writeFileString(
          path.join(baseDir, "no-identity.gitconfig"),
          "[user]\n\tuseConfigOnly = true\n",
        );
        (yield* HostProcess.Environment).GIT_CONFIG_GLOBAL = path.join(
          baseDir,
          "no-identity.gitconfig",
        );

        const result = yield* folders.createNamedProject({ name: "No Identity" });

        assert.include(result.commitError ?? "", "no name or email");
        assert.isTrue(Option.isSome(yield* projects.getById(result.projectId)));
        assert.isTrue(yield* fileSystem.exists(path.join(result.workspaceRoot, "README.md")));
        assert.isTrue(yield* fileSystem.exists(path.join(result.workspaceRoot, ".git")));
      }),
    ),
  ),
);

it.effect("says Git is not installed when a named project cannot start Git", () =>
  withScratch(
    () =>
      Effect.gen(function* () {
        const folders = yield* ManagedProjectFolders.ManagedProjectFolders;

        const failure = yield* Effect.flip(
          folders.createNamedProject({ name: "Nabla-Engine Test" }),
        );

        assert.strictEqual(
          failure.message,
          "Git isn't installed on this machine. Install Git to create a project.",
        );
      }),
    {
      git: GitVcsDriver.layer.pipe(
        Layer.provide(
          Layer.succeed(
            ChildProcessSpawner.ChildProcessSpawner,
            ChildProcessSpawner.make(() =>
              Effect.fail(
                PlatformError.systemError({
                  _tag: "NotFound",
                  module: "ChildProcess",
                  method: "spawn",
                  syscall: "spawn git",
                }),
              ),
            ),
          ),
        ),
      ),
    },
  ),
);

it.effect("keeps a folder that another project owns when the create conflicts", () =>
  withScratch(({ baseDir }) =>
    withGitEnv(
      TEST_IDENTITY,
      Effect.gen(function* () {
        const folders = yield* ManagedProjectFolders.ManagedProjectFolders;
        const projects = yield* ProjectService.ProjectService;
        const fileSystem = yield* FileSystem.FileSystem;
        const path = yield* Path.Path;
        const taken = path.join(folders.namedProjectsRoot, "taken");
        yield* projects.create({
          commandId: CommandId.make("command:owner"),
          projectId: ProjectId.make("project:owner"),
          title: "Owner",
          workspaceRoot: taken,
          createWorkspaceRootIfMissing: true,
        });
        yield* fileSystem.remove(taken, { recursive: true });

        const failure = yield* Effect.flip(folders.createNamedProject({ name: "Taken" }));

        assert.equal(failure._tag, "NamedProjectCreateError");
        assert.equal(failure.message, "Failed to create the project.");
        assert.isTrue(yield* fileSystem.exists(path.join(taken, "README.md")));
        const owner = yield* projects.getByWorkspaceRoot(taken);
        assert.equal(Option.getOrThrow(owner).id, ProjectId.make("project:owner"));
        assert.deepEqual(yield* fileSystem.readDirectory(path.resolve(baseDir, "projects")), [
          "taken",
        ]);
      }),
    ),
  ),
);

it.effect("removes the folder when the project create is rejected for another reason", () =>
  withScratch(
    ({ baseDir }) =>
      withGitEnv(
        TEST_IDENTITY,
        Effect.gen(function* () {
          const folders = yield* ManagedProjectFolders.ManagedProjectFolders;
          const fileSystem = yield* FileSystem.FileSystem;
          const path = yield* Path.Path;

          const failure = yield* Effect.flip(folders.createNamedProject({ name: "Rejected" }));

          assert.equal(failure._tag, "NamedProjectCreateError");
          assert.deepEqual(yield* fileSystem.readDirectory(path.resolve(baseDir, "projects")), []);
        }),
      ),
    {
      projects: (real) =>
        ProjectService.ProjectService.of({
          ...real,
          create: (input) =>
            Effect.fail(
              new ProjectService.ProjectOperationError({
                operation: "dispatch-project-command",
                projectId: input.projectId,
                cause: "store unavailable",
              }),
            ),
        }),
    },
  ),
);

it.effect("removes the folder when the create is cancelled before the project exists", () =>
  Effect.gen(function* () {
    const scaffolding = yield* Deferred.make<void>();
    yield* withScratch(
      ({ baseDir }) =>
        Effect.gen(function* () {
          const folders = yield* ManagedProjectFolders.ManagedProjectFolders;
          const projects = yield* ProjectService.ProjectService;
          const fileSystem = yield* FileSystem.FileSystem;
          const path = yield* Path.Path;

          const fiber = yield* folders
            .createNamedProject({ name: "Cancelled" })
            .pipe(Effect.forkChild);
          yield* Deferred.await(scaffolding);
          assert.deepEqual(yield* fileSystem.readDirectory(path.resolve(baseDir, "projects")), [
            "cancelled",
          ]);
          yield* Fiber.interrupt(fiber);

          assert.deepEqual(yield* fileSystem.readDirectory(path.resolve(baseDir, "projects")), []);
          assert.deepEqual((yield* projects.snapshot).projects, []);
        }),
      {
        git: Layer.mock(GitVcsDriver.GitVcsDriver)({
          readConfigValue: () => Effect.succeed(null),
          execute: () =>
            Deferred.succeed(scaffolding, undefined).pipe(Effect.andThen(Effect.never)),
        }),
      },
    );
  }),
);
