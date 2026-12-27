import { expect, it, vi } from "vite-plus/test";

vi.hoisted(() => vi.stubEnv("VITE_NABLA_NATIVE", "true"));

// Only the services under test are replaced; the real app boot (startAppServices) runs.
const started = vi.hoisted(() => ({
  notifications: vi.fn(() => () => {}),
  announcements: vi.fn(() => () => {}),
  guideRuns: vi.fn(() => () => {}),
  previews: vi.fn(() => () => {}),
}));
vi.mock(import("../components/ThreadNotificationCoordinator"), async (original) => ({
  ...(await original()),
  startThreadNotifications: started.notifications,
}));
vi.mock(import("../components/BackgroundThreadAnnouncer"), async (original) => ({
  ...(await original()),
  startBackgroundThreadAnnouncements: started.announcements,
}));
vi.mock(
  import("../components/pullRequest/guide/PullRequestGuideRunCoordinator"),
  async (original) => ({
    ...(await original()),
    startGuideRunNotifications: started.guideRuns,
  }),
);
vi.mock(import("../components/preview/agentOpenedPreviews"), async (original) => ({
  ...(await original()),
  startAgentOpenedPreviews: started.previews,
}));

import { makeTestNablaHost } from "../../test/nablaHost";
import { startNativeRuntime } from "./native/runtime";

it("the quick window leaves news about other chats and an agent's browser to the main window", () => {
  startNativeRuntime(makeTestNablaHost({ quick: true }));
  expect(started.notifications).not.toHaveBeenCalled();
  expect(started.guideRuns).not.toHaveBeenCalled();
  expect(started.previews).not.toHaveBeenCalled();
  expect(started.announcements).toHaveBeenCalledOnce();
});
