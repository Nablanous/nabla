import type { VoiceInputState } from "@nabla-engine/client-runtime/voice-input";
import { useEffect, useEffectEvent, useRef } from "react";

import { isRuntimeInputEvent } from "./native/mode";

const HUSH_EVENT = "nabla-engine:hush";

/** Ends listening everywhere on the page and drops what was heard (the handle's `hush`). */
export function requestHush(): void {
  window.dispatchEvent(new Event(HUSH_EVENT));
}

/**
 * Ends this field's listening when Nabla asks for quiet. Nabla keeps the chat mounted while another
 * of its tabs is open, so without this the microphone would stay on with nothing on screen to say
 * so. Words that are already being written down still reach the message: the microphone is off by
 * then, and the person may have sent them.
 */
export function useHush(speech: {
  readonly state: VoiceInputState;
  readonly cancel: () => void;
}): void {
  const onHush = useEffectEvent(() => {
    const { phase } = speech.state;
    if (phase === "preparing" || phase === "recording") speech.cancel();
  });
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- window listener for the quiet Nabla asks for
  useEffect(() => {
    const hush = () => onHush();
    window.addEventListener(HUSH_EVENT, hush);
    return () => window.removeEventListener(HUSH_EVENT, hush);
  }, []);
}

/** Whether any of the runtime's views is drawn: behind Nabla's other tabs the chat is not. */
function runtimeIsDrawn(): boolean {
  return [...document.querySelectorAll("[data-nabla-runtime]")].some(
    (view) => view.getClientRects().length > 0,
  );
}

/**
 * Whether a key may be the dictation's. A field is frozen while it listens, so nothing has focus and
 * a key pressed then (Escape, Enter, the shortcut again) arrives at the page's body, which in
 * Nabla's page is otherwise Nabla's.
 */
export function isDictationKey(event: Pick<Event, "target">, listening: boolean): boolean {
  if (isRuntimeInputEvent(event)) return true;
  return listening && event.target === document.body && runtimeIsDrawn();
}

/**
 * Puts the caret back in a field once dictation no longer freezes it. Upstream does so only when
 * words were added; after a cancelled dictation the next key went nowhere. Focus the person moved
 * meanwhile stays where it is, and a touch screen does not open its keyboard.
 */
export function useCaretAfterDictation(frozen: boolean, focus: () => void): void {
  const wasFrozen = useRef(false);
  const giveBack = useEffectEvent(() => {
    const active = document.activeElement;
    if (active === null || active === document.body) focus();
  });
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- moves focus after the field that lost it to dictation takes text again
  useEffect(() => {
    const thawed = wasFrozen.current && !frozen;
    wasFrozen.current = frozen;
    if (!thawed || window.matchMedia("(pointer: coarse)").matches) return;
    const frame = window.requestAnimationFrame(() => giveBack());
    return () => window.cancelAnimationFrame(frame);
  }, [frozen]);
}
