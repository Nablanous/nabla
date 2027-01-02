import { assert, it } from "@effect/vitest";
import { takeNablaEngineEnvironment } from "@nabla-engine/shared/nablaProviderEnvironment";
import * as Effect from "effect/Effect";

import { finish } from "../finish.testkit.ts";
import { type BrowserUseCaller, type BrowserUseInput, makeBrowserUse } from "./BrowserUse.ts";
import {
  agentScope,
  button,
  type FakeBrowser,
  type FakeElement,
  type FakePage,
  heading,
  link,
  makeFakeBrowser,
  paragraph,
  select,
  status,
  textbox,
} from "./BrowserUse.testkit.ts";

const SHOP = "https://shop.example/";

/** The tool in front of a made-up browser. */
const setUp = Effect.fn("test.browserUse")(function* (browser: FakeBrowser) {
  const service = yield* makeBrowserUse.pipe(Effect.provide(browser.layer));
  const call = (input: BrowserUseInput, caller: Partial<BrowserUseCaller> = {}) =>
    finish(
      service.use(
        { scope: agentScope(), readOnly: false, isRunning: Effect.succeed(true), ...caller },
        input,
      ),
    );
  return {
    call,
    /** What an agent reads. An exclamation mark stands before an error. */
    says: (input: BrowserUseInput, caller?: Partial<BrowserUseCaller>) =>
      call(input, caller).pipe(
        Effect.map(({ text }) => text),
        Effect.catch((error) => Effect.succeed(`! ${error.message}`)),
      ),
  };
});

const lines = (...text: ReadonlyArray<string>) => text.join("\n");

/** A shop where a click takes until its server has answered. */
const openShop = Effect.fn("test.openShop")(function* () {
  const cart = status("Cart 0");
  let ordered = 0;
  const browser = makeFakeBrowser({
    [SHOP]: () => ({
      title: "Tea shop",
      elements: [
        heading("Teas"),
        cart,
        link("Oolong", "/oolong"),
        paragraph("Fresh this week"),
        button("Add to cart", () => {
          browser.tabs[0]!.later.push(() => {
            ordered += 1;
            cart.text = `Cart ${ordered}`;
          });
        }),
        button("Share"),
      ],
    }),
    [`${SHOP}oolong`]: () => ({ title: "Oolong", elements: [heading("Oolong"), paragraph("7 €")] }),
  });
  const tools = yield* setUp(browser);
  const listing = yield* tools.says({ url: SHOP });
  return { ...tools, browser, cart, listing, tab: browser.tabs[0]! };
});

it.effect("opens a page as lines of text with a number on what can be used", () =>
  Effect.gen(function* () {
    const { browser, listing, says } = yield* openShop();
    const page = lines(
      `Tea shop · ${SHOP}`,
      "h1 Teas",
      "status: Cart 0",
      "[1 Oolong]",
      "Fresh this week",
      "[2 button Add to cart] [3 button Share]",
    );
    assert.strictEqual(listing, page);
    assert.strictEqual(yield* says({}), page);
    assert.deepStrictEqual(browser.did, ["open a tab", `open ${SHOP}`]);
  }),
);

it.effect("tells what a click brought, also when the step after it had nothing to wait for", () =>
  Effect.gen(function* () {
    const { browser, says } = yield* openShop();
    assert.strictEqual(
      yield* says({ actions: [{ click: "Add to cart" }] }),
      lines(`Tea shop · ${SHOP}`, "~ status: Cart 1 (was status: Cart 0)"),
    );
    // "Cart" stands there before the click has done anything.
    assert.strictEqual(
      yield* says({ actions: [{ click: 2 }, { wait: "Cart" }] }),
      lines(`Tea shop · ${SHOP}`, "~ status: Cart 2 (was status: Cart 1)"),
    );
    assert.strictEqual(
      yield* says({ actions: [{ click: 2 }, { click: "Checkout" }, { wait: "Paid" }] }),
      lines(
        'Action 2 found nothing called "Checkout". The 1 after it did not run.',
        `Tea shop · ${SHOP}`,
        "~ status: Cart 3 (was status: Cart 2)",
      ),
    );
    assert.deepStrictEqual(browser.did.slice(2), [
      "left click Add to cart",
      "left click Add to cart",
      "left click Add to cart",
    ]);
  }),
);

