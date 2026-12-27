import { describe, expect, it } from "vite-plus/test";

import {
  deriveWsBaseUrl,
  environmentEndpointUrl,
  joinEndpointPathname,
  normalizeBasePathname,
  normalizeHttpBaseUrl,
  resolveRpcSocketUrl,
} from "./endpoint.ts";

describe("advertised endpoint helpers", () => {
  it("normalizes HTTP and WebSocket base URLs", () => {
    expect(normalizeHttpBaseUrl("https://example.com/path?x=1#hash")).toBe("https://example.com/");
    expect(normalizeHttpBaseUrl("wss://example.com/socket")).toBe("https://example.com/");
    expect(deriveWsBaseUrl("https://example.com/api")).toBe("wss://example.com/");
    expect(deriveWsBaseUrl("http://127.0.0.1:3773")).toBe("ws://127.0.0.1:3773/");
  });
});

describe("base pathname helpers", () => {
  it("normalizes root and non-root base pathnames", () => {
    expect(normalizeBasePathname("")).toBe("");
    expect(normalizeBasePathname("/")).toBe("");
    expect(normalizeBasePathname("///")).toBe("");
    expect(normalizeBasePathname("/api/runtime")).toBe("/api/runtime");
    expect(normalizeBasePathname("/api/runtime/")).toBe("/api/runtime");
    expect(normalizeBasePathname("/api/runtime///")).toBe("/api/runtime");
    expect(normalizeBasePathname("api/runtime/")).toBe("/api/runtime");
  });

  it("joins engine-relative endpoint pathnames cleanly under any mount base", () => {
    expect(joinEndpointPathname("/", "/ws")).toBe("/ws");
    expect(joinEndpointPathname("", "/ws")).toBe("/ws");
    expect(joinEndpointPathname("/", "/")).toBe("/");
    expect(joinEndpointPathname("/api/runtime", "/ws")).toBe("/api/runtime/ws");
    expect(joinEndpointPathname("/api/runtime/", "/api/auth/session")).toBe(
      "/api/runtime/api/auth/session",
    );
    expect(joinEndpointPathname("/api/runtime/", "/")).toBe("/api/runtime/");
    expect(joinEndpointPathname("/api/runtime", "/api/runtime-extra")).toBe(
      "/api/runtime/api/runtime-extra",
    );
    // Engine-relative paths always stay beneath the mount, matching Effect HttpApiClient.
    expect(joinEndpointPathname("/api", "/api/auth/session")).toBe("/api/api/auth/session");
  });

  it("resolves default /ws and preserves explicit upgrade pathnames verbatim", () => {
    expect(resolveRpcSocketUrl("wss://example.com/").toString()).toBe("wss://example.com/ws");
    expect(resolveRpcSocketUrl("wss://example.com/ws").toString()).toBe("wss://example.com/ws");
    expect(resolveRpcSocketUrl("wss://example.com/socket").toString()).toBe(
      "wss://example.com/socket",
    );
    expect(resolveRpcSocketUrl("wss://example.com/api/runtime/ws").toString()).toBe(
      "wss://example.com/api/runtime/ws",
    );
    expect(resolveRpcSocketUrl("wss://example.com/api/runtime/socket").toString()).toBe(
      "wss://example.com/api/runtime/socket",
    );
  });

  it("preserves non-root base pathnames in environmentEndpointUrl", () => {
    expect(environmentEndpointUrl("http://127.0.0.1:3773/", "/api/auth/session")).toBe(
      "http://127.0.0.1:3773/api/auth/session",
    );
    expect(environmentEndpointUrl("http://127.0.0.1:5173/api/runtime", "/api/auth/session")).toBe(
      "http://127.0.0.1:5173/api/runtime/api/auth/session",
    );
    expect(
      environmentEndpointUrl(
        "https://host.example/api/runtime/?foo=1#bar",
        "/.well-known/nabla-engine/environment",
      ),
    ).toBe("https://host.example/api/runtime/.well-known/nabla-engine/environment");
    expect(environmentEndpointUrl("https://host.example/api/runtime/", "/api/preview-stream")).toBe(
      "https://host.example/api/runtime/api/preview-stream",
    );
  });
});
