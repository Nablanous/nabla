import * as Queue from "effect/Queue";
import * as NodeServices from "@effect/platform-node/NodeServices";
import * as ServerConfig from "../../../config.ts";
import * as Fiber from "effect/Fiber";
import * as TestClock from "effect/testing/TestClock";
import { makeCiRerunApprovals } from "../../../auth/CiRerunApprovals.ts";
import { EnvironmentAuth } from "../../../auth/EnvironmentAuth.ts";
import * as SecureRandom from "effect/crypto/SecureRandom";
import type * as S from "effect/Schema";
import { expect, it } from "@effect/vitest";
import {
  EngineActions,
  SourceControlProviderKind,
  EnvironmentId,
  ProviderInstanceId,
  ThreadId,
  type EngineAction,
  type OrchestrationProjectShell,
  type PullRequestDetail,
  type PullRequestListEntry,
} from "@nabla-engine/contracts";
import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Stream from "effect/Stream";
import { Tool } from "effect/ai";
import { clientMayUse } from "../../McpToolExposure.ts";
import { McpInvocationContext, type McpInvocationScope } from "../../McpInvocationContext.ts";
import { HandlersLayer } from "../../McpToolAccess.ts";
import { liveThreadShell } from "../../McpToolAccess.testkit.ts";
import { ThreadManagementService } from "../../../orchestration-v2/ThreadManagementService.ts";
import { PullRequestService } from "../../../pullRequest/PullRequestService.ts";
import { ProjectService } from "../../../project/ProjectService.ts";
import { OrchestratorV2 } from "../../../orchestration-v2/Orchestrator.ts";
import {
  ProcessRunner,
  type ProcessRunInput,
  type ProcessRunOutput,
} from "../../../processRunner.ts";
import { NablaAgentDirectory } from "../../../nabla/NablaAgentDirectory.ts";
import { NablaControlPlane } from "../../../nabla/NablaControlPlane.ts";
import { ActionStore, layer as storeLayer } from "./store.ts";
import { ActionToolkit } from "./tools.ts";
import { layer } from "./handlers.ts";
import { EnvironmentToolkit } from "../environment/tools.ts";
import { ThreadToolkit } from "../thread/tools.ts";
import { OrchestratorToolkit } from "../orchestrator/tools.ts";
import { ProjectToolkit } from "../project/tools.ts";
import { PullRequestsToolkit } from "../pullRequests/tools.ts";
import { branchName, cliEnvironment, repositoryOf } from "./github.ts";
import { keyOf } from "./issues.ts";
import { validReviewPath } from "./pullRequests.ts";

const reads = [
  "pull_request_list",
  "pull_request_read",
  "read_issue",
  "list_issues",
  "list_thread_issues",
  "ci_logs",
  "engine_mcp_servers_read",
];
const writes = [
  "pull_request_create",
  "pull_request_update",
  "pull_request_respond",
  "pull_request_review",
  "pull_request_merge",
  "create_issue",
  "comment_on_issue",
  "set_issue_state",
  "link_issue",
  "unlink_issue",
  "ci_rerun",
  "engine_mcp_server_update",
  "engine_workflow",
];
const previous = [
  "orchestrator_capabilities",
  "delegate_task",
  "task_status",
  "task_cancel",
  "engine_workflow_stop",
  "engine_background_wait",
  "schedule_task",
  "list_scheduled_tasks",
  "delete_scheduled_task",
  "request_secret",
  "create_threads",
  "engine_thread_list",
  "engine_thread_read",
  "engine_thread_update",
  "engine_thread_send",
  "engine_thread_wait",
  "engine_thread_interrupt",
  "engine_environment_links",
  "engine_environment_link",
  "engine_environment_unlink",
  "engine_project_list",
  "engine_project_read",
  "engine_project_create",
  "engine_project_update",
  "engine_project_delete",
  "engine_project_clone",
  "engine_thread_launch",
  "engine_environment_read",
  "engine_environment_preferences_update",
  "engine_thread_organize",
  "engine_queue",
  "engine_pending_request",
  "engine_thread_configure",
  "engine_thread_transfer",
  "engine_thread_search",
  "run_scheduled_task_now",
  "link_pull_request",
  "link_pull_requests",
  "unlink_pull_request",
  "unlink_pull_requests",
  "list_thread_pull_requests",
  "watch_pull_request",
  "unwatch_pull_request",
  "write_pull_request_guides",
  "read_pull_request_guide",
];