it.effect("tells a click that did nothing from one that the server has not answered", () =>
  Effect.gen(function* () {
    const { says, tab } = yield* openShop();
    const nothing = lines(`Tea shop · ${SHOP}`, "The actions ran. Nothing on the page changed.");
    assert.strictEqual(yield* says({ actions: [{ click: "Share" }] }), nothing);
    tab.unanswered = true;
    assert.strictEqual(
      yield* says({ actions: [{ click: "Share" }] }),
      lines(nothing, "The page still waits for its server. Look again before you repeat anything."),
    );
  }),
);

const visitForm = (send: () => void): FakePage => ({
  title: "Visit",
  elements: [
    heading("Book a visit"),
    textbox("Name"),
    select("Region", "Choose", "Seoul", "Jeju"),
    { role: "checkbox", name: "I agree" },
    button("Send", send),
  ],
});

it.effect("fills in a form and sends it in one call", () =>
  Effect.gen(function* () {
    const browser = makeFakeBrowser({
      "http://localhost:5173": () =>
        visitForm(() =>
          browser.show(browser.tabs[0]!, "http://localhost:5173/done", {
            title: "Booked",
            elements: [paragraph("Your number is A-7")],
          }),
        ),
    });
    const { says } = yield* setUp(browser);
    assert.strictEqual(
      yield* says({
        url: "http://localhost:5173",
        actions: [
          { fill: "Kim", into: "name" },
          { fill: "Jeju", into: "Region" },
          { click: "I agree" },
          { press: "ctrl+a delete", into: 1 },
          { type: "Lee", into: 1 },
          { click: "Send" },
        ],
      }),
      lines("Booked · http://localhost:5173/done", "Your number is A-7"),
    );
    assert.deepStrictEqual(browser.did.slice(2), [
      "fill Name = Kim",
      "select Region = Jeju",
      "left click I agree",
      "left click Name",
      "press Control+a",
      "press Delete",
      "type Name = KimLee",
      "left click Send",
    ]);
  }),
);

it.effect("lets a page empty its form before that is filled anew", () =>
  Effect.gen(function* () {
    const [name, phone] = [textbox("Name"), textbox("Phone")];
    const save = button("Add", () => {
      browser.tabs[0]!.later.push(() => {
        browser.did.push("the page empties its form");
        name.text = phone.text = "";
      });
    });
    const browser = makeFakeBrowser({
      [SHOP]: () => ({ title: "Guests", elements: [name, phone, save] }),
    });
    const { says } = yield* setUp(browser);
    yield* says({ url: SHOP });
    yield* says({
      actions: [
        { fill: "Kim", into: 1 },
        { fill: "111", into: 2 },
        { click: 3 },
        { fill: "Lee", into: 1 },
        { fill: "222", into: 2 },
        { click: 3 },
      ],
    });
    assert.deepStrictEqual(browser.did.slice(2), [
      "fill Name = Kim",
      "fill Phone = 111",
      "left click Add",
      "the page empties its form",
      "fill Name = Lee",
      "fill Phone = 222",
      "left click Add",
      "the page empties its form",
    ]);
  }),
);

it.effect("types over what a field of one line says, and goes on with what it typed itself", () =>
  Effect.gen(function* () {
    const elements = [textbox("Quantity", "1"), select("Region", "Choose", "Seoul (free)")];
    const browser = makeFakeBrowser({ [SHOP]: () => ({ title: "Order", elements }) });
    const { says } = yield* setUp(browser);
    yield* says({
      url: SHOP,
      actions: [
        { type: "4", into: "Quantity" },
        { type: "0", into: "Quantity" },
        { type: "Seoul", into: "Region" },
      ],
    });
    assert.deepStrictEqual(browser.did.slice(2), [
      "fill Quantity = 4",
      "type Quantity = 40",
      "select Region = Seoul (free)",
    ]);
  }),
);

