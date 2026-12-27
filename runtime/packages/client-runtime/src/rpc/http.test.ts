import { EnvironmentId, SPEECH_STREAM_PATH } from "@nabla-engine/contracts";
import { describe, expect, it } from "@effect/vitest";
import * as Effect from "effect/Effect";

import { PrimaryConnectionTarget, type PreparedConnection } from "../connection/model.ts";
import { resolveDeviceHubAccess } from "../state/deviceHubAccess.ts";
import { getEnvironmentSpeechStreamUrl } from "../voice-input/environment.ts";
import { webhookAddress } from "../webhookAddress.ts";
import {
  layerRemoteHttpClient,
  makeEnvironmentHttpApiClient,
  makeEnvironmentHttpApiGroupClient,
  makeEnvironmentHttpApiUrlBuilder,
} from "./http.ts";

const makeRecordingFetch = (...responses: ReadonlyArray<Response>) => {
  const urls: Array<string> = [];
  let index = 0;
  const fetchFn = ((input) => {
    urls.push(String(input));
    const response = responses[index++];
    if (!response) {
      return Promise.reject(new Error(`Unexpected fetch call: ${String(input)}`));
    }
    return Promise.resolve(response);
  }) satisfies typeof fetch;
  return { fetchFn, urls };
};

const sessionResponse = () =>
  Response.json({
    authenticated: false,
    auth: {
      policy: "loopback-browser",
      bootstrapMethods: ["one-time-token"],
      sessionMethods: ["browser-session-cookie"],
      sessionCookieName: "nabla_engine_session",
    },
  });

const ticketResponse = (ticket: string) =>
  Response.json({
    ticket,
    expiresAt: "2026-05-01T12:05:00.000Z",
  });

