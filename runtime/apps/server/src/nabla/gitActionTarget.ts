// @effect-diagnostics nodeBuiltinImport:off - Effect's Digest is effectful and its lstat has no change time.
import * as NodeCrypto from "node:crypto";
import * as NodeFSP from "node:fs/promises";

import { GitCommandError, type GitRunStackedActionInput } from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";
import * as Path from "effect/Path";

import * as GitVcsDriver from "../vcs/GitVcsDriver.ts";

const PUSH_CONFIG =
  "^(remote\\..+\\..+|remote\\.pushdefault|push\\..+|branch\\.autosetupmerge|branch\\.autosetuprebase|branch\\..+\\.(remote|merge|pushremote|nabla-engine-merge-base|nabla-engine-merge-base-ref)|url\\..+\\.(insteadof|pushinsteadof)|core\\.(autocrlf|eol|filemode|symlinks|safecrlf)|filter\\..+\\.(clean|process|required))$";
const configKey = (entry: string) => entry.split("\n", 1)[0]!;
const belongsToBranch = (entry: string, branch: string | null) =>
  configKey(entry).slice(0, configKey(entry).lastIndexOf(".")) === `branch.${branch}`;
const configForBranch = (entries: readonly string[], branch: string | null) =>
  entries.filter(
    (entry) =>
      !configKey(entry).startsWith("branch.") ||
      configKey(entry).lastIndexOf(".") === "branch".length ||
      belongsToBranch(entry, branch),
  );
const configRevision = (entries: readonly string[]) => {
  // The order of the other settings can change what Git does (URL rewrites), so it stays as read.
  // Git may write a branch's upstream settings in another order, so those are sorted.
  const branchSetting = (entry: string) =>
    configKey(entry).startsWith("branch.") && configKey(entry).lastIndexOf(".") > "branch".length;
  return revisionOf([
    entries.filter((entry) => !branchSetting(entry)),
    entries.filter(branchSetting).sort((a, b) => configKey(a).localeCompare(configKey(b))),
  ]);
};
const MAX_LISTING_BYTES = 128 * 1024;

const revisionOf = (value: unknown) =>
  NodeCrypto.createHash("sha256").update(JSON.stringify(value)).digest("base64url").slice(0, 12);

