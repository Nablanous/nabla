import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import {
  NablaInstanceId,
  ProviderDriverKind,
  ProviderInstanceId,
  type ServerProvider,
} from "@nabla-engine/contracts";
import * as NodeHttpServer from "@effect/platform-node/NodeHttpServer";
import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Redacted from "effect/Redacted";
import { HttpClient, HttpClientRequest, HttpRouter } from "effect/http";
import { describe } from "vite-plus/test";

import * as ProviderRegistry from "../provider/ProviderRegistry.ts";
import * as ServerSettings from "../serverSettings.ts";
import * as AntigravityCliSignIn from "./antigravityCliSignIn.ts";
import * as EmbedTicket from "./EmbedTicket.ts";
import { type ClosedFor, NablaAccountRoom } from "./NablaAccountRoom.ts";
import * as NablaAgentRegistry from "./NablaAgentRegistry.ts";
import * as NablaEngineApi from "./NablaEngineApi.ts";
import * as NablaEngineRegistry from "./NablaEngineRegistry.ts";

const claudeAgent = ProviderInstanceId.make("claudeAgent");
const codex = ProviderInstanceId.make("codex");
const claudeWork = ProviderInstanceId.make("hub-claude_work");
const kimi = ProviderInstanceId.make("kimi_acp");
const deepseek = ProviderInstanceId.make("hub-deepseek");

const snapshot = (overrides: Partial<ServerProvider>): ServerProvider => ({
  instanceId: claudeAgent,
  driver: ProviderDriverKind.make("claudeAgent"),
  enabled: true,
  installed: true,
  version: "2.1.314",
  status: "ready",
  // The e-mail is the person's; the listing never carries it to Nabla.
  auth: { status: "authenticated", label: "Claude Max", email: "person@example.com" },
  checkedAt: "2026-11-19T00:00:00.000Z",
  models: [],
  slashCommands: [],
  skills: [],
  ...overrides,
});

const harness = (overrides: Partial<ServerProvider>) =>
  snapshot({
    instanceId: deepseek,
    driver: ProviderDriverKind.make("acpRegistry"),
    version: "0.3.0",
    auth: { status: "unknown" },
    ...overrides,
  });

const PROVIDERS = Layer.mock(ProviderRegistry.ProviderRegistry)({
  getProviders: Effect.succeed([
    snapshot({}),
    snapshot({
      instanceId: codex,
      driver: ProviderDriverKind.make("codex"),
      auth: { status: "unauthenticated", ended: true },
      status: "warning",
      message: "Sign in to Codex.",
      setup: { canAuthenticate: true, canInstall: true },
    }),
    harness({}),
    // A driver's own status for an instance that is off, as it words it outside Nabla.
    snapshot({
      instanceId: ProviderInstanceId.make("opencode"),
      driver: ProviderDriverKind.make("opencode"),
      enabled: false,
      status: "disabled",
      message: "OpenCode is disabled in Nabla settings.",
    }),
  ]),
});

const layerWith = (running: Option.Option<ReadonlySet<ProviderInstanceId>>, registry = PROVIDERS) =>
  Layer.mergeAll(
    ServerSettings.layerTest({
      keepAwakeWhileAgentsWork: false,
      providerInstances: {
        [codex]: { driver: ProviderDriverKind.make("codex"), config: { setupMode: "managed" } },
        [claudeWork]: {
          driver: ProviderDriverKind.make("claudeAgent"),
          displayName: "Claude Code (work)",
          enabled: true,
          config: { homePath: "C:/Users/me/.claude-work" },
        },
        [kimi]: { driver: ProviderDriverKind.make("acpRegistry"), enabled: false },
        [deepseek]: {
          driver: ProviderDriverKind.make("acpRegistry"),
          displayName: "DeepSeek",
          enabled: true,
          config: { source: "local", harness: "dsh", commandPath: "C:/nabla/python.exe" },
        },
        // Nabla's agents are never part of this listing.
        [NablaInstanceId.make("nabla-del")]: {
          driver: ProviderDriverKind.make("claudeAgent"),
          enabled: true,
        },
      },
    }),
    registry,
    Layer.succeed(
      NablaEngineRegistry.NablaEngineRegistry,
      NablaEngineRegistry.NablaEngineRegistry.of({
        state: Effect.succeed({
          appliedRevision: "e7",
          listed: new Set([claudeAgent, codex, claudeWork]),
          pending: new Map([[claudeAgent, false]]),
        }),
        sync: Effect.void,
      }),
    ),
    Layer.succeed(
      NablaEngineRegistry.NablaRunningInstances,
      NablaEngineRegistry.NablaRunningInstances.of({
        read: Effect.succeed(running),
      }),
    ),
  ).pipe(Layer.provideMerge(NodeServices.layer));
