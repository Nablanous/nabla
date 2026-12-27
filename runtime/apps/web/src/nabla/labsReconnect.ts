import type {
  ProviderInstanceId,
  ServerProvider,
  ServerProviderReconnectNeededModel,
} from "@nabla-engine/contracts";
import {
  buildLabsPublishUrl,
  extractLabsEndpointId,
  isCanonicalLabsModelSlug,
} from "@nabla-engine/shared/model";
import { readLocalApi } from "../localApi";

/**
 * Counts a failing Labs entry as recovered ONLY when a fresh snapshot verified the live Labs
 * catalog (`labsCatalogVerified === true`), the entry left `reconnectNeededModels`, AND the same
 * endpoint ID is now present as a valid live canonical Labs model.
 */
export function isLabsEntryRecovered(
  refreshedProvider: ServerProvider | undefined,
  entry?: ServerProviderReconnectNeededModel | undefined,
): boolean {
  if (!refreshedProvider || refreshedProvider.labsCatalogVerified !== true) {
    return false;
  }
  const remainingReconnect = refreshedProvider.reconnectNeededModels ?? [];
  const matchingRemaining = entry
    ? remainingReconnect.find((candidate) => candidate.id === entry.id)
    : remainingReconnect[0];
  if (matchingRemaining !== undefined) {
    return false;
  }

  const liveLabsModels = refreshedProvider.models.filter(
    (model) => !model.isCustom && isCanonicalLabsModelSlug(model.slug),
  );
  if (liveLabsModels.length === 0 || !entry) {
    return false;
  }

  const entryEndpointId =
    extractLabsEndpointId(entry.id.replace(/^labs-reconnect:/i, "")) ??
    entry.savedSlugs?.map((slug) => extractLabsEndpointId(slug)).find((id) => id !== null) ??
    null;
  if (entryEndpointId === null) {
    return false;
  }
  return liveLabsModels.some((model) => extractLabsEndpointId(model.slug) === entryEndpointId);
}

/**
 * Refreshes the Local Models provider first so a republished Labs endpoint recovers in place.
 * Otherwise opens the Labs publish screen, only at the URL this refresh's row for the entry gives:
 * the server builds it from the Labs origin it just read. Without one, nothing opens and the entry
 * stays reconnect-needed.
 */
export async function runLabsReconnect(input: {
  readonly instanceId: ProviderInstanceId;
  readonly entry?: ServerProviderReconnectNeededModel | undefined;
  readonly refresh: () => Promise<ReadonlyArray<ServerProvider> | null>;
  readonly openExternal?: ((url: string) => void | Promise<void>) | undefined;
}): Promise<{ readonly recovered: boolean; readonly navigated: boolean }> {
  const providers = await input.refresh();
  const refreshedProvider = providers?.find((provider) => provider.instanceId === input.instanceId);
  if (isLabsEntryRecovered(refreshedProvider, input.entry)) {
    return { recovered: true, navigated: false };
  }
  const remaining = refreshedProvider?.reconnectNeededModels ?? [];
  const reconnectUrl = (
    input.entry ? remaining.find((candidate) => candidate.id === input.entry?.id) : remaining[0]
  )?.reconnectUrl;
  const openExternal = input.openExternal ?? readLocalApi()?.shell.openExternal;
  if (!reconnectUrl || buildLabsPublishUrl(reconnectUrl) !== reconnectUrl || !openExternal) {
    return { recovered: false, navigated: false };
  }
  await openExternal(reconnectUrl);
  return { recovered: false, navigated: true };
}
