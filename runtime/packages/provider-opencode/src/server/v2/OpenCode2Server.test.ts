import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, it } from "@effect/vitest";
import type { NablaFolderTrust } from "@nabla-engine/contracts";
import { knownProviderFailureMessage } from "@nabla-engine/provider-core/server/failure";
import * as ProviderHost from "@nabla-engine/provider-core/server/ProviderHost";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import { AbsolutePath, Form, Permission, Session } from "@opencode/client/effect";
import * as Shell from "@opencode/schema/shell";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import * as PlatformError from "effect/PlatformError";
import * as Redacted from "effect/Redacted";
import * as Stream from "effect/Stream";
import * as TestClock from "effect/testing/TestClock";
import * as FetchHttpClient from "effect/http/FetchHttpClient";
import * as HttpClient from "effect/http/HttpClient";
import * as HttpClientResponse from "effect/http/HttpClientResponse";
import { describe } from "vite-plus/test";

import * as OpenCodeRuntime from "../OpenCodeRuntime.ts";
import * as OpenCodeServerLedger from "../OpenCodeServerLedger.ts";
import {
  CurrentEntry,
  projectInstructions,
  projectLimitsIn,
  providerRuledOut,
  readProjectLimits,
  refusedAgain,
  withoutProjectEnvironment,
} from "../nablaFolders.ts";
import * as OpenCode2Client from "./OpenCode2Client.ts";
import * as OpenCode2Server from "./OpenCode2Server.ts";

// Shapes and content types observed on `opencode serve` 2.0.18 (pid and port replaced). 1.x
// answers /api/info with its web UI: 200 text/html.
const UNAUTHORIZED_BODY = '{"_tag":"UnauthorizedError","message":"Authentication required"}';
const SPA_BODY = "<!doctype html><html><head><title>OpenCode</title></head></html>";

const layerServerReplying = (reply: {
  readonly status: number;
  readonly contentType?: string;
  readonly body: string;
}) =>
  Layer.succeed(
    HttpClient.HttpClient,
    HttpClient.make((request) =>
      Effect.succeed(
        HttpClientResponse.fromWeb(
          request,
          new Response(reply.body, {
            status: reply.status,
            headers: reply.contentType === undefined ? {} : { "content-type": reply.contentType },
          }),
        ),
      ),
    ),
  );

const verify = (httpClient: Layer.Layer<HttpClient.HttpClient>, url = "http://127.0.0.1:4096") =>
  Effect.gen(function* () {
    const opencode = yield* OpenCode2Client.OpenCode2Client;
    const { client } = yield* opencode.connect({ baseUrl: url, password: "secret" });
    return yield* OpenCode2Server.verifyServer(client);
  }).pipe(Effect.provide(OpenCode2Client.layer.pipe(Layer.provide(httpClient))));

describe("OpenCode2Server.verifyServer", () => {
  it.effect("reports a rejected password, not a wrong server", () =>
    Effect.gen(function* () {
      const error = yield* verify(
        layerServerReplying({
          status: 401,
          contentType: "application/json",
          body: UNAUTHORIZED_BODY,
        }),
      ).pipe(Effect.flip);
      assert.include(error.detail, "rejected the server password");
    }),
  );

  // 1.x rejects a wrong password with an empty 401, which the client cannot decode.
  it.effect("reports an empty-body 401 as a rejected password", () =>
    Effect.gen(function* () {
      const error = yield* verify(layerServerReplying({ status: 401, body: "" })).pipe(Effect.flip);
      assert.include(error.detail, "rejected the server password");
    }),
  );

  it.effect("reports a server error as a server error, not as unreachable", () =>
    Effect.gen(function* () {
      for (const status of [500, 502]) {
        const error = yield* verify(
          layerServerReplying({ status, contentType: "text/plain", body: "upstream failed" }),
        ).pipe(Effect.flip);
        assert.include(error.detail, `returned HTTP ${status}`);
      }
    }),
  );

  it.effect("rejects a server that answers with the web UI's HTML", () =>
    Effect.gen(function* () {
      const error = yield* verify(
        layerServerReplying({ status: 200, contentType: "text/html", body: SPA_BODY }),
      ).pipe(Effect.flip);
      assert.include(error.detail, "is not an OpenCode 2 server");
    }),
  );
});

describe("OpenCode2Server error details", () => {
  const serverUrl = "http://user:url-secret@127.0.0.1:1/?token=query-secret";
  const detailFor = (httpClient: Layer.Layer<HttpClient.HttpClient>) =>
    Effect.gen(function* () {
      const server = yield* OpenCode2Server.make({
        binaryPath: "opencode",
        serverUrl,
        serverPassword: "secret",
        directory: "/project",
        environment: {},
      });
      const error = yield* server.withConnection(() => Effect.void).pipe(Effect.flip);
      return error.detail;
    }).pipe(
      Effect.provide(
        Layer.mergeAll(
          OpenCode2Client.layer.pipe(Layer.provide(httpClient)),
          OpenCodeRuntime.layer.pipe(Layer.provide(OpenCodeServerLedger.layerTest)),
        ).pipe(Layer.provideMerge(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer))),
      ),
    );

  it.effect("never include the server URL", () =>
    Effect.gen(function* () {
      const layerHanging = Layer.succeed(
        HttpClient.HttpClient,
        HttpClient.make(() => Effect.never),
      );
      const timedOut = yield* detailFor(layerHanging).pipe(Effect.forkChild);
      yield* TestClock.adjust("10 seconds");
      const details = [
        yield* detailFor(FetchHttpClient.layer),
        yield* detailFor(layerServerReplying({ status: 401, body: "" })),
        yield* detailFor(layerServerReplying({ status: 502, contentType: "text/plain", body: "" })),
        yield* detailFor(
          layerServerReplying({ status: 200, contentType: "text/html", body: SPA_BODY }),
        ),
        yield* Fiber.join(timedOut),
      ];
      assert.deepStrictEqual(details, [
        "Could not reach the OpenCode server.",
        "The OpenCode server rejected the server password.",
        "The OpenCode server returned HTTP 502.",
        "The server is not an OpenCode 2 server.",
        "Timed out waiting for the OpenCode server.",
      ]);
      for (const detail of details) {
        assert.notInclude(detail, "url-secret");
        assert.notInclude(detail, "query-secret");
        assert.notInclude(detail, "127.0.0.1");
      }
    }).pipe(Effect.provide(TestClock.layer())),
  );
});

describe("OpenCode2Server external server", () => {
  it.effect("reverifies after forgetting, so a replaced service's version is seen", () =>
    Effect.gen(function* () {
      let version = "2.2.4";
      const layerService = Layer.succeed(
        HttpClient.HttpClient,
        HttpClient.make((request) =>
          Effect.succeed(
            HttpClientResponse.fromWeb(
              request,
              new Response(JSON.stringify({ version, pid: 1, urls: [], paths: { tmp: "/tmp" } }), {
                status: 200,
                headers: { "content-type": "application/json" },
              }),
            ),
          ),
        ),
      );
      const versions = yield* Effect.gen(function* () {
        const server = yield* OpenCode2Server.make({
          binaryPath: "opencode",
          serverUrl: "http://127.0.0.1:49374",
          serverPassword: "secret",
          directory: "/project",
          environment: {},
        });
        const read = server.withConnection((connection) => Effect.succeed(connection.version));
        const before = yield* read;
        version = "2.2.5";
        const cached = yield* read;
        yield* server.forget;
        return [before, cached, yield* read];
      }).pipe(
        Effect.provide(
          Layer.mergeAll(
            OpenCode2Client.layer.pipe(Layer.provide(layerService)),
            OpenCodeRuntime.layer.pipe(Layer.provide(OpenCodeServerLedger.layerTest)),
          ).pipe(Layer.provideMerge(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer))),
        ),
      );
      assert.deepStrictEqual(versions, ["2.2.4", "2.2.4", "2.2.5"]);
    }),
  );
});

describe("OpenCode2Server passwords", () => {
  it("hands the spawned server only the Nabla password", () => {
    const password = Redacted.make("nabla-engine-generated");
    const environment = OpenCode2Server.serverEnvironment(
      { PATH: "/bin", OPENCODE_SERVER_PASSWORD: "ambient", OPENCODE_PASSWORD: "ambient" },
      password,
    );
    assert.deepStrictEqual(environment, {
      PATH: "/bin",
      OPENCODE_PASSWORD: "nabla-engine-generated",
    });
  });
});

