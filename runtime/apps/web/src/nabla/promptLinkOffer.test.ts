import { afterEach, expect, it, vi } from "vite-plus/test";

import { promptLinkFor } from "~/components/promptLinks/copyPromptLink";

afterEach(() => {
  vi.unstubAllEnvs();
});

it("offers a prompt link only where a hosted app would open it", () => {
  expect(promptLinkFor("Fix the build")).toBeNull();
  vi.stubEnv("VITE_HOSTED_APP_URL", "https://app.example.test");
  expect(promptLinkFor("Fix the build")).toBe("https://app.example.test/new?prompt=Fix+the+build");
});