it("matches the 65 reference actions, with no missing or duplicate tool", () => {
  const names = [
    OrchestratorToolkit,
    ProjectToolkit,
    EnvironmentToolkit,
    ThreadToolkit,
    PullRequestsToolkit,
    ActionToolkit,
  ].flatMap((toolkit) => Object.keys(toolkit.tools));
  expect(new Set(names).size).toBe(65);
  expect(names.toSorted()).toEqual([...previous, ...reads, ...writes].toSorted());
  expect(Object.keys(EngineActions).toSorted()).toEqual([...reads, ...writes].toSorted());
  for (const tool of Object.values(ActionToolkit.tools)) {
    expect(tool.description).not.toMatch(/squad/iu);
    expect(Context.get(tool.annotations, Tool.Readonly), tool.name).toBe(reads.includes(tool.name));
  }
});
const id = ThreadId.make("thread:local");
const local: McpInvocationScope = {
  thread: {
    threadId: id,
    providerSessionId: "provider",
    providerInstanceId: ProviderInstanceId.make("codex"),
  },
  client: undefined,
  capabilities: new Set(["orchestration", "pull-requests", "nabla"]),
  environmentId: EnvironmentId.make("here"),
  issuedAt: 1,
  requestNamespace: "local",
};
const outside = (
  relayed: boolean,
  access: "full-access" | "approval-required" | "read-only",
): McpInvocationScope => ({
  ...local,
  thread: undefined,
  client: { sessionId: "session", label: "app", access, relayed },
});

const delegated: McpInvocationScope = {
  ...local,
  thread: undefined,
  client: {
    sessionId: "remote-link",
    label: "remote",
    access: "approval-required",
    relayed: true,
    grant: {
      thread: id,
      operations: ["engine_workflow", "ci_rerun", "pull_request_review", "pull_request_merge"],
      deadline: Number.MAX_SAFE_INTEGER,
    },
  },
};

it("keeps all OAuth transports out of local actions and device surfaces", () => {
  for (const client of [
    outside(false, "read-only"),
    outside(false, "approval-required"),
    outside(false, "full-access"),
    outside(true, "read-only"),
    outside(true, "approval-required"),
    outside(true, "full-access"),
  ]) {
    for (const name of [
      ...reads,
      ...writes,
      "terminal_read",
      "browser_open",
      "preview_open",
      "engine_preview_list",
      "device_list",
    ]) {
      expect(clientMayUse(client, name), name).toBe(false);
    }
  }
  for (const name of [...reads, ...writes]) {
    expect(clientMayUse(local, name)).toBe(true);
    expect(clientMayUse({ ...local, capabilities: new Set(["nabla"]) }, name)).toBe(false);
  }
});

it("rejects arbitrary hosts, URL normalization, options and review path traversal", () => {
  expect(repositoryOf("git@github.com:org/repo.git")).toBe("org/repo");
  for (const url of [
    "https://github.com.evil.org/a/b",
    "https://github.com@127.0.0.1/a/b",
    "https://github.com/a/..",
    "file:///a/b",
    "-oProxyCommand=x",
  ])
    expect(repositoryOf(url)).toBeUndefined();
  for (const url of [
    "http://127.0.0.1",
    "https://github.com/org/other/issues/1",
    "https://github.com/org/repo/issues/1?x",
    "https://github.com/org/repo/issues/../1",
  ])
    expect(keyOf("org/repo", { url })).toBeUndefined();
  expect(
    keyOf("org/repo", { url: "https://github.com/org/repo/issues/1", key: "2" }),
  ).toBeUndefined();
  expect(keyOf("org/repo", { key: "#12" })).toBe("12");
  for (const ref of ["--force", "../x", "a;b", "$(cmd)", "a b", "a:dev", "x\n"])
    expect(branchName(ref)).toBe(false);
  for (const path of ["a/../b", "/etc/x", "C:/x", "a\\b", "a\0x"])
    expect(validReviewPath(path)).toBe(false);
});

