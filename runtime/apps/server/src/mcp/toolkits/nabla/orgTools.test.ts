import { expect, it } from "@effect/vitest";
import {
  EnvironmentId,
  type NablaEngineAgent,
  NablaInstanceId,
  type NablaOrgClaimResponse,
  type NablaOrgMessageSendResponse,
  type NablaOrgTodosRequest,
  type NablaOrgTodosResponse,
  ProjectId,
  ProviderDriverKind,
  ProviderInstanceId,
  ThreadId,
} from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Ref from "effect/Ref";
import type * as Schema from "effect/Schema";
import * as Stream from "effect/Stream";

import * as NablaAgentDirectory from "../../../nabla/NablaAgentDirectory.ts";
import * as NablaControlPlane from "../../../nabla/NablaControlPlane.ts";
import * as NablaOrgDirectory from "../../../nabla/NablaOrgDirectory.ts";
import * as NablaToolFiles from "../../../nabla/NablaToolFiles.ts";
import * as NablaThreadLaunches from "../../../nabla/NablaThreadLaunches.ts";
import * as ThreadLaunch from "../../../orchestration-v2/ThreadLaunchService.ts";
import * as Project from "../../../project/ProjectService.ts";
import * as ThreadManagement from "../../../orchestration-v2/ThreadManagementService.ts";
import * as ProviderRegistry from "../../../provider/ProviderRegistry.ts";
import * as McpInvocationContext from "../../McpInvocationContext.ts";
import * as McpToolAccess from "../../McpToolAccess.ts";
import { idleThreadProjection, liveThreadShell } from "../../McpToolAccess.testkit.ts";
import * as NablaHandlers from "./handlers.ts";
import { projectStartLayer } from "./orgProjectStart.testkit.ts";
import { NOT_IN_ORGANIZATION_MESSAGE } from "./orgTools.ts";
import { NablaToolkit } from "./tools.ts";

const environmentId = EnvironmentId.make("environment:nabla-org");
const basicOrgThreadId = ThreadId.make("thread:org-basic");
const agentOrgThreadId = ThreadId.make("thread:org-agent");
const nonOrgThreadId = ThreadId.make("thread:personal");
const unlistedOrgThreadId = ThreadId.make("thread:org-unlisted");
const planOrgThreadId = ThreadId.make("thread:org-plan");
const linkedOrgThreadId = ThreadId.make("thread:org-linked");
const limitedThreadId = ThreadId.make("thread:org-limited");

const reviewer: NablaEngineAgent = {
  agentId: "code_reviewer",
  instanceId: NablaInstanceId.make("nabla-code_reviewer"),
  name: "Code reviewer",
  description: "Reviews diffs for correctness",
  accentColor: "#7c5cff",
  baseDriver: "claudeAgent",
  homePath: null,
  model: "claude-sonnet-5-5",
  allowedModels: ["claude-sonnet-5-5"],
  effort: "high",
  runtimeModeCeiling: "auto-accept-edits",
  delegatable: false,
  enabled: true,
  builtIn: false,
  revision: 3,
  refusal: null,
};

const writer = {
  ...reviewer,
  agentId: "writer",
  instanceId: NablaInstanceId.make("nabla-writer"),
  delegatable: true,
  model: "writer-model",
  allowedModels: ["writer-model"],
};
const website = {
  id: ProjectId.make("chat:website"),
  workspaceRoot: "/work/private/website",
  title: "Nabla Website",
  repositoryIdentity: null,
  faviconPath: null,
  defaultModelSelection: null,
  defaultThreadEnvMode: null,
  autoPull: false,
  projectIcon: null,
  scripts: [],
  createdAt: "2026-01-01T00:00:00.000Z",
  updatedAt: "2026-01-01T00:00:00.000Z",
  deletedAt: null,
};

const shellOn = (threadId: ThreadId, instance: string) => {
  const providerInstanceId = ProviderInstanceId.make(instance);
  return {
    ...liveThreadShell(threadId),
    providerInstanceId,
    modelSelection: { instanceId: providerInstanceId, model: "claude-sonnet-5-5" },
  };
};

const shells = new Map([
  [basicOrgThreadId, shellOn(basicOrgThreadId, "claudeAgent")],
  [agentOrgThreadId, shellOn(agentOrgThreadId, reviewer.instanceId)],
  [nonOrgThreadId, shellOn(nonOrgThreadId, "claudeAgent")],
  [unlistedOrgThreadId, shellOn(unlistedOrgThreadId, "nabla-retired")],
  [
    planOrgThreadId,
    { ...shellOn(planOrgThreadId, "claudeAgent"), interactionMode: "plan" as const },
  ],
  [
    linkedOrgThreadId,
    {
      ...shellOn(linkedOrgThreadId, "claudeAgent"),
      linkOrigin: { sessionId: "link", label: "Laptop", access: "approval-required" as const },
    },
  ],
  [
    limitedThreadId,
    {
      ...shellOn(limitedThreadId, "claudeAgent"),
      runtimeMode: "approval-required" as const,
      linkOrigin: { sessionId: "link", label: "Laptop", access: "approval-required" as const },
    },
  ],
]);

const scopeFor = (
  threadId: ThreadId,
  options: {
    readonly capabilities?: ReadonlyArray<McpInvocationContext.McpCapability>;
    readonly subagent?: boolean;
  } = {},
): McpInvocationContext.McpInvocationScope => ({
  environmentId,
  requestNamespace: `provider:${threadId}`,
  thread: {
    threadId,
    providerSessionId: `provider:${threadId}`,
    providerInstanceId: shells.get(threadId)!.providerInstanceId,
    ...(options.subagent === undefined ? {} : { subagent: options.subagent }),
  },
  client: undefined,
  capabilities: new Set(options.capabilities ?? ["orchestration", "nabla"]),
  issuedAt: 0,
});

