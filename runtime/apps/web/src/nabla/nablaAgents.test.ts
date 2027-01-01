import {
  AuthOrchestrationReadScope,
  type AuthSessionState,
  EnvironmentId,
  type NablaAgentsSnapshot,
  type NablaEngineAgent,
} from "@nabla-engine/contracts";
import { AsyncResult, type Atom, AtomRegistry } from "effect/reactivity";
import { expect, it, vi } from "vite-plus/test";

import { nablaAgentsByEnvironmentAtom } from "./nablaAgents";

const page = await vi.hoisted(async () => {
  const { AsyncResult, Atom } = await import("effect/reactivity");
  const ids: Atom.Writable<ReadonlyArray<string>> = Atom.make<ReadonlyArray<string>>([]);
  const waiting = () =>
    Atom.family((_id: string) =>
      Atom.make<AsyncResult.AsyncResult<unknown>>(AsyncResult.initial(true)),
    );
  return { ids, sessions: waiting(), lists: waiting(), read: [] as string[] };
});
vi.mock("../connection/runtime", () => ({ connectionAtomRuntime: null }));
vi.mock("@nabla-engine/client-runtime/state/nabla-agents", () => ({
  createNablaAgentsAtoms: () => ({
    agents: ({ environmentId }: { environmentId: string }) => {
      page.read.push(environmentId);
      return page.lists(environmentId);
    },
  }),
}));
vi.mock("../state/presentation", () => ({
  environmentSummaries: { environmentIdsAtom: page.ids },
}));
vi.mock("../state/query", () => ({}));
vi.mock("../state/session", async () => {
  const { AsyncResult } = await import("effect/reactivity");
  const { sessionGrantsScope } = await import("@nabla-engine/contracts");
  return {
    environmentSession: { sessionStateAtom: page.sessions },
    sessionHasScope: (result: AsyncResult.AsyncResult<AuthSessionState>, scope: never) =>
      AsyncResult.isSuccess(result) && sessionGrantsScope(result.value, scope),
  };
});

const HERE = EnvironmentId.make("here");
const DESK = EnvironmentId.make("desk");
const OLD = EnvironmentId.make("old");
const agent = (name: string) => ({ agentId: "reviewer", name }) as unknown as NablaEngineAgent;
const listing = (...names: ReadonlyArray<string>) =>
  AsyncResult.success({ agents: names.map(agent) } as unknown as NablaAgentsSnapshot);
const session = (...scopes: ReadonlyArray<string>) =>
  AsyncResult.success({ authenticated: true, scopes } as unknown as AuthSessionState);

it("reads the agents of every connected computer, and keeps a quiet one's last list", () => {
  const registry = AtomRegistry.make();
  const set = <A>(atom: Atom.Atom<A>, value: A) => registry.set(atom as Atom.Writable<A>, value);
  registry.mount(nablaAgentsByEnvironmentAtom);
  const names = () =>
    Object.fromEntries(
      [...registry.get(nablaAgentsByEnvironmentAtom)].map(([id, agents]) => [
        id,
        agents.map(({ name }) => name),
      ]),
    );

  set(page.ids, [HERE, DESK, OLD]);
  // Nothing is asked of a computer before it says this app may read there.
  expect([names(), page.read]).toEqual([{}, []]);
  for (const id of [HERE, DESK, OLD]) set(page.sessions(id), session(AuthOrchestrationReadScope));
  set(page.lists(HERE), listing("Reviewer here"));
  set(page.lists(DESK), listing("Reviewer on Desk"));
  // The same agent id on two computers is two agents. An engine that lists none has no entry.
  expect(names()).toEqual({ here: ["Reviewer here"], desk: ["Reviewer on Desk"] });

  const before = registry.get(nablaAgentsByEnvironmentAtom);
  set(page.sessions(DESK), AsyncResult.initial(true));
  set(page.lists(OLD), AsyncResult.initial(true));
  expect(registry.get(nablaAgentsByEnvironmentAtom)).toBe(before);

  // It refuses now, or it is gone from the list of computers.
  set(page.sessions(DESK), session());
  expect(names()).toEqual({ here: ["Reviewer here"] });
  set(page.ids, [DESK]);
  expect(names()).toEqual({});
});