it.effect("names the options when a drop-down lacks the one asked for", () =>
  Effect.gen(function* () {
    const browser = makeFakeBrowser({ [SHOP]: () => visitForm(() => {}) });
    const { says } = yield* setUp(browser);
    assert.strictEqual(
      yield* says({ url: SHOP, actions: [{ fill: "Busan", into: "Region" }] }),
      lines(
        'Action 1 found no option "Busan". It has: Choose; Seoul; Jeju.',
        `Visit · ${SHOP}`,
        "h1 Book a visit",
        "[1 textbox Name] [2 combobox Region = Choose (of Choose, Seoul, Jeju)] [3 checkbox I agree] [4 button Send]",
      ),
    );
  }),
);

it.effect("picks from a drop-down that the page drew itself", () =>
  Effect.gen(function* () {
    const show = (...options: ReadonlyArray<string>) => {
      browser.tabs[0]!.elements = [
        time,
        ...options.map((name) => ({
          role: "option",
          name,
          onClick: () => {
            time.text = name;
            show();
          },
        })),
      ];
    };
    const time: FakeElement = {
      role: "combobox",
      name: "Time",
      text: "Any",
      onClick: () => show("Morning", "Evening"),
    };
    const browser: FakeBrowser = makeFakeBrowser({
      [SHOP]: () => ({ title: "Visit", elements: [time] }),
    });
    const { says } = yield* setUp(browser);
    yield* says({ url: SHOP });
    assert.strictEqual(
      yield* says({ actions: [{ fill: "evening", into: "Time" }] }),
      lines(`Visit · ${SHOP}`, "~ [1 combobox Time = Evening]"),
    );
    assert.deepStrictEqual(browser.did.slice(2), ["left click Time", "left click Evening"]);
    assert.include(
      yield* says({ actions: [{ fill: "Night", into: "Time" }] }),
      'Action 1 found no option "Night". It has: Morning; Evening.',
    );
  }),
);

it.effect("asks which one is meant when several things have the name", () =>
  Effect.gen(function* () {
    const browser = makeFakeBrowser({
      [SHOP]: () => ({
        title: "Teas",
        elements: ["Oolong", "Sencha"].map((name) => ({
          role: "row",
          children: [
            { role: "cell", children: [paragraph(name)] },
            { role: "cell", children: [button("Buy")] },
          ],
        })),
      }),
    });
    const { says } = yield* setUp(browser);
    const listing = yield* says({ url: SHOP });
    assert.strictEqual(
      listing,
      lines(`Teas · ${SHOP}`, "Oolong | [1 button Buy]", "Sencha | [2 button Buy]"),
    );
    assert.strictEqual(
      yield* says({ actions: [{ click: "Buy" }] }),
      lines(
        'Action 1 fits 2 things called "Buy". Use the number of one: [1 button Buy] beside "Oolong |"; [2 button Buy] beside "Sencha |".',
        `Teas · ${SHOP}`,
      ),
    );
    yield* says({ actions: [{ click: 2 }] });
    assert.deepStrictEqual(browser.did.slice(2), ["left click Buy"]);
  }),
);

