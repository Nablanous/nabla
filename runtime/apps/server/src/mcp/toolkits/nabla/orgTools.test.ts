import { expect, it } from "@effect/vitest";
import {
  EnvironmentId,
  type NablaEngineAgent,
  NablaInstanceId,
  type NablaOrgClaimResponse,
  type NablaOrgMessageSendResponse,
  ProviderInstanceId,
  ThreadId,
} from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Ref from "effect/Ref";
import type * as Schema from "effect/Schema";
import * as Stream from "effect/Stream";

import * as NablaAgentDirectory from "../../../nabla/NablaAgentDirectory.ts";
import * as NablaControlPlane from "../../../nabla/NablaControlPlane.ts";
import * as NablaOrgDirectory from "../../../nabla/NablaOrgDirectory.ts";
import * as NablaToolFiles from "../../../nabla/NablaToolFiles.ts";
import * as ThreadManagement from "../../../orchestration-v2/ThreadManagementService.ts";
import * as ProviderRegistry from "../../../provider/ProviderRegistry.ts";
import * as McpInvocationContext from "../../McpInvocationContext.ts";
import * as McpToolAccess from "../../McpToolAccess.ts";
import { liveThreadShell } from "../../McpToolAccess.testkit.ts";
import * as NablaHandlers from "./handlers.ts";
import { NOT_IN_ORGANIZATION_MESSAGE } from "./orgTools.ts";
import { NablaToolkit } from "./tools.ts";

const environmentId = EnvironmentId.make("environment:nabla-org");
const basicOrgThreadId = ThreadId.make("thread:org-basic");
const agentOrgThreadId = ThreadId.make("thread:org-agent");
const nonOrgThreadId = ThreadId.make("thread:personal");
const unlistedOrgThreadId = ThreadId.make("thread:org-unlisted");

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
  ["nabla_org_message_send", { to: "sess-2", text: "Hold off on auth.", requestId: "req-m1" }],
  ["nabla_org_claims", {}],
  ["nabla_org_claim", { paths: ["src/auth/**"], note: "Token refresh", requestId: "req-c1" }],
  ["nabla_org_claim_release", { claimId: "claim-1" }],
];

const sessionsResponse = {
  project: "web-app",
  sessions: [
    {
      address: "sess-2",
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

const makeHarness = Effect.fn("makeOrgHarness")(function* (
  options: {
    readonly orgThreads?: ReadonlyArray<string>;
    readonly failure?: NablaControlPlane.NablaControlPlaneError;
    readonly sendResponse?: NablaOrgMessageSendResponse;
    readonly claimResponse?: NablaOrgClaimResponse;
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
      listed.replace({ revision: "r1", agents: [reviewer], installed: [] }),
    ),
  ).pipe(Layer.provide(NablaAgentDirectory.layer));
  const orgThreads = options.orgThreads ?? [
    basicOrgThreadId,
    agentOrgThreadId,
    unlistedOrgThreadId,
  ];
  const layer = McpToolAccess.HandlersLayer.layer(NablaHandlers.layer).pipe(
    Layer.provideMerge(
      Layer.mergeAll(
        agentDirectory,
        NablaOrgDirectory.layerStatic(orgThreads),
        Layer.mock(NablaToolFiles.NablaToolFiles)({}),
        Layer.mock(ProviderRegistry.ProviderRegistry)({}),
        Layer.mock(ThreadManagement.ThreadManagementService)({
          getThreadShell: (threadId) => Effect.succeed(shells.get(threadId) ?? null),
        }),
        Layer.mock(NablaControlPlane.NablaControlPlane)({
          orgThreads: () => answer("orgThreads", undefined, { threads: orgThreads }),
          orgSessions: (request) => answer("orgSessions", request, sessionsResponse),
          orgMessageSend: (request) =>
            answer("orgMessageSend", request, options.sendResponse ?? heldSendResponse),
          orgClaims: (request) => answer("orgClaims", request, { claims: [sampleClaim] }),
          orgClaim: (request) =>
            answer(
              "orgClaim",
              request,
              options.claimResponse ?? { state: "claimed" as const, claim: sampleClaim },
            ),
          orgClaimRelease: (request) =>
            answer("orgClaimRelease", request, { state: "released" as const }),
        }),
      ),
    ),
  );
  return { calls: Ref.get(calls), layer };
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

it.effect("forwards all five organization tools as basic and specialized callers", () =>
  Effect.gen(function* () {
    const harness = yield* makeHarness();
    yield* Effect.gen(function* () {
      for (const threadId of [basicOrgThreadId, agentOrgThreadId]) {
        const scope = scopeFor(threadId);
        expect(yield* call("nabla_org_sessions", {}, scope)).toEqual(sessionsResponse);
        expect(
          yield* call(
            "nabla_org_message_send",
            { to: "sess-2", text: "Hold off on auth.", requestId: "req-1" },
            scope,
          ),
        ).toEqual(heldSendResponse);
        expect(
          yield* call(
            "nabla_org_message_send",
            { to: "sess-2", text: "Thanks.", replyTo: "msg-0", requestId: "req-2" },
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
      }
    }).pipe(Effect.provide(harness.layer));

    const expectedFor = (threadId: ThreadId, agentId: string) => [
      { operation: "orgSessions", request: { threadId, agentId } },
      {
        operation: "orgMessageSend",
        request: {
          threadId,
          agentId,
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
    ];
    expect(yield* harness.calls).toEqual([
      ...expectedFor(basicOrgThreadId, "basic:claudeAgent"),
      ...expectedFor(agentOrgThreadId, "code_reviewer"),
    ]);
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
          { to: "sess-2", text: "Hi", requestId: "req-r1" },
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
