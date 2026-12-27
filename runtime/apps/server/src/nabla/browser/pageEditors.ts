import type { Page } from "playwright-core";

import { targetLocator } from "../../preview/ServerBrowserPage.ts";

interface TextNode {
  readonly nodeType: number;
  readonly textContent: string | null;
}
interface Editor {
  readonly isContentEditable?: boolean;
  readonly childNodes: ArrayLike<TextNode>;
}

// Both run in the page, so they must not reference module scope.
const holdsText = (editors: ReadonlyArray<Editor>) =>
  editors.some((editor) =>
    Array.from(editor.childNodes).some(
      ({ nodeType, textContent }) => nodeType === 3 && (textContent ?? "").trim() !== "",
    ),
  );
const textIn = (editor: Editor) =>
  editor.isContentEditable === true
    ? Array.from(editor.childNodes)
        .filter(({ nodeType }) => nodeType === 3)
        .map(({ textContent }) => textContent ?? "")
        .join(" ")
        .trim()
    : "";

const EDITORS = '[contenteditable]:not([contenteditable="false"])[role="textbox"]';
const MAX_EDITORS = 20;
const TIMEOUT_MS = 500;
const TEXTBOX = /^( *- textbox\b.*\[ref=([^\]\s]+)\].*?)(:?)$/u;

/**
 * Playwright's tree leaves out text that stands right inside an editable textbox, such as the body
 * of a mail. An agent would take what it typed for lost, and type it again.
 */
export const withEditorText = async (page: Page, tree: string): Promise<string> => {
  if (!(await page.locator(EDITORS).evaluateAll(holdsText))) return tree;
  let left = MAX_EDITORS;
  const lines = await Promise.all(
    tree.split("\n").map(async (line) => {
      const [, head, ref, colon] = TEXTBOX.exec(line) ?? [];
      if (head === undefined || ref === undefined || left === 0) return line;
      left -= 1;
      const text = await targetLocator(page, { locator: `aria-ref=${ref}` })!
        .evaluate(textIn, undefined, { timeout: TIMEOUT_MS })
        .catch(() => "");
      if (text === "") return line;
      const value = JSON.stringify(text);
      const indent = " ".repeat(line.indexOf("-") + 2);
      return colon === "" ? `${head}: ${value}` : `${line}\n${indent}- text: ${value}`;
    }),
  );
  return lines.join("\n");
};