/** Mails of which the first three show, each in the same elements as the one there before it. */
const openMails = Effect.fn("test.openMails")(function* (
  mails: Array<string>,
  labelOf: (mail: string) => string = () => "Delete",
) {
  const removed: Array<string> = [];
  const later = (change: () => void) => browser.tabs[0]!.later.push(change);
  const rows = [0, 1, 2].map((index) => {
    const subject: FakeElement = { role: "text", text: "" };
    const remove = button("", () => {
      // An answer that comes right before a click has already put another mail there.
      for (const change of browser.tabs[0]!.later.splice(0)) change();
      const mail = mails[index]!;
      later(() => {
        removed.push(...mails.splice(mails.indexOf(mail), 1));
        show();
      });
    });
    return { subject, remove, row: { role: "row", children: [subject, remove] } };
  });
  const show = () =>
    rows.forEach(({ remove, subject }, index) => {
      subject.text = mails[index] ?? "";
      remove.name = labelOf(mails[index] ?? "");
    });
  show();
  const sort = button("Newest first", () => {
    later(() => {
      mails.reverse();
      show();
    });
  });
  const browser: FakeBrowser = makeFakeBrowser({
    [SHOP]: () => ({ title: "Mail", elements: [sort, ...rows.map(({ row }) => row)] }),
  });
  const { says } = yield* setUp(browser);
  return { says, removed, listing: yield* says({ url: SHOP }) };
});

it.effect("deletes the rows it was told to while the list moves up under it", () =>
  Effect.gen(function* () {
    const mails = ["Invoice", "Lunch", "Party", "Rent", "Trip"];
    const { listing, removed, says } = yield* openMails([...mails]);
    assert.strictEqual(
      listing,
      lines(
        `Mail · ${SHOP}`,
        "[1 button Newest first]",
        "Invoice | [2 button Delete]",
        "Lunch | [3 button Delete]",
        "Party | [4 button Delete]",
      ),
    );
    assert.strictEqual(
      yield* says({ actions: [{ click: 2 }, { click: 3 }] }),
      lines(
        `Mail · ${SHOP}`,
        "- Invoice | [2 button Delete]",
        "- Lunch | [3 button Delete]",
        "+ Rent | [5 button Delete]",
        "+ Trip | [6 button Delete]",
      ),
    );
    assert.deepStrictEqual(removed, ["Invoice", "Lunch"]);

    const labelled = yield* openMails([...mails], (mail) => `Delete ${mail}`);
    yield* labelled.says({ actions: [{ click: 2 }, { click: 3 }] });
    assert.deepStrictEqual(labelled.removed, ["Invoice", "Lunch"]);
  }),
);

it.effect("waits for a list to be in its new order before it clicks in it", () =>
  Effect.gen(function* () {
    const { removed, says } = yield* openMails(["Invoice", "Lunch", "Party"]);
    yield* says({ actions: [{ click: 1 }, { click: 2 }] });
    assert.deepStrictEqual(removed, ["Invoice"]);
  }),
);

it.effect("waits a little for what is not there yet", () =>
  Effect.gen(function* () {
    const { browser, says, tab } = yield* openShop();
    let looks = 0;
    tab.beforeLook = () => {
      looks += 1;
      if (looks === 5) tab.elements = [...tab.elements, button("Checkout")];
    };
    assert.strictEqual(
      yield* says({ actions: [{ click: "Checkout" }] }),
      lines(`Tea shop · ${SHOP}`, "~ [2 button Add to cart] [3 button Share] [4 button Checkout]"),
    );
    assert.strictEqual(browser.did.at(-1), "left click Checkout");
    assert.include(
      yield* says({ actions: [{ wait: "Sold out" }] }),
      'Action 1 did not see "Sold out" within 10 s.',
    );
  }),
);

it.effect("opens the address of a link that an earlier step has left behind", () =>
  Effect.gen(function* () {
    const { browser, says } = yield* openShop();
    const oolong = lines(`Oolong · ${SHOP}oolong`, "h1 Oolong", "7 €");
    yield* says({ url: `${SHOP}oolong` });
    for (const target of [1, "1"]) {
      assert.strictEqual(
        yield* says({ actions: [{ click: target }] }),
        lines("Link 1 had gone, so its address was opened.", oolong),
      );
    }
    assert.strictEqual(browser.did.at(-1), `open ${SHOP}oolong`);
    assert.include(
      yield* says({ actions: [{ click: 2 }] }),
      "Action 1 names 2, which is not on the page any more.",
    );
  }),
);

