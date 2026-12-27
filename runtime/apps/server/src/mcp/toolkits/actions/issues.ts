import { type EngineActionInput, PositiveInt } from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";
import * as S from "effect/Schema";
import { api, checkout, host, invalid, denied, type Thread, type Check } from "./github.ts";
import { ActionStore } from "./store.ts";

const User = S.Struct({ login: S.String });
const Issue = S.Struct({
  number: PositiveInt,
  title: S.String,
  state: S.Literals(["open", "closed"]),
  state_reason: S.optional(S.NullOr(S.String)),
  body: S.NullOr(S.String),
  user: S.NullOr(User),
  created_at: S.String,
  updated_at: S.String,
  closed_at: S.NullOr(S.String),
  comments: S.Int,
  labels: S.Array(S.Struct({ name: S.String })),
  assignees: S.Array(User),
  pull_request: S.optional(S.Unknown),
});
const states = [
  { name: "open", category: "open", closeReason: null },
  { name: "closed", category: "closed", closeReason: "completed" },
  { name: "not_planned", category: "closed", closeReason: "not_planned" },
] as const;
type Project = Effect.Success<ReturnType<typeof checkout>>;
function ref({ repository: scope, projectId }: Project, key: string) {
  return {
    tracker: "github",
    host,
    scope,
    projectId,
    key,
    url: "https://github.com/" + scope + "/issues/" + key,
  };
}
function entry(project: Project, item: typeof Issue.Type) {
  const key = String(item.number);
  return {
    ...ref(project, key),
    displayKey: "#" + key,
    title: item.title,
    author: item.user?.login ?? null,
    state: { category: item.state, name: item.state, closeReason: item.state_reason ?? null },
    commentCount: item.comments,
    updatedAt: item.updated_at,
    assignees: item.assignees.map((u) => u.login),
    labels: item.labels.map((l) => l.name),
  };
}
export function keyOf(
  scope: string,
  { url, key }: { url?: string | undefined; key?: string | undefined },
) {
  const match =
    url === undefined
      ? undefined
      : /^https:\/\/github\.com\/([A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+)\/issues\/([1-9][0-9]{0,9})\/?$/iu.exec(
          url,
        );
  if (url !== undefined && match?.[1]?.toLowerCase() !== scope.toLowerCase()) return;
  const number = key?.replace(/^#/u, "") ?? match?.[2];
  return number && /^[1-9][0-9]{0,9}$/u.test(number) && (!match || match[2] === number)
    ? number
    : undefined;
}
const target = Effect.fn("EngineActions.issueTarget")(function* (
  input: EngineActionInput<"link_issue">,
  thread: Thread,
) {
  const project = yield* checkout(thread, input);
  const key = keyOf(project.repository, input);
  if (!key) return yield* invalid("Pass an issue key or its GitHub URL in this project.");
  const path = "repos/" + project.repository + "/issues/" + key;
  return { project, key, path, result: ref(project, key) };
});
const get = Effect.fn("EngineActions.getIssue")(function* (path: string) {
  const item = yield* api(path, Issue);
  if (item.pull_request !== undefined)
    return yield* invalid("Use the pull request tools for a PR.");
  return item;
});

export const list = Effect.fn("EngineActions.listIssues")(function* (
  input: EngineActionInput<"list_issues">,
  thread: Thread,
) {
  const project = yield* checkout(thread, input);
  const cursor = input.cursors?.[thread.projectId] ?? "1";
  if (!/^[1-9][0-9]{0,2}$/u.test(cursor)) return yield* invalid("Invalid issue cursor.");
  const limit = input.limit ?? 30;
  // 검색 한정자를 허용하면 repo 제한을 바꿀 수 있다.
  if (input.query && /[:"]|\b(?:OR|NOT|AND)\b/iu.test(input.query))
    return yield* invalid("Use plain search terms.");
  const q = [
    "repo:" + project.repository,
    "is:issue",
    input.state === "all" ? "" : "is:" + (input.state ?? "open"),
    input.query ?? "",
  ]
    .join(" ")
    .trim();
  const page = yield* api(
    "search/issues?q=" +
      encodeURIComponent(q) +
      "&sort=updated&order=desc&per_page=" +
      limit +
      "&page=" +
      cursor,
    S.Struct({ items: S.Array(Issue), total_count: S.Int, incomplete_results: S.Boolean }),
  );
  const more = Number(cursor) * limit < Math.min(1000, page.total_count);
  return {
    issues: page.items.filter((i) => i.pull_request === undefined).map((i) => entry(project, i)),
    nextCursors: more ? { [thread.projectId]: String(Number(cursor) + 1) } : {},
    errors: page.incomplete_results
      ? [{ projectId: thread.projectId, message: "Search results are incomplete." }]
      : [],
  };
});

export const read = Effect.fn("EngineActions.readIssue")(function* (
  input: EngineActionInput<"read_issue">,
  thread: Thread,
) {
  const { project, path, key } = yield* target(input, thread);
  const item = yield* get(path);
  const [owner, name] = project.repository.split("/");
  const query =
    "query($owner:String!,$name:String!,$number:Int!){repository(owner:$owner,name:$name){viewerPermission issue(number:$number){comments(last:30){nodes{id body createdAt author{login}}} closedByPullRequestsReferences(first:30,includeClosedPrs:true){nodes{title url state}}}}}";
  const result = yield* api(
    "graphql",
    S.Struct({
      data: S.Struct({
        repository: S.Struct({
          viewerPermission: S.NullOr(S.String),
          issue: S.Struct({
            comments: S.Struct({
              nodes: S.Array(
                S.Struct({
                  id: S.String,
                  body: S.String,
                  createdAt: S.String,
                  author: S.NullOr(User),
                }),
              ),
            }),
            closedByPullRequestsReferences: S.Struct({
              nodes: S.Array(S.Struct({ title: S.String, url: S.String, state: S.String })),
            }),
          }),
        }),
      }),
    }),
    "POST",
    { query, variables: { owner, name, number: Number(key) } },
  );
  const { issue, viewerPermission } = result.data.repository;
  const comments = issue.comments.nodes.map((c) => ({ ...c, author: c.author?.login ?? null }));
  return {
    ...entry(project, item),
    body: item.body ?? "",
    createdAt: item.created_at,
    closedAt: item.closed_at,
    comments,
    commentsTruncated: item.comments > comments.length,
    states,
    writable: ["ADMIN", "MAINTAIN", "WRITE", "TRIAGE"].includes(viewerPermission ?? ""),
    capabilities: {
      assignees: true,
      comment: true,
      create: true,
      edit: false,
      events: false,
      labels: true,
      linkedPullRequests: true,
      reactions: false,
      search: true,
      templates: false,
      internalComments: false,
    },
    linkedPullRequests: issue.closedByPullRequestsReferences.nodes.map((pr) => ({
      ...pr,
      state: pr.state.toLowerCase(),
      closesIssue: true,
    })),
  };
});

export const create = Effect.fn("EngineActions.createIssue")(function* (
  input: EngineActionInput<"create_issue">,
  thread: Thread,
  check: Check,
) {
  const project = yield* checkout(thread, input);
  const { title, body, labels, assignees } = input;
  yield* check;
  const { number } = yield* api(
    "repos/" + project.repository + "/issues",
    S.Struct({ number: PositiveInt }),
    "POST",
    { title, body, labels, assignees },
  );
  return { ...ref(project, String(number)), displayKey: "#" + number };
});

export const comment = Effect.fn("EngineActions.commentIssue")(function* (
  input: EngineActionInput<"comment_on_issue">,
  thread: Thread,
  check: Check,
) {
  if (input.audience === "internal" || !input.body.trim())
    return yield* denied("GitHub requires a non-empty public comment.");
  const { path, result } = yield* target(input, thread);
  yield* get(path);
  yield* check;
  yield* api(path + "/comments", S.Struct({ id: S.Number }), "POST", { body: input.body });
  return result;
});

export const setState = Effect.fn("EngineActions.setIssueState")(function* (
  input: EngineActionInput<"set_issue_state">,
  thread: Thread,
  check: Check,
) {
  const state = states.find((s) => s.name === input.state.toLowerCase());
  if (!state) return yield* invalid("Use a state from read_issue.");
  const { path, result } = yield* target(input, thread);
  yield* get(path);
  yield* check;
  yield* api(path, Issue, "PATCH", {
    state: state.category,
    state_reason: state.closeReason ?? "reopened",
  });
  return result;
});

export const link = Effect.fn("EngineActions.linkIssue")(function* (
  input: EngineActionInput<"link_issue">,
  thread: Thread,
  check: Check,
) {
  const { path, result } = yield* target(input, thread);
  const { title } = yield* get(path);
  const store = yield* ActionStore;
  const { scope, key } = result;
  return yield* store.transaction(thread, (state) =>
    Effect.gen(function* () {
      const alreadyLinked = state.links.some((l) => l.scope === scope && l.key === key);
      yield* check;
      return {
        state: {
          ...state,
          links: [
            ...state.links.filter((l) => l.scope !== scope || l.key !== key),
            { scope, key, title },
          ],
        },
        result: { ...result, alreadyLinked },
      };
    }),
  );
});

export const unlink = Effect.fn("EngineActions.unlinkIssue")(function* (
  input: EngineActionInput<"unlink_issue">,
  thread: Thread,
  check: Check,
) {
  const { result } = yield* target(input, thread);
  const store = yield* ActionStore;
  return yield* store.transaction(thread, (state) =>
    Effect.gen(function* () {
      const links = state.links.filter((l) => l.scope !== result.scope || l.key !== result.key);
      yield* check;
      return {
        state: { ...state, links },
        result: { ...result, wasLinked: links.length !== state.links.length },
      };
    }),
  );
});

export const linked = Effect.fn("EngineActions.linkedIssues")(function* (
  input: EngineActionInput<"list_thread_issues">,
  thread: Thread,
) {
  const project = yield* checkout(thread, input);
  const store = yield* ActionStore;
  return yield* store.transaction(thread, (state) =>
    Effect.succeed({
      result: {
        issues: state.links
          .filter((l) => l.scope === project.repository)
          .map((l) => ({
            ...ref(project, l.key),
            displayKey: "#" + l.key,
            title: l.title,
            source: "agent" as const,
          })),
      },
    }),
  );
});