it("limits GitHub subprocesses to runtime paths and fixed transport controls", () => {
  expect(
    cliEnvironment({
      PATH: "bin",
      GH_HOST: "elsewhere",
      GIT_SSH_COMMAND: "other",
      PRIVATE_DATA: "private",
    }),
  ).toEqual({
    PATH: "bin",
    GH_HOST: "github.com",
    GIT_ALLOW_PROTOCOL: "https",
    GIT_TERMINAL_PROMPT: "0",
    GH_PROMPT_DISABLED: "1",
  });
});
const examples = {
  ci_logs: {},
  ci_rerun: {},
  pull_request_list: {},
  pull_request_read: {},
  pull_request_merge: { expectedHeadSha: "a".repeat(40), auto: true },
  pull_request_review: { verdict: "approve", expectedHeadSha: "a".repeat(40) },
  pull_request_respond: { body: "hello" },
  pull_request_update: { title: "next" },
  pull_request_create: { title: "title", body: "body" },
  list_issues: {},
  read_issue: { key: "1" },
  create_issue: { title: "title" },
  set_issue_state: { key: "1", state: "open" },
  comment_on_issue: { key: "1", body: "hello" },
  link_issue: { key: "1" },
  unlink_issue: { key: "1" },
  list_thread_issues: {},
  engine_mcp_servers_read: {},
  engine_mcp_server_update: { name: "bad", server: { enabled: true } },
  engine_workflow: { action: "start", workflow: "test", input: "task", idempotencyKey: "one" },
} as const;
const testServer = (
  mode: "full-access" | "approval-required" | "auto" | "auto-accept-edits" | "linked" | "plan",
  branch: string | null = null,
) =>
  Layer.mergeAll(
    Layer.mock(ThreadManagementService)({
      getThreadShell: () =>
        Effect.succeed({
          ...liveThreadShell(id, {
            runtimeMode: mode === "linked" || mode === "plan" ? "full-access" : mode,
            interactionMode: mode === "plan" ? "plan" : "default",
          }),
          branch,
          ...(mode === "linked"
            ? { linkOrigin: { sessionId: "other", label: "Other", access: "full-access" as const } }
            : {}),
        }),
    }),
    Layer.mock(PullRequestService)({}),
    Layer.mock(ProjectService)({}),
    Layer.mock(OrchestratorV2)({}),
    Layer.mock(ProcessRunner)({}),
    Layer.mock(EnvironmentAuth)({}),
    Layer.mock(NablaAgentDirectory)({}),
    Layer.mock(NablaControlPlane)({}),
    Layer.mock(ActionStore)({}),
    Layer.succeed(
      SecureRandom.SecureRandom,
      SecureRandom.make((size) => new Uint8Array(size)),
    ),
  );
const invoke = Effect.fn("testActions.invoke")(function* <K extends EngineAction>(
  name: K,
  input: S.Json,
) {
  const built = yield* ActionToolkit;
  const chunks = yield* built.handle(name, input).pipe(Stream.unwrap, Stream.runCollect);
  return chunks.at(-1)!.result;
});
const provide = HandlersLayer.layer(layer);
const names = Object.keys(examples) as EngineAction[];

it.effect("blocks direct calls even when an outside client skips discovery", () =>
  Effect.gen(function* () {
    for (const name of names) {
      for (const scope of [
        outside(true, "approval-required"),
        outside(false, "read-only"),
        outside(false, "full-access"),
        local,
      ]) {
        const result = yield* invoke(name, examples[name]).pipe(
          Effect.provideService(McpInvocationContext, scope),
        );
        expect(result, name).toMatchObject({ code: "capability_denied" });
      }
    }
  }).pipe(Effect.provide(provide.pipe(Layer.provideMerge(testServer("linked"))))),
);

it.effect.each(["approval-required", "auto-accept-edits", "auto", "plan"] as const)(
  "blocks all 20 actions including reads at %s before I/O",
  (mode) =>
    Effect.gen(function* () {
      expect(yield* invoke("engine_workflow", { action: "list" })).toMatchObject({
        code: "capability_denied",
      });
      for (const name of names) {
        expect(yield* invoke(name, examples[name]), name).toMatchObject({
          code: "capability_denied",
        });
      }
    }).pipe(
      Effect.provide(provide.pipe(Layer.provideMerge(testServer(mode)))),
      Effect.provideService(McpInvocationContext, local),
    ),
);

