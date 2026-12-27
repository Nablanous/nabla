import type { SecretProviderConfig } from "@nabla-engine/contracts";

export type ClassifiedSecretProvider = { readonly kind: "unsupported" };

/** Unknown kinds and configs that no longer decode are shown read-only; removal stays available. */
export function classifySecretProvider(_provider: SecretProviderConfig): ClassifiedSecretProvider {
  return { kind: "unsupported" };
}