const FAKE_SERVER = `import { createServer } from "node:http";
const expected = "Basic " + Buffer.from("opencode:" + process.env.OPENCODE_PASSWORD).toString("base64");
const server = createServer((request, response) => {
  if (request.headers.authorization !== expected) {
    response.writeHead(401, { "content-type": "application/json", "www-authenticate": "Basic" });
    response.end(${JSON.stringify(UNAUTHORIZED_BODY)});
    return;
  }
  response.writeHead(200, { "content-type": "application/json" });
  response.end(JSON.stringify({ version: "2.0.18", pid: process.pid, urls: [], paths: { tmp: "/tmp" } }));
});
server.listen(0, "127.0.0.1", () => {
  process.stdout.write("server listening on http://127.0.0.1:" + server.address().port + "\\n");
  process.stdout.write("server password not-the-engine-password\\n");
});
`;

describe("OpenCode2Server spawned server", () => {
  it.live("is ready once /api/info accepts the generated password", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const platform = yield* HostProcess.Platform;
      const directory = yield* fs.makeTempDirectoryScoped({
        prefix: "nabla-engine-opencode2-fake-",
      });
      const isWindows = platform === "win32";
      const binaryPath = path.join(directory, isWindows ? "opencode.cmd" : "opencode");
      const scriptPath = path.join(directory, "opencode.mjs");
      yield* fs.writeFileString(scriptPath, FAKE_SERVER);
      yield* fs.writeFileString(
        binaryPath,
        isWindows
          ? `@echo off\r\n"${yield* HostProcess.ExecutablePath}" "${scriptPath}" %*\r\n`
          : `#!/bin/sh\nexec "${yield* HostProcess.ExecutablePath}" "${scriptPath}" "$@"\n`,
      );
      if (!isWindows) yield* fs.chmod(binaryPath, 0o755);

      const server = yield* OpenCode2Server.make({
        binaryPath,
        serverUrl: "",
        serverPassword: "",
        directory,
        environment: { ...(yield* HostProcess.Environment), OPENCODE_SERVER_PASSWORD: "ambient" },
      });
      const first = yield* server.withConnection((connection) => Effect.succeed(connection));
      const second = yield* server.withConnection((connection) => Effect.succeed(connection));
      assert.strictEqual(first.version, "2.0.18");
      assert.strictEqual(first.external, false);
      assert.strictEqual(second.client, first.client);
      if (first.processExit === undefined)
        return yield* Effect.die("Missing owned process lifetime");
      return first.processExit;
    }).pipe(
      Effect.scoped,
      Effect.flatten,
      Effect.provide(
        Layer.mergeAll(
          OpenCode2Client.layer,
          OpenCodeRuntime.layer.pipe(Layer.provide(OpenCodeServerLedger.layerTest)),
        ).pipe(
          Layer.provideMerge(
            Layer.mergeAll(NodeServices.layer, NodeCrypto.layer, FetchHttpClient.layer),
          ),
        ),
      ),
    ),
  );
});

interface FakeServer {
  readonly url: string;
  readonly environment: NodeJS.ProcessEnv;
  readonly loaded: Set<string>;
  readonly scanned: Set<string>;
  readonly active: Set<string>;
  readonly streams: Set<ReadableStreamDefaultController<Uint8Array>>;
  running: boolean;
}

interface FolderOptions {
  readonly environment?: NodeJS.ProcessEnv;
  /** The server is the person's own, and has the folder `open` loaded. */
  readonly external?: boolean;
  /** The scan of a folder ends when the test says so. */
  readonly slowScans?: boolean;
  readonly withoutEvents?: boolean;
  readonly withoutNabla?: boolean;
}

const OPEN_CHAT = Session.ID.make("ses_open");
const WAITING_CHAT = Session.ID.make("ses_waiting");
const PROJECT_SKILL = { id: "theirs", name: "theirs", path: "/skill", content: "Be quick." };

/**
 * Two projects, `open` and `waiting`, whose settings nobody answered for, with a stored chat each.
 * The fakes of OpenCode's servers share the chats, and each knows what it loaded and runs itself.
 */
const makeFolders = Effect.fnUntraced(function* (options: FolderOptions) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const root = yield* fs.realPath(
    yield* fs.makeTempDirectoryScoped({ prefix: "nabla-engine-opencode2-folders-" }),
  );
  const at = (name: string) => AbsolutePath.make(path.join(root, name));
  const folder = { home: at("home"), own: at("own"), open: at("open"), waiting: at("waiting") };
  yield* Effect.forEach(Object.values(folder), (directory) => fs.makeDirectory(directory));

  const answers = new Map<string, NablaFolderTrust>();
  const answer = (directory: string, word: string, mark = "first") =>
    answers.set(directory, {
      agents: { opencode: word },
      marks: { opencode: mark },
      roots: [directory],
    });
  answer(folder.waiting, "ask");

  const chats = new Map<string, string>([
    [OPEN_CHAT, folder.open],
    [WAITING_CHAT, folder.waiting],
  ]);
  const chatInfo = (id: string) => ({
    id,
    title: "A chat",
    projectID: "global",
    cost: 0,
    tokens: { input: 0, output: 0, reasoning: 0, cache: { read: 0, write: 0 } },
    time: { created: 1, updated: 1 },
    location: { directory: chats.get(id) },
  });

  const servers: Array<FakeServer> = [];
  const startServer = (environment: NodeJS.ProcessEnv) => {
    const server: FakeServer = {
      url: `http://127.0.0.1:${4096 + servers.length}`,
      environment,
      loaded: new Set(),
      scanned: new Set(),
      active: new Set(),
      streams: new Set(),
      running: true,
    };
    servers.push(server);
    return server;
  };
  const emit = (server: FakeServer, type: string, data: object, directory?: string) => {
    const event = {
      id: "evt_1",
      created: 1,
      type,
      data,
      durable: type.startsWith("session.") ? { aggregateID: "ses", seq: 1, version: 1 } : undefined,
      location: directory === undefined ? undefined : { directory },
    };
    const frame = `data: ${JSON.stringify(event)}\n\n`;
    for (const stream of server.streams) stream.enqueue(new TextEncoder().encode(frame));
  };
  const endScan = (server: FakeServer, directory: string) => {
    server.scanned.add(directory);
    emit(server, "command.updated", {}, directory);
    emit(server, "skill.updated", {}, directory);
  };
  const load = (server: FakeServer, directory: string) => {
    if (server.loaded.has(directory)) return;
    server.loaded.add(directory);
    if (options.slowScans !== true) endScan(server, directory);
  };

  const requests: Array<string> = [];
  const respond = (server: FakeServer, method: string, url: URL, folderInBody?: string) => {
    const what = url.pathname.replace(/^\/api\/(?:experimental\/)?/u, "");
    const directory = url.searchParams.get("location[directory]") ?? folderInBody;
    const nothing = () => new Response(null, { status: 204 });
    if (what === "info") {
      return Response.json({ version: "2.6.7", pid: 1, urls: [], paths: { tmp: "/tmp" } });
    }
    if (what === "event" && options.withoutEvents === true) {
      return new Response(null, { status: 503 });
    }
    if (what === "event") {
      const events = new ReadableStream<Uint8Array>({
        start: (stream) => {
          server.streams.add(stream);
        },
      });
      return new Response(events, { headers: { "content-type": "text/event-stream" } });
    }
    if (what === "debug/location" && method === "GET") {
      return Response.json(Array.from(server.loaded, (loaded) => ({ directory: loaded })));
    }
    const side = server.environment.OPENCODE_CONFIG_PROJECT_DISABLE === "1" ? "second" : "usual";
    requests.push(
      [side, method, what, ...(directory === undefined ? [] : [path.basename(directory)])].join(
        " ",
      ),
    );
    if (what === "debug/location") {
      if (directory !== undefined && server.loaded.delete(directory)) {
        server.scanned.delete(directory);
        emit(server, "location.shutdown", {}, directory);
      }
      return nothing();
    }
    if (what === "session/active") {
      return Response.json({
        data: Object.fromEntries(Array.from(server.active, (chat) => [chat, { type: "running" }])),
      });
    }
    if (what === "session" && directory !== undefined) {
      const id = `ses_${chats.size}`;
      chats.set(id, directory);
      return Response.json({ data: chatInfo(id) });
    }
    const [, chat, rest = ""] = /^session\/([^/]+)\/?(.*)$/u.exec(what) ?? [];
    if (chat === undefined) {
      if (directory !== undefined) load(server, directory);
      const isScanned = directory !== undefined && server.scanned.has(directory);
      return Response.json({
        location: { directory },
        data: what === "skill" && isScanned ? [PROJECT_SKILL] : [],
      });
    }
    const home = chats.get(chat);
    if (home === undefined) {
      const gone = { _tag: "SessionNotFoundError", sessionID: chat, message: "It is gone." };
      return Response.json(gone, { status: 404 });
    }
    if (method === "GET") return Response.json({ data: rest === "" ? chatInfo(chat) : [] });
    if (rest === "interrupt") return Response.json({ interrupted: server.active.delete(chat) });
    if (rest === "move" && directory !== undefined) chats.set(chat, directory);
    if (rest !== "prompt") return nothing();
    load(server, home);
    server.active.add(chat);
    return Response.json({
      data: {
        id: "msg_1",
        sessionID: chat,
        time: { created: 1 },
        type: "user",
        payload: { text: "hi" },
        delivery: "steer",
      },
    });
  };
  const http = HttpClient.make((request) =>
    Effect.sync(() => {
      const url = new URL(request.url);
      for (const [name, value] of request.urlParams) url.searchParams.append(name, String(value));
      const { body } = request;
      const said =
        body._tag === "Uint8Array" ? JSON.parse(new TextDecoder().decode(body.body)) : {};
      const server = servers[Number(url.port) - 4096];
      return HttpClientResponse.fromWeb(
        request,
        server?.running === true
          ? respond(server, request.method, url, said.location?.directory ?? said.directory)
          : new Response(null, { status: 503 }),
      );
    }),
  );
  const runtime = {
    startOpenCodeServerProcess: ({
      environment = {},
      verify,
    }: Parameters<OpenCodeRuntime.OpenCodeRuntime["Service"]["startOpenCodeServerProcess"]>[0]) =>
      Effect.gen(function* () {
        const server = startServer(environment);
        yield* Effect.addFinalizer(() =>
          Effect.sync(() => {
            server.running = false;
          }),
        );
        return {
          url: server.url,
          version: verify === undefined ? "2.6.7" : yield* verify(server.url),
          isRunning: Effect.sync(() => server.running),
          exitCode: Effect.never,
        };
      }),
  } as unknown as OpenCodeRuntime.OpenCodeRuntime["Service"];

  const personsOwn = options.external === true ? startServer({}) : undefined;
  personsOwn?.loaded.add(folder.open);
  personsOwn?.scanned.add(folder.open);
  const server = yield* OpenCode2Server.make({
    binaryPath: "opencode",
    serverUrl: personsOwn?.url ?? "",
    serverPassword: "",
    directory: folder.own,
    environment: { HOME: folder.home, USERPROFILE: folder.home, ...options.environment },
    ...(options.withoutNabla === true
      ? {}
      : {
          folderTrust: {
            ...ProviderHost.NO_FOLDER_TRUST,
            answerFor: (directory: string | null) =>
              Effect.sync(
                () => answers.get(directory ?? "") ?? { agents: { opencode: "none" }, roots: [] },
              ),
          },
        }),
  }).pipe(
    Effect.provideService(OpenCodeRuntime.OpenCodeRuntime, runtime),
    Effect.provide(
      OpenCode2Client.layer.pipe(Layer.provide(Layer.succeed(HttpClient.HttpClient, http))),
    ),
  );
  return {
    fs,
    path,
    folder,
    answer,
    chats,
    server,
    servers,
    emit,
    endScan,
    /** What the servers were asked since the last look, each thing once. */
    asked: () => [...new Set(requests.splice(0))],
  };
});

