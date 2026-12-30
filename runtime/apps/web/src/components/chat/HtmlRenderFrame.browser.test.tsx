import { EnvironmentId } from "@nabla-engine/contracts";
import { describe, expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import "~/index.css";
import { act, fakeTimers, render } from "../../../test/render";

const { mint, refresh } = vi.hoisted(() => ({
  mint: vi.fn<() => import("~/assets/assetUrls").AssetUrlState>(),
  refresh: vi.fn<() => Promise<string | null>>(),
}));

vi.mock(import("~/assets/longLivedAssetUrls"), () => ({
  useLongLivedAssetUrl: () =>
    mint() ?? {
      _tag: "Success",
      url: "about:blank",
      expiresAt: Number.MAX_SAFE_INTEGER,
    },
}));
vi.mock(import("~/assets/assetUrls"), async (importOriginal) => ({
  ...(await importOriginal()),
  useAssetUrlRefresh: () => refresh,
}));

import { HtmlRenderFrame } from "./HtmlRenderFrame";

describe("HtmlRenderFrame", () => {
  const report = (
    <HtmlRenderFrame
      environmentId={EnvironmentId.make("environment")}
      htmlRender={{ attachmentId: "attachment", title: "Report", height: 1200 }}
      threadRef={undefined}
    />
  );

  it.each([400, 404])(
    "replaces a %i response with a compact alert and retries from the keyboard",
    async (status) => {
      const url = URL.createObjectURL(
        new Blob(['{"error":{"code":"invalid_path"}}'], { type: "text/plain" }),
      );
      using _url = { [Symbol.dispose]: () => URL.revokeObjectURL(url) };
      using _mint = mint.mockReturnValue({
        _tag: "Success",
        url,
        expiresAt: Number.MAX_SAFE_INTEGER,
      });
      const fresh = URL.createObjectURL(
        new Blob(
          [
            `<button onclick="resizePage(320)">Quarterly report</button><script>
        function resizePage(height) {
          parent.postMessage({ jsonrpc: "2.0", method: "ui/notifications/size-changed", params: { height } }, "*");
        }
        resizePage(240);
      </script>`,
          ],
          { type: "text/html" },
        ),
      );
      using _fresh = { [Symbol.dispose]: () => URL.revokeObjectURL(fresh) };
      using _refresh = refresh.mockResolvedValue(fresh);
      await page.viewport(1280, 600);
      using _timers = fakeTimers();
      const originalFetch = window.fetch;
      using _fetch = vi
        .spyOn(window, "fetch")
        .mockImplementation((input, init) =>
          input === url
            ? Promise.resolve(new Response(null, { status }))
            : originalFetch(input, init),
        );
      await using screen = await render(report);
      const frame = screen.getByTitle("Report").element();
      await act(async () => {
        frame.dispatchEvent(new Event("load"));
        await vi.advanceTimersByTimeAsync(1000);
      });
      expect(screen.container.querySelectorAll("iframe")).toHaveLength(0);
      expect(screen.container.clientHeight).toBeLessThan(200);
      const alert = screen.getByRole("alert");
      await expect
        .element(alert.getByText("Couldn't open this page", { exact: true }))
        .toBeVisible();
      await expect
        .element(
          alert.getByText(
            status === 404 ? "The page was not found." : "The server couldn't load the page.",
            { exact: true },
          ),
        )
        .toBeVisible();
      (screen.getByRole("button", { name: "Try again" }).element() as HTMLButtonElement).focus();
      await userEvent.keyboard("{Enter}");
      expect(refresh).toHaveBeenCalledOnce();
      await expect.element(screen.getByTitle("Report")).toBeVisible();
      expect(screen.getByTitle("Report").element().getAttribute("src")?.split("#")[0]).toBe(fresh);
      await page
        .frameLocator(screen.getByTitle("Report"))
        .getByRole("button", { name: "Quarterly report" })
        .click();
      await vi.waitFor(() => expect(screen.container.clientHeight).toBe(320));
    },
  );

  it("can retry again after both the initial address and a refresh fail", async () => {
    using _mint = mint.mockReturnValue({ _tag: "Failure" });
    using _refresh = refresh
      .mockRejectedValueOnce(new Error("invalid_path"))
      .mockResolvedValue("about:blank");
    await using screen = await render(report);
    expect(screen.container.textContent).toContain("Couldn't open this page");
    const retry = screen.getByRole("button", { name: "Try again" });
    await userEvent.click(retry);
    await expect.element(screen.getByRole("alert")).toBeVisible();
    expect(screen.container.textContent).not.toContain("invalid_path");
    await userEvent.click(retry);
    expect(screen.getByTitle("Report").element().getAttribute("src")?.split("#")[0]).toBe(
      "about:blank",
    );
    expect(refresh).toHaveBeenCalledTimes(2);
  });

  it("reports leaving full screen when it unmounts while expanded", async () => {
    const onFullscreenChange = vi.fn();
    await using screen = await render(
      <HtmlRenderFrame
        environmentId={EnvironmentId.make("environment")}
        htmlRender={{ attachmentId: "attachment", title: "Report", height: 200 }}
        threadRef={undefined}
        onFullscreenChange={onFullscreenChange}
      />,
    );

    await userEvent.click(screen.getByRole("button", { name: "Open full screen" }));
    await expect.element(screen.getByRole("dialog")).toBeVisible();
    expect(onFullscreenChange).toHaveBeenLastCalledWith(true);

    await screen.unmount();
    expect(onFullscreenChange).toHaveBeenLastCalledWith(false);
  });
});