it.effect("finds a thing again when another look has made its name stale", () =>
  Effect.gen(function* () {
    const { browser, says } = yield* openShop();
    browser.failNext("click", "stale");
    browser.failNext("snapshot", "The page changed while it was read.");
    assert.strictEqual(
      yield* says({ actions: [{ click: "Add to cart" }] }),
      lines(`Tea shop · ${SHOP}`, "~ status: Cart 1 (was status: Cart 0)"),
    );
    assert.deepStrictEqual(browser.did.slice(2), ["left click Add to cart"]);
  }),
);

it.effect("asks for an answer to the dialog that a click opened", () =>
  Effect.gen(function* () {
    const { browser, says, tab, cart } = yield* openShop();
    tab.elements = [
      cart,
      button("Empty cart", () => {
        tab.dialog = { type: "confirm", message: "Empty it?", defaultValue: "" };
      }),
    ];
    const asked =
      'The page waits for an answer to its confirm dialog "Empty it?": {"dialog":"accept"} or {"dialog":"dismiss"}.';
    assert.include(yield* says({ actions: [{ click: "Empty cart" }] }), asked);
    assert.include(yield* says({}), asked);
    tab.later.push(() => {
      cart.text = "Cart empty";
    });
    assert.include(
      yield* says({ actions: [{ dialog: "accept" }] }),
      "~ status: Cart empty (was status: Cart 0)",
    );
    assert.strictEqual(browser.did.at(-1), "accept");
    assert.include(
      yield* says({ actions: [{ dialog: "accept" }] }),
      "Action 1 found no dialog of the browser to answer.",
    );
  }),
);

it.effect("gives a file to an input, or through the button that opens the picker", () =>
  Effect.gen(function* () {
    const { browser, says, tab } = yield* openShop();
    tab.elements = [
      button("File"),
      button("Add photos", () => {
        tab.fileChooser = { multiple: true, accept: "" };
      }),
    ];
    assert.include(
      yield* says({ actions: [{ click: "Add photos" }] }),
      'The page waits for a file: {"upload":["<full path>"]}.',
    );
    yield* says({
      actions: [
        { upload: ["C:/a.png"] },
        { upload: ["C:/b.png"], into: "File" },
        { upload: ["C:/c.png"], into: "Add photos" },
      ],
    });
    assert.deepStrictEqual(browser.did.slice(2), [
      "left click Add photos",
      "upload C:/a.png",
      "upload C:/b.png",
      "left click Add photos",
      "upload C:/c.png",
    ]);
  }),
);

it.effect("goes on in a tab that a click opened, and names tabs once there are several", () =>
  Effect.gen(function* () {
    const { browser, says, tab } = yield* openShop();
    tab.elements = [
      link("Terms", "/terms"),
      button("Read terms", () => {
        const terms = browser.openTab(tab.tabId);
        browser.show(terms, `${SHOP}terms`, { title: "Terms", elements: [paragraph("Be kind")] });
      }),
    ];
    assert.strictEqual(
      yield* says({ actions: [{ click: "Read terms" }, { wait: "kind" }] }),
      lines(
        "It opened a new tab, tab_2, and that is the current one now.",
        `Terms · ${SHOP}terms · tab_2`,
        "Be kind",
      ),
    );
    assert.strictEqual(
      yield* says({}),
      lines(`Terms · ${SHOP}terms · tab_2`, "Be kind", `Other tabs: tab_1 ${SHOP}`),
    );
    assert.strictEqual(
      yield* says({ tab: "tab_1", find: "terms" }),
      lines(
        `Tea shop · ${SHOP} · tab_1`,
        `[4 Terms → /terms] [5 button Read terms]`,
        `Other tabs: tab_2 ${SHOP}terms`,
      ),
    );
    assert.strictEqual(
      yield* says({ tab: "tab_9" }),
      `! There is no tab "tab_9". Open tabs: tab_1 ${SHOP}; tab_2 ${SHOP}terms.`,
    );
    assert.strictEqual(
      yield* says({ tab: "tab_2", actions: [{ go: "close" }] }),
      lines(`Terms · ${SHOP}terms · tab_2`, "This tab is closed now.", `Other tabs: tab_1 ${SHOP}`),
    );
    assert.deepStrictEqual(
      browser.tabs.map(({ tabId }) => tabId),
      [tab.tabId],
    );
  }),
);

