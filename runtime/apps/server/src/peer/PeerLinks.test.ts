// @effect-diagnostics-next-line nodeBuiltinImport:off - The HTTPS test server needs certificate bytes.
import * as NodeFS from "node:fs";
// @effect-diagnostics-next-line nodeBuiltinImport:off - A peer with a certificate this machine does not trust.
import * as NodeHttps from "node:https";
import { NodeHttpServer } from "@effect/platform-node";
import {
  type ExecutionEnvironmentDescriptor,
  OrchestratorMcpFailure,
  PeerLinkError,
} from "@nabla-engine/contracts";
import { isLocalLoopbackHost } from "@nabla-engine/shared/hostClassification";
import { expect, it } from "@effect/vitest";
import * as Context from "effect/Context";
import * as Deferred from "effect/Deferred";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as PlatformError from "effect/PlatformError";
import * as Queue from "effect/Queue";
import * as Ref from "effect/Ref";
import * as Schema from "effect/Schema";
import * as HttpRouter from "effect/http/HttpRouter";
import * as SqlClient from "effect/sql/SqlClient";
import * as TestClock from "effect/testing/TestClock";
import { Tool, Toolkit } from "effect/ai";
import {
  FetchHttpClient,
  HttpClient,
  HttpServer,
  HttpServerRequest,
  HttpServerResponse,
} from "effect/http";

import * as ServerSecretStore from "../auth/ServerSecretStore.ts";
import * as McpHttpServer from "../mcp/McpHttpServer.ts";
import * as McpInvocationContext from "../mcp/McpInvocationContext.ts";
import * as McpToolAccess from "../mcp/McpToolAccess.ts";
import * as PeerLinks from "./PeerLinks.ts";
import * as ServerSettings from "../serverSettings.ts";
import {
  descriptorOf,
  layerLinkingEnvironment,
  servePeer,
  type ServedPeer,
} from "./PeerLinks.testkit.ts";
import * as PeerMcpClient from "./PeerMcpClient.ts";

import { layerReaderDatabase, traceSqlRouting } from "../persistence/testkit/SqliteRouting.ts";

/** What B's probe saw: the calling client and the modes it may start work with. */
const Probe = Schema.Struct({ caller: Schema.String, modes: Schema.String });

const ProbeToolkit = Toolkit.make(
  Tool.make("probe", {
    description: "Reports the calling client and the modes it may start work with.",
    success: Probe,
    failure: OrchestratorMcpFailure,
    failureMode: "return",
    dependencies: [McpInvocationContext.McpInvocationContext],
  }),
  Tool.make("refuse", {
    description: "Always refuses.",
    success: Probe,
    failure: OrchestratorMcpFailure,
    failureMode: "return",
  }),
);

const probeHandlers = McpToolAccess.toLayer(ProbeToolkit, {
  probe: McpToolAccess.reads(() =>
    McpInvocationContext.McpInvocationContext.pipe(
      Effect.map((scope) => {
        const modes = McpInvocationContext.clientModeCeiling(scope.client);
        return {
          caller: scope.client?.label ?? "none",
          modes: `${modes.runtimeMode}/${modes.interactionMode}`,
        };
      }),
    ),
  ),
  refuse: McpToolAccess.reads(() =>
    Effect.fail(
      new OrchestratorMcpFailure({ code: "thread_not_found", message: "No such thread." }),
    ),
  ),
});

const serveB = (descriptor: ExecutionEnvironmentDescriptor) =>
  servePeer(descriptor, McpHttpServer.toolkitRegistration(ProbeToolkit, probeHandlers));

/** Environment A, which links to B. */
const makeA = (
  descriptor: ExecutionEnvironmentDescriptor,
  secrets?: typeof ServerSecretStore.layer,
) =>
  layerLinkingEnvironment(descriptor, secrets).pipe(
    Layer.build,
    Effect.map((context) => ({
      links: Context.get(context, PeerLinks.PeerLinks),
      peer: Context.get(context, PeerMcpClient.PeerMcpClient),
      sql: Context.get(context, SqlClient.SqlClient),
      settings: Context.get(context, ServerSettings.ServerSettingsService),
    })),
  );

const laptop = descriptorOf("environment-laptop", "Laptop");
const box = descriptorOf("environment-box", "Box");
const probe = (
  a: Effect.Success<ReturnType<typeof makeA>>,
  limits: PeerMcpClient.PeerCallLimits = { runtimeMode: "full-access", interactionMode: "default" },
  tool = "probe",
) =>
  a.peer.call({
    environmentId: box.environmentId,
    tool,
    arguments: {},
    limits,
    success: Probe,
  });

const linkedSessions = (b: ServedPeer) => b.linkedSessions;

/** Another environment on a socket of its own, answering as `descriptor`. */
const serveApart = (descriptor: ExecutionEnvironmentDescriptor) =>
  Layer.build(Layer.fresh(NodeHttpServer.layerTest)).pipe(
    Effect.flatMap((server) => serveB(descriptor).pipe(Effect.provideContext(server))),
  );

it.effect("routes peer reads to readers and sees uncommitted link updates", () =>
  Effect.gen(function* () {
    const context = yield* layerLinkingEnvironment(
      laptop,
      ServerSecretStore.layer,
      layerReaderDatabase,
    ).pipe(Layer.build);
    const links = Context.get(context, PeerLinks.PeerLinks);
    const sql = Context.get(context, SqlClient.SqlClient);
    yield* sql`
      INSERT INTO peer_environment_links (
        environment_id, secret_name, label, urls_json, access, linked_at, expires_at, fenced
      ) VALUES (
        ${box.environmentId}, 'test-secret', 'Box', '[]', 'auto',
        '2026-01-01T00:00:00.000Z', '2026-01-02T00:00:00.000Z', 1
      )
    `;
    const { queries, trace } = traceSqlRouting();
    yield* links.list.pipe(trace);
    expect(Option.getOrThrow(yield* links.get(box.environmentId).pipe(trace)).label).toBe("Box");
    const reads = queries.filter(({ query }) =>
      query.includes("SELECT * FROM peer_environment_links"),
    );
    expect(reads).toHaveLength(2);
    expect(reads.map((row) => row.connection)).toEqual(["reader", "reader"]);
    yield* sql.withTransaction(
      Effect.gen(function* () {
        yield* sql`UPDATE peer_environment_links SET label = 'Uncommitted box'`;
        expect(Option.getOrThrow(yield* links.get(box.environmentId)).label).toBe(
          "Uncommitted box",
        );
        expect((yield* links.list)[0]?.label).toBe("Uncommitted box");
      }),
    );
    expect(yield* links.unlink(box.environmentId)).toBe(true);
    expect(yield* links.list).toEqual([]);
  }),
);

