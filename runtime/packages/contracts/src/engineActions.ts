import * as S from "effect/Schema";
import {
  EnvironmentId,
  PositiveInt,
  ProjectId,
  ThreadId,
  TrimmedNonEmptyString,
} from "./baseSchemas.ts";
import {
  PullRequestInvolvement,
  PullRequestListState,
  PullRequestMergeMethod,
  PullRequestReviewVerdict,
  PullRequestState,
  PullRequestCheck,
  PullRequestReviewDecision,
  PullRequestChecksState,
  PullRequestMergeability,
} from "./pullRequest.ts";

const text = TrimmedNonEmptyString.check(S.isMaxLength(256));
const body = S.String.check(S.isMaxLength(65536));
const title = TrimmedNonEmptyString.check(S.isMaxLength(512));
const opt = S.optional;
const nullable = S.NullOr(S.String);
const names = S.Array(text).check(S.isMinLength(1), S.isMaxLength(25));
const limit = opt(PositiveInt.check(S.isLessThanOrEqualTo(100)));
const local = { environmentId: opt(EnvironmentId) };
const pr = { ...local, repository: opt(text), number: opt(PositiveInt) };
const sha = S.String.check(S.isPattern(/^[a-f0-9]{40}$/u));
const cursor = opt(TrimmedNonEmptyString.check(S.isMaxLength(4096)));
const check = opt(text);
const project = { projectId: opt(ProjectId) };
const issue = { ...project, key: opt(text), url: opt(title) };
const link = { ...issue, threadId: opt(ThreadId) };
const config = { ...local, ...project };
const key = opt(text);

export const EngineActions = {
  pull_request_list: S.Struct({
    ...local,
    state: opt(PullRequestListState),
    involvement: opt(PullRequestInvolvement),
    query: opt(text),
    limit,
    cursor,
  }),
  pull_request_read: S.Struct({
    ...pr,
    include: opt(
      S.Array(S.Literals(["body", "checks", "threads", "comments", "diff"])).check(
        S.isMaxLength(5),
      ),
    ),
    includeResolved: opt(S.Boolean),
    cursor,
  }),
  pull_request_create: S.Struct({
    ...local,
    title,
    body,
    base: opt(text),
    draft: opt(S.Boolean),
    private: opt(S.Boolean),
    labels: opt(names),
  }),
  pull_request_update: S.Struct({
    ...pr,
    title: opt(title),
    body: opt(body),
    state: opt(S.Literals(["open", "closed"])),
    ready: opt(S.Boolean),
    addLabels: opt(names),
    removeLabels: opt(names),
    requestReviewers: opt(names),
  }),
  pull_request_respond: S.Struct({
    ...pr,
    body: opt(body),
    reviewThreadId: opt(text),
    resolved: opt(S.Boolean),
  }),
  pull_request_review: S.Struct({
    ...pr,
    verdict: PullRequestReviewVerdict,
    expectedHeadSha: opt(sha),
    body: opt(body),
    comments: opt(
      S.Array(
        S.Struct({
          body,
          path: TrimmedNonEmptyString.check(S.isMaxLength(1024)),
          line: PositiveInt,
          startLine: opt(PositiveInt),
          side: opt(S.Literals(["new", "old"])),
        }),
      ).check(S.isMaxLength(50)),
    ),
  }),
  pull_request_merge: S.Struct({
    ...pr,
    expectedHeadSha: sha,
    method: opt(PullRequestMergeMethod),
    auto: opt(S.Boolean),
    stack: opt(S.Boolean),
  }),
  ci_logs: S.Struct({
    ...pr,
    check,
    tailLines: opt(PositiveInt.check(S.isLessThanOrEqualTo(2000))),
  }),
  ci_rerun: S.Struct({ ...pr, check }),
  list_issues: S.Struct({
    ...project,
    state: opt(S.Literals(["open", "closed", "all"])),
    query: opt(text),
    limit,
    cursors: opt(S.Record(S.String, text)),
  }),
  read_issue: S.Struct(issue),
  create_issue: S.Struct({
    ...project,
    title,
    body: opt(body),
    scope: opt(text),
    labels: opt(S.Array(text).check(S.isMaxLength(50))),
    assignees: opt(S.Array(text).check(S.isMaxLength(25))),
  }),
  comment_on_issue: S.Struct({ ...issue, body, audience: opt(S.Literals(["internal", "public"])) }),
  set_issue_state: S.Struct({ ...issue, state: text }),
  link_issue: S.Struct(link),
  unlink_issue: S.Struct(link),
  list_thread_issues: S.Struct({ threadId: opt(ThreadId) }),
  engine_mcp_servers_read: S.Struct(config),
  engine_mcp_server_update: S.Struct({
    ...config,
    name: text,
    server: S.NullOr(S.Record(S.String, S.Json)),
  }),
  engine_workflow: S.Struct({
    action: S.Literals([
      "list",
      "read",
      "questions",
      "hooks",
      "store",
      "start",
      "signal",
      "resume",
      "cancel",
      "withdraw",
      "store_set",
      "store_delete",
    ]),
    workflow: key,
    input: opt(S.Json),
    idempotencyKey: key,
    runId: key,
    status: key,
    tag: key,
    subject: opt(title),
    kind: key,
    wait: key,
    key,
    channel: key,
    value: opt(S.Json),
    signalId: key,
    reason: opt(title),
    limit,
    before: key,
  }),
} as const;