it.effect("opens another tab when asked, and one of its own instead of the person's", () =>
  Effect.gen(function* () {
    const { browser, says, tab } = yield* openShop();
    assert.include(yield* says({ url: `${SHOP}oolong`, tab: "new" }), "· tab_2");
    assert.strictEqual(yield* says({ tab: "new" }), "! Pass a `url` to open in the new tab.");
    browser.closeTab(browser.tabs[1]!);
    tab.controlledByPerson = true;
    assert.include(yield* says({}), "Cart 0");
    assert.include(
      yield* says({ actions: [{ click: "Share" }] }),
      "Action 1 did not work. The person has control of this tab. Read it without `actions`, or ask them to give it back.",
    );
    assert.include(yield* says({ url: SHOP }), "· tab_3");
    for (const open of browser.tabs.slice()) browser.closeTab(open);
    assert.strictEqual(yield* says({}), "! No page is open. Pass `url` to open one.");
  }),
);

it.effect("only looks around in Plan mode", () =>
  Effect.gen(function* () {
    const { browser, says } = yield* openShop();
    const plan = { readOnly: true };
    assert.strictEqual(
      yield* says({ actions: [{ click: "Oolong" }] }, plan),
      "! Plan mode only looks at what is there. To follow a link, open its address with `url`; `find` shows it.",
    );
    assert.include(yield* says({ find: "oolong" }, plan), "[1 Oolong → /oolong]");
    assert.include(yield* says({ url: `${SHOP}oolong` }, plan), "7 €");
    yield* says({ actions: [{ scroll: "down" }, { hover: "Oolong" }, { go: "back" }] }, plan);
    assert.deepStrictEqual(browser.did.slice(3), ["scroll", "hover Oolong", "history.back()"]);
  }),
);

it.effect("opens no tab for Nabla's own app", () =>
  Effect.gen(function* () {
    yield* Effect.acquireRelease(
      Effect.sync(() =>
        takeNablaEngineEnvironment({ NABLA_CONTROL_PLANE_URL: "http://127.0.0.1:8130" }),
      ),
      () => Effect.sync(() => takeNablaEngineEnvironment({})),
    );
    const site = "http://localhost:5173/";
    const browser = makeFakeBrowser({
      [site]: () => ({ title: "Site", elements: [heading("Built here")] }),
    });
    const { says } = yield* setUp(browser);
    assert.strictEqual(
      yield* says({ url: "localhost:8130/runs" }),
      "! localhost:8130/runs is Nabla's own app, which this browser does not open.",
    );
    assert.lengthOf(browser.tabs, 0);
    assert.include(yield* says({ url: site }), "Built here");
  }).pipe(Effect.scoped),
);

it.effect("takes points from the last picture", () =>
  Effect.gen(function* () {
    const { browser, call, says } = yield* openShop();
    assert.include(
      yield* says({ actions: [{ click: [10, 20] }] }),
      "Action 1 points into a picture, but there is none of this page yet. Ask for a `screenshot`.",
    );
    const { picture } = yield* call({ screenshot: true });
    assert.deepStrictEqual(picture, { mimeType: "image/png", data: "AAEC" });
    // The picture is half as wide as the window.
    yield* says({ actions: [{ click: [10, 20] }, { drag: ["Oolong", [30, 40]] }] });
    yield* says({ actions: [{ drag: ["Oolong", "Share"] }, { double_click: 1 }] });
    assert.deepStrictEqual(browser.did.slice(2), [
      "left click 20,40",
      "drag Oolong to 60,80",
      "drag Oolong to Share",
      "double-click Oolong",
    ]);
  }),
);

