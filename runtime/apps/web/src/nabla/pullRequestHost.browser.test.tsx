import "~/index.css";
import { PullRequestUnavailableError, SourceControlProviderKind } from "@nabla-engine/contracts";
import { expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { makeTestNablaHost } from "../../test/nablaHost";
import { render } from "../../test/render";
import { PullRequestsUnavailableState } from "../components/pullRequest/PullRequestsUnavailableState";
import { setNablaEmbedded } from "./nablaEmbedded";
import { setNablaHost } from "./native/host";

it("a host nobody is signed in to is named, with the way to its settings", async () => {
  using stack = new DisposableStack();
  const host = makeTestNablaHost();
  setNablaHost(host);
  setNablaEmbedded(true);
  stack.defer(() => {
    setNablaEmbedded(false);
    setNablaHost(null);
  });
  const onRetry = vi.fn();
  const view = (reason: "cli-unauthenticated" | "provider-unsupported") => (
    <PullRequestsUnavailableState
      error="Check the account in Settings → Source Control."
      failure={
        new PullRequestUnavailableError({
          reason,
          provider: SourceControlProviderKind.make("github"),
        })
      }
      onRetry={onRetry}
    />
  );
  await using screen = await render(view("cli-unauthenticated"));
  await expect.element(page.getByText("Connect GitHub to see pull requests")).toBeVisible();
  await userEvent.click(page.getByRole("button", { name: "Open settings" }));
  expect(host.openPlace.mock.calls).toEqual([[{ place: "settings", section: "projects-git" }]]);
  await userEvent.click(page.getByRole("button", { name: "Retry" }));
  expect(onRetry).toHaveBeenCalledOnce();
  await userEvent.click(page.getByText("Details"));
  await expect
    .element(page.getByText("Check the account in Settings › Projects & Git."))
    .toBeVisible();

  // Any other failure keeps its own words and offers no place to go.
  await screen.rerender(view("provider-unsupported"));
  await expect.element(page.getByText("Could not load pull requests")).toBeVisible();
  await expect.element(page.getByRole("button", { name: "Open settings" })).not.toBeInTheDocument();
});
