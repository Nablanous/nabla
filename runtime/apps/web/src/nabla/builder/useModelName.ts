import {
  type EnvironmentId,
  PROVIDER_DISPLAY_NAMES,
  ProviderDriverKind,
} from "@nabla-engine/contracts";

import { useEnvironmentProviders } from "../../state/environments";
import { nablaGoneAgentModelName } from "../agentNames";

/** Names a model as the chat does, or its provider for an agent that runs any of its models. */
export function useModelName(environmentId: EnvironmentId) {
  const providers = useEnvironmentProviders().get(environmentId) ?? [];
  return (driver: string | null, model: string | null) => {
    if (driver === null) return model ?? "";
    const driverKind = ProviderDriverKind.make(driver);
    return model === null
      ? (PROVIDER_DISPLAY_NAMES[driverKind] ?? driver)
      : nablaGoneAgentModelName({ driverKind }, model, providers);
  };
}
