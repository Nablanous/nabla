import type { VoiceInputState } from "@nabla-engine/client-runtime/voice-input";
import { useEffect, useEffectEvent } from "react";

import { readNablaHost } from "./native/host";

/** Whether this page is Nabla's quick window (D841): one conversation, without the thread list. */
export function inQuickWindow(): boolean {
  return readNablaHost()?.quick === true;
}

const TALK_EVENT = "nabla-engine:talk";

/**
 * Asks the chat on screen to listen, or to send what it has heard (the handle's `talk`). False when
 * it cannot: voice input is not set up, or the chat waits for an answer it takes no words for.
 */
export function requestTalk(): boolean {
  return !window.dispatchEvent(new Event(TALK_EVENT, { cancelable: true }));
}

/** Talk with one key, also while the agent works: the first press listens, the next one sends. */
export function useTalkKey(input: {
  /** False where this chat takes no words now, and for a chat beside the one in use. */
  readonly enabled: boolean;
  readonly speech: {
    readonly available: boolean;
    readonly state: VoiceInputState;
    readonly start: () => Promise<void>;
  };
  /** Sends the message; while the chat listens it first waits for the words. */
  readonly send: () => void;
}): void {
  const { speech, send } = input;
  const enabled = input.enabled && speech.available;
  const onTalk = useEffectEvent((event: Event) => {
    event.preventDefault();
    const { phase } = speech.state;
    if (phase === "recording") send();
    else if (phase === "idle" || phase === "error") void speech.start();
  });
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- window listener for the key the desktop app reports
  useEffect(() => {
    if (!enabled) return;
    const talk = (event: Event) => onTalk(event);
    window.addEventListener(TALK_EVENT, talk);
    return () => window.removeEventListener(TALK_EVENT, talk);
  }, [enabled]);
}
