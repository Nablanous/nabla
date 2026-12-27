import { assert, it } from "@effect/vitest";

import { pageLines } from "./pageLines.ts";
import { listPage } from "./pageList.ts";
import { numberLines } from "./pageNumbers.ts";
import { readPageTree } from "./pageTree.ts";

/** The listing an agent gets for a page of which the browser gave this tree. */
const listing = (tree: string) => {
  let last = 0;
  return listPage(numberLines([], pageLines(readPageTree(tree)), () => ++last));
};

it("writes a page as its lines, with a number on what can be used", () => {
  // As Playwright gave it for a page with the usual kinds of content.
  const tree = String.raw`
- generic [active] [ref=e1] [box=8,8,1264,750]:
  - link "Skip to content" [ref=e2] [cursor=pointer] [box=-9999,8,93,16]:
    - /url: "#main"
  - banner [ref=e3] [box=8,8,1264,32]:
    - link "Tea house" [ref=e4] [cursor=pointer] [box=8,8,65,16]:
      - /url: /
    - navigation "Pages" [ref=e5] [box=8,24,1264,16]:
      - link "Teas" [ref=e6] [cursor=pointer] [box=8,24,30,16]:
        - /url: /teas
      - link "About \"us\"" [ref=e7] [cursor=pointer] [box=41,24,65,16]:
        - /url: /about
  - main [ref=e8] [box=8,59,1264,618]:
    - heading [level=1] [ref=e9] [box=8,59,1264,32]:
      - text: Our
      - emphasis [ref=e10] [box=66,59,58,31]: best
      - text: teas
    - paragraph [ref=e11] [box=8,110,1264,16]:
      - text: Picked by hand in
      - link "Uji" [ref=e12] [cursor=pointer] [box=122,110,16,16]:
        - /url: /uji
      - text: ", a town near Kyoto. Read"
      - link "how we work" [ref=e13] [cursor=pointer] [box=308,110,81,16]:
        - /url: /how
      - text: .
    - generic [ref=e14] [cursor=pointer] [box=8,140,310,113]:
      - heading "Sencha" [level=3] [ref=e15] [box=13,161,300,19]
      - paragraph [ref=e16] [box=13,196,300,16]: Fresh and grassy
      - button "Add" [ref=e17] [box=13,226,40,21]
    - link [ref=e18] [cursor=pointer] [box=8,252,1264,84]:
      - /url: /gyokuro
      - img "Gyokuro" [ref=e19] [box=8,252,69,16]
      - heading "Gyokuro" [level=3] [ref=e20] [box=8,285,1264,19]
      - text: 42 €
    - table [ref=e21] [box=8,336,152,90]:
      - rowgroup [ref=e22] [box=10,338,148,86]:
        - row [ref=e23] [box=10,338,148,24]:
          - columnheader "Tea" [ref=e24] [box=10,338,55,24]
          - columnheader "Price" [ref=e25] [box=67,338,42,24]
        - row [ref=e27] [box=10,364,148,29]:
          - cell "Oolong" [ref=e28] [box=10,364,55,29]
          - cell "9 €" [ref=e29] [box=67,364,42,29]
          - cell [ref=e30] [box=111,364,47,29]:
            - button "Buy" [ref=e31] [box=115,368,39,21]
        - row [ref=e32] [box=10,395,148,29]:
          - cell "Hojicha" [ref=e33] [box=10,395,55,29]
          - cell "7 €" [ref=e34] [box=67,395,42,29]
          - cell [ref=e35] [box=111,395,47,29]:
            - button "Buy" [disabled] [ref=e36] [box=115,399,39,21]
    - generic [ref=e37] [box=8,426,1264,205]:
      - generic [ref=e38] [box=8,426,1264,21]:
        - text: Name
        - textbox "Name" [ref=e39] [box=49,426,177,21]
      - generic [ref=e40] [box=8,447,1264,16]: Mail
      - textbox "Mail" [ref=e41] [box=8,463,177,21]:
        - /placeholder: you@example.com
      - generic [ref=e42] [box=8,484,1264,16]: Region
      - combobox "Region" [ref=e43] [box=8,500,57,19]:
        - option "Seoul" [box=0,0,0,0]
        - option "Jeju" [selected] [box=0,0,0,0]
      - group "Notify me by" [ref=e44] [box=10,519,1260,70]:
        - generic [ref=e46] [box=23,540,1235,19]:
          - radio "Text" [ref=e47] [box=28,543,13,13]
          - text: Text
        - generic [ref=e48] [box=23,559,1235,19]:
          - radio "Mail" [checked] [ref=e49] [box=28,562,13,13]
          - text: Mail
      - textbox "Wish" [ref=e50] [box=8,589,168,36]: No sugar
      - button "Send" [ref=e51] [box=176,610,47,21]
    - list [ref=e52] [box=8,645,1264,32]:
      - listitem [ref=e53] [box=48,645,1224,16]: First thing
      - listitem [ref=e54] [box=48,661,1224,16]:
        - text: "Second:"
        - link "two" [ref=e55] [cursor=pointer] [box=103,661,22,16]:
          - /url: /2
  - dialog "Cookies" [ref=e56] [box=8,691,1264,51]:
    - paragraph [ref=e57] [box=8,691,1264,16]: We use cookies.
    - button "Accept" [ref=e58] [box=8,721,57,21]
    - button "Refuse" [ref=e59] [box=65,721,58,21]
  - contentinfo [ref=e60] [box=8,742,1264,16]: © Tea house`;
  assert.strictEqual(
    listing(tree),
    `header:
 [1 Tea house]
 nav Pages: [2 Teas] [3 About "us"]
main:
h1 Our best teas
Picked by hand in [4 Uji] , a town near Kyoto. Read [5 how we work] .
[6]
h3 Sencha
Fresh and grassy
[7 button Add] [8 Gyokuro 42 €]
Tea | Price
Oolong | 9 € | [9 button Buy]
Hojicha | 7 € | [10 button Buy (disabled)]
[11 textbox Name]
[12 textbox Mail (such as you@example.com)]
[13 combobox Region = Jeju (of Seoul, Jeju)]
Notify me by: [14 radio Text] [15 radio Mail (checked)]
[16 textbox Wish = No sugar] [17 button Send]
First thing
Second: [18 two]
dialog Cookies:
 We use cookies.
 [19 button Accept] [20 button Refuse]
footer: © Tea house`,
  );
});

