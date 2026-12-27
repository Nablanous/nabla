import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, describe, expect, it } from "@effect/vitest";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import { HttpServerRequest } from "effect/http";

import { checkRequestDpopProof } from "./auth/dpop.ts";
import { makeDpopKey } from "./auth/dpop.testkit.ts";
import * as ServerSecretStore from "./auth/ServerSecretStore.ts";
import * as ServerConfig from "./config.ts";
import { publicRequestUrl, requestUrl, trustedForwardedPrefix } from "./requestUrl.ts";

const makeRequest = (input: {
  readonly url: string;
  readonly method?: string;
  readonly headers?: Record<string, string>;
  readonly peerAddress?: string;
}): HttpServerRequest.HttpServerRequest => {
  const parsedUrl = new URL(input.url);
  const base = HttpServerRequest.fromWeb(
    new Request(input.url, {
      method: input.method ?? "GET",
      headers: {
        host: parsedUrl.host,
        ...input.headers,
      },
    }),
  );
  if (input.peerAddress === undefined) {
    return base;
  }
  return Object.create(base, {
    peerAddress: {
      value: Option.some(input.peerAddress),
      enumerable: true,
    },
  }) as HttpServerRequest.HttpServerRequest;
};

describe("publicRequestUrl and trustedForwardedPrefix", () => {
  it("reconstructs public URLs from Nabla's direct-loopback X-Nabla-Runtime-Base-Url header", () => {
    const request = makeRequest({
      url: "http://127.0.0.1:43773/api/auth/websocket-ticket/rpc?foo=1",
      method: "POST",
      headers: {
        "x-nabla-runtime-base-url": "https://host.tailnet.ts.net:8443/api/runtime",
      },
      peerAddress: "127.0.0.1",
    });

    // Internal requestUrl stays unprefixed for internal route handlers.
    expect(Option.map(requestUrl(request), (url) => url.href)).toEqual(
      Option.some("http://127.0.0.1:43773/api/auth/websocket-ticket/rpc?foo=1"),
    );
    // Public URL reconstructs scheme, host, and mount prefix.
    expect(Option.map(publicRequestUrl(request), (url) => url.href)).toEqual(
      Option.some(
        "https://host.tailnet.ts.net:8443/api/runtime/api/auth/websocket-ticket/rpc?foo=1",
      ),
    );
    expect(trustedForwardedPrefix(request)).toBe("/api/runtime");
  });

  it("reconstructs public URLs from standard loopback reverse-proxy headers", () => {
    const request = makeRequest({
      url: "http://127.0.0.1:43773/ws?wsTicket=abc",
      headers: {
        "x-forwarded-proto": "https",
        "x-forwarded-host": "proxy.example.invalid",
        "x-forwarded-prefix": "/api/runtime/",
      },
      peerAddress: "::ffff:127.0.0.1",
    });

    expect(Option.map(publicRequestUrl(request), (url) => url.href)).toEqual(
      Option.some("https://proxy.example.invalid/api/runtime/ws?wsTicket=abc"),
    );
    expect(trustedForwardedPrefix(request)).toBe("/api/runtime");
  });

  it("ignores X-Nabla-Runtime-Base-Url when external proxy or Connect tunnel headers are present", () => {
    const tunneled = makeRequest({
      url: "http://127.0.0.1:43773/api/auth/websocket-ticket/rpc",
      method: "POST",
      headers: {
        "x-nabla-connect-tunnel": "secret-token",
        "x-nabla-runtime-base-url": "https://attacker.example/api/runtime",
        "x-forwarded-host": "attacker.example",
        "x-forwarded-prefix": "/api/runtime",
      },
      peerAddress: "127.0.0.1",
    });
    expect(Option.map(publicRequestUrl(tunneled), (url) => url.href)).toEqual(
      Option.some("http://127.0.0.1:43773/api/auth/websocket-ticket/rpc"),
    );
    expect(trustedForwardedPrefix(tunneled)).toBeUndefined();

    const tailscaleProxied = makeRequest({
      url: "http://127.0.0.1:43773/api/auth/session",
      headers: {
        "x-forwarded-for": "100.64.0.2",
        "x-nabla-runtime-base-url": "https://attacker.example/api/runtime",
      },
      peerAddress: "127.0.0.1",
    });
    expect(Option.map(publicRequestUrl(tailscaleProxied), (url) => url.href)).toEqual(
      Option.some("http://127.0.0.1:43773/api/auth/session"),
    );
    expect(trustedForwardedPrefix(tailscaleProxied)).toBeUndefined();
  });

  it("fails closed for non-loopback peers, missing peer addresses, and malformed or mismatched proxy headers", () => {
    const nonLoopback = makeRequest({
      url: "http://192.168.1.10:43773/ws",
      headers: {
        "x-forwarded-proto": "https",
        "x-nabla-runtime-base-url": "https://attacker.example/api/runtime",
        "x-forwarded-host": "attacker.example",
        "x-forwarded-prefix": "/api/runtime",
      },
      peerAddress: "192.168.1.50",
    });
    expect(Option.map(requestUrl(nonLoopback), (url) => url.href)).toEqual(
      Option.some("http://192.168.1.10:43773/ws"),
    );
    expect(Option.map(publicRequestUrl(nonLoopback), (url) => url.href)).toEqual(
      Option.some("http://192.168.1.10:43773/ws"),
    );
    expect(trustedForwardedPrefix(nonLoopback)).toBeUndefined();

    const missingPeer = makeRequest({
      url: "http://127.0.0.1:43773/ws",
      headers: {
        "x-nabla-runtime-base-url": "https://attacker.example/api/runtime",
      },
    });
    expect(Option.map(publicRequestUrl(missingPeer), (url) => url.href)).toEqual(
      Option.some("http://127.0.0.1:43773/ws"),
    );

    const reservedPrefix = makeRequest({
      url: "http://127.0.0.1:43773/ws",
      headers: {
        "x-forwarded-prefix": "/api",
      },
      peerAddress: "127.0.0.1",
    });
    expect(Option.isNone(publicRequestUrl(reservedPrefix))).toBe(true);

    const mismatchedPrefix = makeRequest({
      url: "http://127.0.0.1:43773/ws",
      headers: {
        "x-nabla-runtime-base-url": "https://host.example/other",
      },
      peerAddress: "127.0.0.1",
    });
    expect(
      Option.isNone(publicRequestUrl(mismatchedPrefix, { expectedBasePath: "/api/runtime" })),
    ).toBe(true);
  });

  it.effect("verifies DPoP proofs on mounted ticket POST and WebSocket upgrade requests", () =>
    Effect.gen(function* () {
      const key = makeDpopKey();
      const nowEpochSeconds = Math.floor((yield* DateTime.now).epochMilliseconds / 1_000);

      const ticketUrl = "https://host.example.invalid/api/runtime/api/auth/websocket-ticket/rpc";
      const ticketProof = key.sign({
        method: "POST",
        url: ticketUrl,
        token: "dpop-access-token",
        iat: nowEpochSeconds,
      });
      const ticketRequest = makeRequest({
        url: "http://127.0.0.1:43773/api/auth/websocket-ticket/rpc",
        method: "POST",
        headers: {
          dpop: ticketProof,
          "x-nabla-runtime-base-url": "https://host.example.invalid/api/runtime",
        },
        peerAddress: "127.0.0.1",
      });

      const checkedTicket = yield* checkRequestDpopProof({
        request: ticketRequest,
        expectedThumbprint: key.thumbprint,
        expectedAccessToken: "dpop-access-token",
      });
      assert.strictEqual(checkedTicket.thumbprint, key.thumbprint);

      const wsProof = key.sign({
        method: "GET",
        url: "https://host.example.invalid/api/runtime/ws",
        token: "rpc-ws-ticket",
        iat: nowEpochSeconds,
      });
      const wsRequest = makeRequest({
        url: "http://127.0.0.1:43773/ws?wsTicket=rpc-ws-ticket",
        method: "GET",
        headers: {
          "x-nabla-runtime-base-url": "https://host.example.invalid/api/runtime",
        },
        peerAddress: "127.0.0.1",
      });

      const checkedWs = yield* checkRequestDpopProof({
        request: wsRequest,
        proof: wsProof,
        expectedThumbprint: key.thumbprint,
        expectedAccessToken: "rpc-ws-ticket",
      });
      assert.strictEqual(checkedWs.thumbprint, key.thumbprint);

      // A spoofed non-loopback request carrying the same header fails htu validation.
      const spoofedWsRequest = makeRequest({
        url: "http://127.0.0.1:43773/ws?wsTicket=rpc-ws-ticket",
        method: "GET",
        headers: {
          "x-nabla-runtime-base-url": "https://host.example.invalid/api/runtime",
        },
        peerAddress: "192.168.1.50",
      });
      const spoofedExit = yield* Effect.exit(
        checkRequestDpopProof({
          request: spoofedWsRequest,
          proof: wsProof,
          expectedThumbprint: key.thumbprint,
          expectedAccessToken: "rpc-ws-ticket",
        }),
      );
      assert.isTrue(Exit.isFailure(spoofedExit));
    }).pipe(
      Effect.scoped,
      Effect.provide(
        ServerSecretStore.layer.pipe(
          Layer.provideMerge(
            ServerConfig.layerTest(process.cwd(), { prefix: "nabla-dpop-request-url-" }),
          ),
          Layer.provideMerge(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)),
        ),
      ),
    ),
  );
});