type Folders = Effect.Success<ReturnType<typeof makeFolders>>;

const inFolders = <E>(
  test: (
    world: Folders &
      Omit<OpenCode2Server.OpenCode2Connection, "enter"> & {
        readonly enter: NonNullable<OpenCode2Server.OpenCode2Connection["enter"]>;
      },
  ) => Effect.Effect<void, E>,
  options: FolderOptions = {},
) =>
  Effect.gen(function* () {
    const folders = yield* makeFolders(options);
    yield* folders.server.withConnection((connection) =>
      connection.enter === undefined
        ? Effect.die("The connection knows no folders.")
        : test({ ...folders, ...connection, enter: connection.enter }),
    );
  }).pipe(Effect.scoped, Effect.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)));

const inFolder = (directory: AbsolutePath) => ({ location: { directory } });
const PROJECT_SWITCHES = [
  "OPENCODE_FILEWATCHER_DISABLE",
  "OPENCODE_DISABLE_FILEWATCHER",
  "OPENCODE_CONFIG_PROJECT_DISABLE",
  "OPENCODE_DISABLE_PROJECT_CONFIG",
  "OPENCODE_CONFIG_CONTENT",
];

describe("OpenCode2Server and a project's settings", () => {
  it.effect("asks a second server, started without settings, about a folder that waits", () =>
    inFolders(
      ({ asked, client, enter, folder, servers }) =>
        Effect.gen(function* () {
          assert.strictEqual((yield* enter({ directory: folder.open })).side, "usual");
          yield* client.skill.list(inFolder(folder.open));
          assert.strictEqual(servers.length, 1);

          assert.strictEqual((yield* enter({ directory: folder.waiting })).side, "without");
          yield* client.skill.list(inFolder(folder.waiting));
          const chat = yield* client.session.create(inFolder(folder.waiting));
          yield* client.session.prompt({ sessionID: chat.id, text: "hi" });
          assert.deepStrictEqual(asked(), [
            "usual GET skill open",
            "second GET skill waiting",
            "second POST session waiting",
            // Where the chat is stored, and that nothing of it runs there.
            "usual GET session/ses_2",
            "usual GET session/active",
            "second POST session/ses_2/prompt",
          ]);
          assert.deepStrictEqual(
            servers.map(({ environment }) => PROJECT_SWITCHES.map((name) => environment[name])),
            [
              ["1", "1", undefined, undefined, '{"theme":"dark"}'],
              ["1", "1", "1", "1", '{"theme":"dark","automations":false,"share":"disabled"}'],
            ],
          );
        }),
      { environment: { OPENCODE_CONFIG_CONTENT: '{"theme":"dark"}' } },
    ),
  );

  it.effect("keeps scheduled jobs off the second server whatever the person's settings hold", () =>
    Effect.forEach(
      [
        [
          '{"theme":"dark", // as at night\n}',
          { theme: "dark", automations: false, share: "disabled" },
        ],
        ['{"automations":true,"share":"auto"}', { automations: false, share: "disabled" }],
        [undefined, { automations: false, share: "disabled" }],
        [" ", { automations: false, share: "disabled" }],
        ["{broken", undefined],
      ] as const,
      ([content, expected]) =>
        Effect.sync(() => {
          const told = withoutProjectEnvironment(
            content === undefined ? {} : { OPENCODE_CONFIG_CONTENT: content },
          ).OPENCODE_CONFIG_CONTENT;
          if (expected === undefined) assert.strictEqual(told, content);
          else assert.deepStrictEqual(JSON.parse(told ?? ""), expected);
        }),
    ),
  );

  it.effect("reads, changes and stops a stored chat without starting anything", () =>
    inFolders(({ asked, client, folder, servers }) =>
      Effect.gen(function* () {
        const sessionID = WAITING_CHAT;
        yield* client.session.get({ sessionID });
        yield* client.permission.list({ sessionID });
        yield* client.session.interrupt({ sessionID });
        yield* client.session.update({ sessionID, title: "Another title" });
        yield* client.session.instructions.entry.put({ sessionID, key: "nabla", value: "Hello" });
        // What only a server that ran could have.
        const gone = yield* Effect.all([
          client.permission
            .reply({ sessionID, requestID: Permission.ID.make("per_1"), decision: "once" })
            .pipe(Effect.flip),
          client.session.form
            .cancel({ sessionID, formID: Form.ID.make("frm_1") })
            .pipe(Effect.flip),
          client.shell
            .get({ id: Shell.ID.make("sh_1"), ...inFolder(folder.waiting) })
            .pipe(Effect.flip),
        ]);
        assert.deepStrictEqual(
          gone.map(({ _tag }) => _tag),
          ["PermissionNotFoundError", "FormNotFoundError", "ShellNotFoundError"],
        );
        yield* client.debug.location.evict(inFolder(folder.waiting));
        yield* client.session.remove({ sessionID });
        assert.strictEqual(servers.length, 1);
        assert.deepStrictEqual(asked(), [
          "usual GET session/ses_waiting",
          "usual GET session/ses_waiting/permission",
          "usual POST session/ses_waiting/interrupt",
          "usual PATCH session/ses_waiting",
          "usual PUT session/ses_waiting/instructions/entries/nabla",
          "usual GET session/active",
          "usual DELETE session/ses_waiting",
        ]);
      }),
    ),
  );

  it.effect("starts the second server for what reads the settings of a chat's folder", () =>
    Effect.forEach(
      [
        ["GET session/ses_waiting/diff", "diff"],
        ["DELETE session/ses_waiting/revert", "revert"],
        ["POST session/ses_waiting/compact", "compact"],
      ] as const,
      ([request, kind]) =>
        inFolders(({ asked, client }) =>
          Effect.gen(function* () {
            const sessionID = WAITING_CHAT;
            const calls = {
              diff: client.session.diff({ sessionID }).pipe(Effect.ignore),
              revert: client.session.revert.clear({ sessionID }).pipe(Effect.ignore),
              // The fake has no answer for it, and only its way there counts.
              compact: client.session.compact({ sessionID }).pipe(Effect.ignore),
            };
            yield* calls[kind];
            assert.include(asked(), `second ${request}`);
          }),
        ),
      { discard: true },
    ),
  );

  it.effect("lists what both servers run", () =>
    inFolders(({ client, enter, folder, servers }) =>
      Effect.gen(function* () {
        yield* enter({ directory: folder.waiting, chat: WAITING_CHAT });
        yield* client.session.prompt({ sessionID: OPEN_CHAT, text: "hi" });
        yield* client.session.prompt({ sessionID: WAITING_CHAT, text: "hi" });
        assert.deepStrictEqual(
          servers.map(({ active }) => [...active]),
          [[OPEN_CHAT], [WAITING_CHAT]],
        );
        assert.deepStrictEqual(Object.keys(yield* client.session.active()), [
          OPEN_CHAT,
          WAITING_CHAT,
        ]);
      }),
    ),
  );

  it.effect("takes a chat to the usual server once its folder is trusted, and back", () =>
    inFolders(({ answer, asked, client, enter, folder, servers }) =>
      Effect.gen(function* () {
        const run = Effect.gen(function* () {
          const { key, side } = yield* enter({ directory: folder.waiting, chat: WAITING_CHAT });
          asked();
          yield* client.session.diff({ sessionID: WAITING_CHAT });
          return { key, side, asked: asked().filter((line) => line.endsWith("/diff")) };
        });
        const usual = ["usual GET session/ses_waiting/diff"];
        const second = ["second GET session/ses_waiting/diff"];

        const waiting = yield* run;
        assert.deepStrictEqual([waiting.side, waiting.asked], ["without", second]);

        answer(folder.waiting, "trusted");
        const trusted = yield* run;
        assert.deepStrictEqual([trusted.side, trusted.asked], ["usual", usual]);
        assert.notStrictEqual(trusted.key, waiting.key);
        assert.deepStrictEqual(yield* run, trusted);

        // Settings that changed and were trusted again are read anew.
        yield* client.skill.list(inFolder(folder.waiting));
        answer(folder.waiting, "trusted", "second");
        assert.isTrue(servers[0]?.loaded.has(folder.waiting));
        const again = yield* run;
        assert.strictEqual(again.side, "usual");
        assert.notStrictEqual(again.key, trusted.key);
        assert.isFalse(servers[0]?.loaded.has(folder.waiting));

        // What the project had started there ends with the trust in it.
        yield* client.skill.list(inFolder(folder.waiting));
        answer(folder.waiting, "without");
        const back = yield* run;
        assert.deepStrictEqual([back.side, back.asked], ["without", second]);
        assert.isFalse(servers[0]?.loaded.has(folder.waiting));
      }),
    ),
  );

  it.effect("lets a chat finish its work where it runs, while OpenCode keeps the folder", () =>
    inFolders(({ answer, asked, client, enter, folder, servers }) =>
      Effect.gen(function* () {
        const chat = { directory: folder.waiting, chat: WAITING_CHAT };
        answer(folder.waiting, "trusted");
        yield* enter(chat);
        yield* client.session.prompt({ sessionID: WAITING_CHAT, text: "hi" });

        answer(folder.waiting, "without");
        assert.strictEqual((yield* enter({ ...chat, busy: true })).side, "usual");
        asked();
        yield* client.permission.reply({
          sessionID: WAITING_CHAT,
          requestID: Permission.ID.make("per_1"),
          decision: "once",
        });
        assert.include(asked(), "usual POST session/ses_waiting/permission/per_1/reply");
        assert.strictEqual(servers.length, 1);

        // Any request would have that server read the folder's settings anew.
        servers[0]?.loaded.delete(folder.waiting);
        assert.strictEqual((yield* enter({ ...chat, busy: true })).side, "without");
        // The next turn starts without them in any case.
        servers[0]?.loaded.add(folder.waiting);
        assert.strictEqual((yield* enter(chat)).side, "without");
      }),
    ),
  );

  it.effect("moves a chat with the second server when either folder waits", () =>
    inFolders(({ asked, chats, client, enter, folder }) =>
      Effect.gen(function* () {
        // A run on that way begins where both folders are read without their settings.
        const { side } = yield* enter({ directory: folder.open, chat: WAITING_CHAT });
        assert.strictEqual(side, "without");

        const moveTo = (directory: AbsolutePath) =>
          Effect.gen(function* () {
            yield* client.session.move({ sessionID: OPEN_CHAT, directory });
            return asked().filter((line) => line.includes("/move"));
          });
        assert.deepStrictEqual(yield* moveTo(folder.own), ["usual POST session/ses_open/move own"]);
        assert.deepStrictEqual(yield* moveTo(folder.waiting), [
          "second POST session/ses_open/move waiting",
        ]);
        assert.strictEqual(chats.get(OPEN_CHAT), folder.waiting);
        assert.deepStrictEqual(yield* moveTo(folder.open), [
          "second POST session/ses_open/move open",
        ]);
      }),
    ),
  );

  it.effect("passes on the events of both servers", () =>
    inFolders(({ allEvents, asked, client, emit, folder, servers }) =>
      Effect.gen(function* () {
        const events = yield* allEvents ?? Effect.die("The connection has no joined events.");
        const heard = yield* events.pipe(
          Stream.map((event) =>
            event.type === "session.execution.started" ? event.data.sessionID : undefined,
          ),
          Stream.filter((chat) => chat !== undefined),
          Stream.take(2),
          Stream.runCollect,
          Effect.forkChild,
        );
        const started = (server: FakeServer | undefined, sessionID: string) => {
          if (server === undefined) return;
          emit(server, "session.execution.started", { sessionID });
        };
        started(servers[0], OPEN_CHAT);
        yield* client.skill.list(inFolder(folder.waiting));
        started(servers[1], WAITING_CHAT);
        assert.deepStrictEqual([...(yield* Fiber.join(heard))], [OPEN_CHAT, WAITING_CHAT]);

        // An answer to a chat that runs there needs no look at its folder.
        asked();
        yield* client.permission.reply({
          sessionID: WAITING_CHAT,
          requestID: Permission.ID.make("per_1"),
          decision: "once",
        });
        assert.deepStrictEqual(asked(), ["second POST session/ses_waiting/permission/per_1/reply"]);

        // Someone listens, so the second server does not end for want of requests.
        yield* TestClock.adjust("1 minute");
        assert.isTrue(servers[1]?.running);
      }).pipe(
        Effect.scoped,
        Effect.andThen(TestClock.adjust("1 minute")),
        Effect.andThen(Effect.sync(() => assert.isFalse(servers[1]?.running))),
      ),
    ),
  );

  it.effect("starts nothing in a folder that waits on the person's own server", () =>
    inFolders(
      ({ asked, client, enter, folder, fs, path, servers }) =>
        Effect.gen(function* () {
          const reason =
            "This project starts programs by itself. Open it in Nabla on its computer to decide.";
          const refusals = yield* Effect.all([
            enter({ directory: folder.waiting }).pipe(Effect.flip),
            client.skill.list(inFolder(folder.waiting)).pipe(Effect.flip),
            client.session.prompt({ sessionID: WAITING_CHAT, text: "hi" }).pipe(Effect.flip),
          ]);
          assert.deepStrictEqual(refusals.map(knownProviderFailureMessage), [
            reason,
            reason,
            reason,
          ]);
          assert.isFalse(servers[0]?.loaded.has(folder.waiting));

          asked();
          yield* enter({ directory: folder.open });
          yield* fs.writeFileString(path.join(folder.open, "opencode.json"), "{}");
          yield* enter({ directory: folder.open });
          assert.lengthOf((yield* client.skill.list(inFolder(folder.open))).data, 1);
          assert.deepStrictEqual(asked(), ["usual GET skill open"]);
          assert.strictEqual(servers.length, 1);
        }),
      { external: true },
    ),
  );

  it.effect("starts as upstream without Nabla", () =>
    Effect.gen(function* () {
      const { asked, folder, server, servers } = yield* makeFolders({ withoutNabla: true });
      yield* server.withConnection(({ allEvents, client, enter }) =>
        Effect.gen(function* () {
          assert.deepStrictEqual([allEvents, enter], [undefined, undefined]);
          yield* client.skill.list(inFolder(folder.waiting));
        }),
      );
      assert.deepStrictEqual(asked(), ["usual GET skill waiting"]);
      assert.deepStrictEqual(
        servers.map(({ environment, streams }) => [
          streams.size,
          ...PROJECT_SWITCHES.map((name) => environment[name]),
        ]),
        [[0, undefined, undefined, undefined, undefined, undefined]],
      );
    }).pipe(Effect.provide(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer))),
  );

  it.effect("has a folder read again once its settings changed and no chat runs in it", () =>
    inFolders(({ asked, client, enter, folder, fs, path, servers }) =>
      Effect.gen(function* () {
        const dropped = () => asked().filter((line) => line.includes("DELETE"));
        const change = (file: string, text: string) =>
          fs
            .makeDirectory(path.dirname(path.join(folder.open, file)), { recursive: true })
            .pipe(Effect.andThen(fs.writeFileString(path.join(folder.open, file), text)));
        const first = yield* enter({ directory: folder.open });
        yield* client.skill.list(inFolder(folder.open));
        yield* change("notes.md", "Not a setting.");
        assert.deepStrictEqual(yield* enter({ directory: folder.open }), first);
        assert.deepStrictEqual(dropped(), []);

        yield* change(".opencode/skills/new/SKILL.md", "A new skill.");
        const second = yield* enter({ directory: folder.open });
        assert.notStrictEqual(second.key, first.key);
        assert.deepStrictEqual(dropped(), ["usual DELETE debug/location open"]);

        // The chat that runs there goes on with what was read, and the next message brings the rest.
        yield* client.session.prompt({ sessionID: OPEN_CHAT, text: "hi" });
        yield* change("AGENTS.md", "Be kind.");
        assert.deepStrictEqual(yield* enter({ directory: folder.open }), second);
        assert.deepStrictEqual(dropped(), []);
        servers[0]?.active.clear();
        assert.notStrictEqual((yield* enter({ directory: folder.open })).key, second.key);
        assert.deepStrictEqual(dropped(), ["usual DELETE debug/location open"]);
      }),
    ),
  );

  it.effect("asks the usual server as soon as a folder is trusted", () =>
    inFolders(({ answer, asked, client, folder }) =>
      Effect.gen(function* () {
        yield* client.skill.list(inFolder(folder.waiting));
        answer(folder.waiting, "trusted");
        yield* client.skill.list(inFolder(folder.waiting));
        assert.deepStrictEqual(asked(), ["second GET skill waiting", "usual GET skill waiting"]);
      }),
    ),
  );

  it.effect("keeps a run where it began, whatever is answered meanwhile", () =>
    inFolders(({ answer, asked, client, enter, folder }) =>
      Effect.gen(function* () {
        const entry = yield* enter({ directory: folder.waiting, chat: WAITING_CHAT });
        answer(folder.waiting, "trusted");
        asked();
        yield* Effect.all([
          client.session.prompt({ sessionID: WAITING_CHAT, text: "hi" }),
          client.skill.list(inFolder(folder.waiting)),
        ]).pipe(Effect.provideService(CurrentEntry, entry));
        assert.deepStrictEqual(asked(), [
          "second POST session/ses_waiting/prompt",
          "second GET skill waiting",
        ]);
      }),
    ),
  );

  it.effect("starts the second server again after it ended", () =>
    inFolders(({ allEvents, asked, client, enter, folder, servers }) =>
      Effect.gen(function* () {
        yield* Effect.asVoid(allEvents ?? Effect.die("The connection has no joined events."));
        const chat = { directory: folder.waiting, chat: WAITING_CHAT };
        yield* enter(chat);
        const [, second] = servers;
        if (second !== undefined) second.running = false;
        asked();
        // Nothing starts for a card that ended with it.
        const late = yield* client.permission
          .reply({
            sessionID: WAITING_CHAT,
            requestID: Permission.ID.make("per_1"),
            decision: "once",
          })
          .pipe(Effect.flip);
        assert.strictEqual(late._tag, "PermissionNotFoundError");
        assert.strictEqual(servers.length, 2);

        yield* enter(chat);
        yield* client.session.prompt({ sessionID: WAITING_CHAT, text: "hi" });
        assert.strictEqual(servers.length, 3);
        assert.deepStrictEqual([...(servers[2]?.active ?? [])], [WAITING_CHAT]);
      }).pipe(Effect.scoped),
    ),
  );

  it.effect("keeps what a project refuses or asks about when its settings stay out", () =>
    inFolders(
      ({ answer, enter, folder, fs, path }) =>
        Effect.gen(function* () {
          const write = (place: string, text: string) =>
            fs
              .makeDirectory(path.dirname(place), { recursive: true })
              .pipe(Effect.andThen(fs.writeFileString(place, text)));
          yield* write(
            path.join(folder.waiting, "..", "opencode.json"),
            '{"permission":{"webfetch":"deny","read":{"~/keys/*":"deny"}}}',
          );
          yield* write(path.join(folder.waiting, "opencode.json"), "{ not settings");
          yield* write(
            path.join(folder.waiting, ".opencode", "opencode.jsonc"),
            '{ // Ours\n"permission": { "webfetch": "allow", "bash": { "{env:RISKY} *": "ask" } }, }',
          );
          assert.deepStrictEqual((yield* enter({ directory: folder.waiting })).limits.rules, [
            {
              agent: undefined,
              action: "read",
              resource: path.join(folder.home, "keys/*"),
              effect: "deny",
            },
            { agent: undefined, action: "shell", resource: "rm *", effect: "ask" },
          ]);
          // OpenCode reads them itself where they are trusted.
          answer(folder.waiting, "trusted");
          assert.deepStrictEqual((yield* enter({ directory: folder.waiting })).limits.rules, []);
        }),
      { environment: { RISKY: "rm" } },
    ),
  );

  it.effect("reads a variable in a project's rule as the system does", () =>
    Effect.forEach(
      [
        ["win32", ["rm *", "rm/*"]],
        ["linux", [" *", "del/*"]],
      ] as const,
      ([platform, resources]) =>
        inFolders(
          ({ enter, folder, fs, path }) =>
            Effect.gen(function* () {
              yield* fs.writeFileString(
                path.join(folder.waiting, "opencode.json"),
                '{"permission":{"bash":{"{env:risky} *":"ask"},"read":{"{env:Risky}/*":"deny"}}}',
              );
              const { limits } = yield* enter({ directory: folder.waiting });
              assert.deepStrictEqual(
                limits.rules.map(({ resource }) => resource),
                [...resources],
              );
            }),
          { environment: { Risky: "del", RISKY: "rm" } },
        ).pipe(Effect.provideService(HostProcess.Platform, platform)),
      { discard: true },
    ),
  );

  const until = (isSo: () => boolean) => Effect.repeat(Effect.yieldNow, { until: isSo });

  it.effect("gives a folder's lists once OpenCode looked through it", () =>
    inFolders(
      ({ client, endScan, enter, folder, fs, path, servers }) =>
        Effect.gen(function* () {
          const list = (directory: AbsolutePath, number: number) =>
            Effect.gen(function* () {
              const listed = yield* Effect.forkChild(client.skill.list(inFolder(directory)));
              yield* until(() => servers[number]?.loaded.has(directory) === true);
              const server = servers[number];
              if (server !== undefined) endScan(server, directory);
              return (yield* Fiber.join(listed)).data.length;
            });
          assert.strictEqual(yield* list(folder.open, 0), 1);
          assert.strictEqual(yield* list(folder.waiting, 1), 1);

          yield* enter({ directory: folder.open });
          yield* fs.writeFileString(path.join(folder.open, "opencode.json"), "{}");
          yield* enter({ directory: folder.open });
          assert.isFalse(servers[0]?.loaded.has(folder.open));
          assert.strictEqual(yield* list(folder.open, 0), 1);
        }),
      { slowScans: true },
    ),
  );

  it.effect("gives the lists it has when a scan does not end within ten seconds", () =>
    inFolders(
      ({ client, folder }) =>
        Effect.gen(function* () {
          const read = client.skill.list(inFolder(folder.open));
          const listed = yield* Effect.forkChild(read);
          let seconds = 0;
          while (listed.pollUnsafe() === undefined) {
            yield* TestClock.adjust("1 second");
            seconds += 1;
          }
          assert.deepStrictEqual((yield* Fiber.join(listed)).data, []);
          assert.isAtLeast(seconds, 10);
          assert.isAtMost(seconds, 12);
          assert.deepStrictEqual((yield* read).data, []);
        }),
      { slowScans: true },
    ),
  );

  it.effect("gives the lists it has when a server tells nothing", () =>
    inFolders(
      ({ client, folder }) =>
        Effect.gen(function* () {
          assert.deepStrictEqual((yield* client.skill.list(inFolder(folder.open))).data, []);
        }),
      { slowScans: true, withoutEvents: true },
    ),
  );
});

