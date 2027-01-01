import {
  CHAT_MARKDOWN_REHYPE_PLUGINS,
  CHAT_MARKDOWN_REMARK_PLUGINS,
  CHAT_MARKDOWN_REMARK_PLUGINS_WITH_BREAKS,
  CHAT_USER_MARKDOWN_REMARK_PLUGINS,
} from "@nabla-engine/shared/markdownPipeline";
import { renderToStaticMarkup } from "react-dom/server";
import ReactMarkdown from "react-markdown";
import { describe, expect, it } from "vite-plus/test";

import { createIncrementalMarkdownPlugin } from "../../markdown-incremental";
import { createMarkdownRenderer } from "./markdownRenderer";

// Visible in the markup, so every URL attribute must pass through it.
const urlTransform = (url: string) => `${url}#seen`;

describe("createMarkdownRenderer", () => {
  const render = createMarkdownRenderer({
    remarkPlugins: CHAT_MARKDOWN_REMARK_PLUGINS,
    rehypePlugins: CHAT_MARKDOWN_REHYPE_PLUGINS,
    components: {},
    urlTransform,
  });

  it.each([
    ["document", CHAT_MARKDOWN_REMARK_PLUGINS],
    ["reply", CHAT_MARKDOWN_REMARK_PLUGINS_WITH_BREAKS],
    ["user", [...CHAT_MARKDOWN_REMARK_PLUGINS_WITH_BREAKS, ...CHAT_USER_MARKDOWN_REMARK_PLUGINS]],
  ] as const)("closes emphasis before Korean particles in a %s", (_, remarkPlugins) => {
    const renderMessage = createMarkdownRenderer({
      remarkPlugins: [...remarkPlugins],
      rehypePlugins: CHAT_MARKDOWN_REHYPE_PLUGINS,
      components: {},
      urlTransform,
    });
    const html = (text: string) => renderToStaticMarkup(renderMessage(text));
    expect(html('**"네가 해"**라고만 하세요')).toBe(
      "<p><strong>&quot;네가 해&quot;</strong>라고만 하세요</p>",
    );
    expect(html("**“네가 해”**라고만")).toContain("<strong>“네가 해”</strong>라고만");
    expect(html("**저장(Save)**을 누르세요")).toContain("<strong>저장(Save)</strong>을");
    expect(html("**끝났습니다.**라고 나옵니다")).toContain("<strong>끝났습니다.</strong>라고");
    expect(html("**`코드`**를 봅니다")).toMatch(/<strong><code[^>]*>코드<\/code><\/strong>를/);
    expect(html("**[링크](https://a.b)**를")).toContain("링크</a></strong>를");
    expect(html('*"기울임"*은')).toContain("<em>&quot;기울임&quot;</em>은");
    expect(html("**Save.**then")).toBe("<p>**Save.**then</p>");
    expect(html("`**저장(Save)**을`")).toContain("**저장(Save)**을</code>");
  });

  it.each([
    '# Title\n\nText with `code`, **bold**, [a link](https://example.com "t") and https://bare.example.com.',
    "![shot](./shot.png) and [file](file:///C:/repo/a.ts) and [bad](javascript:alert(1))",
    "<details><summary>More</summary>\n\nHidden <b>bold</b> <script>x()</script>\n\n</details>",
    "| a | b |\n| - | - |\n| <br> | [x](#frag) |\n\n- [ ] task\n- [x] done",
    '```ts title="a.ts"\nconst a = 1;\n```\n\n> [!WARNING]\n> careful <a>bare</a>',
    "Footnote[^1] and ~~strike~~\n\n[^1]: the note",
    // Each GFM construct the parser skips when its text cannot match, next to one that can.
    "Mail me@example.com, see www.example.com and HTTPS://example.com/a, not [x](https://y.z).",
    "a.b-c_d+e@x.io and @user\n\n`me@x.io` <me@x.io>",
    "A table without pipes\n:--",
    "> | quoted |\n> | - |\n> | body |\n\n- [ ] open\n- [X] done",
    "Escaped www\\.example.com and me&#64;example.com",
    "\ufeffA byte order mark\n\n| a |\n| - |\n| b |",
    "> - | a |\r\n>   | - |\r\n>   | me@x.io |\r\n\n-\t[ ] tab\n\n  ~~lazy~~",
  ])("renders what react-markdown renders: %j", (source) => {
    const expected = renderToStaticMarkup(
      <ReactMarkdown
        remarkPlugins={CHAT_MARKDOWN_REMARK_PLUGINS}
        rehypePlugins={CHAT_MARKDOWN_REHYPE_PLUGINS}
        urlTransform={urlTransform}
      >
        {source}
      </ReactMarkdown>,
    );
    const element = render(source);
    expect(renderToStaticMarkup(element)).toBe(expected);
    render.remember(source, element);
    expect(render(source)).toBe(element);
  });

  it("renders what react-markdown renders while a reply streams through the incremental parser", () => {
    const reply =
      "```ts\nconst a = 1;\n```\n\n| a | b |\n| - | - |\n| me@x.io | www.x.io |\n\nDone ~~now~~.";
    // As ChatMarkdown streams: one incremental plugin for the reply, a fresh renderer per update.
    const incremental = createIncrementalMarkdownPlugin();
    for (let end = 1; end <= reply.length; end++) {
      const source = reply.slice(0, end);
      const streamed = createMarkdownRenderer({
        remarkPlugins: [...CHAT_MARKDOWN_REMARK_PLUGINS, incremental],
        rehypePlugins: CHAT_MARKDOWN_REHYPE_PLUGINS,
        components: {},
        urlTransform,
      })(source);
      expect(renderToStaticMarkup(streamed)).toBe(
        renderToStaticMarkup(
          <ReactMarkdown
            remarkPlugins={CHAT_MARKDOWN_REMARK_PLUGINS}
            rehypePlugins={CHAT_MARKDOWN_REHYPE_PLUGINS}
            urlTransform={urlTransform}
          >
            {source}
          </ReactMarkdown>,
        ),
      );
    }
  });

  it("keeps cached messages when one far larger than the cache is rendered", () => {
    const element = render("Kept *message*");
    render.remember("Kept *message*", element);
    const large = "x".repeat(600_000);
    render.remember(large, render(large));
    expect(render("Kept *message*")).toBe(element);
  });
});
