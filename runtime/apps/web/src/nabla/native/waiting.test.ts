import { EnvironmentId, ThreadId } from "@nabla-engine/contracts";
import { Atom, AtomRegistry } from "effect/reactivity";
import { expect, it, vi } from "vite-plus/test";

import { makeThreadFixture, type ThreadFixtureOverrides } from "../../test-fixtures";
import { waitingThreadsSource } from "./waiting";

const HERE = EnvironmentId.make("here");
const OFFLINE = EnvironmentId.make("offline");

const thread = (id: string, overrides: ThreadFixtureOverrides = {}) =>
  makeThreadFixture({ id: ThreadId.make(id), environmentId: HERE, ...overrides });

it("lists only the threads whose question or approval can be answered now", () => {
  const registry = AtomRegistry.make();
  const threads = Atom.make([
    thread("idle"),
    thread("approval", { hasPendingApprovals: true }),
    thread("question", { hasPendingUserInput: true }),
    thread("subagent", { pendingSubagentRequest: "approval" }),
    thread("archived", { hasPendingApprovals: true, archivedAt: "2026-01-02T00:00:00.000Z" }),
    thread("offline", { hasPendingApprovals: true, environmentId: OFFLINE }),
    thread("child", {
      hasPendingApprovals: true,
      lineage: {
        rootThreadId: ThreadId.make("subagent"),
        parentThreadId: ThreadId.make("subagent"),
        relationshipToParent: "subagent",
      },
    }),
  ]).pipe(Atom.keepAlive);
  const live = Atom.make<ReadonlySet<EnvironmentId>>(new Set([HERE])).pipe(Atom.keepAlive);
  const waiting = waitingThreadsSource(registry, threads, live);
  const onChange = vi.fn();
  const unsubscribe = waiting.subscribe(onChange);

  const first = waiting.current();
  expect(first).toEqual(["approval", "question", "subagent"]);
  expect(waiting.current()).toBe(first);

  registry.set(threads, [thread("approval")]);
  expect(onChange).toHaveBeenCalled();
  expect(waiting.current()).toEqual([]);
  unsubscribe();
  registry.dispose();
});
