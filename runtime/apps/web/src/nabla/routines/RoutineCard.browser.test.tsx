import "~/index.css";

import { EnvironmentId } from "@nabla-engine/contracts";
import { expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { makeTestNablaHost } from "../../../test/nablaHost";
import { act, fakeTimers, render } from "../../../test/render";
import { usePrimaryEnvironmentId } from "../../state/environments";
import { setNablaEmbedded } from "../nablaEmbedded";
import { type NablaAgentIconProps, type NablaRoutines, setNablaHost } from "../native/host";
import { RoutineCard } from "./RoutineCard";
import { RoutineCards } from "./RoutineCards";
import type { RoutineCardRow } from "./routineCard.logic";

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
function nablaWith(
  first: object | null,
  on = THIS_PC,
  setup?: NablaRoutines["setup"],
  others?: NablaRoutines["follow"],
) {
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
    ...(setup && { setup }),
    follow: (id: string) => (id === "monday" ? source : (others?.(id) ?? elsewhere)),
    turnOn,
    run,
    trouble: () => trouble,
  };
  const none = {
    ...(setup && { setup: vi.fn() }),
    follow: () => elsewhere,
    turnOn: vi.fn(),
    run: vi.fn(),
  };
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

const request = { id: "sur_" + "a".repeat(32), threadId: "chat" };
const setupCard = (environmentId = THIS_PC) => (
  <RoutineCard
    routineId="monday"
    request={request}
    environmentId={environmentId}
    onOpenThread={vi.fn()}
  />
);

function pending(create = true) {
  return {
    state: "pending",
    create,
    turnsOn: create,
    problem: null,
    routine: OFF,
    fields: [
      { key: "task", before: create ? null : TASK, after: TASK, raised: false },
      { key: "schedule", before: create ? null : OFF.when, after: OFF.when, raised: false },
      { key: "permission", before: create ? null : "Supervised", after: "Auto", raised: true },
      { key: "time_limit", before: create ? null : "1 hour", after: "2 hours", raised: true },
      { key: "web", before: create ? null : "Not allowed", after: "Not allowed", raised: false },
      { key: "report", before: create ? null : "Never", after: "Never", raised: false },
    ],
  };
}

function setupSource(first: unknown) {
  let display = first;
  let trouble: string | null = null;
  const listeners = new Set<() => void>();
  const tell = (next: unknown) => {
    display = next;
    for (const listener of listeners) listener();
  };
  const fail = (line: string | null) => {
    trouble = line;
    tell({ state: "failed" });
  };
  const decide = vi.fn(async (_seen: unknown, choice: "approve" | "decline") => {
    tell({ state: choice === "approve" ? "applied" : "declined" });
  });
  const source = {
    current: () => display,
    trouble: () => trouble,
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    retry: vi.fn(),
    decide,
  };
  return { setup: vi.fn(() => source), tell, fail, decide };
}

it("shows the Decision recipient and field before turning on a saved Routine", async () => {
  using _nabla = nablaWith({ ...OFF, condition: "Bug report", sends: "body.title → OpenAI" });
  await using _screen = await render(chat("monday"));
  await expect.element(card().getByText("Bug report", { exact: true })).toBeVisible();
  await expect.element(card().getByText("body.title → OpenAI", { exact: true })).toBeVisible();
});

it("shows the Decision before the person approves the request", async () => {
  const first = pending();
  first.fields.push(
    { key: "condition", before: null, after: "Priority", raised: true },
    { key: "sends", before: null, after: "Fixed text → OpenAI", raised: false },
    { key: "fixed_text", before: null, after: "Service down", raised: false },
    { key: "equals", before: null, after: "High", raised: false },
  );
  const { setup } = setupSource(first);
  using _nabla = nablaWith(OFF, THIS_PC, setup);
  await using _screen = await render(setupCard());
  await expect.element(card().getByText("Priority", { exact: true })).toBeVisible();
  await expect.element(card().getByText("Fixed text → OpenAI", { exact: true })).toBeVisible();
  expect(card().getByText(/Service down|High/).elements()).toHaveLength(0);
  await userEvent.click(card().getByRole("button", { name: "Monday thesis check · Details" }));
  const details = page.getByRole("dialog");
  await expect.element(details.getByText("Service down")).toBeVisible();
  await expect.element(details.getByText("High", { exact: true })).toBeVisible();
});

const permissions = [
  { value: "ask", label: "Supervised" },
  { value: "edits", label: "Auto-accept edits" },
  { value: "auto", label: "Auto" },
];
const times = [
  { value: 900, label: "15 minutes" },
  { value: 1800, label: "30 minutes" },
  { value: 3600, label: "1 hour" },
  { value: 7200, label: "2 hours" },
];
const option = (name: string) => page.getByRole("menuitemradio", { name, exact: true });

it("holds both decisions until the single preview arrives and hands back only the new object", async () => {
  const first = {
    ...pending(false),
    revision: 1,
    choices: {
      permission: { value: "auto", options: permissions },
      time_limit: { value: 7200, options: times },
    },
  };
  const { setup, tell, decide } = setupSource(first);
  const next = {
    ...first,
    fields: first.fields.map((f) =>
      f.key === "permission" ? { ...f, after: "Auto-accept edits", raised: false } : f,
    ),
    choices: { ...first.choices, permission: { value: "edits", options: permissions } },
  };
  let finish!: () => void;
  const gate = new Promise<void>((resolve) => {
    finish = resolve;
  });
  const choose = vi.fn(async () => {
    await gate;
    tell(next);
  });
  const source = { ...setup(), choose };
  using _nabla = nablaWith(OFF, THIS_PC, () => source);
  await using screen = await render(setupCard());
  const approve = card().getByRole("button", { name: /^Approve:/ });
  await userEvent.click(card().getByRole("button", { name: "Permission: Auto" }));
  await userEvent.click(option("Auto-accept edits"));
  expect(choose).toHaveBeenCalledWith({ permission: "edits" });
  expect(approve.element()).toBeDisabled();
  expect(
    card()
      .getByRole("button", { name: /^Decline:/ })
      .element(),
  ).toBeDisabled();
  expect(decide).not.toHaveBeenCalled();
  await act(finish);
  expect(screen.container.textContent).not.toContain("Settings changed");
  expect(screen.container.querySelectorAll("strong")).toHaveLength(1);
  expect(approve.element()).toBeEnabled();
  await userEvent.click(approve);
  expect(decide.mock.calls[0]?.[0]).toBe(next);
});

it("keeps choices as text if the host has no choose method", async () => {
  const { setup } = setupSource({
    ...pending(),
    choices: { permission: { value: "auto", options: permissions } },
  });
  using _nabla = nablaWith(OFF, THIS_PC, setup);
  await using screen = await render(setupCard());
  expect(screen.container.querySelector('[aria-haspopup="menu"]')).toBeNull();
  await expect.element(card().getByText("Auto", { exact: true })).toBeVisible();
});

it("reviews the full task and approves the displayed request by keyboard, then follows the live Routine", async () => {
  const first = pending();
  const { setup, decide } = setupSource(first);
  using _nabla = nablaWith({ ...OFF, on: true, next: "2026-12-28T00:00:00Z" }, THIS_PC, setup);
  await using screen = await render(setupCard());
  await expect.element(card().getByText("2 hours")).toBeVisible();
  expect(setup).toHaveBeenCalledWith(request.id, "monday", "chat");
  expect(screen.container.querySelectorAll("[data-nabla-decides]")).toHaveLength(1);
  await expect.element(card().getByText("Web access")).toBeVisible();
  await expect.element(card().getByText("Not allowed")).toBeVisible();
  await expect.element(card().getByText("Report", { exact: true })).not.toBeInTheDocument();
  await userEvent.tab();
  await userEvent.keyboard("{Enter}");
  const details = page.getByRole("dialog");
  await expect.element(details.getByText(TASK)).toBeVisible();
  await expect.element(details.getByText("Not allowed")).toBeVisible();
  await expect.element(details.getByText("Never")).toBeVisible();
  await userEvent.keyboard("{Escape}");
  await expect.element(details).not.toBeInTheDocument();
  await userEvent.tab();
  await userEvent.tab();
  const approve = card().getByRole("button", { name: /^Approve and turn on:/ });
  await expect.element(approve).toHaveFocus();
  expect(decide).not.toHaveBeenCalled();
  await userEvent.keyboard("{Enter}");
  expect(decide).toHaveBeenCalledTimes(1);
  expect(decide.mock.calls[0]?.[0]).toBe(first);
  expect(decide.mock.calls[0]?.[1]).toBe("approve");
  await expect.element(card().getByRole("status")).toHaveTextContent("On");
  await expect.element(card().getByText(/^Next run /)).toBeVisible();
  expect(screen.container.querySelector("[data-nabla-decides]")).toBeNull();
});

it("pauses only approval for two seconds after each revision and keeps the notice until a press", async () => {
  const first = { ...pending(), revision: 0 };
  const { setup, tell, decide } = setupSource(first);
  using _nabla = nablaWith(OFF, THIS_PC, setup);
  await using screen = await render(setupCard());
  using _timers = fakeTimers();
  const approve = card()
    .getByRole("button", { name: /^Approve/ })
    .element();
  const decline = card()
    .getByRole("button", { name: /^Decline/ })
    .element();
  await act(() => tell({ ...first }));
  expect(approve).toBeEnabled();
  expect(screen.container.querySelector('[role="alert"]')).toBeNull();
  await act(() => tell({ ...first, revision: 1 }));
  expect(approve).toBeDisabled();
  expect(decline).toBeEnabled();
  await act(() => vi.advanceTimersByTime(1500));
  const latest = { ...first, revision: 2 };
  await act(() => tell(latest));
  await act(() => vi.advanceTimersByTime(1999));
  expect(approve).toBeDisabled();
  await act(() => vi.advanceTimersByTime(1));
  expect(approve).toBeEnabled();
  expect(screen.container.textContent).toContain("Settings changed. Review again");
  expect(decide).not.toHaveBeenCalled();
  await act(() => (approve as HTMLButtonElement).click());
  expect(decide.mock.calls).toEqual([[latest, "approve"]]);
});

it("still says that the settings changed when a failed read came in between", async () => {
  const first = { ...pending(), revision: 0 };
  const { setup, tell } = setupSource(first);
  using _nabla = nablaWith(OFF, THIS_PC, setup);
  await using screen = await render(setupCard());
  using _timers = fakeTimers();
  const approve = () =>
    card()
      .getByRole("button", { name: /^Approve/ })
      .element();
  const comeBack = async (next: unknown) => {
    await act(() => tell({ state: "failed" }));
    expect(screen.container.textContent).toContain("Retry");
    await act(() => tell(next));
  };
  await comeBack({ ...first });
  expect(approve()).toBeEnabled();
  expect(screen.container.textContent).not.toContain("Settings changed");
  await comeBack({ ...first, revision: 1 });
  expect(screen.container.textContent).toContain("Settings changed. Review again");
  expect(approve()).toBeDisabled();
  await act(() => vi.advanceTimersByTime(2000));
  expect(approve()).toBeEnabled();
});

it("shows unchanged access and timing once when turning on, including the workspace for edits", async () => {
  const first = pending(false);
  const same = (key: string, value: string) => ({
    key,
    before: value,
    after: value,
    raised: false,
  });
  const review = {
    ...first,
    turnsOn: true,
    fields: [
      ...first.fields.filter(({ key }) => !["time_limit", "permission"].includes(key)),
      same("time_limit", "1 hour"),
      same("permission", "Auto-accept edits"),
      same("project", "Reports"),
      same("webhook", "All requests"),
      same("worktree", "Project folder"),
    ],
  };
  const { setup, tell } = setupSource(review);
  using _nabla = nablaWith(OFF, THIS_PC, setup);
  await using screen = await render(setupCard());
  const rows = () => [...screen.container.querySelectorAll("dd")].map((row) => row.textContent);
  expect(rows()).toEqual([
    OFF.when,
    "Not allowed",
    "1 hour",
    "Auto-accept edits",
    "Reports",
    "All requests",
    "Project folder",
  ]);
  await act(() => tell({ ...review, turnsOn: false }));
  expect(rows()).toEqual([]);
  const create = pending();
  await act(() =>
    tell({
      ...create,
      fields: [
        ...create.fields,
        { key: "worktree", before: null, after: "New worktree", raised: false },
      ],
    }),
  );
  expect(rows()).toContain("New worktree");
});

it("blocks approval for hidden lines in the summary, details or either side of any field", async () => {
  const first = pending(false);
  const privateLine = "Password:";
  const task = ["Read the chapter.", privateLine, "omitted line", "Report."].join("\n");
  const { setup, tell, decide } = setupSource({
    ...first,
    routine: { ...OFF, task },
    fields: first.fields.map((f) => (f.key === "task" ? { ...f, after: task } : f)),
  });
  using _nabla = nablaWith(OFF, THIS_PC, setup);
  await using screen = await render(setupCard());
  const approve = card().getByRole("button", { name: /^Approve/ });
  expect(approve.element()).toBeDisabled();
  expect(screen.container.textContent).not.toContain(privateLine);
  expect(screen.container.textContent).not.toContain("omitted line");
  expect(card().getByRole("alert").element().textContent).toMatch(/hidden/i);
  await userEvent.tab();
  await userEvent.keyboard("{Enter}");
  const details = page.getByRole("dialog");
  await expect.element(details).toBeVisible();
  expect(details.element().textContent).toContain("Content hidden");
  expect(details.element().textContent).not.toContain("omitted line");
  await userEvent.keyboard("{Escape}");
  await expect.element(details).not.toBeInTheDocument();
  for (const [before, after] of [
    [privateLine, "new"],
    ["old", privateLine],
    [privateLine, privateLine],
  ]) {
    await act(() =>
      tell({
        ...first,
        fields: [...first.fields, { key: "description", before, after, raised: false }],
      }),
    );
    expect(approve.element()).toBeDisabled();
    expect(screen.container.textContent).not.toContain(privateLine);
  }
  await act(() => tell({ ...first, routine: { ...OFF, name: privateLine } }));
  expect(screen.container.innerHTML).not.toContain(privateLine);
  expect(screen.container.querySelector("[data-nabla-decides]")).toBeDisabled();
  await userEvent.click(page.getByRole("button", { name: /^Decline:/ }));
  expect(decide).toHaveBeenCalledOnce();
  expect(decide.mock.calls[0]?.[1]).toBe("decline");
});

it("starts long previews near the first difference but keeps both full tasks in details", async () => {
  const first = pending(false);
  const prefix = "모든 변경 사항을 확인하고 결과를 정리해 주세요. ".repeat(80);
  const before = prefix + "🔴 보류";
  const after = prefix + "🟢 승인";
  const { setup } = setupSource({
    ...first,
    routine: { ...OFF, task: after },
    fields: first.fields.map((f) => (f.key === "task" ? { ...f, before, after } : f)),
  });
  using _nabla = nablaWith(OFF, THIS_PC, setup);
  await using screen = await render(setupCard());
  const row = screen.container.querySelector("dd");
  expect(row?.textContent?.startsWith("…")).toBe(true);
  expect(row?.textContent).toMatch(/^….{0,12}🔴 보류→….{0,12}🟢 승인$/u);
  await userEvent.tab();
  await userEvent.keyboard("{Enter}");
  const details = page.getByRole("dialog");
  await expect.element(details).toBeVisible();
  expect(details.element().textContent).toContain(before);
  expect(details.element().textContent).toContain(after);
});

it("keeps the distinguishing end of project paths visible on narrow cards", async () => {
  const first = pending(false);
  const path = "Project · /work/" + "업무 자동화/".repeat(10);
  const { setup } = setupSource({
    ...first,
    fields: [
      ...first.fields,
      { key: "project", before: path + "test", after: path + "live", raised: true },
    ],
  });
  using _nabla = nablaWith(OFF, THIS_PC, setup);
  await using screen = await render(<div style={{ width: 320 }}>{setupCard()}</div>);
  const paths = [...screen.container.querySelectorAll("dd > span")].filter((part) =>
    part.textContent?.startsWith(path),
  );
  expect(paths).toHaveLength(2);
  for (const part of paths) {
    expect(part.scrollHeight).toBeLessThanOrEqual(part.clientHeight + 1);
    expect(part.scrollWidth).toBeLessThanOrEqual(part.clientWidth + 1);
  }
});

it("highlights increases, omits unchanged rows and waits for a second press after a conflict", async () => {
  const first = pending(false);
  const { setup, decide, tell } = setupSource(first);
  const fresh = {
    ...first,
    routine: { ...OFF, task: "Check the new chapter" },
    fields: [
      ...first.fields.slice(1),
      { key: "task", before: TASK, after: "Check the new chapter", raised: false },
    ],
  };
  decide.mockImplementationOnce(async () => {
    tell(fresh);
    throw new Error("The settings changed");
  });
  using _nabla = nablaWith(OFF, THIS_PC, setup);
  await using screen = await render(setupCard());
  await expect.element(card().getByText("Supervised")).toBeVisible();
  expect(screen.container.querySelector("dd strong")?.textContent).toBe("Auto");
  expect(screen.container.querySelectorAll("dt")).toHaveLength(2);
  const approve = card().getByRole("button", { name: /^Approve:/ });
  await userEvent.click(approve);
  await expect.element(card().getByRole("alert")).toHaveTextContent("The settings changed");
  await expect.element(card().getByText("Task", { exact: true })).toBeVisible();
  expect(screen.container.textContent).toContain("Check the new chapter");
  expect(decide).toHaveBeenCalledTimes(1);
  await userEvent.click(approve);
  expect(decide.mock.calls[1]?.[0]).toBe(fresh);
});

it("shows both sides of a newly added field in the row and the full review", async () => {
  const update = pending(false);
  const { setup } = setupSource({
    ...update,
    fields: [
      ...update.fields,
      { key: "webhook", before: null, after: "All requests", raised: true },
    ],
  });
  using _nabla = nablaWith(OFF, THIS_PC, setup);
  await using screen = await render(setupCard());
  const row = [...screen.container.querySelectorAll("dl > div")].find(
    (element) => element.querySelector("dt")?.textContent === "Webhook",
  );
  expect(row?.textContent).toContain("None");
  expect(row?.querySelector("strong")?.textContent).toBe("All requests");
  await userEvent.tab();
  await userEvent.keyboard("{Enter}");
  const details = page.getByRole("dialog");
  await expect.element(details.getByText(/Before · None/)).toBeVisible();
  await expect.element(details.getByText(/After · All requests/)).toBeVisible();
});

it("lists each server warning below the settings without blocking approval", async () => {
  const warnings = ["Project paused", "Daily limit reached"];
  const first = { ...pending(), warnings };
  const { setup, decide } = setupSource(first);
  using _nabla = nablaWith(OFF, THIS_PC, setup);
  await using screen = await render(setupCard());
  const lines = screen.container.querySelectorAll("dl + ul li");
  expect([...lines].map((line) => line.textContent)).toEqual(warnings);
  await userEvent.click(card().getByRole("button", { name: /^Approve/ }));
  expect(decide.mock.calls).toEqual([[first, "approve"]]);
});

it("keeps decline available when approval is blocked, and closes quietly", async () => {
  const first = { ...pending(), problem: "Choose an agent first" };
  const { setup, decide, tell } = setupSource(first);
  using nabla = nablaWith(OFF, THIS_PC, setup);
  await using screen = await render(setupCard());
  await expect.element(card().getByRole("button", { name: /^Approve/ })).toBeDisabled();
  await expect.element(card().getByRole("alert")).toHaveTextContent(first.problem);
  await userEvent.click(card().getByRole("button", { name: /^Decline:/ }));
  expect(decide.mock.calls).toEqual([[first, "decline"]]);
  expect(screen.container.textContent).toBe("Declined");
  for (const [state, line] of [
    ["expired", "Request expired"],
    ["replaced", "Replaced by a newer request"],
  ]) {
    await act(() => tell({ state }));
    expect(screen.container.textContent).toBe(line);
    expect(screen.container.querySelector("button")).toBeNull();
  }
  expect(nabla.turnOn).not.toHaveBeenCalled();
  expect(nabla.run).not.toHaveBeenCalled();
});

it("reviews, picks and approves another computer's setup request there, with Runs on and away faces", async () => {
  const first = {
    ...pending(),
    choices: { permission: { value: "auto", options: permissions } },
  };
  const next = {
    ...first,
    fields: first.fields.map((f) =>
      f.key === "permission" ? { ...f, after: "Auto-accept edits", raised: false } : f,
    ),
    choices: { permission: { value: "edits", options: permissions } },
  };
  const { setup, tell, decide } = setupSource(first);
  const choose = vi.fn(async () => tell(next));
  const source = { ...setup(), choose };
  const awaySetup = vi.fn(() => source);
  using nabla = nablaWith({ ...OFF, on: true, next: "2026-12-28T00:00:00Z" }, LAPTOP, awaySetup);
  await using _screen = await render(setupCard(LAPTOP));
  expect(awaySetup).toHaveBeenCalledWith(request.id, "monday", "chat");
  expect(nabla.here.setup).not.toHaveBeenCalled();
  await expect.element(card().getByText("Runs on Laptop")).toBeVisible();
  expect(nabla.faces.length).toBeGreaterThan(0);
  expect(nabla.faces.every(({ away }) => away === true)).toBe(true);
  await userEvent.click(card().getByRole("button", { name: "Permission: Auto" }));
  await userEvent.click(option("Auto-accept edits"));
  expect(choose).toHaveBeenCalledWith({ permission: "edits" });
  await userEvent.click(card().getByRole("button", { name: /^Approve and turn on:/ }));
  expect(decide.mock.calls).toEqual([[next, "approve"]]);
  await expect.element(card().getByRole("status")).toHaveTextContent("On");
  await expect.element(card().getByText("Runs on Laptop")).toBeVisible();
  await expect.element(card().getByRole("button", { name: /^Open:/ })).not.toBeInTheDocument();
  expect(nabla.host.openPlace).not.toHaveBeenCalled();
});

it("declines another computer's setup request and shows a door trouble or quiet line when unavailable", async () => {
  const { setup, tell, fail, decide } = setupSource(pending());
  using _nabla = nablaWith(OFF, LAPTOP, setup);
  await using screen = await render(setupCard(LAPTOP));
  await act(() => fail("That computer is off or not connected"));
  await expect.element(page.getByText("Couldn't load this request")).toBeVisible();
  expect(screen.container.textContent).toContain("That computer is off or not connected");
  await act(() => tell({ state: "local" }));
  expect(screen.container.textContent).toBe("Approve on Laptop");
  expect(screen.container.querySelector("button")).toBeNull();
  await act(() => tell(pending()));
  await userEvent.click(card().getByRole("button", { name: /^Decline:/ }));
  expect(decide.mock.calls[0]?.[1]).toBe("decline");
  expect(screen.container.textContent).toBe("Declined");

  {
    using _older = nablaWith(OFF, LAPTOP);
    await using older = await render(setupCard(LAPTOP));
    expect(older.container.textContent).toBe("Approve on Laptop");
    expect(older.container.querySelector("button")).toBeNull();
  }
  await using unknown = await render(setupCard(EnvironmentId.make("studio-pc")));
  expect(unknown.container.textContent).toBe("Approve on the computer running this chat");
  expect(unknown.container.querySelector("button")).toBeNull();
});

it("shows an agent's reason instead of controls to run or enable a stopped routine", async () => {
  const turnedOff = { by: "Claude", reason: "runs would stop at the first command" };
  using nabla = nablaWith({ ...OFF, turnedOff, threadId: "old" });
  await using screen = await render(chat("monday"));
  expect(screen.container.textContent).toContain("Turned off by Claude: " + turnedOff.reason);
  expect(screen.container.textContent).not.toContain(TASK);
  expect(screen.container.querySelectorAll("button")).toHaveLength(1);
  await userEvent.click(card().getByRole("button", { name: /^Open:/ }));
  expect(nabla.host.openPlace).toHaveBeenCalledWith({ place: "routines", routineId: "monday" });
  await nabla.tell({ ...OFF, turnedOff: { by: "Claude", reason: "" } });
  await expect
    .element(card().getByText("Turned off after Claude changed this routine"))
    .toBeVisible();
  await expect.element(card().getByRole("button", { name: /^Turn on/ })).toBeEnabled();
  await nabla.tell({ ...OFF, turnedOff, on: true });
  expect(screen.container.textContent).not.toContain(turnedOff.reason);
  await expect.element(card().getByRole("button", { name: /^Run now/ })).toBeEnabled();
});

const savedRow = { routineId: "monday", create: false };
// Every batch is the card of another answer, so what one test leaves out never reaches the next.
let answers = 0;
const group = (
  rows: readonly RoutineCardRow[],
  environmentId = THIS_PC,
  cardId = `answer-${answers}`,
) => (
  <RoutineCards cardId={cardId} rows={rows} environmentId={environmentId} onOpenThread={vi.fn()} />
);
it("keeps what the person left out when the chat is opened again, on that card alone", async () => {
  const { rows, setup, follow } = batch();
  using _nabla = nablaWith(null, THIS_PC, setup, follow);
  const box = page.getByRole("checkbox", { name: "Weekly summary" });
  {
    await using _screen = await render(group(rows, THIS_PC, "first"));
    await userEvent.click(box);
    await expect.element(box).toHaveAttribute("aria-checked", "false");
  }
  {
    await using _screen = await render(group(rows, THIS_PC, "first"));
    await expect.element(box).toHaveAttribute("aria-checked", "false");
    await expect.element(page.getByRole("button", { name: "Turn on 2 routines" })).toBeVisible();
    await userEvent.click(box);
    await expect.element(box).toHaveAttribute("aria-checked", "true");
    await userEvent.click(box);
  }
  await using _screen = await render(group(rows, THIS_PC, "second"));
  await expect.element(box).toHaveAttribute("aria-checked", "true");
});

function batch() {
  answers += 1;
  const requestFor = (routineId: string, letter: string, create = true): RoutineCardRow => ({
    routineId,
    create,
    request: { id: "sur_" + letter.repeat(32), threadId: "chat" },
  });
  const make = (
    name: string,
    when: string,
    permission: string,
    time: string,
    driver: string,
    create = true,
  ) => ({
    ...pending(create),
    turnsOn: true,
    routine: { ...OFF, name, when, permission, owner: { ...OFF.owner, driver } },
    fields: [
      { key: "task", before: create ? null : TASK, after: TASK, raised: false },
      { key: "schedule", before: create ? null : when, after: when, raised: false },
      {
        key: "permission",
        before: create ? null : "Supervised",
        after: permission,
        raised: !create,
      },
      { key: "time_limit", before: create ? null : time, after: time, raised: false },
    ],
  });
  const first = make(
    "Morning brief",
    "Weekdays at 08:30",
    "Read-only",
    "15 minutes",
    "claudeAgent",
  );
  const second = make(
    "Review open changes",
    "Every Monday at 10:00",
    "Auto",
    "1 hour",
    "codex",
    false,
  );
  const third = {
    ...make("Weekly summary", "Friday at 17:00", "Supervised", "30 minutes", "claudeAgent"),
    warnings: ["No project selected"],
  };
  const a = setupSource(first);
  const b = setupSource(second);
  const c = setupSource(third);
  const rows = [
    requestFor("brief", "a"),
    requestFor("review", "b", false),
    requestFor("summary", "c"),
  ];
  const setup = vi.fn((_id: string, id: string) =>
    (id === "brief" ? a : id === "review" ? b : c).setup(),
  );
  const live = [first, second, third].map(({ routine, fields }) => {
    const now = {
      ...routine,
      on: true,
      facts: [...OFF.facts, { title: "Time limit", text: fields[3]!.after }],
    };
    return { current: () => now, subscribe: () => () => {} };
  });
  const follow = (id: string) => live[id === "brief" ? 0 : id === "review" ? 1 : 2]!;
  return { rows, setup, follow, a, b, c, first, second, third };
}

it("applies only supported values, keeps each refusal on its row and never pauses for the person's own pick", async () => {
  const { rows, a, b, c, first, second, third } = batch();
  a.tell({ ...first, choices: { time_limit: { value: 900, options: times } } });
  const review = {
    ...second,
    revision: 0,
    choices: {
      permission: { value: "auto", options: permissions },
      time_limit: { value: 3600, options: times },
    },
  };
  b.tell(review);
  c.tell({ ...third, choices: { permission: { value: "ask", options: permissions.slice(0, 2) } } });
  const changed = {
    ...review,
    fields: second.fields.map((f) =>
      f.key === "permission" ? { ...f, after: "Auto-accept edits" } : f,
    ),
    choices: { ...review.choices, permission: { value: "edits", options: permissions } },
  };
  const brief = { ...a.setup(), choose: vi.fn(async () => {}) };
  const changes = { ...b.setup(), choose: vi.fn(async () => b.tell(changed)) };
  const summary = {
    ...c.setup(),
    choose: vi.fn(async () => {
      throw new Error("Choose another permission");
    }),
  };
  using _nabla = nablaWith(null, THIS_PC, (_, id) =>
    id === "brief" ? brief : id === "review" ? changes : summary,
  );
  await using screen = await render(group(rows));
  const all = page.getByRole("group", { name: "Set for all" });
  const permission = all.getByRole("button", { name: /Permission/ });
  await userEvent.click(permission);
  await userEvent.click(option("Auto-accept edits"));
  expect(brief.choose).not.toHaveBeenCalled();
  expect(changes.choose).toHaveBeenCalledWith({ permission: "edits" });
  expect(summary.choose).toHaveBeenCalledWith({ permission: "edits" });
  const bad = page.getByRole("alert").element().closest("li");
  expect(bad?.textContent).toContain("Weekly summary");
  expect(bad?.textContent).toContain("Supervised");
  expect(bad?.textContent).toContain("Choose another permission");
  expect(screen.container.textContent).not.toContain("Settings changed");
  expect(screen.container.querySelector("[data-nabla-decides]")).toBeEnabled();
  await userEvent.click(permission);
  await userEvent.click(option("Auto"));
  expect(summary.choose).toHaveBeenCalledOnce();
  expect(changes.choose).toHaveBeenCalledTimes(2);
  await act(() => a.tell({ state: "declined" }));
  await act(() => c.tell({ state: "declined" }));
  expect(all.elements()).toHaveLength(0);
  using _timers = fakeTimers();
  await act(() => b.tell({ ...changed, revision: 1 }));
  expect(screen.container.textContent).toContain("Settings changed. Review again");
  await act(() => vi.advanceTimersByTime(1999));
  expect(screen.container.querySelector("[data-nabla-decides]")).toBeDisabled();
  await act(() => vi.advanceTimersByTime(1));
  expect(screen.container.querySelector("[data-nabla-decides]")).toBeEnabled();
});

it("marks a raised choice where it is picked, and lines the choices up under Set for all", async () => {
  const { rows, a, c, first, third } = batch();
  const choices = (permission: string, time: number) => ({
    permission: { value: permission, options: permissions },
    time_limit: { value: time, options: times },
  });
  a.tell({
    ...first,
    fields: first.fields.map((f) =>
      f.key === "permission" ? { ...f, after: "Auto", raised: true } : f,
    ),
    choices: choices("auto", 900),
  });
  c.tell({ ...third, turnsOn: false, choices: choices("ask", 1800) });
  const choose = vi.fn(async () => {});
  const brief = { ...a.setup(), choose };
  const summary = { ...c.setup(), choose };
  using _nabla = nablaWith(null, THIS_PC, (_, id) => (id === "brief" ? brief : summary));
  await using screen = await render(
    <div style={{ width: 736 }}>{group([rows[0]!, rows[2]!])}</div>,
  );
  const raised = page.getByRole("button", {
    name: "Morning brief Permission: Auto · Increased access",
  });
  await expect.element(raised).toBeVisible();
  expect(raised.element().querySelector("strong")?.textContent).toBe("Auto");
  // No line of its own repeats it, so picking it moves nothing.
  expect(screen.container.querySelector("dl")).toBeNull();
  // Only one row says what the approval does, and its choices stay in the same columns.
  expect(
    [...screen.container.querySelectorAll('[role="status"]')].map((el) => el.textContent),
  ).toEqual(["Turns on"]);
  for (const field of ["Permission", "Time limit"]) {
    const lefts = ["Set for all", "Morning brief", "Weekly summary"].map((row) =>
      Math.round(
        page
          .getByRole("button", { name: new RegExp(`^${row} ${field}`) })
          .element()
          .getBoundingClientRect().left,
      ),
    );
    expect(new Set(lefts).size, `${field}: ${lefts}`).toBe(1);
  }
});

it.each(["approve", "decline"])("locks every picker during a batch %s", async (choice) => {
  const { rows, first, second, a, b } = batch();
  a.tell({ ...first, choices: { time_limit: { value: 900, options: times } } });
  b.tell({ ...second, choices: { permission: { value: "auto", options: permissions } } });
  const left = { ...a.setup(), choose: vi.fn(async () => {}) };
  const right = { ...b.setup(), choose: vi.fn(async () => {}) };
  let finish!: () => void;
  const gate = new Promise<void>((resolve) => {
    finish = resolve;
  });
  a.decide.mockImplementationOnce(async () => {
    await gate;
  });
  using _nabla = nablaWith(null, THIS_PC, (_, id) => (id === "brief" ? left : right));
  await using screen = await render(group(rows.slice(0, 2)));
  const enabled = () => screen.container.querySelectorAll('button[aria-haspopup="menu"]:enabled');
  expect(enabled()).toHaveLength(4);
  await userEvent.click(
    page.getByRole("button", { name: choice === "approve" ? "Turn on 2 routines" : "Decline all" }),
  );
  expect(enabled()).toHaveLength(0);
  await act(finish);
  expect(b.decide).toHaveBeenCalledOnce();
});

it("keeps a long name, both choices and the mixed approval status readable at Chat's narrowest width", async () => {
  const { rows, a, b, first, second } = batch();
  const name = "매주 변경 사항을 읽고 검토할 작업 정리하기 ".repeat(4).trim();
  a.tell({
    ...first,
    routine: { ...first.routine, name },
    fields: first.fields.map((f) =>
      f.key === "permission" ? { ...f, after: "Auto-accept edits" } : f,
    ),
    choices: {
      permission: { value: "edits", options: permissions },
      time_limit: { value: 900, options: times },
    },
  });
  b.tell({ ...second, turnsOn: false });
  const choose = vi.fn(async () => {});
  const source = { ...a.setup(), choose };
  using _nabla = nablaWith(null, THIS_PC, (_, id) => (id === "brief" ? source : b.setup()));
  await using screen = await render(<div style={{ width: 287 }}>{group(rows.slice(0, 2))}</div>);
  const row = screen.container.querySelector("li")!;
  expect(row.textContent).toContain(name);
  expect(row.querySelector('[role="status"]')?.textContent).toBe("Turns on");
  const controls = row.querySelectorAll<HTMLButtonElement>('button[aria-haspopup="menu"]');
  expect(controls).toHaveLength(2);
  for (const button of controls) {
    expect(button.scrollWidth, button.textContent).toBeLessThanOrEqual(button.clientWidth + 1);
    expect(button.scrollHeight, button.textContent).toBeLessThanOrEqual(button.clientHeight + 1);
  }
  await userEvent.tab();
  await expect.element(page.getByRole("checkbox", { name })).toHaveFocus();
  await userEvent.tab();
  await expect.element(page.getByRole("button", { name: name + " · Details" })).toHaveFocus();
  await userEvent.tab();
  expect(controls[0]).toHaveFocus();
  await userEvent.tab();
  expect(controls[1]).toHaveFocus();
  await userEvent.keyboard("{Enter}");
  await expect.element(option("1 hour")).toBeVisible();
  await userEvent.keyboard("{End}{Enter}");
  expect(choose).toHaveBeenCalledWith({ runtime_seconds: 7200 });
});

it("reviews one card, continues past a failure and retries only that row", async () => {
  const { rows, setup, follow, a, b, c, first, second, third } = batch();
  b.decide.mockRejectedValueOnce(new Error("Choose an agent first"));
  using _nabla = nablaWith(null, THIS_PC, setup, follow);
  await using screen = await render(group(rows));
  expect(screen.container.querySelectorAll("[data-nabla-routine-card]")).toHaveLength(1);
  const panel = page.getByRole("group", { name: "Routine changes" });
  await expect.element(panel.getByText("No project selected")).toBeVisible();
  expect(screen.container.querySelector("dd")?.textContent).toContain("Supervised→Auto");
  expect(screen.container.querySelector("dd strong")?.textContent).toBe("Auto");
  await userEvent.click(panel.getByRole("button", { name: "Morning brief · Details" }));
  await expect.element(page.getByRole("dialog").getByText(TASK)).toBeVisible();
  await userEvent.keyboard("{Escape}");
  await expect.element(page.getByRole("dialog")).not.toBeInTheDocument();
  await userEvent.click(panel.getByRole("button", { name: "Turn on 3 routines" }));
  expect(a.decide.mock.calls[0]?.[0]).toBe(first);
  expect(b.decide.mock.calls[0]?.[0]).toBe(second);
  expect(c.decide.mock.calls[0]?.[0]).toBe(third);
  expect(a.decide).toHaveBeenCalledBefore(b.decide);
  expect(b.decide).toHaveBeenCalledBefore(c.decide);
  await expect.element(panel.getByText("Choose an agent first")).toBeVisible();
  expect(screen.container.querySelectorAll('[role="status"]')).toHaveLength(2);
  await userEvent.click(panel.getByRole("button", { name: "Retry" }));
  expect(b.decide.mock.calls).toEqual([
    [second, "approve"],
    [second, "approve"],
  ]);
  expect(a.decide).toHaveBeenCalledOnce();
  expect(c.decide).toHaveBeenCalledOnce();
  await expect.element(panel.getByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  expect(screen.container.querySelectorAll('[role="status"]')).toHaveLength(3);
});

it.each([390, 1440])("lines a routine's lines up under its name, %i px wide", async (width) => {
  const before = { width: window.innerWidth, height: window.innerHeight };
  await page.viewport(width, 900);
  await using _size = {
    [Symbol.asyncDispose]: () => page.viewport(before.width, before.height),
  };
  const { rows, setup, a, b, first } = batch();
  a.tell({ ...first, problem: "Choose a project first" });
  b.decide.mockRejectedValueOnce(new Error("Choose an agent first"));
  const gone = {
    routineId: "gone",
    create: true,
    request: { id: "sur_" + "d".repeat(32), threadId: "chat" },
  };
  const expired = setupSource({ state: "expired" });
  using _nabla = nablaWith(null, THIS_PC, (one, id) =>
    id === "gone" ? expired.setup() : setup(one, id),
  );
  await using screen = await render(group([...rows, gone]));
  const left = (element: Element | null | undefined) =>
    Math.round(element!.getBoundingClientRect().left);
  const icon = (text: string) => {
    const line = page.getByText(text, { exact: true }).element();
    return left((line.closest("[data-slot=alert], p, li, dl > div") ?? line).querySelector("svg"));
  };
  const name = left(page.getByText("Weekdays at 08:30", { exact: true }).element());
  const edges = {
    problem: icon("Choose a project first"),
    change: icon("Permission"),
    warning: icon("No project selected"),
  };
  expect(edges).toEqual({ problem: name, change: name, warning: name });
  const box = screen.container.querySelector("[data-slot=checkbox]");
  expect(icon("Request expired")).toBe(left(box));

  await userEvent.click(page.getByRole("button", { name: "Turn on 2 routines" }));
  await expect.element(page.getByText("Choose an agent first")).toBeVisible();
  expect(icon("Choose an agent first")).toBe(name);
  // The checkboxes are gone, and what stood beside them has not moved.
  expect(screen.container.querySelector("[data-slot=checkbox]")).toBeNull();
  expect(left(page.getByText("Weekdays at 08:30", { exact: true }).element())).toBe(name);
});

it.each([
  [390, 317],
  [360, 287],
])("keeps the buttons of a card inside it on a phone %i px wide", async (phone, width) => {
  const before = { width: window.innerWidth, height: window.innerHeight };
  await page.viewport(phone, 844);
  await using _size = {
    [Symbol.asyncDispose]: () => page.viewport(before.width, before.height),
  };
  const { rows, setup } = batch();
  const cards = [
    { saved: OFF, card: chat("monday"), main: "Turn on" },
    { saved: null, card: setupCard(), setup: setupSource(pending()).setup, main: "Approve" },
    { saved: null, card: group(rows), setup, main: "Turn on 3 routines" },
  ];
  for (const { saved, card, setup, main } of cards) {
    using _nabla = nablaWith(saved, THIS_PC, setup);
    // The width that Chat leaves for a card on that phone.
    await using screen = await render(<div style={{ width }}>{card}</div>);
    const approve = page.getByRole("button", { name: new RegExp(`^${main}`) });
    await expect.element(approve).toBeVisible();
    const box = screen.container.querySelector("[data-nabla-routine-card]")!;
    const { left, right } = box.getBoundingClientRect();
    for (const button of box.querySelectorAll("button")) {
      const at = button.getBoundingClientRect();
      expect(at.left, button.textContent).toBeGreaterThanOrEqual(left);
      expect(at.right, button.textContent).toBeLessThanOrEqual(right - 20);
    }
    // Where the answers take two lines, the main one stands on top, as in a dialog of Chat.
    const last = [...box.querySelectorAll("button")].at(-1)!;
    expect(last).toBe(approve.element());
    const beside = last.previousElementSibling!.getBoundingClientRect();
    expect(last.getBoundingClientRect().top).toBeLessThanOrEqual(beside.top);
  }
});

it("keeps the recipient visible when a saved Routine is turned on in a group", async () => {
  const { rows, setup } = batch();
  using _nabla = nablaWith(
    { ...OFF, condition: "Bug report", sends: "body.title → OpenAI" },
    THIS_PC,
    setup,
  );
  await using _screen = await render(group([rows[0]!, savedRow]));
  await expect.element(page.getByText("Bug report", { exact: true })).toBeVisible();
  await expect.element(page.getByText("body.title → OpenAI", { exact: true })).toBeVisible();
});

it("leaves unchecked requests for another press and turns on only selected saved routines", async () => {
  const { rows, setup, a, b, second } = batch();
  b.tell({ ...second, turnsOn: false });
  using nabla = nablaWith(OFF, THIS_PC, setup);
  await using screen = await render(group([...rows.slice(0, 2), savedRow]));
  const button = (name: string) => page.getByRole("button", { name });
  await expect.element(button("Approve 3 routines")).toBeEnabled();
  const turningOn = () =>
    page
      .getByText("Turns on", { exact: true })
      .elements()
      .map((status) =>
        status.closest("li")?.querySelector('[role="checkbox"]')?.getAttribute("aria-label"),
      );
  expect(turningOn()).toEqual(["Morning brief", OFF.name]);
  await nabla.tell({
    ...OFF,
    running: true,
    threadId: "running-chat",
    next: "2026-12-30T01:00:00Z",
  });
  expect(screen.container.textContent).not.toContain("Settings changed");
  expect(button("Approve 3 routines").element()).toBeEnabled();
  const pick = page.getByRole("checkbox", { name: "Review open changes" });
  await userEvent.click(pick);
  expect(turningOn()).toEqual([]);
  await userEvent.click(button("Turn on 2 routines"));
  expect(nabla.turnOn.mock.calls).toEqual([["monday"]]);
  expect(a.decide).toHaveBeenCalledOnce();
  expect(b.decide).not.toHaveBeenCalled();
  await expect.element(button("Turn on 0 routines")).toBeDisabled();
  await userEvent.click(pick);
  await userEvent.click(button("Approve 1 routine"));
  expect(b.decide).toHaveBeenCalledOnce();
  expect(nabla.turnOn).toHaveBeenCalledOnce();
});

it("declines all local requests, including blocked and unchecked rows, without enabling a saved one", async () => {
  const { rows, setup, a, b, c, first, second } = batch();
  a.tell({ ...first, problem: "Choose an agent first" });
  b.tell({
    ...second,
    fields: [
      ...second.fields,
      { key: "description", before: "Password:", after: "Changed", raised: false },
    ],
  });
  const turnedOff = { by: "Claude", reason: "runs would stop at the first command" };
  using nabla = nablaWith({ ...OFF, turnedOff }, THIS_PC, setup);
  await using screen = await render(group([...rows, savedRow]));
  expect(screen.container.textContent).toContain("Turned off by Claude: " + turnedOff.reason);
  await userEvent.click(page.getByRole("button", { name: "Open: " + OFF.name }));
  expect(nabla.host.openPlace).toHaveBeenCalledWith({ place: "routines", routineId: "monday" });
  expect(screen.container.textContent).toContain("Hidden content prevents approval");
  expect(screen.container.textContent).toContain("Choose an agent first");
  expect(screen.container.textContent).not.toContain("Password:");
  expect(screen.container.querySelectorAll('[role="checkbox"]:disabled')).toHaveLength(3);
  await userEvent.click(page.getByRole("checkbox", { name: "Weekly summary" }));
  await expect.element(page.getByRole("button", { name: /^Turn on/ })).toBeDisabled();
  await userEvent.click(page.getByRole("button", { name: "Decline all" }));
  for (const entry of [a, b, c])
    expect(entry.decide.mock.calls.map(([, choice]) => choice)).toEqual(["decline"]);
  expect(nabla.turnOn).not.toHaveBeenCalled();
  expect(screen.container.querySelectorAll('[role="status"]')).toHaveLength(3);
});

it("reviews and decides a group of setup requests on another computer with one press", async () => {
  const { rows, setup, follow, a, b, c, first, second, third } = batch();
  using nabla = nablaWith(null, LAPTOP, setup, follow);
  await using screen = await render(group(rows, LAPTOP));
  expect(setup).toHaveBeenCalled();
  expect(nabla.here.setup).not.toHaveBeenCalled();
  await expect.element(page.getByText("Runs on Laptop")).toBeVisible();
  expect(nabla.faces.length).toBeGreaterThan(0);
  expect(nabla.faces.every(({ away }) => away === true)).toBe(true);
  await userEvent.click(page.getByRole("button", { name: "Turn on 3 routines" }));
  expect(a.decide.mock.calls).toEqual([[first, "approve"]]);
  expect(b.decide.mock.calls).toEqual([[second, "approve"]]);
  expect(c.decide.mock.calls).toEqual([[third, "approve"]]);
  expect(screen.container.querySelectorAll('[role="status"]')).toHaveLength(3);
  expect(nabla.host.openPlace).not.toHaveBeenCalled();
});

it("shows the quiet line or door trouble for remote group rows that cannot be reviewed", async () => {
  const { rows, setup, a, b, c } = batch();
  using _nabla = nablaWith(OFF, LAPTOP, setup);
  await using screen = await render(group(rows, LAPTOP));
  await act(() => {
    a.tell({ state: "local" });
    b.tell({ state: "local" });
    c.tell({ state: "local" });
  });
  expect(screen.container.textContent).toContain("Approve on Laptop");
  expect(screen.container.querySelector("button")).toBeNull();
  await act(() => a.fail("Allow Remote access for this computer there first"));
  expect(screen.container.textContent).toContain(
    "Allow Remote access for this computer there first",
  );

  using _older = nablaWith(OFF, LAPTOP);
  await using older = await render(group(rows, LAPTOP));
  expect(older.container.textContent).toContain("Approve on Laptop");
  expect(older.container.querySelector("button")).toBeNull();
});

it("locks the batch in order and never substitutes a newer request or saved consent while waiting", async () => {
  const { rows, setup, a, b, c, second } = batch();
  let finish!: () => void;
  const blocked = new Promise<void>((resolve) => {
    finish = resolve;
  });
  a.decide.mockImplementationOnce(async () => {
    await blocked;
    a.tell({ state: "applied" });
  });
  const newer = { ...second, revision: 1 };
  b.decide.mockImplementationOnce(async (seen) => {
    if (seen !== newer) throw Object.assign(new Error("Changed"), { changed: true });
  });
  using nabla = nablaWith(OFF, THIS_PC, setup);
  await using screen = await render(group([...rows.slice(0, 2), savedRow]));
  using _timers = fakeTimers();
  const press = () =>
    screen.container.querySelector<HTMLButtonElement>("[data-nabla-decides]")!.click();
  await act(() => {
    press();
    press();
  });
  expect(a.decide).toHaveBeenCalledOnce();
  expect(b.decide).not.toHaveBeenCalled();
  expect(nabla.turnOn).not.toHaveBeenCalled();
  expect(screen.container.querySelectorAll('[role="checkbox"]:enabled')).toHaveLength(0);
  expect(screen.container.querySelector("[data-nabla-decides]")).toBeDisabled();
  expect(page.getByRole("button", { name: "Decline all" }).element()).toBeDisabled();
  await act(() => b.tell(newer));
  await nabla.tell({ ...OFF, task: "An unseen task" });
  await screen.rerender(group([...rows, savedRow]));
  await act(finish);
  expect(b.decide.mock.calls[0]?.[0]).toBe(second);
  expect(c.decide).not.toHaveBeenCalled();
  expect(nabla.turnOn).not.toHaveBeenCalled();
  expect(screen.container.textContent).toContain("Settings changed. Review again");
  await act(() => vi.advanceTimersByTime(1999));
  expect(screen.container.querySelector("[data-nabla-decides]")).toBeDisabled();
  expect(screen.container.textContent).not.toContain("Retry");
  await act(() => vi.advanceTimersByTime(1));
  const retries = page.getByRole("button", { name: "Retry" }).elements();
  expect(retries).toHaveLength(2);
  await act(() => (retries[0] as HTMLButtonElement).click());
  expect(b.decide.mock.calls[1]?.[0]).toBe(newer);
  expect(nabla.turnOn).not.toHaveBeenCalled();
  expect(c.decide).not.toHaveBeenCalled();
  const remaining = page.getByRole("button", { name: "Retry" }).element() as HTMLButtonElement;
  expect(remaining.closest("li")?.textContent).toContain(OFF.name);
  await act(() => remaining.click());
  expect(nabla.turnOn.mock.calls).toEqual([["monday"]]);
  expect(c.decide).not.toHaveBeenCalled();
});

it("marks the row that changed behind a failed read, and none that only came back", async () => {
  const { rows, setup, a, b, first, second } = batch();
  using _nabla = nablaWith(null, THIS_PC, setup);
  await using screen = await render(group(rows));
  const comeBack = async (row: typeof a, next: unknown) => {
    await act(() => row.tell({ state: "failed" }));
    await act(() => row.tell(next));
  };
  await comeBack(a, { ...first });
  expect(screen.container.textContent).not.toContain("Settings changed");
  await comeBack(b, { ...second, revision: 1 });
  const notice = page.getByText("Settings changed. Review again").element();
  expect(notice.closest("li")?.textContent).toContain(second.routine.name);
});

it("restarts the review delay when rows grow, shrink or change even if the first row stays", async () => {
  const { rows, setup, a, b, c, second } = batch();
  using _nabla = nablaWith(null, THIS_PC, setup);
  await using screen = await render(group(rows.slice(0, 1)));
  using _timers = fakeTimers();
  const button = () => screen.container.querySelector<HTMLButtonElement>("[data-nabla-decides]")!;
  const tick = (ms: number) => act(() => vi.advanceTimersByTime(ms));
  expect(button()).toBeEnabled();
  await screen.rerender(group(rows.slice(0, 2)));
  expect(button()).toBeDisabled();
  await tick(1800);
  await screen.rerender(group(rows));
  await tick(1999);
  expect(button()).toBeDisabled();
  await tick(1);
  expect(button()).toBeEnabled();
  await act(() => b.tell({ ...second, revision: 1 }));
  expect(screen.container.textContent).toContain("Settings changed. Review again");
  await tick(1900);
  await act(() => b.tell({ ...second, revision: 2 }));
  await tick(1999);
  expect(button()).toBeDisabled();
  await tick(1);
  expect(button()).toBeEnabled();
  await screen.rerender(group(rows.slice(0, 2)));
  await tick(1800);
  await screen.rerender(group(rows));
  await tick(1999);
  expect(button()).toBeDisabled();
  await screen.rerender(group(rows.slice(0, 1)));
  expect(button()).toBeDisabled();
  await act(() => button().click());
  for (const entry of [a, b, c]) expect(entry.decide).not.toHaveBeenCalled();
  await tick(2000);
  expect(button()).toBeEnabled();
});

it("keeps a visible switch change in a mixed selection without repeating its effect", async () => {
  const { rows, setup, b, c, second, third } = batch();
  b.tell({
    ...second,
    fields: [...second.fields, { key: "enabled", before: "Off", after: "On", raised: false }],
  });
  c.tell({ ...third, turnsOn: false });
  using _nabla = nablaWith(null, THIS_PC, setup);
  await using screen = await render(group(rows));
  expect(screen.container.textContent).toContain("Off→On");
  const status = page.getByText("Turns on", { exact: true }).element();
  expect(status.closest("li")?.textContent).toContain("Morning brief");
  await expect.element(page.getByRole("button", { name: "Approve 3 routines" })).toBeEnabled();
});

it("never opens the local routine for a stopped routine on another computer", async () => {
  const { rows, setup } = batch();
  using nabla = nablaWith(
    { ...OFF, turnedOff: { by: "Claude", reason: "Waiting for access" } },
    LAPTOP,
    setup,
  );
  await using screen = await render(group([rows[0]!, savedRow], LAPTOP));
  expect(screen.container.textContent).toContain("Waiting for access");
  const stopped = page
    .getByText(/Waiting for access/)
    .element()
    .closest("li")!;
  expect(stopped.querySelector("button:not([disabled])")).toBeNull();
  await expect.element(page.getByRole("button", { name: /^Open:/ })).not.toBeInTheDocument();
  expect(nabla.host.openPlace).not.toHaveBeenCalled();
});

it("selects by keyboard and submits only the checked row with Enter", async () => {
  const { rows, setup, a, c, third } = batch();
  using _nabla = nablaWith(null, THIS_PC, setup);
  await using _screen = await render(group([rows[0]!, rows[2]!]));
  const panel = page.getByRole("group", { name: "New routines" });
  await userEvent.tab();
  const pick = panel.getByRole("checkbox", { name: "Morning brief" });
  await expect.element(pick).toHaveFocus();
  await userEvent.keyboard(" ");
  await expect.element(pick).toHaveAttribute("aria-checked", "false");
  await userEvent.tab();
  await expect
    .element(panel.getByRole("button", { name: "Morning brief · Details" }))
    .toHaveFocus();
  await userEvent.tab();
  await expect.element(panel.getByRole("checkbox", { name: "Weekly summary" })).toHaveFocus();
  await userEvent.tab();
  await userEvent.tab();
  await userEvent.tab();
  await expect.element(panel.getByRole("button", { name: "Turn on 1 routine" })).toHaveFocus();
  await userEvent.keyboard("{Enter}");
  expect(a.decide).not.toHaveBeenCalled();
  expect(c.decide.mock.calls).toEqual([[third, "approve"]]);
});

it("keeps a growing card locked until a single approval already in flight settles", async () => {
  const { rows, setup, a, b } = batch();
  let finish!: () => void;
  const blocked = new Promise<void>((resolve) => {
    finish = resolve;
  });
  a.decide.mockImplementationOnce(async () => {
    await blocked;
    a.tell({ state: "applied" });
  });
  using _nabla = nablaWith(null, THIS_PC, setup);
  await using screen = await render(group(rows.slice(0, 1)));
  using _timers = fakeTimers();
  const primary = () => screen.container.querySelector<HTMLButtonElement>("[data-nabla-decides]")!;
  await act(() => primary().click());
  await screen.rerender(group(rows.slice(0, 2)));
  await act(() => vi.advanceTimersByTime(2000));
  expect(primary()).toBeDisabled();
  expect(screen.container.querySelector("button:enabled")).toBeNull();
  await act(() => primary().click());
  expect(a.decide).toHaveBeenCalledOnce();
  expect(b.decide).not.toHaveBeenCalled();
  await act(finish);
  expect(primary()).toBeEnabled();
  expect(primary().textContent).toBe("Turn on 1 routine");
});