it.effect(
  "cannot mint an approval, enqueue a merge, or inject a new MCP server at full access",
  () =>
    Effect.gen(function* () {
      expect(yield* invoke("pull_request_review", examples.pull_request_review)).toMatchObject({
        code: "capability_denied",
      });
      expect(yield* invoke("pull_request_merge", examples.pull_request_merge)).toMatchObject({
        code: "capability_denied",
      });
      expect(
        yield* invoke("pull_request_merge", {
          ...examples.pull_request_merge,
          auto: false,
          stack: true,
        }),
      ).toMatchObject({ code: "capability_denied" });
      expect(
        yield* invoke("pull_request_read", { environmentId: EnvironmentId.make("remote") }),
      ).toMatchObject({ code: "capability_denied" });
      for (const server of [
        { command: "echo" },
        { url: "http://localhost" },
        { enabled: true, args: ["--help"] },
        { env: {} },
        { headers: {} },
        { enabled: true },
        null,
      ]) {
        expect(
          yield* invoke("engine_mcp_server_update", { name: "unknown", server }),
        ).toMatchObject({
          code: "capability_denied",
        });
      }
      for (const action of ["withdraw", "signal", "resume"] as const) {
        expect(
          yield* invoke("engine_workflow", { action, runId: "request", value: { choice: "yes" } }),
        ).toMatchObject({ code: "capability_denied" });
      }
    }).pipe(
      Effect.provide(provide.pipe(Layer.provideMerge(testServer("full-access")))),
      Effect.provideService(McpInvocationContext, local),
    ),
);

const forRepository = (repository: string) =>
  Layer.mock(ProjectService)({
    getShell: () =>
      Effect.succeedSome({
        repositoryIdentity: { locator: { remoteUrl: "https://github.com/" + repository + ".git" } },
        workspaceRoot: "/workspace",
      } as OrchestrationProjectShell),
  });