const ORG_TOOL_CALLS: ReadonlyArray<readonly [keyof typeof NablaToolkit.tools, Schema.Json]> = [
  ["nabla_org_sessions", {}],
  [
    "nabla_org_message_send",
    { kind: "tell", to: "sess-2", text: "Hold off on auth.", requestId: "req-m1" },
  ],
  ["nabla_org_claims", {}],
  ["nabla_org_claim", { paths: ["src/auth/**"], note: "Token refresh", requestId: "req-c1" }],
  ["nabla_org_claim_release", { claimId: "claim-1" }],
  ["nabla_org_projects", {}],
  ["nabla_org_project_save", { name: "Release", requestId: "r1" }],
  ["nabla_org_project_delete", { id: "release" }],
  ["nabla_org_project_move", { id: "release" }],
  ["nabla_org_project_start", { projectId: "release", text: "Review", requestId: "r2" }],
  ["nabla_org_todos", {}],
  ["nabla_org_todo_add", { title: "Fix login", requestId: "r1" }],
  [
    "nabla_org_todo_update",
    { id: "todo_0123456789abcdef0123456789abcdef", baseRevision: "0123456789abcdef", start: true },
  ],
];

const sessionsResponse = {
  project: "web-app",
  sessions: [
    {
      address: "sess-2",
      project: { id: "release", name: "Release" },
      title: "Login page",
      agent: "Codex",
      personLabel: "Paul",
      mine: false,
      state: "running" as const,
      claim: { id: "claim-9", summary: "src/auth/**" },
      updatedAt: "2026-11-20T14:02:00Z",
    },
    {
      address: "sess-3",
      title: "API tests",
      agent: "Claude Code",
      personLabel: "You",
      mine: true,
      state: "idle" as const,
      claim: null,
      updatedAt: "2026-11-20T14:00:00Z",
    },
  ],
  sent: [
    {
      id: "msg-1",
      to: "sess-2",
      state: "held" as const,
      at: "2026-11-20T14:02:05Z",
    },
  ],
};

const heldSendResponse: NablaOrgMessageSendResponse = {
  id: "msg-2",
  to: "sess-2",
  state: "held",
  note: "Held until the receiving session's owner allows it. Check nabla_org_sessions later; do not resend.",
};

const sampleClaim = {
  id: "claim-1",
  holder: {
    address: "sess-1",
    agent: "Claude Code",
    personLabel: "You",
    mine: true,
  },
  taskRef: "task:42",
  paths: ["src/auth/**"],
  note: "Token refresh",
  since: "2026-11-20T14:00:00Z",
  ends: "session" as const,
};

const project = {
  id: "release",
  name: "Release",
  goal: "Ship",
  team: "apps",
  parentId: "web",
  createdAt: "2026-12-29T00:00:00Z",
  deletedAt: null,
  revision: "0123456789abcdef",
  createdBy: { personLabel: "Ada", agent: null, mine: false },
  future: 1,
};
const projects = { projects: [project], here: "web", future: true };
const removed = { project: { ...project, deletedAt: "2026-12-30T00:00:00Z" } };

const todo = {
  id: "todo_0123456789abcdef0123456789abcdef",
  title: "Fix login",
  doneWhen: ["Sign-in works"],
  links: ["https://github.com/owner/repo/issues/1"],
  state: "todo",
  team: { id: "app", name: "App" },
  author: { agent: "Reviewer", personLabel: "Owner", mine: true },
  session: null,
  revision: "0123456789abcdef",
  future: 42,
} as const;
const listed = { team: todo.team, total: 1, todos: [todo] };
/** The same to-do in a list, where the stand-in does not say whose words it holds. */
const todoRow = {
  id: todo.id,
  title: todo.title,
  state: todo.state,
  team: todo.team.id,
  steps: 1,
  revision: todo.revision,
  links: todo.links,
  wordsOfOthers: true,
};
const refused = { state: "refused", code: "stale_revision", note: "Read again.", todo } as const;

