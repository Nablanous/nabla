import type { ProviderDriverKind } from "@nabla-engine/contracts";
import { formatModelSlugName, unlistedModelName } from "@nabla-engine/shared/model";

import { getTriggerDisplayModelName } from "../components/chat/providerIconUtils";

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
  return getTriggerDisplayModelName({ slug: model, name: formatModelSlugName(model) }, driverKind);
}