const layer = layerWith(Option.some(new Set([claudeAgent])));

// A fixture, not a real secret.
const EMBED_SECRET = "synthetic-embed-secret";

/** The engine routes on a loopback test server, behind the embed secret check of 6a. */
const serveEngines = Effect.fn(function* (
  verify: EmbedTicket.EmbedTicket["Service"]["verifySecret"],
  readAgents: Effect.Effect<void> = Effect.die("not called"),
  services: typeof layer = layer,
) {
  const embedTicket = EmbedTicket.EmbedTicket.of({
    verifySecret: verify,
    issue: () => Effect.die("not called"),
  });
  const built = yield* Layer.build(
    HttpRouter.serve(
      NablaEngineApi.layerRoutes.pipe(
        HttpRouter.provideRequest(Layer.succeed(EmbedTicket.EmbedTicket, embedTicket)),
      ),
      { disableListenLog: true, disableLogger: true },
    ).pipe(
      Layer.provideMerge(NodeHttpServer.layerTest),
      Layer.provide(services),
      Layer.provide(Layer.succeed(NablaAgentRegistry.NablaAgentRegistry, { sync: readAgents })),
    ),
  );
  return Context.get(built, HttpClient.HttpClient);
});

describe("NablaEngineApi.listEngines", () => {
  it.effect("lists every driver and every instance but Nabla's agents, with their state", () =>
    Effect.gen(function* () {
      const listing = yield* NablaEngineApi.listEngines();

      expect(listing.keepAwake).toBe(false);
      expect(listing.runningKnown).toBe(true);
      expect(listing.appliedRevision).toBe("e7");
      const drivers = listing.drivers.map((driver) => driver.driver);
      expect(drivers).toEqual(
        expect.arrayContaining(["codex", "claudeAgent", "opencode", "antigravity", "acpRegistry"]),
      );
      expect(listing.drivers.find((driver) => driver.driver === "acpRegistry")).toMatchObject({
        defaultInstanceId: null,
        secondAccounts: false,
        // The one driver that runs a coding agent Nabla starts.
        harnesses: true,
      });
      expect(listing.drivers.filter((driver) => driver.harnesses === true)).toHaveLength(1);
      expect(listing.drivers.find((driver) => driver.driver === "codex")).toMatchObject({
        defaultInstanceId: "codex",
        secondAccounts: true,
      });

      const ids = listing.instances.map((instance) => instance.instanceId);
      expect(ids).not.toContain("nabla-del");
      // Every driver's default shows, configured or not; the agent registry has none.
      expect(ids).toEqual(
        expect.arrayContaining(["claudeAgent", "codex", "antigravity", "localModel"]),
      );
      expect(ids).not.toContain("acpRegistry");

      const byId = new Map(listing.instances.map((instance) => [instance.instanceId, instance]));
      expect(byId.get(claudeAgent)).toEqual({
        instanceId: claudeAgent,
        driver: "claudeAgent",
        kind: "default",
        displayName: null,
        enabled: true,
        installed: true,
        version: "2.1.314",
        status: "ready",
        checkedAt: "2026-11-19T00:00:00.000Z",
        message: null,
        auth: "authenticated",
        authLabel: "Claude Max",
        signInInChat: false,
        running: true,
        listed: true,
        pendingEnabled: false,
      });
      expect(byId.get(codex)).toMatchObject({
        kind: "default",
        auth: "unauthenticated",
        authEnded: true,
        status: "warning",
        message: "Sign in to Codex.",
        signInInChat: true,
        running: false,
        pendingEnabled: null,
      });
      expect(byId.get(claudeWork)).toMatchObject({
        kind: "second",
        displayName: "Claude Code (work)",
        enabled: true,
        status: "unknown",
        checkedAt: null,
        auth: "unknown",
      });
      expect(byId.get(kimi)).toMatchObject({ kind: "added", enabled: false, listed: false });
      // Its key and its install are Agent Hub's, so Chat offers no sign-in for it.
      expect(byId.get(deepseek)).toMatchObject({
        kind: "harness",
        displayName: "DeepSeek",
        installed: true,
        signInInChat: false,
      });
      // Off by default and never configured.
      expect(byId.get(ProviderInstanceId.make("antigravity"))).toMatchObject({
        kind: "default",
        enabled: false,
      });
      expect(JSON.stringify(listing)).not.toContain("person@example.com");
      expect(JSON.stringify(listing)).not.toContain(".claude-work");
    }).pipe(Effect.provide(layer)),
  );

  it.effect("knows nothing of a harness while its first session is still tried", () =>
    Effect.gen(function* () {
      const listing = yield* NablaEngineApi.listEngines();
      expect(listing.instances.find(({ instanceId }) => instanceId === deepseek)).toMatchObject({
        installed: true,
        status: "unknown",
      });
    }).pipe(
      Effect.provide(
        layerWith(
          Option.none(),
          Layer.mock(ProviderRegistry.ProviderRegistry)({
            getProviders: Effect.succeed([
              harness({
                message: "Checking ACP authentication, models, and commands in the background...",
              }),
            ]),
          }),
        ),
      ),
    ),
  );

  it.effect("offers no second sign-in where Antigravity runs on the agy CLI's own", () =>
    Effect.gen(function* () {
      const id = ProviderInstanceId.make("antigravity");
      const signsIn = Effect.map(
        NablaEngineApi.listEngines(),
        ({ instances }) => instances.find(({ instanceId }) => instanceId === id)?.signInInChat,
      );
      expect(yield* signsIn).toBe(true);

      const agyCli = yield* AntigravityCliSignIn.AntigravityCliSignIn;
      yield* agyCli.join(id, () => Effect.void);
      expect(yield* signsIn).toBe(false);
    }).pipe(Effect.provide(Layer.merge(layer, AntigravityCliSignIn.layer))),
  );

  it.effect("names Agent Hub, not the engine's settings, where an instance is off", () =>
    Effect.gen(function* () {
      const listing = yield* NablaEngineApi.listEngines();
      expect(
        listing.instances.find((instance) => instance.instanceId === "opencode")?.message,
      ).toBe("OpenCode is turned off in Agent Hub.");
      // As the drivers word it today; any other message passes as it is.
      expect(
        [
          "Antigravity is disabled in Nabla settings.",
          "Local Models is disabled in Nabla settings.",
          "OpenCode is disabled in Nabla settings. A server URL is configured.",
          "Codex is disabled in Nabla settings.",
          "Sign in to Codex.",
          null,
        ].map(NablaEngineApi.statusMessageInNabla),
      ).toEqual([
        "Antigravity is turned off in Agent Hub.",
        "Local Models is turned off in Agent Hub.",
        "OpenCode is turned off in Agent Hub. A server URL is configured.",
        "Codex is turned off in Agent Hub.",
        "Sign in to Codex.",
        null,
      ]);
      expect(JSON.stringify(listing)).not.toContain("Nabla");
    }).pipe(Effect.provide(layer)),
  );

  it.effect("says when it cannot tell which instances run a turn", () =>
    Effect.gen(function* () {
      const listing = yield* NablaEngineApi.listEngines();
      expect(listing.runningKnown).toBe(false);
      // Unknown is not "nothing runs": running reads false and the deferral still shows.
      const claude = listing.instances.find((instance) => instance.instanceId === claudeAgent);
      expect(claude).toMatchObject({ running: false, pendingEnabled: false });
    }).pipe(Effect.provide(layerWith(Option.none()))),
  );

  it.effect("says which accounts take no work, and until when, once no model has room", () => {
    const until = Date.parse("2027-01-01T05:00:00.000Z");
    const models = ["claude-opus-5-5", "claude-sonnet-5-5"].map((slug) => ({
      slug,
      name: slug,
      isCustom: false,
      capabilities: null,
    }));
    const closedFor: ClosedFor = ({ instanceId }, model) => {
      if (instanceId === codex) return { why: "refused", until: null };
      if (instanceId === claudeWork) return { why: "refused", until: null, because: "plan" };
      if (model === "claude-opus-5-5") return { why: "limit", until: until + 1 };
      return instanceId === claudeAgent ? { why: "limit", until } : undefined;
    };
    return Effect.gen(function* () {
      const listing = yield* NablaEngineApi.listEngines();
      const byId = new Map(listing.instances.map(({ instanceId, closed }) => [instanceId, closed]));
      // The model that has room first decides.
      expect(byId.get(claudeAgent)).toEqual({ why: "limit", until: "2027-01-01T05:00:00.000Z" });
      expect(Object.hasOwn(byId.get(claudeAgent) ?? {}, "because")).toBe(false);
      expect(byId.get(codex)).toEqual({ why: "refused", until: null });
      expect(Object.hasOwn(byId.get(codex) ?? {}, "because")).toBe(false);
      expect(byId.get(claudeWork)).toEqual({ why: "refused", until: null, because: "plan" });
      expect(byId.get(deepseek)).toBeUndefined();
    }).pipe(
      Effect.provideService(NablaAccountRoom, {
        turnEnded: () => Effect.void,
        closedFor: Effect.succeed(closedFor),
      }),
      Effect.provide(
        layerWith(
          Option.none(),
          Layer.mock(ProviderRegistry.ProviderRegistry)({
            getProviders: Effect.succeed([
              snapshot({ models }),
              snapshot({ instanceId: claudeWork, models }),
              snapshot({ instanceId: codex, driver: ProviderDriverKind.make("codex") }),
              harness({}),
            ]),
          }),
        ),
      ),
    );
  });

  it.effect(
    "includes only checkedAt and usage windows, omitting unavailable or disabled limits",
    () =>
      Effect.gen(function* () {
        const listing = yield* NablaEngineApi.listEngines();
        const byId = new Map(listing.instances.map((instance) => [instance.instanceId, instance]));
        expect(byId.get(claudeAgent)?.usageLimits).toEqual({
          checkedAt: "2026-12-31T04:50:00.000Z",
          windows: [
            {
              id: "five_hour",
              label: "Session",
              usedPercent: 18,
              resetsAt: "2026-12-31T09:00:00.000Z",
            },
            {
              id: "seven_day",
              label: "Weekly",
              usedPercent: 70,
            },
          ],
        });
        expect(byId.get(claudeWork)?.usageLimits).toBeUndefined();
        expect(byId.get(codex)?.usageLimits).toBeUndefined();
        expect(byId.get(kimi)?.usageLimits).toBeUndefined();

        const serialized = JSON.stringify(listing);
        expect(serialized).not.toContain("person@example.com");
        expect(serialized).not.toContain("org_secret_42");
        expect(serialized).not.toContain("prof_secret_99");
        expect(serialized).not.toContain("cred-fingerprint-secret");
        expect(serialized).not.toContain("resetCredits");
        expect(serialized).not.toContain("externalUsage");
        expect(serialized).not.toContain("zeroSpendCap");
        expect(serialized).not.toContain("windowDurationMins");
      }).pipe(
        Effect.provide(
          layerWith(
            Option.none(),
            Layer.mock(ProviderRegistry.ProviderRegistry)({
              getProviders: Effect.succeed([
                snapshot({
                  auth: {
                    status: "authenticated",
                    label: "Claude Max",
                    email: "person@example.com",
                    workspaceId: "org_secret_42",
                    profileId: "prof_secret_99",
                  },
                  usageLimits: {
                    checkedAt: "2026-12-31T04:50:00.000Z",
                    credentialFingerprint: "cred-fingerprint-secret",
                    zeroSpendCap: true,
                    externalUsage: { label: "Dashboard", url: "https://example.invalid" },
                    resetCredits: {
                      availableCount: 1,
                      nextCreditId: "credit-1",
                    },
                    windows: [
                      {
                        id: "five_hour",
                        kind: "session",
                        label: "Session",
                        usedPercent: 18,
                        resetsAt: "2026-12-31T09:00:00.000Z",
                        windowDurationMins: 300,
                        modelIds: ["claude-sonnet-5-5"],
                      },
                      {
                        id: "seven_day",
                        kind: "weekly",
                        label: "Weekly",
                        usedPercent: 70,
                        windowDurationMins: 10080,
                      },
                    ],
                  },
                }),
                snapshot({
                  instanceId: claudeWork,
                  usageLimits: {
                    checkedAt: "2026-12-31T04:50:00.000Z",
                    unavailable: { reason: "probeFailed" },
                    windows: [
                      {
                        id: "seven_day",
                        kind: "weekly",
                        label: "Weekly",
                        usedPercent: 70,
                      },
                    ],
                  },
                }),
                snapshot({
                  instanceId: codex,
                  driver: ProviderDriverKind.make("codex"),
                  usageLimits: {
                    checkedAt: "2026-12-31T04:50:00.000Z",
                    windows: [],
                  },
                }),
                snapshot({
                  instanceId: kimi,
                  driver: ProviderDriverKind.make("acpRegistry"),
                  enabled: false,
                  usageLimits: {
                    checkedAt: "2026-12-31T04:50:00.000Z",
                    windows: [
                      {
                        id: "seven_day",
                        kind: "weekly",
                        label: "Weekly",
                        usedPercent: 40,
                      },
                    ],
                  },
                }),
              ]),
            }),
          ),
        ),
      ),
  );
});