const makeHarness = Effect.fn("makeOrgHarness")(function* (
  options: {
    readonly orgThreads?: ReadonlyArray<string>;
    readonly failure?: NablaControlPlane.NablaControlPlaneError;
    readonly moveFailure?: NablaControlPlane.NablaControlPlaneError;
    /** Where Nabla says the chat stands after a placement, when not where it was asked to. */
    readonly standsIn?: string;
    /** The project's folder is new to Chat; "raced" means another launch adds it first. */
    readonly folder?: "new" | "raced";
    readonly sendResponse?: NablaOrgMessageSendResponse;
    readonly claimResponse?: NablaOrgClaimResponse;
    readonly todosFor?: (request: NablaOrgTodosRequest) => NablaOrgTodosResponse;
    readonly noticesResponse?: {
      readonly text: string;
      readonly ids: ReadonlyArray<string>;
      readonly notices: ReadonlyArray<{
        readonly id: string;
        readonly kind: "tell" | "answer";
        readonly from: { readonly address: string; readonly agent: string };
        readonly sentAt: string;
        readonly text: string;
      }>;
    };
  } = {},
) {
  const calls = yield* Ref.make<ReadonlyArray<{ operation: string; request?: unknown }>>([]);
  const answer = <A>(operation: string, request: unknown, value: A) =>
    Ref.update(calls, (all) => [
      ...all,
      request === undefined ? { operation } : { operation, request },
    ]).pipe(
      Effect.andThen(
        options.failure === undefined ? Effect.succeed(value) : Effect.fail(options.failure),
      ),
    );
  const agentDirectory = Layer.effect(
    NablaAgentDirectory.NablaAgentDirectory,
    Effect.tap(NablaAgentDirectory.NablaAgentDirectory, (listed) =>
      listed.replace({ revision: "r1", agents: [reviewer, writer], installed: [] }),
    ),
  ).pipe(Layer.provide(NablaAgentDirectory.layer));
  const orgThreads = options.orgThreads ?? [
    basicOrgThreadId,
    agentOrgThreadId,
    unlistedOrgThreadId,
    planOrgThreadId,
    linkedOrgThreadId,
    limitedThreadId,
  ];
  let folderKnown = options.folder === undefined;
  const launches: ThreadLaunch.ThreadLaunchInput[] = [];
  const lineage = new Map<ThreadId, ThreadId>();
  const opened = new Map<ThreadId, ReturnType<typeof liveThreadShell>>();
  const layer = McpToolAccess.HandlersLayer.layer(NablaHandlers.layer).pipe(
    Layer.provideMerge(
      Layer.mergeAll(
        projectStartLayer,
        agentDirectory,
        NablaOrgDirectory.layerStatic(orgThreads),
        Layer.mock(NablaToolFiles.NablaToolFiles)({}),
        Layer.mock(ProviderRegistry.ProviderRegistry)({
          getProviders: Effect.succeed([
            {
              instanceId: writer.instanceId,
              driver: ProviderDriverKind.make("claudeAgent"),
              enabled: true,
              installed: true,
              version: "test",
              status: "ready" as const,
              auth: { status: "authenticated" as const },
              checkedAt: "2026-11-16T00:00:00.000Z",
              models: [],
              slashCommands: [],
              skills: [],
            },
          ]),
        }),
        Layer.mock(Project.ProjectService)({
          bootstrap: ({ workspaceRoot, title }) =>
            Ref.update(calls, (all) => [
              ...all,
              { operation: "bootstrap", request: { workspaceRoot, title } },
            ]).pipe(
              Effect.andThen(() => {
                folderKnown = true;
                return options.folder === "raced"
                  ? Effect.fail(
                      new Project.ProjectConflictError({
                        projectId: ProjectId.make("chat:second"),
                        workspaceRoot,
                        conflictingProjectId: website.id,
                      }),
                    )
                  : Effect.succeed({ project: website, created: true });
              }),
            ),
          getByWorkspaceRoot: () =>
            Effect.sync(() => (folderKnown ? Option.some(website) : Option.none())),
          getById: (id) => Effect.succeed(id === website.id ? Option.some(website) : Option.none()),
        }),
        Layer.mock(NablaThreadLaunches.NablaThreadLaunches)({
          record: (id, by) =>
            Effect.sync(() => {
              lineage.set(id, by);
            }),
        }),
        Layer.mock(ThreadLaunch.ThreadLaunchService)({
          launch: (input) =>
            Effect.sync(() => {
              launches.push(input);
              const id = input.threadId!;
              const previous = opened.get(id);
              const thread = previous ?? {
                ...liveThreadShell(id, input),
                providerInstanceId: input.modelSelection.instanceId,
                projectId: input.projectId,
                modelSelection: input.modelSelection,
                title: input.title,
                linkOrigin: input.linkOrigin,
              };
              opened.set(id, thread);
              return {
                threadId: id,
                projection: idleThreadProjection(thread),
                resumed: !!previous,
              };
            }),
        }),
        Layer.mock(ThreadManagement.ThreadManagementService)({
          getThreadShell: (threadId) =>
            Effect.succeed(shells.get(threadId) ?? opened.get(threadId) ?? null),
        }),
        Layer.mock(NablaControlPlane.NablaControlPlane)({
          orgThreads: () => answer("orgThreads", undefined, { threads: orgThreads }),
          orgSessions: (request) => answer("orgSessions", request, sessionsResponse),
          orgMessageSend: (request) =>
            answer("orgMessageSend", request, options.sendResponse ?? heldSendResponse),
          orgNotices: (request) =>
            options.noticesResponse === undefined
              ? Effect.succeed({ text: "", ids: [], notices: [] })
              : answer("orgNotices", request, options.noticesResponse),
          orgNoticesAck: (request) =>
            answer("orgNoticesAck", request, { told: request.ids.length }),
          orgClaims: (request) => answer("orgClaims", request, { claims: [sampleClaim] }),
          orgClaim: (request) =>
            answer(
              "orgClaim",
              request,
              options.claimResponse ?? { state: "claimed" as const, claim: sampleClaim },
            ),
          orgClaimRelease: (request) =>
            answer("orgClaimRelease", request, { state: "released" as const }),
          orgProjects: (request) => answer("orgProjects", request, projects),
          orgProjectCreate: (request) =>
            answer("orgProjectCreate", request, { project, existing: true }),
          orgProjectUpdate: (request) => answer("orgProjectUpdate", request, { project }),
          orgProjectDelete: (request) => answer("orgProjectDelete", request, removed),
          orgProjectRestore: (request) => answer("orgProjectRestore", request, { project }),
          orgProjectPlace: (request) =>
            answer("orgProjectPlace", request, {
              workspaceRoot: website.workspaceRoot,
              projectTitle: website.title,
            }),
          orgProjectMove: (request) =>
            options.moveFailure
              ? Effect.fail(options.moveFailure)
              : answer("orgProjectMove", request, {
                  threadId: request.targetThreadId,
                  projectId: options.standsIn ?? request.id,
                  ...(options.standsIn === undefined ? {} : { announced: false }),
                }),
          orgTodos: (request) => answer("orgTodos", request, options.todosFor?.(request) ?? listed),
          orgTodoAdd: (request) => answer("orgTodoAdd", request, { state: "added" as const, todo }),
          orgTodoUpdate: (request) =>
            answer(
              "orgTodoUpdate",
              request,
              request.done ? refused : { state: "updated" as const, todo },
            ),
        }),
      ),
    ),
  );
  return { calls: Ref.get(calls), layer, opened, launches, lineage };
});

const call = (
  tool: keyof typeof NablaToolkit.tools,
  params: Schema.Json,
  scope: McpInvocationContext.McpInvocationScope,
) =>
  Effect.gen(function* () {
    const toolkit = yield* NablaToolkit;
    const parts = yield* toolkit.handle(tool, params).pipe(Stream.unwrap, Stream.runCollect);
    return parts.at(-1)?.result;
  }).pipe(Effect.provideService(McpInvocationContext.McpInvocationContext, scope));

