import {
  CommandId,
  PullRequestListCursors,
  type EngineActionInput,
  type PullRequestCheck,
  type PullRequestListEntry,
  type PullRequestDetail,
} from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";
import * as SecureRandom from "effect/crypto/SecureRandom";
import * as S from "effect/Schema";
import { PullRequestService } from "../../../pullRequest/PullRequestService.ts";
import { OrchestratorV2 } from "../../../orchestration-v2/Orchestrator.ts";
import {
  api,
  encode,
  branchName,
  branchPR,
  checkout,
  cli,
  denied,
  host,
  identity,
  invalid,
  resolvePR,
  unavailable,
  type Check,
  type Thread,
} from "./github.ts";

const summary = ({
  number,
  title,
  url,
  author,
  headBranch,
  baseBranch,
  state,
  isDraft,
}: PullRequestListEntry | PullRequestDetail) => ({
  number,
  title,
  url,
  author: author?.login ?? null,
  headBranch,
  baseBranch,
  state,
  isDraft,
});

export const list = Effect.fn("EngineActions.listPR")(function* (
  input: EngineActionInput<"pull_request_list">,
  thread: Thread,
) {
  const { projectId, repository } = yield* checkout(thread, {});
  const service = yield* PullRequestService;
  const cursors = input.cursor
    ? yield* S.decodeEffect(S.fromJsonString(PullRequestListCursors))(input.cursor).pipe(
        Effect.mapError(() => invalid("Invalid PR cursor.")),
      )
    : undefined;
  const page = yield* service
    .list({
      projectId,
      host,
      state: input.state ?? "open",
      involvement: input.involvement ?? "all",
      limit: input.limit ?? 30,
      ...(input.query ? { query: input.query } : {}),
      ...(cursors ? { cursors } : {}),
    })
    .pipe(Effect.mapError(unavailable));
  if (page.errors.length) return yield* unavailable();
  return {
    pullRequests: page.entries
      .filter((e) => e.repository.toLowerCase() === repository.toLowerCase())
      .map((e) => ({
        ...summary(e),
        updatedAt: e.updatedAt,
        checksState: e.checksState ?? null,
        reviewDecision: e.reviewDecision ?? null,
      })),
    nextCursor: Object.keys(page.nextCursors).length ? yield* encode(page.nextCursors) : null,
    truncated: page.truncated,
  };
});

const failed = (c: PullRequestCheck) =>
  ["failure", "cancelled", "action-required"].includes(c.status);
export const read = Effect.fn("EngineActions.readPR")(function* (
  input: EngineActionInput<"pull_request_read">,
  thread: Thread,
) {
  const { ref } = yield* resolvePR(thread, input);
  const service = yield* PullRequestService;
  const [pr, activity, checks] = yield* Effect.all(
    [service.detail(ref), service.activity(ref), service.checks(ref)],
    { concurrency: 3 },
  ).pipe(Effect.mapError(unavailable));
  const runs = checks?.checks ?? pr.checks;
  const include = input.include ?? [];
  const open = activity.reviewThreads.filter((t) => !t.isResolved);
  const diff = include.includes("diff")
    ? yield* service
        .diff({ ...ref, ...(input.cursor ? { cursor: input.cursor } : {}) })
        .pipe(Effect.mapError(unavailable))
    : undefined;
  return {
    ...summary(pr),
    host,
    repository: ref.repository,
    headSha: pr.headSha ?? null,
    mergeability: pr.mergeability,
    behindBy: pr.behindBy ?? null,
    autoMergeEnabled: pr.autoMergeEnabled ?? null,
    checks: {
      failed: runs.filter(failed).map((c) => c.name),
      passed: runs.filter((c) => c.status === "success").length,
      pending: runs.filter((c) => c.status === "pending").length,
      incomplete: runs.some((c) => c.placeholder),
    },
    unresolvedThreads: open.length,
    unresolvedThreadsTruncated: activity.reviewThreadsTruncated ?? false,
    ...(include.includes("body") ? { body: pr.body } : {}),
    ...(include.includes("checks") ? { checkRuns: runs } : {}),
    ...(diff ? { diff } : {}),
    ...(include.includes("threads") || include.includes("comments")
      ? {
          conversation: {
            nextCursor: null,
            truncated: activity.commentsTruncated || !!activity.reviewThreadsTruncated,
            ...(include.includes("comments")
              ? {
                  comments: activity.comments.map(
                    ({ id, kind, author, body, createdAt, path, reviewState }) => ({
                      id,
                      kind,
                      author: author?.login ?? null,
                      body,
                      createdAt,
                      path,
                      reviewState,
                    }),
                  ),
                }
              : {}),
            ...(include.includes("threads")
              ? {
                  reviewThreads: (input.includeResolved ? activity.reviewThreads : open).map(
                    (t) => ({
                      id: t.id,
                      isResolved: t.isResolved,
                      isOutdated: t.isOutdated,
                      line: t.line,
                      path: t.path,
                      moreComments: !!t.nextCommentsCursor,
                      comments: t.comments.map(({ author, body, createdAt }) => ({
                        author: author?.login ?? null,
                        body,
                        createdAt,
                      })),
                    }),
                  ),
                }
              : {}),
          },
        }
      : {}),
  };
});