const project = forRepository("org/repo");
const sha = "a".repeat(40);
it.effect(
  "checks the exact head and refuses even an otherwise green merge without dispatching it",
  () =>
    Effect.gen(function* () {
      for (const [status, reason] of [
        [{ headSha: "b".repeat(40) }, "current head"],
        [{ isDraft: true }, "current head"],
        [{ mergeability: "unknown" }, "current head"],
        [{ checks: [] }, "All checks"],
        [{ checks: [{ status: "pending" }] }, "All checks"],
        [{ checks: [{ status: "success", placeholder: true }] }, "All checks"],
        [{}, "designated operator"],
      ] as const) {
        const pr = {
          state: "open",
          headSha: sha,
          isDraft: false,
          mergeability: "mergeable",
          checks: [{ status: "success" }],
          ...status,
        };
        const response = yield* invoke("pull_request_merge", {
          number: 1,
          expectedHeadSha: sha,
        }).pipe(
          Effect.provide(
            provide.pipe(
              Layer.provideMerge(
                Layer.mergeAll(
                  testServer("full-access"),
                  project,
                  Layer.mock(PullRequestService)({
                    detail: () => Effect.succeed(pr as unknown as PullRequestDetail),
                  }),
                ),
              ),
            ),
          ),
          Effect.provideService(McpInvocationContext, local),
        );
        expect(response).toMatchObject({
          code: "capability_denied",
          message: expect.stringContaining(reason),
        });
      }
    }),
);
it.effect("only uses a job verified against the repository, check, URL and current head", () =>
  Effect.gen(function* () {
    const calls: ProcessRunInput[] = [];
    const changes = yield* Queue.unbounded<void>();
    const gate = makeCiRerunApprovals(Queue.offer(changes, undefined).pipe(Effect.asVoid));
    let headSha = sha;
    const url = "https://github.com/org/repo/actions/runs/4/job/";
    const job = { name: "build", conclusion: "failure", html_url: url + "3", head_sha: sha, id: 3 };
    const fake = Layer.mock(ProcessRunner)({
      run: (request) => {
        calls.push(request);
        const path = request.args.at(-1);
        const value =
          path === "repos/org/repo/pulls/1"
            ? { head: { sha: headSha } }
            : path?.endsWith("check-runs?per_page=100")
              ? {
                  check_runs: [
                    { ...job, html_url: "http://localhost/" },
                    { ...job, html_url: url + "2" },
                    job,
                  ],
                }
              : path?.endsWith("jobs/2")
                ? { ...job, html_url: url + "2", head_sha: "b".repeat(40), id: 2 }
                : job;
        return Effect.succeed({
          stdout: path === "--log" ? "first\nlast" : JSON.stringify(value),
          code: 0,
        } as ProcessRunOutput);
      },
    });
    const run = (name: "ci_rerun" | "ci_logs", scope = local) =>
      invoke(name, { number: 1, ...(name === "ci_logs" ? { tailLines: 1 } : {}) }).pipe(
        Effect.provide(
          provide.pipe(
            Layer.provideMerge(
              Layer.mergeAll(
                testServer("full-access"),
                project,
                fake,
                Layer.mock(EnvironmentAuth)({ ciRerunApprovals: () => Effect.succeed(gate) }),
              ),
            ),
          ),
        ),
        Effect.provideService(McpInvocationContext, scope),
      );
    expect(yield* run("ci_logs")).toMatchObject({
      checks: [{ log: null }, { log: null }, { log: "last", truncated: true }],
    });
    const slots = Array.from({ length: 8 }, (_, i) => "waiting-" + i);
    for (const id of slots) {
      yield* Effect.forkChild(
        gate.request({
          id,
          repository: "org/repo",
          number: 1,
          headSha: sha,
          jobs: [{ name: "build", id: 3 }],
        }),
      );
      yield* Queue.take(changes);
    }
    expect(yield* run("ci_rerun")).toMatchObject({
      code: "orchestration_error",
      message: expect.stringContaining("approval queue is full"),
    });
    expect((yield* gate.list).map((request) => request.id)).toEqual(slots);
    expect(calls.some((c) => c.args.includes("POST"))).toBe(false);
    for (const id of slots) {
      yield* gate.decide({ id, approve: false });
      yield* Queue.take(changes);
    }
    const attempt = Effect.fn("testActions.attempt")(function* (scope: McpInvocationScope) {
      const fiber = yield* Effect.forkChild(run("ci_rerun", scope));
      yield* Queue.take(changes);
      const [request] = yield* gate.list;
      if (!request) return yield* Effect.die("No pending CI approval");
      expect(request).toMatchObject({
        repository: "org/repo",
        number: 1,
        headSha: sha,
        jobs: [{ name: "build", id: 3 }],
      });
      expect(calls.some((c) => c.args.includes("POST"))).toBe(false);
      return { fiber, id: request.id };
    });
    for (const outcome of ["remote-deny", "deny", "timeout", "changed", "approve"]) {
      const pending = yield* attempt(outcome === "remote-deny" ? delegated : local);
      if (outcome === "timeout") yield* TestClock.adjust("3 minutes");
      else {
        if (outcome === "changed") headSha = "b".repeat(40);
        expect(yield* gate.decide({ id: pending.id, approve: !outcome.endsWith("deny") })).toBe(
          true,
        );
      }
      const response = yield* Fiber.join(pending.fiber);
      yield* Queue.take(changes);
      expect(yield* gate.list).toEqual([]);
      expect(yield* gate.decide({ id: pending.id, approve: true })).toBe(false);
      headSha = sha;
      if (outcome !== "approve") {
        expect(response, outcome).toMatchObject({ code: "capability_denied" });
        if (outcome.endsWith("deny"))
          expect(response).toMatchObject({ message: expect.stringContaining("declined") });
        if (outcome === "timeout")
          expect(response).toMatchObject({ message: expect.stringContaining("expired") });
        expect(calls.some((c) => c.args.includes("POST"))).toBe(false);
        continue;
      }
      expect(response).toMatchObject({
        checks: [{ rerun: false }, { rerun: false }, { rerun: true }],
      });
    }
    expect(calls.filter((c) => c.args.includes("POST")).map((c) => c.args.at(-1))).toEqual([
      "repos/org/repo/actions/jobs/3/rerun",
    ]);
    for (const c of calls) {
      expect(c.extendEnv).toBe(false);
      expect(c.args.join(" ")).not.toContain("localhost");
    }
  }),
);

const processResult = (data: unknown) =>
  Effect.succeed({
    stdout: typeof data === "string" ? data : JSON.stringify(data),
    code: 0,
  } as ProcessRunOutput);

