/**
 * An agent keeps its provider instance when Nabla moves it to another company's CLI (interface
 * 4.1), so the instance id alone does not say who holds a chat's conversation. One the agent's
 * former CLI holds counts as another provider's: the next turn starts a new one with the history.
 */
import {
  isNablaInstanceId,
  type ModelSelection,
  type OrchestrationV2ProviderThread,
  ProviderSessionId,
} from "@nabla-engine/contracts";
import type * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import { isAllowedAgentModel } from "@nabla-engine/shared/model";
import * as Effect from "effect/Effect";
import * as Option from "effect/Option";

import * as ProviderInstanceRegistry from "../provider/ProviderInstanceRegistry.ts";
import { ownSelection } from "./agentSelection.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";

type Holder = Pick<ProviderAdapter.ProviderAdapterV2["Service"], "instanceId" | "driver">;
type Conversation = Pick<
  OrchestrationV2ProviderThread,
  "providerInstanceId" | "driver" | "nativeThreadRef"
>;

/** Whether `holder`, an instance as it runs now, can go on in this conversation. */
export const holdsConversation = (holder: Holder, conversation: Conversation): boolean =>
  conversation.providerInstanceId === holder.instanceId &&
  conversation.driver === holder.driver &&
  // A start that failed right after a move has written the new driver over the old CLI's thread.
  (conversation.nativeThreadRef === null || conversation.nativeThreadRef.driver === holder.driver);

/**
 * Names the one session some CLIs share between an instance's chats, given the instance's plain
 * name for it. Codex keeps that; for an agent any other CLI adds its own name, so an agent never
 * meets its former CLI's session.
 */
export const sharedSessionId = (
  { instanceId, driver }: Holder,
  plain: ProviderSessionId,
): ProviderSessionId =>
  isNablaInstanceId(instanceId) && driver !== "codex"
    ? ProviderSessionId.make(`${plain}:${driver}`)
    : plain;

/**
 * Reads the selection a chat goes on with. An agent has one model, which Nabla can change, also to
 * another company's: a chat that still names the former one goes on with the agent's own model and
 * effort. Without Nabla every selection stays as it is.
 */
export const makeSelection = Effect.gen(function* () {
  const directory = yield* Effect.serviceOption(NablaAgentDirectory.NablaAgentDirectory);
  const instances = yield* Effect.serviceOption(ProviderInstanceRegistry.ProviderInstanceRegistry);
  return Effect.fn("MovedAgents.selection")(function* (selection: ModelSelection) {
    if (
      !isNablaInstanceId(selection.instanceId) ||
      Option.isNone(directory) ||
      Option.isNone(instances)
    ) {
      return selection;
    }
    const agent = Option.getOrUndefined(yield* directory.value.lookup(selection.instanceId));
    if (
      agent === undefined ||
      agent.model === null ||
      isAllowedAgentModel(agent.allowedModels, selection.model)
    ) {
      return selection;
    }
    const instance = yield* instances.value.getInstance(selection.instanceId);
    // Until the registry has moved the instance too, its models are the former CLI's.
    if (instance?.driverKind !== agent.baseDriver) return selection;
    const { models } = yield* instance.snapshot.getSnapshot;
    return ownSelection(agent, selection.instanceId, models) ?? selection;
  });
});