export const update = Effect.fn("EngineActions.updatePR")(function* (
  input: EngineActionInput<"pull_request_update">,
  thread: Thread,
  check: Check,
) {
  const { ref, result } = yield* resolvePR(thread, input);
  const service = yield* PullRequestService;
  const { title, body, state, ready, addLabels, removeLabels, requestReviewers } = input;
  if (
    [title, body, state, ready, addLabels, removeLabels, requestReviewers].every(
      (v) => v === undefined,
    )
  )
    return yield* invalid("Specify a change.");
  if (addLabels?.some((label) => removeLabels?.includes(label)))
    return yield* invalid("A label cannot be added and removed together.");
  const reviewers = yield* Effect.forEach(requestReviewers ?? [], (login) =>
    Effect.gen(function* () {
      const { candidates } = yield* service
        .reviewerCandidates({ ...ref, query: login })
        .pipe(Effect.mapError(unavailable));
      const matched = candidates.find(
        (c) =>
          c.login.toLowerCase() === login.toLowerCase() &&
          c.kind === (login.includes("/") ? "team" : "user"),
      );
      if (!matched) return yield* invalid("Unknown reviewer.");
      return { id: matched.id, kind: matched.kind };
    }),
  );
  if (title !== undefined || body !== undefined) {
    yield* check;
    yield* service
      .update({ ...ref, ...(title ? { title } : {}), ...(body === undefined ? {} : { body }) })
      .pipe(Effect.mapError(unavailable));
  }
  for (const [labels, applied] of [
    [addLabels, true],
    [removeLabels, false],
  ] as const) {
    if (!labels) continue;
    yield* check;
    yield* service.setLabels({ ...ref, labels, applied }).pipe(Effect.mapError(unavailable));
  }
  if (reviewers.length) {
    yield* check;
    yield* service
      .requestReviewers({ ...ref, reviewers, requested: true })
      .pipe(Effect.mapError(unavailable));
  }
  if (state) {
    yield* check;
    yield* service
      .runAction({ ...ref, action: state === "open" ? "reopen" : "close" })
      .pipe(Effect.mapError(unavailable));
  }
  if (ready !== undefined) {
    yield* check;
    yield* service
      .runAction({ ...ref, action: ready ? "ready" : "draft" })
      .pipe(Effect.mapError(unavailable));
  }
  return result;
});

export const respond = Effect.fn("EngineActions.respondPR")(function* (
  input: EngineActionInput<"pull_request_respond">,
  thread: Thread,
  check: Check,
) {
  const { body, reviewThreadId: threadId, resolved } = input;
  if ((!body?.trim() && resolved === undefined) || (!threadId && resolved !== undefined))
    return yield* invalid("Specify a comment or review thread resolution.");
  const { ref, result } = yield* resolvePR(thread, input);
  const service = yield* PullRequestService;
  if (threadId) {
    const activity = yield* service.activity(ref).pipe(Effect.mapError(unavailable));
    if (!activity.reviewThreads.some((t) => t.id === threadId))
      return yield* invalid("Unknown review thread on this pull request.");
  }
  if (body?.trim()) {
    yield* check;
    yield* (
      threadId
        ? service.replyToThread({ ...ref, threadId, body })
        : service.comment({ ...ref, body })
    ).pipe(Effect.mapError(unavailable));
  }
  if (threadId && resolved !== undefined) {
    yield* check;
    yield* service
      .setThreadResolution({ ...ref, threadId, resolved })
      .pipe(Effect.mapError(unavailable));
  }
  return { ...result, replied: !!body?.trim(), resolved: resolved ?? null };
});