it.effect("forwards organization tools as basic and specialized callers", () =>
  Effect.gen(function* () {
    const harness = yield* makeHarness();
    yield* Effect.gen(function* () {
      for (const threadId of [basicOrgThreadId, agentOrgThreadId]) {
        const scope = scopeFor(threadId);
        expect(yield* call("nabla_org_sessions", {}, scope)).toEqual(sessionsResponse);
        expect(
          yield* call(
            "nabla_org_message_send",
            { kind: "tell", to: "sess-2", text: "Hold off on auth.", requestId: "req-1" },
            scope,
          ),
        ).toEqual(heldSendResponse);
        expect(
          yield* call(
            "nabla_org_message_send",
            {
              kind: "answer",
              to: "sess-2",
              text: "Thanks.",
              replyTo: "msg-0",
              requestId: "req-2",
            },
            scope,
          ),
        ).toEqual(heldSendResponse);
        expect(yield* call("nabla_org_claims", {}, scope)).toEqual({ claims: [sampleClaim] });
        expect(
          yield* call(
            "nabla_org_claims",
            { path: "src/auth/session.ts", taskRef: "task:42" },
            scope,
          ),
        ).toEqual({ claims: [sampleClaim] });
        expect(
          yield* call(
            "nabla_org_claim",
            { paths: ["src/auth/**"], note: "  Token refresh  ", requestId: "req-c1" },
            scope,
          ),
        ).toEqual({ state: "claimed", claim: sampleClaim });
        expect(
          yield* call(
            "nabla_org_claim",
            { taskRef: "task:42", note: "Working on task", requestId: "req-c2" },
            scope,
          ),
        ).toEqual({ state: "claimed", claim: sampleClaim });
        expect(yield* call("nabla_org_claim_release", { claimId: " claim-1 " }, scope)).toEqual({
          state: "released",
        });
        expect(yield* call("nabla_org_todos", { team: "mine", state: "open" }, scope)).toEqual({
          ...listed,
          todos: [todoRow],
        });
        expect(
          yield* call("nabla_org_todo_add", { title: todo.title, requestId: "r1" }, scope),
        ).toEqual({ state: "added", todo });
        const ref = { id: todo.id, baseRevision: todo.revision };
        expect(yield* call("nabla_org_todo_update", { ...ref, start: true }, scope)).toEqual({
          state: "updated",
          todo,
        });
        expect(yield* call("nabla_org_todo_update", { ...ref, done: true }, scope)).toEqual(
          refused,
        );
      }
    }).pipe(Effect.provide(harness.layer));

    const expectedFor = (threadId: ThreadId, agentId: string) => [
      { operation: "orgSessions", request: { threadId, agentId } },
      {
        operation: "orgMessageSend",
        request: {
          threadId,
          agentId,
          kind: "tell",
          to: "sess-2",
          text: "Hold off on auth.",
          replyTo: null,
          requestId: "req-1",
        },
      },
      {
        operation: "orgMessageSend",
        request: {
          threadId,
          agentId,
          kind: "answer",
          to: "sess-2",
          text: "Thanks.",
          replyTo: "msg-0",
          requestId: "req-2",
        },
      },
      { operation: "orgClaims", request: { threadId, agentId } },
      {
        operation: "orgClaims",
        request: { threadId, agentId, path: "src/auth/session.ts", taskRef: "task:42" },
      },
      {
        operation: "orgClaim",
        request: {
          threadId,
          agentId,
          taskRef: null,
          paths: ["src/auth/**"],
          note: "Token refresh",
          requestId: "req-c1",
        },
      },
      {
        operation: "orgClaim",
        request: {
          threadId,
          agentId,
          taskRef: "task:42",
          paths: [],
          note: "Working on task",
          requestId: "req-c2",
        },
      },
      { operation: "orgClaimRelease", request: { threadId, agentId, claimId: "claim-1" } },
      { operation: "orgTodos", request: { threadId, agentId, team: "mine", state: "open" } },
      {
        operation: "orgTodoAdd",
        request: {
          threadId,
          agentId,
          title: todo.title,
          requestId: "r1",
          doneWhen: [],
          links: [],
          team: null,
          at: "end",
        },
      },
      {
        operation: "orgTodoUpdate",
        request: { threadId, agentId, id: todo.id, baseRevision: todo.revision, start: true },
      },
      {
        operation: "orgTodoUpdate",
        request: { threadId, agentId, id: todo.id, baseRevision: todo.revision, done: true },
      },
    ];
    expect(yield* harness.calls).toEqual([
      ...expectedFor(basicOrgThreadId, "basic:claudeAgent"),
      ...expectedFor(agentOrgThreadId, "code_reviewer"),
    ]);
  }),
);

it.effect("lists to-dos by what picks one, and answers a whole to-do to whoever starts it", () =>
  Effect.gen(function* () {
    const session = { address: `thread:${basicOrgThreadId}`, mine: true, future: 1 };
    const working = {
      ...todo,
      state: "working" as const,
      team: null,
      doneWhen: [],
      links: [],
      session,
      wordsOfOthers: false,
    };
    const harness = yield* makeHarness({
      todosFor: () => ({ team: null, total: 62, todos: [working, todo] }),
    });
    yield* Effect.gen(function* () {
      const scope = scopeFor(basicOrgThreadId);
      const { future: _future, ...own } = session;
      expect(yield* call("nabla_org_todos", {}, scope)).toEqual({
        team: null,
        total: 62,
        todos: [
          {
            id: todo.id,
            title: todo.title,
            state: "working",
            team: null,
            steps: 0,
            revision: todo.revision,
            session: own,
          },
          todoRow,
        ],
      });
      const ref = { id: todoRow.id, baseRevision: todoRow.revision };
      expect(yield* call("nabla_org_todo_update", { ...ref, start: true }, scope)).toEqual({
        state: "updated",
        todo,
      });
      for (const change of [
        { links: ["https://github.com/owner/repo/pull/2"] },
        { doneWhen: ["Sign-in works", "Docs say so"] },
        { before: "end" },
        { reopen: true },
      ]) {
        expect(yield* call("nabla_org_todo_update", { ...ref, ...change }, scope)).toEqual({
          state: "updated",
          todo: todoRow,
        });
      }
    }).pipe(Effect.provide(harness.layer));
  }),
);

