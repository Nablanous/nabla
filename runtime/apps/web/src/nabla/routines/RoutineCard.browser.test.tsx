import "~/index.css";

import { EnvironmentId } from "@nabla-engine/contracts";
import { expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { makeTestNablaHost } from "../../../test/nablaHost";
import { act, render } from "../../../test/render";
import { usePrimaryEnvironmentId } from "../../state/environments";
import { setNablaEmbedded } from "../nablaEmbedded";
import { type NablaAgentIconProps, setNablaHost } from "../native/host";
import { RoutineCard } from "./RoutineCard";

vi.mock("../../state/environments", { spy: true });

const THIS_PC = EnvironmentId.make("this-pc");
const LAPTOP = EnvironmentId.make("laptop");
const TASK = "Read the newest chapter of the thesis and list every claim without a source.";
const OFF = {
  name: "Monday thesis check",
  owner: { kind: "agent", id: "thesis_checker", name: "Thesis Checker", driver: "claudeAgent" },
  when: "Every Monday at 09:00",
  permission: "Supervised",
  task: TASK,
  on: false,
  running: false,
  next: null,
  threadId: null,
  facts: [
    { title: "Agent", text: "Thesis Checker" },
    { title: "Task", text: TASK },
    { title: "Schedule", text: "Every Monday at 09:00 · Asia/Seoul" },
    { title: "Report", text: "When the result changes" },
  ],
};

/**
 * A Nabla with this one Routine until the test is over; `tell` changes it as Nabla would. `on` is
 * the computer it is on: this one, or the laptop, which this Nabla can ask.
 */
function nablaWith(first: object | null, on = THIS_PC) {
  let now = first;
  let trouble: string | null = null;
  const listeners = new Set<() => void>();
  const tell = (next: object | null) =>
    act(() => {
      now = next;
      for (const listener of listeners) listener();
    });
  const turnOn = vi.fn(async (_id: string) => {
    now = { ...first, on: true, next: "2026-12-28T00:00:00Z" };
    for (const listener of listeners) listener();
  });
  const run = vi.fn(async (_id: string) => {});
  const source = {
    current: () => now,
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
  const elsewhere = { current: () => null, subscribe: () => () => {} };
  const routines = {
    follow: (id: string) => (id === "monday" ? source : elsewhere),
    turnOn,
    run,
    trouble: () => trouble,
  };
  const none = { follow: () => elsewhere, turnOn: vi.fn(), run: vi.fn() };
  const computers = [{ environmentId: LAPTOP, name: "Laptop" }];
  const faces: Array<NablaAgentIconProps> = [];
  const host = makeTestNablaHost({
    routines: on === THIS_PC ? routines : none,
    ...(on === LAPTOP && {
      computers: { current: () => computers, subscribe: () => () => {} },
      routinesFor: (id) => (id === LAPTOP ? routines : null),
      views: {
        inbox: () => null,
        tasks: () => null,
        team: null,
        agentIcon: (props) => {
          faces.push(props);
          return null;
        },
      },
    }),
  });
  vi.mocked(usePrimaryEnvironmentId).mockReturnValue(THIS_PC);
  setNablaHost(host);
  setNablaEmbedded(true);
  return {
    host,
    faces,
    here: none,
    tell,
    fail: (line: string | null) => {
      trouble = line;
      return tell(null);
    },
    turnOn,
    run,
    [Symbol.dispose]() {
      setNablaHost(null);
      setNablaEmbedded(false);
    },
  };
}

const card = () => page.getByRole("group", { name: "Monday thesis check" });
const chat = (routineId: string, onOpenThread = vi.fn(), environmentId = THIS_PC) => (
  <RoutineCard routineId={routineId} environmentId={environmentId} onOpenThread={onOpenThread} />
);

it("says what starts when and what it may do, and turns on where the person presses", async () => {
  using nabla = nablaWith(OFF);
  await using _screen = await render(chat("monday"));
  await expect.element(card()).toBeVisible();
  await expect.element(card().getByText("Every Monday at 09:00")).toBeVisible();
  await expect.element(card().getByText("Supervised")).toBeVisible();
  await expect.element(card().getByText(TASK)).toBeVisible();

  // Its name opens every text that turning it on allows.
  await userEvent.click(card().getByRole("button", { name: "Monday thesis check · Details" }));
  const window = page.getByRole("dialog", { name: "Monday thesis check" });
  await expect.element(window.getByText("Thesis Checker")).toBeVisible();
  await expect.element(window.getByText("Every Monday at 09:00 · Asia/Seoul")).toBeVisible();
  await expect.element(window.getByText("When the result changes")).toBeVisible();
  await userEvent.click(window.getByRole("button", { name: "Close" }));

  await userEvent.click(card().getByRole("button", { name: "Turn on: Monday thesis check" }));
  expect(nabla.turnOn.mock.calls).toEqual([["monday"]]);
  await expect.element(card().getByRole("status")).toHaveTextContent("On");
  await expect.element(card().getByText(/^Next run /)).toBeVisible();
  await expect.element(card().getByText("Supervised")).not.toBeInTheDocument();
  await expect.element(card().getByRole("button", { name: /^Turn on/ })).not.toBeInTheDocument();

  await userEvent.click(card().getByRole("button", { name: "Open: Monday thesis check" }));
  expect(nabla.host.openPlace.mock.calls).toEqual([[{ place: "routines", routineId: "monday" }]]);
});

it("starts it once, and leads to the chat it works in", async () => {
  using nabla = nablaWith(OFF);
  const openThread = vi.fn();
  await using _screen = await render(chat("monday", openThread));
  await userEvent.click(card().getByRole("button", { name: "Run now: Monday thesis check" }));
  expect(nabla.run.mock.calls).toEqual([["monday"]]);
  await nabla.tell({ ...OFF, running: true, threadId: "thread-7" });
  await expect.element(card().getByRole("status")).toHaveTextContent("Running");
  await expect.element(card().getByRole("button", { name: /^Run now/ })).not.toBeInTheDocument();
  await userEvent.click(card().getByRole("button", { name: "Open chat" }));
  expect(openThread.mock.calls).toEqual([["thread-7"]]);

  // The answer stays one press away after the run.
  await nabla.tell({ ...OFF, threadId: "thread-7" });
  await expect.element(card().getByRole("button", { name: "Open chat" })).toBeVisible();
  await expect.element(card().getByRole("button", { name: /^Run now/ })).toBeVisible();
});

it("says on the card why it could not be turned on, and lets the person try again", async () => {
  using nabla = nablaWith(OFF);
  nabla.turnOn.mockRejectedValueOnce(
    new Error("Couldn't turn on this routine: Choose an agent first"),
  );
  await using _screen = await render(chat("monday"));
  await userEvent.click(card().getByRole("button", { name: "Turn on: Monday thesis check" }));
  await expect
    .element(card().getByRole("alert"))
    .toHaveTextContent("Couldn't turn on this routine: Choose an agent first");
  await userEvent.click(card().getByRole("button", { name: "Turn on: Monday thesis check" }));
  await expect.element(card().getByRole("status")).toHaveTextContent("On");
  await expect.element(card().getByRole("alert")).not.toBeInTheDocument();
});

it("turns on and starts a Routine of the person's other computer there, and says which", async () => {
  using nabla = nablaWith(OFF, LAPTOP);
  const openThread = vi.fn();
  await using _screen = await render(chat("monday", openThread, LAPTOP));
  await expect.element(card().getByText("Runs on Laptop")).toBeVisible();
  // Nabla opens only this computer's Routines.
  await expect.element(card().getByRole("button", { name: /^Open/ })).not.toBeInTheDocument();
  expect(nabla.faces.length).toBeGreaterThan(0);
  expect(nabla.faces.every(({ away }) => away === true)).toBe(true);

  const off = "Couldn't turn on this routine: That computer is off or not connected";
  nabla.turnOn.mockRejectedValueOnce(new Error(off));
  await userEvent.click(card().getByRole("button", { name: "Turn on: Monday thesis check" }));
  await expect.element(card().getByRole("alert")).toHaveTextContent(off);
  await expect.element(card().getByText("Runs on Laptop")).toBeVisible();
  await userEvent.click(card().getByRole("button", { name: "Turn on: Monday thesis check" }));
  await expect.element(card().getByRole("status")).toHaveTextContent("On");
  expect(nabla.turnOn.mock.calls).toEqual([["monday"], ["monday"]]);

  await userEvent.click(card().getByRole("button", { name: "Run now: Monday thesis check" }));
  expect(nabla.run.mock.calls).toEqual([["monday"]]);
  await nabla.tell({ ...OFF, on: true, threadId: "thread-7" });
  await userEvent.click(card().getByRole("button", { name: "Open chat" }));
  expect(openThread.mock.calls).toEqual([["thread-7"]]);
  expect(nabla.here.turnOn).not.toHaveBeenCalled();
  expect(nabla.here.run).not.toHaveBeenCalled();
  expect(nabla.host.openPlace).not.toHaveBeenCalled();
});

it("says in one line why it can't read a Routine of the other computer, until it can", async () => {
  using nabla = nablaWith(null, LAPTOP);
  await using screen = await render(chat("monday", vi.fn(), LAPTOP));
  expect(screen.container.textContent).toBe("Saved a routine");
  await nabla.fail("That computer is off or not connected");
  expect(screen.container.textContent).toBe(
    "Saved a routine · That computer is off or not connected",
  );
  await nabla.fail(null);
  await nabla.tell(OFF);
  await expect.element(card().getByText("Runs on Laptop")).toBeVisible();
});

it("is one quiet line for a deleted Routine and for one on another computer", async () => {
  using _nabla = nablaWith(OFF);
  await using screen = await render(
    <>
      {chat("gone")}
      {chat("monday", vi.fn(), EnvironmentId.make("studio-pc"))}
    </>,
  );
  expect(screen.container.textContent).toBe("Saved a routineSaved a routine");
});
