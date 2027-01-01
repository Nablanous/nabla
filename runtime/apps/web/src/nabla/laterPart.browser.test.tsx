import { type ComponentProps, type ComponentType, useEffect } from "react";
import { expect, it, vi } from "vite-plus/test";

import { render } from "../../test/render";
import { ThreadTimeline } from "../components/chat/ThreadTimeline";
import { laterPart, partsAhead } from "./laterPart";

const NOTHING = vi.hoisted(() => ({
  turnItems: [] as never[],
  entriesInput: { optimisticMessages: [], feedbackEntries: [] },
  draftEntries: [],
}));
vi.mock("../state/entities", async (original) => ({
  ...(await original<typeof import("../state/entities")>()),
  useTimelineVisibleTurnItems: () => NOTHING.turnItems,
}));
const timelineRead = vi.hoisted(() => vi.fn());
vi.mock("../components/chat/MessagesTimeline", () => {
  timelineRead();
  return { MessagesTimeline: () => <div data-testid="timeline" /> };
});

/** A part whose module arrives when the test says so. */
function partInHand(options?: Parameters<typeof laterPart>[1]) {
  let arrive = (_part: ComponentType<{ readonly name: string }>) => {};
  const read = vi.fn(
    () => new Promise<ComponentType<{ readonly name: string }>>((resolve) => (arrive = resolve)),
  );
  const Part = laterPart(read, { fallback: <p>waiting</p>, ...options });
  return { Part, read, arrive: () => arrive(({ name }) => <p>{name}</p>) };
}

it("stands in for a part that is not here yet, then shows it", async () => {
  const { Part, read, arrive } = partInHand();
  expect(read).not.toHaveBeenCalled();
  await using screen = await render(<Part name="part" />);
  await expect.element(screen.getByText("waiting")).toBeVisible();
  arrive();
  await expect.element(screen.getByText("part")).toBeVisible();
  expect(read).toHaveBeenCalledOnce();
});

it("draws a part that was loaded ahead in the same pass", async () => {
  const { Part, arrive } = partInHand();
  const loading = Part.load();
  arrive();
  await loading;

  const seen: Array<string | null> = [];
  function Watched() {
    // What stands on the page at the first moment React shows anything of it.
    useEffect(() => void seen.push(document.querySelector("main")!.textContent), []);
    return (
      <main>
        <Part name="part" />
      </main>
    );
  }
  await using _screen = await render(<Watched />);
  expect(seen).toEqual(["part"]);
});

it("loads the parts wanted ahead in their order, and none of the others", async () => {
  const before = partsAhead().length;
  const second = partInHand({ ahead: 1_001 });
  const first = partInHand({ ahead: 1_000 });
  partInHand();
  const ours = partsAhead().slice(before);
  expect(ours).toHaveLength(2);
  void ours[0]!();
  expect(first.read).toHaveBeenCalledOnce();
  expect(second.read).not.toHaveBeenCalled();
});

type Props = ComponentProps<typeof ThreadTimeline>;
// Only what ThreadTimeline itself reads; the timeline below it is the stand-in above.
const thread = (own: Partial<Props>) => (
  <ThreadTimeline
    {...({
      threadDetailRef: null,
      entriesInput: NOTHING.entriesInput,
      draftEntries: NOTHING.draftEntries,
      activeThreadKey: "draft",
      syncing: false,
      detailLoading: false,
      isWorking: false,
      latestRun: null,
      emptyPlaceholderInset: 0,
      ...own,
    } as unknown as Props)}
  />
);
const PLACEHOLDER = "Send a message to start the conversation.";

it("shows an empty thread without the timeline, which takes over once it is loaded", async () => {
  await using screen = await render(thread({}));
  await expect.element(screen.getByText(PLACEHOLDER)).toBeVisible();
  expect(timelineRead).not.toHaveBeenCalled();

  // A thread with older messages to fetch is not an empty one.
  const historyControls = { hasMoreHistory: false } as unknown as Props["historyControls"];
  await screen.rerender(thread({ historyControls }));
  await expect.element(screen.getByTestId("timeline")).toBeInTheDocument();

  // From then on it draws its own empty state, so what it reads aloud starts before the first turn.
  await screen.rerender(thread({}));
  await expect.element(screen.getByTestId("timeline")).toBeInTheDocument();
  expect(screen.container.textContent).not.toContain(PLACEHOLDER);
  expect(timelineRead).toHaveBeenCalledOnce();
});
