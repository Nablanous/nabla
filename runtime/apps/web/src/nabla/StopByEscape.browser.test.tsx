import "~/index.css";

import { userEvent } from "vite-plus/test/browser";
import { expect, it, vi } from "vite-plus/test";

import { act, fakeTimers, render } from "../../test/render";
import { STOP_AGAIN_MS, StopByEscape } from "./StopByEscape";

const HINT = "Esc again to stop";

const escape = (init: KeyboardEventInit = {}) =>
  new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true, ...init });

const press = (target: EventTarget, init?: KeyboardEventInit) =>
  act(() => target.dispatchEvent(escape(init)));

function Chats(props: {
  readonly runKey?: string | null;
  readonly onStop: () => void;
  readonly onStopSide?: () => void;
}) {
  return (
    <>
      <div className="relative mt-20">
        <StopByEscape
          runKey={props.runKey === undefined ? "run-1" : props.runKey}
          sideChat={false}
          onStop={props.onStop}
        />
        <input aria-label="Message" />
      </div>
      <div data-side-chat-pane="">
        <StopByEscape runKey="run-side" sideChat onStop={props.onStopSide ?? (() => undefined)} />
        <input aria-label="Side message" />
      </div>
    </>
  );
}

const field = (screen: Awaited<ReturnType<typeof render>>, name: string) =>
  screen.getByRole("textbox", { name, exact: true }).element();

it("stops on the second Esc and says so after the first", async () => {
  const stop = vi.fn();
  await using screen = await render(<Chats onStop={stop} />);
  await screen.getByRole("textbox", { name: "Message", exact: true }).click();
  await userEvent.keyboard("{Escape}");
  await expect.element(screen.getByText(HINT)).toBeVisible();
  expect(stop).not.toHaveBeenCalled();
  await userEvent.keyboard("{Escape}");
  expect(stop).toHaveBeenCalledOnce();
  await expect.element(screen.getByText(HINT)).not.toBeInTheDocument();
});

it("forgets the first Esc after a moment", async () => {
  const stop = vi.fn();
  await using screen = await render(<Chats onStop={stop} />);
  using _timers = fakeTimers();
  const message = field(screen, "Message");
  await press(message);
  await act(() => vi.advanceTimersByTime(STOP_AGAIN_MS));
  await press(message);
  expect(stop).not.toHaveBeenCalled();
  await press(message);
  expect(stop).toHaveBeenCalledOnce();
});

it("counts neither a held key, a composing one, nor one something else took", async () => {
  const stop = vi.fn();
  await using screen = await render(<Chats onStop={stop} />);
  const message = field(screen, "Message");
  await press(message);
  await press(message, { repeat: true });
  await press(message, { isComposing: true });
  const closesMenu = (event: Event) => event.preventDefault();
  message.addEventListener("keydown", closesMenu);
  await press(message);
  message.removeEventListener("keydown", closesMenu);
  expect(stop).not.toHaveBeenCalled();
});

it("starts over when another turn has taken the place of the first", async () => {
  const stop = vi.fn();
  await using screen = await render(<Chats onStop={stop} />);
  const message = field(screen, "Message");
  await press(message);
  await screen.rerender(<Chats runKey="run-2" onStop={stop} />);
  await press(message);
  expect(stop).not.toHaveBeenCalled();
  await screen.rerender(<Chats runKey={null} onStop={stop} />);
  await press(message);
  await press(message);
  expect(stop).not.toHaveBeenCalled();
});

it("keeps a side chat's Esc from stopping the main chat", async () => {
  const stop = vi.fn();
  const stopSide = vi.fn();
  await using screen = await render(<Chats onStop={stop} onStopSide={stopSide} />);
  const side = field(screen, "Side message");
  await press(side);
  await press(side);
  expect(stopSide).toHaveBeenCalledOnce();
  expect(stop).not.toHaveBeenCalled();
});
