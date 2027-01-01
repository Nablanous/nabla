import { useAtomValue } from "@effect/atom-react";
import { Atom } from "effect/reactivity";
import { useEffect, useImperativeHandle, useState, type Ref } from "react";

import { Kbd } from "../components/ui/kbd";
import { useMediaQuery } from "../hooks/useMediaQuery";
import { allReachableShellsLiveAtom } from "../state/shell";
import { environmentThreadShells } from "../state/threads";
import { canOfferFirstPrompt, isNewChatUser, rotateFirstPrompts } from "./firstScreenPrompts.logic";
import { inQuickWindow } from "./quickWindow";
import "./firstScreenPrompt.css";

const prompts = [
  "Make an agent that reviews my code",
  "Build a team that researches a topic and writes a report",
  "Make an agent that tests my app the way a user would",
  "Every morning, tell me what changed in my project",
] as const;

// Subscribe only eligible drafts, and only to changes in the answer, not every sidebar update.
const newChatUser = Atom.make((get) => {
  const ready = get(allReachableShellsLiveAtom);
  return isNewChatUser(ready, ready ? get(environmentThreadShells.threadShellsAtom) : []);
});
const disabled = Atom.make(false);

export function useFirstScreenPrompt(input: Parameters<typeof canOfferFirstPrompt>[0]) {
  return useAtomValue(canOfferFirstPrompt(input) && !inQuickWindow() ? newChatUser : disabled);
}

/** Only this placeholder ticks. The command handler reads exactly the text on screen. */
export function FirstScreenPrompt({
  ref,
  onAccept,
}: {
  readonly ref: Ref<string>;
  readonly onAccept: (text: string) => void;
}) {
  const reduced = useMediaQuery("(prefers-reduced-motion: reduce)");
  const fine = useMediaQuery("(any-pointer: fine)");
  const [index, setIndex] = useState(0);
  const text = prompts[reduced ? 0 : index] ?? prompts[0];
  useImperativeHandle(ref, () => text, [text]);

  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- keep the rotation timer in sync with page visibility and motion preferences
  useEffect(() => {
    let timer: number | undefined;
    const sync = () => {
      window.clearInterval(timer);
      if (rotateFirstPrompts(reduced, document.visibilityState)) {
        timer = window.setInterval(() => setIndex((i) => (i + 1) % prompts.length), 5000);
      }
    };
    sync();
    document.addEventListener("visibilitychange", sync);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", sync);
    };
  }, [reduced]);

  return (
    <>
      <span key={text} aria-hidden="true" data-nabla-first-prompt="">
        {text}
      </span>
      <button
        type="button"
        aria-label="Use suggestion"
        className="pointer-events-auto relative ml-2 inline-flex cursor-pointer items-center rounded align-[1px] before:absolute before:-inset-y-1 before:inset-x-0 hover:bg-accent"
        onPointerDown={(event) => event.preventDefault()}
        onClick={() => onAccept(text)}
      >
        <Kbd variant="outline">{fine ? "⇥ Tab" : "Use"}</Kbd>
      </button>
    </>
  );
}
