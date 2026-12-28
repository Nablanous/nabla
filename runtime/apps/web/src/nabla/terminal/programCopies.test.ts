import { afterEach, describe, expect, it, vi } from "vite-plus/test";

import { copyForProgram, ProgramCopies } from "./programCopies";

const toasts = vi.hoisted(() => ({ add: vi.fn((_toast: unknown) => "toast"), close: vi.fn() }));
vi.mock("~/components/ui/toast", () => ({ toastManager: toasts }));

const encoded = (text: string) => Buffer.from(text, "utf8").toString("base64");
const osc = (text: string, where = "c", end = "\x07") => `\x1b]52;${where};${encoded(text)}${end}`;

const reading = () => {
  const copied: Array<string> = [];
  return { copied, copies: new ProgramCopies((text) => copied.push(text)) };
};

describe("ProgramCopies", () => {
  it("reads what a program copies, in any language and however it is cut", () => {
    const { copied, copies } = reading();
    const output = `$ yank\r\n${osc("hello")}\x1b[31mred${osc("한글 👋", "", "\x1b\\")}${osc("both", "pc")}`;
    copies.read(output);
    for (const piece of output) copies.read(piece);
    expect(copied).toEqual(["hello", "한글 👋", "both", "hello", "한글 👋", "both"]);
  });

  it("never answers a question, and passes over what is no copy", () => {
    const { copied, copies } = reading();
    copies.read("\x1b]52;c;?\x07");
    copies.read("\x1b]52;c;\x07");
    copies.read("\x1b]52;0;aGVsbG8=\x07");
    copies.read("\x1b]52;c;not base64!\x07");
    copies.read("\x1b]52;c;/w==\x07");
    copies.read("\x1b]0;a title\x07\x1b]8;;https://example.com\x07");
    for (const broken of ["\x18", "\x1a", "\x1b[0m"])
      copies.read(`\x1b]52;c;aGVsbG8=${broken}\x07`);
    expect(copied).toEqual([]);
    copies.read(osc("after them"));
    expect(copied).toEqual(["after them"]);
  });

  // One pattern for the letters takes the square of their number: this ran half a minute, not at once.
  it("reads a long row of place letters once", () => {
    const { copied, copies } = reading();
    copies.read(osc("no such place", `${"c".repeat(300_000)}x`));
    copies.read(osc("no place", "0".repeat(300_000)));
    copies.read(osc("hello", "c".repeat(300_000)));
    expect(copied).toEqual(["hello"]);
  });

  it("drops one that never ends, and starts anew after a reset", () => {
    const { copied, copies } = reading();
    copies.read("\x1b]52;c;");
    for (let index = 0; index < 20; index += 1) copies.read("A".repeat(64 * 1024));
    copies.read("\x07");
    copies.read(`\x1b]52;c;${encoded("history")}`);
    copies.reset();
    copies.read("\x07");
    expect(copied).toEqual([]);
    copies.read(osc("live"));
    expect(copied).toEqual(["live"]);
  });
});

describe("copyForProgram", () => {
  const stage = (active: boolean | undefined, focused: boolean, writeText: () => Promise<void>) => {
    const write = vi.fn(writeText);
    vi.stubGlobal("window", {});
    vi.stubGlobal("document", { hasFocus: () => focused });
    vi.stubGlobal("navigator", {
      clipboard: { writeText: write },
      ...(active === undefined ? {} : { userActivation: { isActive: active } }),
    });
    return write;
  };
  afterEach(() => {
    vi.unstubAllGlobals();
    toasts.add.mockClear();
  });

  it("copies only right after a press in this window", async () => {
    const written = async () => {};
    const quiet = stage(false, true, written);
    await copyForProgram("nobody pressed");
    expect(quiet).not.toHaveBeenCalled();
    const elsewhere = stage(true, false, written);
    await copyForProgram("another window has the focus");
    expect(elsewhere).not.toHaveBeenCalled();
    const pressed = stage(true, true, written);
    await copyForProgram("yanked");
    expect(pressed).toHaveBeenCalledWith("yanked");
    expect(toasts.add).not.toHaveBeenCalled();
  });

  it("offers a button when the browser refuses", async () => {
    const write = stage(undefined, true, async () => {
      throw new Error("NotAllowedError");
    });
    await copyForProgram("yanked");
    expect(toasts.add).toHaveBeenCalledOnce();
    const [toast] = toasts.add.mock.calls[0]! as unknown as [
      { title: string; actionProps: { onClick: () => void } },
    ];
    expect(toast.title).toBe("The terminal copied text");
    write.mockResolvedValue(undefined);
    toast.actionProps.onClick();
    expect(write).toHaveBeenLastCalledWith("yanked");
  });
});