describe("GET /api/nabla/engines", () => {
  it.effect("answers only a loopback peer with the embed secret", () =>
    Effect.gen(function* () {
      const presented: Array<string | undefined> = [];
      const client = yield* serveEngines((secret) => {
        const value = secret === undefined ? undefined : Redacted.value(secret);
        presented.push(value);
        if (value === EMBED_SECRET) return Effect.void;
        if (value === "unconfigured") {
          return Effect.fail(
            new EmbedTicket.NablaEmbedUnavailableError({ reason: "secret_file_unset" }),
          );
        }
        return Effect.fail(new EmbedTicket.NablaEmbedSecretRejectedError({ reason: "mismatch" }));
      });
      const get = (headers: Record<string, string>) =>
        client.execute(
          HttpClientRequest.get("/api/nabla/engines").pipe(HttpClientRequest.setHeaders(headers)),
        );

      const relayed = yield* get({
        "x-forwarded-for": "203.0.113.9",
        "x-nabla-embed-secret": EMBED_SECRET,
      });
      expect(relayed.status).toBe(403);
      expect(yield* relayed.json).toMatchObject({ error: { code: "loopback_only" } });
      // A relayed request is refused before the secret is read.
      expect(presented).toEqual([]);

      for (const [headers, status, code] of [
        [{}, 401, "embed_secret_invalid"],
        [{ "x-nabla-embed-secret": "wrong" }, 401, "embed_secret_invalid"],
        [{ "x-nabla-embed-secret": "unconfigured" }, 503, "embed_not_configured"],
      ] as const) {
        const response = yield* get(headers);
        expect(response.status, code).toBe(status);
        expect(yield* response.json).toMatchObject({ error: { code } });
      }

      const answered = yield* get({ "x-nabla-embed-secret": EMBED_SECRET });
      expect(answered.status).toBe(200);
      expect(answered.headers["cache-control"]).toBe("no-store");
      expect(yield* answered.json).toMatchObject({ runningKnown: true, appliedRevision: "e7" });
    }),
  );
});