const createPR = Effect.fn("testActions.createPR")(function* ({
  repository = "org/repo",
  branch = "feature/one",
  defaultBranch = "main",
  hasDev = false,
  base,
  rules = [],
  ref = null,
  patterns = [],
  partial = false,
  protectedBranch = false,
}: {
  repository?: string;
  branch?: string;
  defaultBranch?: string;
  hasDev?: boolean;
  base?: string;
  rules?: readonly string[];
  ref?: { branchProtectionRule: { id: string } | null } | null;
  patterns?: readonly string[];
  partial?: boolean;
  protectedBranch?: boolean;
}) {
  const calls: ProcessRunInput[] = [];
  const links: unknown[] = [];
  const services = Layer.mergeAll(
    testServer("full-access", branch),
    forRepository(repository),
    Layer.mock(OrchestratorV2)({
      dispatch: (command) => {
        links.push(command);
        return Effect.succeed({} as never);
      },
    }),
    Layer.mock(ProcessRunner)({
      run: (request) => {
        calls.push(request);
        const [cmd, , , , , path] = request.args;
        if (cmd === "branch") return processResult(branch);
        if (cmd === "push") return processResult("");
        if (path?.includes("/pulls?")) return processResult([]);
        if (path === "repos/" + repository)
          return processResult({ default_branch: defaultBranch, full_name: repository });
        if (path === "repos/" + repository + "/branches/" + encodeURIComponent(branch))
          return processResult({ name: branch, protected: protectedBranch });
        if (
          rules.length &&
          path === "repos/" + repository + "/rules/branches/" + encodeURIComponent(branch)
        )
          return processResult(rules);
        if (path === "graphql")
          return processResult({
            data: {
              repository: {
                ref,
                dev: hasDev ? { name: "dev" } : null,
                rulesets: { totalCount: rules.length },
                branchProtectionRules: {
                  nodes: patterns.map((pattern) => ({ pattern })),
                  pageInfo: { hasNextPage: partial },
                },
              },
            },
          });
        if (path === "repos/" + repository + "/pulls") return processResult({ number: 7 });
        return Effect.die("Unexpected GitHub request");
      },
    }),
  );
  const result = yield* invoke("pull_request_create", {
    title: "Title",
    body: "Body",
    ...(base ? { base } : {}),
  }).pipe(
    Effect.provide(provide.pipe(Layer.provideMerge(services))),
    Effect.provideService(McpInvocationContext, local),
  );
  return {
    result,
    links,
    pushes: calls.filter((c) => c.args[0] === "push"),
    post: calls.find((c) => c.args[5]?.endsWith("/pulls")),
  };
});
it.effect(
  "targets dev when present, honors an explicit base and falls back to the repository default",
  () =>
    Effect.gen(function* () {
      const repository = "org/repo";
      for (const [hasDev, defaultBranch, base, expected] of [
        [true, "main", undefined, "dev"],
        [true, "main", "release", "release"],
        [false, "trunk", undefined, "trunk"],
      ] as const) {
        const { result, links, pushes, post } = yield* createPR({
          repository,
          hasDev,
          defaultBranch,
          ...(base ? { base } : {}),
          ref: hasDev ? null : { branchProtectionRule: null },
        });
        expect(result).toMatchObject({ repository, number: 7, created: true });
        expect(links).toMatchObject([
          { type: "thread.pull-request.link", threadId: id, repository, number: 7 },
        ]);
        expect(pushes.map((c) => c.args)).toEqual([
          [
            "push",
            "--",
            "https://github.com/" + repository + ".git",
            "refs/heads/feature/one:refs/heads/feature/one",
          ],
        ]);
        expect(post?.stdin).toBe(
          JSON.stringify({
            head: "feature/one",
            base: expected,
            title: "Title",
            body: "Body",
            draft: false,
          }),
        );
      }
    }),
);

it.effect(
  "never pushes a default, protected, or ambiguously protected branch, even with an explicit base",
  () =>
    Effect.gen(function* () {
      for (const target of [
        { branch: "dev" },
        { branch: "main" },
        { branch: "stage/stable" },
        { branch: "deploy/live" },
        { defaultBranch: "feature/one" },
        { rules: ["pull_request"] },
        { ref: { branchProtectionRule: null }, protectedBranch: true },
        { ref: { branchProtectionRule: { id: "classic" } } },
        { patterns: ["feature/*"] },
        { patterns: ["feature/one"] },
        { partial: true },
      ]) {
        const { result, links, pushes, post } = yield* createPR({ ...target, base: "other" });
        expect(result).toMatchObject({ code: "capability_denied" });
        expect(pushes).toEqual([]);
        expect(links).toEqual([]);
        expect(post).toBeUndefined();
      }
    }),
);