const saved = (fileName: string, completedAt: string) => ({
  fileName,
  path: `/downloads/${fileName}`,
  sizeBytes: 20_480,
  url: `${SHOP}${fileName}`,
  completedAt,
});
const told = (fileName: string) => [
  `Saved "${fileName}" (20 KB) as /downloads/${fileName}`,
  "It goes when the tab closes, so copy what should stay.",
];

it.effect("says where a file is that the page gave, and keeps the tab open for it", () =>
  Effect.gen(function* () {
    const { browser, says, tab } = yield* openShop();
    tab.elements = [
      button("Export", () => {
        tab.downloads = [saved("teas.csv", "2026-01-01T00:00:01.000Z")];
      }),
      button("Export all", () => {
        tab.saving = ["all.zip"];
      }),
    ];
    yield* says({});
    assert.strictEqual(
      yield* says({ actions: [{ click: "Export" }, { go: "close" }] }),
      lines(...told("teas.csv"), `Tea shop · ${SHOP}`, "The tab is still open."),
    );
    assert.strictEqual(
      yield* says({ actions: [{ click: "Export all" }] }),
      lines('The browser still saves "all.zip". Look again for where it is.', `Tea shop · ${SHOP}`),
    );
    let looks = 0;
    tab.beforeLook = () => {
      looks += 1;
      if (looks < 20) return;
      tab.saving = [];
      tab.downloads = [saved("all.zip", "2026-01-01T00:00:02.000Z")];
    };
    assert.strictEqual(
      yield* says({}),
      lines(...told("all.zip"), `Tea shop · ${SHOP}`, "[4 button Export] [5 button Export all]"),
    );
    assert.strictEqual(
      yield* says({ actions: [{ go: "close" }] }),
      lines(`Tea shop · ${SHOP}`, "This tab is closed now."),
    );
    assert.deepStrictEqual(browser.tabs, []);
  }),
);

it.effect("closes a window that only gave a file, and saves an address that is one", () =>
  Effect.gen(function* () {
    const { browser, says, tab } = yield* openShop();
    tab.elements = [
      button("Export", () => {
        browser.openTab(tab.tabId);
        tab.downloads = [saved("teas.csv", "2026-01-01T00:00:01.000Z")];
      }),
    ];
    yield* says({});
    assert.strictEqual(
      yield* says({ actions: [{ click: "Export" }] }),
      lines(...told("teas.csv"), `Tea shop · ${SHOP}`),
    );
    assert.deepStrictEqual(browser.tabs, [tab]);

    const isFile = "is a file this browser cannot show, so it was downloaded instead.";
    browser.failNext("navigate", `${SHOP}all.zip ${isFile}`);
    tab.later.push(() => {
      tab.downloads = [saved("all.zip", "2026-01-01T00:00:02.000Z")];
    });
    assert.strictEqual(
      yield* says({ url: `${SHOP}all.zip`, actions: [{ click: "Export" }] }),
      lines(
        "This address is a file, so it was saved and not shown. No action ran.",
        ...told("all.zip"),
        `Tea shop · ${SHOP}`,
      ),
    );
  }),
);

it.effect("tells once of the errors in a page that is on this machine", () =>
  Effect.gen(function* () {
    const local = "http://localhost:5173/";
    const page = (): FakePage => ({ title: "Mine", elements: [button("Save")] });
    const browser = makeFakeBrowser({ [local]: page, [SHOP]: page });
    const { says } = yield* setUp(browser);
    yield* says({ url: local });
    const [tab] = browser.tabs;
    const at = (second: number) => `2026-01-01T00:00:0${second}.000Z`;
    Object.assign(tab!, {
      networkEntries: [
        { url: `${local}api`, method: "POST", status: 500, failed: false, timestamp: at(1) },
        {
          url: `${local}old`,
          method: "GET",
          status: null,
          failed: true,
          errorText: "net::ERR_ABORTED",
          timestamp: at(1),
        },
      ],
      consoleEntries: [
        { level: "error", text: "Failed to load resource: 500", timestamp: at(2) },
        { level: "error", text: "x is not\n a function", timestamp: at(2) },
        { level: "log", text: "hello", timestamp: at(2) },
      ],
      elements: [button("Save"), paragraph("Not saved")],
    });
    const errors = lines(
      `Request failed: POST ${local}api 500`,
      "Console error: x is not a function",
    );
    assert.include(yield* says({ actions: [{ click: "Save" }] }), errors);
    assert.notInclude(yield* says({}), "error");
    browser.show(tab!, SHOP, page());
    Object.assign(tab!, {
      consoleEntries: [{ level: "error", text: "Not mine", timestamp: at(3) }],
    });
    assert.notInclude(yield* says({}), "error");
  }),
);

