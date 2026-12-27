import { expect, it } from "vite-plus/test";

import { PAINTED_HIGHLIGHTS_ATTRIBUTE } from "./paintedHighlights";
import { NABLA_LOOK_ATTRIBUTE, setNablaLook } from "./nablaLook";

const FIND = "nabla-engine-thread-find";
const painted = () => document.documentElement.getAttribute(PAINTED_HIGHLIGHTS_ATTRIBUTE);

it("names the painted highlights on the page, and Find's rule applies only then", async () => {
  await using cleanup = new AsyncDisposableStack();
  const text = document.createElement("p");
  text.textContent = "nozzle";
  document.body.append(text);
  const range = new Range();
  range.selectNodeContents(text);
  cleanup.defer(() => {
    CSS.highlights.clear();
    text.remove();
    document.documentElement.removeAttribute(NABLA_LOOK_ATTRIBUTE);
  });
  const tint = () => getComputedStyle(text, `::highlight(${FIND})`).backgroundColor;

  CSS.highlights.set("before-the-look", new Highlight(range));
  setNablaLook(true);
  expect(painted()).toBe("before-the-look");
  const unpainted = tint();

  CSS.highlights.set(FIND, new Highlight(range));
  expect(painted()).toBe(`before-the-look ${FIND}`);
  expect(tint()).not.toBe(unpainted);

  expect(CSS.highlights.delete(FIND)).toBe(true);
  expect(CSS.highlights.delete(FIND)).toBe(false);
  expect(painted()).toBe("before-the-look");
  expect(tint()).toBe(unpainted);

  CSS.highlights.clear();
  expect(painted()).toBe(null);
});
