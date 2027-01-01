import * as NodeHttpServer from "@effect/platform-node/NodeHttpServer";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import {
  CommandId,
  NablaInstanceId,
  ProviderDriverKind,
  ProviderInstanceId,
  ThreadId,
} from "@nabla-engine/contracts";
import * as IdAllocator from "@nabla-engine/provider-core/server/IdAllocator";
import * as Cause from "effect/Cause";
import * as Context from "effect/Context";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as Fiber from "effect/Fiber";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import * as Queue from "effect/Queue";
import * as Tracer from "effect/Tracer";
import * as NetAddress from "effect/net/NetAddress";
import * as TestClock from "effect/testing/TestClock";
import {
  FetchHttpClient,
  HttpClient,
  HttpClientError,
  type HttpClientRequest,
  HttpClientResponse,
  HttpServer,
  HttpServerRequest,
  HttpServerResponse,
} from "effect/http";
import { describe } from "vite-plus/test";

import * as HostProcess from "@nabla-engine/shared/HostProcess";

import * as NablaConfig from "./NablaConfig.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";
import * as NablaLoopbackPeer from "./NablaLoopbackPeer.ts";

// A fixture, not a real key: tests assert it never leaves the request header.
const KEY = "connection-key-fixture-4f1d";
const ORIGIN = "http://127.0.0.1:8100";
const PREFIX = "/api/connections/chat-engine/engine";