describe("environment HTTP API base-path handling", () => {
  it("builds root and sub-path API URLs via makeEnvironmentHttpApiUrlBuilder", () => {
    const rootUrls = makeEnvironmentHttpApiUrlBuilder("http://127.0.0.1:3773");
    expect(rootUrls.auth.session()).toBe("http://127.0.0.1:3773/api/auth/session");
    expect(rootUrls.auth.token()).toBe("http://127.0.0.1:3773/oauth/token");
    expect(rootUrls.metadata.descriptor()).toBe(
      "http://127.0.0.1:3773/.well-known/nabla-engine/environment",
    );

    for (const baseUrl of [
      "http://127.0.0.1:5173/api/runtime",
      "http://127.0.0.1:5173/api/runtime/",
      "http://127.0.0.1:5173/api/runtime/?ignored=1#frag",
    ]) {
      const mountedUrls = makeEnvironmentHttpApiUrlBuilder(baseUrl);
      expect(mountedUrls.auth.session()).toBe("http://127.0.0.1:5173/api/runtime/api/auth/session");
      expect(mountedUrls.auth.token()).toBe("http://127.0.0.1:5173/api/runtime/oauth/token");
      expect(mountedUrls.metadata.descriptor()).toBe(
        "http://127.0.0.1:5173/api/runtime/.well-known/nabla-engine/environment",
      );
      expect(mountedUrls.orchestration.shellSnapshot({ query: {} })).toBe(
        "http://127.0.0.1:5173/api/runtime/api/orchestration/shell",
      );
    }
  });

  it.effect("sends HttpApiClient.make requests under root and /api/runtime/ prefixes", () =>
    Effect.gen(function* () {
      const recording = makeRecordingFetch(sessionResponse(), sessionResponse(), sessionResponse());

      yield* Effect.gen(function* () {
        const rootClient = yield* makeEnvironmentHttpApiClient("http://127.0.0.1:3773/");
        yield* rootClient.auth.session({ headers: {} });

        const mountedClient = yield* makeEnvironmentHttpApiClient(
          "http://127.0.0.1:5173/api/runtime",
        );
        yield* mountedClient.auth.session({ headers: {} });

        const mountedGroup = yield* makeEnvironmentHttpApiGroupClient(
          "http://127.0.0.1:5173/api/runtime/",
          "auth",
        );
        yield* mountedGroup.session({ headers: {} });
      }).pipe(Effect.provide(layerRemoteHttpClient(recording.fetchFn)));

      expect(recording.urls).toEqual([
        "http://127.0.0.1:3773/api/auth/session",
        "http://127.0.0.1:5173/api/runtime/api/auth/session",
        "http://127.0.0.1:5173/api/runtime/api/auth/session",
      ]);
    }),
  );

  it.effect("preserves /api/runtime/ for device hub, speech stream, and webhook URLs", () =>
    Effect.gen(function* () {
      const recording = makeRecordingFetch(
        ticketResponse("media-ticket-root"),
        ticketResponse("media-ticket-mounted"),
      );
      const makePrepared = (httpBaseUrl: string, wsBaseUrl: string): PreparedConnection => ({
        environmentId: EnvironmentId.make("env-1"),
        label: "Primary",
        httpBaseUrl,
        socketUrl: `${wsBaseUrl}/ws`,
        httpAuthorization: null,
        target: new PrimaryConnectionTarget({
          environmentId: EnvironmentId.make("env-1"),
          label: "Primary",
          httpBaseUrl,
          wsBaseUrl,
        }),
      });

      const rootPrepared = makePrepared("http://127.0.0.1:3773/", "ws://127.0.0.1:3773/");
      const mountedPrepared = makePrepared(
        "https://host.example/api/runtime",
        "wss://host.example/api/runtime",
      );

      const { rootHub, mountedHub, rootSpeech, mountedSpeech } = yield* Effect.gen(function* () {
        const rootHub = yield* resolveDeviceHubAccess({
          prepared: rootPrepared,
          hubBasePath: "/api/preview-stream",
        });
        const mountedHub = yield* resolveDeviceHubAccess({
          prepared: mountedPrepared,
          hubBasePath: "/api/preview-stream",
        });
        const rootSpeech = yield* getEnvironmentSpeechStreamUrl(rootPrepared);
        const mountedSpeech = yield* getEnvironmentSpeechStreamUrl(mountedPrepared);
        return { rootHub, mountedHub, rootSpeech, mountedSpeech };
      }).pipe(Effect.provide(layerRemoteHttpClient(recording.fetchFn)));

      expect(rootHub.httpBase).toBe("http://127.0.0.1:3773/api/preview-stream");
      expect(rootHub.wsBase).toBe("ws://127.0.0.1:3773/api/preview-stream");
      expect(mountedHub.httpBase).toBe("https://host.example/api/runtime/api/preview-stream");
      expect(mountedHub.wsBase).toBe("wss://host.example/api/runtime/api/preview-stream");

      expect(rootSpeech).toBe(
        `ws://127.0.0.1:3773${SPEECH_STREAM_PATH}?wsTicket=media-ticket-root`,
      );
      expect(mountedSpeech).toBe(
        `wss://host.example/api/runtime${SPEECH_STREAM_PATH}?wsTicket=media-ticket-mounted`,
      );
      expect(recording.urls).toEqual([
        "http://127.0.0.1:3773/api/auth/websocket-ticket/media",
        "https://host.example/api/runtime/api/auth/websocket-ticket/media",
      ]);

      expect(
        webhookAddress(
          { url: null, path: "/api/webhooks/hook-1", hasSecret: false },
          "http://127.0.0.1:3773/",
        ).address,
      ).toBe("http://127.0.0.1:3773/api/webhooks/hook-1");
      expect(
        webhookAddress(
          { url: null, path: "/api/webhooks/hook-1", hasSecret: false },
          "https://host.example/api/runtime",
        ).address,
      ).toBe("https://host.example/api/runtime/api/webhooks/hook-1");
    }),
  );
});
