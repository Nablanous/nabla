// @effect-diagnostics nodeBuiltinImport:off - Real local servers stand in for the app and another dev server.
import * as NodeHttp from "node:http";
import type * as NodeNet from "node:net";

import { takeNablaEngineEnvironment } from "@nabla-engine/shared/nablaProviderEnvironment";
import { chromium, type Browser, type Page } from "playwright-core";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vite-plus/test";

import { nablaAppAddresses } from "./appAddresses.ts";

const underNabla = {
  NABLA_CONTROL_PLANE_URL: "http://127.0.0.1:8100",
  NABLA_FRAME_ANCESTORS: "http://127.0.0.1:8100 http://localhost:8100",
};
const THIS_MACHINE = [
  "127.0.0.1",
  "localhost",
  "LOCALHOST",
  "localhost.",
  "app.localhost",
  "app.localhost.",
  "127.1",
  "127.0.0.2",
  "2130706433",
  "0x7f.0.0.1",
  "0.0.0.0",
  "[::1]",
  "[::]",
  "[::ffff:127.0.0.1]",
];

describe("the addresses of the Nabla app", () => {
  it("are none for an engine that runs without Nabla", () => {
    for (const environment of [
      {},
      { NABLA_CONTROL_PLANE_URL: "  " },
      {
        NABLA_FRAME_ANCESTORS: "http://localhost:5173",
        NABLA_APP_ORIGINS: "http://localhost:5173",
      },
    ]) {
      const app = nablaAppAddresses(environment);
      expect(app.browserArgs).toEqual([]);
      expect(app.includes("http://localhost:5173/")).toBe(false);
    }
  });

  it("include every spelling of this machine on the app's ports, and nothing else", () => {
    const app = nablaAppAddresses({ ...underNabla, NABLA_APP_ORIGINS: "http://localhost:5173" });
    for (const host of THIS_MACHINE) {
      for (const port of [8100, 5173]) {
        for (const scheme of ["http", "https", "ws", "wss"]) {
          expect(app.includes(`${scheme}://${host}:${port}/runs?x=1#y`), host).toBe(true);
        }
      }
      expect(app.includes(`http://${host}:3000/`), host).toBe(false);
      expect(app.includes(`http://${host}/`), host).toBe(false);
    }
    for (const other of [
      "http://example.com:8100/",
      "http://localhost.example.com:8100/",
      "http://notlocalhost:8100/",
      "http://192.168.0.2:8100/",
      "about:blank",
      "not an address",
    ]) {
      expect(app.includes(other), other).toBe(false);
    }
  });

  it("include the app's names on a tailnet or an office network, on their own port", () => {
    const app = nablaAppAddresses({
      ...underNabla,
      NABLA_APP_ORIGINS: "https://my-pc.synthetic.ts.net http://my-pc:5173 http://100.64.0.7:5173",
    });
    for (const url of [
      "https://my-pc.synthetic.ts.net/",
      "https://MY-PC.synthetic.ts.net.:443/",
      "http://my-pc:5173/",
      "http://100.64.0.7:5173/",
    ]) {
      expect(app.includes(url), url).toBe(true);
    }
    for (const url of [
      "https://my-pc.synthetic.ts.net:8444/",
      "https://other.synthetic.ts.net/",
      "http://my-pc/",
      // Only the loopback names stand for each other.
      "http://localhost:5173/",
    ]) {
      expect(app.includes(url), url).toBe(false);
    }
  });

  it("never let an origin add a rule of its own", () => {
    const [plain] = nablaAppAddresses(underNabla).browserArgs;
    expect(
      nablaAppAddresses({
        ...underNabla,
        NABLA_APP_ORIGINS:
          "http://a,EXCLUDE:1 http://*.example.com http://a%2Cb/ ftp://x 'none' http://u:p@y",
      }).browserArgs,
    ).toEqual([plain]);
  });

  it("come from what the server took out of its environment at entry", () => {
    try {
      takeNablaEngineEnvironment({ ...underNabla });
      expect(nablaAppAddresses().includes("http://localhost:8100/")).toBe(true);
    } finally {
      takeNablaEngineEnvironment({});
    }
    expect(nablaAppAddresses().includes("http://localhost:8100/")).toBe(false);
  });
});

