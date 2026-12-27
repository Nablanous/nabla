import type { VoiceInputState } from "@nabla-engine/client-runtime/voice-input";
import { expect, it, vi } from "vite-plus/test";

vi.hoisted(() => vi.stubEnv("VITE_NABLA_NATIVE", "true"));

import { makeTestNablaHost } from "../../test/nablaHost";
import { act, render } from "../../test/render";
import { setNablaHost } from "./native/host";
import { isRuntimeInputEvent } from "./native/mode";
import { inQuickWindow, requestTalk, useTalkKey } from "./quickWindow";

const makeVoice = () => ({ start: vi.fn(async () => {}), send: vi.fn() });

function Composer(props: {
  readonly voice: ReturnType<typeof makeVoice>;
  readonly phase: VoiceInputState["phase"];
  readonly available?: boolean;
  readonly enabled?: boolean;
}) {
  const { start, send } = props.voice;
  useTalkKey({
    enabled: props.enabled ?? true,
    speech: {
      available: props.available ?? true,
      state: { phase: props.phase, error: null, errorAction: null },
      start,
    },
    send,
  });
  return null;
}

it("listens at the first press and sends at the next", async () => {
  const voice = makeVoice();
  await using screen = await render(<Composer voice={voice} phase="idle" />);
  expect(await act(requestTalk)).toBe(true);
  expect(voice.start).toHaveBeenCalledOnce();
  expect(voice.send).not.toHaveBeenCalled();
  await screen.rerender(<Composer voice={voice} phase="recording" />);
  expect(await act(requestTalk)).toBe(true);
  expect(voice.send).toHaveBeenCalledOnce();
  await screen.rerender(<Composer voice={voice} phase="error" />);
  expect(await act(requestTalk)).toBe(true);
  expect(voice.start).toHaveBeenCalledTimes(2);
});

it("leaves words that are still being written alone", async () => {
  const voice = makeVoice();
  await using screen = await render(<Composer voice={voice} phase="preparing" />);
  expect(await act(requestTalk)).toBe(true);
  await screen.rerender(<Composer voice={voice} phase="transcribing" />);
  expect(await act(requestTalk)).toBe(true);
  expect(voice.start).not.toHaveBeenCalled();
  expect(voice.send).not.toHaveBeenCalled();
});

it("says so when it cannot listen: without a microphone, or for a chat beside this one", async () => {
  const voice = makeVoice();
  await using screen = await render(<Composer voice={voice} phase="idle" available={false} />);
  expect(await act(requestTalk)).toBe(false);
  await screen.rerender(<Composer voice={voice} phase="idle" enabled={false} />);
  expect(await act(requestTalk)).toBe(false);
  expect(voice.start).not.toHaveBeenCalled();
});

it("takes a key pressed with nothing focused for the chat's only in the quick window", () => {
  using _host = { [Symbol.dispose]: () => setNablaHost(null) };
  setNablaHost(makeTestNablaHost());
  expect(inQuickWindow()).toBe(false);
  expect(isRuntimeInputEvent({ target: document.body })).toBe(false);
  setNablaHost(makeTestNablaHost({ quick: true }));
  expect(inQuickWindow()).toBe(true);
  expect(isRuntimeInputEvent({ target: document.body })).toBe(true);
  expect(isRuntimeInputEvent({ target: document.createElement("button") })).toBe(false);
});