export function validReviewPath(path: string) {
  return (
    !/[\\:\u0000-\u001f\u007f]/u.test(path) &&
    path.split("/").every((part) => part !== "" && part !== "." && part !== "..")
  );
}
export const review = Effect.fn("EngineActions.reviewPR")(function* (
  input: EngineActionInput<"pull_request_review">,
  thread: Thread,
  check: Check,
) {
  // MCP의 계정과 실제 작성 에이전트의 독립성을 증명할 수 없다.
  if (input.verdict === "approve")
    return yield* denied("An independent reviewer must approve outside MCP.");
  if (!input.body?.trim() && !input.comments?.length)
    return yield* invalid("Provide review text or line comments.");
  const comments = yield* Effect.forEach(input.comments ?? [], (item) =>
    Effect.gen(function* () {
      if (!item.body.trim() || !validReviewPath(item.path) || (item.startLine ?? 1) > item.line)
        return yield* invalid("Invalid review path, range or body.");
      const at = (line: number) =>
        item.side === "old"
          ? { kind: "deleted" as const, oldLine: line }
          : { kind: "added" as const, newLine: line };
      return {
        body: item.body,
        path: item.path,
        position: at(item.line),
        ...(item.startLine && item.startLine !== item.line
          ? { startPosition: at(item.startLine) }
          : {}),
      };
    }),
  );
  const { ref, result } = yield* resolvePR(thread, input);
  const service = yield* PullRequestService;
  if (
    input.expectedHeadSha &&
    (yield* service.detail(ref).pipe(Effect.mapError(unavailable))).headSha !==
      input.expectedHeadSha
  )
    return yield* denied("The pull request head changed.");
  yield* check;
  yield* service
    .submitReview({ ...ref, verdict: input.verdict, body: input.body ?? "", comments })
    .pipe(Effect.mapError(unavailable));
  return result;
});

export const merge = Effect.fn("EngineActions.mergeGate")(function* (
  input: EngineActionInput<"pull_request_merge">,
  thread: Thread,
) {
  if (input.auto || input.stack || input.method === "rebase" || input.method === "fast-forward")
    return yield* denied("This merge method is unavailable through MCP.");
  const { ref } = yield* resolvePR(thread, input);
  const service = yield* PullRequestService;
  const pr = yield* service.detail(ref).pipe(Effect.mapError(unavailable));
  if (
    pr.headSha !== input.expectedHeadSha ||
    pr.state !== "open" ||
    pr.isDraft ||
    pr.mergeability !== "mergeable"
  )
    return yield* denied("Check the open pull request, current head and mergeability.");
  if (!pr.checks.length || pr.checks.some((c) => c.placeholder || c.status !== "success"))
    return yield* denied("All checks must pass on the current head.");
  return yield* denied(
    "MCP cannot merge. The designated operator must verify independent review on this head, open findings, CI and mergeability.",
  );
});