it.effect("reads one to-do in full, also where the project's list leaves it out", () =>
  Effect.gen(function* () {
    const id = (digit: string) => `todo_${digit.repeat(32)}`;
    const [first, teams, finished, elsewhere] = ["1", "2", "3", "4"].map((digit) => ({
      ...todo,
      id: id(digit),
    }));
    const lists: Record<string, NablaOrgTodosResponse> = {
      "open ": { team: todo.team, total: 62, todos: [first!] },
      "open mine": { team: todo.team, total: 1, todos: [teams!] },
      "open other": { team: todo.team, total: 1, todos: [elsewhere!] },
      "done ": { team: todo.team, total: 1, todos: [finished!] },
    };
    const harness = yield* makeHarness({
      todosFor: ({ state, team }) =>
        lists[`${state} ${team ?? ""}`] ?? { team: todo.team, total: 0, todos: [] },
    });
    const asked = (
      ...filters: ReadonlyArray<{ readonly state: "open" | "done"; readonly team?: string }>
    ) =>
      filters.map((filter) => ({
        operation: "orgTodos",
        request: { threadId: basicOrgThreadId, agentId: "basic:claudeAgent", ...filter },
      }));
    let before = 0;
    yield* Effect.gen(function* () {
      const scope = scopeFor(basicOrgThreadId);
      for (const [input, answer, requests] of [
        [{ id: id("1") }, { todo: first }, asked({ state: "open" })],
        [
          { id: id("2") },
          { todo: teams },
          asked({ state: "open" }, { state: "open", team: "mine" }),
        ],
        [
          { id: id("3"), state: "open" },
          { todo: finished },
          asked({ state: "open" }, { state: "open", team: "mine" }, { state: "done" }),
        ],
        [
          { id: id("4") },
          expect.objectContaining({
            code: "not_found",
            message: expect.stringContaining("Pass its team id"),
          }),
          asked({ state: "open" }, { state: "open", team: "mine" }, { state: "done" }),
        ],
        [
          { id: id("4"), team: "other" },
          { todo: elsewhere },
          asked({ state: "open", team: "other" }),
        ],
        [
          { id: id("5"), team: "other" },
          expect.objectContaining({
            code: "not_found",
            message: "This project has no to-do with this id.",
          }),
          asked({ state: "open", team: "other" }, { state: "done", team: "other" }),
        ],
      ] as const) {
        expect(yield* call("nabla_org_todos", input, scope)).toEqual(answer);
        const calls = yield* harness.calls;
        expect(calls.slice(before)).toEqual(requests);
        before = calls.length;
      }
    }).pipe(Effect.provide(harness.layer));
  }),
);

it.effect("keeps the project caller and forwards only fields for the selected operation", () =>
  Effect.gen(function* () {
    const harness = yield* makeHarness();
    const caller = { threadId: agentOrgThreadId, agentId: "code_reviewer" };
    const ref = { id: project.id };
    const create = {
      name: project.name,
      goal: project.goal,
      team: project.team,
      parentId: "web",
      requestId: "new",
    };
    const edit = { ...ref, baseRevision: project.revision, team: null, goal: "" };
    yield* Effect.gen(function* () {
      const scope = scopeFor(agentOrgThreadId);
      expect(yield* call("nabla_org_projects", { deleted: true }, scope)).toEqual(projects);
      expect(yield* call("nabla_org_project_save", create, scope)).toEqual({
        project,
        existing: true,
      });
      expect(yield* call("nabla_org_project_save", edit, scope)).toEqual({ project });
      expect(yield* call("nabla_org_project_delete", ref, scope)).toEqual(removed);
      expect(yield* call("nabla_org_project_delete", { ...ref, restore: true }, scope)).toEqual({
        project,
      });
      for (const target of [undefined, "another"]) {
        const input = target === undefined ? ref : { ...ref, threadId: target };
        expect(yield* call("nabla_org_project_move", input, scope)).toEqual({
          threadId: target ?? agentOrgThreadId,
          projectId: project.id,
        });
      }
    }).pipe(Effect.provide(harness.layer));
    expect(yield* harness.calls).toStrictEqual([
      { operation: "orgProjects", request: { ...caller, deleted: true } },
      { operation: "orgProjectCreate", request: { ...caller, ...create } },
      { operation: "orgProjectUpdate", request: { ...caller, ...edit } },
      { operation: "orgProjectDelete", request: { ...caller, ...ref } },
      { operation: "orgProjectRestore", request: { ...caller, ...ref } },
      {
        operation: "orgProjectMove",
        request: { ...caller, ...ref, targetThreadId: agentOrgThreadId },
      },
      { operation: "orgProjectMove", request: { ...caller, ...ref, targetThreadId: "another" } },
    ]);
  }),
);

it.effect("moves and deletes only what the calling chat may change", () =>
  Effect.gen(function* () {
    const harness = yield* makeHarness();
    const id = project.id;
    const failsWith = (code: string) => expect.objectContaining({ code });
    yield* Effect.gen(function* () {
      const plan = scopeFor(planOrgThreadId);
      const linked = scopeFor(linkedOrgThreadId);
      for (const [scope, code] of [
        [plan, "interaction_mode_escalation_denied"],
        [linked, "capability_denied"],
      ] as const) {
        const other = { id, threadId: basicOrgThreadId };
        expect(yield* call("nabla_org_project_move", other, scope)).toEqual(failsWith(code));
      }
      expect(yield* call("nabla_org_project_delete", { id }, linked)).toEqual(
        failsWith("capability_denied"),
      );
      expect(yield* harness.calls).toEqual([]);
      // Either may still move its own chat.
      for (const scope of [plan, linked]) {
        expect(yield* call("nabla_org_project_move", { id }, scope)).toEqual({
          threadId: scope.thread!.threadId,
          projectId: id,
        });
      }
    }).pipe(Effect.provide(harness.layer));
  }),
);

it.effect("opens one chat in another folder with the named agent, caller limits and lineage", () =>
  Effect.gen(function* () {
    const h = yield* makeHarness();
    const scope = scopeFor(planOrgThreadId);
    const input = {
      projectId: project.id,
      text: "Review the site",
      agent: writer.instanceId,
      requestId: "start-1",
    };
    yield* Effect.gen(function* () {
      const saved = yield* call(
        "nabla_org_project_save",
        {
          name: project.name,
          parentId: project.parentId,
          requestId: "save-1",
        },
        scope,
      );
      expect(saved).toMatchObject({ project: { id: input.projectId } });
      const result = yield* call("nabla_org_project_start", input, scope);
      expect(result).toMatchObject({ placed: true, link: expect.any(String) });
      expect(JSON.stringify(result)).not.toContain(website.workspaceRoot);
      expect(
        yield* call("nabla_org_project_start", input, {
          ...scope,
          requestNamespace: "a-new-session",
        }),
      ).toEqual(result);
      expect(h.opened.size).toBe(1);
      const [id] = h.opened.keys();
      expect(h.lineage.get(id!)).toBe(planOrgThreadId);
      expect(h.launches[0]).toMatchObject({
        threadId: id,
        projectId: website.id,
        runtimeMode: writer.runtimeModeCeiling,
        interactionMode: "plan",
        workspaceStrategy: { type: "root" },
        modelSelection: { instanceId: writer.instanceId, model: writer.model },
        initialMessage: { senderThreadId: planOrgThreadId, text: input.text },
        createdBy: "agent",
        creationSource: "mcp",
      });
      const ref = { threadId: planOrgThreadId, agentId: "basic:claudeAgent", id: project.id };
      expect((yield* h.calls).slice(1, 3)).toEqual([
        { operation: "orgProjectPlace", request: ref },
        { operation: "orgProjectMove", request: { ...ref, targetThreadId: id, started: true } },
      ]);
    }).pipe(Effect.provide(h.layer));
  }),
);