it.effect("links with a pairing code, and the peer holds its agents to the limits they carry", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const b = yield* serveB(box);
      const a = yield* makeA(laptop);

      const refused = yield* a.links
        .link({ url: b.url, pairingCode: "not-a-code", access: "auto" })
        .pipe(Effect.flip);
      expect(refused.reason).toBe("pairing_rejected");
      expect(yield* linkedSessions(b)).toEqual([]);

      const pairing = yield* b.auth.issuePairingCredential();
      const linked = yield* a.links.link({
        url: b.url,
        pairingCode: pairing.credential,
        access: "auto",
      });
      expect(linked).toMatchObject({
        environmentId: box.environmentId,
        label: "Box",
        urls: [b.url],
        access: "auto",
      });
      // B lists the link under A's name, where it can be revoked.
      expect((yield* linkedSessions(b)).map((session) => session.client.label)).toEqual([
        "Nabla · Laptop",
      ]);
      expect(
        (yield* a.links.list).map(({ environmentId, status }) => [environmentId, status]),
      ).toEqual([[box.environmentId, "reachable"]]);

      // The caller's limits narrow the link's access; they never widen it.
      expect(
        yield* probe(a, { runtimeMode: "approval-required", interactionMode: "plan" }),
      ).toEqual({ caller: "Nabla · Laptop", modes: "approval-required/plan" });
      expect(yield* probe(a)).toEqual({ caller: "Nabla · Laptop", modes: "auto/default" });

      // A refusal keeps the peer's reason.
      const notFound = yield* probe(a, undefined, "refuse").pipe(Effect.flip);
      expect(notFound).toMatchObject({ code: "thread_not_found", message: "No such thread." });
    }),
  ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect(
  "each machine's Linked environments beta gates links, and a link waits while it is off",
  () =>
    Effect.scoped(
      Effect.gen(function* () {
        const b = yield* serveB(box);
        const a = yield* makeA(laptop);
        const pairing = yield* b.auth.issuePairingCredential();
        const link = a.links.link({ url: b.url, pairingCode: pairing.credential, access: "auto" });

        yield* a.settings.updateSettings({ linkedEnvironmentsEnabled: false });
        expect(yield* link.pipe(Effect.flip)).toMatchObject({
          reason: "disabled",
          message: PeerLinks.LINKED_ENVIRONMENTS_OFF,
        });
        expect(yield* Ref.get(b.bearers)).toEqual([]);

        yield* a.settings.updateSettings({ linkedEnvironmentsEnabled: true });
        yield* b.settings.updateSettings({ linkedEnvironmentsEnabled: false });
        const refusedThere = yield* link.pipe(Effect.flip);
        expect(refusedThere.reason).toBe("pairing_rejected");
        expect(refusedThere.message).toContain("Linked environments is off on that machine");
        expect(yield* linkedSessions(b)).toEqual([]);

        yield* b.settings.updateSettings({ linkedEnvironmentsEnabled: true });
        yield* link;
        yield* b.settings.updateSettings({ linkedEnvironmentsEnabled: false });
        // Not final, so a task already running there picks up again once it is back on.
        const waiting = yield* probe(a).pipe(Effect.flip);
        expect(waiting.code).toBe("orchestration_error");
        expect(waiting.message).toContain("has Linked environments turned off");
        yield* b.settings.updateSettings({ linkedEnvironmentsEnabled: true });
        expect(yield* probe(a)).toEqual({ caller: "Nabla · Laptop", modes: "auto/default" });
      }),
    ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect("a link whose row cannot be stored keeps none of its token", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const b = yield* serveB(box);
      const held = yield* Ref.make<ReadonlySet<string>>(new Set());
      const noted = Layer.effect(
        ServerSecretStore.ServerSecretStore,
        Effect.map(ServerSecretStore.make, (store) =>
          ServerSecretStore.ServerSecretStore.of({
            ...store,
            set: (name, value) =>
              store
                .set(name, value)
                .pipe(Effect.andThen(Ref.update(held, (names) => new Set([...names, name])))),
            remove: (name) =>
              store
                .remove(name)
                .pipe(
                  Effect.andThen(
                    Ref.update(held, (names) => new Set([...names].filter((at) => at !== name))),
                  ),
                ),
          }),
        ),
      );
      const a = yield* makeA(laptop, noted);
      yield* a.sql`
        CREATE TRIGGER refuse_link BEFORE INSERT ON peer_environment_links
        BEGIN SELECT RAISE(ABORT, 'database or disk is full'); END
      `;
      const pairing = yield* b.auth.issuePairingCredential();
      const failed = yield* a.links
        .link({ url: b.url, pairingCode: pairing.credential, access: "auto" })
        .pipe(Effect.flip);
      expect(failed.reason).toBe("storage");
      expect(yield* Ref.get(held)).toEqual(new Set());
    }),
  ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect("two links racing to one peer leave the stored access matching the token", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const b = yield* serveB(box);
      const a = yield* makeA(laptop);
      const [first, second] = yield* Effect.all(
        [b.auth.issuePairingCredential(), b.auth.issuePairingCredential()],
        { concurrency: 2 },
      );
      yield* Effect.all(
        [
          a.links.link({ url: b.url, pairingCode: first.credential, access: "read-only" }),
          a.links.link({ url: b.url, pairingCode: second.credential, access: "full-access" }),
        ],
        { concurrency: 2 },
      );
      const [stored] = yield* a.links.list;
      // The token sent is the one issued with the access the row records.
      const { modes } = yield* probe(a);
      expect(modes).toBe(
        stored!.access === "read-only" ? "approval-required/default" : "full-access/default",
      );
    }),
  ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

/** A bare HTTP server on a socket of its own, answering with `handle`. */
const serveRaw = <E, R>(
  handle: (
    request: HttpServerRequest.HttpServerRequest,
  ) => Effect.Effect<HttpServerResponse.HttpServerResponse, E, R>,
) =>
  Layer.build(Layer.fresh(NodeHttpServer.layerTest)).pipe(
    Effect.flatMap((server) =>
      Effect.gen(function* () {
        yield* HttpServer.serve(Effect.flatMap(HttpServerRequest.HttpServerRequest, handle)).pipe(
          Layer.build,
        );
        const address = (yield* HttpServer.HttpServer).address;
        if (address._tag === "UnixPathAddress") return yield* Effect.die("expected a TCP address");
        return `http://127.0.0.1:${address.port}`;
      }).pipe(Effect.provideContext(server)),
    ),
  );

