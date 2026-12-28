// @effect-diagnostics nodeBuiltinImport:off globalTimers:off - The pages of this test come from a small server of its own.
import * as NodeHttp from "node:http";
import type * as NodeNet from "node:net";

import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, it } from "@effect/vitest";
import { ThreadId } from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Queue from "effect/Queue";
import * as Stream from "effect/Stream";
import { type CDPSession, chromium } from "playwright-core";
import { afterAll, beforeAll, describe, expect, vi } from "vite-plus/test";

import * as ServerConfig from "../../config.ts";
import * as ServerEnvironment from "../../environment/ServerEnvironment.ts";
import * as PreviewAutomationBroker from "../../mcp/PreviewAutomationBroker.ts";
import * as DesktopChannel from "../../preview/DesktopBrowserChannel.ts";
import * as Manager from "../../preview/Manager.ts";
import * as PreviewAgentActivity from "../../preview/PreviewAgentActivity.ts";
import * as PreviewBrowser from "../../preview/PreviewBrowser.ts";
import * as ServerBrowser from "../../preview/ServerBrowser.ts";
import { agentScope } from "./BrowserUse.testkit.ts";
import { bringCopies, notePress } from "./pageCopies.ts";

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

describe("whose press a copy belongs to", () => {
  const stage = async () => {
    const listeners: Array<(event: { name: string; payload: string }) => void> = [];
    const cdp = {
      on: (_name: string, listener: (typeof listeners)[number]) => listeners.push(listener),
      send: vi.fn(async () => ({})),
    };
    const control: { controller: string | null; generation: number } = {
      controller: "person",
      generation: 1,
    };
    const tab = { control };
    const viewer = (id: string) => ({ id, push: vi.fn() });
    await bringCopies(tab, cdp as unknown as CDPSession);
    const copies = (text: string, name = "nablaPageCopied") => {
      for (const listener of listeners) listener({ name, payload: text });
    };
    return { control, copies, person: viewer("person"), other: viewer("other"), tab };
  };
  const click = { type: "mouse", action: "up", button: "left" };
  const texts = ({ push }: { push: ReturnType<typeof vi.fn> }) =>
    push.mock.calls.map(([output]) => (output as { text: string }).text);

  it("brings a copy to whoever pressed, and to nobody before a press", async () => {
    const { copies, other, person, tab } = await stage();
    copies("unasked");
    notePress(tab, person, { type: "mouse", action: "move", button: "none" });
    notePress(tab, person, { type: "wheel" });
    notePress(tab, person, { type: "key", action: "up", key: "c" });
    copies("moving is no press");
    notePress(tab, person, click);
    copies("clicked");
    copies("not a copy", "somethingElse");
    notePress(tab, person, { type: "key", action: "down", key: "Enter" });
    copies("typed");
    expect(texts(person)).toEqual(["clicked", "typed"]);
    expect(texts(other)).toEqual([]);
  });

  it("stops when control goes to somebody else, or back to the agent", async () => {
    const { control, copies, other, person, tab } = await stage();
    notePress(tab, person, click);
    Object.assign(control, { controller: null, generation: 2 });
    copies("the agent pressed");
    Object.assign(control, { controller: "other", generation: 3 });
    copies("somebody else pressed");
    Object.assign(control, { controller: "person", generation: 4 });
    copies("an old press");
    expect([...texts(person), ...texts(other)]).toEqual([]);
  });

  it("ends five seconds after the press, and brings one text once", async () => {
    vi.useFakeTimers();
    try {
      const { copies, person, tab } = await stage();
      notePress(tab, person, click);
      copies("both ways");
      copies("both ways");
      vi.advanceTimersByTime(4_900);
      copies("late");
      vi.advanceTimersByTime(200);
      copies("too late");
      expect(texts(person)).toEqual(["both ways", "late"]);
      notePress(tab, person, click);
      for (let index = 0; index < 50; index += 1) copies(`again ${index}`);
      expect(texts(person)).toHaveLength(2 + 8);
    } finally {
      vi.useRealTimers();
    }
  });
});

/** A button for each way a page has to copy, one under the other. */
const PAGE = `<!doctype html><meta charset="utf-8"><title>Copy</title>
<style>* { margin: 0 } button, input, iframe, #terminal { position: fixed; left: 0; width: 300px; height: 30px; border: 0 }</style>
<button style="top:0" onclick="navigator.clipboard.writeText('api 글자')">API</button>
<button style="top:40px" onclick="navigator.clipboard.write([new ClipboardItem({ 'text/plain': new Blob(['item'], { type: 'text/plain' }), 'text/html': new Blob(['<b>item</b>'], { type: 'text/html' }) })])">Item</button>
<button style="top:80px" onclick="viaField('field')">Field</button>
<button style="top:120px" onclick="viaEvent('event')">Event</button>
<button style="top:160px" onclick="setTimeout(() => navigator.clipboard.writeText('waited'), 700)">Later</button>
<div id="terminal" tabindex="0" style="top:200px">Terminal</div>
<button style="top:240px" onclick="document.title = 'quiet'">Nothing</button>
<input id="secret" type="password" value="hunter2" style="top:280px">
<iframe id="inner" style="top:320px;height:80px" allow="clipboard-write"></iframe>
<script>
const viaField = (text) => {
  const field = document.createElement("textarea");
  field.value = text;
  document.body.append(field);
  field.select();
  document.execCommand("copy");
  field.remove();
};
// As the most used library for it does: another text, and the event ends where it is caught.
const viaEvent = (text) => {
  const mark = document.createElement("span");
  mark.textContent = "what is selected";
  mark.addEventListener("copy", (event) => {
    event.stopPropagation();
    event.preventDefault();
    event.clipboardData.clearData();
    event.clipboardData.setData("text/plain", text);
  });
  document.body.append(mark);
  getSelection().selectAllChildren(mark);
  document.execCommand("copy");
  mark.remove();
};
document.getElementById("terminal").addEventListener("keydown", (event) => {
  if (!event.ctrlKey || event.key !== "c") return;
  event.preventDefault();
  navigator.clipboard.writeText("terminal");
});
document.getElementById("inner").src = "http://localhost:" + location.port + "/inner";
// Drawn, with the other site in its frame.
addEventListener("load", () => requestAnimationFrame(() => requestAnimationFrame(() => fetch("/drawn"))));
// Nobody asked for these.
navigator.clipboard.writeText("on load").catch(() => {});
dispatchEvent(new CustomEvent("nabla-engine-page-wrote", { detail: "forged" }));
</script>`;

