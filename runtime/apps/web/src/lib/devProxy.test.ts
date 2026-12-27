import { describe, expect, it } from "vite-plus/test";

import { buildViteDevProxy } from "../../vite/devProxy";

describe("buildViteDevProxy", () => {
  it("uses root backend prefixes without rewrite when base path is /", () => {
    const proxy = buildViteDevProxy("http://localhost:3773/", "/");

    expect(Object.keys(proxy)).toEqual(["/api", "/oauth", "/.well-known", "/ws", "/mcp"]);
    expect(proxy["/api"]).toEqual({
      target: "http://localhost:3773/",
      changeOrigin: true,
      ws: true,
    });
    expect(proxy["/ws"]).toEqual({
      target: "http://localhost:3773/",
      changeOrigin: false,
      ws: true,
    });
    expect(proxy["/oauth"]?.rewrite).toBeUndefined();
  });

  it("scopes backend prefixes under /api/runtime and rewrites them to upstream root", () => {
    const proxy = buildViteDevProxy("http://localhost:3773/", "/api/runtime/");

    expect(Object.keys(proxy)).toEqual([
      "/api/runtime/api",
      "/api/runtime/oauth",
      "/api/runtime/.well-known",
      "/api/runtime/ws",
      "/api/runtime/mcp",
    ]);
    // Must not swallow Vite app/assets under /api/runtime/assets/*
    expect(proxy["/api"]).toBeUndefined();
    expect(proxy["/api/runtime/assets"]).toBeUndefined();

    expect(proxy["/api/runtime/api"]?.ws).toBe(true);
    expect(proxy["/api/runtime/api"]?.changeOrigin).toBe(true);
    expect(proxy["/api/runtime/ws"]?.ws).toBe(true);
    expect(proxy["/api/runtime/ws"]?.changeOrigin).toBe(false);
    expect(proxy["/api/runtime/api"]?.rewrite?.("/api/runtime/api/auth/session")).toBe(
      "/api/auth/session",
    );
    expect(proxy["/api/runtime/ws"]?.rewrite?.("/api/runtime/ws?orchestrationProtocol=2")).toBe(
      "/ws?orchestrationProtocol=2",
    );
    expect(
      proxy["/api/runtime/.well-known"]?.rewrite?.(
        "/api/runtime/.well-known/nabla-engine/environment",
      ),
    ).toBe("/.well-known/nabla-engine/environment");
  });
});