export const make = Effect.gen(function* () {
  const git = yield* GitVcsDriver.GitVcsDriver;
  const path = yield* Path.Path;

  const readCheckout = Effect.fn("GitActionTarget.readCheckout")(function* (
    cwd: string,
    { branch, headSha, upstreamRef, workingTree }: GitVcsDriver.GitStatusDetails,
  ) {
    const { stdout, stdoutTruncated, exitCode } = yield* git.execute({
      operation: "GitActionTarget.readCheckoutRevision",
      cwd,
      args: ["config", "--null", "--get-regexp", PUSH_CONFIG],
      allowNonZeroExit: true,
    });
    if (stdoutTruncated || (exitCode !== 0 && exitCode !== 1)) {
      return yield* new GitCommandError({
        operation: "GitActionTarget.readCheckout",
        command: "git config",
        cwd,
        detail: "Check the repository settings, then try again.",
      });
    }
    const allConfig = stdout
      .split("\0")
      .filter(Boolean)
      // A token in a URL can be renewed without changing where the URL leads.
      .map((entry) => entry.replace(/(https?:\/\/)[^/@]*@/g, "$1"));
    const pushConfig = configForBranch(allConfig, branch);
    const remoteKey = `branch.${branch}.remote\n`;
    const preferredRemoteName =
      branch === null
        ? "origin"
        : pushConfig.findLast((entry) => entry.startsWith(remoteKey))?.slice(remoteKey.length) ||
          "origin";
    return {
      revision: revisionOf([
        workingTree.rootPath ?? cwd,
        branch,
        headSha,
        upstreamRef,
        configRevision(pushConfig),
      ]),
      allConfig,
      pushConfig,
      preferredRemoteName,
    };
  });

  // Read directory metadata directly: no extra Git process for hundreds of small new folders.
  // An incomplete read never serves as confirmation for that folder.
  const readPath = async (target: string, folder: boolean) => {
    const entries: Array<ReadonlyArray<string>> = [];
    let bytes = 0;
    const pending = [target];
    try {
      while (pending.length > 0) {
        const current = pending.pop()!;
        const { mode, size, mtimeNs, ctimeNs } = await NodeFSP.lstat(current, { bigint: true });
        entries.push([current, ...[mode, size, mtimeNs, ctimeNs].map(String)]);
        if (folder && current === target && (mode & 0o170000n) !== 0o040000n) return "!";
        if (folder && (mode & 0o170000n) === 0o040000n) {
          const children = await NodeFSP.readdir(current);
          for (const name of children) {
            // Embedded repositories have separate state; don't inspect their private metadata.
            if (name === ".git") return "!";
            const child = path.join(current, name);
            bytes += Buffer.byteLength(path.relative(target, child)) + 1;
            if (bytes > MAX_LISTING_BYTES) return "!";
            pending.push(child);
          }
        }
      }
      entries.sort((a, b) => a[0]!.localeCompare(b[0]!));
      return revisionOf(entries);
    } catch (error) {
      if (!folder && (error as NodeJS.ErrnoException).code === "ENOENT")
        return revisionOf([target]);
      return "!";
    }
  };

  const readFileRevisions = Effect.fn("GitActionTarget.readFileRevisions")(function* <
    File extends { readonly path: string },
  >(
    root: string,
    files: ReadonlyArray<File>,
    indexEntries: GitVcsDriver.GitStatusDetails["indexEntries"],
    submodulePaths: GitVcsDriver.GitStatusDetails["submodulePaths"],
  ) {
    return yield* Effect.forEach(
      files,
      (file) =>
        Effect.gen(function* () {
          const target = path.resolve(root, file.path);
          let revision = yield* Effect.promise(() => readPath(target, file.path.endsWith("/")));
          if (submodulePaths?.has(file.path) && revision !== revisionOf([target])) {
            const result = yield* git
              .execute({
                operation: "GitActionTarget.submoduleHead",
                cwd: target,
                args: ["rev-parse", "--show-toplevel", "--verify", "HEAD"],
                allowNonZeroExit: true,
              })
              .pipe(Effect.option);
            if (
              result._tag === "None" ||
              result.value.exitCode !== 0 ||
              result.value.stdoutTruncated
            )
              revision = "!";
            else {
              const [subRoot, head] = result.value.stdout.trim().split("\n");
              // In a submodule that is not checked out, Git answers with the HEAD of the repository above.
              revision =
                subRoot && head && path.resolve(subRoot) === target
                  ? revisionOf([revision, head])
                  : "!";
            }
          }
          return {
            ...file,
            revision: `${revision}.${revisionOf(indexEntries?.[file.path] ?? null)}`,
          };
        }),
      { concurrency: 16 },
    );
  });

  const readWorkingTreeRevisions = Effect.fn("GitActionTarget.readWorkingTreeRevisions")(function* (
    cwd: string,
    details: GitVcsDriver.GitStatusDetails,
  ) {
    const { workingTree } = details;
    const files = yield* readFileRevisions(
      workingTree.rootPath ?? cwd,
      workingTree.files,
      details.indexEntries,
      details.submodulePaths,
    );
    return { ...workingTree, files };
  });

  type ReviewEntries = NonNullable<GitVcsDriver.GitPreparedCommitContext["reviewedEntries"]>;
  const groupReviewEntries = (paths: readonly string[], entries: ReviewEntries) => {
    const groups = new Map(
      paths.map((file) => [file, [] as Array<{ path: string; identity: string }>]),
    );
    const folders = paths.filter((file) => file.endsWith("/")).sort((a, b) => b.length - a.length);
    for (const entry of entries) {
      const owner = groups.has(entry.path)
        ? entry.path
        : folders.find((folder) => `${entry.path}/`.startsWith(folder));
      if (owner === undefined) return null;
      groups.get(owner)!.push(entry);
    }
    return new Map(
      [...groups].map(([file, changes]) => [
        file,
        NodeCrypto.createHash("sha256")
          .update(JSON.stringify(changes.sort((a, b) => a.path.localeCompare(b.path))))
          .digest("base64url"),
      ]),
    );
  };
  const reviewCache = new Map<
    string,
    { key: string; tree: string; groups: ReadonlyMap<string, string> }
  >();
  const invalidateReview = (cwd: string) =>
    Effect.sync(() => {
      reviewCache.delete(cwd);
    });
  const reviewWorkingTree = Effect.fn("GitActionTarget.reviewWorkingTree")(function* (
    cwd: string,
    checkoutRevision: string,
    workingTree: Effect.Success<ReturnType<typeof readWorkingTreeRevisions>>,
    reviewPaths?: GitVcsDriver.GitStatusDetails["reviewPaths"],
  ) {
    if (!workingTree.files.length) return workingTree;
    const readable = workingTree.files.filter((file) => !file.revision.startsWith("!"));
    if (!readable.length) return workingTree;
    const key = revisionOf([
      checkoutRevision,
      workingTree.files.map(({ path, revision }) => [path, revision]),
    ]);
    let snapshot = reviewCache.get(cwd);
    if (snapshot?.key !== key) {
      // Files that cannot be read stay out of the preview. Committing one of them is refused later.
      const preview = yield* git
        .prepareCommitContext(
          cwd,
          readable.length === workingTree.files.length
            ? undefined
            : readable.map((file) => file.path),
          {
            includePatch: false,
            includeTree: true,
            reviewOnly: true,
            ...(reviewPaths ? { reviewPaths } : {}),
          },
        )
        .pipe(Effect.option);
      const context = preview._tag === "Some" ? preview.value : null;
      const groups = context?.reviewedEntries
        ? groupReviewEntries(
            readable.map((file) => file.path),
            context.reviewedEntries,
          )
        : null;
      if (!context?.stagedTree || !groups)
        return {
          ...workingTree,
          files: workingTree.files.map((file) => ({ ...file, revision: "!" })),
        };
      snapshot = { key, tree: context.stagedTree, groups };
      if (reviewCache.size >= 128 && !reviewCache.has(cwd))
        reviewCache.delete(reviewCache.keys().next().value!);
      reviewCache.set(cwd, snapshot);
    }
    return {
      ...workingTree,
      reviewTree: snapshot.tree,
      files: workingTree.files.map((file) => ({
        ...file,
        revision: snapshot.groups.has(file.path)
          ? `${file.revision}.${snapshot.groups.get(file.path)}.${snapshot.tree}`
          : file.revision,
      })),
    };
  });

  const confirm = Effect.fn("GitActionTarget.confirm")(function* (
    { cwd, expected, filePaths, action, featureBranch }: GitRunStackedActionInput,
    initial: GitVcsDriver.GitStatusDetails,
  ) {
    if (expected === undefined) return undefined;
    const changed = new GitCommandError({
      operation: "GitActionTarget.confirm",
      command: "git",
      cwd,
      detail: "The repository changed after the action was confirmed.",
      reason: "target_changed",
    });
    const shownFiles = expected.files ?? [];
    const shown = new Set(shownFiles.map((file) => file.path));
    const shownFolders = [...shown].filter((file) => file.endsWith("/"));

    const initialCheckout = yield* readCheckout(cwd, initial);
    if (initialCheckout.revision !== expected.revision) return yield* changed;
    let expectedConfig = initialCheckout.pushConfig;
    let expectedBranch = initial.branch;
    const needsPush = action !== "commit";
    let expectedPush: GitVcsDriver.GitCheckedPushTarget | null = null;
    const pushRevision = (target: GitVcsDriver.GitCheckedPushTarget | null) => revisionOf(target);
    const requireCheckout = Effect.fn("GitActionTarget.requireCheckout")(function* (
      details: GitVcsDriver.GitStatusDetails,
      branch: string | null,
      headSha = initial.headSha,
    ) {
      if (
        details.branch !== branch ||
        branch !== expectedBranch ||
        details.headSha !== headSha ||
        details.workingTree.rootPath !== initial.workingTree.rootPath ||
        configRevision((yield* readCheckout(cwd, details)).pushConfig) !==
          configRevision(expectedConfig)
      ) {
        return yield* changed;
      }
    });
    const capturePush = Effect.fn("GitActionTarget.capturePush")(function* (
      details: GitVcsDriver.GitStatusDetails,
    ) {
      if (needsPush) expectedPush = yield* git.readCheckedPushTarget(cwd, details);
      yield* requireCheckout(details, details.branch);
    });
    const requireFiles = Effect.fn("GitActionTarget.requireFiles")(function* (
      {
        workingTree: { files, rootPath = cwd },
        indexEntries,
        submodulePaths,
      }: GitVcsDriver.GitStatusDetails,
      afterStaging = false,
    ) {
      const current = yield* readFileRevisions(rootPath, shownFiles, indexEntries, submodulePaths);
      const selected = (file: string) => filePaths?.includes(file) ?? true;
      if (
        current.some((file) => selected(file.path) && file.revision.startsWith("!")) ||
        shownFiles.some((file) => selected(file.path) && file.revision.startsWith("!"))
      ) {
        return yield* new GitCommandError({
          ...changed,
          detail: "Review incomplete folders or select fewer files before committing.",
        });
      }
      if (
        current.some((file, index) => {
          if (!selected(file.path)) return false;
          const shownRevision = shownFiles[index]?.revision;
          return afterStaging
            ? file.revision.split(".")[0] !== shownRevision?.split(".")[0]
            : file.revision !== shownRevision?.split(".").slice(0, 2).join(".");
        }) ||
        // Staging lists the files of a new folder one by one.
        files.some(
          (file) =>
            !shown.has(file.path) &&
            !shownFolders.some((folder) => `${file.path}/`.startsWith(folder)),
        )
      ) {
        return yield* changed;
      }
    });

    yield* requireCheckout(initial, initial.branch);
    if (expected.files) {
      if (initial.workingTree.files.length !== shown.size) return yield* changed;
      yield* requireFiles(initial);
    }
    if (!featureBranch) yield* capturePush(initial);
    return {
      selectBranch: Effect.fn("GitActionTarget.selectBranch")(function* (branch: string) {
        const details = yield* git.statusDetailsLocal(cwd, { includeDivergence: false });
        yield* requireCheckout(details, initial.branch);
        yield* requireFiles(details);
        // Settings that already exist for the new branch were not part of what the person confirmed.
        if (initialCheckout.allConfig.some((entry) => belongsToBranch(entry, branch)))
          return yield* changed;
        expectedBranch = branch;
        expectedConfig = configForBranch(initialCheckout.allConfig, branch);
        if (initial.branch && expectedConfig.includes("branch.autosetupmerge\nalways")) {
          expectedConfig = [
            ...expectedConfig,
            `branch.${branch}.remote\n.`,
            `branch.${branch}.merge\nrefs/heads/${initial.branch}`,
          ];
        }
      }),
      afterBranch: Effect.fn("GitActionTarget.afterBranch")(function* () {
        const details = yield* git.statusDetailsLocal(cwd, { includeDivergence: false });
        yield* requireCheckout(details, expectedBranch);
        yield* capturePush(details);
      }),
      onConfigWritten: (key: string, value: string) => {
        expectedConfig = [
          ...expectedConfig.filter((entry) => configKey(entry) !== key),
          `${key}\n${value}`,
        ];
      },
      verifyReview: Effect.fn("GitActionTarget.verifyReview")(function* (
        context: GitVcsDriver.GitPreparedCommitContext | null,
      ) {
        const selected = shownFiles.filter((file) => filePaths?.includes(file.path) ?? true);
        const groups = groupReviewEntries(
          selected.map((file) => file.path),
          context?.reviewedEntries ?? [],
        );
        if (
          !groups ||
          selected.some((file) => groups.get(file.path) !== file.revision.split(".")[2])
        )
          return yield* changed;
        if (context && !context.reviewedEntries) return yield* changed;
        if (!filePaths && context) {
          const tree = expected.reviewTree ?? selected[0]?.revision.split(".")[3];
          if (
            !tree ||
            context.stagedTree !== tree ||
            selected.some((file) => file.revision.split(".")[3] !== tree)
          )
            return yield* changed;
        }
      }),
      // `env` names the private index a commit staged into; without it the check reads the real one.
      beforeCommit: (branch: string | null, afterStaging = true) =>
        Effect.fn("GitActionTarget.beforeCommit")(function* (env?: NodeJS.ProcessEnv) {
          const details = yield* git.statusDetailsLocal(cwd, {
            includeDivergence: false,
            ...(env ? { env } : {}),
          });
          yield* requireCheckout(details, branch);
          yield* requireFiles(details, afterStaging);
        }),
      beforePush:
        (branch: string | null, headSha: string | undefined) =>
        (
          details: GitVcsDriver.GitStatusDetails,
          target: GitVcsDriver.GitCheckedPushTarget | null,
        ) =>
          Effect.gen(function* () {
            if (
              details.branch !== branch ||
              details.headSha !== (headSha ?? initial.headSha) ||
              pushRevision(target) !== pushRevision(expectedPush)
            )
              return yield* changed;
            const current = yield* git.statusDetailsLocal(cwd, { includeDivergence: false });
            yield* requireCheckout(current, branch, headSha);
          }),
      beforePullRequest:
        (branch: string | null, headSha: string | undefined) =>
        (details: GitVcsDriver.GitStatusDetails) =>
          Effect.gen(function* () {
            yield* requireCheckout(details, branch, headSha);
            if (
              pushRevision(yield* git.readCheckedPushTarget(cwd, details)) !==
              pushRevision(expectedPush)
            )
              return yield* changed;
            yield* requireCheckout(details, branch, headSha);
          }),
    };
  });

  return { readCheckout, readWorkingTreeRevisions, reviewWorkingTree, invalidateReview, confirm };
});
