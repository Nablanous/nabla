import { describe, expect, it } from "vite-plus/test";
import { page } from "vite-plus/test/browser";

import { render } from "../../../test/render";
import { ToastProvider, toastManager } from "./toast";

describe("toastManager", () => {
  it("shows a toast added before any provider mounted", async () => {
    toastManager.add({ type: "info", title: "Raised before the first render" });

    await using _screen = await render(<ToastProvider>{null}</ToastProvider>);

    await expect.element(page.getByText("Raised before the first render")).toBeVisible();
  });

  it("shows a failure as one line and its action until someone asks for more", async () => {
    await using _screen = await render(<ToastProvider>{null}</ToastProvider>);

    toastManager.add({
      type: "error",
      title: "Could not push",
      description: "Codex CLI exited with code 1",
      actionProps: { children: "Try again" },
      timeout: 0,
    });

    await expect.element(page.getByText("Could not push")).toBeVisible();
    expect(page.getByRole("dialog").element().textContent).toBe(
      "Could not pushShow detailsTry again",
    );
    await page.getByRole("button", { name: "Show details" }).click();
    await expect.element(page.getByText("Codex CLI stopped.")).toBeVisible();
    expect(document.body.textContent).not.toContain("exited with code 1");
    await page.getByRole("button", { name: "Original message" }).click();
    await expect.element(page.getByText("Codex CLI exited with code 1")).toBeVisible();
  });
});
