import { assert, it } from "@effect/vitest";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import { chromium, type Browser } from "playwright-core";
import { describe, expect, vi } from "vite-plus/test";

import { ServerBrowserContexts } from "../../preview/ServerBrowserContexts.ts";
import * as BrowserWarmUp from "./BrowserWarmUp.ts";

it("knows a message about pages", () => {
  for (const message of [
    "localhost:5173 열어서 로그인해 봐",
    "http://127.0.0.1:8142/list.html 찻잔 가게",
    "naver.com에서 날씨 봐 줘",
    "네이버 들어가서 찻잔 찾아 줘",
    "이 사이트 로그인이 되는지 봐 줘",
    "Check our web page in the browser",
  ]) {
    assert.isTrue(BrowserWarmUp.speaksOfPages(message), message);
  }
  for (const message of [
    "주문 관리 앱에 주문을 넣어 줘",
    "Fix the failing test in main.py",
    "index.html 의 제목을 바꿔 줘",
    "Update package.json and README.md",
  ]) {
    assert.isFalse(BrowserWarmUp.speaksOfPages(message), message);
  }
});

it.live("starts what waits for such a message, and lives with its failure", () =>
  Effect.gen(function* () {
    let started = 0;
    const second = yield* Deferred.make<void>();
    yield* BrowserWarmUp.warmWhenExpected(() => {
      started += 1;
      if (started === 2) Deferred.doneUnsafe(second, Effect.void);
      return Promise.reject(new Error("No browser here"));
    });
    const { expect: hear } = yield* BrowserWarmUp.BrowserWarmUp;
    yield* hear("Fix the test");
    yield* hear("Open localhost:5173");
    yield* Effect.yieldNow;
    yield* hear("Open naver.com");
    yield* Deferred.await(second);
    assert.strictEqual(started, 2);
  }).pipe(Effect.scoped, Effect.provide(BrowserWarmUp.layer)),
);

describe("ServerBrowserContexts.warm", () => {
  const makeBrowser = () => ({
    contexts: () => [],
    on: vi.fn(),
    close: vi.fn(async () => {}),
  });

  it("starts one browser ahead, and closes it when nobody opens a page", async () => {
    vi.useFakeTimers();
    const browser = makeBrowser();
    const launch = vi.spyOn(chromium, "launch").mockResolvedValue(browser as unknown as Browser);
    try {
      const contexts = new ServerBrowserContexts({
        profilesDir: "/test/profiles",
        executable: async () => "/test/chromium",
        env: {},
        idleBrowserMs: 10,
      });
      await contexts.warm();
      await contexts.warm();
      expect(launch).toHaveBeenCalledOnce();
      await vi.advanceTimersByTimeAsync(9);
      expect(browser.close).not.toHaveBeenCalled();
      await vi.advanceTimersByTimeAsync(1);
      expect(browser.close).toHaveBeenCalledOnce();
      await contexts.close();
    } finally {
      launch.mockRestore();
      vi.useRealTimers();
    }
  });
});