/** Another site in a frame. It says at once that it copied, and copies when it is pressed. */
const INNER = `<!doctype html><style>* { margin: 0 } button { width: 300px; height: 30px }</style>
<button onclick="navigator.clipboard.writeText('frame')">Frame</button><script>
setInterval(() => dispatchEvent(new CustomEvent("nabla-engine-page-wrote", { detail: "forged in the frame" })), 50);
</script>`;

let site = "";
const drawn = Promise.withResolvers<void>();
const server = NodeHttp.createServer((request, response) => {
  if (request.url === "/drawn") drawn.resolve();
  response
    .setHeader("content-type", "text/html; charset=utf-8")
    .end(request.url === "/inner" ? INNER : PAGE);
});
beforeAll(async () => {
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  site = `http://127.0.0.1:${(server.address() as NodeNet.AddressInfo).port}/`;
});
afterAll(() => {
  server.closeAllConnections();
  server.close();
});

const layer = ServerBrowser.layer.pipe(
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
  Layer.provideMerge(ServerConfig.layerTest(process.cwd(), { prefix: "nabla-page-copies-" })),
  Layer.provideMerge(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)),
);

describe.skipIf(executable === undefined)("a real page", () => {
  it.live("brings what each way of copying took, and nothing that was not pressed", () =>
    Effect.gen(function* () {
      const browser = yield* ServerBrowser.ServerBrowser;
      const manager = yield* Manager.PreviewManager;
      yield* Effect.yieldNow;
      const threadId = ThreadId.make("page-copies");
      const { tabId } = yield* manager.open({ threadId, url: site, runtime: "server" });
      const view = { threadId, tabId, maxWidth: 1280, maxHeight: 800, quality: 70 };
      const person = yield* browser.attachViewer({ ...view, canOperate: true });
      const watcher = yield* browser.attachViewer({ ...view, canOperate: false });
      // What nobody expects comes in the place of what is expected after it.
      const next = Effect.gen(function* () {
        while (true) {
          const item = yield* Queue.take(person.output);
          if (item._tag === "clipboard") return item.text;
        }
      });
      const press = Effect.fn(function* (y: number) {
        const at = { type: "mouse", x: 20, y, button: "left", clickCount: 1 };
        yield* person.input({ ...at, action: "down", buttons: 1 });
        yield* person.input({ ...at, action: "up", buttons: 0 });
      });
      const key = Effect.fn(function* (name: string, code: string, more: object) {
        const at = { type: "key", key: name, code, modifiers: 0, ...more };
        yield* person.input({ ...at, action: "down" });
        yield* person.input({ ...at, action: "up" });
      });
      yield* Effect.promise(() => drawn.promise);

      // The button at 255 copies nothing, and the page tried on its own before any press.
      yield* press(255);
      yield* press(15);
      assert.strictEqual(yield* next, "api 글자");
      yield* key("Enter", "Enter", { keyCode: 13, text: "\r" });
      assert.strictEqual(yield* next, "api 글자", "the button that has the focus, by the keyboard");
      yield* press(55);
      assert.strictEqual(yield* next, "item");
      yield* press(95);
      assert.strictEqual(yield* next, "field");
      yield* press(135);
      assert.strictEqual(yield* next, "event");
      yield* press(175);
      assert.strictEqual(yield* next, "waited");
      yield* press(215);
      yield* key("c", "KeyC", { modifiers: 2 });
      assert.strictEqual(yield* next, "terminal");
      // A password stays in its field.
      yield* press(295);
      yield* key("a", "KeyA", { modifiers: 2 });
      yield* key("c", "KeyC", { modifiers: 2 });
      yield* press(15);
      assert.strictEqual(yield* next, "api 글자");
      // Once it is pressed, a frame may say what it likes, as it could copy it as well.
      yield* press(335);
      let framed = yield* next;
      while (framed === "forged in the frame") framed = yield* next;
      assert.strictEqual(framed, "frame");
      const watched = yield* Queue.clear(watcher.output);
      assert.isFalse(watched.some((item) => item._tag === "clipboard"));
    }).pipe(Effect.scoped, Effect.provide(layer)),
  );
});