// 기존 브랜치와 새 브랜치 모두에 적용될 보호 규칙을 확인한다. 정보를 읽지 못하면 푸시하지 않는다.
const pushTarget = Effect.fn("EngineActions.pushTarget")(function* (
  repository: string,
  branch: string,
  requestedBase: string | undefined,
) {
  const path = "repos/" + repository;
  const { default_branch, full_name } = yield* api(
    path,
    S.Struct({ default_branch: S.String, full_name: S.String }),
  );
  if (
    full_name.toLowerCase() !== repository.toLowerCase() ||
    !branchName(default_branch) ||
    branch.toLowerCase() === default_branch.toLowerCase()
  )
    return yield* denied("Cannot push to a default branch or a different repository.");
  const [owner, name] = repository.split("/");
  const { data, errors } = yield* api(
    "graphql",
    S.Struct({
      errors: S.optional(S.Array(S.Unknown)),
      data: S.Struct({
        repository: S.Struct({
          dev: S.NullOr(S.Struct({ name: S.Literal("dev") })),
          rulesets: S.Struct({ totalCount: S.Int.check(S.isGreaterThanOrEqualTo(0)) }),
          ref: S.NullOr(S.Struct({ branchProtectionRule: S.NullOr(S.Struct({ id: S.String })) })),
          branchProtectionRules: S.Struct({
            pageInfo: S.Struct({ hasNextPage: S.Boolean }),
            nodes: S.Array(S.Struct({ pattern: S.String })),
          }),
        }),
      }),
    }),
    "POST",
    {
      query:
        'query($owner:String!,$name:String!,$ref:String!){repository(owner:$owner,name:$name){dev:ref(qualifiedName:"refs/heads/dev"){name} ref(qualifiedName:$ref){branchProtectionRule{id}} rulesets(first:1,includeParents:true){totalCount} branchProtectionRules(first:100){pageInfo{hasNextPage} nodes{pattern}}}}',
      variables: { owner, name, ref: "refs/heads/" + branch },
    },
  );
  const { ref, branchProtectionRules: classic } = data.repository;
  // 새 ref에는 적용된 규칙이 아직 없다. 패턴의 고정 접두사가 겹치면 보수적으로 거절한다.
  const potential =
    ref === null &&
    (classic.pageInfo.hasNextPage ||
      classic.nodes.some(({ pattern }) => {
        const wildcard = pattern.search(/[?*[\\]/u);
        return wildcard < 0 ? pattern === branch : branch.startsWith(pattern.slice(0, wildcard));
      }));
  if (errors?.length || ref?.branchProtectionRule || potential)
    return yield* denied("Cannot confirm this branch is unprotected.");
  // 규칙 세트가 없는 비공개 저장소에서도 규칙별 REST 조회는 요금제에 따라 403을 반환한다.
  if (data.repository.rulesets.totalCount > 0) {
    const rules = yield* api(
      path + "/rules/branches/" + encodeURIComponent(branch),
      S.Array(S.Unknown),
    );
    if (rules.length) return yield* denied("Cannot push to a protected branch.");
  }
  if (ref !== null) {
    const current = yield* api(
      path + "/branches/" + encodeURIComponent(branch),
      S.Struct({ name: S.String, protected: S.Boolean }),
    );
    if (current.name !== branch || current.protected)
      return yield* denied("Cannot push to a protected branch.");
  }
  const base = requestedBase ?? data.repository.dev?.name ?? default_branch;
  if (!branchName(base) || base.toLowerCase() === branch.toLowerCase())
    return yield* invalid("Choose a different base branch.");
  return base;
});

export const create = Effect.fn("EngineActions.createPR")(function* (
  input: EngineActionInput<"pull_request_create">,
  thread: Thread,
  check: Check,
) {
  const branch = thread.branch;
  if (
    input.private ||
    !branch ||
    !branchName(branch) ||
    /^(?:main|master|dev|stage\/.*|deploy\/.*)$/iu.test(branch) ||
    (input.base && !branchName(input.base))
  )
    return yield* denied(
      "Use a feature branch and a supported PR base. Private PRs are unavailable.",
    );
  const { repository, cwd } = yield* checkout(thread, {});
  const current = (yield* cli("git", ["branch", "--show-current"], cwd)).trim();
  if (current !== branch) return yield* denied("The checkout no longer matches this thread.");
  const previous = yield* branchPR(repository, branch);
  const base = yield* pushTarget(repository, branch, input.base);
  yield* check;
  yield* cli(
    "git",
    [
      "push",
      "--",
      "https://github.com/" + repository + ".git",
      "refs/heads/" + branch + ":refs/heads/" + branch,
    ],
    cwd,
  );
  yield* check;
  const number =
    previous ??
    (yield* api("repos/" + repository + "/pulls", S.Struct({ number: S.Int }), "POST", {
      head: branch,
      base,
      title: input.title,
      body: input.body,
      draft: input.draft ?? false,
    })).number;
  const result = identity(repository, number);
  const engine = yield* OrchestratorV2;
  const random = yield* SecureRandom.SecureRandom;
  yield* check;
  yield* engine
    .dispatch({
      type: "thread.pull-request.link",
      threadId: thread.id,
      commandId: CommandId.make(
        "server:mcp-pr-link:" + (yield* random.uuidV4().pipe(Effect.orDie)),
      ),
      ...result,
      source: "agent",
    })
    .pipe(Effect.mapError(unavailable));
  if (input.labels && !previous) {
    const service = yield* PullRequestService;
    yield* check;
    yield* service
      .setLabels({
        projectId: thread.projectId,
        repository,
        number,
        host,
        labels: input.labels,
        applied: true,
      })
      .pipe(Effect.mapError(unavailable));
  }
  return { ...result, created: previous === undefined };
});
