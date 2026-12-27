import { canonicalTeamAgent, findNablaAgent, teamAgentIds } from "@nabla-engine/contracts";
import type { NablaAgentsSnapshot, NablaEngineAgent } from "@nabla-engine/contracts";
import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Stream from "effect/Stream";
import * as SubscriptionRef from "effect/SubscriptionRef";

/**
 * The specialized agents Nabla last listed, keyed by provider instance id. The registry writes the
 * list and a turn's start refreshes its own agent in it; admission, the overlay resolver, the
 * toolkit and the WS stream read it.
 */
export class NablaAgentDirectory extends Context.Service<
  NablaAgentDirectory,
  {
    readonly replace: (snapshot: NablaAgentsSnapshot) => Effect.Effect<void>;
    /** Puts one listed agent in as Nabla has it now, ahead of the registry's next read. */
    readonly refresh: (agent: NablaEngineAgent) => Effect.Effect<void>;
    readonly snapshot: Effect.Effect<NablaAgentsSnapshot>;
    readonly changes: Stream.Stream<NablaAgentsSnapshot>;
    readonly lookup: (instanceId: string) => Effect.Effect<Option.Option<NablaEngineAgent>>;
  }
>()("@nabla-engine/server/nabla/NablaAgentDirectory") {}

// 등록부와 스레드의 프로필 조회가 같은 ID 쌍을 쓴다. Core 호출은 원래 목록의 ID를 유지한다.
export function agentInstances(agent: NablaEngineAgent): NablaEngineAgent[] {
  const ids = teamAgentIds(agent);
  if (!ids) return [agent];
  return [
    canonicalTeamAgent(agent),
    { ...agent, agentId: ids.legacyAgentId, instanceId: ids.legacyInstanceId },
  ];
}

const EMPTY: NablaAgentsSnapshot = { revision: "", agents: [], installed: [] };

/**
 * Whether Nabla has listed its agents since the engine started. Nabla never sends an empty
 * revision, so only the list the directory starts with has one: it says nothing about the agents.
 */
export const hasListed = (snapshot: NablaAgentsSnapshot): boolean => snapshot.revision !== "";

const make = Effect.gen(function* () {
  const store = yield* SubscriptionRef.make<NablaAgentsSnapshot>(EMPTY);

  return NablaAgentDirectory.of({
    replace: Effect.fn("NablaAgentDirectory.replace")(function* (snapshot) {
      yield* SubscriptionRef.set(store, snapshot);
    }),
    refresh: Effect.fn("NablaAgentDirectory.refresh")(function* (agent) {
      yield* SubscriptionRef.update(store, (current) =>
        hasListed(current)
          ? {
              ...current,
              revision: `${current.revision}:${agent.agentId}@${agent.revision}`,
              agents: current.agents.map((listed) =>
                listed.agentId === agent.agentId ? agent : listed,
              ),
            }
          : current,
      );
    }),
    snapshot: SubscriptionRef.get(store),
    changes: SubscriptionRef.changes(store),
    lookup: Effect.fn("NablaAgentDirectory.lookup")(function* (instanceId) {
      const current = yield* SubscriptionRef.get(store);
      return Option.fromNullishOr(findNablaAgent(current.agents, "instanceId", instanceId));
    }),
  });
});

export const layer = Layer.effect(NablaAgentDirectory, make);
