import { HTML_RENDER_DEFAULT_FONTS, htmlRenderTheme } from "@nabla-engine/shared/htmlRender";
import { NABLAENGINE_DARK_THEME_COLORS } from "@nabla-engine/shared/themePalettes";
import { expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import "~/index.css";
import { act, fakeTimers, render } from "../../../test/render";

vi.mock(import("~/hooks/useHtmlRenderTheme"), async (original) => ({
  ...(await original()),
  useHtmlRenderTheme: () =>
    htmlRenderTheme(NABLAENGINE_DARK_THEME_COLORS, "dark", HTML_RENDER_DEFAULT_FONTS),
}));

import { HtmlRenderDialog } from "./HtmlRenderDialog";

const dialog = (
  <HtmlRenderDialog
    refresh={async () => null}
    src="https://environment.test/page.html"
    htmlRender={{ attachmentId: "html", title: "Diagram", height: 400 }}
    onClose={() => {}}
  />
);

function frameAndCard() {
  const frame = document.querySelector<HTMLIFrameElement>('[role="dialog"] iframe')!;
  let card = frame.parentElement!;
  while (getComputedStyle(card).overflowY !== "auto") card = card.parentElement!;
  return { frame, card };
}

async function reportHeight(frame: HTMLIFrameElement, height: number) {
  await act(() => {
    window.dispatchEvent(
      new MessageEvent("message", {
        source: frame.contentWindow,
        data: { jsonrpc: "2.0", method: "ui/notifications/size-changed", params: { height } },
      }),
    );
  });
}

it("fits the frame to the page's height and scrolls only the card", async () => {
  await page.viewport(1280, 800);
  await using _screen = await render(dialog);
  const { frame, card } = frameAndCard();
  await reportHeight(frame, 300);
  expect(frame.getBoundingClientRect().height).toBe(300);
  expect(card.scrollHeight).toBe(card.clientHeight);
  await reportHeight(frame, 5000);
  expect(frame.getBoundingClientRect().height).toBe(5000);
  expect(card.clientHeight).toBeLessThan(800);
  expect(card.scrollHeight).toBeGreaterThan(card.clientHeight);
});

it("zooms by reflowing the page to the card's width instead of overflowing it", async () => {
  await page.viewport(1280, 800);
  await using _screen = await render(dialog);
  const { frame, card } = frameAndCard();
  await reportHeight(frame, 300);
  const contentWidth = frame.getBoundingClientRect().width;
  for (let step = 0; step < 4; step += 1) {
    await userEvent.click(page.getByRole("button", { name: "Zoom in" }));
  }
  expect(frame.getBoundingClientRect().width).toBeCloseTo(contentWidth, 0);
  expect(frame.getBoundingClientRect().height).toBe(600);
  expect(card.scrollWidth).toBe(card.clientWidth);
  await userEvent.click(page.getByRole("button", { name: "Reset zoom" }));
  for (let step = 0; step < 2; step += 1) {
    await userEvent.click(page.getByRole("button", { name: "Zoom out" }));
  }
  expect(frame.getBoundingClientRect().width).toBeCloseTo(contentWidth, 0);
  expect(frame.getBoundingClientRect().height).toBe(150);
});

it("keeps the dialog open for a fresh address after a failed load", async () => {
  const refresh = vi.fn(async () => "about:blank");
  using _timers = fakeTimers();
  await using _screen = await render(
    <HtmlRenderDialog
      src="/missing-page"
      refresh={refresh}
      htmlRender={{ attachmentId: "html", title: "Diagram", height: 1200 }}
      onClose={() => {}}
    />,
  );
  const { frame, card } = frameAndCard();
  const originalFetch = window.fetch;
  const fetchPage = vi.fn(async () => new Response(null, { status: 500 }));
  using _fetch = vi
    .spyOn(window, "fetch")
    .mockImplementation((input, init) =>
      input === "/missing-page" ? fetchPage() : originalFetch(input, init),
    );
  await act(async () => {
    frame.dispatchEvent(new Event("load"));
    await vi.advanceTimersByTimeAsync(1000);
  });
  expect(fetchPage).toHaveBeenCalledOnce();
  expect(card.clientHeight).toBeLessThan(200);
  await expect.element(page.getByRole("alert")).toBeVisible();
  await userEvent.click(page.getByRole("button", { name: "Try again" }));
  expect(refresh).toHaveBeenCalledOnce();
  expect(frameAndCard().frame).not.toBe(frame);
});
