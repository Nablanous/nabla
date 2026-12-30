import "~/index.css";

import { EnvironmentId } from "@nabla-engine/contracts";
import { expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";
import { makeTestNablaHost } from "../../../test/nablaHost";
import { render } from "../../../test/render";
import { usePrimaryEnvironmentId } from "../../state/environments";
import { setNablaHost } from "../native/host";
import { ReportCard } from "./ReportCard";
import type { ReportReview } from "./reportCard.logic";

vi.mock("../../state/environments", { spy: true });

const local = EnvironmentId.make("this-pc");
const report = (environmentId = local) => (
  <ReportCard id="report" threadId="chat" environmentId={environmentId} />
);

function setup(writable: boolean) {
  const hostile = "<script>alert(1)</script>\u202e[link](https://example.invalid) <img src=x>";
  const view: ReportReview = {
    status: "waiting",
    writable,
    title: hostile,
    happened: "글".repeat(600),
    expected: "Saved",
    system: "Nabla 0.7.9, Windows",
    steps: [hostile],
    workaround: "Save it without a limit.",
    account: null,
    withAccount: false,
    available: false,
    excerpt: null,
    outgoing: JSON.stringify({ title: hostile }, null, 2),
  };
  const act = vi.fn(async () => {});
  const follow = vi.fn(() => ({
    current: () => view,
    subscribe: () => () => {},
    act,
    retry: vi.fn(),
  }));
  setNablaHost(makeTestNablaHost({ reports: { follow } }));
  vi.mocked(usePrimaryEnvironmentId).mockReturnValue(local);
  return { view, act, follow, [Symbol.dispose]: () => setNablaHost(null) };
}

it("renders literal text, keeps direction changes inside their fields and sends only on request", async () => {
  using host = setup(true);
  await using screen = await render(<div style={{ width: 320 }}>{report()}</div>);
  const group = screen.getByRole("group", { name: "Problem report" });
  await userEvent.click(group.getByRole("button", { name: "Details" }));
  const element = group.element();
  expect(element.querySelector("pre")?.textContent).toBe(host.view.outgoing);
  expect(element.querySelector("bdi")?.textContent).toBe(host.view.title);
  await expect.element(group.getByText(host.view.workaround, { exact: true })).toBeVisible();
  expect(element.querySelector("script, a, img, [role=switch]")).toBeNull();
  expect(element.scrollWidth).toBeLessThanOrEqual(element.clientWidth);
  expect(host.act).not.toHaveBeenCalled();
  await userEvent.click(group.getByRole("button", { name: "Send", exact: true }));
  expect(host.act).toHaveBeenCalledExactlyOnceWith(host.view, "send");
});

it("never reads a local report for a remote thread, and allows only details in read-only sessions", async () => {
  using host = setup(false);
  await using screen = await render(report(EnvironmentId.make("elsewhere")));
  await expect.element(page.getByText(/Send from/)).toBeVisible();
  expect(host.follow).not.toHaveBeenCalled();
  await screen.rerender(report());
  await expect.element(page.getByRole("button", { name: "Details" })).toBeVisible();
  await expect
    .element(page.getByRole("button", { name: "Send", exact: true }))
    .not.toBeInTheDocument();
  expect(host.act).not.toHaveBeenCalled();
});
