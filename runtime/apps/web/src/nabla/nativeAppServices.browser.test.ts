import { expect, it, vi } from "vite-plus/test";

vi.hoisted(() => vi.stubEnv("VITE_NABLA_NATIVE", "true"));

// Only the three services that watch threads are replaced; the real app boot (startAppServices) runs.
const started = vi.hoisted(() => ({
  notifications: vi.fn(() => () => {}),
  announcements: vi.fn(() => () => {}),
  guideRuns: vi.fn(() => () => {}),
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

import { makeTestNablaHost } from "../../test/nablaHost";
import { setNotificationBadge } from "../threadNotifications";
import { markChatStood } from "./idlePrefetch";
import { startNativeRuntime } from "./native/runtime";

it("inside Nabla's page the runtime watches threads once, however often Nabla starts it", async () => {
  const first = startNativeRuntime(makeTestNablaHost());
  expect(startNativeRuntime(makeTestNablaHost())).toBe(first);
  expect(started.notifications).toHaveBeenCalledOnce();
  expect(started.announcements).toHaveBeenCalledOnce();
  // What follows a pull request's guide loads once the Chat stands.
  expect(started.guideRuns).not.toHaveBeenCalled();
  markChatStood(() => {});
  markChatStood(() => {});
  await vi.waitFor(() => expect(started.guideRuns).toHaveBeenCalledOnce());
});

it("a connected computer Chat has not saved yet needs pairing", async () => {
  const chat = startNativeRuntime(makeTestNablaHost());
  await expect(chat.pairingNeed("env-new", "http://127.0.0.1:45678")).resolves.toBe("add");
});

it("inside Nabla's page an unread count leaves Nabla's favicon alone", () => {
  const icon = document.createElement("link");
  icon.rel = "icon";
  icon.href = "/favicon.svg";
  document.head.append(icon);
  using _icon = { [Symbol.dispose]: () => icon.remove() };
  const icons = () =>
    [...document.head.querySelectorAll('link[rel="icon"]')].map((link) => [
      link,
      link.getAttribute("href"),
    ]);
  const before = icons();
  setNotificationBadge(3);
  expect(icons()).toEqual(before);
});