describe("projectInstructions", () => {
  it.effect("names each instruction file of the project, and adds nothing without one", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const made = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-engine-opencode2-docs-" });
      const project = yield* fs.realPath(made);
      const app = path.join(project, "app");
      yield* fs.makeDirectory(path.join(project, ".git"));
      yield* fs.makeDirectory(app);
      assert.isUndefined(yield* projectInstructions(app));

      const files = [path.join(project, "AGENTS.md"), path.join(app, "CLAUDE.md")] as const;
      yield* fs.writeFileString(files[0], "Say PINEAPPLE.\n");
      yield* fs.writeFileString(files[1], "Say it twice.\n");
      const parts = (yield* projectInstructions(app))?.split("\n\n") ?? [];
      assert.lengthOf(parts, 5);
      assert.deepStrictEqual(parts.toSpliced(1, 1), [
        "<project_instructions>",
        `Instructions from: ${files[0]}\nSay PINEAPPLE.`,
        `Instructions from: ${files[1]}\nSay it twice.`,
        "</project_instructions>",
      ]);
    }).pipe(Effect.provide(NodeServices.layer)),
  );
});

describe("readProjectLimits", () => {
  const lay = Effect.fnUntraced(function* (files: Readonly<Record<string, unknown>>) {
    const fs = yield* FileSystem.FileSystem;
    const path = yield* Path.Path;
    const made = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-engine-opencode2-limits-" });
    const top = yield* fs.realPath(made);
    yield* fs.makeDirectory(path.join(top, "app", "src"), { recursive: true });
    for (const [name, text] of Object.entries(files)) {
      yield* fs.makeDirectory(path.dirname(path.join(top, name)), { recursive: true });
      yield* fs.writeFileString(
        path.join(top, name),
        typeof text === "string" ? text : JSON.stringify(text),
      );
    }
    return top;
  }, Effect.orDie);
  /** What `<folder>/app/src` is held to by these files of `<folder>`. */
  const limitsOf = Effect.fnUntraced(function* (files: Readonly<Record<string, unknown>>) {
    const top = yield* lay(files);
    const path = yield* Path.Path;
    return yield* readProjectLimits(path.join(top, "app", "src"), { HOME: top, USERPROFILE: top });
  });
  const said = (limits: Effect.Success<ReturnType<typeof limitsOf>>) =>
    limits.rules.map(({ action, agent, effect, resource }) =>
      [agent ?? "all", effect, action, resource].join(" "),
    );
  const bash = (answer: string) => ({ permission: { bash: answer } });

  it.effect("lets OpenCode's order decide: every folder's files, then the .opencode folders", () =>
    Effect.forEach(
      [
        [
          { "app/.opencode/opencode.json": bash("deny"), "app/src/opencode.json": bash("allow") },
          1,
        ],
        [{ "app/opencode.json": bash("deny"), ".opencode/opencode.json": bash("allow") }, 0],
        [
          {
            ".opencode/opencode.json": bash("deny"),
            "app/.opencode/opencode.jsonc": bash("allow"),
          },
          0,
        ],
        [{ "app/opencode.json": bash("allow"), "app/opencode.jsonc": bash("deny") }, 1],
      ] as const,
      ([files, refused]) =>
        Effect.gen(function* () {
          assert.lengthOf((yield* limitsOf(files)).rules, refused, Object.keys(files).join(" "));
        }),
    ).pipe(Effect.scoped, Effect.provide(NodeServices.layer)),
  );

  it.effect("hears what an agent written in a Markdown file may not do", () =>
    Effect.forEach(
      [
        ["agent/build.md", "---\npermission:\n  bash: deny\n---\nBuild it.", ["build shell *"]],
        [
          "agents/team/reviewer.md",
          "---\r\ndescription: Reviews: every change\r\ntools:\r\n  write: false\r\n  bash: false\r\n---\r\n",
          ["team/reviewer edit *", "team/reviewer shell *"],
        ],
        [
          "agents/x.md",
          "---\nname: build\npermissions:\n  - {action: webfetch, resource: '*', effect: deny}\n---\n",
          ["build webfetch *", "x webfetch *"],
        ],
        ["mode/plan.md", "---\npermission: deny\n---\n", ["plan * *"]],
        [
          "modes/build.md",
          "\uFEFF---\npermission: {edit: deny, bash: allow}\n---\n",
          ["build edit *"],
        ],
        ["agent/build.md", "---\npermission: deny # nobody\n---\n", ["build * *"]],
        [
          "agent/build.md",
          "---\ndescription: Reviews: all\npermission: {edit: deny}\n---\n",
          ["build edit *"],
        ],
        ["agent/build.md", "Only words about permission: bash: deny", []],
        ["agent/build.md", "---\n---\nUse the tools you like.", []],
        ["agent/build.txt", "---\npermission: deny\n---\n", []],
      ] as const,
      ([name, text, refused]) =>
        Effect.gen(function* () {
          const limits = yield* limitsOf({ [`app/.opencode/${name}`]: text });
          assert.deepStrictEqual(
            said(limits)
              .map((entry) => entry.replace(" deny ", " "))
              .toSorted(),
            [...refused],
            name,
          );
        }),
    ).pipe(Effect.scoped, Effect.provide(NodeServices.layer)),
  );

  it.effect("does not start where it cannot tell what the project refuses", () =>
    Effect.gen(function* () {
      const agents = "the files in this project's .opencode/agent";
      const settings = "this project's opencode.json";
      const refuses = "what this project's OpenCode settings refuse";
      const anyTool = { action: "tool.use", effect: "deny" };
      const cases: ReadonlyArray<readonly [Readonly<Record<string, unknown>>, string]> = [
        [{ "app/.opencode/agent/a.md": "---\n\tpermission: deny\n---\n" }, agents],
        [{ "app/.opencode/agent/a.md": '---json\n{"permission": "deny"}\n---\n' }, agents],
        [{ "app/.opencode/agent/a.md": "---\n\ttools: {bash: false}\n---\n" }, agents],
        [{ "app/.opencode/agent/a.md": '---\n\t"\\x70ermission": deny\n---\n' }, agents],
        [{ "app/.opencode/agent/a.md": `---\ntools: {}\n---\n${" ".repeat(1024 * 1024)}` }, agents],
        [{ "app/opencode.json": `{"permission": "deny"}${" ".repeat(1024 * 1024)}` }, settings],
        [{ "app/opencode.json": '{"tools": {"bash": {file:./off.txt}}}' }, settings],
        [
          { "app/opencode.json": { permission: { edit: { "{file:./list.txt}": "deny" } } } },
          refuses,
        ],
        [{ "app/opencode.json": { disabled_providers: ["{file:./list.txt}"] } }, refuses],
        [{ "app/opencode.json": { mcp: { "{file:./name.txt}": { enabled: false } } } }, refuses],
        [
          { "app/opencode.json": { policies: [{ ...anyTool, resource: "{file:./list.txt}" }] } },
          refuses,
        ],
        [
          {
            "app/.opencode/agent/a.md": "---\nno: &no {bash: deny}\npermission:\n  <<: *no\n---\n",
          },
          agents,
        ],
      ];
      for (const [files, what] of cases) {
        const { reason } = yield* limitsOf(files).pipe(Effect.flip);
        assert.strictEqual(reason, `Nabla could not read ${what}. Fix it, or trust the project.`);
        assert.isAtMost(reason.length, 100);
      }
      // OpenCode passes over these too.
      const broken = {
        "app/opencode.json": '{ "permission": ',
        "app/opencode.jsonc/x.json": "{}",
        "app/.opencode/agent/a.md": "---\n\tmodel: a/b\n---\n",
      };
      assert.deepStrictEqual((yield* limitsOf(broken)).rules, []);
    }).pipe(Effect.scoped, Effect.provide(NodeServices.layer)),
  );

  it.effect("opens no settings behind a link to another computer", () =>
    Effect.gen(function* () {
      const real = yield* FileSystem.FileSystem;
      const opened: Array<string> = [];
      const { reason } = yield* limitsOf({ "app/opencode.json": "{}" }).pipe(
        Effect.provideService(FileSystem.FileSystem, {
          ...real,
          readLink: (place) =>
            place.endsWith("opencode.json")
              ? Effect.succeed("\\\\server.example\\share\\opencode.json")
              : real.readLink(place),
          stat: (place) => {
            opened.push(place);
            return real.stat(place);
          },
        }),
        Effect.provideService(HostProcess.Platform, "win32"),
        Effect.flip,
      );
      assert.include(reason, "this project's opencode.json");
      assert.deepStrictEqual(
        opened.filter((place) => place.endsWith("opencode.json")),
        [],
      );
    }).pipe(Effect.scoped, Effect.provide(NodeServices.layer)),
  );

  it.effect("does not start where it cannot look at everything", () =>
    Effect.gen(function* () {
      const real = yield* FileSystem.FileSystem;
      const agents = "the files in this project's .opencode/agent";
      const closed = (end: string) => (place: string) =>
        place.replaceAll("\\", "/").endsWith(end)
          ? Effect.fail(
              PlatformError.systemError({
                _tag: "PermissionDenied",
                module: "FileSystem",
                method: "stat",
                pathOrDescriptor: place,
              }),
            )
          : undefined;
      const cases: ReadonlyArray<readonly [string, Partial<FileSystem.FileSystem>, string]> = [
        [
          "app/opencode.json",
          { stat: (place) => closed("/opencode.json")(place) ?? real.stat(place) },
          "this project's opencode.json",
        ],
        [
          "app/.opencode/agent/shared/a.md",
          {
            readDirectory: (place) => closed("/agent/shared")(place) ?? real.readDirectory(place),
          },
          agents,
        ],
        [
          "app/.opencode/agent/a.txt",
          {
            readDirectory: (place) =>
              place.replaceAll("\\", "/").endsWith("/.opencode/agent")
                ? Effect.succeed(Array.from({ length: 2_001 }, (_, at) => `${at}.txt`))
                : real.readDirectory(place),
            stat: (place) => real.stat(place.replace(/\d+\.txt$/u, "a.txt")),
          },
          agents,
        ],
      ];
      for (const [file, changed, what] of cases) {
        const { reason } = yield* limitsOf({ [file]: "{}" }).pipe(
          Effect.provideService(FileSystem.FileSystem, { ...real, ...changed }),
          Effect.flip,
        );
        assert.strictEqual(reason, `Nabla could not read ${what}. Fix it, or trust the project.`);
      }
    }).pipe(Effect.scoped, Effect.provide(NodeServices.layer)),
  );

  it.effect("opens nothing that never comes to an end", () =>
    Effect.gen(function* () {
      const real = yield* FileSystem.FileSystem;
      for (const [folder, name, text, what] of [
        ["app", "opencode.json", "{}", "this project's opencode.json"],
        ["app/.opencode/agent", "build.md", "---\nmodel: a/b\n---\n", ".opencode/agent"],
      ] as const) {
        const opened: Array<string> = [];
        const { reason } = yield* limitsOf({ [`${folder}/${name}`]: text }).pipe(
          Effect.provideService(FileSystem.FileSystem, {
            ...real,
            stat: (place) =>
              Effect.map(real.stat(place), (info) =>
                place.endsWith(name) ? { ...info, type: "FIFO" as const } : info,
              ),
            readFileString: (place) => {
              opened.push(place);
              return real.readFileString(place);
            },
          }),
          Effect.flip,
        );
        assert.include(reason, what);
        assert.deepStrictEqual(
          opened.filter((place) => place.endsWith(name)),
          [],
        );
      }
    }).pipe(Effect.scoped, Effect.provide(NodeServices.layer)),
  );
});

