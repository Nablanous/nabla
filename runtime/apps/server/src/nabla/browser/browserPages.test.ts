// @effect-diagnostics nodeBuiltinImport:off globalTimers:off - The pages of this test come from a small server of its own.
import * as NodeHttp from "node:http";
import type * as NodeNet from "node:net";

import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, it } from "@effect/vitest";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Stream from "effect/Stream";
import { chromium } from "playwright-core";
import { afterAll, beforeAll, describe } from "vite-plus/test";

import * as ServerConfig from "../../config.ts";
import * as ServerEnvironment from "../../environment/ServerEnvironment.ts";
import * as PreviewAutomationBroker from "../../mcp/PreviewAutomationBroker.ts";
import * as DesktopChannel from "../../preview/DesktopBrowserChannel.ts";
import * as Manager from "../../preview/Manager.ts";
import * as PreviewAgentActivity from "../../preview/PreviewAgentActivity.ts";
import * as PreviewBrowser from "../../preview/PreviewBrowser.ts";
import * as ServerBrowser from "../../preview/ServerBrowser.ts";
import * as BrowserUse from "./BrowserUse.ts";
import { agentScope } from "./BrowserUse.testkit.ts";

// Ubuntu 23.10+ keeps an unprivileged Chromium from making its sandbox. This one opens only the
// pages below.
process.env.NABLAENGINE_SERVER_BROWSER_SANDBOX = "0";

/** Where the browser of this checkout's tests is. Not every machine that runs them has one. */
const executable = await chromium.launchServer({ headless: true }).then(
  async (server) => {
    const { spawnfile } = server.process();
    await server.close();
    return spawnfile;
  },
  () => undefined,
);

const FORM = `<!doctype html><title>Visit</title>
<p><label>Name <input id="name"></label></p>
<p><label>Region <select id="region"><option>Seoul</option><option>Jeju</option></select></label></p>
<p>Wishes</p><div id="wishes" role="textbox" aria-label="Wishes" contenteditable style="border:1px solid;height:30px"></div>
<div id="track" style="position:relative;height:40px"><div id="knob" role="slider" aria-label="Group size" aria-valuenow="0" tabindex="0" style="position:absolute;left:0;width:20px;height:20px;background:#357"></div></div>
<p id="size">Size 0</p><button id="send">Send</button><p role="status" id="status"></p>
<script>
const at = (id) => document.getElementById(id);
let held = false;
at("knob").onmousedown = () => { held = true };
onmousemove = ({ clientX }) => { if (held) { at("knob").style.left = clientX + "px"; at("size").textContent = "Size " + Math.round((100 * clientX) / innerWidth) } };
onmouseup = () => { held = false };
at("send").onclick = async () => {
  const sent = [at("name").value, at("region").value, at("wishes").textContent].join(", ");
  at("status").textContent = await (await fetch("/send", { method: "POST", body: sent })).text();
};
</script>`;

/** A list that shows its first three rows in the same elements, whatever they hold. */
const LIST = `<!doctype html><title>Mail</title><ul></ul><script>
const mails = ["Invoice", "Lunch", "Party", "Rent", "Trip"];
const show = () => [...document.querySelectorAll("li")].forEach((row, index) => { row.firstChild.textContent = mails[index] ?? "" });
for (let index = 0; index < 3; index += 1) {
  const row = document.createElement("li");
  row.innerHTML = "<span></span> <button>Delete</button>";
  row.lastChild.onclick = async () => {
    const mail = mails[index];
    await fetch("/delete", { method: "POST", body: mail });
    mails.splice(mails.indexOf(mail), 1);
    show();
  };
  document.querySelector("ul").append(row);
}
show();
</script>`;

const FILES = `<!doctype html><title>Files</title><p><a href="/teas.csv">Export</a></p>
<p><a href="/teas.csv" target="_blank">Export in a window</a></p><p><a href="/form" target="_blank">Visit us</a></p>`;

const received: Array<string> = [];
let site = "";
const server = NodeHttp.createServer((request, response) => {
  const chunks: Array<Buffer> = [];
  request.on("data", (chunk: Buffer) => chunks.push(chunk));
  request.on("end", () => {
    const body = Buffer.concat(chunks).toString();
    const page = { "/form": FORM, "/list": LIST, "/files": FILES }[request.url ?? ""];
    if (page !== undefined) {
      response.setHeader("content-type", "text/html; charset=utf-8").end(page);
    } else if (request.url === "/teas.csv") {
      response.setHeader("content-disposition", 'attachment; filename="teas.csv"').end("tea,left");
    } else {
      received.push(`${request.url} ${body}`);
      // A server that has something to do before it answers.
      setTimeout(() => response.end(`Sent: ${body}`), 200);
    }
  });
});
beforeAll(async () => {
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  site = `http://127.0.0.1:${(server.address() as NodeNet.AddressInfo).port}`;
});
afterAll(() => {
  server.closeAllConnections();
  server.close();
});

