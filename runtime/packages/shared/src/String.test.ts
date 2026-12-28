import { describe, expect, it } from "vite-plus/test";

import { replaceDelimitedText, truncate } from "./String.ts";

it("skips closed comments once and preserves unfinished comment text", () => {
  const tail = "<!--".repeat(20_000);
  expect(replaceDelimitedText("a<!-- 1 -->b<!-- 2 -->" + tail, "<!--", "-->")).toBe("ab" + tail);
  expect(replaceDelimitedText("a()b(c)d", "(", ")", " ")).toBe("a b d");
});

describe("truncate", () => {
  it("cuts by Unicode code point so emoji stay whole", () => {
    expect(truncate("👍👍👍", 5)).toBe("👍👍👍");
    expect(truncate("👍👍👍👍", 3)).toBe("👍👍👍...");
  });

  it("trims before measuring", () => {
    expect(truncate("  hello  ", 5)).toBe("hello");
  });
});
