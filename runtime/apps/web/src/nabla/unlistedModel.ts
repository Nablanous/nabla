import { NABLA_HARNESS_DRIVER, type ProviderDriverKind } from "@nabla-engine/contracts";
import { formatModelSlugName, unlistedModelName } from "@nabla-engine/shared/model";

import { getTriggerDisplayModelName } from "../components/chat/providerIconUtils";

// What DeepSeek Harness calls the models of DeepSeek's own API: `deepseek-official/deepseek-v4-pro`.
// An agent's plan may leave out who serves the model.
const DEEPSEEK_MODEL = /^(deepseek-official\/)?(deepseek-[^/]+)$/u;

const deepSeekName = (model: string) =>
  model
    .split("-")
    .map((word) =>
      word === "deepseek" ? "DeepSeek" : `${word.charAt(0).toUpperCase()}${word.slice(1)}`,
    )
    .join(" ");

/**
 * The name of a model that its provider does not list now: the short one its list would show. A
 * signed-out program lists no model, and what a chat ran on keeps its name meanwhile.
 */
export function unlistedModelLabel(
  model: string,
  driverKind: ProviderDriverKind | null | undefined,
): string {
  const name = unlistedModelName(model);
  if (name !== model) return name;
  const [, served, deepSeek] = DEEPSEEK_MODEL.exec(model) ?? [];
  if (deepSeek !== undefined && (served !== undefined || driverKind === NABLA_HARNESS_DRIVER))
    return deepSeekName(deepSeek);
  return getTriggerDisplayModelName({ slug: model, name: formatModelSlugName(model) }, driverKind);
}
