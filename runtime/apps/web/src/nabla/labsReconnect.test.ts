import {
  ProviderDriverKind,
  ProviderInstanceId,
  type ServerProvider,
  type ServerProviderReconnectNeededModel,
} from "@nabla-engine/contracts";
import { describe, expect, it, vi } from "vite-plus/test";

import { isLabsEntryRecovered, runLabsReconnect } from "./labsReconnect";

const LOCAL_INSTANCE = ProviderInstanceId.make("localModel");
const LOCAL_DRIVER = ProviderDriverKind.make("localModel");
const PUBLISH_URL = "http://127.0.0.1:47600/publish";
const ENTRY = { id: "labs-reconnect:ep_3333333333333333", name: "legacy-helper" };
const LABS_PROVIDER: ServerProvider = {
  instanceId: LOCAL_INSTANCE,
  driver: LOCAL_DRIVER,
  enabled: true,
  installed: true,
  version: null,
  status: "ready",
  auth: { status: "authenticated" },
  checkedAt: "2026-01-01T00:00:00.000Z",
  labsCatalogVerified: true,
  models: [
    {
      slug: "labs:ep_9999999999999999@r1",
      name: "other-model (Labs)",
      isCustom: false,
      capabilities: {},
    },
  ],
  slashCommands: [],
  skills: [],
};

const withRow = (row: ServerProviderReconnectNeededModel): ServerProvider => ({
  ...LABS_PROVIDER,
  reconnectNeededModels: [row],
});

async function reconnect(
  entry: ServerProviderReconnectNeededModel,
  refreshed: ServerProvider | null,
) {
  const openExternal = vi.fn();
  const result = await runLabsReconnect({
    instanceId: LOCAL_INSTANCE,
    entry,
    openExternal,
    refresh: async () => (refreshed ? [refreshed] : null),
  });
  return { ...result, opened: openExternal.mock.calls.map(([url]) => url) };
}

describe("labsReconnect", () => {
  it("opens only the exact loopback /publish URL the refreshed server row gives", async () => {
    // The server builds it from the Labs origin it read, so a custom port stays as it is.
    for (const url of [
      PUBLISH_URL,
      "http://127.0.0.1:47777/publish",
      "http://localhost:47600/publish",
    ]) {
      expect(await reconnect(ENTRY, withRow({ ...ENTRY, reconnectUrl: url }))).toEqual({
        recovered: false,
        navigated: true,
        opened: [url],
      });
    }
    for (const url of [
      "http://127.0.0.1:47600/admin/reset?force=1",
      "http://127.0.0.1:47600/publish/ep_1111111111111111",
      "http://127.0.0.1:47600/publish?force=1",
      "https://remote.example/publish",
      "http://user:pass@127.0.0.1:47600/publish",
    ]) {
      expect(await reconnect(ENTRY, withRow({ ...ENTRY, reconnectUrl: url }))).toEqual({
        recovered: false,
        navigated: false,
        opened: [],
      });
    }
  });

  it("opens nothing when the refresh fails or its row has no URL, even if the clicked row had one", async () => {
    const labsDown: ServerProvider = {
      ...LABS_PROVIDER,
      labsCatalogVerified: false,
      models: [{ slug: "qwen3:4b", name: "qwen3:4b (Ollama)", isCustom: false, capabilities: {} }],
    };
    for (const refreshed of [null, labsDown, withRow(ENTRY)]) {
      expect(await reconnect({ ...ENTRY, reconnectUrl: PUBLISH_URL }, refreshed)).toEqual({
        recovered: false,
        navigated: false,
        opened: [],
      });
    }
  });

  it("counts an entry as recovered only when a verified refresh lists its own endpoint", async () => {
    const ownEndpoint = {
      slug: "labs:ep_3333333333333333@r2",
      name: "legacy-helper (Labs)",
      isCustom: false,
      capabilities: {},
    };
    const recovered: ServerProvider = { ...LABS_PROVIDER, models: [ownEndpoint] };
    expect(await reconnect(ENTRY, recovered)).toEqual({
      recovered: true,
      navigated: false,
      opened: [],
    });

    expect(isLabsEntryRecovered({ ...recovered, labsCatalogVerified: false }, ENTRY)).toBe(false);
    expect(isLabsEntryRecovered(recovered)).toBe(false);
    // The endpoint left the catalog, so its row is gone but nothing came back.
    expect(isLabsEntryRecovered(LABS_PROVIDER, ENTRY)).toBe(false);
    // A saved key with no endpoint ID is not recovered by another endpoint under its name.
    const sameName: ServerProvider = {
      ...LABS_PROVIDER,
      models: [{ ...LABS_PROVIDER.models[0]!, aliases: ["legacy-helper@r1"] }],
    };
    const savedEntry = {
      id: "labs-reconnect:saved:0",
      name: "legacy-helper",
      savedSlugs: ["legacy-helper@r1"],
    };
    expect(isLabsEntryRecovered(sameName, savedEntry)).toBe(false);
    expect(
      await reconnect(savedEntry, {
        ...sameName,
        reconnectNeededModels: [{ ...savedEntry, reconnectUrl: PUBLISH_URL }],
      }),
    ).toEqual({ recovered: false, navigated: true, opened: [PUBLISH_URL] });
  });
});