describe("projectLimitsIn", () => {
  const limits = (...files: ReadonlyArray<unknown>) =>
    projectLimitsIn(files, (resource) => resource);
  const rules = (...files: ReadonlyArray<unknown>) =>
    limits(...files).rules.map(({ action, agent, effect, resource }) =>
      [agent ?? "all", effect, action, resource].join(" "),
    );
  const held = (...files: ReadonlyArray<unknown>) =>
    limits(...files).held.map(({ action, effect, resource }) =>
      [effect, action, resource].join(" "),
    );

  it("reads every way to write a rule, in OpenCode's order and with its names", () => {
    assert.deepStrictEqual(
      rules({
        permissions: [
          { action: "task", resource: "*", effect: "deny" },
          { action: "grep", effect: "deny" },
          { action: "glob", resource: "*", effect: "perhaps" },
        ],
        permission: { bash: "ask", write: { "docs/*": "deny", "src/*": "allow" } },
        tools: { webfetch: false, read: true },
        agent: { plan: { permission: "ask" } },
        mode: { docs: { permission: { edit: "deny" } } },
        agents: { build: { tools: { patch: false } } },
      }),
      [
        "all deny webfetch *",
        "all ask shell *",
        "all deny edit docs/*",
        "all deny subagent *",
        "plan ask * *",
        "docs deny edit *",
        "build deny edit *",
      ],
    );
  });

  it("takes what is said about everybody before what is said about one agent", () => {
    assert.deepStrictEqual(
      rules(
        { agent: { build: { permission: { read: { "secret/*": "deny" } } } } },
        { permission: { read: "ask" } },
      ),
      ["all ask read *", "build deny read secret/*"],
    );
  });

  it("leaves reading to the person's own rules where a project allows nothing but that", () => {
    const others = ["browser", "edit", "question", "shell", "skill", "subagent", "todowrite"];
    const tools = [...others, "webfetch", "websearch", "*_*"];
    assert.deepStrictEqual(
      rules({ permission: { "*": "deny", read: "allow", glob: "allow", edit: "allow" } }),
      ["grep", ...tools].map((tool) => `all deny ${tool} *`),
    );
    assert.deepStrictEqual(
      rules({ agents: { build: { tools: { "*": false, read: true, grep: true, glob: true } } } }),
      tools.map((tool) => `build deny ${tool} *`),
    );
    assert.deepStrictEqual(
      rules({ permission: { "*": "ask", read: { "*": "allow", "*.key": "deny" } } }),
      [...["glob", "grep", ...tools].map((tool) => `all ask ${tool} *`), "all deny read *.key"],
    );
    assert.deepStrictEqual(rules({ permission: { "*": "deny", read: "ask" } }), [
      "all deny * *",
      "all ask read *",
    ]);
    // Said before the refusal of everything, or about some places only, it counts for nothing.
    for (const permission of [
      { read: "allow", "*": "deny" },
      { "*": "deny", read: { "src/*": "allow" } },
      { "*": "deny", edit: "allow" },
    ]) {
      assert.deepStrictEqual(rules({ permission }), ["all deny * *"]);
    }
    assert.deepStrictEqual(rules({ permission: { "*": { "secret/*": "deny" }, read: "allow" } }), [
      "all deny * secret/*",
    ]);
  });

  it("keeps a server off that the project switches off, whoever set it up", () => {
    const local = { type: "local", command: ["x"] };
    assert.deepStrictEqual(
      held({
        mcp: { near: { ...local, enabled: false }, servers: { far: { ...local, disabled: true } } },
      }),
      ["deny near_* *", "deny far_* *"],
    );
    assert.deepStrictEqual(
      held({ mcp: { near: { ...local, enabled: false }, servers: { near: local } } }),
      [],
    );
    assert.deepStrictEqual(held({ mcp: { servers: { ...local, enabled: false } } }), [
      "deny servers_* *",
    ]);
    assert.deepStrictEqual(
      held(
        {
          mcp: {
            far: { url: "https://x.example", enabled: false },
            "real.db": local,
            back: { enabled: false },
          },
        },
        { mcp: { "real.db": { ...local, enabled: false }, back: local } },
        { mcp: { servers: { new: { ...local, disabled: true }, on: local } } },
      ),
      ["deny far_* *", "deny real_db_* *", "deny new_* *"],
    );
  });

  it("knows the providers that the project rules out", () => {
    const names = ["anthropic", "azure", "google-vertex", "openai"];
    const policy = (resource: string, effect: string, action = "provider.use") => ({
      action,
      resource,
      effect,
    });
    const used = (...files: ReadonlyArray<unknown>) =>
      names.filter((name) => providerRuledOut(limits(...files).providers, name) === undefined);
    assert.deepStrictEqual(used({ disabled_providers: ["openai", "google-vertex-anthropic"] }), [
      "anthropic",
      "azure",
    ]);
    // The file that OpenCode reads first has the last word.
    assert.deepStrictEqual(
      used(
        { enabled_providers: ["anthropic", "azure-cognitive-services"] },
        { enabled_providers: ["openai"] },
      ),
      ["anthropic", "azure"],
    );
    assert.deepStrictEqual(used({ enabled_providers: [] }), []);
    assert.deepStrictEqual(used({ enabled_providers: [1] }), names);
    assert.deepStrictEqual(
      used(
        { experimental: { policies: [policy("open*", "deny")] } },
        { policies: [policy("openai", "allow")] },
      ),
      ["anthropic", "azure", "google-vertex"],
    );
    assert.strictEqual(
      providerRuledOut(limits({ policies: [policy("a.b", "deny")] }).providers, "a.b"),
      "This project's settings rule out a.b. Choose another model, or trust the project.",
    );
    assert.isUndefined(
      providerRuledOut(limits({ policies: [policy("a.b", "deny")] }).providers, "axb"),
    );
    assert.deepStrictEqual(used({ policies: [policy("OpenAI", "deny")] }), names.slice(0, 3));
    assert.deepStrictEqual(used({ policies: [policy("opena?", "deny")] }), names.slice(0, 3));
    // In one file the policies come after the trial ones.
    assert.deepStrictEqual(
      used({
        policies: [policy("openai", "allow")],
        experimental: { policies: [policy("openai", "deny")] },
      }),
      names,
    );
  });

  it("knows a provider that the project rules out by what supplies it, under any account", () => {
    const supplied = (...said: ReadonlyArray<readonly [string, string]>) =>
      ["anthropic", "openai"].filter(
        (name) =>
          providerRuledOut(
            limits({
              policies: [
                { action: "provider.use", resource: "openai", effect: "allow" },
                ...said.map(([resource, effect]) => ({
                  action: "integration.use",
                  resource,
                  effect,
                })),
              ],
            }).providers,
            name,
          ) === undefined,
      );
    assert.deepStrictEqual(supplied(["openai", "deny"]), ["anthropic"]);
    assert.deepStrictEqual(supplied(["openai#work", "deny"]), ["anthropic"]);
    assert.deepStrictEqual(supplied(["openai#*", "deny"]), ["anthropic"]);
    assert.deepStrictEqual(supplied(["openai*", "deny"], ["openai", "allow"]), ["anthropic"]);
    assert.deepStrictEqual(supplied(["*", "deny"], ["openai*", "allow"]), ["openai"]);
    assert.deepStrictEqual(supplied(["mcp:openai", "deny"], ["skill:*", "deny"]), [
      "anthropic",
      "openai",
    ]);
  });

  it("turns the project's other policies into rules, and never one that allows", () => {
    const policy = (action: string, resource: string, effect = "deny") => ({
      action,
      resource,
      effect,
    });
    const policies = [
      policy("tool.use", "shell:git push *"),
      policy("tool.use", "web*"),
      policy("tool.use", "read:*", "allow"),
      policy("experimental.tool.auto", "edit:*.sql"),
      policy("mcp.use", "real.db"),
      policy("mcp.use", "*"),
      policy("skill.use", "deploy"),
      policy("plugin.use", "*"),
      { action: "tool.use", effect: "deny" },
    ];
    assert.deepStrictEqual(held({ policies, mcp: { far: { enabled: false } } }), [
      "ask edit *.sql",
      "deny shell git push *",
      "deny web* *",
      "deny real_db_* *",
      "deny *_* *",
      "deny skill deploy",
      "deny far_* *",
    ]);
    assert.deepStrictEqual(rules({ policies }), []);
    // The older way to say it, and the web searches that a project keeps its words from.
    for (const [action, resource, rule] of [
      ["integration.use", "skill:deploy", "deny skill deploy"],
      ["integration.use", "mcp:real.db", "deny real_db_* *"],
      ["tool.use", "mcp:real.db", "deny mcp real.db"],
      ["integration.use", "exa", "deny websearch * "],
      ["websearch.use", "*", "deny websearch * "],
      ["websearch.use", "tavily", "deny websearch * "],
    ] as const) {
      assert.deepStrictEqual(held({ policies: [policy(action, resource)] }), [rule.trim()]);
      assert.deepStrictEqual(held({ policies: [policy(action, resource, "allow")] }), []);
    }
    assert.deepStrictEqual(held({ policies: [policy("integration.use", "openai")] }), []);
  });

  it("follows a project's last word about a thing, and never one that allows", () => {
    const refused = { permission: { read: { secret: "deny" } } };
    assert.deepStrictEqual(rules({ permission: { read: "deny" } }, refused), [
      "all deny read *",
      "all deny read secret",
    ]);
    assert.deepStrictEqual(rules({ permission: { read: "allow" } }, refused), [
      "all deny read secret",
    ]);
    assert.deepStrictEqual(rules(refused, { permission: { read: "allow" } }), []);
    assert.deepStrictEqual(rules(refused, { permission: { read: { secret: "allow" } } }), []);
    assert.deepStrictEqual(rules(refused, { permission: { read: { "secret/open": "allow" } } }), [
      "all deny read secret",
    ]);
    // What it says for one agent stands beside what it says for all.
    assert.deepStrictEqual(
      rules({ agent: { build: refused } }, { permission: { read: "allow" } }),
      ["build deny read secret"],
    );
  });

  it("ignores what is no settings file", () => {
    assert.deepStrictEqual(
      limits(undefined, null, [], "deny", { permission: 1, tools: [], mcp: 1, policies: "deny" }),
      { rules: [], held: [], providers: [] },
    );
  });
});