it.effect("adds a folder new to Chat only for a chat that may add projects", () =>
  Effect.gen(function* () {
    const input = { projectId: project.id, text: "Work", requestId: "start" };
    const operations = (h: {
      readonly calls: Effect.Effect<ReadonlyArray<{ operation: string }>>;
    }) => Effect.map(h.calls, (all) => all.map(({ operation }) => operation));
    for (const threadId of [planOrgThreadId, limitedThreadId]) {
      const h = yield* makeHarness({ folder: "new" });
      const result = yield* call("nabla_org_project_start", input, scopeFor(threadId)).pipe(
        Effect.provide(h.layer),
      );
      expect(result).toMatchObject({
        code: "capability_denied",
        message: expect.stringContaining("Ask the person to add the folder in Chat"),
      });
      expect(JSON.stringify(result)).not.toContain(website.workspaceRoot);
      expect(h.launches).toEqual([]);
      expect(yield* operations(h)).toEqual(["orgProjectPlace"]);
    }
    for (const [threadId, folder] of [
      [basicOrgThreadId, "new"],
      [linkedOrgThreadId, "new"],
      [basicOrgThreadId, "raced"],
    ] as const) {
      const h = yield* makeHarness({ folder });
      const start = call("nabla_org_project_start", input, scopeFor(threadId)).pipe(
        Effect.provide(h.layer),
      );
      expect(yield* start).toMatchObject({ placed: true });
      expect(h.launches[0]).toMatchObject({ projectId: website.id });
      expect((yield* h.calls)[1]).toEqual({
        operation: "bootstrap",
        request: { workspaceRoot: website.workspaceRoot, title: website.title },
      });
      // The folder is in Chat now, so a retry adds nothing.
      yield* start;
      expect(yield* operations(h)).toEqual([
        "orgProjectPlace",
        "bootstrap",
        "orgProjectMove",
        "orgProjectPlace",
        "orgProjectMove",
      ]);
    }
  }),
);

it.effect("says so when the request's chat already stands in another project", () =>
  Effect.gen(function* () {
    const h = yield* makeHarness({ standsIn: "another-project" });
    const result = yield* call(
      "nabla_org_project_start",
      { projectId: project.id, text: "Work", requestId: "start" },
      scopeFor(basicOrgThreadId),
    ).pipe(Effect.provide(h.layer));
    expect(result).toMatchObject({
      threadId: h.launches[0]?.threadId,
      placed: false,
      note: "This request's chat is already in another project. It was not moved.",
    });
  }),
);

it.effect("keeps a linked launch within its caller's modes and reports a failed placement", () =>
  Effect.gen(function* () {
    const h = yield* makeHarness({
      moveFailure: new NablaControlPlane.NablaControlPlaneHttpError({
        operation: "orgProjectMove",
        status: 404,
        code: "not_found",
        message: "Deleted",
      }),
    });
    const result = yield* call(
      "nabla_org_project_start",
      {
        projectId: project.id,
        text: "Work",
        requestId: "start",
      },
      scopeFor(limitedThreadId),
    ).pipe(Effect.provide(h.layer));
    expect(result).toMatchObject({
      threadId: h.launches[0]?.threadId,
      placed: false,
      note: expect.stringContaining("parent project"),
    });
    expect(h.launches[0]).toMatchObject({
      linkOrigin: { sessionId: "link" },
      runtimeMode: "approval-required",
      modelSelection: shells.get(limitedThreadId)!.modelSelection,
    });
  }),
);

it.effect("does not repeat placement after someone raises the new chat's permissions", () =>
  Effect.gen(function* () {
    const h = yield* makeHarness();
    const input = { projectId: project.id, text: "Work", requestId: "retry" };
    const start = call("nabla_org_project_start", input, scopeFor(limitedThreadId));
    yield* Effect.gen(function* () {
      expect(yield* start).toMatchObject({ placed: true });
      for (const [id, chat] of h.opened) h.opened.set(id, { ...chat, runtimeMode: "full-access" });
      expect(yield* start).toMatchObject({ placed: false });
      expect(h.opened.size).toBe(1);
      expect(
        (yield* h.calls).filter(({ operation }) => operation === "orgProjectMove"),
      ).toHaveLength(1);
    }).pipe(Effect.provide(h.layer));
  }),
);

it.effect("stops before bootstrap when a viewer or a server without place refuses the call", () =>
  Effect.gen(function* () {
    for (const [status, code, expected] of [
      [403, "viewer_only", "forbidden"],
      [404, "not_found", "not_found"],
    ] as const) {
      const h = yield* makeHarness({
        failure: new NablaControlPlane.NablaControlPlaneHttpError({
          operation: "orgProjectPlace",
          status,
          code,
          message: "Unavailable",
        }),
      });
      const result = yield* call(
        "nabla_org_project_start",
        { projectId: project.id, text: "Work", requestId: "start" },
        scopeFor(basicOrgThreadId),
      ).pipe(Effect.provide(h.layer));
      expect(result).toMatchObject({ code: expected });
      expect(h.launches).toEqual([]);
      expect((yield* h.calls).map(({ operation }) => operation)).toEqual(["orgProjectPlace"]);
    }
  }),
);

it.effect("refuses unavailable and non-delegatable agents before registering a folder", () =>
  Effect.gen(function* () {
    const h = yield* makeHarness();
    for (const agent of [reviewer.instanceId, "missing"]) {
      expect(
        yield* call(
          "nabla_org_project_start",
          {
            projectId: project.id,
            text: "Work",
            agent,
            requestId: "start",
          },
          scopeFor(basicOrgThreadId),
        ).pipe(Effect.provide(h.layer)),
      ).toMatchObject({ code: "invalid_request" });
    }
    expect(h.launches).toEqual([]);
    expect((yield* h.calls).map(({ operation }) => operation)).toEqual([
      "orgProjectPlace",
      "orgProjectPlace",
    ]);
  }),
);

