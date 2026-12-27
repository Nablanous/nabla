import "~/index.css";

import { expect, it, vi } from "vite-plus/test";
import { userEvent } from "vite-plus/test/browser";

import { render } from "../../../test/render";
import { setNablaEmbedded } from "../nablaEmbedded";
import { NablaApprovalActions, NablaErrorState } from ".";

it("an in-chat card shows a failure with its raw text and asks for a decision", async () => {
  using stack = new DisposableStack();
  stack.defer(() => setNablaEmbedded(false));
  setNablaEmbedded(true);
  const retry = vi.fn();
  const approve = vi.fn();
  const reject = vi.fn();
  await using screen = await render(
    <>
      <NablaErrorState title="Could not create the issue" detail="HTTP 503" onRetry={retry} />
      <NablaApprovalActions approve={{ onClick: approve }} reject={{ onClick: reject }} />
      <NablaApprovalActions
        approve={{ label: "Allow", onClick: approve, busy: true }}
        reject={{ label: "Deny", onClick: reject }}
      />
    </>,
  );

  const error = screen.getByRole("alert");
  await expect.element(error.getByText(/^The service had a problem/)).not.toBeVisible();
  await userEvent.click(error.getByText("Details"));
  await userEvent.click(error.getByRole("button", { name: "Original message" }));
  await expect.element(error.getByText("HTTP 503")).toBeVisible();
  await userEvent.click(error.getByRole("button", { name: "Retry" }));
  expect(retry).toHaveBeenCalledOnce();
  const title = getComputedStyle(error.getByText("Could not create the issue").element());
  expect(title.color).toBe(getComputedStyle(error.getByRole("img").element()).color);
  expect(getComputedStyle(error.element()).borderTopWidth).toBe("0px");

  await userEvent.click(screen.getByRole("button", { name: "Reject" }));
  expect(reject).toHaveBeenCalledOnce();
  await expect.element(screen.getByRole("button", { name: "Allowing…" })).toBeDisabled();
  await expect.element(screen.getByRole("button", { name: "Deny" })).toBeDisabled();
  expect(approve).not.toHaveBeenCalled();
});
