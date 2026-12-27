import { createMemoryHistory, createRootRoute, createRoute } from "@tanstack/react-router";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";

vi.mock("./routeTree.gen", () => {
  const root = createRootRoute({});
  const index = createRoute({ getParentRoute: () => root, path: "/" });
  const pair = createRoute({ getParentRoute: () => root, path: "/pair" });
  const guest = createRoute({ getParentRoute: () => root, path: "/guest" });
  const nablaSettings = createRoute({ getParentRoute: () => root, path: "/nabla/settings/$page" });
  return { routeTree: root.addChildren([index, pair, guest, nablaSettings]) };
});

import { getRouter } from "./router";

describe("getRouter basepath", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("uses root / basepath by default", async () => {
    vi.stubEnv("BASE_URL", "/");
    const router = getRouter(createMemoryHistory({ initialEntries: ["/pair"] }));
    await router.load();

    expect(router.basepath).toBe("/");
    expect(router.state.location.pathname).toBe("/pair");
    expect(router.state.location.publicHref).toBe("/pair");
    expect(router.buildLocation({ to: "/guest" as never }).publicHref).toBe("/guest");
  });

  it("mounts routes under /api/runtime when BASE_URL is /api/runtime/", async () => {
    vi.stubEnv("BASE_URL", "/api/runtime/");
    const router = getRouter(
      createMemoryHistory({ initialEntries: ["/api/runtime/nabla/settings/chat"] }),
    );
    await router.load();

    expect(router.basepath).toBe("/api/runtime");
    expect(router.state.location.pathname).toBe("/nabla/settings/chat");
    expect(router.state.location.publicHref).toBe("/api/runtime/nabla/settings/chat");
    expect(router.buildLocation({ to: "/" as never }).publicHref).toBe("/api/runtime/");
    expect(router.buildLocation({ to: "/pair" as never }).publicHref).toBe("/api/runtime/pair");
    expect(router.buildLocation({ to: "/guest" as never }).publicHref).toBe("/api/runtime/guest");
  });

  it("supports an explicit basepath override for tests", async () => {
    vi.stubEnv("BASE_URL", "/");
    const router = getRouter(createMemoryHistory({ initialEntries: ["/api/runtime/"] }), {
      basepath: "/api/runtime/",
    });
    await router.load();

    expect(router.basepath).toBe("/api/runtime");
    expect(router.state.location.pathname).toBe("/");
    expect(router.state.location.publicHref).toBe("/api/runtime/");
  });
});
