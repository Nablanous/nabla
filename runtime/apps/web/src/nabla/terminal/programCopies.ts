import { toastManager } from "~/components/ui/toast";
import { writeTextToClipboard } from "~/hooks/useCopyToClipboard";

/*
 * A program in a terminal copies by printing OSC 52: tmux, Vim and most agents do, over SSH and in
 * WSL, where they have no clipboard of their own. Ghostty's parser has no callback for it, so the
 * sequence is read here from the text the parser gets. A program that asks what is on the
 * clipboard (`?`) gets no answer.
 */

const START = "\x1b]52;";
/** BEL and ST end a sequence. CAN, SUB and any other escape break it off. */
const END = /[\x07\x18\x1a\x1b]/g;
/** About 768 KiB of text. A longer one is dropped, so that a broken stream does not pile up. */
const LONGEST = 1024 * 1024;
const utf8 = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });

/** What `52;<where>;<base64>` puts on the clipboard. X11 has three places for it, a browser one. */
const copiedText = (body: string): string | undefined => {
  const [where = "", encoded = ""] = body.split(";", 2);
  // Two looks read each letter once. One pattern for both takes the square of their number, and a
  // program that prints a long row of them would stop the window.
  if (/[^cpqs0-7]/.test(where) || (where !== "" && !/[cpqs]/.test(where))) return undefined;
  if (encoded === "" || encoded === "?") return undefined;
  try {
    return utf8.decode(Uint8Array.from(atob(encoded), (byte) => byte.charCodeAt(0))) || undefined;
  } catch {
    return undefined;
  }
};

/** Finds what a program copies in its output, however that is cut into pieces. */
export class ProgramCopies {
  /** The part of a sequence that has come so far. */
  private open = "";
  private readonly onCopy: (text: string) => void;

  constructor(onCopy: (text: string) => void) {
    this.onCopy = onCopy;
  }

  /** What follows is no longer the same output. */
  reset(): void {
    this.open = "";
  }

  read(output: string): void {
    const text = this.open + output;
    this.open = "";
    let from = 0;
    while (true) {
      const start = text.indexOf(START, from);
      if (start < 0) break;
      const body = start + START.length;
      END.lastIndex = body;
      const end = END.exec(text)?.index;
      // An escape at the very end may be the first half of ST.
      if (end === undefined || (text[end] === "\x1b" && end + 1 === text.length)) {
        if (text.length - start <= LONGEST) this.open = text.slice(start);
        return;
      }
      const ended = text[end] === "\x07" || text.startsWith("\x1b\\", end);
      const copied = ended && end - body <= LONGEST ? copiedText(text.slice(body, end)) : undefined;
      if (copied !== undefined) this.onCopy(copied);
      from = end;
    }
    // The next piece may go on with a start that this one cut off.
    const last = text.lastIndexOf("\x1b");
    if (last >= from && START.startsWith(text.slice(last))) this.open = text.slice(last);
  }
}

/**
 * Puts it on the clipboard of the person who has just pressed something in this window, as their
 * browser lets a page do. Output that comes by itself, such as an agent's, changes nothing there.
 */
export const copyForProgram = async (text: string): Promise<void> => {
  if (!document.hasFocus() || navigator.userActivation?.isActive === false) return;
  try {
    await writeTextToClipboard(text, "terminal output");
  } catch {
    const id = toastManager.add({
      type: "info",
      title: "The terminal copied text",
      actionProps: {
        children: "Copy",
        onClick: () => {
          toastManager.close(id);
          void writeTextToClipboard(text, "terminal output").catch(() => undefined);
        },
      },
    });
  }
};