it("reads names and texts however the browser had to quote them", () => {
  assert.deepStrictEqual(
    readPageTree(
      [
        `- 'button "Say: \\"it''s\\"" [ref=e1]'`,
        '- textbox "Line" [ref=e2]: "one\\n two\\u00e9 \\x41\\\\"',
        '- checkbox "All" [checked=mixed] [ref=e3]',
        "- ??? not a line of the tree",
        "  - text: left out with it",
        "- text: '  '",
      ].join("\n"),
    ).map(({ name, role, states, text }) => ({ role, name, text, states })),
    [
      { role: "button", name: `Say: "it's"`, text: "", states: [] },
      { role: "textbox", name: "Line", text: "one twoé A\\", states: [] },
      { role: "checkbox", name: "All", text: "", states: ["mixed"] },
      { role: "text", name: "", text: "' '", states: [] },
    ],
  );
});

it("says what a thing is that has no words of its own", () => {
  assert.strictEqual(
    listing(`
- link [ref=e1] [box=0,0,20,20]:
  - /url: /cart?from=top
- generic [ref=e2] [cursor=pointer] [box=0,50,300,20]: Show more
- button [ref=e3] [box=0,100,20,20]
- button "Hidden by a cover" [box=0,150,20,20]
- generic "Totals" [ref=e4] [box=0,200,300,20]: 12 €`),
    `[1 → /cart] [2 Show more] [3 button]
button Hidden by a cover
Totals: 12 €`,
  );
});

it("keeps apart what a table only places, and joins what one line of the screen shows", () => {
  assert.strictEqual(
    listing(`
- table [ref=e1] [box=0,0,900,300]:
  - row [ref=e2] [box=0,0,900,300]:
    - cell [ref=e3] [box=0,0,200,300]:
      - heading "Menu" [level=2] [ref=e4] [box=0,0,200,30]
    - cell [ref=e5] [box=200,0,700,300]:
      - paragraph [ref=e6] [box=200,0,700,20]: Welcome
- main [ref=e7] [box=0,400,900,100]:
  - generic [ref=e8] [box=0,400,900,20]:
    - generic [ref=e9] [box=0,400,100,20]: Total
    - generic [ref=e10] [box=600,400,100,20]: 12 €
  - paragraph [ref=e11] [box=0,430,900,20]: Thanks`),
    `h2 Menu
Welcome
main:
Total 12 €
Thanks`,
  );
});
