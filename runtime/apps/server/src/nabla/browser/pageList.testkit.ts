import type { PageItem, PageLine, PagePart } from "./pageLines.ts";
import type { PageList } from "./pageList.ts";
import { numberLines } from "./pageNumbers.ts";

export const item = (ref: string, name: string, more: Partial<PageItem> = {}): PageItem => ({
  role: "button",
  name,
  value: "",
  states: [],
  options: [],
  hint: "",
  url: undefined,
  ref,
  box: undefined,
  ...more,
});
export const text = (words: string): PagePart => ({ text: words, image: false, ref: undefined });
export const line = (parts: ReadonlyArray<PagePart>, more: Partial<PageLine> = {}): PageLine => ({
  depth: 0,
  kind: "",
  title: "",
  inDialog: false,
  parts,
  ...more,
});

/** Reads one page after another, as an agent's calls do. */
export const makeReader = () => {
  let last = 0;
  let list: PageList = [];
  return (...lines: ReadonlyArray<PageLine>) => {
    list = numberLines(list, lines, () => ++last);
    return list;
  };
};