describe("a browser started with these switches", () => {
  const reached: Array<string> = [];
  const servers: Array<NodeHttp.Server> = [];
  let browser: Browser;
  let page: Page;
  let app = "";
  let other = "";

  const listen = async (answer: NodeHttp.RequestListener) => {
    const server = NodeHttp.createServer(answer);
    server.on("upgrade", (request, socket) => {
      answer(request, new NodeHttp.ServerResponse(request));
      socket.destroy();
    });
    servers.push(server);
    await new Promise<void>((done) => server.listen(0, "127.0.0.1", done));
    return `http://127.0.0.1:${(server.address() as NodeNet.AddressInfo).port}`;
  };

  beforeAll(async () => {
    app = await listen((request, response) => {
      reached.push(request.url ?? "");
      response.end("<title>app</title>");
    });
    other = await listen((request, response) => {
      const to = new URL(request.url ?? "/", "http://other").searchParams.get("to");
      if (to) response.writeHead(302, { location: to }).end();
      else response.setHeader("content-type", "text/html").end("<title>other</title>");
    });
    browser = await chromium.launch({
      headless: true,
      args: [...nablaAppAddresses({ NABLA_CONTROL_PLANE_URL: app }).browserArgs],
    });
  });
  // A refused navigation still shows its error page a moment later, so no page is used twice.
  beforeEach(async () => {
    reached.length = 0;
    page = await browser.newPage();
  });
  afterEach(async () => {
    await page.close();
  });
  afterAll(async () => {
    await browser?.close();
    for (const server of servers) {
      server.close();
      server.closeAllConnections();
    }
  });

  it("still opens another server of this machine", async () => {
    await page.goto(other);
    expect(await page.title()).toBe("other");
  });

  it.each(THIS_MACHINE)("does not open the app as %s", async (host) => {
    const url = `http://${host}:${new URL(app).port}/`;
    await expect(page.goto(url)).rejects.toThrow("ERR_NAME_NOT_RESOLVED");
    expect(reached).toEqual([]);
  });

  it("does not follow a redirect to the app", async () => {
    await expect(page.goto(`${other}/?to=${encodeURIComponent(app)}`)).rejects.toThrow(
      "ERR_NAME_NOT_RESOLVED",
    );
    expect(reached).toEqual([]);
  });

  it("does not reach the app from a page: frame, request, socket, popup or script", async () => {
    await page.goto(other);
    const target = JSON.stringify(app);
    const said = await page.evaluate(`(async (app) => {
      const frame = document.createElement("iframe");
      const framed = new Promise((done) => frame.addEventListener("load", done));
      frame.src = app + "/frame";
      document.body.append(frame);
      await framed;
      const socket = new WebSocket(app.replace("http", "ws") + "/socket");
      const socketed = new Promise((done) => {
        socket.addEventListener("open", () => done("open"));
        socket.addEventListener("error", () => done("refused"));
      });
      const fetched = await fetch(app + "/fetch", { mode: "no-cors" }).then(
        () => "sent",
        () => "refused",
      );
      return [fetched, await socketed];
    })(${target})`);
    expect(said).toEqual(["refused", "refused"]);

    const popup = page.waitForEvent("popup");
    const popupRefused = page
      .context()
      .waitForEvent("requestfailed", (request) => request.url() === `${app}/popup`);
    await page.evaluate(`void window.open(${target} + "/popup")`);
    await popupRefused;
    await (await popup).close();

    const moveRefused = page.waitForEvent("requestfailed");
    await page.evaluate(`void location.assign(${target} + "/moved")`);
    await moveRefused;
    expect(reached).toEqual([]);
  });
});
