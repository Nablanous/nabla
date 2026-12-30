import { expect, it } from "@effect/vitest";
import { EnvironmentId, ProviderInstanceId, ThreadId } from "@nabla-engine/contracts";
import * as McpProviderSessions from "@nabla-engine/provider-core/server/McpProviderSessions";
import * as Effect from "effect/Effect";

const threadId = ThreadId.make("program");
const session = {
  environmentId: EnvironmentId.make("local"),
  threadId,
  providerSessionId: "first",
  providerInstanceId: ProviderInstanceId.make("opencode"),
  endpoint: "http://localhost/mcp",
  authorizationHeader: "",
  browserToolsAvailable: false,
};
const tool = "nabla_routine_create";
const input = { name: "Daily", limits: { runtimeSeconds: 60, steps: [1, 2] } };

it.effect("matches only this session's answers by tool and sorted input in completion order", () =>
  Effect.gen(function* () {
    const sessions = yield* McpProviderSessions.McpProviderSessions;
    const record = (id: string) => sessions.recordCardResult(session, tool, input, { id });
    const take = () =>
      sessions.takeCardResult(threadId, tool, {
        limits: { steps: [1, 2], runtimeSeconds: 60 },
        name: "Daily",
      });
    yield* sessions.set(session);
    yield* record("not-enabled");
    yield* sessions.enableCardResults(session);
    yield* record("first");
    yield* record("second");
    yield* sessions.set({ ...session, browserToolsAvailable: true });
    expect(yield* sessions.takeCardResult(ThreadId.make("other"), tool, input)).toBeUndefined();
    expect(yield* sessions.takeCardResult(threadId, "nabla_routine_update", input)).toBeUndefined();
    expect(
      yield* sessions.takeCardResult(threadId, tool, {
        ...input,
        limits: { ...input.limits, steps: [2, 1] },
      }),
    ).toBeUndefined();
    expect(yield* take()).toEqual({ id: "first" });
    expect(yield* take()).toEqual({ id: "second" });
    expect(yield* take()).toBeUndefined();
    yield* record("discarded");
    const replacement = { ...session, providerSessionId: "replacement" };
    yield* sessions.set(replacement);
    yield* sessions.enableCardResults(replacement);
    yield* record("late");
    expect(yield* take()).toBeUndefined();
    yield* sessions.recordCardResult(replacement, tool, input, { id: "cleared" });
    yield* sessions.clear(threadId);
    expect(yield* take()).toBeUndefined();
  }).pipe(Effect.provide(McpProviderSessions.layer)),
);

it.effect("evicts the oldest answers by count and UTF-8 bytes and ignores oversized answers", () =>
  Effect.gen(function* () {
    const sessions = yield* McpProviderSessions.McpProviderSessions;
    yield* sessions.set(session);
    yield* sessions.enableCardResults(session);
    const record = (id: number, title = "") =>
      sessions.recordCardResult(session, "nabla_report_problem", { id }, { report: { id, title } });
    const take = (id: number) => sessions.takeCardResult(threadId, "nabla_report_problem", { id });
    for (let id = 0; id <= 64; id++) yield* record(id);
    expect(yield* take(0)).toBeUndefined();
    expect(yield* take(1)).toBeDefined();
    const title = "가".repeat(12_000);
    yield* record(65, title);
    yield* record(66, title);
    yield* record(67, title.repeat(2));
    expect(yield* take(65)).toBeUndefined();
    expect(yield* take(66)).toEqual({ report: { id: 66, title } });
    expect(yield* take(67)).toBeUndefined();
  }).pipe(Effect.provide(McpProviderSessions.layer)),
);