describe("POST /api/nabla/lists/read", () => {
  it.effect("reads Nabla's lists before it answers, and only for Nabla", () =>
    Effect.gen(function* () {
      let reads = 0;
      const client = yield* serveEngines(
        (secret) =>
          secret !== undefined && Redacted.value(secret) === EMBED_SECRET
            ? Effect.void
            : Effect.fail(new EmbedTicket.NablaEmbedSecretRejectedError({ reason: "mismatch" })),
        Effect.sync(() => void reads++),
      );
      const post = (headers: Record<string, string>) =>
        client.execute(
          HttpClientRequest.post("/api/nabla/lists/read").pipe(
            HttpClientRequest.setHeaders(headers),
          ),
        );

      expect((yield* post({})).status).toBe(401);
      expect(reads).toBe(0);
      const answered = yield* post({ "x-nabla-embed-secret": EMBED_SECRET });
      expect(answered.status).toBe(200);
      expect(yield* answered.json).toEqual({ ok: true });
      expect(reads).toBe(1);
    }),
  );

  it.effect("tries only the harnesses again that did not start", () =>
    Effect.gen(function* () {
      const looked: Array<string> = [];
      const others = [
        // Their own checks look after these.
        snapshot({ status: "error" }),
        snapshot({
          instanceId: kimi,
          driver: ProviderDriverKind.make("acpRegistry"),
          status: "warning",
        }),
        snapshot({ instanceId: claudeWork, status: "error" }),
      ];
      for (const [state, again] of [
        [{ status: "warning" }, [deepseek]],
        [{ status: "error" }, [deepseek]],
        [{ status: "ready" }, []],
        [{ status: "warning", enabled: false }, []],
      ] as const) {
        const providers = [...others, harness(state)];
        const client = yield* serveEngines(
          () => Effect.void,
          Effect.void,
          layerWith(
            Option.none(),
            Layer.mock(ProviderRegistry.ProviderRegistry)({
              getProviders: Effect.succeed(providers),
              refreshInstance: (instanceId) =>
                Effect.sync(() => {
                  looked.push(instanceId);
                  return providers;
                }),
            }),
          ),
        );
        const answered = yield* client.execute(HttpClientRequest.post("/api/nabla/lists/read"));
        expect(answered.status).toBe(200);
        expect(looked.splice(0), JSON.stringify(state)).toEqual(again);
      }
    }),
  );
});
