/** What an agent runs on: the model it names and its effort as that model's own option. */
import type {
  ModelSelection,
  NablaEngineAgent,
  ProviderOptionSelection,
  ServerProvider,
} from "@nabla-engine/contracts";

type Models = ServerProvider["models"];

// Ids `delegate_task` and `engine_thread_launch` read as an effort level, as the picker does.
const REASONING_OPTION_IDS: ReadonlySet<string> = new Set([
  "reasoningEffort",
  "effort",
  "reasoning",
  "thinking",
]);

const advertisedModel = (models: Models, model: string) =>
  models.find((candidate) => candidate.slug === model) ??
  models.find((candidate) =>
    candidate.aliases?.some((alias) => alias.toLowerCase() === model.toLowerCase()),
  );

/** What `delegate_task` runs on an instance it does not inherit from: its first current model. */
export const defaultModel = (models: Models) =>
  (models.find((model) => model.isLegacy !== true) ?? models[0])?.slug ?? null;

/** Whether an option of `model` says how hard it thinks. */
export const isEffortOption = (models: Models, model: string, id: string): boolean =>
  REASONING_OPTION_IDS.has(id) ||
  (advertisedModel(models, model)?.capabilities?.optionDescriptors ?? []).some(
    (descriptor) =>
      descriptor.id === id && descriptor.type === "select" && descriptor.role === "reasoning",
  );

/** The effort as the option `model` has for it; undefined where the model offers no such level. */
export const effortOptions = (
  models: Models,
  model: string,
  effort: string | null,
): ReadonlyArray<ProviderOptionSelection> | undefined => {
  if (effort === null) return undefined;
  const reasoning = advertisedModel(models, model)?.capabilities?.optionDescriptors?.find(
    (descriptor) =>
      descriptor.type === "select" &&
      (descriptor.role === "reasoning" || REASONING_OPTION_IDS.has(descriptor.id)),
  );
  return reasoning?.type === "select" &&
    reasoning.options.some(
      (option) => option.id === effort && !reasoning.promptInjectedValues?.includes(option.id),
    )
    ? [{ id: reasoning.id, value: effort }]
    : undefined;
};

/** The agent's own model and effort on `models`, its instance's; null when it names no model there. */
export const ownSelection = (
  agent: Pick<NablaEngineAgent, "model" | "effort">,
  instanceId: ModelSelection["instanceId"],
  models: Models,
): ModelSelection | null => {
  const model = agent.model ?? defaultModel(models);
  if (model === null) return null;
  const options = effortOptions(models, model, agent.effort);
  return { instanceId, model, ...(options === undefined ? {} : { options }) };
};