it.effect("ends with the turn that asked", () =>
  Effect.gen(function* () {
    const { says, tab } = yield* openShop();
    let running = true;
    tab.beforeLook = () => {
      running = false;
    };
    assert.strictEqual(
      yield* says({ actions: [{ wait: "Never" }] }, { isRunning: Effect.sync(() => running) }),
      "! Stopped.",
    );
    assert.include(yield* says({}), "Cart 0");
  }),
);

it.effect("keeps the numbers of two agents apart", () =>
  Effect.gen(function* () {
    const { browser, says, tab } = yield* openShop();
    tab.elements = [...tab.elements, button("Checkout")];
    const listing = yield* says({}, { scope: agentScope("agent-2") });
    assert.include(listing, "[2 button Add to cart] [3 button Share] [4 button Checkout]");
    tab.elements = [button("Sign in"), ...tab.elements];
    assert.include(yield* says({}), "[4 button Sign in]");
    yield* says({ actions: [{ click: 4 }] });
    yield* says({ actions: [{ click: 4 }] }, { scope: agentScope("agent-2") });
    assert.deepStrictEqual(browser.did.slice(2), ["left click Sign in", "left click Checkout"]);
  }),
);

it.effect("runs nothing when a step does not read, or there are too many", () =>
  Effect.gen(function* () {
    const { browser, says } = yield* openShop();
    assert.strictEqual(
      yield* says({ actions: [{ click: 1 }, { click: 1, fill: "Kim" }] }),
      "! Action 2 has click and fill. Give each its own action.",
    );
    assert.strictEqual(
      yield* says({ actions: Array.from({ length: 41 }, () => ({ press: "down" })) }),
      "! Send at most 40 actions in one call.",
    );
    assert.deepStrictEqual(browser.did.slice(2), []);
  }),
);

it.effect("says whether an answer has words that the page wrote", () =>
  Effect.gen(function* () {
    const { call } = yield* openShop();
    const quotes = (input: BrowserUseInput) =>
      call(input).pipe(Effect.map((reply) => reply.quotes));
    assert.isTrue(yield* quotes({}));
    assert.isTrue(yield* quotes({ find: "oolong" }));
    assert.isTrue(yield* quotes({ find: "coffee" }));
    assert.isTrue(yield* quotes({ actions: [{ click: "Add to cart" }] }));
    assert.isTrue(yield* quotes({ actions: [{ click: "Share" }] }));

    // Neither of these two shows a page.
    const browser = makeFakeBrowser({
      [SHOP]: () => {
        browser.tabs[0]!.dialog = { type: "alert", message: "Call us", defaultValue: "" };
        return { title: "Tea shop", elements: [heading("Teas")] };
      },
    });
    const asking = yield* (yield* setUp(browser)).call({ url: SHOP });
    assert.strictEqual(
      asking.text,
      'The page waits for an answer to its alert dialog "Call us": {"dialog":"accept"}.',
    );
    assert.isTrue(asking.quotes);
    const other = makeFakeBrowser();
    other.failNext(
      "navigate",
      `${SHOP}all.zip is a file this browser cannot show, so it was downloaded instead.`,
    );
    const file = yield* (yield* setUp(other)).call({ url: `${SHOP}all.zip` });
    assert.strictEqual(file.text, "This address is a file, so it was saved and not shown.");
    assert.isFalse(file.quotes);
  }),
);