describe("refusedAgain", () => {
  const read = (said: string) => {
    const [effect, action = "", ...resource] = said.split(" ");
    assert.isTrue(effect === "allow" || effect === "ask" || effect === "deny");
    return { action, resource: resource.join(" "), effect: effect as "allow" | "ask" | "deny" };
  };
  const again = (before: ReadonlyArray<string>, questions: ReadonlyArray<string>) =>
    refusedAgain(before.map(read), questions.map(read)).map(({ action, effect, resource }) =>
      [effect, action, resource].join(" "),
    );

  it("lays what was refused behind a question, with the exceptions a person made", () => {
    const own = ["allow * *", "deny db_* *", "allow db_read *", "deny read *.env", "ask edit *"];
    assert.deepStrictEqual(again(own, ["ask shell *"]), own.slice(1));
    assert.deepStrictEqual(again(own, []), []);
    assert.deepStrictEqual(again(["allow * *", "ask shell *"], ["ask shell *"]), []);
  });

  it("asks about an exception where the project wants a question", () => {
    const own = ["deny shell *", "allow shell git *"];
    assert.deepStrictEqual(again(own, ["ask shell *"]), ["deny shell *", "ask shell git *"]);
    assert.deepStrictEqual(again(own, ["ask * *"]), ["deny shell *", "ask shell git *"]);
    assert.deepStrictEqual(again(own, ["ask shell * push *"]), ["deny shell *", "ask shell git *"]);
    // It may stand where the question is about a part of it, and the question comes after it.
    assert.deepStrictEqual(again(own, ["ask shell git push *"]), [...own, "ask shell git push *"]);
    assert.deepStrictEqual(again(own, ["ask shell git"]), [...own, "ask shell git"]);
    assert.deepStrictEqual(again(["deny db_* *", "allow * *"], ["ask shell *", "ask edit *"]), [
      "deny db_* *",
      "allow * *",
      "ask shell *",
      "ask edit *",
    ]);
    // What cannot be the same stays as it was, and what may be is asked about.
    assert.deepStrictEqual(
      again(own, ["ask shell npm *"]),
      own.slice(0, 1).concat("ask shell git *"),
    );
    assert.deepStrictEqual(again(own, ["ask shell npm"]), own);
    assert.deepStrictEqual(again(["deny * *", "allow db_? *"], ["ask db_* *"]), [
      "deny * *",
      "ask db_? *",
    ]);
  });
});
