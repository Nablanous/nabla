import {
  AVAILABLE_CONNECTION_STATE,
  BearerConnectionProfile,
  BearerConnectionTarget,
  ConnectionBlockedError,
  type ConnectionCatalogEntry,
  type ConnectionRoute,
} from "@nabla-engine/client-runtime/connection";
import { EnvironmentId } from "@nabla-engine/contracts";
import * as Option from "effect/Option";
import * as AsyncResult from "effect/reactivity/AsyncResult";
import { describe, expect, it, vi } from "vite-plus/test";

import { connectPairing } from "../../connection/onboarding";
import {
  isValidConnectProxyOrigin,
  makeConnectUnpairHandler,
  pairConnectEnvironment,
  readConnectPairRequest,
  readConnectUnpairRequest,
  savedServerPairingNeed,
} from "./connect";

const environmentId = EnvironmentId.make("env-workstation");
const routeAt = (origin: string): ConnectionRoute => {
  const connection = { connectionId: origin, environmentId, label: "Workstation" };
  return {
    target: new BearerConnectionTarget(connection),
    profile: Option.some(
      new BearerConnectionProfile({
        ...connection,
        httpBaseUrl: `${origin}/`,
        wsBaseUrl: `${origin.replace("http", "ws")}/`,
      }),
    ),
  };
};

describe("Nabla Connect requests from Nabla", () => {
  it("takes only Connect's loopback proxy origin", () => {
    for (const valid of [
      "http://127.0.0.1:1",
      "http://127.0.0.1:80",
      "http://127.0.0.1:45678",
      "http://127.0.0.1:65535",
    ]) {
      expect(isValidConnectProxyOrigin(valid), valid).toBe(true);
    }
    for (const invalid of [
      "",
      "http://127.0.0.1:0",
      "http://127.0.0.1:65536",
      "http://127.0.0.1:080",
      "http://127.0.0.1:8080\n",
      "http://127.0.0.1:45678/",
      "http://127.0.0.1:45678/path",
      "http://127.0.0.1:45678?q=1",
      "http://127.0.0.1:45678#hash",
      "http://user:pass@127.0.0.1:45678",
      "https://127.0.0.1:45678",
      "http://localhost:45678",
      "http://[::1]:45678",
      "http://192.168.1.20:45678",
      "127.0.0.1:45678",
      45678,
      null,
    ]) {
      expect(isValidConnectProxyOrigin(invalid), String(invalid)).toBe(false);
    }
  });

  it("reads a pair request strictly, and an unpair request by its environment", () => {
    const pair = {
      proxyOrigin: "http://127.0.0.1:45678",
      credential: " synthetic-pairing-code ",
      label: "Workstation",
      environmentId: "env-workstation",
    };
    expect(readConnectPairRequest(pair)).toEqual({ ...pair, credential: "synthetic-pairing-code" });
    expect(
      readConnectPairRequest({ proxyOrigin: pair.proxyOrigin, credential: pair.credential }),
    ).toEqual({ proxyOrigin: pair.proxyOrigin, credential: "synthetic-pairing-code" });
    for (const bad of [
      { ...pair, proxyOrigin: "http://localhost:45678" },
      { ...pair, credential: "   " },
      { ...pair, credential: "x".repeat(4097) },
      { ...pair, label: 7 },
      { ...pair, environmentId: "" },
      null,
    ]) {
      expect(readConnectPairRequest(bad), JSON.stringify(bad)).toBeNull();
    }
    expect(readConnectUnpairRequest({ environmentId: " env-lab " })).toEqual({
      environmentId: "env-lab",
    });
    for (const bad of [{ environmentId: "  " }, { environmentId: 7 }, {}, null]) {
      expect(readConnectUnpairRequest(bad), JSON.stringify(bad)).toBeNull();
    }
  });

  it("pairs a computer under the name Nabla gives it", async () => {
    const run = vi
      .spyOn(connectPairing, "run")
      .mockResolvedValue(AsyncResult.success(EnvironmentId.make("env-workstation")));
    await expect(
      pairConnectEnvironment({
        proxyOrigin: "http://127.0.0.1:45678",
        credential: "synthetic-pairing-code",
        label: "Workstation",
      }),
    ).resolves.toEqual({ ok: true, environmentId: "env-workstation" });
    expect(run.mock.lastCall?.[1]).toEqual({
      host: "http://127.0.0.1:45678",
      pairingCode: "synthetic-pairing-code",
      label: "Workstation",
    });
    run.mockRestore();
  });

  it("repairs a saved server only after it moved or refused its sign-in", () => {
    const proxy = "http://127.0.0.1:45678";
    const moved = "http://127.0.0.1:45679";
    const saved = (origin: string, more: Partial<ConnectionCatalogEntry> = {}) => ({
      ...routeAt(origin),
      enabled: true,
      ...more,
    });
    const refused = (reason: "authentication" | "unsupported") => ({
      ...AVAILABLE_CONNECTION_STATE,
      phase: "blocked" as const,
      lastFailure: new ConnectionBlockedError({ reason, detail: "Refused" }),
    });
    const need = (entry: ConnectionCatalogEntry, state = AVAILABLE_CONNECTION_STATE) =>
      savedServerPairingNeed(entry, state, proxy);
    expect(need(saved(proxy))).toBe("none");
    expect(need(saved(moved))).toBe("renew");
    expect(need(saved(moved, { alternateRoutes: [routeAt(proxy)] }))).toBe("none");
    // An address the person typed is theirs to keep.
    expect(need(saved("http://192.168.1.20:3773"))).toBe("none");
    expect(need(saved(proxy), refused("authentication"))).toBe("renew");
    expect(need(saved(proxy), refused("unsupported"))).toBe("none");
    // Pairing would switch on a server the person disconnected.
    expect(need(saved(moved, { enabled: false }), refused("authentication"))).toBe("none");
  });

  it("never removes the local primary environment, even when Nabla names it", async () => {
    const removed: Array<string> = [];
    const unpair = makeConnectUnpairHandler({
      readPrimaryEnvironmentId: () => "env-local",
      removeEnvironment: async (environmentId) => {
        removed.push(environmentId);
        return { ok: true, environmentId };
      },
    });
    await expect(unpair({ environmentId: "env-local" })).resolves.toEqual({
      ok: false,
      error: "Cannot remove the local primary environment.",
    });
    await expect(unpair({ environmentId: "env-lab" })).resolves.toEqual({
      ok: true,
      environmentId: "env-lab",
    });
    expect(removed).toEqual(["env-lab"]);
  });
});