it.effect("lists, reads, edits and comments on a PR in the thread project", () => {
  const changes: unknown[] = [];
  const entry: PullRequestListEntry = {
    provider: SourceControlProviderKind.make("github"),
    host: "github.com",
    projectId: liveThreadShell(id).projectId,
    projectTitle: "Project",
    repository: "org/repo",
    additions: 1,
    deletions: 0,
    createdAt: "2026-01-01T00:00:00Z",
    updatedAt: "2026-01-01T00:00:00Z",
    viewerReviewRequested: false,
    labels: [],
    number: 7,
    title: "Initial",
    url: "https://github.com/org/repo/pull/7",
    headSha: sha,
    author: { login: "author", name: null, avatarUrl: null },
    headBranch: "feature/one",
    baseBranch: "dev",
    state: "open",
    isDraft: false,
    mergeability: "mergeable",
  };
  const service = Layer.mock(PullRequestService)({
    list: () =>
      Effect.succeed({
        entries: [entry, { ...entry, repository: "other/repo" }],
        viewers: {},
        providers: [],
        errors: [],
        truncated: false,
        nextCursors: {},
      }),
    detail: () =>
      Effect.succeed({ ...entry, body: "Description", checks: [] } as unknown as PullRequestDetail),
    activity: () =>
      Effect.succeed({
        comments: [],
        commentCount: 0,
        commentsTruncated: false,
        reviewThreads: [],
        commits: [],
      }),
    checks: () => Effect.succeed({ checks: [], state: "open" as const }),
    update: (input) => {
      changes.push(input);
      return Effect.void;
    },
    comment: (input) => {
      changes.push(input);
      return Effect.void;
    },
  });
  const ref = { repository: "org/repo", number: 7 };
  return Effect.gen(function* () {
    expect(yield* invoke("pull_request_list", {})).toMatchObject({
      pullRequests: [{ number: 7, title: "Initial" }],
      nextCursor: null,
      truncated: false,
    });
    expect(
      yield* invoke("pull_request_read", { number: 7, include: ["body", "comments"] }),
    ).toMatchObject({
      ...ref,
      headSha: sha,
      body: "Description",
      author: "author",
      conversation: { comments: [] },
    });
    expect(yield* invoke("pull_request_update", { number: 7, title: "Next" })).toMatchObject(ref);
    expect(yield* invoke("pull_request_respond", { number: 7, body: "Done" })).toMatchObject({
      ...ref,
      replied: true,
    });
    expect(changes).toMatchObject([
      { ...ref, title: "Next" },
      { ...ref, body: "Done" },
    ]);
  }).pipe(
    Effect.provide(
      provide.pipe(Layer.provideMerge(Layer.mergeAll(testServer("full-access"), project, service))),
    ),
    Effect.provideService(McpInvocationContext, local),
  );
});