export type EngineAction = keyof typeof EngineActions;
export type EngineActionInput<K extends EngineAction> = (typeof EngineActions)[K]["Type"];

const ref = { host: S.String, repository: S.String, number: PositiveInt, url: S.String };
const summary = {
  number: PositiveInt,
  url: S.String,
  title: S.String,
  author: nullable,
  headBranch: S.String,
  baseBranch: S.String,
  isDraft: S.Boolean,
  state: PullRequestState,
};
const comment = { author: nullable, body: S.String, createdAt: S.String };
const ci = { name: S.String, url: nullable, detail: nullable };
const issueRef = {
  host: S.String,
  scope: S.String,
  projectId: ProjectId,
  key: S.String,
  url: S.String,
  tracker: S.String,
};
const issueLabel = { ...issueRef, displayKey: S.String, title: S.String };
const state = S.Struct({
  category: S.Literals(["open", "closed"]),
  name: S.String,
  closeReason: nullable,
});
const entry = {
  ...issueLabel,
  author: nullable,
  state,
  updatedAt: S.String,
  commentCount: S.Number,
  assignees: S.Array(S.String),
  labels: S.Array(S.String),
};
const servers = S.Struct({ servers: S.Record(S.String, S.Struct({ enabled: S.Boolean })) });
export const EngineActionResults = {
  pull_request_list: S.Struct({
    pullRequests: S.Array(
      S.Struct({
        ...summary,
        updatedAt: S.String,
        checksState: S.NullOr(PullRequestChecksState),
        reviewDecision: S.NullOr(PullRequestReviewDecision),
      }),
    ),
    nextCursor: nullable,
    truncated: S.Boolean,
  }),
  pull_request_read: S.Struct({
    ...ref,
    ...summary,
    headSha: nullable,
    mergeability: PullRequestMergeability,
    behindBy: S.NullOr(S.Number),
    autoMergeEnabled: S.NullOr(S.Boolean),
    body: opt(S.String),
    checks: S.Struct({
      failed: S.Array(S.String),
      passed: S.Number,
      pending: S.Number,
      incomplete: opt(S.Boolean),
    }),
    checkRuns: opt(S.Array(PullRequestCheck)),
    unresolvedThreads: S.Number,
    unresolvedThreadsTruncated: opt(S.Boolean),
    conversation: opt(
      S.Struct({
        nextCursor: nullable,
        truncated: S.Boolean,
        comments: opt(
          S.Array(
            S.Struct({
              ...comment,
              id: S.String,
              kind: S.String,
              path: nullable,
              reviewState: nullable,
            }),
          ),
        ),
        reviewThreads: opt(
          S.Array(
            S.Struct({
              id: S.String,
              isResolved: S.Boolean,
              isOutdated: S.Boolean,
              line: S.NullOr(S.Number),
              path: S.String,
              moreComments: S.Boolean,
              comments: S.Array(S.Struct(comment)),
            }),
          ),
        ),
      }),
    ),
    diff: opt(S.Struct({ patch: S.String, nextCursor: nullable, truncated: S.Boolean })),
  }),
  pull_request_create: S.Struct({ ...ref, created: S.Boolean, next: opt(S.String) }),
  pull_request_update: S.Struct(ref),
  pull_request_review: S.Struct(ref),
  pull_request_respond: S.Struct({ ...ref, replied: S.Boolean, resolved: S.NullOr(S.Boolean) }),
  pull_request_merge: S.Struct({ ...ref, state: PullRequestState }),
  ci_logs: S.Struct({
    ...ref,
    checks: S.Array(S.Struct({ ...ci, log: nullable, truncated: S.Boolean })),
  }),
  ci_rerun: S.Struct({ ...ref, checks: S.Array(S.Struct({ ...ci, rerun: S.Boolean })) }),
  list_issues: S.Struct({
    issues: S.Array(S.Struct(entry)),
    nextCursors: S.Record(S.String, S.String),
    errors: S.Array(S.Struct({ message: S.String, projectId: ProjectId })),
  }),
  read_issue: S.Struct({
    ...entry,
    body: S.String,
    createdAt: S.String,
    closedAt: nullable,
    comments: S.Array(S.Struct({ ...comment, id: S.String })),
    commentsTruncated: S.Boolean,
    states: S.Array(state),
    writable: S.Boolean,
    capabilities: S.Record(S.String, S.Boolean),
    linkedPullRequests: S.Array(
      S.Struct({ closesIssue: S.Boolean, state: S.String, title: S.String, url: S.String }),
    ),
  }),
  create_issue: S.Struct({ ...issueRef, displayKey: S.String }),
  comment_on_issue: S.Struct(issueRef),
  set_issue_state: S.Struct(issueRef),
  link_issue: S.Struct({ ...issueRef, alreadyLinked: S.Boolean }),
  unlink_issue: S.Struct({ ...issueRef, wasLinked: S.Boolean }),
  list_thread_issues: S.Struct({
    issues: S.Array(S.Struct({ ...issueLabel, source: S.Literal("agent") })),
  }),
  engine_mcp_servers_read: servers,
  engine_mcp_server_update: servers,
  engine_workflow: S.Record(S.String, S.Json),
} satisfies Record<EngineAction, S.Top>;