it.effect("never follows a peer's redirect with the pairing code", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const b = yield* serveB(box);
      const received = yield* Ref.make<ReadonlyArray<string>>([]);
      const elsewhere = yield* serveRaw((request) =>
        Ref.update(received, (seen) => [...seen, `${request.method} ${request.url}`]).pipe(
          Effect.as(HttpServerResponse.empty({ status: 404 })),
        ),
      );
      // Answers as B, then sends every linking request on to another address.
      const front = yield* serveRaw((request) =>
        request.url.startsWith("/.well-known/nabla-engine/environment")
          ? HttpClient.get(`${b.url}${request.url}`).pipe(
              Effect.flatMap((response) => response.text),
              Effect.map((body) =>
                HttpServerResponse.text(body, { contentType: "application/json" }),
              ),
              Effect.provide(FetchHttpClient.layer),
              Effect.orDie,
            )
          : Effect.succeed(
              HttpServerResponse.empty({
                status: 307,
                headers: { location: `${elsewhere}${request.url}` },
              }),
            ),
      );
      const a = yield* makeA(laptop);
      const pairing = yield* b.auth.issuePairingCredential();
      yield* a.links
        .link({ url: front, pairingCode: pairing.credential, access: "auto" })
        .pipe(Effect.flip);
      expect(yield* Ref.get(received)).toEqual([]);
      expect(yield* a.links.list).toEqual([]);
    }),
  ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect("never sends a link's token to an address that stops answering as that peer", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const b = yield* serveB(box);
      const a = yield* makeA(laptop);
      const pairing = yield* b.auth.issuePairingCredential();
      yield* a.links.link({ url: b.url, pairingCode: pairing.credential, access: "auto" });
      yield* probe(a);
      expect((yield* Ref.get(b.bearers)).length).toBeGreaterThan(0);

      // The address now answers as another environment, as a reused LAN address would.
      yield* Ref.set(b.descriptor, descriptorOf("environment-impostor", "Impostor"));
      yield* Ref.set(b.bearers, []);
      const failed = yield* probe(a).pipe(Effect.flip);
      expect(failed.message).toContain("Box did not answer");
      expect(yield* Ref.get(b.bearers)).toEqual([]);
      expect((yield* a.links.list).map((link) => link.status)).toEqual(["unreachable"]);
    }),
  ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect("lists a peer asleep at every address as unreachable within one probe budget", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const b = yield* serveB(box);
      // Another address of the same machine, asleep too.
      const wake = yield* Deferred.make<void>();
      const elsewhere = yield* serveRaw(() =>
        Deferred.await(wake).pipe(Effect.as(HttpServerResponse.empty({ status: 503 }))),
      );
      yield* Effect.addFinalizer(() => Deferred.succeed(wake, undefined));
      const a = yield* makeA(laptop);
      const pairing = yield* b.auth.issuePairingCredential();
      yield* a.links.link({
        url: b.url,
        alternateUrls: [elsewhere],
        pairingCode: pairing.credential,
        access: "auto",
      });

      yield* Ref.set(b.asleep, true);
      const listing = yield* a.links.list.pipe(Effect.forkScoped);
      yield* Queue.take(b.unanswered);
      yield* TestClock.adjust(Duration.seconds(3));
      const listed = yield* Fiber.join(listing);
      expect(listed.map((link) => link.status)).toEqual(["unreachable"]);
    }),
  ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect("lists a peer as reachable at another address while its first one sleeps", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const b = yield* serveB(box);
      const described = yield* HttpClient.get(`${b.url}/.well-known/nabla-engine/environment`).pipe(
        Effect.flatMap((response) => response.text),
        Effect.provide(FetchHttpClient.layer),
      );
      // Another address of the same machine that answers.
      const elsewhere = yield* serveRaw(() =>
        Effect.succeed(HttpServerResponse.text(described, { contentType: "application/json" })),
      );
      const a = yield* makeA(laptop);
      const pairing = yield* b.auth.issuePairingCredential();
      yield* a.links.link({
        url: b.url,
        alternateUrls: [elsewhere],
        pairingCode: pairing.credential,
        access: "auto",
      });

      yield* Ref.set(b.asleep, true);
      expect((yield* a.links.list).map((link) => link.status)).toEqual(["reachable"]);
    }),
  ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect("resolves a link at its answering address without waiting out a sleeping first", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const b = yield* serveB(box);
      const described = yield* HttpClient.get(`${b.url}/.well-known/nabla-engine/environment`).pipe(
        Effect.flatMap((response) => response.text),
        Effect.provide(FetchHttpClient.layer),
      );
      const elsewhere = yield* serveRaw(() =>
        Effect.succeed(HttpServerResponse.text(described, { contentType: "application/json" })),
      );
      const a = yield* makeA(laptop);
      const pairing = yield* b.auth.issuePairingCredential();
      yield* a.links.link({
        url: b.url,
        alternateUrls: [elsewhere],
        pairingCode: pairing.credential,
        access: "auto",
      });

      yield* Ref.set(b.asleep, true);
      const first = yield* a.links.resolve(box.environmentId).pipe(Effect.forkScoped);
      yield* Queue.take(b.unanswered);
      yield* TestClock.adjust(Duration.seconds(3));
      expect((yield* Fiber.join(first)).url).toBe(elsewhere);

      // The clock no longer moves: a resolve that probes the sleeping address first never returns.
      expect((yield* a.links.resolve(box.environmentId)).url).toBe(elsewhere);
    }),
  ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect("cancelling a descriptor probe aborts its request and leaves later resolves fresh", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const hold = yield* Ref.make(false);
      const requests = yield* Ref.make(0);
      const entered = yield* Deferred.make<void>();
      const interrupted = yield* Deferred.make<void>();
      const holdDescriptor = HttpRouter.middleware(
        (httpEffect) =>
          Effect.gen(function* () {
            const request = yield* HttpServerRequest.HttpServerRequest;
            if (request.url.startsWith("/.well-known/nabla-engine/environment")) {
              yield* Ref.update(requests, (count) => count + 1);
              if (yield* Ref.get(hold)) {
                return yield* Deferred.succeed(entered, undefined).pipe(
                  Effect.andThen(Effect.never),
                  Effect.onInterrupt(() =>
                    Deferred.succeed(interrupted, undefined).pipe(Effect.asVoid),
                  ),
                  Effect.interruptible,
                );
              }
            }
            return yield* httpEffect;
          }),
        { global: true },
      );
      const b = yield* servePeer(
        box,
        Layer.merge(McpHttpServer.toolkitRegistration(ProbeToolkit, probeHandlers), holdDescriptor),
      );
      const a = yield* makeA(laptop);
      const pairing = yield* b.auth.issuePairingCredential();
      yield* a.links.link({ url: b.url, pairingCode: pairing.credential, access: "auto" });
      yield* Ref.set(b.bearers, []);
      yield* Ref.set(requests, 0);
      yield* Ref.set(hold, true);

      const resolving = yield* a.links.resolve(box.environmentId).pipe(Effect.forkScoped);
      yield* Deferred.await(entered);
      yield* Fiber.interrupt(resolving);
      yield* Deferred.await(interrupted);

      yield* Ref.set(hold, false);
      expect((yield* a.links.resolve(box.environmentId)).url).toBe(b.url);
      expect(yield* Ref.get(requests)).toBe(2);
      expect(yield* Ref.get(b.bearers)).toEqual([]);
    }),
  ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.live("one dropped descriptor request does not list a live peer as unreachable", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const dropNext = yield* Ref.make(false);
      const dropOnce = HttpRouter.middleware(
        (httpEffect) =>
          Effect.gen(function* () {
            const request = yield* HttpServerRequest.HttpServerRequest;
            if (
              request.url.startsWith("/.well-known/nabla-engine/environment") &&
              (yield* Ref.getAndSet(dropNext, false))
            ) {
              return HttpServerResponse.empty({ status: 503 });
            }
            return yield* httpEffect;
          }),
        { global: true },
      );
      const b = yield* servePeer(
        box,
        Layer.merge(McpHttpServer.toolkitRegistration(ProbeToolkit, probeHandlers), dropOnce),
      );
      const a = yield* makeA(laptop);
      const pairing = yield* b.auth.issuePairingCredential();
      yield* a.links.link({ url: b.url, pairingCode: pairing.credential, access: "auto" });

      yield* Ref.set(dropNext, true);
      expect((yield* a.links.list).map((link) => link.status)).toEqual(["reachable"]);
    }),
  ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect("reads one stored link without asking the peer", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const b = yield* serveB(box);
      const a = yield* makeA(laptop);
      const pairing = yield* b.auth.issuePairingCredential();
      yield* a.links.link({ url: b.url, pairingCode: pairing.credential, access: "auto" });
      yield* Ref.set(b.probes, 0);

      const stored = yield* a.links.get(box.environmentId);
      expect(Option.map(stored, (link) => link.label)).toEqual(Option.some("Box"));
      expect(Option.isNone(yield* a.links.get(laptop.environmentId))).toBe(true);
      expect(yield* Ref.get(b.probes)).toBe(0);
    }),
  ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect("a linked peer that is renamed shows its new name", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const b = yield* serveB(box);
      const a = yield* makeA(laptop);
      const pairing = yield* b.auth.issuePairingCredential();
      yield* a.links.link({ url: b.url, pairingCode: pairing.credential, access: "auto" });

      yield* Ref.set(b.descriptor, descriptorOf(box.environmentId, "Box Mini"));
      expect((yield* a.links.resolve(box.environmentId)).link.label).toBe("Box Mini");
      const stored = yield* a.links.get(box.environmentId);
      expect(Option.map(stored, (link) => link.label)).toEqual(Option.some("Box Mini"));

      yield* Ref.set(b.descriptor, descriptorOf(box.environmentId, "Box Studio"));
      expect((yield* a.links.list).map((link) => link.label)).toEqual(["Box Studio"]);
      const storedAfterList = yield* a.links.get(box.environmentId);
      expect(Option.map(storedAfterList, (link) => link.label)).toEqual(Option.some("Box Studio"));
    }),
  ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect(
  "a link forgotten while it resolves says it is not linked, not that it lost its credential",
  () =>
    Effect.scoped(
      Effect.gen(function* () {
        const b = yield* serveB(box);
        const beforeGet = yield* Ref.make<Effect.Effect<void>>(Effect.void);
        const racing = Layer.effect(
          ServerSecretStore.ServerSecretStore,
          Effect.map(ServerSecretStore.make, (store) =>
            ServerSecretStore.ServerSecretStore.of({
              ...store,
              get: (name) =>
                Ref.getAndSet(beforeGet, Effect.void).pipe(
                  Effect.flatten,
                  Effect.andThen(store.get(name)),
                ),
            }),
          ),
        );
        const a = yield* makeA(laptop, racing);
        const pairing = yield* b.auth.issuePairingCredential();
        yield* a.links.link({ url: b.url, pairingCode: pairing.credential, access: "auto" });

        yield* Ref.set(beforeGet, Effect.orDie(Effect.asVoid(a.links.unlink(box.environmentId))));
        const forgotten = yield* probe(a).pipe(Effect.flip);
        expect(forgotten.message).toContain("not linked to");
      }),
    ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect("tells the agent to link again once the peer revokes the link or it expires", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const b = yield* serveB(box);
      const a = yield* makeA(laptop);
      const pairing = yield* b.auth.issuePairingCredential();
      yield* a.links.link({ url: b.url, pairingCode: pairing.credential, access: "auto" });
      yield* probe(a);

      const [session] = yield* linkedSessions(b);
      yield* b.auth.revokeSession(session!.sessionId);
      const revoked = yield* probe(a).pipe(Effect.flip);
      expect(revoked.code).toBe("capability_denied");
      expect(revoked.message).toContain("revoked there");

      yield* a.links.link({
        url: b.url,
        pairingCode: (yield* b.auth.issuePairingCredential()).credential,
        access: "auto",
      });
      // A link made with a peer that later answers without the fence, as
      // one made before the fence or a peer moved back to such a version.
      yield* Ref.set(b.descriptor, descriptorOf("environment-box", "Box", { linkFence: false }));
      yield* Ref.set(b.bearers, []);
      const unfenced = yield* probe(a).pipe(Effect.flip);
      expect(unfenced.code).toBe("capability_denied");
      expect(unfenced.message).toContain("cannot keep a linked agent's limits");
      expect(yield* Ref.get(b.bearers)).toEqual([]);
      yield* Ref.set(b.descriptor, box);

      // A link stored before links were marked: its session there is not a
      // link's, so the peer would not fence its work even though it can.
      yield* a.sql`UPDATE peer_environment_links SET fenced = 0`;
      // Linking again is its only way back, as for an expired link.
      expect((yield* a.links.list).map((link) => link.status)).toEqual(["expired"]);
      const legacy = yield* probe(a).pipe(Effect.flip);
      expect(legacy.code).toBe("capability_denied");
      expect(legacy.message).toContain("Link it again");
      expect(yield* Ref.get(b.bearers)).toEqual([]);
      yield* a.links.link({
        url: b.url,
        pairingCode: (yield* b.auth.issuePairingCredential()).credential,
        access: "auto",
      });
      yield* probe(a);

      yield* TestClock.adjust(Duration.days(31));
      expect((yield* a.links.list).map((link) => link.status)).toEqual(["expired"]);
      yield* Ref.set(b.bearers, []);
      const expired = yield* probe(a).pipe(Effect.flip);
      expect(expired.code).toBe("capability_denied");
      expect(expired.message).toContain("expired");
      expect(yield* Ref.get(b.bearers)).toEqual([]);
    }),
  ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect(
  "refuses to link itself, plain http off this machine and the tailnet, or a peer that cannot hold a linked agent to its limits",
  () =>
    Effect.scoped(
      Effect.gen(function* () {
        const b = yield* serveB(
          descriptorOf("environment-box", "Box", { mcpModeLimitHeader: false }),
        );
        const a = yield* makeA(laptop);
        const pairing = yield* b.auth.issuePairingCredential();
        const older = yield* a.links
          .link({ url: b.url, pairingCode: pairing.credential, access: "auto" })
          .pipe(Effect.flip);
        expect(older.reason).toBe("incompatible");
        // Nor one whose link's work could reach the user's own threads there.
        yield* Ref.set(b.descriptor, descriptorOf("environment-box", "Box", { linkFence: false }));
        const unfenced = yield* a.links
          .link({ url: b.url, pairingCode: pairing.credential, access: "auto" })
          .pipe(Effect.flip);
        expect(unfenced.reason).toBe("incompatible");

        // Plain http to a LAN address would carry the code and token in clear.
        const lan = yield* a.links
          .link({
            url: "http://192.168.1.20:3773",
            pairingCode: pairing.credential,
            access: "auto",
          })
          .pipe(Effect.flip);
        expect(lan.message).toContain("plain http");
        const lanAlternate = yield* a.links
          .link({
            url: b.url,
            alternateUrls: ["http://192.168.1.20:3773"],
            pairingCode: pairing.credential,
            access: "auto",
          })
          .pipe(Effect.flip);
        expect(lanAlternate.message).toContain("plain http");

        yield* Ref.set(b.descriptor, laptop);
        const self = yield* a.links
          .link({ url: b.url, pairingCode: pairing.credential, access: "auto" })
          .pipe(Effect.flip);
        expect(self.reason).toBe("self");
        // Neither attempt spent the pairing code on a session.
        expect(yield* linkedSessions(b)).toEqual([]);
      }),
    ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect(
  "linking a picked machine skips an address that answers as another, and never signs in there",
  () =>
    Effect.scoped(
      Effect.gen(function* () {
        const impostor = yield* serveApart(descriptorOf("environment-impostor", "Impostor"));
        const b = yield* serveB(box);
        const a = yield* makeA(laptop);
        const pairing = yield* b.auth.issuePairingCredential();
        const linked = yield* a.links.link({
          url: impostor.url,
          alternateUrls: [b.url],
          pairingCode: pairing.credential,
          access: "auto",
          expectedEnvironmentId: box.environmentId,
        });
        expect(linked).toMatchObject({ environmentId: box.environmentId, urls: [b.url] });
        // A picked machine is never linked at this machine's own listening port on loopback.
        const ownPortContext = yield* layerLinkingEnvironment(laptop).pipe(
          Layer.provide(Layer.succeed(PeerLinks.OwnLoopbackPort, Number(new URL(b.url).port))),
          Layer.build,
        );
        const ownPortLinks = Context.get(ownPortContext, PeerLinks.PeerLinks);
        const own = yield* ownPortLinks
          .link({
            url: b.url.replace("127.0.0.1", "localhost"),
            pairingCode: pairing.credential,
            access: "auto",
            expectedEnvironmentId: box.environmentId,
          })
          .pipe(Effect.flip);
        expect(own.message).toContain("is this machine");
        yield* probe(a);
        expect(yield* linkedSessions(impostor)).toEqual([]);
        expect(yield* Ref.get(impostor.bearers)).toEqual([]);
        expect((yield* linkedSessions(b)).length).toBe(1);

        // An address alone that answers as the linked box never takes over its link.
        yield* Ref.set(impostor.descriptor, box);
        const second = yield* impostor.auth.issuePairingCredential();
        const taken = yield* a.links
          .link({ url: impostor.url, pairingCode: second.credential, access: "auto" })
          .pipe(Effect.flip);
        expect(taken.message).toContain("already linked");
        expect(yield* linkedSessions(impostor)).toEqual([]);
        expect(Option.getOrUndefined(yield* a.links.get(box.environmentId))?.urls).toEqual([b.url]);
        // The address the link already has still renews it.
        const renewal = yield* b.auth.issuePairingCredential();
        expect(
          yield* a.links.link({ url: b.url, pairingCode: renewal.credential, access: "auto" }),
        ).toMatchObject({ urls: [b.url] });
      }),
    ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect("linking a picked machine that answers nowhere names it and links nothing", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const impostor = yield* serveApart(descriptorOf("environment-impostor", "Impostor"));
      const a = yield* makeA(laptop);
      const failed = yield* a.links
        .link({
          url: impostor.url,
          alternateUrls: ["http://192.168.1.20:3773"],
          pairingCode: "unused",
          access: "auto",
          expectedEnvironmentId: box.environmentId,
          expectedLabel: "Box",
        })
        .pipe(Effect.flip);
      expect(failed.reason).toBe("unreachable");
      expect(failed.message).toBe(
        `This environment could not reach Box: ${new URL(impostor.url).origin} answered as another environment, Impostor. http://192.168.1.20:3773 is plain http, which would send the link's credentials unencrypted. Use its https address, or its Tailscale address.`,
      );
      expect(yield* a.links.list).toEqual([]);
      expect(yield* linkedSessions(impostor)).toEqual([]);

      // Every address refused: the message says why.
      const refused = yield* a.links
        .link({
          url: "http://192.168.1.20:3773",
          pairingCode: "unused",
          access: "auto",
          expectedEnvironmentId: box.environmentId,
          expectedLabel: "Box",
        })
        .pipe(Effect.flip);
      expect(refused.message).toContain("could not reach Box");
      expect(refused.message).toContain("plain http");
    }),
  ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.live("linking an address with nothing listening says so, unlike one that is not Nabla", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const closed = yield* Effect.scoped(
        serveRaw(() => Effect.succeed(HttpServerResponse.empty({ status: 404 }))),
      );
      const notEngine = yield* serveRaw(() =>
        Effect.succeed(
          HttpServerResponse.text("<h1>Not Found</h1>", { status: 404, contentType: "text/html" }),
        ),
      );
      const a = yield* makeA(laptop);
      const linking = (url: string) =>
        a.links.link({ url, pairingCode: "unused", access: "auto" }).pipe(Effect.flip);
      expect((yield* linking(closed)).message).toBe(`${closed} did not answer (ECONNREFUSED).`);
      expect((yield* linking(notEngine)).message).toBe(
        `${notEngine} answered, but not as a Nabla environment this version understands.`,
      );
      expect(yield* a.links.list).toEqual([]);
    }),
  ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

/** An https listener whose certificate this machine does not trust. */
const untrustedLocalhostTls = (() => {
  return import("../testSelfSignedTls.ts").then((m) => m.generateEphemeralLocalhostTls());
})();

const serveUntrusted = Effect.promise(() => untrustedLocalhostTls).pipe(
  Effect.flatMap((tls) =>
    Layer.build(
      Layer.fresh(
        NodeHttpServer.layerServer(
          () =>
            NodeHttps.createServer({
              key: tls.key,
              cert: tls.cert,
            }),
          { port: 0, host: "127.0.0.1" },
        ),
      ),
    ),
  ),
  Effect.map((server) => {
    const address = Context.get(server, HttpServer.HttpServer).address;
    if (address._tag === "UnixPathAddress") throw new Error("expected a TCP address");
    return `https://127.0.0.1:${address.port}`;
  }),
);

it.effect("names an untrusted certificate instead of calling the peer something else", () =>
  Effect.scoped(
    Effect.gen(function* () {
      const untrusted = yield* serveUntrusted;
      const a = yield* makeA(laptop);
      const failed = yield* a.links
        .link({ url: untrusted, pairingCode: "unused", access: "auto" })
        .pipe(Effect.flip);
      expect(failed.reason).toBe("unreachable");
      expect(failed.message).toContain("certificate this machine rejected");
      expect(failed.message).toContain("DEPTH_ZERO_SELF_SIGNED_CERT");
      expect(yield* a.links.list).toEqual([]);

      // A stored link tries its next address past an untrusted one.
      const b = yield* serveB(box);
      const pairing = yield* b.auth.issuePairingCredential();
      yield* a.links.link({ url: b.url, pairingCode: pairing.credential, access: "auto" });
      yield* a.sql`
        UPDATE peer_environment_links
        SET urls_json = ${JSON.stringify([untrusted, b.url])}
        WHERE environment_id = ${box.environmentId}
      `;
      expect((yield* a.links.resolve(box.environmentId)).url).toBe(b.url);
      expect((yield* a.links.list).map((link) => link.status)).toEqual(["reachable"]);
    }),
  ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it("reads Node's TLS verification code from anywhere in a cause chain", () => {
  for (const code of [
    "DEPTH_ZERO_SELF_SIGNED_CERT",
    "UNABLE_TO_VERIFY_LEAF_SIGNATURE",
    "CERT_HAS_EXPIRED",
    "ERR_TLS_CERT_ALTNAME_INVALID",
    "HOSTNAME_MISMATCH",
    "INVALID_CA",
    "INVALID_PURPOSE",
    "PATH_LENGTH_EXCEEDED",
  ]) {
    expect(PeerLinks.certificateErrorCode({ code })).toBe(code);
  }
  const wrapped = { message: "fetch failed", cause: { cause: { code: "INVALID_CA" } } };
  expect(PeerLinks.certificateErrorCode(wrapped)).toBe("INVALID_CA");
  expect(PeerLinks.certificateErrorCode({ cause: { code: "ECONNREFUSED" } })).toBeUndefined();
  expect(PeerLinks.certificateErrorCode(new Error("timed out"))).toBeUndefined();
});

it.effect(
  "allows a loopback proxy on a distinct port for a remote expectedEnvironmentId while still refusing own port and self-links (D684)",
  () =>
    Effect.scoped(
      Effect.gen(function* () {
        const remote = yield* serveB(box);
        const remotePort = Number(new URL(remote.url).port);
        const ownPort = remotePort === 44001 ? 44002 : 44001;

        const distinctPortContext = yield* layerLinkingEnvironment(laptop).pipe(
          Layer.provide(Layer.succeed(PeerLinks.OwnLoopbackPort, ownPort)),
          Layer.build,
        );
        const distinctLinks = Context.get(distinctPortContext, PeerLinks.PeerLinks);
        const distinctPeer = Context.get(distinctPortContext, PeerMcpClient.PeerMcpClient);

        // `localhost` triggers `isOwnLoopback === true` in the testkit, proving the distinct-port
        // loopback proxy check passes when descriptor matches `expectedEnvironmentId` and !== self.
        const loopbackProxyUrl = remote.url.replace("127.0.0.1", "localhost");
        const pairing = yield* remote.auth.issuePairingCredential();
        const linked = yield* distinctLinks.link({
          url: loopbackProxyUrl,
          pairingCode: pairing.credential,
          access: "auto",
          expectedEnvironmentId: box.environmentId,
          expectedLabel: "Box",
        });
        expect(linked).toMatchObject({
          environmentId: box.environmentId,
          label: "Box",
          urls: [loopbackProxyUrl],
        });
        expect(
          yield* distinctPeer.call({
            environmentId: box.environmentId,
            tool: "probe",
            arguments: {},
            limits: { runtimeMode: "full-access", interactionMode: "default" },
            success: Probe,
          }),
        ).toEqual({ caller: "Nabla · Laptop", modes: "auto/default" });

        // Own listening port on loopback is strictly rejected before probing.
        const samePortContext = yield* layerLinkingEnvironment(laptop).pipe(
          Layer.provide(Layer.succeed(PeerLinks.OwnLoopbackPort, remotePort)),
          Layer.build,
        );
        const samePortLinks = Context.get(samePortContext, PeerLinks.PeerLinks);
        const samePortError = yield* samePortLinks
          .link({
            url: loopbackProxyUrl,
            pairingCode: (yield* remote.auth.issuePairingCredential()).credential,
            access: "auto",
            expectedEnvironmentId: box.environmentId,
            expectedLabel: "Box",
          })
          .pipe(Effect.flip);
        expect(samePortError.reason).toBe("unreachable");
        expect(samePortError.message).toContain("is this machine");

        // Self-linking (expectedEnvironmentId === self OR loopback proxy answering as self) is strictly refused.
        const selfExpected = yield* distinctLinks
          .link({
            url: loopbackProxyUrl,
            pairingCode: (yield* remote.auth.issuePairingCredential()).credential,
            access: "auto",
            expectedEnvironmentId: laptop.environmentId,
          })
          .pipe(Effect.flip);
        expect(selfExpected.reason).toBe("self");

        yield* Ref.set(remote.descriptor, laptop);
        const selfAnswered = yield* distinctLinks
          .link({
            url: loopbackProxyUrl,
            pairingCode: (yield* remote.auth.issuePairingCredential()).credential,
            access: "auto",
            expectedEnvironmentId: box.environmentId,
            expectedLabel: "Box",
          })
          .pipe(Effect.flip);
        expect(selfAnswered.reason).toBe("unreachable");
        expect(selfAnswered.message).toContain("is this machine");
      }),
    ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect(
  "serializes concurrent link + link and link + unlink per peer with zero orphaned secrets",
  () =>
    Effect.scoped(
      Effect.gen(function* () {
        const b = yield* serveB(box);
        const held = yield* Ref.make<ReadonlySet<string>>(new Set());
        const trackedSecrets = Layer.effect(
          ServerSecretStore.ServerSecretStore,
          Effect.map(ServerSecretStore.make, (store) =>
            ServerSecretStore.ServerSecretStore.of({
              ...store,
              set: (name, value) =>
                store
                  .set(name, value)
                  .pipe(Effect.andThen(Ref.update(held, (names) => new Set([...names, name])))),
              remove: (name) =>
                store
                  .remove(name)
                  .pipe(
                    Effect.andThen(
                      Ref.update(held, (names) => new Set([...names].filter((at) => at !== name))),
                    ),
                  ),
            }),
          ),
        );
        const a = yield* makeA(laptop, trackedSecrets);

        // Concurrent link + link for the same peer leaves exactly 1 secret matching the DB row.
        const [first, second, third] = yield* Effect.all(
          [
            b.auth.issuePairingCredential(),
            b.auth.issuePairingCredential(),
            b.auth.issuePairingCredential(),
          ],
          { concurrency: 3 },
        );
        yield* Effect.all(
          [
            a.links.link({ url: b.url, pairingCode: first.credential, access: "read-only" }),
            a.links.link({ url: b.url, pairingCode: second.credential, access: "auto" }),
            a.links.link({ url: b.url, pairingCode: third.credential, access: "full-access" }),
          ],
          { concurrency: "unbounded" },
        );
        const rowsAfterLink = yield* a.sql<{ secret_name: string }>`
          SELECT secret_name FROM peer_environment_links WHERE environment_id = ${box.environmentId}
        `;
        expect(rowsAfterLink).toHaveLength(1);
        const secretsAfterLink = yield* Ref.get(held);
        expect([...secretsAfterLink]).toEqual([rowsAfterLink[0]!.secret_name]);

        // Concurrent link + unlink leaves DB and secret store strictly consistent with zero orphans.
        for (let round = 0; round < 5; round += 1) {
          const pairing = yield* b.auth.issuePairingCredential();
          yield* Effect.all(
            [
              a.links.link({ url: b.url, pairingCode: pairing.credential, access: "auto" }),
              a.links.unlink(box.environmentId),
            ],
            { concurrency: 2 },
          );
          const rows = yield* a.sql<{ secret_name: string }>`
            SELECT secret_name FROM peer_environment_links WHERE environment_id = ${box.environmentId}
          `;
          const storedSecrets = [...(yield* Ref.get(held))];
          if (rows.length === 0) {
            expect(storedSecrets, `round ${round} unlinked`).toEqual([]);
          } else {
            expect(rows, `round ${round} linked`).toHaveLength(1);
            expect(storedSecrets, `round ${round} linked`).toEqual([rows[0]!.secret_name]);
          }
        }
      }),
    ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect(
  "validates OwnLoopbackPort (1..65535), falls back to HttpServer port when 0, and guards both answeringAs and answeringAt across localhost/127.0.0.1/[::1]",
  () =>
    Effect.scoped(
      Effect.gen(function* () {
        const remote = yield* serveB(box);
        const remotePort = Number(new URL(remote.url).port);

        // 1. OwnLoopbackPort = 0 with a live HttpServer on `ownPort` falls back to `HttpServer.address.port`.
        const ownServer = yield* Layer.build(Layer.fresh(NodeHttpServer.layerTest));
        const ownAddress = Context.get(ownServer, HttpServer.HttpServer).address;
        if (ownAddress._tag === "UnixPathAddress") {
          return yield* Effect.die("expected TCP address");
        }
        const ownPort = ownAddress.port;

        const fallbackContext = yield* layerLinkingEnvironment(
          laptop,
          ServerSecretStore.layer,
          undefined,
          isLocalLoopbackHost,
        ).pipe(
          Layer.provide(Layer.succeed(PeerLinks.OwnLoopbackPort, 0)),
          Layer.provide(Layer.succeedContext(ownServer)),
          Layer.build,
        );
        const fallbackLinks = Context.get(fallbackContext, PeerLinks.PeerLinks);

        // Same-port loopback on localhost, 127.0.0.1, and [::1] is rejected before probing
        // for BOTH answeringAs (expectedEnvironmentId set) and answeringAt (omitted).
        for (const ownUrl of [
          `http://localhost:${ownPort}`,
          `http://127.0.0.1:${ownPort}`,
          `http://[::1]:${ownPort}`,
        ]) {
          const asErr = yield* fallbackLinks
            .link({
              url: ownUrl,
              pairingCode: "unused",
              access: "auto",
              expectedEnvironmentId: box.environmentId,
              expectedLabel: "Box",
            })
            .pipe(Effect.flip);
          expect(asErr.reason, `answeringAs ${ownUrl}`).toBe("unreachable");
          expect(asErr.message, `answeringAs ${ownUrl}`).toContain("is this machine");

          const atErr = yield* fallbackLinks
            .link({
              url: ownUrl,
              pairingCode: "unused",
              access: "auto",
            })
            .pipe(Effect.flip);
          expect(atErr.reason, `answeringAt ${ownUrl}`).toBe("self");
        }

        // Distinct loopback port (remotePort !== ownPort) still links cleanly when OwnLoopbackPort=0 fell back to ownPort.
        expect(remotePort).not.toBe(ownPort);
        const pairing = yield* remote.auth.issuePairingCredential();
        const linked = yield* fallbackLinks.link({
          url: remote.url,
          pairingCode: pairing.credential,
          access: "auto",
          expectedEnvironmentId: box.environmentId,
          expectedLabel: "Box",
        });
        expect(linked.environmentId).toBe(box.environmentId);

        // 2. OwnLoopbackPort = 0 with NO HttpServer and ServerConfig.port = 0 cannot determine a valid port
        // and therefore refuses ALL loopback candidates (localhost, 127.0.0.1, [::1]) in both paths.
        const unknownPortContext = yield* layerLinkingEnvironment(
          laptop,
          ServerSecretStore.layer,
          undefined,
          isLocalLoopbackHost,
        ).pipe(Layer.provide(Layer.succeed(PeerLinks.OwnLoopbackPort, 0)), Layer.build);
        const unknownPortLinks = Context.get(unknownPortContext, PeerLinks.PeerLinks);
        yield* Ref.set(remote.probes, 0);

        for (const candidateUrl of [
          `http://localhost:${remotePort}`,
          `http://127.0.0.1:${remotePort}`,
          `http://[::1]:${remotePort}`,
        ]) {
          const asErr = yield* unknownPortLinks
            .link({
              url: candidateUrl,
              pairingCode: "unused",
              access: "auto",
              expectedEnvironmentId: box.environmentId,
              expectedLabel: "Box",
            })
            .pipe(Effect.flip);
          expect(asErr.reason, `unknown-port answeringAs ${candidateUrl}`).toBe("unreachable");
          expect(asErr.message, `unknown-port answeringAs ${candidateUrl}`).toContain(
            "is this machine",
          );

          const atErr = yield* unknownPortLinks
            .link({
              url: candidateUrl,
              pairingCode: "unused",
              access: "auto",
            })
            .pipe(Effect.flip);
          expect(atErr.reason, `unknown-port answeringAt ${candidateUrl}`).toBe("self");
        }
        // Zero network probes occurred because the same-port guard rejected before connecting.
        expect(yield* Ref.get(remote.probes)).toBe(0);
      }),
    ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect(
  "cleans up secret files when chmod fails during set or a secret store fails after persisting bytes",
  () =>
    Effect.scoped(
      Effect.gen(function* () {
        const b = yield* serveB(box);

        // (a) Real FileSystem chmod failure during ServerSecretStore.set leaves zero orphan files.
        let chmodSecretsDir = "";
        const chmodFailSecrets = Layer.effect(
          ServerSecretStore.ServerSecretStore,
          ServerSecretStore.make.pipe(
            Effect.tap((store) =>
              Effect.sync(() => {
                chmodSecretsDir = store.directory ?? "";
              }),
            ),
            Effect.provide(
              Layer.effect(
                FileSystem.FileSystem,
                Effect.map(FileSystem.FileSystem, (fs) => ({
                  ...fs,
                  chmod: (path, mode) =>
                    /[\\/]peer-link-[^\\/]+$/u.test(String(path))
                      ? Effect.fail(
                          PlatformError.systemError({
                            _tag: "PermissionDenied",
                            module: "FileSystem",
                            method: "chmod",
                            pathOrDescriptor: String(path),
                            description: "Simulated chmod failure during secret write.",
                          }),
                        )
                      : fs.chmod(path, mode),
                })),
              ),
            ),
          ),
        );
        const ctxChmod = yield* layerLinkingEnvironment(laptop, chmodFailSecrets).pipe(Layer.build);
        const linksChmod = Context.get(ctxChmod, PeerLinks.PeerLinks);
        const fsChmod = Context.get(ctxChmod, FileSystem.FileSystem);
        const chmodErr = yield* linksChmod
          .link({
            url: b.url,
            pairingCode: (yield* b.auth.issuePairingCredential()).credential,
            access: "auto",
          })
          .pipe(Effect.flip);
        expect(chmodErr.reason).toBe("storage");
        expect(yield* linksChmod.list).toEqual([]);
        const filesAfterChmodFail = (yield* fsChmod.readDirectory(chmodSecretsDir)).filter((name) =>
          name.startsWith("peer-link-"),
        );
        expect(filesAfterChmodFail).toEqual([]);

        // (b) A custom store whose `set` persists the file and then fails (post-rename failure)
        //     still triggers PeerLinks rollback removal so no orphan secret remains on disk.
        let postWriteSecretsDir = "";
        const postWriteFailSecrets = Layer.effect(
          ServerSecretStore.ServerSecretStore,
          Effect.map(ServerSecretStore.make, (store) => {
            postWriteSecretsDir = store.directory ?? "";
            return ServerSecretStore.ServerSecretStore.of({
              ...store,
              set: (name, value) =>
                store.set(name, value).pipe(
                  Effect.andThen(
                    Effect.fail(
                      new ServerSecretStore.SecretStorePersistError({
                        resource: `secret ${name}`,
                        cause: new Error("simulated post-rename chmod failure"),
                      }),
                    ),
                  ),
                ),
            });
          }),
        );
        const ctxPostWrite = yield* layerLinkingEnvironment(laptop, postWriteFailSecrets).pipe(
          Layer.build,
        );
        const linksPostWrite = Context.get(ctxPostWrite, PeerLinks.PeerLinks);
        const fsPostWrite = Context.get(ctxPostWrite, FileSystem.FileSystem);
        const postWriteErr = yield* linksPostWrite
          .link({
            url: b.url,
            pairingCode: (yield* b.auth.issuePairingCredential()).credential,
            access: "auto",
          })
          .pipe(Effect.flip);
        expect(postWriteErr.reason).toBe("storage");
        expect(yield* linksPostWrite.list).toEqual([]);
        const filesAfterPostWriteFail = (yield* fsPostWrite.readDirectory(
          postWriteSecretsDir,
        )).filter((name) => name.startsWith("peer-link-"));
        expect(filesAfterPostWriteFail).toEqual([]);
      }),
    ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect(
  "retries and cleans up orphaned peer secrets after transient remove failures on link replacement and unlink",
  () =>
    Effect.scoped(
      Effect.gen(function* () {
        const b = yield* serveB(box);
        const failRemove = yield* Ref.make(false);
        let flakySecretsDir = "";
        const flakySecrets = Layer.effect(
          ServerSecretStore.ServerSecretStore,
          Effect.map(ServerSecretStore.make, (store) => {
            flakySecretsDir = store.directory ?? "";
            return ServerSecretStore.ServerSecretStore.of({
              ...store,
              remove: (name) =>
                Ref.get(failRemove).pipe(
                  Effect.flatMap((shouldFail) =>
                    shouldFail
                      ? Effect.fail(
                          new ServerSecretStore.SecretStoreRemoveError({
                            resource: `secret ${name}`,
                            cause: new Error("simulated EBUSY during secret remove"),
                          }),
                        )
                      : store.remove(name),
                  ),
                ),
            });
          }),
        );
        const context = yield* layerLinkingEnvironment(laptop, flakySecrets).pipe(Layer.build);
        const links = Context.get(context, PeerLinks.PeerLinks);
        const sql = Context.get(context, SqlClient.SqlClient);
        const fs = Context.get(context, FileSystem.FileSystem);

        const peerSecretFiles = () =>
          fs
            .readDirectory(flakySecretsDir)
            .pipe(
              Effect.map((files) =>
                files.filter((name) => name.startsWith("peer-link-")).toSorted(),
              ),
            );

        // 1. Initial link creates secret S1.
        yield* links.link({
          url: b.url,
          pairingCode: (yield* b.auth.issuePairingCredential()).credential,
          access: "auto",
        });
        const [firstRow] = yield* sql<{ readonly secret_name: string }>`
          SELECT secret_name FROM peer_environment_links WHERE environment_id = ${box.environmentId}
        `;
        const secret1 = firstRow!.secret_name;
        expect(yield* peerSecretFiles()).toEqual([`${secret1}.bin`]);

        // 2. Transient remove failure during link replacement (S1 -> S2) keeps S1 queued durably.
        yield* Ref.set(failRemove, true);
        yield* links.link({
          url: b.url,
          pairingCode: (yield* b.auth.issuePairingCredential()).credential,
          access: "full-access",
        });
        const [secondRow] = yield* sql<{ readonly secret_name: string }>`
          SELECT secret_name FROM peer_environment_links WHERE environment_id = ${box.environmentId}
        `;
        const secret2 = secondRow!.secret_name;
        expect(secret2).not.toBe(secret1);
        expect(yield* peerSecretFiles()).toEqual([`${secret1}.bin`, `${secret2}.bin`].toSorted());
        expect(
          yield* sql<{ readonly secret_name: string }>`
            SELECT secret_name FROM peer_link_pending_secret_deletions
          `,
        ).toEqual([{ secret_name: secret1 }]);

        // Once remove recovers, a subsequent `list` retries and deletes S1 cleanly.
        yield* Ref.set(failRemove, false);
        yield* links.list;
        expect(yield* peerSecretFiles()).toEqual([`${secret2}.bin`]);
        expect(yield* sql`SELECT secret_name FROM peer_link_pending_secret_deletions`).toEqual([]);

        // 3. Transient remove failure during `unlink` deletes the row but preserves S2's key name
        //    so retrying `unlink` cleans up S2 cleanly without losing its name!
        yield* Ref.set(failRemove, true);
        const unlinkErr = yield* links.unlink(box.environmentId).pipe(Effect.flip);
        expect(unlinkErr.reason).toBe("storage");
        expect(
          yield* sql`SELECT * FROM peer_environment_links WHERE environment_id = ${box.environmentId}`,
        ).toEqual([]);
        expect(yield* peerSecretFiles()).toEqual([`${secret2}.bin`]);
        expect(
          yield* sql<{ readonly secret_name: string }>`
            SELECT secret_name FROM peer_link_pending_secret_deletions
          `,
        ).toEqual([{ secret_name: secret2 }]);

        // Retrying `unlink` after remove recovers deletes S2 and clears the pending table!
        yield* Ref.set(failRemove, false);
        expect(yield* links.unlink(box.environmentId)).toBe(false);
        expect(yield* peerSecretFiles()).toEqual([]);
        expect(yield* sql`SELECT secret_name FROM peer_link_pending_secret_deletions`).toEqual([]);
      }),
    ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect(
  "restores the exact prior PeerLink row and secret when beforeFinalize fails inside withPeerLock",
  () =>
    Effect.scoped(
      Effect.gen(function* () {
        const b = yield* serveB(box);
        let capturedSecrets!: ServerSecretStore.ServerSecretStore["Service"];
        const captureSecrets = Layer.effect(
          ServerSecretStore.ServerSecretStore,
          Effect.map(ServerSecretStore.make, (store) => {
            capturedSecrets = store;
            return store;
          }),
        );
        const context = yield* layerLinkingEnvironment(laptop, captureSecrets).pipe(Layer.build);
        const links = Context.get(context, PeerLinks.PeerLinks);
        const peer = Context.get(context, PeerMcpClient.PeerMcpClient);
        const sql = Context.get(context, SqlClient.SqlClient);
        const fs = Context.get(context, FileSystem.FileSystem);
        const secrets = capturedSecrets;

        yield* links.link({
          url: b.url,
          pairingCode: (yield* b.auth.issuePairingCredential()).credential,
          access: "auto",
        });
        const [priorRow] = yield* sql<{ readonly secret_name: string; readonly access: string }>`
          SELECT secret_name, access FROM peer_environment_links WHERE environment_id = ${box.environmentId}
        `;
        const priorSecretBytes = Array.from(
          Option.getOrThrow(yield* secrets.get(priorRow!.secret_name)),
        );

        const failed = yield* links
          .link(
            {
              url: b.url,
              pairingCode: (yield* b.auth.issuePairingCredential()).credential,
              access: "read-only",
            },
            {
              beforeFinalize: () =>
                Effect.fail(
                  new PeerLinkError({
                    reason: "storage",
                    message: "Simulated finalize failure.",
                  }),
                ),
            },
          )
          .pipe(Effect.flip);
        expect(failed.reason).toBe("storage");
        expect(failed.message).toBe("Simulated finalize failure.");

        const [afterRow] = yield* sql<{ readonly secret_name: string; readonly access: string }>`
          SELECT secret_name, access FROM peer_environment_links WHERE environment_id = ${box.environmentId}
        `;
        expect(afterRow).toEqual(priorRow);
        expect(Array.from(Option.getOrThrow(yield* secrets.get(priorRow!.secret_name)))).toEqual(
          priorSecretBytes,
        );
        const remainingFiles = (yield* fs.readDirectory(secrets.directory!)).filter((name) =>
          name.startsWith("peer-link-"),
        );
        expect(remainingFiles).toEqual([`${priorRow!.secret_name}.bin`]);
        expect(
          yield* peer.call({
            environmentId: box.environmentId,
            tool: "probe",
            arguments: {},
            limits: { runtimeMode: "full-access", interactionMode: "default" },
            success: Probe,
          }),
        ).toEqual({ caller: "Nabla · Laptop", modes: "auto/default" });
      }),
    ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);

it.effect(
  "recovers orphaned secrets across process restarts at every crash boundary and refuses pre-write queue failures before writing secret files",
  () =>
    Effect.scoped(
      Effect.gen(function* () {
        const b = yield* serveB(box);

        type CrashBehavior = {
          crashAfterSet: boolean;
          blockRemove: boolean;
          setCalls: number;
          lastWrittenSecret: string | undefined;
        };
        const behavior: CrashBehavior = {
          crashAfterSet: false,
          blockRemove: false,
          setCalls: 0,
          lastWrittenSecret: undefined,
        };
        let realSecrets!: ServerSecretStore.ServerSecretStore["Service"];

        const wrappedSecretsLayer = Layer.effect(
          ServerSecretStore.ServerSecretStore,
          Effect.map(ServerSecretStore.make, (store) => {
            realSecrets = store;
            return ServerSecretStore.ServerSecretStore.of({
              ...store,
              set: (name, value) =>
                Effect.gen(function* () {
                  behavior.setCalls += 1;
                  behavior.lastWrittenSecret = name;
                  yield* store.set(name, value);
                  if (behavior.crashAfterSet) {
                    // Simulate abrupt process death immediately after persisting the file:
                    // block any subsequent in-process cleanup so the restart sweep must recover.
                    behavior.blockRemove = true;
                    return yield* new ServerSecretStore.SecretStorePersistError({
                      resource: `secret ${name}`,
                      cause: new Error("simulated crash after secret write"),
                    });
                  }
                }),
              remove: (name) =>
                behavior.blockRemove
                  ? Effect.fail(
                      new ServerSecretStore.SecretStoreRemoveError({
                        resource: `secret ${name}`,
                        cause: new Error("simulated process crash before secret remove"),
                      }),
                    )
                  : store.remove(name),
            });
          }),
        );

        const proc1Ctx = yield* layerLinkingEnvironment(laptop, wrappedSecretsLayer).pipe(
          Layer.build,
        );
        const links1 = Context.get(proc1Ctx, PeerLinks.PeerLinks);
        const sharedSql = Context.get(proc1Ctx, SqlClient.SqlClient);
        const fs = Context.get(proc1Ctx, FileSystem.FileSystem);

        const restartProcess = () =>
          layerLinkingEnvironment(
            laptop,
            Layer.succeed(ServerSecretStore.ServerSecretStore, realSecrets),
            Layer.succeed(SqlClient.SqlClient, sharedSql),
          ).pipe(Layer.build);

        const peerSecretFiles = () =>
          fs
            .readDirectory(realSecrets.directory!)
            .pipe(
              Effect.map((files) =>
                files.filter((name) => name.startsWith("peer-link-")).toSorted(),
              ),
            );

        const pendingDeletionNames = () =>
          sharedSql<{ readonly secret_name: string }>`
            SELECT secret_name FROM peer_link_pending_secret_deletions ORDER BY secret_name
          `.pipe(Effect.map((rows) => rows.map((row) => row.secret_name)));

        const currentLinkRow = () =>
          sharedSql<{ readonly secret_name: string; readonly access: string }>`
            SELECT secret_name, access
            FROM peer_environment_links
            WHERE environment_id = ${box.environmentId}
          `.pipe(Effect.map((rows) => rows[0]));

        // Establish initial working link S1 (`auto`).
        yield* links1.link({
          url: b.url,
          pairingCode: (yield* b.auth.issuePairingCredential()).credential,
          access: "auto",
        });
        const initialRow = yield* currentLinkRow();
        expect(initialRow).toBeDefined();
        const secret1 = initialRow!.secret_name;
        expect(yield* peerSecretFiles()).toEqual([`${secret1}.bin`]);
        expect(yield* pendingDeletionNames()).toEqual([]);

        // (d) Pre-write queue INSERT failure MUST fail `link` BEFORE calling `secrets.set`.
        yield* sharedSql`
          CREATE TRIGGER fail_pending_queue_insert
          BEFORE INSERT ON peer_link_pending_secret_deletions
          BEGIN
            SELECT RAISE(ABORT, 'simulated pre-write queue insert failure');
          END
        `;
        const setCallsBeforeQueueFail = behavior.setCalls;
        const queueFailErr = yield* links1
          .link({
            url: b.url,
            pairingCode: (yield* b.auth.issuePairingCredential()).credential,
            access: "read-only",
          })
          .pipe(Effect.flip);
        yield* sharedSql`DROP TRIGGER fail_pending_queue_insert`;
        expect(queueFailErr.reason).toBe("storage");
        expect(behavior.setCalls).toBe(setCallsBeforeQueueFail);
        expect(yield* peerSecretFiles()).toEqual([`${secret1}.bin`]);
        expect(yield* currentLinkRow()).toEqual({ secret_name: secret1, access: "auto" });

        // (a) Crash immediately after `secrets.set(newSecretName)` before DB upsert:
        //     fresh PeerLinks restart sweep deletes orphaned new secret while preserving S1.
        behavior.crashAfterSet = true;
        behavior.blockRemove = false;
        const crashAErr = yield* links1
          .link({
            url: b.url,
            pairingCode: (yield* b.auth.issuePairingCredential()).credential,
            access: "full-access",
          })
          .pipe(Effect.flip);
        behavior.crashAfterSet = false;
        behavior.blockRemove = false;
        expect(crashAErr.reason).toBe("storage");
        const orphanA = behavior.lastWrittenSecret!;
        expect(orphanA).not.toBe(secret1);
        expect(yield* currentLinkRow()).toEqual({ secret_name: secret1, access: "auto" });
        expect(yield* peerSecretFiles()).toEqual([`${secret1}.bin`, `${orphanA}.bin`].toSorted());
        expect(yield* pendingDeletionNames()).toEqual([orphanA]);

        const restartedA = yield* restartProcess();
        const peerA = Context.get(restartedA, PeerMcpClient.PeerMcpClient);
        expect(yield* peerSecretFiles()).toEqual([`${secret1}.bin`]);
        expect(yield* pendingDeletionNames()).toEqual([]);
        expect(yield* currentLinkRow()).toEqual({ secret_name: secret1, access: "auto" });
        expect(
          yield* peerA.call({
            environmentId: box.environmentId,
            tool: "probe",
            arguments: {},
            limits: { runtimeMode: "full-access", interactionMode: "default" },
            success: Probe,
          }),
        ).toEqual({ caller: "Nabla · Laptop", modes: "auto/default" });

        // (b) Crash immediately after DB upsert commit (S1 -> S2) before removing S2 from the
        //     pending queue and before deleting S1 from disk:
        //     fresh PeerLinks restart sweep deletes orphaned S1 while keeping active S2 intact.
        yield* links1.link(
          {
            url: b.url,
            pairingCode: (yield* b.auth.issuePairingCredential()).credential,
            access: "full-access",
          },
          {
            beforeFinalize: () =>
              Effect.gen(function* () {
                // Simulate abrupt death right after Step 2 committed: prevent post-commit queue
                // deletion and secret removal so BOTH S1 and S2 remain queued on disk/DB.
                behavior.blockRemove = true;
                yield* sharedSql`
                  CREATE TRIGGER block_pending_queue_delete
                  BEFORE DELETE ON peer_link_pending_secret_deletions
                  BEGIN
                    SELECT RAISE(ABORT, 'simulated crash before post-commit cleanup');
                  END
                `;
              }).pipe(
                Effect.mapError(
                  (cause) =>
                    new PeerLinkError({
                      reason: "storage",
                      message: "trigger install failed",
                      cause,
                    }),
                ),
              ),
          },
        );
        yield* sharedSql`DROP TRIGGER block_pending_queue_delete`;
        behavior.blockRemove = false;

        const secret2 = (yield* currentLinkRow())!.secret_name;
        expect(secret2).not.toBe(secret1);
        expect(yield* currentLinkRow()).toEqual({ secret_name: secret2, access: "full-access" });
        expect(yield* peerSecretFiles()).toEqual([`${secret1}.bin`, `${secret2}.bin`].toSorted());
        expect(yield* pendingDeletionNames()).toEqual([secret1, secret2].toSorted());

        const restartedB = yield* restartProcess();
        const peerB = Context.get(restartedB, PeerMcpClient.PeerMcpClient);
        expect(yield* peerSecretFiles()).toEqual([`${secret2}.bin`]);
        expect(yield* pendingDeletionNames()).toEqual([]);
        expect(yield* currentLinkRow()).toEqual({ secret_name: secret2, access: "full-access" });
        expect(
          yield* peerB.call({
            environmentId: box.environmentId,
            tool: "probe",
            arguments: {},
            limits: { runtimeMode: "full-access", interactionMode: "default" },
            success: Probe,
          }),
        ).toEqual({ caller: "Nabla · Laptop", modes: "full-access/default" });

        // (c) Crash immediately after `beforeFinalize` failure restore (back to S2) before
        //     deleting newly written S3 from disk:
        //     fresh PeerLinks restart sweep deletes orphaned S3 while keeping restored S2 intact.
        behavior.blockRemove = true;
        const crashCErr = yield* links1
          .link(
            {
              url: b.url,
              pairingCode: (yield* b.auth.issuePairingCredential()).credential,
              access: "read-only",
            },
            {
              beforeFinalize: () =>
                Effect.fail(
                  new PeerLinkError({
                    reason: "storage",
                    message: "Simulated settings write failure before crash.",
                  }),
                ),
            },
          )
          .pipe(Effect.flip);
        behavior.blockRemove = false;
        expect(crashCErr.reason).toBe("storage");

        const orphanC = behavior.lastWrittenSecret!;
        expect(orphanC).not.toBe(secret2);
        expect(yield* currentLinkRow()).toEqual({ secret_name: secret2, access: "full-access" });
        expect(yield* peerSecretFiles()).toEqual([`${secret2}.bin`, `${orphanC}.bin`].toSorted());
        expect(yield* pendingDeletionNames()).toEqual([orphanC]);

        const restartedC = yield* restartProcess();
        const peerC = Context.get(restartedC, PeerMcpClient.PeerMcpClient);
        expect(yield* peerSecretFiles()).toEqual([`${secret2}.bin`]);
        expect(yield* pendingDeletionNames()).toEqual([]);
        expect(yield* currentLinkRow()).toEqual({ secret_name: secret2, access: "full-access" });
        expect(
          yield* peerC.call({
            environmentId: box.environmentId,
            tool: "probe",
            arguments: {},
            limits: { runtimeMode: "full-access", interactionMode: "default" },
            success: Probe,
          }),
        ).toEqual({ caller: "Nabla · Laptop", modes: "full-access/default" });
      }),
    ).pipe(Effect.provide(NodeHttpServer.layerTest)),
);