it.effect("names missing project save fields before calling Nabla", () =>
  Effect.gen(function* () {
    const harness = yield* makeHarness();
    for (const [params, field] of [
      [{ name: "Release" }, "requestId"],
      [{ id: "release", name: "Release" }, "baseRevision"],
      [{ requestId: "new" }, "name"],
    ] as const) {
      expect(
        yield* call("nabla_org_project_save", params, scopeFor(basicOrgThreadId)).pipe(
          Effect.provide(harness.layer),
        ),
      ).toMatchObject({
        code: "invalid_request",
        message: expect.stringContaining(field),
      });
    }
    expect(yield* harness.calls).toEqual([]);
  }),
);

it.effect("gives next steps for missing projects and revision conflicts", () =>
  Effect.gen(function* () {
    for (const [status, code, message] of [
      [404, "not_found", "Not found"],
      [409, "stale_revision", "This project changed. Check the latest version."],
      [409, "name_taken", "Choose a different project name."],
    ] as const) {
      const harness = yield* makeHarness({
        failure: NablaControlPlane.NablaControlPlaneHttpError.fromResponse(
          "orgProjectUpdate",
          status,
          JSON.stringify({ error: { code, message }, detail: message, current: project }),
        ),
      });
      const result = yield* call(
        "nabla_org_project_save",
        { id: project.id, name: "Next", baseRevision: "old" },
        scopeFor(basicOrgThreadId),
      ).pipe(Effect.provide(harness.layer));
      expect(result).toMatchObject({
        code: status === 404 ? "not_found" : "invalid_request",
        message,
        hint: expect.stringContaining("nabla_org_projects"),
      });
    }
  }),
);

it.effect("returns refused sends and claimed_by_other outcomes as normal tool results", () =>
  Effect.gen(function* () {
    const refused: NablaOrgMessageSendResponse = {
      state: "refused",
      code: "org_messages_disabled",
      note: "Agent messaging is turned off in this organization.",
    };
    const claimedByOther: NablaOrgClaimResponse = {
      state: "claimed_by_other",
      heldBy: [
        {
          id: "claim-9",
          holder: { address: "sess-2", agent: "Codex", personLabel: "Mina", mine: false },
          taskRef: null,
          paths: ["src/auth/session.ts"],
          note: "Changing token refresh",
          since: "2026-11-20T13:50:00Z",
          ends: "idle",
        },
      ],
      note: "Another session already claims this (see heldBy). Message it with nabla_org_message_send to agree who does what. Do not change these files or this task until it releases them or agrees.",
    };
    const harness = yield* makeHarness({
      sendResponse: refused,
      claimResponse: claimedByOther,
    });
    yield* Effect.gen(function* () {
      const scope = scopeFor(basicOrgThreadId);
      expect(
        yield* call(
          "nabla_org_message_send",
          { kind: "tell", to: "sess-2", text: "Hi", requestId: "req-r1" },
          scope,
        ),
      ).toEqual(refused);
      expect(
        yield* call(
          "nabla_org_claim",
          { paths: ["src/auth/**"], note: "Overlap", requestId: "req-r2" },
          scope,
        ),
      ).toEqual(claimedByOther);
    }).pipe(Effect.provide(harness.layer));
  }),
);

it.effect(
  "fails closed with not_in_organization before calling Nabla outside the org set, for subagents, Task threads, and standalone",
  () =>
    Effect.gen(function* () {
      const configured = yield* makeHarness();
      const standalone = yield* makeHarness({ orgThreads: [] });
      const blockedScopes: ReadonlyArray<
        readonly [string, McpInvocationContext.McpInvocationScope, typeof configured]
      > = [
        ["non-org thread", scopeFor(nonOrgThreadId), configured],
        ["subagent in org thread", scopeFor(basicOrgThreadId, { subagent: true }), configured],
        [
          "delegated Task thread",
          scopeFor(basicOrgThreadId, { capabilities: ["nabla"] }),
          configured,
        ],
        ["standalone empty directory", scopeFor(basicOrgThreadId), standalone],
      ];
      for (const [label, scope, harness] of blockedScopes) {
        for (const [tool, params] of ORG_TOOL_CALLS) {
          const result = yield* call(tool, params, scope).pipe(Effect.provide(harness.layer));
          expect(result, `${label} -> ${tool}`).toMatchObject({
            _tag: "NablaMcpFailure",
            code: "not_in_organization",
            message: NOT_IN_ORGANIZATION_MESSAGE,
          });
        }
      }
      expect(yield* configured.calls).toEqual([]);
      expect(yield* standalone.calls).toEqual([]);
    }),
);

it.effect("refuses unlisted nabla-* agents and invalid claim inputs before calling Nabla", () =>
  Effect.gen(function* () {
    const harness = yield* makeHarness();
    yield* Effect.gen(function* () {
      for (const [tool, params] of ORG_TOOL_CALLS) {
        expect(yield* call(tool, params, scopeFor(unlistedOrgThreadId)), tool).toMatchObject({
          _tag: "NablaMcpFailure",
          code: "agent_unknown",
        });
      }

      const scope = scopeFor(basicOrgThreadId);
      const invalidCalls: Array<readonly [keyof typeof NablaToolkit.tools, Schema.Json]> = [
        ["nabla_org_claim", { note: "Nothing claimed", requestId: "req-1" }],
        ["nabla_org_claim", { paths: [], note: "Empty paths", requestId: "req-2" }],
        [
          "nabla_org_claim",
          {
            paths: Array.from({ length: 21 }, (_, index) => `src/file-${index}.ts`),
            note: "Too many paths",
            requestId: "req-3",
          },
        ],
        ["nabla_org_claim", { paths: ["/abs/path.ts"], note: "Abs", requestId: "req-4" }],
        ["nabla_org_claim", { paths: ["../escape.ts"], note: "Parent", requestId: "req-5" }],
        ["nabla_org_claim", { paths: ["src/../escape.ts"], note: "Dotdot", requestId: "req-6" }],
        ["nabla_org_claim", { paths: ["src\\auth\\a.ts"], note: "Slash", requestId: "req-7" }],
        ["nabla_org_claim", { paths: ["C:src/auth.ts"], note: "Drive", requestId: "req-8" }],
        ["nabla_org_claim", { paths: ["a".repeat(201)], note: "Long path", requestId: "req-9" }],
        ["nabla_org_claim", { paths: ["src/\nauth.ts"], note: "Control", requestId: "req-10" }],
        ["nabla_org_claim", { taskRef: "task:1", note: "n".repeat(201), requestId: "req-11" }],
      ];
      for (const badId of ["", "  ", ".", ".."]) {
        invalidCalls.push(["nabla_org_claim_release", { claimId: badId }]);
      }
      for (const [tool, params] of invalidCalls) {
        expect(yield* call(tool, params, scope), `${tool} ${JSON.stringify(params)}`).toMatchObject(
          {
            _tag: "NablaMcpFailure",
            code: "invalid_request",
          },
        );
      }
      expect(yield* harness.calls).toEqual([]);

      // 200 code points including an astral emoji is accepted.
      expect(
        yield* call(
          "nabla_org_claim",
          { taskRef: "task:1", note: `${"n".repeat(199)}🚀`, requestId: "req-ok" },
          scope,
        ),
      ).toEqual({ state: "claimed", claim: sampleClaim });
    }).pipe(Effect.provide(harness.layer));
    expect(yield* harness.calls).toHaveLength(1);
  }),
);

