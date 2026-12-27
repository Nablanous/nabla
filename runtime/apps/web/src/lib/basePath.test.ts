import { afterEach, describe, expect, it, vi } from "vite-plus/test";

import {
  getRuntimeBasePath,
  joinRuntimeAssetPath,
  joinRuntimePath,
  normalizeRuntimeBasePath,
  normalizeViteBasePath,
  stripRuntimeBasePath,
} from "./basePath";

describe("normalizeViteBasePath", () => {
  it("defaults to root and normalizes clean root-relative base paths", () => {
    expect(normalizeViteBasePath(undefined)).toBe("/");
    expect(normalizeViteBasePath("")).toBe("/");
    expect(normalizeViteBasePath("   ")).toBe("/");
    expect(normalizeViteBasePath("/")).toBe("/");
    expect(normalizeViteBasePath("/api/runtime")).toBe("/api/runtime/");
    expect(normalizeViteBasePath("/api/runtime/")).toBe("/api/runtime/");
    expect(normalizeViteBasePath(" /api/runtime/ ")).toBe("/api/runtime/");
    expect(normalizeViteBasePath("/v1/chat-engine_app.1")).toBe("/v1/chat-engine_app.1/");
  });

  it.each([
    "api/runtime",
    "./api/runtime",
    "../api/runtime",
    "/api/../runtime",
    "/api/..",
    "/api/.",
    "//evil.example/runtime",
    "/api//runtime",
    "/api/runtime//",
    "https://evil.example/api/runtime",
    "http://127.0.0.1:5173/api/runtime",
    "javascript:alert(1)",
    "/api/runtime?x=1",
    "/api/runtime#hash",
    "/api\\runtime",
    "/api/run time",
    "/api/런타임",
    "/api/runtime\n",
    "/api",
    "/api/",
    "/API",
    "/ws",
    "/oauth",
    "/.well-known",
    "/mcp",
    "/assets",
    "/guest",
    "/pair",
  ])("rejects unsafe base path %j", (unsafeValue) => {
    expect(() => normalizeViteBasePath(unsafeValue)).toThrow(/Invalid NABLA_RUNTIME_BASE_PATH/);
  });
});

describe("runtime base path helpers", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("normalizes Vite BASE_URL values into prefix form", () => {
    expect(normalizeRuntimeBasePath(undefined)).toBe("");
    expect(normalizeRuntimeBasePath("")).toBe("");
    expect(normalizeRuntimeBasePath("/")).toBe("");
    expect(normalizeRuntimeBasePath("./")).toBe("");
    expect(normalizeRuntimeBasePath("/api/runtime")).toBe("/api/runtime");
    expect(normalizeRuntimeBasePath("/api/runtime/")).toBe("/api/runtime");
    expect(normalizeRuntimeBasePath("api/runtime/")).toBe("/api/runtime");
  });

  it("reads import.meta.env.BASE_URL via getRuntimeBasePath", () => {
    vi.stubEnv("BASE_URL", "/");
    expect(getRuntimeBasePath()).toBe("");

    vi.stubEnv("BASE_URL", "./");
    expect(getRuntimeBasePath()).toBe("");

    vi.stubEnv("BASE_URL", "/api/runtime/");
    expect(getRuntimeBasePath()).toBe("/api/runtime");
  });

  it("joins engine-relative paths under both root and /api/runtime/ without duplicating slashes", () => {
    vi.stubEnv("BASE_URL", "/");
    expect(joinRuntimePath("/")).toBe("/");
    expect(joinRuntimePath("/pair")).toBe("/pair");
    expect(joinRuntimePath("/api/guest/session")).toBe("/api/guest/session");
    expect(joinRuntimePath("api/guest/session")).toBe("/api/guest/session");

    vi.stubEnv("BASE_URL", "/api/runtime/");
    expect(joinRuntimePath("/")).toBe("/api/runtime/");
    expect(joinRuntimePath("")).toBe("/api/runtime/");
    expect(joinRuntimePath("/pair")).toBe("/api/runtime/pair");
    expect(joinRuntimePath("/api/guest/session")).toBe("/api/runtime/api/guest/session");
    expect(joinRuntimePath("/api/runtime-other")).toBe("/api/runtime/api/runtime-other");

    expect(joinRuntimePath("/third-party-licenses.json", "/api/runtime/")).toBe(
      "/api/runtime/third-party-licenses.json",
    );
    expect(joinRuntimeAssetPath("/third-party-licenses.json")).toBe(
      "/api/runtime/third-party-licenses.json",
    );
    vi.stubEnv("BASE_URL", "/");
    expect(joinRuntimeAssetPath("/third-party-licenses.json")).toBe("/third-party-licenses.json");
  });

  it("strips the runtime base path on segment boundaries only", () => {
    vi.stubEnv("BASE_URL", "/");
    expect(stripRuntimeBasePath("/pair")).toBe("/pair");
    expect(stripRuntimeBasePath("/")).toBe("/");

    vi.stubEnv("BASE_URL", "/api/runtime/");
    expect(stripRuntimeBasePath("/api/runtime")).toBe("/");
    expect(stripRuntimeBasePath("/api/runtime/")).toBe("/");
    expect(stripRuntimeBasePath("/api/runtime/pair")).toBe("/pair");
    expect(stripRuntimeBasePath("/api/runtime/nabla/settings/chat")).toBe("/nabla/settings/chat");
    expect(stripRuntimeBasePath("/api/runtime/guest")).toBe("/guest");
    expect(stripRuntimeBasePath("/api/runtime-other/pair")).toBe("/api/runtime-other/pair");
    expect(stripRuntimeBasePath("/pair")).toBe("/pair");
  });
});