const agent = {
  agentId: "code_reviewer",
  instanceId: "nabla-code_reviewer",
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
const entry = {
  id: "notes/2026",
  title: "Prefers small commits",
  body: "Split refactors from behavior changes.",
  kind: "personal",
  tags: ["git"],
  createdAt: "2026-11-16T00:00:00.000Z",
  updatedAt: "2026-11-16T00:00:00.000Z",
  source: "engine:thread-1",
};
const overlayRequest = {
  agentId: "code_reviewer",
  revision: 3,
  threadId: "thread-1",
  instanceId: NablaInstanceId.make("nabla-code_reviewer"),
  model: "claude-sonnet-5-5",
  runtimeMode: "full-access",
  cwd: "C:/work/repo",
} as const;
const nextPlanRequest = {
  threadId: "thread-1",
  instanceId: ProviderInstanceId.make("claudeAgent"),
  agentId: null,
  model: "claude-sonnet-5-5",
  effort: "high",
  startedAt: "2026-12-25T12:00:00.000Z",
  resetAt: null,
  text: "Fix the failing test",
  runtimeMode: "full-access",
  interactionMode: "default",
} as const;
const admissionRequest = {
  phase: "turn.start",
  threadId: "thread-1",
  runId: "run-1",
  attemptId: "attempt-1",
  instanceId: ProviderInstanceId.make("claudeAgent"),
  driver: ProviderDriverKind.make("claudeAgent"),
  agentId: null,
  model: "claude-sonnet-5-5",
  homePath: null,
  envNames: ["ANTHROPIC_BASE_URL"],
  transport: "cli",
  endpoint: null,
  runtimeMode: "full-access",
  threadCreatedBy: "user",
  threadCreationSource: "composer",
  messageId: "message-1",
  messageCreatedBy: "user",
  messageCreationSource: "composer",
  subagent: false,
  parentThreadId: null,
  lineage: { rootThreadId: "thread-1", ancestors: [], truncated: false, launchedByThreadId: null },
  delegatedFromThreadId: null,
  interactionMode: "default",
  effort: "high",
} as const;
const caller = { threadId: "thread-1", agentId: "basic:claudeAgent" };

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

interface SentRequest {
  readonly method: string;
  readonly url: URL;
  readonly headers: Readonly<Record<string, string>>;
  readonly body: string;
}

const configFor = (keyFile: string, overrides: Partial<NablaConfig.NablaConfig["Service"]> = {}) =>
  Layer.succeed(
    NablaConfig.NablaConfig,
    NablaConfig.NablaConfig.of({
      configured: true,
      controlPlaneUrl: ORIGIN,
      connectionId: "chat-engine",
      connectionKeyFile: keyFile,
      agentPollInterval: Duration.seconds(10),
      embedSecretFile: undefined,
      frameAncestors: [],
      engineInstance: undefined,
      ...overrides,
    }),
  );

const writeKeyFile = Effect.fn(function* (content: string) {
  const fileSystem = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const directory = yield* fileSystem.makeTempDirectoryScoped({
    prefix: "nabla-engine-nabla-key-",
  });
  const keyFile = path.join(directory, "engine.key");
  yield* fileSystem.writeFileString(keyFile, content);
  return keyFile;
});

/** The control plane against a fake Nabla that answers with `answer` and records each request. */
const makeControlPlane = Effect.fn(function* (
  answer: (
    request: HttpClientRequest.HttpClientRequest,
    url: URL,
  ) => Effect.Effect<Response, HttpClientError.HttpClientError>,
  overrides: Partial<NablaConfig.NablaConfig["Service"]> = {},
) {
  const keyFile = yield* writeKeyFile(`  ${KEY}\n`);
  const sent: Array<SentRequest> = [];
  const httpClient = HttpClient.make((request, url) => {
    sent.push({
      method: request.method,
      url,
      headers: request.headers,
      body: request.body._tag === "Uint8Array" ? new TextDecoder().decode(request.body.body) : "",
    });
    return answer(request, url).pipe(
      Effect.map((response) => HttpClientResponse.fromWeb(request, response)),
    );
  });
  const context = yield* Layer.build(
    NablaControlPlane.layer.pipe(
      Layer.provide(Layer.succeed(HttpClient.HttpClient, httpClient)),
      Layer.provide(configFor(keyFile, overrides)),
    ),
  );
  return { controlPlane: Context.get(context, NablaControlPlane.NablaControlPlane), sent, keyFile };
});

describe("NablaControlPlane", () => {
  it.effect("distinguishes an older Inbox from a question already waiting", () =>
    Effect.gen(function* () {
      const report = { id: "r", created: true };
      const duplicate = { ...report, question: "duplicate", note: "Already waiting." };
      let older = true;
      const { controlPlane, sent } = yield* makeControlPlane(() =>
        Effect.succeed(json(200, older ? report : duplicate)),
      );
      const request = {
        threadId: "thread-1",
        agentId: "basic:claudeAgent",
        title: "Review",
        body: "Ready.",
        reportKey: "one",
        question: "Which?",
      };
      expect(yield* controlPlane.inboxSubmit(request)).toMatchObject({
        ...report,
        note: expect.stringContaining("only the report"),
      });
      expect(JSON.parse(sent[0]!.body)).toEqual(request);
      older = false;
      expect(yield* controlPlane.inboxSubmit({ ...request, reportKey: "two" })).toEqual(duplicate);
      // A thread id that the wire would hash cannot be used for a return message.
      const refused = yield* Effect.flip(
        controlPlane.inboxSubmit({ ...request, threadId: "x".repeat(154) }),
      );
      expect(refused).toMatchObject({ code: "invalid_request" });
      expect(sent).toHaveLength(2);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("calls each contract route with the trimmed connection key", () =>
    Effect.gen(function* () {
      const answers: Record<string, unknown> = {
        [`GET ${PREFIX}/agents`]: { revision: "r1", agents: [agent] },
        [`POST ${PREFIX}/overlay`]: {
          agentId: "code_reviewer",
          revision: 3,
          instructions: "Soul, then skills.",
          mcpServers: {
            "nabla-design": { type: "stdio", command: "python.exe", args: ["-I"], env: {} },
          },
          allowedTools: ["mcp__nabla-design__*"],
          disallowedTools: [],
          additionalDirectories: [],
          model: null,
          effort: null,
          runtimeModeCeiling: null,
          refusal: null,
        },
        [`POST ${PREFIX}/admit`]: {
          decision: "allow",
          ticket: "ticket-1",
          billingClass: "subscription",
          reason: null,
        },
        [`POST ${PREFIX}/memory/search`]: { entries: [entry] },
        [`GET ${PREFIX}/memory/notes%2F2026`]: { entry },
        [`POST ${PREFIX}/memory/notes%2F2026/ask`]: {
          id: "notes/2026",
          name: "Launch budget",
          state: "waiting",
          note: "A person decides.",
        },
        [`POST ${PREFIX}/memory`]: {
          entry: { ...entry, category: "procedure" },
          replaces: "mem_0123456789abcdef0123456789abcdef",
        },
        [`DELETE ${PREFIX}/memory/notes%2F2026`]: { ok: true },
        [`POST ${PREFIX}/memory/start`]: { text: "## Memory\n2 memories.", previousChat: "open" },
        [`POST ${PREFIX}/skills/search`]: {
          skills: [{ name: "review", title: "Review", description: "Reviews a diff." }],
        },
        [`GET ${PREFIX}/skills/review`]: { name: "review", title: "Review", body: "Steps." },
        [`POST ${PREFIX}/skills`]: { id: "review", version: "a".repeat(64), published: false },
        [`POST ${PREFIX}/inbox`]: { id: "inbox-1", created: true },
      };
      const { controlPlane, sent } = yield* makeControlPlane((request, url) =>
        Effect.succeed(json(200, answers[`${request.method} ${url.pathname}`] ?? null)),
      );

      const agents = yield* controlPlane.listAgents();
      yield* controlPlane.overlay(overlayRequest);
      const admission = yield* controlPlane.admit(admissionRequest);
      yield* controlPlane.memorySearch({ ...caller, query: "commits", limit: 5 });
      yield* controlPlane.memorySearch({
        ...caller,
        query: "commits",
        category: "decision",
        limit: 5,
      });
      yield* controlPlane.memoryRead({ ...caller, entryId: "notes/2026" });
      const reason = "The launch plan needs its budget.";
      expect(
        yield* controlPlane.memoryAsk({ ...caller, entryId: "notes/2026", reason }),
      ).toMatchObject({ name: "Launch budget", state: "waiting" });
      expect(JSON.parse(sent.at(-1)!.body)).toEqual({ ...caller, reason });
      yield* controlPlane.memoryWrite({
        ...caller,
        title: "Prefers small commits",
        body: "Split refactors.",
        tags: ["git"],
        kind: "personal",
        category: "procedure",
        replaces: "mem_0123456789abcdef0123456789abcdef",
      });
      yield* controlPlane.memoryForget({ ...caller, entryId: "notes/2026" });
      const start = { ...caller, query: "Review the diff", previousThreadId: "thread-0" };
      expect(yield* controlPlane.memoryStart(start)).toEqual({
        text: "## Memory\n2 memories.",
        previousChat: "open",
      });
      expect(JSON.parse(sent.at(-1)!.body)).toEqual(start);
      yield* controlPlane.skillsSearch({ query: "review", limit: 3 });
      const skill = yield* controlPlane.skillsRead({ name: "review" });
      const save = {
        ...caller,
        id: "review",
        name: "Review",
        description: "Check a diff",
        instructions: "Read it.",
      };
      const saved = yield* controlPlane.skillsSave(save);
      expect(saved.version).toBe("a".repeat(64));
      expect(JSON.parse(sent.at(-1)!.body)).toEqual(save);
      const inbox = yield* controlPlane.inboxSubmit({
        ...caller,
        title: "Review done",
        body: "No findings.",
        reportKey: "thread-1:review",
      });

      expect(agents.agents[0]?.instanceId).toBe("nabla-code_reviewer");
      expect(admission).toEqual({
        decision: "allow",
        ticket: "ticket-1",
        billingClass: "subscription",
        reason: null,
      });
      expect(skill.body).toBe("Steps.");
      expect(inbox).toEqual({ id: "inbox-1", created: true });
      const callerQuery = "?threadId=thread-1&agentId=basic%3AclaudeAgent";
      expect(sent.map(({ method, url }) => `${method} ${url.href}`)).toEqual([
        `GET ${ORIGIN}${PREFIX}/agents`,
        `POST ${ORIGIN}${PREFIX}/overlay`,
        `POST ${ORIGIN}${PREFIX}/admit`,
        `POST ${ORIGIN}${PREFIX}/memory/search`,
        `POST ${ORIGIN}${PREFIX}/memory/search`,
        `GET ${ORIGIN}${PREFIX}/memory/notes%2F2026${callerQuery}`,
        `POST ${ORIGIN}${PREFIX}/memory/notes%2F2026/ask`,
        `POST ${ORIGIN}${PREFIX}/memory`,
        `DELETE ${ORIGIN}${PREFIX}/memory/notes%2F2026${callerQuery}`,
        `POST ${ORIGIN}${PREFIX}/memory/start`,
        `POST ${ORIGIN}${PREFIX}/skills/search`,
        `GET ${ORIGIN}${PREFIX}/skills/review`,
        `POST ${ORIGIN}${PREFIX}/skills`,
        `POST ${ORIGIN}${PREFIX}/inbox`,
      ]);
      expect(JSON.parse(sent[4]!.body)).toEqual({
        ...caller,
        query: "commits",
        category: "decision",
        limit: 5,
      });
      expect(JSON.parse(sent[7]!.body)).toEqual({
        ...caller,
        title: "Prefers small commits",
        body: "Split refactors.",
        tags: ["git"],
        kind: "personal",
        category: "procedure",
        replaces: "mem_0123456789abcdef0123456789abcdef",
      });
      for (const request of sent) {
        expect(request.headers["x-nabla-connection-key"]).toBe(KEY);
        expect(request.headers.accept).toBe("application/json");
      }
      expect(JSON.parse(sent[1]!.body)).toEqual(overlayRequest);
      expect(JSON.parse(sent[2]!.body)).toEqual(admissionRequest);
      expect(sent[2]!.headers["content-type"]).toBe("application/json");
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("reads Core team aliases without taking over an existing agent id", () =>
    Effect.gen(function* () {
      const lead = {
        ...agent,
        kind: "squad",
        teamId: "review",
        squadId: "wrong",
        agentId: "squad--review",
        instanceId: "nabla-squad--review",
      };
      const other = { ...agent, agentId: "team--review", instanceId: "nabla-team--review" };
      const replies = [[lead], [lead, other], [{ ...lead, instanceId: "nabla-wrong" }]];
      const { controlPlane } = yield* makeControlPlane(() =>
        Effect.succeed(json(200, { revision: "r2", agents: replies.shift() })),
      );
      expect((yield* controlPlane.listAgents()).agents).toMatchObject([
        { kind: "team", teamId: "review", agentId: "squad--review" },
      ]);
      expect((yield* controlPlane.listAgents()).agents).toEqual([other]);
      expect((yield* controlPlane.listAgents()).agents).toEqual([]);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("calls the team routes as the caller, with ids as single path segments", () =>
    Effect.gen(function* () {
      const run = {
        runId: "run-7",
        teamId: "release/review",
        status: "running",
        startedAt: "2026-11-16T10:00:00Z",
        finishedAt: null,
        nodes: [{ id: "review", status: "running" }],
        output: null,
        problems: [],
      };
      const answers: Record<string, unknown> = {
        [`GET ${PREFIX}/teams`]: {
          teams: [
            {
              id: "release/review",
              name: "Release review",
              description: "Reviews a release branch",
              agents: ["code_reviewer"],
              nodes: [
                {
                  id: "review",
                  kind: "agent",
                  role: "Reviewer",
                  agents: ["code_reviewer"],
                  permission: null,
                },
              ],
            },
          ],
        },
        [`POST ${PREFIX}/teams/release%2Freview/run-requests`]: {
          requestId: "rr-1",
          status: "pending_approval",
          approveIn: "Nabla Inbox",
        },
        [`GET ${PREFIX}/run-requests/rr-1`]: {
          requestId: "rr-1",
          squadId: "release/review",
          status: "approved",
          runId: "run-7",
          reason: null,
        },
        [`GET ${PREFIX}/runs/run-7`]: run,
        [`POST ${PREFIX}/runs/run-7/cancel`]: { ok: true, status: "stopped" },
      };
      const { controlPlane, sent } = yield* makeControlPlane((request, url) =>
        Effect.succeed(json(200, answers[`${request.method} ${url.pathname}`] ?? null)),
      );
      const runRequest = {
        ...caller,
        query: "Review the release branch.",
        workspace: "C:/work/repo",
        permission: "edits",
        threadTitle: "Release review",
      } as const;

      expect((yield* controlPlane.teamsList()).teams[0]?.agents).toEqual(["code_reviewer"]);
      expect(
        yield* controlPlane.teamRunRequest({ ...runRequest, teamId: "release/review" }),
      ).toEqual({ requestId: "rr-1", status: "pending_approval", approveIn: "Nabla Inbox" });
      expect(yield* controlPlane.runRequestStatus({ ...caller, requestId: "rr-1" })).toMatchObject({
        teamId: "release/review",
        status: "approved",
        runId: "run-7",
      });
      expect(yield* controlPlane.runStatus({ ...caller, runId: "run-7" })).toEqual(run);
      expect(yield* controlPlane.runCancel({ ...caller, runId: "run-7" })).toEqual({
        ok: true,
        status: "stopped",
      });

      const callerQuery = "?threadId=thread-1&agentId=basic%3AclaudeAgent";
      expect(sent.map(({ method, url }) => `${method} ${url.href}`)).toEqual([
        `GET ${ORIGIN}${PREFIX}/teams`,
        `POST ${ORIGIN}${PREFIX}/teams/release%2Freview/run-requests`,
        `GET ${ORIGIN}${PREFIX}/run-requests/rr-1${callerQuery}`,
        `GET ${ORIGIN}${PREFIX}/runs/run-7${callerQuery}`,
        `POST ${ORIGIN}${PREFIX}/runs/run-7/cancel`,
      ]);
      for (const request of sent) {
        expect(request.headers["x-nabla-connection-key"]).toBe(KEY);
      }
      // The team id names the route only; the body is the contract's.
      expect(JSON.parse(sent[1]!.body)).toEqual(runRequest);
      expect(JSON.parse(sent[4]!.body)).toEqual(caller);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("sends ids outside Nabla's rule as one digest form on every route", () =>
    Effect.gen(function* () {
      // Interface 4.3: what Nabla answers 400 for.
      const threadRule = /^[A-Za-z0-9][A-Za-z0-9_.:%-]{0,152}$/u;
      const runRule = /^[A-Za-z0-9][A-Za-z0-9_.:%-]{0,511}$/u;
      // A delegate_task child's ids, built from the key the calling agent chose.
      const childOf = (key: string) => {
        const threadId = IdAllocator.derive.delegatedTaskThread({
          commandId: CommandId.make(
            `command:mcp:aafffab1-e811-458a-ae83-558e542c61ff:delegate-task:${encodeURIComponent(key)}`,
          ),
        });
        const runId = IdAllocator.derive.run({ threadId, ordinal: 1 });
        const attemptId = IdAllocator.derive.runAttempt({ runId, attemptOrdinal: 1 });
        return { threadId, runId, attemptId };
      };
      const { controlPlane, sent } = yield* makeControlPlane(() =>
        Effect.succeed(json(503, { error: { code: "unavailable", message: "Not now." } })),
      );
      const sentBody = (index: number) => JSON.parse(sent[index]!.body) as Record<string, unknown>;

      // Too long; a character Nabla does not take; Hangul, too long once encoded; and a key whose
      // run and attempt ids pass 512 characters.
      const keys = ["a".repeat(61), "ok!", "리뷰-작업-1", "검".repeat(20)];
      let parentThreadId = "645a16f7-8041-4811-a71a-737bc359317d";
      const wire = new Map<string, unknown>([[parentThreadId, parentThreadId]]);
      for (const key of keys) {
        const child = childOf(key);
        yield* Effect.exit(
          controlPlane.admit({ ...admissionRequest, ...child, parentThreadId, subagent: true }),
        );
        const admitted = sentBody(sent.length - 1);
        expect(admitted.threadId, key).toMatch(threadRule);
        expect(admitted.runId, key).toMatch(runRule);
        expect(admitted.attemptId, key).toMatch(runRule);
        expect(admitted.parentThreadId, key).toBe(wire.get(parentThreadId));
        wire.set(child.threadId, admitted.threadId);
        parentThreadId = child.threadId;
      }
      expect(new Set(wire.values()).size).toBe(keys.length + 1);

      // Memory, Inbox and teams key the thread as /admit and /overlay do.
      sent.length = 0;
      const { threadId } = childOf("ok!");
      const caller = { threadId, agentId: "helper" };
      const calls: ReadonlyArray<Effect.Effect<unknown, NablaControlPlane.NablaControlPlaneError>> =
        [
          controlPlane.overlay({ ...overlayRequest, threadId }),
          controlPlane.memorySearch({ ...caller, query: "commits", limit: 5 }),
          controlPlane.memoryRead({ ...caller, entryId: "notes" }),
          controlPlane.memoryAsk({ ...caller, entryId: "notes", reason: "r" }),
          controlPlane.memoryWrite({ ...caller, title: "t", body: "b", tags: [], kind: "task" }),
          controlPlane.memoryForget({ ...caller, entryId: "notes" }),
          controlPlane.memoryStart({ ...caller, query: "q", previousThreadId: threadId }),
          controlPlane.inboxSubmit({ ...caller, title: "t", body: "b", reportKey: "k" }),
          controlPlane.teamRunRequest({
            ...caller,
            teamId: "review",
            query: "q",
            workspace: null,
            permission: "plan",
            threadTitle: null,
          }),
          controlPlane.runRequestStatus({ ...caller, requestId: "rr-1" }),
          controlPlane.runStatus({ ...caller, runId: "run-7" }),
          controlPlane.runCancel({ ...caller, runId: "run-7" }),
          controlPlane.nextPlan({ ...nextPlanRequest, threadId }),
          controlPlane.folderTrust({ threadId, folder: "C:/work/repo" }),
        ];
      for (const call of calls) yield* Effect.exit(call);
      expect(
        sent.map(({ url, body }) => url.searchParams.get("threadId") ?? JSON.parse(body).threadId),
      ).toEqual(calls.map(() => wire.get(threadId)));
      const start = sent.find(({ url }) => url.pathname.endsWith("/memory/start"))!;
      expect(JSON.parse(start.body).previousThreadId).toBe(wire.get(threadId));
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("asks /folder-trust what a folder may start, for a thread or for none", () =>
    Effect.gen(function* () {
      const answer = { agents: { claude: "trusted", "a-later-agent": "ask" }, roots: ["C:/work"] };
      const { controlPlane, sent } = yield* makeControlPlane(() =>
        Effect.succeed(json(200, answer)),
      );
      const folder = "C:/work/My Repo";
      const threadId = ThreadId.make("thread-1");
      expect(yield* controlPlane.folderTrust({ threadId, folder })).toEqual(answer);
      expect(yield* controlPlane.folderTrust({ folder })).toEqual(answer);
      expect(sent.map(({ method, url }) => `${method} ${url.href}`)).toEqual(
        Array.from({ length: 2 }, () => `POST ${ORIGIN}${PREFIX}/folder-trust`),
      );
      expect(sent.map(({ body }) => JSON.parse(body))).toEqual([{ threadId, folder }, { folder }]);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("asks /next-plan where a turn at its plan's limit goes on", () =>
    Effect.gen(function* () {
      const next = {
        next: {
          instanceId: ProviderInstanceId.make("codex"),
          model: "gpt-test",
          effort: "max",
        },
        why: null,
        from: "Claude Code",
        to: "Codex",
      };
      const { controlPlane, sent } = yield* makeControlPlane(() => Effect.succeed(json(200, next)));
      expect(yield* controlPlane.nextPlan(nextPlanRequest)).toEqual(next);
      expect(`${sent[0]!.method} ${sent[0]!.url.href}`).toBe(`POST ${ORIGIN}${PREFIX}/next-plan`);
      expect(sent[0]!.headers["x-nabla-connection-key"]).toBe(KEY);
      expect(JSON.parse(sent[0]!.body)).toEqual(nextPlanRequest);

      const stays = { next: null, why: "no_room", from: "Claude Code", to: null };
      const { controlPlane: full } = yield* makeControlPlane(() =>
        Effect.succeed(json(200, stays)),
      );
      expect(yield* full.nextPlan(nextPlanRequest)).toEqual(stays);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("reports a turn's usage to /usage with the ids the door saw", () =>
    Effect.gen(function* () {
      const { controlPlane, sent } = yield* makeControlPlane(() =>
        Effect.succeed(json(200, { recorded: true })),
      );
      const report = {
        threadId: "thread-1",
        runId: "run-1",
        attemptId: "attempt-1",
        providerTurnId: "provider-turn-1",
        status: "completed",
        startedAt: "2026-11-19T00:00:00.000Z",
        completedAt: "2026-11-19T00:00:05.000Z",
        instanceId: ProviderInstanceId.make("claudeAgent"),
        driver: ProviderDriverKind.make("claudeAgent"),
        agentId: null,
        model: "claude-sonnet-5-5",
        turnTokenUsage: {
          inputTokens: 1200,
          outputTokens: 80,
          cachedInputTokens: 1000,
          cacheCreationTokens: null,
          reasoningTokens: null,
          usageStatus: "complete",
          models: ["claude-sonnet-5-5"],
          hasSubagents: true,
          otherUsage: { inputTokens: 900, outputTokens: 40 },
        },
        workspacePath: "C:/work/repo",
        subagent: false,
        parentThreadId: null,
      } as const;
      expect(yield* controlPlane.usageReport(report)).toEqual({ recorded: true });
      expect(`${sent[0]!.method} ${sent[0]!.url.href}`).toBe(`POST ${ORIGIN}${PREFIX}/usage`);
      expect(sent[0]!.headers["x-nabla-connection-key"]).toBe(KEY);
      expect(JSON.parse(sent[0]!.body)).toEqual(report);

      // A delegated child's ids go in the digest form /admit sent for the same turn.
      const threadId = `thread:delegated-task:${"a".repeat(200)}`;
      const runId = `run:thread:${encodeURIComponent(threadId)}:ordinal:1`;
      yield* Effect.exit(
        controlPlane.admit({
          ...admissionRequest,
          threadId,
          runId,
          attemptId: null,
          parentThreadId: threadId,
        }),
      );
      yield* controlPlane.usageReport({
        ...report,
        threadId,
        runId,
        parentThreadId: threadId,
        providerTurnId: "x".repeat(600),
      });
      const admitted = JSON.parse(sent[1]!.body) as Record<string, unknown>;
      const reported = JSON.parse(sent[2]!.body) as Record<string, unknown>;
      expect(reported.threadId).toBe(admitted.threadId);
      expect(reported.runId).toBe(admitted.runId);
      expect(reported.parentThreadId).toBe(admitted.threadId);
      expect(reported.providerTurnId).toMatch(/^h-[0-9a-z]+$/u);

      const { controlPlane: refusing } = yield* makeControlPlane(() =>
        Effect.succeed(json(200, { recorded: "yes" })),
      );
      expect((yield* Effect.flip(refusing.usageReport(report)))._tag).toBe(
        "NablaControlPlaneDecodeError",
      );
    }).pipe(Effect.scoped, Effect.provide(NodeServices.layer)),
  );

  it.effect("keeps only the reporting setting and receipt on the engine routes", () =>
    Effect.gen(function* () {
      const { controlPlane, sent } = yield* makeControlPlane((request) =>
        Effect.succeed(
          json(
            200,
            request.method === "GET"
              ? { reports: "ask", account: "omit@example.invalid" }
              : { id: "rep_test", status: "waiting", outgoing: "omit" },
          ),
        ),
      );
      expect(yield* controlPlane.reportSettings()).toEqual({ reports: "ask" });
      const report = {
        thread_id: "thread-one",
        by: "agent",
        kind: "bug",
        area: "chat",
        severity: "slows",
        title: "Stuck",
        happened: "The tab froze.",
        expected: "",
        excerpt: "User: local preview only",
        agent: { provider: "codex", model: "demo" },
      } as const;
      expect(yield* controlPlane.reportProblem(report)).toEqual({
        id: "rep_test",
        status: "waiting",
      });
      expect(sent.map(({ method, url }) => [method, url.pathname])).toEqual([
        ["GET", PREFIX + "/share"],
        ["POST", PREFIX + "/share/reports"],
      ]);
      expect(JSON.parse(sent[1]!.body)).toEqual(report);
      for (const status of [429, 200]) {
        const { controlPlane: echo } = yield* makeControlPlane(() =>
          Effect.succeed(json(status, { error: { code: "rejected", message: report.excerpt } })),
        );
        const failure = yield* Effect.flip(echo.reportProblem(report));
        expect(failure._tag).toBe(
          status === 429 ? "NablaControlPlaneHttpError" : "NablaControlPlaneDecodeError",
        );
        expect(JSON.stringify(failure)).not.toContain(report.excerpt);
        expect(Cause.pretty(Cause.fail(failure))).not.toContain(report.excerpt);
      }
      const { controlPlane: offline } = yield* makeControlPlane((request) =>
        Effect.fail(
          new HttpClientError.HttpClientError({
            reason: new HttpClientError.TransportError({ request, cause: report.excerpt }),
          }),
        ),
      );
      const unavailable = yield* Effect.flip(offline.reportProblem(report));
      expect(unavailable._tag).toBe("NablaControlPlaneUnreachableError");
      expect(JSON.stringify(unavailable)).not.toContain(report.excerpt);
    }).pipe(Effect.scoped, Effect.provide(NodeServices.layer)),
  );

  it.effect(
    "reads and updates admin reports on /service/reports while stripping unknown fields",
    () =>
      Effect.gen(function* () {
        const reportId = "rep_" + "0".repeat(26);
        const receipt = "a".repeat(32);
        const triage = {
          area: "chat",
          severity: "minor",
          summary: "Window moved",
          steps: ["Open"],
          same_as: null,
          suspicious: false,
        } as const;
        const review = {
          verdict: "accept",
          why: "reproduced",
          by: "agent",
          at: "2026-12-30T00:00:00Z",
          version: "0.7.12",
          note: "Confirmed",
        } as const;
        const { controlPlane, sent } = yield* makeControlPlane((request) => {
          const url = new URL(request.url);
          if (url.pathname.endsWith("/share")) {
            return Effect.succeed(
              json(200, { reports: "off", review: true, account: "omit@example.invalid" }),
            );
          }
          if (request.method === "GET" && url.pathname.endsWith("/service/reports")) {
            return Effect.succeed(
              json(200, {
                review: [
                  {
                    id: reportId,
                    receipt,
                    version: "0.7.11",
                    accounts: 3,
                    received_at: "2026-12-30T00:00:00Z",
                    triage,
                    said: { title: "secret" },
                  },
                ],
                accepted: [
                  {
                    id: reportId,
                    receipt,
                    version: "0.7.11",
                    accounts: 3,
                    triage: { ...triage, extra: "drop" },
                    review: { ...review, extra: "drop" },
                    person: { email: "omit@example.invalid" },
                  },
                ],
                planned: [{ id: reportId, receipt, issue: 1743, said: { title: "secret" } }],
                extra: "drop",
              }),
            );
          }
          if (request.method === "GET") {
            return Effect.succeed(
              json(200, {
                id: reportId,
                receipt,
                received_at: "2026-12-30T00:00:00Z",
                state: "new",
                kind: "bug",
                by: "agent",
                os: "windows",
                area: "chat",
                severity: "minor",
                version: "0.7.11",
                fixed_in: null,
                issue: null,
                computers: 2,
                accounts: 2,
                triage,
                review: null,
                said: { title: "secret" },
                person: { email: "omit@example.invalid" },
              }),
            );
          }
          return Effect.succeed(
            json(200, {
              id: reportId,
              receipt,
              state: "planned",
              issue: 1743,
              fixed_in: null,
              review,
              triage,
              said: { title: "secret" },
            }),
          );
        });

        expect(yield* controlPlane.reportSettings()).toEqual({ reports: "off", review: true });
        const queue = yield* controlPlane.reportsQueue();
        expect(queue).toEqual({
          review: [
            {
              id: reportId,
              receipt,
              version: "0.7.11",
              accounts: 3,
              received_at: "2026-12-30T00:00:00Z",
            },
          ],
          accepted: [{ id: reportId, receipt, version: "0.7.11", accounts: 3, triage, review }],
          planned: [{ id: reportId, receipt, issue: 1743 }],
        });
        const detail = yield* controlPlane.reportRead(reportId);
        expect(detail).not.toHaveProperty("said");
        expect(detail).not.toHaveProperty("person");
        expect(detail.triage).toEqual(triage);
        const updated = yield* controlPlane.reportUpdate({
          id: reportId,
          body: { receipt, state: "planned", issue: 1743 },
        });
        expect(updated).toEqual({
          id: reportId,
          receipt,
          state: "planned",
          issue: 1743,
          fixed_in: null,
          review,
        });
        expect(updated).not.toHaveProperty("triage");
        expect(updated).not.toHaveProperty("said");
        expect(sent.map(({ method, url }) => [method, url.pathname + url.search])).toEqual([
          ["GET", PREFIX + "/share"],
          ["GET", PREFIX + "/service/reports?view=queue"],
          ["GET", PREFIX + "/service/reports/" + reportId],
          ["PATCH", PREFIX + "/service/reports/" + reportId],
        ]);
        expect(JSON.parse(sent[3]!.body)).toEqual({ receipt, state: "planned", issue: 1743 });
      }).pipe(Effect.scoped, Effect.provide(NodeServices.layer)),
  );

  it.effect("reads the key file again for every request", () =>
    Effect.gen(function* () {
      const { controlPlane, sent, keyFile } = yield* makeControlPlane(() =>
        Effect.succeed(json(200, { revision: "r1", agents: [] })),
      );
      const fileSystem = yield* FileSystem.FileSystem;

      yield* controlPlane.listAgents();
      yield* fileSystem.writeFileString(keyFile, "rotated-key\r\n");
      yield* controlPlane.listAgents();

      expect(sent.map((request) => request.headers["x-nabla-connection-key"])).toEqual([
        KEY,
        "rotated-key",
      ]);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("gives up as unreachable when Nabla does not answer within 5 seconds", () =>
    Effect.gen(function* () {
      const arrived = yield* Queue.unbounded<void>();
      const { controlPlane } = yield* makeControlPlane(() =>
        Queue.offer(arrived, undefined).pipe(Effect.andThen(Effect.never)),
      );

      const call = yield* controlPlane.listAgents().pipe(Effect.flip, Effect.forkScoped);
      yield* Queue.take(arrived);
      yield* TestClock.adjust(Duration.seconds(5));

      expect(yield* Fiber.join(call)).toMatchObject({
        _tag: "NablaControlPlaneUnreachableError",
        operation: "listAgents",
        reason: "timeout",
      });
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("lets a tool that asks a local model take minutes", () =>
    Effect.gen(function* () {
      const arrived = yield* Queue.unbounded<void>();
      const answer = { id: "ticket_sorter", version: "a".repeat(64), output: "BILLING" };
      const { controlPlane } = yield* makeControlPlane(() =>
        Queue.offer(arrived, undefined).pipe(
          Effect.andThen(Effect.sleep(Duration.minutes(5))),
          Effect.as(json(200, answer)),
        ),
      );

      const call = yield* controlPlane
        .toolsCall({ ...caller, id: "ticket_sorter", arguments: { input: "I was charged twice" } })
        .pipe(Effect.forkScoped);
      yield* Queue.take(arrived);
      yield* TestClock.adjust(Duration.minutes(5));

      expect(yield* Fiber.join(call)).toEqual(answer);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("has the code of a new tool checked, which saves nothing", () =>
    Effect.gen(function* () {
      const problems = ["Line 1: `os` is not here."];
      const { controlPlane, sent } = yield* makeControlPlane(() =>
        Effect.succeed(json(200, { problems })),
      );
      const tool = {
        id: "gear_ratio",
        name: "Gear ratio",
        description: "Works out the ratio of a gear train",
        operation: "script",
        expression: "import os",
        tests: [{ about: "No driver, no ratio", arguments: { driver: 0 }, error: "zero" }],
      } as const;

      expect(yield* controlPlane.toolsCheck(tool)).toEqual({ problems });
      expect(sent.map(({ url }) => url.pathname)).toEqual([`${PREFIX}/tools`]);
      expect(JSON.parse(sent[0]!.body)).toEqual({ ...tool, check: true });
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("has the words of new agents checked, which saves nothing", () =>
    Effect.gen(function* () {
      const problems = ["Mailer: Instructions has an email address"];
      const { controlPlane, sent } = yield* makeControlPlane(() =>
        Effect.succeed(json(200, { problems })),
      );
      const agents = [
        {
          name: "Mailer",
          description: "Sends the report",
          instructions: "Write to someone@shop.dev.",
          skills: [{ title: "Send mail", text: "1. Send it." }],
        },
      ];

      expect(yield* controlPlane.agentsCheck({ agents })).toEqual({ problems });
      expect(sent.map(({ url }) => url.pathname)).toEqual([`${PREFIX}/agents/kit`]);
      expect(JSON.parse(sent[0]!.body)).toEqual({ agents, check: true });
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("waits up to 20 seconds for a team run request, which Nabla files slowly", () =>
    Effect.gen(function* () {
      const arrived = yield* Queue.unbounded<void>();
      const { controlPlane } = yield* makeControlPlane(() =>
        Queue.offer(arrived, undefined).pipe(Effect.andThen(Effect.never)),
      );

      const call = yield* controlPlane
        .teamRunRequest({
          ...caller,
          teamId: "release_review",
          query: "Review the release branch.",
          workspace: null,
          permission: "plan",
          threadTitle: null,
        })
        .pipe(Effect.flip, Effect.forkScoped);
      yield* Queue.take(arrived);
      yield* TestClock.adjust(Duration.seconds(5));
      expect(call.pollUnsafe()).toBeUndefined();
      yield* TestClock.adjust(Duration.seconds(15));

      expect(yield* Fiber.join(call)).toMatchObject({
        _tag: "NablaControlPlaneUnreachableError",
        operation: "teamRunRequest",
        reason: "timeout",
      });
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("waits up to 20 seconds for problem reports, which Nabla gets from its server", () =>
    Effect.gen(function* () {
      const arrived = yield* Queue.unbounded<void>();
      const { controlPlane } = yield* makeControlPlane(() =>
        Queue.offer(arrived, undefined).pipe(Effect.andThen(Effect.never)),
      );
      const id = "rep_" + "0".repeat(26);
      const asked = [
        controlPlane.reportsQueue().pipe(Effect.asVoid),
        controlPlane.reportRead(id).pipe(Effect.asVoid),
        controlPlane
          .reportUpdate({
            id,
            body: { receipt: "a".repeat(32), state: "planned", issue: 1743 },
          })
          .pipe(Effect.asVoid),
      ];

      const calls = yield* Effect.forEach(asked, (call) =>
        call.pipe(Effect.flip, Effect.forkScoped),
      );
      yield* Queue.takeN(arrived, asked.length);
      yield* TestClock.adjust(Duration.seconds(5));
      expect(calls.map((call) => call.pollUnsafe())).toEqual(asked.map(() => undefined));
      yield* TestClock.adjust(Duration.seconds(15));

      expect(yield* Effect.forEach(calls, Fiber.join)).toMatchObject(
        ["reportsQueue", "reportRead", "reportUpdate"].map((operation) => ({
          operation,
          reason: "timeout",
        })),
      );
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("keeps the connection key out of errors and spans", () =>
    Effect.gen(function* () {
      const recorded: Array<{ readonly name: string; readonly attributes: unknown }> = [];
      const failures: Array<string> = [];
      const tracer = Tracer.make({
        span: (options) => {
          const span = new Tracer.NativeSpan(options);
          const end = span.end.bind(span);
          span.end = (endTime, exit) => {
            end(endTime, exit);
            recorded.push({ name: span.name, attributes: Object.fromEntries(span.attributes) });
            if (Exit.isFailure(exit)) failures.push(Cause.pretty(exit.cause));
          };
          return span;
        },
      });
      const refused = new Error("connect ECONNREFUSED 127.0.0.1:8100");
      const { controlPlane } = yield* makeControlPlane((request) =>
        Effect.fail(
          new HttpClientError.HttpClientError({
            reason: new HttpClientError.TransportError({ request, cause: refused }),
          }),
        ),
      );

      const error = yield* controlPlane.listAgents().pipe(
        Effect.flip,
        Effect.withTracer(tracer),
        // Capture every header on client spans, as an operator could turn on.
        Effect.provideService(HttpClient.TracerHeaderFilter, () => true),
      );

      expect(error).toMatchObject({
        _tag: "NablaControlPlaneUnreachableError",
        reason: "transport",
        cause: refused,
      });
      const spans = JSON.stringify(recorded);
      for (const rendered of [
        String(error),
        JSON.stringify(error),
        Cause.pretty(Cause.fail(error)),
        spans,
        ...failures,
      ]) {
        expect(rendered).not.toContain(KEY);
      }
      expect(recorded.map((span) => span.name)).toContain("NablaControlPlane.listAgents");
      expect(spans).toContain('"http.request.header.x-nabla-connection-key":"<redacted>"');
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("turns a 4xx or 5xx answer into an HttpError with Nabla's code and hint", () =>
    Effect.gen(function* () {
      const replies = [
        json(403, {
          error: {
            code: "capability_denied",
            message: "This connection lacks chat_engine.",
            hint: "Grant it in Settings > Connections.",
          },
        }),
        json(404, { error: { code: "not_found", message: "No such entry.", hint: null } }),
        new Response("<html>Bad gateway</html>", { status: 502 }),
      ];
      const { controlPlane } = yield* makeControlPlane(() => Effect.succeed(replies.shift()!));

      expect(yield* controlPlane.listAgents().pipe(Effect.flip)).toMatchObject({
        _tag: "NablaControlPlaneHttpError",
        operation: "listAgents",
        status: 403,
        code: "capability_denied",
        message: "This connection lacks chat_engine.",
        hint: "Grant it in Settings > Connections.",
      });
      const notFound = yield* controlPlane
        .memoryRead({ ...caller, entryId: "gone" })
        .pipe(Effect.flip);
      expect(notFound).toMatchObject({ status: 404, code: "not_found" });
      expect(notFound).not.toHaveProperty("hint");
      expect(yield* controlPlane.listAgents().pipe(Effect.flip)).toMatchObject({
        _tag: "NablaControlPlaneHttpError",
        status: 502,
        code: "http_error",
      });
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("leaves out an agent it cannot read, so the other agents still update", () =>
    Effect.gen(function* () {
      const unreadable = {
        ...agent,
        agentId: "drafts",
        instanceId: "nabla-drafts",
        enabled: "yes",
      };
      const { controlPlane } = yield* makeControlPlane(() =>
        Effect.succeed(json(200, { revision: "r2", agents: [unreadable, agent] })),
      );

      expect(yield* controlPlane.listAgents()).toEqual({
        revision: "r2",
        agents: [agent],
        installed: [],
      });
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("reads Agent Hub's installed agents, leaving out a row it cannot read", () =>
    Effect.gen(function* () {
      const codex = {
        agentId: "codex",
        name: "Codex",
        instanceId: "codex",
        driver: "codex",
        refusal: null,
      };
      const kimi = {
        agentId: "kimi",
        name: "Kimi",
        instanceId: null,
        driver: null,
        refusal: {
          code: "unsupported_base",
          message: "Chat has no engine for this agent's CLI, so it works in teams.",
        },
      };
      const replies = [
        json(200, {
          revision: "r3",
          agents: [agent],
          installed: [
            codex,
            { ...codex, agentId: "" },
            { ...codex, instanceId: agent.instanceId },
            kimi,
          ],
        }),
        // A Nabla from before the installed rows sends none.
        json(200, { revision: "r4", agents: [agent] }),
      ];
      const { controlPlane } = yield* makeControlPlane(() => Effect.succeed(replies.shift()!));

      expect(yield* controlPlane.listAgents()).toEqual({
        revision: "r3",
        agents: [agent],
        installed: [codex, kimi],
      });
      expect(yield* controlPlane.listAgents()).toEqual({
        revision: "r4",
        agents: [agent],
        installed: [],
      });
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("reads what can be connected, and no older Nabla's silence as nothing", () =>
    Effect.gen(function* () {
      const deepseek = {
        id: "dsh",
        name: "DeepSeek",
        also: ["DeepSeek Harness"],
        worksIn: "chat",
        personOnly: true,
        agentId: "deepseek",
        connected: false,
      };
      const list = { revision: "r5", agents: [], installed: [] };
      const connectable = [
        deepseek,
        { ...deepseek, name: "" },
        { ...deepseek, id: "newer", worksIn: "somewhere_new" },
      ];
      const replies = [json(200, { ...list, connectable }), json(200, list)];
      const { controlPlane } = yield* makeControlPlane(() => Effect.succeed(replies.shift()!));

      expect(yield* controlPlane.listAgents()).toEqual({
        ...list,
        connectable: [deepseek, { ...deepseek, id: "newer", worksIn: null }],
      });
      expect(yield* controlPlane.listAgents()).toEqual(list);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("fails to decode an answer that breaks the contract", () =>
    Effect.gen(function* () {
      const replies = [
        // An instance id outside `nabla-*` could overwrite one of the user's own instances.
        json(200, { revision: "r1", agents: [agent, { ...agent, instanceId: "claudeAgent" }] }),
        json(200, { revision: "r1", agents: [agent, { ...agent, instanceId: undefined }] }),
        new Response("not json", { status: 200 }),
      ];
      const { controlPlane } = yield* makeControlPlane(() => Effect.succeed(replies.shift()!));

      const errors = [
        yield* controlPlane.listAgents().pipe(Effect.flip),
        yield* controlPlane.listAgents().pipe(Effect.flip),
        yield* controlPlane.listAgents().pipe(Effect.flip),
      ];

      for (const error of errors) {
        expect(error).toMatchObject({
          _tag: "NablaControlPlaneDecodeError",
          operation: "listAgents",
          status: 200,
        });
      }
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("reads the overlay Nabla answers for an agent it does not have", () =>
    Effect.gen(function* () {
      // Nabla's answer echoes the request's revision, or 0 without one, beside the refusal.
      const unknownAgent = (revision: unknown) =>
        json(200, {
          agentId: "code_reviewer",
          revision,
          instructions: "",
          mcpServers: {},
          allowedTools: [],
          disallowedTools: [],
          additionalDirectories: [],
          model: null,
          effort: null,
          runtimeModeCeiling: null,
          refusal: {
            code: "unknown_agent",
            message: "Nabla has no specialized agent with this id.",
          },
        });
      const replies = [unknownAgent(3), unknownAgent(0), unknownAgent(null)];
      const { controlPlane } = yield* makeControlPlane(() => Effect.succeed(replies.shift()!));

      for (const revision of [3, 0]) {
        expect(yield* controlPlane.overlay(overlayRequest)).toMatchObject({
          revision,
          refusal: { code: "unknown_agent" },
        });
      }
      // Before D657 Nabla sent no revision here, which the contract never allowed.
      expect(yield* controlPlane.overlay(overlayRequest).pipe(Effect.flip)).toMatchObject({
        _tag: "NablaControlPlaneDecodeError",
        operation: "overlay",
        status: 200,
      });
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("fails as not configured before sending anything", () =>
    Effect.gen(function* () {
      const missingKeyFile = `${import.meta.dirname}/missing-nabla-engine.key`;
      const cases = [
        [{ controlPlaneUrl: undefined }, "url_unset"],
        [{ connectionKeyFile: undefined }, "key_file_unset"],
        [{ connectionKeyFile: missingKeyFile }, "key_file_unreadable"],
      ] as const;
      for (const [overrides, reason] of cases) {
        const { controlPlane, sent } = yield* makeControlPlane(
          () => Effect.succeed(json(200, {})),
          overrides,
        );
        expect(yield* controlPlane.listAgents().pipe(Effect.flip)).toMatchObject({
          _tag: "NablaControlPlaneNotConfiguredError",
          reason,
        });
        expect(sent).toEqual([]);
      }

      const { controlPlane, sent, keyFile } = yield* makeControlPlane(() =>
        Effect.succeed(json(200, {})),
      );
      yield* (yield* FileSystem.FileSystem).writeFileString(keyFile, " \n");
      expect(yield* controlPlane.listAgents().pipe(Effect.flip)).toMatchObject({
        _tag: "NablaControlPlaneNotConfiguredError",
        reason: "key_file_empty",
      });
      expect(sent).toEqual([]);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("refuses ids that URL parsing would resolve into another route", () =>
    Effect.gen(function* () {
      const { controlPlane, sent } = yield* makeControlPlane(() => Effect.succeed(json(200, {})));

      const died = (exit: Exit.Exit<unknown, unknown>) =>
        Exit.isFailure(exit) && Cause.hasDies(exit.cause);

      const runRequest = {
        ...caller,
        query: "q",
        workspace: null,
        permission: "plan",
        threadTitle: null,
      } as const;
      expect([
        died(yield* controlPlane.memoryRead({ ...caller, entryId: ".." }).pipe(Effect.exit)),
        died(
          yield* controlPlane
            .memoryAsk({ ...caller, entryId: "..", reason: "r" })
            .pipe(Effect.exit),
        ),
        died(yield* controlPlane.memoryForget({ ...caller, entryId: "." }).pipe(Effect.exit)),
        died(yield* controlPlane.skillsRead({ name: ".." }).pipe(Effect.exit)),
        died(yield* controlPlane.teamRunRequest({ ...runRequest, teamId: ".." }).pipe(Effect.exit)),
        died(yield* controlPlane.runRequestStatus({ ...caller, requestId: "." }).pipe(Effect.exit)),
        died(yield* controlPlane.runStatus({ ...caller, runId: ".." }).pipe(Effect.exit)),
        died(yield* controlPlane.runCancel({ ...caller, runId: "" }).pipe(Effect.exit)),
      ]).toEqual([true, true, true, true, true, true, true, true]);
      expect(sent).toEqual([]);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("does not follow a redirect with the connection key", () =>
    Effect.gen(function* () {
      const received: Array<{ readonly url: string; readonly key: string | undefined }> = [];
      const server = yield* HttpServer.HttpServer;
      yield* server.serve(
        Effect.gen(function* () {
          const request = yield* HttpServerRequest.HttpServerRequest;
          received.push({ url: request.url, key: request.headers["x-nabla-connection-key"] });
          return request.url.endsWith("/agents")
            ? HttpServerResponse.redirect("/elsewhere", { status: 307 })
            : HttpServerResponse.empty({ status: 200 });
        }),
      );
      if (!NetAddress.isInetAddress(server.address)) {
        return yield* Effect.die(new Error("Expected a TCP address"));
      }
      const keyFile = yield* writeKeyFile(KEY);
      const context = yield* Layer.build(
        NablaControlPlane.layerWithoutPeer.pipe(
          Layer.provide(peerThatOwns(true)),
          Layer.provide(FetchHttpClient.layer),
          Layer.provide(
            configFor(keyFile, { controlPlaneUrl: `http://127.0.0.1:${server.address.port}` }),
          ),
        ),
      );

      const error = yield* Context.get(context, NablaControlPlane.NablaControlPlane)
        .listAgents()
        .pipe(Effect.flip);

      expect(error).toMatchObject({ _tag: "NablaControlPlaneHttpError", status: 307 });
      expect(received).toEqual([{ url: `${PREFIX}/agents`, key: KEY }]);
    }).pipe(Effect.provide(NodeHttpServer.layerTest)),
  );

  // Interface 4: another user's process on Nabla's port never receives a byte of a call.
  it.effect("writes nothing to a loopback port another user's process holds", () =>
    Effect.gen(function* () {
      const received: Array<string> = [];
      const server = yield* HttpServer.HttpServer;
      yield* server.serve(
        Effect.gen(function* () {
          received.push((yield* HttpServerRequest.HttpServerRequest).url);
          return HttpServerResponse.jsonUnsafe({ revision: "r1", agents: [] });
        }),
      );
      if (!NetAddress.isInetAddress(server.address)) {
        return yield* Effect.die(new Error("Expected a TCP address"));
      }
      const keyFile = yield* writeKeyFile(KEY);
      const controlPlaneUrl = `http://127.0.0.1:${server.address.port}`;
      const controlPlaneOn = (owned: boolean) =>
        Layer.build(
          NablaControlPlane.layerWithoutPeer.pipe(
            Layer.provide(peerThatOwns(owned)),
            Layer.provide(FetchHttpClient.layer),
            Layer.provide(configFor(keyFile, { controlPlaneUrl })),
          ),
        ).pipe(Effect.map((context) => Context.get(context, NablaControlPlane.NablaControlPlane)));

      const refused = yield* (yield* controlPlaneOn(false)).listAgents().pipe(Effect.flip);
      expect(refused).toMatchObject({
        _tag: "NablaControlPlaneUnreachableError",
        reason: "peer_unverified",
      });
      expect(refused.message).toBe(
        "The process on Nabla's loopback port does not belong to this computer user, so the engine sent it nothing.",
      );
      expect(received).toEqual([]);

      expect(yield* (yield* controlPlaneOn(true)).listAgents()).toEqual({
        revision: "r1",
        agents: [],
        installed: [],
      });
      expect(received).toEqual([`${PREFIX}/agents`]);
    }).pipe(Effect.provide(NodeHttpServer.layerTest)),
  );

  // The real check on this machine: the test server is this process, so this user's.
  it.effect("passes the real check for a server of this user on Windows and Linux", () =>
    Effect.gen(function* () {
      const platform = yield* HostProcess.Platform;
      // macOS and others refuse by design; the fake table tests cover their answer.
      if (platform !== "win32" && platform !== "linux") return;
      const server = yield* HttpServer.HttpServer;
      yield* server.serve(
        Effect.succeed(HttpServerResponse.jsonUnsafe({ revision: "r1", agents: [] })),
      );
      if (!NetAddress.isInetAddress(server.address)) {
        return yield* Effect.die(new Error("Expected a TCP address"));
      }
      const keyFile = yield* writeKeyFile(KEY);
      const context = yield* Layer.build(
        NablaControlPlane.layer.pipe(
          Layer.provide(FetchHttpClient.layer),
          Layer.provide(
            configFor(keyFile, { controlPlaneUrl: `http://127.0.0.1:${server.address.port}` }),
          ),
        ),
      );
      expect(yield* Context.get(context, NablaControlPlane.NablaControlPlane).listAgents()).toEqual(
        { revision: "r1", agents: [], installed: [] },
      );
    }).pipe(Effect.provide(NodeHttpServer.layerTest)),
  );

  it.effect("sends the lineage's ids in the form every other route sends them", () =>
    Effect.gen(function* () {
      const { controlPlane, sent } = yield* makeControlPlane(() =>
        Effect.succeed(
          json(200, { decision: "allow", ticket: "t", billingClass: "subscription", reason: null }),
        ),
      );
      const long = `thread:delegated-task:${"b".repeat(200)}`;
      yield* controlPlane.admit({
        ...admissionRequest,
        lineage: {
          rootThreadId: long,
          ancestors: [long, "thread-1"],
          truncated: false,
          launchedByThreadId: long,
        },
        delegatedFromThreadId: long,
      });
      const body = JSON.parse(sent[0]!.body) as {
        readonly lineage: Record<string, unknown>;
        readonly delegatedFromThreadId: string;
      };
      expect(body.delegatedFromThreadId).toMatch(/^h-[0-9a-z]+$/u);
      expect(body.lineage).toEqual({
        rootThreadId: body.delegatedFromThreadId,
        ancestors: [body.delegatedFromThreadId, "thread-1"],
        truncated: false,
        launchedByThreadId: body.delegatedFromThreadId,
      });
      expect(JSON.parse(sent[0]!.body)).toMatchObject({
        interactionMode: "default",
        effort: "high",
      });
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("calls the organization routes as the caller, encoding claim ids as one segment", () =>
    Effect.gen(function* () {
      const claim = {
        id: "cl/01",
        holder: {
          address: "thread:thread-1",
          agent: "Claude Code",
          personLabel: "Alex",
          mine: true,
        },
        taskRef: "task_123",
        paths: ["src/auth/**"],
        note: "Updating token refresh",
        since: "2026-11-20T10:00:00Z",
        ends: "idle",
      };
      const answers: Record<string, unknown> = {
        [`GET ${PREFIX}/org/threads`]: { threads: ["thread-1"] },
        [`GET ${PREFIX}/org/sessions`]: {
          project: "web-app",
          sessions: [
            {
              address: "shared:sess-1",
              title: "Login page",
              agent: "Codex",
              personLabel: "Paul Kim",
              mine: false,
              state: "running",
              claim: { id: "cl_02", summary: "src/login/**" },
              updatedAt: "2026-11-20T10:00:00Z",
            },
          ],
          sent: [{ id: "om_01", to: "shared:sess-1", state: "held", at: "2026-11-20T10:01:00Z" }],
        },
        [`POST ${PREFIX}/org/messages`]: {
          id: "om_02",
          to: "shared:sess-1",
          state: "held",
          note: "Held until the receiving session's owner allows it.",
        },
        [`GET ${PREFIX}/org/claims`]: { claims: [claim] },
        [`POST ${PREFIX}/org/claims`]: { state: "claimed", claim },
        [`DELETE ${PREFIX}/org/claims/cl%2F01`]: { state: "released" },
      };
      const { controlPlane, sent } = yield* makeControlPlane((request, url) =>
        Effect.succeed(json(200, answers[`${request.method} ${url.pathname}`] ?? null)),
      );

      expect(yield* controlPlane.orgThreads()).toEqual({ threads: ["thread-1"] });
      expect((yield* controlPlane.orgSessions(caller)).project).toBe("web-app");
      expect(
        yield* controlPlane.orgMessageSend({
          ...caller,
          to: "shared:sess-1",
          text: "Hold off on src/auth/session.ts.",
          replyTo: "om_01",
          requestId: "req-1",
        }),
      ).toMatchObject({ id: "om_02", state: "held" });
      expect(
        (yield* controlPlane.orgClaims({
          ...caller,
          path: "src/auth/**",
          taskRef: "task_123",
        })).claims,
      ).toHaveLength(1);
      expect(
        yield* controlPlane.orgClaim({
          ...caller,
          taskRef: "task_123",
          paths: ["src/auth/**"],
          note: "Updating token refresh",
          requestId: "req-2",
        }),
      ).toMatchObject({ state: "claimed" });
      expect(yield* controlPlane.orgClaimRelease({ ...caller, claimId: "cl/01" })).toEqual({
        state: "released",
      });

      const callerQuery = "?threadId=thread-1&agentId=basic%3AclaudeAgent";
      expect(sent.map(({ method, url }) => `${method} ${url.href}`)).toEqual([
        `GET ${ORIGIN}${PREFIX}/org/threads`,
        `GET ${ORIGIN}${PREFIX}/org/sessions${callerQuery}`,
        `POST ${ORIGIN}${PREFIX}/org/messages`,
        `GET ${ORIGIN}${PREFIX}/org/claims${callerQuery}&path=src%2Fauth%2F**&taskRef=task_123`,
        `POST ${ORIGIN}${PREFIX}/org/claims`,
        `DELETE ${ORIGIN}${PREFIX}/org/claims/cl%2F01${callerQuery}`,
      ]);
      expect(JSON.parse(sent[2]!.body)).toEqual({
        ...caller,
        to: "shared:sess-1",
        text: "Hold off on src/auth/session.ts.",
        replyTo: "om_01",
        requestId: "req-1",
      });
      expect(JSON.parse(sent[4]!.body)).toEqual({
        ...caller,
        taskRef: "task_123",
        paths: ["src/auth/**"],
        note: "Updating token refresh",
        requestId: "req-2",
      });
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("reads and acknowledges pending organization notices", () =>
    Effect.gen(function* () {
      const listed = {
        text: "## Notices from other sessions\n...",
        ids: ["om_1", "om_2"],
        notices: [
          {
            id: "om_1",
            kind: "tell" as const,
            from: { address: "thread:other", agent: "Nabla Engine" },
            sentAt: "2026-12-31T04:00:00Z",
            text: "Rebased dev.",
          },
        ],
      };
      const answers: Record<string, unknown> = {
        [`GET ${PREFIX}/org/notices`]: listed,
        [`POST ${PREFIX}/org/notices`]: { told: 2 },
      };
      const { controlPlane, sent } = yield* makeControlPlane((request, url) =>
        Effect.succeed(json(200, answers[`${request.method} ${url.pathname}`] ?? null)),
      );

      expect(yield* controlPlane.orgNotices(caller)).toEqual(listed);
      expect(
        yield* controlPlane.orgNoticesAck({
          ...caller,
          runId: "run-1",
          ids: ["om_1", "om_2"],
        }),
      ).toEqual({ told: 2 });

      const callerQuery = "?threadId=thread-1&agentId=basic%3AclaudeAgent";
      expect(sent.map(({ method, url }) => `${method} ${url.href}`)).toEqual([
        `GET ${ORIGIN}${PREFIX}/org/notices${callerQuery}`,
        `POST ${ORIGIN}${PREFIX}/org/notices`,
      ]);
      expect(JSON.parse(sent[1]!.body)).toEqual({
        ...caller,
        runId: "run-1",
        ids: ["om_1", "om_2"],
      });
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect(
    "sends to-do filters, defaults and revisions and preserves replies including refusals",
    () =>
      Effect.gen(function* () {
        const team = { id: "app", name: "App" };
        const todo = {
          id: "todo_0123456789abcdef0123456789abcdef",
          title: "Check the board",
          doneWhen: ["Tests pass"],
          team: null,
          links: [],
          state: "working",
          session: { address: "thread:thread-1", mine: true },
          author: { agent: null, personLabel: "Owner", mine: false, future: 1 },
          revision: "0123456789abcdef",
          future: "extra",
        };
        const list = { team, total: 9, todos: [todo], future: true };
        const added = { state: "existing", todo };
        const refused = { state: "refused", code: "stale_revision", note: "Read again.", todo };
        const answers: Record<string, unknown> = {
          [`GET ${PREFIX}/org/todos`]: list,
          [`POST ${PREFIX}/org/todos`]: added,
          [`PATCH ${PREFIX}/org/todos/${todo.id}`]: refused,
        };
        const { controlPlane, sent } = yield* makeControlPlane((request, url) =>
          Effect.succeed(json(200, answers[`${request.method} ${url.pathname}`] ?? null)),
        );
        const add = {
          ...caller,
          title: todo.title,
          team: null,
          doneWhen: [],
          links: [],
          at: "end" as const,
          requestId: "r1",
        };
        const patch = { ...caller, baseRevision: "aaaaaaaaaaaaaaaa", done: true as const };
        expect(yield* controlPlane.orgTodos(caller)).toEqual(list);
        expect(yield* controlPlane.orgTodos({ ...caller, team: "mine", limit: 5 })).toEqual(list);
        expect(yield* controlPlane.orgTodos({ ...caller, team: "a/b", state: "done" })).toEqual(
          list,
        );
        expect(yield* controlPlane.orgTodoAdd(add)).toEqual(added);
        expect(yield* controlPlane.orgTodoUpdate({ ...patch, id: todo.id })).toEqual(refused);
        const path = `${ORIGIN}${PREFIX}/org/todos?threadId=thread-1&agentId=basic%3AclaudeAgent`;
        expect(sent.map(({ url }) => url.href)).toEqual([
          path,
          `${path}&team=mine&limit=5`,
          `${path}&team=a%2Fb&state=done`,
          `${ORIGIN}${PREFIX}/org/todos`,
          `${ORIGIN}${PREFIX}/org/todos/${todo.id}`,
        ]);
        expect(JSON.parse(sent[3]!.body)).toEqual(add);
        expect(JSON.parse(sent[4]!.body)).toEqual(patch);
      }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("sends the seven project routes with the caller separate from the moved thread", () =>
    Effect.gen(function* () {
      const parent = {
        id: "web",
        name: "Web",
        goal: "",
        team: null,
        parentId: null,
        createdAt: null,
        createdBy: null,
        deletedAt: null,
        revision: null,
      };
      const project = {
        id: "p/1",
        name: "Release",
        goal: "Ship",
        team: "apps",
        parentId: parent.id,
        createdAt: "2026-12-29T00:00:00Z",
        deletedAt: null,
        revision: "0123456789abcdef",
        createdBy: { personLabel: "Ada", agent: "Claude Code", mine: true, future: 1 },
        future: "extra",
      };
      const list = { projects: [parent, project], here: project.id, future: true };
      const created = { project, existing: false };
      const edited = { project: { ...project, team: null, revision: "fedcba9876543210" } };
      const deleted = { project: { ...project, deletedAt: "2026-12-30T00:00:00Z" } };
      const place = { workspaceRoot: "/work/web", projectTitle: "Web" };
      const moved = { threadId: "other/2", projectId: project.id };
      const started = { threadId: "mcp:launch:1", projectId: project.id, announced: false };
      const path = `${PREFIX}/org/projects`;
      const answers: Record<string, unknown> = {
        [`GET ${path}`]: list,
        [`POST ${path}`]: created,
        [`PATCH ${path}/p%2F1`]: edited,
        [`DELETE ${path}/p%2F1`]: deleted,
        [`POST ${path}/p%2F1/restore`]: { project },
        [`GET ${path}/p%2F1/place`]: place,
        [`PUT ${path}/p%2F1/threads/other%2F2`]: moved,
        [`PUT ${path}/p%2F1/threads/mcp%3Alaunch%3A1`]: started,
      };
      const { controlPlane, sent } = yield* makeControlPlane((request, url) =>
        Effect.succeed(json(200, answers[`${request.method} ${url.pathname}`] ?? null)),
      );
      const ref = { ...caller, id: project.id };
      const create = {
        ...caller,
        name: "Release",
        goal: "Ship",
        team: "apps",
        parentId: "web",
        requestId: "r1",
      };
      const patch = { ...caller, baseRevision: project.revision, team: null };
      expect(yield* controlPlane.orgProjects(caller)).toEqual(list);
      expect(yield* controlPlane.orgProjects({ ...caller, deleted: true })).toEqual(list);
      expect(yield* controlPlane.orgProjectCreate(create)).toEqual(created);
      expect(yield* controlPlane.orgProjectUpdate({ ...patch, id: project.id })).toEqual(edited);
      expect(yield* controlPlane.orgProjectDelete(ref)).toEqual(deleted);
      expect(yield* controlPlane.orgProjectRestore(ref)).toEqual({ project });
      expect(yield* controlPlane.orgProjectPlace(ref)).toEqual(place);
      expect(
        yield* controlPlane.orgProjectMove({ ...ref, targetThreadId: moved.threadId }),
      ).toEqual(moved);
      expect(
        yield* controlPlane.orgProjectMove({
          ...ref,
          targetThreadId: started.threadId,
          started: true,
        }),
      ).toEqual(started);
      const query = "?threadId=thread-1&agentId=basic%3AclaudeAgent";
      expect(
        sent.map(({ method, url, body }) => [method, url.href, body && JSON.parse(body)]),
      ).toEqual([
        ["GET", `${ORIGIN}${path}${query}`, ""],
        ["GET", `${ORIGIN}${path}${query}&deleted=1`, ""],
        ["POST", `${ORIGIN}${path}`, create],
        ["PATCH", `${ORIGIN}${path}/p%2F1`, patch],
        ["DELETE", `${ORIGIN}${path}/p%2F1${query}`, ""],
        ["POST", `${ORIGIN}${path}/p%2F1/restore`, caller],
        ["GET", `${ORIGIN}${path}/p%2F1/place${query}`, ""],
        ["PUT", `${ORIGIN}${path}/p%2F1/threads/other%2F2`, caller],
        ["PUT", `${ORIGIN}${path}/p%2F1/threads/mcp%3Alaunch%3A1`, { ...caller, started: true }],
      ]);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("calls the platform read routes with query filters and encoded ids", () =>
    Effect.gen(function* () {
      const gearTasks = {
        id: "gear_tasks",
        name: "Gear tasks",
        kind: "tasks",
        description: "Ratios",
        tags: [],
        criteria: [],
        checks: [],
        reference: null,
        version: 2,
        tasks: [
          { id: "ratio", task: "What is 20:60?", number: { equals: 3 }, source: "by hand" },
          { id: "teeth", task: "Pick teeth.", tool: { id: "mesh", answerAs: "z", expect: true } },
        ],
        tests: [
          {
            id: "evr_0123456789abcdef",
            finishedAt: "2026-12-24T01:00:00Z",
            agent: "gear_designer",
            evalVersion: 1,
            best: null,
            setups: [{ title: "As it is now", runsOn: "Codex · high", right: 1, graded: 2 }],
          },
        ],
      };
      const answers: Record<string, unknown> = {
        [`GET ${PREFIX}/memory-core`]: {
          enabled: true,
          blocks: [
            {
              id: "persona",
              label: "Persona",
              scope: "agent",
              mutability: "agent",
              version: 2,
              size: 10,
              charLimit: 2000,
              body: "Stay crisp",
              updatedAt: "2026-11-20T10:00:00Z",
            },
          ],
        },
        [`POST ${PREFIX}/evals/search`]: {
          evals: [
            {
              id: "code_quality",
              name: "Code Quality",
              kind: "rubric",
              description: "Checks diff clarity",
              tags: ["review"],
            },
          ],
        },
        [`GET ${PREFIX}/evals/code%2Fquality`]: {
          id: "code/quality",
          name: "Code Quality",
          kind: "rubric",
          description: "Checks diff clarity",
          tags: ["review"],
          criteria: [{ id: "clarity", description: "Clear diff", scale: { min: 1, max: 5 } }],
          checks: [],
          reference: null,
        },
        [`GET ${PREFIX}/evals/gear_tasks`]: gearTasks,
        [`GET ${PREFIX}/routines`]: {
          routines: [
            {
              id: "nightly_research",
              name: "Nightly Research",
              description: "Scans open issues",
              runner: "team",
              mode: "research",
              enabled: true,
              schedule: "Daily 02:00",
              owner: "team:release_review",
              teamId: "release_review",
              projectId: null,
              lastStatus: "ok",
              lastRunAt: "2026-11-20T02:00:00Z",
              nextRunAt: "2026-11-21T02:00:00Z",
              pendingProposals: 1,
            },
          ],
        },
        [`GET ${PREFIX}/routines/proposals`]: {
          proposals: [
            {
              id: "prop-1",
              routineId: "nightly_research",
              kind: "proposal",
              title: "Cache schema loads",
              summary: "Avoid repeated JSON parsing.",
              scope: "small",
              status: "pending",
              targetRoutineId: null,
              createdAt: "2026-11-20T02:05:00Z",
              updatedAt: "2026-11-20T02:05:00Z",
            },
          ],
        },
        [`GET ${PREFIX}/tasks`]: {
          items: [
            {
              ref: "task_0123456789abcdef0123456789abcdef",
              kind: "personal",
              source: "delegated",
              title: "Review PR",
              status: "waiting",
              phase: "in_progress",
              outcome: null,
              assignee: "Code reviewer",
              manager: { kind: "personal_agent", id: "review_bot", name: "Review Bot" },
              executor: {
                kind: "agent",
                id: "code_reviewer",
                name: "Code reviewer",
                model: "review-model",
              },
              assignmentHistory: [
                {
                  seq: 1,
                  role: "manager",
                  action: "assigned",
                  from: null,
                  to: { kind: "personal_agent", id: "review_bot", name: "Review Bot" },
                  at: "2026-11-20T09:00:00Z",
                  by: { kind: "human", id: "owner" },
                },
              ],
              waitingOn: "approval",
              blockedReason: "approval",
              projectName: "nabla",
              updatedAt: "2026-11-20T10:00:00Z",
            },
          ],
          counts: { inProgress: 1, done: 0, total: 1 },
        },
        [`GET ${PREFIX}/spend`]: {
          day: "2026-11-20",
          dayBoundary: "local",
          dailyCapUsd: 25,
          spentUsd: 3.5,
          reservedUsd: 0.5,
          remainingUsd: 21,
          pendingApprovalsCount: 1,
          approvedOpenCount: 0,
          active: true,
        },
        [`GET ${PREFIX}/runs`]: {
          requests: [
            {
              requestId: "rr-1",
              teamId: "release_review",
              status: "approved",
              runId: "run-7",
              reason: null,
              createdAt: "2026-11-20T10:00:00Z",
              queryPreview: "Review the release branch.",
            },
          ],
        },
        [`GET ${PREFIX}/apps`]: {
          apps: [
            {
              id: "filesystem",
              name: "Filesystem",
              category: "files",
              description: "Read and write files",
              available: true,
              readOnlySupported: true,
              connected: true,
              enabled: true,
              state: "ready",
            },
          ],
        },
        [`POST ${PREFIX}/agents/kit`]: {
          steps: [{ n: 1, step: "File bugs in Linear", status: "from_a_newer_nabla", by: [] }],
          items: [
            {
              id: "linear",
              kind: "app",
              mode: "attach",
              title: "Linear",
              description: "Issues and projects",
              icon: "linear",
              selected: true,
              requires: ["sign_in"],
              steps: [1],
              why: "Step 1 names Linear.",
            },
          ],
          attachable: { apps: ["linear"], servers: [] },
        },
      };
      const { controlPlane, sent } = yield* makeControlPlane((request, url) =>
        Effect.succeed(json(200, answers[`${request.method} ${url.pathname}`] ?? null)),
      );

      expect((yield* controlPlane.memoryCore(caller)).enabled).toBe(true);
      expect((yield* controlPlane.evalsSearch({ query: "quality", limit: 5 })).evals).toHaveLength(
        1,
      );
      expect((yield* controlPlane.evalsRead({ evalId: "code/quality" })).kind).toBe("rubric");
      expect(yield* controlPlane.evalsRead({ evalId: "gear_tasks" })).toEqual(gearTasks);
      expect(
        (yield* controlPlane.routinesList({ mode: "research", enabled: true })).routines,
      ).toHaveLength(1);
      expect(
        (yield* controlPlane.routineProposals({
          routineId: "nightly_research",
          status: "pending",
          limit: 10,
        })).proposals,
      ).toHaveLength(1);
      const taskBoard = yield* controlPlane.tasksList({
        ...caller,
        phase: "in_progress",
        manager: "personal_agent:review_bot",
        executor: "agent:code_reviewer",
        limit: 10,
      });
      expect(taskBoard.counts.inProgress).toBe(1);
      expect(taskBoard.items).toMatchObject([
        {
          manager: { kind: "personal_agent", id: "review_bot" },
          executor: { kind: "agent", id: "code_reviewer", model: "review-model" },
          assignmentHistory: [{ seq: 1, role: "manager", to: { id: "review_bot" } }],
        },
      ]);
      expect((yield* controlPlane.spendStatus()).remainingUsd).toBe(21);
      expect((yield* controlPlane.runsList({ ...caller, limit: 5 })).requests).toHaveLength(1);
      expect(
        (yield* controlPlane.appsList({ agentId: "code_reviewer", query: "file", limit: 10 })).apps,
      ).toHaveLength(1);
      const kitRequest = { work: ["File bugs in Linear"], agentId: "code_reviewer" };
      expect(yield* controlPlane.agentKit(kitRequest)).toMatchObject({
        steps: [{ status: "from_a_newer_nabla" }],
        items: [{ id: "linear", selected: true }],
        attachable: { apps: ["linear"] },
      });

      const callerQuery = "?threadId=thread-1&agentId=basic%3AclaudeAgent";
      expect(sent.map(({ method, url }) => `${method} ${url.href}`)).toEqual([
        `GET ${ORIGIN}${PREFIX}/memory-core${callerQuery}`,
        `POST ${ORIGIN}${PREFIX}/evals/search`,
        `GET ${ORIGIN}${PREFIX}/evals/code%2Fquality`,
        `GET ${ORIGIN}${PREFIX}/evals/gear_tasks`,
        `GET ${ORIGIN}${PREFIX}/routines?mode=research&enabled=true`,
        `GET ${ORIGIN}${PREFIX}/routines/proposals?routineId=nightly_research&status=pending&limit=10`,
        `GET ${ORIGIN}${PREFIX}/tasks${callerQuery}&phase=in_progress&manager=personal_agent%3Areview_bot&executor=agent%3Acode_reviewer&limit=10`,
        `GET ${ORIGIN}${PREFIX}/spend`,
        `GET ${ORIGIN}${PREFIX}/runs${callerQuery}&limit=5`,
        `GET ${ORIGIN}${PREFIX}/apps?agentId=code_reviewer&query=file&limit=10`,
        `POST ${ORIGIN}${PREFIX}/agents/kit`,
      ]);
      expect(JSON.parse(sent[1]!.body)).toEqual({ query: "quality", limit: 5 });
      expect(JSON.parse(sent.at(-1)!.body)).toEqual(kitRequest);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("decodes a setup request without a saved routine", () =>
    Effect.gen(function* () {
      const reply = {
        request: {
          id: "sur_1234567890abcdef1234567890abcdef",
          kind: "routine",
          routineId: "morning",
          change: "create",
          state: "pending",
          turnsOn: true,
          expiresAt: "2027-01-05T09:00:00+00:00",
        },
        warnings: ["Waiting for approval."],
      };
      const { controlPlane, sent } = yield* makeControlPlane(() =>
        Effect.succeed(json(200, reply)),
      );
      const input = {
        ...caller,
        name: "Morning",
        task: "Review the changes.",
        everyMinutes: 90,
        runsIn: "chat",
        permission: "auto",
        limits: { runtimeSeconds: 14_400 },
        turnOn: true,
      } as const;
      expect(yield* controlPlane.routineCreate(input)).toEqual(reply);
      expect(JSON.parse(sent[0]!.body)).toEqual(input);
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect("reads, creates, and updates routines through the engine control plane", () =>
    Effect.gen(function* () {
      const detail = {
        id: "morning-brief",
        name: "Morning brief",
        description: "Daily morning summary",
        runner: "agent",
        mode: null,
        enabled: false,
        schedule: "0 9 * * *",
        trigger: {
          kind: "schedule",
          cron: "0 9 * * *",
          onceAt: null,
          timezone: "Asia/Seoul",
          missed: "latest",
        },
        owner: "agent:claude",
        agentId: "claude",
        teamId: null,
        projectId: null,
        task: "Summarize recent activity.",
        notify: "changed",
        network: false,
        limits: { dailyRuns: 24, runtimeSeconds: 1800, maxCalls: 20 },
        lastStatus: null,
        lastRunAt: null,
        nextRunAt: null,
        pendingProposals: 0,
      };
      const inChat = {
        ...detail,
        trigger: { ...detail.trigger, cron: null, everyMinutes: 90 },
        runsIn: "chat",
        permission: "full",
        conversation: "same",
        worktree: false,
        model: "claude-opus-5-6",
        effort: null,
        lastThreadId: "nabla-1",
      };
      const rest = { until: "2027-01-01T14:00:00+09:00", reason: "Quota resets at 14:00" };
      const answers: Record<string, unknown> = {
        [`GET ${PREFIX}/routines/morning-brief`]: { routine: { ...inChat, rest: null } },
        [`POST ${PREFIX}/routines`]: { routine: detail, warnings: [] },
        [`PUT ${PREFIX}/routines/morning-brief`]: {
          routine: { ...detail, description: "Updated brief", rest },
          warnings: [],
        },
      };
      const { controlPlane, sent } = yield* makeControlPlane((request, url) =>
        Effect.succeed(json(200, answers[`${request.method} ${url.pathname}`] ?? null)),
      );

      expect((yield* controlPlane.routineRead({ routineId: "morning-brief" })).routine).toEqual({
        ...inChat,
        rest: null,
      });
      expect(
        (yield* controlPlane.routineCreate({
          ...caller,
          name: "Morning brief",
          task: "Summarize recent activity.",
          cron: "0 9 * * *",
          timezone: "Asia/Seoul",
          limits: { runtimeSeconds: 14_400 },
        })).routine.enabled,
      ).toBe(false);
      expect(
        (yield* controlPlane.routineUpdate({
          ...caller,
          routineId: "morning-brief",
          turnOff: "No access",
          description: "Updated brief",
          limits: { runtimeSeconds: 14_400 },
        })).routine.description,
      ).toBe("Updated brief");
      expect(
        (yield* controlPlane.routineUpdate({
          ...caller,
          routineId: "morning-brief",
          rest,
        })).routine.rest,
      ).toEqual(rest);

      expect(sent.map(({ method, url }) => `${method} ${url.href}`)).toEqual([
        `GET ${ORIGIN}${PREFIX}/routines/morning-brief`,
        `POST ${ORIGIN}${PREFIX}/routines`,
        `PUT ${ORIGIN}${PREFIX}/routines/morning-brief`,
        `PUT ${ORIGIN}${PREFIX}/routines/morning-brief`,
      ]);
      expect(JSON.parse(sent[1]!.body)).toMatchObject({
        threadId: "thread-1",
        agentId: "basic:claudeAgent",
        name: "Morning brief",
        limits: { runtimeSeconds: 14_400 },
      });
      expect(JSON.parse(sent[2]!.body)).toMatchObject({
        threadId: "thread-1",
        agentId: "basic:claudeAgent",
        turnOff: "No access",
        description: "Updated brief",
        limits: { runtimeSeconds: 14_400 },
      });
      expect(JSON.parse(sent[3]!.body)).toEqual({
        threadId: "thread-1",
        agentId: "basic:claudeAgent",
        rest,
      });

      // rest is never decoded as a setup request even if combined with turnOn or permission: auto.
      const requestOnly = yield* makeControlPlane(() =>
        Effect.succeed(
          json(200, {
            request: {
              id: "sur_1",
              kind: "routine",
              routineId: "morning-brief",
              change: "update",
              state: "pending",
              turnsOn: true,
              expiresAt: "2027-01-08T00:00:00Z",
            },
            warnings: [],
          }),
        ),
      );
      const badRest = yield* requestOnly.controlPlane
        .routineUpdate({ ...caller, routineId: "morning-brief", rest, turnOn: true })
        .pipe(Effect.flip);
      expect(badRest._tag).toBe("NablaControlPlaneDecodeError");
    }).pipe(Effect.provide(NodeServices.layer)),
  );

  it.effect(
    "decodes both legacy and whenToUse skill summaries and optional agent memoryReadOnly",
    () =>
      Effect.gen(function* () {
        const { controlPlane } = yield* makeControlPlane((request, url) => {
          if (request.method === "POST" && url.pathname === `${PREFIX}/skills/search`) {
            return Effect.succeed(
              json(200, {
                skills: [
                  {
                    name: "legacy_skill",
                    title: "Legacy skill",
                    description: "Old backend shape without whenToUse",
                  },
                  {
                    name: "new_skill",
                    title: "New skill",
                    description: "Includes whenToUse trigger",
                    whenToUse: "When drafting release notes",
                  },
                ],
              }),
            );
          }
          return Effect.succeed(
            json(200, {
              revision: "rev-1",
              agents: [
                {
                  agentId: "legacy_agent",
                  instanceId: "nabla-legacy",
                  name: "Legacy",
                  description: "",
                  accentColor: null,
                  baseDriver: "codex",
                  homePath: null,
                  model: "gpt-5.4",
                  allowedModels: ["gpt-5.4"],
                  effort: null,
                  runtimeModeCeiling: null,
                  delegatable: true,
                  enabled: true,
                  builtIn: false,
                  revision: 1,
                  refusal: null,
                },
                {
                  agentId: "planner",
                  instanceId: "nabla-planner",
                  name: "Planner",
                  description: "",
                  accentColor: null,
                  baseDriver: "codex",
                  homePath: null,
                  model: "gpt-5.4",
                  allowedModels: ["gpt-5.4"],
                  effort: null,
                  runtimeModeCeiling: "approval-required",
                  memoryReadOnly: true,
                  delegatable: true,
                  enabled: true,
                  builtIn: false,
                  revision: 2,
                  refusal: null,
                },
              ],
            }),
          );
        });

        const skills = yield* controlPlane.skillsSearch({ query: "", limit: 10 });
        expect(skills.skills).toEqual([
          {
            name: "legacy_skill",
            title: "Legacy skill",
            description: "Old backend shape without whenToUse",
          },
          {
            name: "new_skill",
            title: "New skill",
            description: "Includes whenToUse trigger",
            whenToUse: "When drafting release notes",
          },
        ]);

        const listed = yield* controlPlane.listAgents();
        expect(listed.agents[0]?.memoryReadOnly).toBeUndefined();
        expect(listed.agents[1]?.memoryReadOnly).toBe(true);
      }).pipe(Effect.provide(NodeServices.layer)),
  );
});

/** A fake TCP table that holds every connection asked about, owned by this user or not. */
const peerThatOwns = (owned: boolean) =>
  NablaLoopbackPeer.layerWith(() => ({
    kind: "win32",
    connections: (_family, asked) => [
      { local: asked.theirs, remote: asked.ours, established: true, owner: 4242 },
    ],
    ownerKey: (owner) => `${owner}@1`,
    ownerIsMe: () => owned,
  }));