it.effect.each([
  [
    "HTTP 404 not_in_organization",
    new NablaControlPlane.NablaControlPlaneHttpError({
      operation: "orgSessions",
      status: 404,
      code: "not_in_organization",
      message: NOT_IN_ORGANIZATION_MESSAGE,
    }),
    { code: "not_in_organization", message: NOT_IN_ORGANIZATION_MESSAGE },
  ],
  [
    "HTTP 404 not_found",
    new NablaControlPlane.NablaControlPlaneHttpError({
      operation: "orgClaimRelease",
      status: 404,
      code: "not_found",
      message: "Claim not found.",
    }),
    { code: "not_found", message: "Claim not found." },
  ],
  [
    "HTTP 403 task_thread",
    new NablaControlPlane.NablaControlPlaneHttpError({
      operation: "orgMessageSend",
      status: 403,
      code: "task_thread",
      message: "Task threads cannot use organization tools.",
    }),
    { code: "forbidden", message: "Task threads cannot use organization tools." },
  ],
  [
    "HTTP 429 rate_limited",
    new NablaControlPlane.NablaControlPlaneHttpError({
      operation: "orgClaim",
      status: 429,
      code: "rate_limited",
      message: "Too many claim writes.",
    }),
    { code: "invalid_request", message: "Too many claim writes." },
  ],
  [
    "HTTP 503 unavailable",
    new NablaControlPlane.NablaControlPlaneHttpError({
      operation: "orgClaims",
      status: 503,
      code: "unavailable",
      message: "Busy.",
    }),
    { code: "nabla_unavailable", message: "Busy." },
  ],
  [
    "timeout",
    new NablaControlPlane.NablaControlPlaneUnreachableError({
      operation: "orgSessions",
      reason: "timeout",
    }),
    { code: "nabla_unavailable", message: "Nabla is not reachable, so this call did not run." },
  ],
  [
    "unset control plane",
    new NablaControlPlane.NablaControlPlaneNotConfiguredError({ reason: "url_unset" }),
    { code: "nabla_unavailable", message: "Nabla is not reachable, so this call did not run." },
  ],
] as const)("maps %s from Nabla to the expected typed failure", ([, failure, expected]) =>
  Effect.gen(function* () {
    const harness = yield* makeHarness({ failure });
    for (const [tool, params] of ORG_TOOL_CALLS) {
      const result = yield* call(tool, params, scopeFor(agentOrgThreadId)).pipe(
        Effect.provide(harness.layer),
      );
      expect(result, tool).toMatchObject({ _tag: "NablaMcpFailure", ...expected });
    }
  }),
);

it.effect("forwards ask/tell fields and attaches pending notices to sessions, claims, and claim", () =>
  Effect.gen(function* () {
    const waitingReply: NablaOrgMessageSendResponse = {
      id: "om_ask1",
      to: "sess-2",
      state: "delivered",
      deadlineAt: "2026-12-31T05:20:00Z",
      note: "You are woken once, when all your answers are in or at 05:20 UTC.",
    };
    const pendingNotices = {
      text: "## Notices from other sessions\n- [2026-12-31 04:00 UTC] Codex",
      ids: ["om_n1"],
      notices: [
        {
          id: "om_n1",
          kind: "tell" as const,
          from: { address: "sess-2", agent: "Codex" },
          sentAt: "2026-12-31T04:00:00Z",
          text: "Rebased dev.",
        },
      ],
    };
    const harness = yield* makeHarness({
      sendResponse: waitingReply,
      noticesResponse: pendingNotices,
    });
    const scope = scopeFor(basicOrgThreadId);
    yield* Effect.gen(function* () {
      expect(
        yield* call(
          "nabla_org_message_send",
          {
            kind: "ask",
            to: "sess-2",
            text: "Can I touch auth?",
            about: "auth-lock",
            waitMinutes: 30,
            otherwise: "Wait until next sprint.",
            requestId: "req-ask-1",
          },
          scope,
        ),
      ).toEqual(waitingReply);

      expect(yield* call("nabla_org_sessions", {}, scope)).toEqual({
        ...sessionsResponse,
        notices: pendingNotices.text,
      });
      expect(yield* call("nabla_org_claims", {}, scope)).toEqual({
        claims: [sampleClaim],
        notices: pendingNotices.text,
      });
      expect(
        yield* call(
          "nabla_org_claim",
          { paths: ["src/auth/**"], note: "Token refresh", requestId: "req-c9" },
          scope,
        ),
      ).toEqual({
        state: "claimed",
        claim: sampleClaim,
        notices: pendingNotices.text,
      });
    }).pipe(Effect.provide(harness.layer));

    const recorded = yield* harness.calls;
    expect(recorded[0]).toEqual({
      operation: "orgMessageSend",
      request: {
        threadId: basicOrgThreadId,
        agentId: "basic:claudeAgent",
        kind: "ask",
        to: "sess-2",
        text: "Can I touch auth?",
        about: "auth-lock",
        waitMinutes: 30,
        otherwise: "Wait until next sprint.",
        replyTo: null,
        requestId: "req-ask-1",
      },
    });
    expect(recorded.filter((entry) => entry.operation === "orgNoticesAck")).toHaveLength(3);
  }),
);