const testStore = storeLayer.pipe(
  Layer.provide(ServerConfig.layerTest(process.cwd(), { prefix: "nabla-test-thread-actions-" })),
  Layer.provide(NodeServices.layer),
);
it.effect(
  "creates, lists, reads, comments, changes state and links and unlinks a GitHub issue",
  () => {
    const calls: ProcessRunInput[] = [];
    const issue = {
      number: 9,
      title: "Bug",
      state: "open",
      body: "Details",
      user: { login: "author" },
      created_at: "today",
      updated_at: "today",
      closed_at: null,
      comments: 0,
      assignees: [{ login: "alex" }],
      labels: [{ name: "bug" }],
    };
    const runner = Layer.mock(ProcessRunner)({
      run: (request) => {
        calls.push(request);
        const path = request.args[5];
        if (path === "graphql")
          return processResult({
            data: {
              repository: {
                viewerPermission: "WRITE",
                issue: { comments: { nodes: [] }, closedByPullRequestsReferences: { nodes: [] } },
              },
            },
          });
        if (path?.startsWith("search/issues?"))
          return processResult({ items: [issue], total_count: 1, incomplete_results: false });
        if (path === "repos/org/repo/issues/9/comments") return processResult({ id: 3 });
        if (path === "repos/org/repo/issues/9" || path === "repos/org/repo/issues")
          return processResult(issue);
        return Effect.die("Unexpected GitHub request");
      },
    });
    const ref = { scope: "org/repo", key: "9" };
    const input = { title: "Bug", labels: ["bug"], assignees: ["alex"] };
    return Effect.gen(function* () {
      expect(yield* invoke("create_issue", input)).toMatchObject({ ...ref, displayKey: "#9" });
      expect(yield* invoke("list_issues", {})).toMatchObject({
        issues: [{ ...ref, ...input }],
        errors: [],
      });
      expect(yield* invoke("read_issue", { key: "#9" })).toMatchObject({
        ...ref,
        body: "Details",
        writable: true,
      });
      expect(yield* invoke("comment_on_issue", { key: "9", body: "Fixed" })).toMatchObject(ref);
      expect(yield* invoke("set_issue_state", { key: "9", state: "closed" })).toMatchObject(ref);
      expect(
        calls.filter((c) => c.args[4] !== "GET" && c.args[5] !== "graphql").map((c) => c.stdin),
      ).toEqual([
        JSON.stringify(input),
        JSON.stringify({ body: "Fixed" }),
        JSON.stringify({ state: "closed", state_reason: "completed" }),
      ]);
      for (const alreadyLinked of [false, true])
        expect(yield* invoke("link_issue", { key: "9" })).toMatchObject({ ...ref, alreadyLinked });
      expect(yield* invoke("list_thread_issues", {})).toMatchObject({
        issues: [{ ...ref, title: "Bug", source: "agent" }],
      });
      expect(yield* invoke("unlink_issue", { key: "9" })).toMatchObject({
        ...ref,
        wasLinked: true,
      });
      expect(yield* invoke("list_thread_issues", {})).toEqual({ issues: [] });
    }).pipe(
      Effect.provide(
        provide.pipe(
          Layer.provideMerge(Layer.mergeAll(testServer("full-access"), project, testStore, runner)),
        ),
      ),
      Effect.provideService(McpInvocationContext, local),
    );
  },
);
it.effect("starts a workflow once through Inbox and reads and cancels the approved run", () => {
  const calls: unknown[] = [];
  const runId = "request-1";
  const plane = Layer.mock(NablaControlPlane)({
    teamRunRequest: (input) => {
      calls.push(input);
      return Effect.succeed({
        requestId: runId,
        approveIn: "Nabla Inbox",
        status: "pending_approval" as const,
      });
    },
    runRequestStatus: ({ requestId }) =>
      Effect.succeed({ requestId, teamId: "test", runId: "run-1", status: "approved" as const }),
    runStatus: ({ runId }) =>
      Effect.succeed({
        runId,
        teamId: "test",
        status: "running" as const,
        nodes: [],
        output: null,
        startedAt: null,
        finishedAt: null,
        problems: [],
      }),
    runCancel: (input) => {
      calls.push(input);
      return Effect.succeed({ ok: true as const, status: "stopped" as const });
    },
  });
  return Effect.gen(function* () {
    for (const created of [true, false])
      expect(yield* invoke("engine_workflow", examples.engine_workflow)).toMatchObject({
        created,
        runId,
        status: "waiting",
        approveIn: "Nabla Inbox",
      });
    yield* Effect.gen(function* () {
      for (const created of [true, false]) {
        expect(yield* invoke("engine_workflow", examples.engine_workflow)).toMatchObject({
          created,
          status: "waiting",
          approveIn: "Nabla Inbox",
        });
      }
      for (const action of ["signal", "resume", "cancel"]) {
        expect(yield* invoke("engine_workflow", { action, runId })).toMatchObject({
          code: "capability_denied",
        });
      }
      expect(yield* invoke("pull_request_review", { verdict: "approve" })).toMatchObject({
        code: "capability_denied",
      });
      expect(yield* invoke("pull_request_merge", examples.pull_request_merge)).toMatchObject({
        code: "capability_denied",
      });
    }).pipe(Effect.provideService(McpInvocationContext, delegated));
    expect(yield* invoke("engine_workflow", { action: "read", runId })).toMatchObject({
      runId,
      status: "running",
      workflow: "test",
    });
    expect(yield* invoke("engine_workflow", { action: "cancel", runId })).toEqual({
      runId,
      status: "cancelled",
    });
    expect(calls).toMatchObject([
      { threadId: id, teamId: "test", permission: "plan", query: "task" },
      {
        threadId: "client:remote-link",
        agentId: "basic:mcp-remote",
        teamId: "test",
        permission: "plan",
        query: "task",
      },
      { threadId: id, runId: "run-1" },
    ]);
  }).pipe(
    Effect.provide(
      provide.pipe(Layer.provideMerge(Layer.mergeAll(testServer("full-access"), testStore, plane))),
    ),
    Effect.provideService(McpInvocationContext, local),
  );
});
