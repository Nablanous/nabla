import { EnvironmentId, ThreadId } from "@nabla-engine/contracts";
import { expect, it, vi } from "vite-plus/test";

import { makeTestNablaHost } from "../../test/nablaHost";
import { render } from "../../test/render";
import { readThreadShell } from "../state/entities";
import { usePrimaryEnvironmentId } from "../state/environments";
import { NablaThreadRequests } from "./NablaThreadRequests";
import { type NablaThreadRequestsProps, setNablaHost } from "./native/host";

vi.mock("../state/entities", { spy: true });
vi.mock("../state/environments", { spy: true });

const THIS_PC = EnvironmentId.make("this-pc");
const PARENTS: Record<string, string> = {
  child: "conversation",
  grandchild: "child",
  loop: "loop",
};
const ASKED = ["conversation", "child", "grandchild", "elsewhere", "loop"];

/** Inside a Nabla that lists which of `ASKED` belong to the conversation it is given. */
function insideNabla() {
  vi.mocked(usePrimaryEnvironmentId).mockReturnValue(THIS_PC);
  vi.mocked(readThreadShell).mockImplementation(({ threadId }) =>
    threadId in PARENTS
      ? ({ lineage: { parentThreadId: PARENTS[threadId]! } } as ReturnType<typeof readThreadShell>)
      : null,
  );
  const threadRequests = ({ within, live }: NablaThreadRequestsProps) => (
    <p data-live={live}>{ASKED.filter(within).join(" ")}</p>
  );
  setNablaHost(
    makeTestNablaHost({
      views: { inbox: () => null, tasks: () => null, team: null, threadRequests },
    }),
  );
  return { [Symbol.dispose]: () => setNablaHost(null) };
}

const on = (environmentId: EnvironmentId) => ({
  environmentId,
  threadId: ThreadId.make("conversation"),
});

it("gives Nabla the conversation and every thread its agents opened", async () => {
  using _host = insideNabla();
  await using screen = await render(<NablaThreadRequests threadRef={on(THIS_PC)} live />);
  await expect.element(screen.getByText("conversation child grandchild")).toBeVisible();
  expect(screen.container.querySelector("[data-live='true']")).not.toBeNull();
});

it("draws nothing for another computer's conversation, an unsent draft or a page outside Nabla", async () => {
  {
    using _host = insideNabla();
    await using screen = await render(
      <>
        <NablaThreadRequests threadRef={on(EnvironmentId.make("studio-pc"))} live />
        <NablaThreadRequests threadRef={null} live={false} />
      </>,
    );
    expect(screen.container.textContent).toBe("");
  }
  await using screen = await render(<NablaThreadRequests threadRef={on(THIS_PC)} live />);
  expect(screen.container.textContent).toBe("");
});
