import type { VoiceInputState } from "@nabla-engine/client-runtime/voice-input";
import { DEFAULT_RESOLVED_KEYBINDINGS } from "@nabla-engine/shared/keybindings";
import { useRef } from "react";
import { expect, it, vi } from "vite-plus/test";

vi.hoisted(() => vi.stubEnv("VITE_NABLA_NATIVE", "true"));
vi.mock("../hooks/useSettings", () => ({ useClientSettings: () => "toggle" }));

import { act, fakeTimers, render } from "../../test/render";
import { useDictationShortcut } from "../speech/useDictationShortcut";
import { useDictationSubmissionShortcut } from "../speech/useDictationSubmissionShortcut";
import { requestHush, useCaretAfterDictation, useHush } from "./dictation";

const makeVoice = () => ({
  start: vi.fn(async () => {}),
  stop: vi.fn(async () => {}),
  cancel: vi.fn(),
  send: vi.fn(),
});

/** Nabla's page: the chat's message, frozen while it listens, and a field of Nabla's own. */
function NablaPage(props: {
  readonly voice: ReturnType<typeof makeVoice>;
  readonly phase: VoiceInputState["phase"];
  /** Another of Nabla's tabs is open; the chat stays mounted behind it. */
  readonly behind?: boolean;
}) {
  const { start, stop, cancel, send } = props.voice;
  const message = useRef<HTMLTextAreaElement>(null);
  const form = useRef<HTMLFormElement>(null);
  const frozen = props.phase !== "idle" && props.phase !== "error";
  const speech = {
    available: true,
    state: { phase: props.phase, error: null, errorAction: null },
    start,
    stop,
    cancel,
  };
  useDictationShortcut({
    keybindings: DEFAULT_RESOLVED_KEYBINDINGS,
    speech,
    disabled: false,
    terminalOpen: false,
    modelPickerOpen: false,
  });
  useDictationSubmissionShortcut({
    enabled: frozen,
    formRef: form,
    onKeyDown: (event) => {
      if (event.key === "Enter") send();
    },
  });
  useHush(speech);
  useCaretAfterDictation(frozen, () => message.current?.focus());
  return (
    <>
      <div data-nabla-runtime="" hidden={props.behind}>
        <form ref={form}>
          <textarea aria-label="Message" ref={message} disabled={frozen} />
        </form>
      </div>
      <input aria-label="Search Nabla" />
    </>
  );
}

const mac = /Mac/i.test(navigator.platform);
const DICTATE = { key: "D", code: "KeyD", ctrlKey: !mac, metaKey: mac, shiftKey: true };
const KEYS = [{ key: "Escape" }, { key: "Enter" }, DICTATE];
const press = (target: Element, key: KeyboardEventInit) =>
  target.dispatchEvent(new KeyboardEvent("keydown", { ...key, bubbles: true, cancelable: true }));

function expectUntouched(voice: ReturnType<typeof makeVoice>) {
  for (const action of Object.values(voice)) expect(action).not.toHaveBeenCalled();
}

it("takes a key pressed with nothing focused only while the chat listens", async () => {
  const voice = makeVoice();
  await using screen = await render(<NablaPage voice={voice} phase="idle" />);
  for (const key of KEYS) expect(press(document.body, key)).toBe(true);
  expectUntouched(voice);
  await screen.rerender(<NablaPage voice={voice} phase="recording" />);
  press(document.body, { key: "Enter" });
  expect(voice.send).toHaveBeenCalledOnce();
  expect(press(document.body, DICTATE)).toBe(false);
  expect(voice.stop).toHaveBeenCalledOnce();
  expect(press(document.body, { key: "Escape" })).toBe(false);
  expect(voice.cancel).toHaveBeenCalledOnce();
});

it("leaves Nabla's own fields and tabs their keys while words are written down", async () => {
  const voice = makeVoice();
  await using screen = await render(<NablaPage voice={voice} phase="recording" />);
  const search = screen.getByRole("textbox", { name: "Search Nabla" }).element();
  for (const key of KEYS) expect(press(search, key)).toBe(true);
  await screen.rerender(<NablaPage voice={voice} phase="transcribing" behind />);
  for (const key of KEYS) expect(press(document.body, key)).toBe(true);
  expectUntouched(voice);
});

it("gives the message its caret back, unless the person has moved on", async () => {
  const voice = makeVoice();
  await using screen = await render(<NablaPage voice={voice} phase="idle" />);
  const message = screen.getByRole("textbox", { name: "Message" });
  const search = screen.getByRole("textbox", { name: "Search Nabla" });
  await message.click();
  await screen.rerender(<NablaPage voice={voice} phase="recording" />);
  await expect.poll(() => document.activeElement).toBe(document.body);
  await screen.rerender(<NablaPage voice={voice} phase="idle" />);
  await expect.element(message).toHaveFocus();

  await screen.rerender(<NablaPage voice={voice} phase="recording" />);
  await search.click();
  using _timers = fakeTimers();
  await screen.rerender(<NablaPage voice={voice} phase="idle" />);
  await act(() => vi.advanceTimersToNextFrame());
  expect(document.activeElement).toBe(search.element());
});

it("asked for quiet, stops listening but not the words it already writes down", async () => {
  const voice = makeVoice();
  await using screen = await render(<NablaPage voice={voice} phase="idle" />);
  for (const phase of ["idle", "transcribing", "post-processing", "error"] as const) {
    await screen.rerender(<NablaPage voice={voice} phase={phase} />);
    await act(requestHush);
  }
  expect(voice.cancel).not.toHaveBeenCalled();
  for (const phase of ["preparing", "recording"] as const) {
    await screen.rerender(<NablaPage voice={voice} phase={phase} />);
    await act(requestHush);
  }
  expect(voice.cancel).toHaveBeenCalledTimes(2);
});