const layer = BrowserUse.layer.pipe(
  Layer.provideMerge(ServerBrowser.layer),
  Layer.provideMerge(
    Layer.mergeAll(
      PreviewAutomationBroker.layer,
      Manager.layer,
      PreviewAgentActivity.layer,
      Layer.mock(ServerEnvironment.ServerEnvironment)({
        getEnvironmentId: Effect.succeed(agentScope().environmentId),
      }),
      Layer.mock(PreviewBrowser.PreviewBrowser)({
        executable: Effect.succeed(executable ?? ""),
        installing: Effect.succeedNone,
      }),
      Layer.mock(DesktopChannel.DesktopBrowserChannel)({
        available: false,
        attached: Stream.never,
        detached: Stream.never,
        awaitAttached: () => Effect.succeed(false),
        isAttached: () => Effect.succeed(false),
        isShown: () => false,
        loadFailure: () => undefined,
        pointer: () => Effect.void,
        turn: () => Effect.void,
      }),
    ),
  ),
  Layer.provideMerge(ServerConfig.layerTest(process.cwd(), { prefix: "nabla-browser-pages-" })),
  Layer.provideMerge(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)),
);

const use = Effect.fn("test.use")(function* (input: BrowserUse.BrowserUseInput) {
  const browser = yield* BrowserUse.BrowserUse;
  // The browser offers itself to agents one turn after its layer is there.
  yield* Effect.yieldNow;
  const caller = { scope: agentScope(), readOnly: false, isRunning: Effect.succeed(true) };
  return yield* browser.use(caller, input);
});
const says = (input: BrowserUse.BrowserUseInput) => use(input).pipe(Effect.map(({ text }) => text));

describe.skipIf(executable === undefined)("in a real browser", () => {
  it.layer(layer, { excludeTestServices: true })((it) => {
    it.effect("fills in a form, moves a slider to a point and tells what the server said", () =>
      Effect.gen(function* () {
        const { picture, text } = yield* use({ url: `${site}/form`, screenshot: true });
        assert.include(text, "[1 textbox Name]");
        assert.include(text, "[2 combobox Region = Seoul (of Seoul, Jeju)]");
        assert.include(text, "[4 slider Group size]");
        // The size of a PNG is in its header.
        const header = Buffer.from(picture!.data, "base64");
        const [width, height] = [header.readUInt32BE(16), header.readUInt32BE(20)];
        const filled = yield* says({
          actions: [
            { fill: "Kim", into: "Name" },
            { fill: "Jeju", into: 2 },
            { type: "A seat", into: "Wishes" },
            { type: " in the sun" },
            { drag: ["Group size", [width / 2, height / 4]] },
          ],
        });
        for (const change of [
          "[1 textbox Name = Kim]",
          "[2 combobox Region = Jeju (of Seoul, Jeju)]",
          "[3 textbox Wishes = A seat in the sun]",
          "~ Size 50 (was Size 0)",
        ]) {
          assert.include(filled, change);
        }
        assert.include(
          yield* says({ actions: [{ click: "Send" }, { wait: "Size" }] }),
          "+ status: Sent: Kim, Jeju, A seat in the sun",
        );
        assert.deepStrictEqual(received.splice(0), ["/send Kim, Jeju, A seat in the sun"]);
      }),
    );

    it.effect("deletes the rows it was told to while the list moves up under it", () =>
      Effect.gen(function* () {
        const listing = yield* says({ url: `${site}/list` });
        const numbers = Array.from(listing.matchAll(/\[(\d+) button Delete\]/gu), ([, number]) =>
          Number(number),
        );
        assert.lengthOf(numbers, 3);
        yield* says({ actions: numbers.slice(0, 2).map((number) => ({ click: number })) });
        assert.deepStrictEqual(received.splice(0), ["/delete Invoice", "/delete Lunch"]);
      }),
    );

    it.effect("says where a file is, and closes the window that only gave one", () =>
      Effect.gen(function* () {
        const fileSystem = yield* FileSystem.FileSystem;
        yield* says({ url: `${site}/files` });
        for (const name of ["Export", "Export in a window"]) {
          const clicked = yield* says({ actions: [{ click: name }] });
          // A slow machine still saves it then, and a look waits for it.
          const text = clicked.includes("still saves") ? yield* says({}) : clicked;
          const path = /^Saved "teas\.csv" \(8 bytes\) as (.+)$/mu.exec(text)?.[1];
          assert.isDefined(path, text);
          assert.strictEqual(yield* fileSystem.readFileString(path!), "tea,left");
          assert.notInclude(text, "new tab");
        }
        assert.match(yield* says({ url: `${site}/teas.csv` }), /^This address is a file/u);
        const visit = yield* says({ actions: [{ click: "Visit us" }] });
        assert.match(visit, /^It opened a new tab, tab_\d+, and that is the current one now\./u);
        assert.include(visit, "Region = Seoul");
      }),
    );
  });
});
