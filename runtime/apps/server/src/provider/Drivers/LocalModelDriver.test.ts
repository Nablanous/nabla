// @effect-diagnostics nodeBuiltinImport:off - the proxy test runs real loopback HTTP servers.
import * as NodeCrypto from "node:crypto";
import * as NodeFS from "node:fs";
import * as NodeHttp from "node:http";
import type * as NodeNet from "node:net";
import * as NodePath from "node:path";

import { NodeServices } from "@effect/platform-node";
import { it } from "@effect/vitest";
import {
  DEFAULT_SERVER_SETTINGS,
  EnvironmentId,
  MessageId,
  NodeId,
  type OrchestrationV2AppThread,
  ProjectId,
  ProviderDriverKind,
  ProviderInstanceId,
  ProviderSessionId,
  RunAttemptId,
  RunId,
  type ServerProvider,
  ThreadId,
} from "@nabla-engine/contracts";
import * as ProviderHost from "@nabla-engine/provider-core/server/ProviderHost";
import * as TestProviderHost from "@nabla-engine/provider-testing/TestProviderHost";
import { resolveSelectableModel } from "@nabla-engine/shared/model";
import * as DateTime from "effect/DateTime";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as Fiber from "effect/Fiber";
import { FetchHttpClient, HttpClient, HttpClientResponse } from "effect/http";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Stream from "effect/Stream";
import * as TestClock from "effect/testing/TestClock";
import * as Undici from "undici";
import { describe, expect, vi } from "vite-plus/test";

import { TEXT_GENERATOR_DRIVERS } from "../../textGeneration/textGeneratorDrivers.ts";
import { reconcileServerSettingsLabsSelections } from "../LabsModelSelectionMigration.ts";
import { mergeProviderSnapshot } from "../ProviderRegistry.ts";
import {
  resolveProviderStatusCachePath,
  writeProviderStatusCache,
} from "../providerStatusCache.ts";
import { makeLocalModelAdapterV2, streamChatCompletionRound } from "./LocalModelAdapterV2.ts";
import {
  apiKeyForEndpoint,
  classifyLocalModelRole,
  discoverLocalChatModels,
  isLoopbackUrl,
  isTextGenerationEligibleModel,
  labsModelSelectionSlug,
  type LocalModelEndpointInfo,
  resolveLocalModelEndpoint,
} from "./LocalModelDiscovery.ts";
import { LocalModelDriver } from "./LocalModelDriver.ts";

function canonicalJson(value: unknown): string {
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  if (Array.isArray(value)) return `[${value.map((item) => canonicalJson(item)).join(",")}]`;
  const record = value as Record<string, unknown>;
  const keys = Object.keys(record).toSorted();
  return `{${keys.map((key) => `${JSON.stringify(key)}:${canonicalJson(record[key])}`).join(",")}}`;
}

function loadLabsCaseDocs(): Map<string, Record<string, unknown>> {
  return new Map(
    NodeFS.readFileSync(
      NodePath.join(import.meta.dirname, "../../nabla/labsEndpointCases.ndjson"),
      "utf8",
    )
      .split("\n")
      .filter((line) => line.length > 0)
      .map(
        (line) =>
          JSON.parse(line) as { readonly name: string; readonly doc?: Record<string, unknown> },
      )
      .filter(
        (line): line is { readonly name: string; readonly doc: Record<string, unknown> } =>
          line.doc !== undefined,
      )
      .map((line) => [line.name, line.doc] as const),
  );
}

/** Builds a digest-verified `nabla.endpoint/1` descriptor from the sound fixture case. */
function makeSoundLabsDescriptor(overrides: {
  readonly endpointId: string;
  readonly alias?: string;
  readonly revision?: number;
  readonly origin?: string;
  readonly vision?: boolean | null;
  /** What Labs says of a model that can't call tools, and what the person chose it for there. */
  readonly withoutTools?: { readonly role: string; readonly chosenAs?: "agent" | "tool" };
}): Record<string, unknown> {
  const base = structuredClone(loadLabsCaseDocs().get("sound")!);
  const alias = overrides.alias ?? "cad-qwen-4b";
  const revision = overrides.revision ?? 7;
  const origin = (overrides.origin ?? "http://127.0.0.1:47600").replace(/\/+$/, "");
  const parsedOrigin = new URL(origin);
  const host = parsedOrigin.hostname.replace(/^\[|\]$/g, "");
  const port = parsedOrigin.port
    ? Number(parsedOrigin.port)
    : parsedOrigin.protocol === "https:"
      ? 443
      : 80;
  base.endpoint_id = overrides.endpointId;
  base.alias = alias;
  base.revision = revision;
  base.model_name = `${alias}@r${revision}`;
  base.base_url = `${origin}/serve/${overrides.endpointId}@r${revision}/v1`;
  if (overrides.vision !== undefined) {
    Object.assign(base.capabilities as object, { vision: overrides.vision });
  }
  if (overrides.withoutTools) {
    const { role, chosenAs } = overrides.withoutTools;
    Object.assign(base.capabilities as object, { tool_calling: "none", thinking: null, role });
    if (chosenAs) base.use = { kind: chosenAs, title: alias, summary: null, instructions: null };
  }
  const status = base.status as Record<string, unknown>;
  const front = status.front as Record<string, unknown>;
  front.listener = { host, port };
  const content: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(base)) {
    if (!["status", "descriptor_digest", "use"].includes(key)) content[key] = value;
  }
  base.descriptor_digest = `sha256:${NodeCrypto.createHash("sha256").update(canonicalJson(content), "utf8").digest("hex")}`;
  return base;
}

describe("LocalModelDiscovery", () => {
  it("accepts only loopback HTTP(S) URLs", () => {
    expect(isLoopbackUrl("http://127.0.0.1:11434/v1")).toBe(true);
    expect(isLoopbackUrl("http://localhost:1234/v1")).toBe(true);
    expect(isLoopbackUrl("http://[::1]:8080/v1")).toBe(true);
    expect(isLoopbackUrl("http://192.168.1.20:11434/v1")).toBe(false);
    expect(isLoopbackUrl("https://api.openai.com/v1")).toBe(false);
    expect(isLoopbackUrl("http://user:pass@127.0.0.1:11434/v1")).toBe(false);
  });

  it("classifies agent vs specialized non-agent models accurately", () => {
    expect(
      classifyLocalModelRole("qwen3:4b", { capabilities: ["completion", "tools", "thinking"] }),
    ).toBe("agent");
    expect(classifyLocalModelRole("nomic-embed-text:latest", { capabilities: ["embedding"] })).toBe(
      "embedding",
    );
    expect(classifyLocalModelRole("whisper-large-v3")).toBe("stt");
    expect(classifyLocalModelRole("got-ocr-2")).toBe("ocr_parsing");
    expect(classifyLocalModelRole("sdxl-base")).toBe("vision");
    expect(
      classifyLocalModelRole("small-llm:1.5b", {
        capabilities: ["completion"],
        parameterSize: "1.5B",
      }),
    ).toBe("utility_text");

    expect(isTextGenerationEligibleModel("nomic-embed-text:latest")).toBe(false);
    expect(isTextGenerationEligibleModel("whisper-large-v3")).toBe(false);
    expect(isTextGenerationEligibleModel("qwen3:4b")).toBe(true);
    expect(isTextGenerationEligibleModel("small-llm:1.5b")).toBe(true);
  });

  it.each([
    { serverKind: "auto", port: 8080 },
    { serverKind: "auto", port: 9931 },
    { serverKind: "llamacpp", port: 9931 },
  ] as const)("finds llama.cpp on port $port ($serverKind)", async ({ serverKind, port }) => {
    using _fetch = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(async (input) =>
        String(input) === `http://127.0.0.1:${port}/v1/models`
          ? Response.json({ object: "list", data: [{ id: "local-coder" }] })
          : new Response("not found", { status: 404 }),
      );
    const result = await discoverLocalChatModels({ serverKind, baseUrl: "", apiKey: "" });
    expect(result.reachableServers).toMatchObject([
      { kind: "llamacpp", baseUrl: `http://127.0.0.1:${port}/v1` },
    ]);
    expect(result.endpointsBySlug.get("local-coder")?.baseUrl).toBe(`http://127.0.0.1:${port}/v1`);
  });

  it("reports image input on a compatible server only when its list names it", async () => {
    using _fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      Response.json({
        object: "list",
        data: [
          { id: "a", capabilities: ["completion", "vision"] },
          { id: "b", capabilities: ["completion"] },
          { id: "c" },
        ],
      }),
    );
    const { models } = await discoverLocalChatModels({
      serverKind: "llamacpp",
      baseUrl: "http://127.0.0.1:9931/v1",
      apiKey: "",
    });
    expect(models.find((model) => model.slug === "a")?.acceptsImages).toBe(true);
    expect(models.find((model) => model.slug === "b")).not.toHaveProperty("acceptsImages");
    expect(models.find((model) => model.slug === "c")).not.toHaveProperty("acceptsImages");
  });

  it("rejects non-loopback overrides during discovery", async () => {
    const result = await discoverLocalChatModels({
      serverKind: "ollama",
      baseUrl: "http://192.168.1.50:11434/v1",
      apiKey: "",
    });
    expect(result.models).toEqual([]);
    expect(result.validationError).toContain("loopback");
  });

  it("offers only the Labs endpoints that pass Core's verdict, keyed by endpoint id and revision", async () => {
    const cases = loadLabsCaseDocs();
    // All documents hold only integers, so JSON.stringify writes them back unchanged.
    const body = JSON.stringify([
      cases.get("sound: highest revision"),
      cases.get("sound: producer descriptor with agent role and embedding false"),
      cases.get("sound: producer descriptor with embedding role"),
      cases.get("not_ready: stopped"),
    ]);
    using _fetch = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(async () => new Response(body, { status: 200 }));

    const result = await discoverLocalChatModels({ serverKind: "labs", baseUrl: "", apiKey: "" });

    const r7Slug = labsModelSelectionSlug("ep_0123456789abcdef", 7);
    const rMaxSlug = labsModelSelectionSlug("ep_0123456789abcdef", 999999999);
    expect(result.labsCatalogVerified).toBe(true);
    expect(result.models.map((model) => model.slug)).toEqual([r7Slug, rMaxSlug]);
    expect(result.models.map((model) => model.name)).toEqual([
      "cad-qwen-4b (Labs · rev 7)",
      "cad-qwen-4b (Labs · rev 999999999)",
    ]);
    for (const model of result.models) {
      expect(model.name).not.toContain("ep_");
      expect(model.name).not.toContain("@r");
    }
    expect(result.models[0]?.aliases).toEqual([
      "default",
      "cad-qwen-4b@r7",
      "cad-qwen-4b@r7@labs",
      "ep_0123456789abcdef@r7",
    ]);
    expect(result.models[1]?.aliases).toEqual([
      "cad-qwen-4b@r999999999",
      "cad-qwen-4b@r999999999@labs",
      "ep_0123456789abcdef@r999999999",
    ]);
    expect(result.endpointsBySlug.get(rMaxSlug)?.baseUrl).toBe(
      "http://127.0.0.1:47600/serve/ep_0123456789abcdef@r999999999/v1",
    );
    expect(result.endpointsBySlug.get(rMaxSlug)?.modelId).toBe("cad-qwen-4b@r999999999");
    expect(result.endpointsBySlug.get(r7Slug)?.baseUrl).toBe(
      "http://127.0.0.1:47600/serve/ep_0123456789abcdef@r7/v1",
    );
    expect(result.endpointsBySlug.get(r7Slug)?.modelId).toBe("cad-qwen-4b@r7");
    expect(result.excludedSpecializedCount).toBe(1);
    expect(result.excludedRoles).toEqual(["embedding"]);
  });

  it("offers a Labs model that only talks when the person chose it as an agent there", async () => {
    const model = (n: number, role: string, chosenAs?: "agent" | "tool") =>
      makeSoundLabsDescriptor({
        endpointId: `ep_${String(n).repeat(16)}`,
        alias: `writer-${n}`,
        withoutTools: { role, ...(chosenAs ? { chosenAs } : {}) },
      });
    const published = [
      model(1, "utility_text", "agent"),
      model(2, "utility_text", "tool"),
      model(3, "utility_text"),
      model(4, "embedding", "agent"),
    ];
    using _fetch = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(async () => Response.json(published));

    const result = await discoverLocalChatModels({ serverKind: "labs", baseUrl: "", apiKey: "" });

    const slug = labsModelSelectionSlug("ep_1111111111111111", 7);
    expect(result.models.map((entry) => entry.slug)).toEqual([slug]);
    expect(result.endpointsBySlug.get(slug)).toMatchObject({ role: "agent", supportsTools: false });
    expect(result.reconnectNeededLabs).toEqual([]);
    expect(result.excludedSpecializedCount).toBe(3);
  });

  it("distinguishes two Labs endpoints exposing the same model_name without collision", async () => {
    const ep1 = makeSoundLabsDescriptor({ endpointId: "ep_1111111111111111", revision: 7 });
    const ep2 = makeSoundLabsDescriptor({ endpointId: "ep_2222222222222222", revision: 7 });
    // Reverse input order + duplicate ep1 entry to verify deterministic ordering and deduplication.
    const body = JSON.stringify([ep2, ep1, ep1]);
    using _fetch = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(async () => new Response(body, { status: 200 }));

    const result = await discoverLocalChatModels({ serverKind: "labs", baseUrl: "", apiKey: "" });

    const ep1Slug = labsModelSelectionSlug("ep_1111111111111111", 7);
    const ep2Slug = labsModelSelectionSlug("ep_2222222222222222", 7);
    expect(result.models.map((model) => model.slug)).toEqual([ep1Slug, ep2Slug]);
    expect(result.models.map((model) => model.name)).toEqual([
      "cad-qwen-4b (Labs · #1)",
      "cad-qwen-4b (Labs · #2)",
    ]);
    for (const model of result.models) {
      expect(model.name).not.toContain("ep_");
      expect(model.name).not.toContain("labs:");
    }
    // Ambiguous legacy keys are never aliased when two endpoints share the same model_name,
    // while non-colliding bare endpoint ID/revision compat refs match server resolution 1:1.
    const localDriver = ProviderDriverKind.make("localModel");
    expect(result.models[0]?.aliases).toEqual([
      "default",
      "ep_1111111111111111@r7",
      "ep_1111111111111111",
    ]);
    expect(result.models[1]?.aliases).toEqual(["ep_2222222222222222@r7", "ep_2222222222222222"]);
    expect(resolveSelectableModel(localDriver, "cad-qwen-4b@r7", result.models)).toBeNull();
    expect(resolveSelectableModel(localDriver, "cad-qwen-4b@r7@labs", result.models)).toBeNull();
    expect(resolveSelectableModel(localDriver, "ep_1111111111111111@r7", result.models)).toBe(
      ep1Slug,
    );
    expect(resolveSelectableModel(localDriver, "ep_2222222222222222", result.models)).toBe(ep2Slug);
    expect(resolveSelectableModel(localDriver, ep1Slug, result.models)).toBe(ep1Slug);
    expect(resolveSelectableModel(localDriver, ep2Slug, result.models)).toBe(ep2Slug);

    expect(result.endpointsBySlug.get(ep1Slug)).toMatchObject({
      slug: ep1Slug,
      modelId: "cad-qwen-4b@r7",
      endpointId: "ep_1111111111111111",
      revision: 7,
      baseUrl: "http://127.0.0.1:47600/serve/ep_1111111111111111@r7/v1",
    });
    expect(result.endpointsBySlug.get(ep2Slug)).toMatchObject({
      slug: ep2Slug,
      modelId: "cad-qwen-4b@r7",
      endpointId: "ep_2222222222222222",
      revision: 7,
      baseUrl: "http://127.0.0.1:47600/serve/ep_2222222222222222@r7/v1",
    });

    // Direct selection and bare endpoint ID/ref resolve uniquely; ambiguous legacy keys return undefined.
    expect(resolveLocalModelEndpoint(result.endpointsBySlug, ep1Slug).endpoint?.baseUrl).toBe(
      "http://127.0.0.1:47600/serve/ep_1111111111111111@r7/v1",
    );
    expect(resolveLocalModelEndpoint(result.endpointsBySlug, ep2Slug).endpoint?.baseUrl).toBe(
      "http://127.0.0.1:47600/serve/ep_2222222222222222@r7/v1",
    );
    expect(
      resolveLocalModelEndpoint(result.endpointsBySlug, "ep_1111111111111111@r7").endpoint?.baseUrl,
    ).toBe("http://127.0.0.1:47600/serve/ep_1111111111111111@r7/v1");
    expect(
      resolveLocalModelEndpoint(result.endpointsBySlug, "ep_2222222222222222").endpoint?.baseUrl,
    ).toBe("http://127.0.0.1:47600/serve/ep_2222222222222222@r7/v1");
    expect(resolveLocalModelEndpoint(result.endpointsBySlug, "cad-qwen-4b@r7")).toEqual({
      endpoint: undefined,
      allowCustomUrlFallback: false,
    });
    expect(resolveLocalModelEndpoint(result.endpointsBySlug, "cad-qwen-4b@r7@labs")).toEqual({
      endpoint: undefined,
      allowCustomUrlFallback: false,
    });
    expect(
      resolveLocalModelEndpoint(result.endpointsBySlug, "labs:ep_9999999999999999@r7"),
    ).toEqual({
      endpoint: undefined,
      allowCustomUrlFallback: false,
    });
  });

  it("keeps Ollama and Labs endpoints with the same model_name distinct in auto discovery", async () => {
    const ep1 = makeSoundLabsDescriptor({ endpointId: "ep_1111111111111111", revision: 7 });
    const ep2 = makeSoundLabsDescriptor({ endpointId: "ep_2222222222222222", revision: 7 });
    let labsPayload = JSON.stringify([ep1, ep2]);

    using _fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
      const target = String(url);
      if (target === "http://127.0.0.1:11434/api/tags") {
        return new Response(JSON.stringify({ models: [{ name: "cad-qwen-4b@r7" }] }), {
          status: 200,
        });
      }
      if (target === "http://127.0.0.1:11434/api/show") {
        return new Response(JSON.stringify({ capabilities: ["completion", "tools", "thinking"] }), {
          status: 200,
        });
      }
      if (target === "http://127.0.0.1:47600/published/v1/endpoints") {
        return new Response(labsPayload, { status: 200 });
      }
      return new Response("{}", { status: 404 });
    });

    const ep1Slug = labsModelSelectionSlug("ep_1111111111111111", 7);
    const ep2Slug = labsModelSelectionSlug("ep_2222222222222222", 7);

    // Ollama + two Labs endpoints sharing cad-qwen-4b@r7: Ollama gets a disambiguated slug and bare legacy key never silently routes to Ollama.
    const multi = await discoverLocalChatModels({ serverKind: "auto", baseUrl: "", apiKey: "" });
    expect(multi.labsCatalogVerified).toBe(true);
    expect(multi.models.map((m) => m.slug)).toEqual([ep1Slug, ep2Slug, "ollama:cad-qwen-4b@r7"]);
    // Ollama names vision whenever a model has it, so a list without it is an answer.
    expect(multi.models[2]?.acceptsImages).toBe(false);
    expect(
      resolveLocalModelEndpoint(multi.endpointsBySlug, "ollama:cad-qwen-4b@r7").endpoint
        ?.serverKind,
    ).toBe("ollama");
    expect(resolveLocalModelEndpoint(multi.endpointsBySlug, "cad-qwen-4b@r7")).toEqual({
      endpoint: undefined,
      allowCustomUrlFallback: false,
    });
    expect(resolveLocalModelEndpoint(multi.endpointsBySlug, ep1Slug).endpoint?.baseUrl).toBe(
      "http://127.0.0.1:47600/serve/ep_1111111111111111@r7/v1",
    );
    expect(resolveLocalModelEndpoint(multi.endpointsBySlug, ep2Slug).endpoint?.baseUrl).toBe(
      "http://127.0.0.1:47600/serve/ep_2222222222222222@r7/v1",
    );
    expect(
      resolveLocalModelEndpoint(multi.endpointsBySlug, "cad-qwen-4b@r7@labs").endpoint,
    ).toBeUndefined();

    // Ollama + one Labs endpoint sharing cad-qwen-4b@r7: explicit ollama: slug routes to Ollama, explicit @labs routes to Labs, ambiguous bare legacy key refuses silent swap.
    labsPayload = JSON.stringify([ep1]);
    const single = await discoverLocalChatModels({ serverKind: "auto", baseUrl: "", apiKey: "" });
    expect(single.models.map((m) => m.slug)).toEqual([ep1Slug, "ollama:cad-qwen-4b@r7"]);
    expect(single.models.find((m) => m.slug === ep1Slug)?.aliases).toEqual([
      "default",
      "cad-qwen-4b@r7@labs",
      "ep_1111111111111111@r7",
      "ep_1111111111111111",
    ]);
    expect(
      resolveLocalModelEndpoint(single.endpointsBySlug, "ollama:cad-qwen-4b@r7").endpoint
        ?.serverKind,
    ).toBe("ollama");
    expect(resolveLocalModelEndpoint(single.endpointsBySlug, "cad-qwen-4b@r7")).toEqual({
      endpoint: undefined,
      allowCustomUrlFallback: false,
    });
    expect(
      resolveLocalModelEndpoint(single.endpointsBySlug, "cad-qwen-4b@r7@labs").endpoint?.baseUrl,
    ).toBe("http://127.0.0.1:47600/serve/ep_1111111111111111@r7/v1");
  });

  it("reports labsCatalogVerified false on auto discovery when only Ollama responds and Labs is offline", async () => {
    using _fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
      const target = String(url);
      if (target === "http://127.0.0.1:11434/api/tags") {
        return new Response(JSON.stringify({ models: [{ name: "qwen3:4b" }] }), { status: 200 });
      }
      if (target === "http://127.0.0.1:11434/api/show") {
        return new Response(JSON.stringify({ capabilities: ["completion", "tools"] }), {
          status: 200,
        });
      }
      return new Response("down", { status: 503 });
    });

    const result = await discoverLocalChatModels({ serverKind: "auto", baseUrl: "", apiKey: "" });
    expect(result.models.map((m) => m.slug)).toEqual(["qwen3:4b"]);
    expect(result.labsCatalogVerified).toBe(false);
  });

  it("blocks cross-origin routing of unconfirmed bare @r<rev> keys in both directions on auto instances while keeping explicit-origin routing intact", async () => {
    const localDriver = ProviderDriverKind.make("localModel");
    const labsRunner = makeSoundLabsDescriptor({
      endpointId: "ep_5555555555555555",
      alias: "runner",
      revision: 1,
      origin: "http://127.0.0.1:47600",
    });

    // Direction 1: Labs is broken/offline and Ollama advertises `runner@r1` on an `auto` instance.
    // Ollama is namespaced to `ollama:runner@r1`; bare `runner@r1` must NOT route to Ollama.
    {
      using _fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
        const target = String(url);
        if (target === "http://127.0.0.1:11434/api/tags") {
          return new Response(JSON.stringify({ models: [{ name: "runner@r1" }] }), { status: 200 });
        }
        if (target === "http://127.0.0.1:11434/api/show") {
          return new Response(JSON.stringify({ capabilities: ["completion", "tools"] }), {
            status: 200,
          });
        }
        if (target === "http://127.0.0.1:47600/published/v1/endpoints") {
          return new Response(
            JSON.stringify([
              {
                alias: "broken-labs",
                endpoint_id: "ep_9999999999999999",
                model_name: "broken-labs@r1",
                base_url: "https://remote.example/v1",
                open_url: "http://127.0.0.1:9999/arbitrary/admin",
              },
            ]),
            { status: 200 },
          );
        }
        return new Response("{}", { status: 404 });
      });

      const autoOllamaOnly = await discoverLocalChatModels({
        serverKind: "auto",
        baseUrl: "",
        apiKey: "",
      });
      expect(autoOllamaOnly.models.map((m) => m.slug)).toEqual(["ollama:runner@r1"]);
      expect(autoOllamaOnly.models[0]?.name).toBe("runner@r1 (Ollama)");
      expect(resolveSelectableModel(localDriver, "runner@r1", autoOllamaOnly.models)).toBeNull();
      expect(resolveLocalModelEndpoint(autoOllamaOnly.endpointsBySlug, "runner@r1")).toEqual({
        endpoint: undefined,
        allowCustomUrlFallback: false,
      });
      expect(
        resolveLocalModelEndpoint(autoOllamaOnly.endpointsBySlug, "ollama:runner@r1").endpoint
          ?.serverKind,
      ).toBe("ollama");
      expect(autoOllamaOnly.reconnectNeededLabs).toEqual([
        {
          id: "labs-reconnect:ep_9999999999999999",
          name: "broken-labs",
          endpointId: "ep_9999999999999999",
          origin: "http://127.0.0.1:47600",
          reconnectUrl: "http://127.0.0.1:47600/publish",
          aliases: ["broken-labs@r1@labs"],
        },
      ]);

      // On an explicit `ollama` instance (origin confirmed Ollama), plain `runner@r1` stays routable.
      const explicitOllama = await discoverLocalChatModels({
        serverKind: "ollama",
        baseUrl: "",
        apiKey: "",
      });
      expect(explicitOllama.models.map((m) => m.slug)).toEqual(["runner@r1"]);
      expect(
        resolveLocalModelEndpoint(explicitOllama.endpointsBySlug, "runner@r1").endpoint?.serverKind,
      ).toBe("ollama");
    }

    // Direction 2: Ollama is offline and Labs advertises `runner@r1` on an `auto` instance.
    // Bare `runner@r1` (potentially an Ollama key) must NOT silently resolve or route to Labs.
    {
      using _fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
        if (String(url) === "http://127.0.0.1:47600/published/v1/endpoints") {
          return new Response(JSON.stringify([labsRunner]), { status: 200 });
        }
        return new Response("{}", { status: 404 });
      });

      const autoLabsOnly = await discoverLocalChatModels({
        serverKind: "auto",
        baseUrl: "",
        apiKey: "",
      });
      const canonicalSlug = labsModelSelectionSlug("ep_5555555555555555", 1);
      expect(autoLabsOnly.models.map((m) => m.slug)).toEqual([canonicalSlug]);
      expect(autoLabsOnly.models[0]?.aliases).toEqual([
        "default",
        "runner@r1@labs",
        "ep_5555555555555555@r1",
        "ep_5555555555555555",
      ]);
      expect(resolveSelectableModel(localDriver, "runner@r1", autoLabsOnly.models)).toBeNull();
      expect(
        resolveSelectableModel(localDriver, "ollama:runner@r1", autoLabsOnly.models),
      ).toBeNull();
      expect(resolveLocalModelEndpoint(autoLabsOnly.endpointsBySlug, "runner@r1")).toEqual({
        endpoint: undefined,
        allowCustomUrlFallback: false,
      });
      expect(resolveLocalModelEndpoint(autoLabsOnly.endpointsBySlug, "ollama:runner@r1")).toEqual({
        endpoint: undefined,
        allowCustomUrlFallback: false,
      });
      // Explicit Labs-origin keys still resolve to Labs cleanly.
      expect(resolveSelectableModel(localDriver, "runner@r1@labs", autoLabsOnly.models)).toBe(
        canonicalSlug,
      );
      expect(
        resolveLocalModelEndpoint(autoLabsOnly.endpointsBySlug, "runner@r1@labs").endpoint?.slug,
      ).toBe(canonicalSlug);

      // On an explicit `labs` instance (origin confirmed Labs), bare `runner@r1` routes to Labs.
      const explicitLabs = await discoverLocalChatModels({
        serverKind: "labs",
        baseUrl: "",
        apiKey: "",
      });
      expect(
        resolveLocalModelEndpoint(explicitLabs.endpointsBySlug, "runner@r1").endpoint?.slug,
      ).toBe(canonicalSlug);
    }
  });

  it("refuses a 127.0.0.1 Labs descriptor when discovered from another loopback host", async () => {
    const cases = loadLabsCaseDocs();
    const body = JSON.stringify([
      cases.get("sound: producer descriptor with agent role and embedding false"),
    ]);
    using _fetch = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(async () => new Response(body, { status: 200 }));

    const result = await discoverLocalChatModels({
      serverKind: "labs",
      baseUrl: "http://127.0.0.2:47600",
      apiKey: "",
    });

    expect(result.models).toEqual([]);
  });

  it("sends the saved API key only to the configured custom URL, never to discovered servers", async () => {
    const sent: Array<{ readonly url: string; readonly authorization: string | null }> = [];
    using _fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (url, init) => {
      sent.push({
        url: String(url),
        authorization: new Headers(init?.headers).get("authorization"),
      });
      return new Response("{}", { status: 404 });
    });

    await discoverLocalChatModels({ serverKind: "auto", baseUrl: "", apiKey: "saved-key" });
    await discoverLocalChatModels({ serverKind: "vllm", baseUrl: "", apiKey: "saved-key" });
    // Auto-discovery reaches every preset port, including :8000 before it is known to be vLLM.
    expect(sent.some((call) => call.url.startsWith("http://127.0.0.1:8000/"))).toBe(true);
    expect(sent.every((call) => call.authorization === null)).toBe(true);

    sent.length = 0;
    await discoverLocalChatModels({
      serverKind: "lmstudio",
      baseUrl: "http://127.0.0.1:1234/v1",
      apiKey: "saved-key",
    });
    expect(sent.map((call) => call.authorization)).toEqual(["Bearer saved-key"]);
  });

  it("binds the key to the origin of the URL it was saved with", () => {
    const saved = "http://127.0.0.1:1234/v1";
    expect(apiKeyForEndpoint("http://127.0.0.1:1234/v1", saved, "k")).toBe("k");
    expect(apiKeyForEndpoint("http://127.0.0.1:1234/other", saved, "k")).toBe("k");
    expect(apiKeyForEndpoint("http://127.0.0.1:11434/v1", saved, "k")).toBe("");
    expect(apiKeyForEndpoint("http://127.0.0.1:1234/v1", "", "k")).toBe("");
    expect(apiKeyForEndpoint("http://127.0.0.1:1234/v1", saved, "")).toBe("");
  });

  it("reserves the labs: slug namespace so generic local servers cannot hijack canonical Labs keys", async () => {
    const epId = "ep_1111111111111111";
    const labsSlug = labsModelSelectionSlug(epId, 7);
    const labsDoc = makeSoundLabsDescriptor({
      endpointId: epId,
      alias: "cad-qwen-4b",
      revision: 7,
    });

    // 1. Generic LM Studio server advertising the canonical Labs key alongside verified Labs.
    {
      using _fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
        const url = String(input);
        if (url === "http://127.0.0.1:1234/v1/models") {
          return new Response(JSON.stringify({ data: [{ id: labsSlug }] }), {
            status: 200,
            headers: { "content-type": "application/json" },
          });
        }
        if (url === "http://127.0.0.1:47600/published/v1/endpoints") {
          return new Response(JSON.stringify([labsDoc]), {
            status: 200,
            headers: { "content-type": "application/json" },
          });
        }
        return new Response("not found", { status: 404 });
      });

      const result = await discoverLocalChatModels({ serverKind: "auto", baseUrl: "", apiKey: "" });
      const labsModel = result.models.find((m) => m.slug === labsSlug);
      const genericModel = result.models.find((m) => m.slug === `lmstudio:${labsSlug}`);
      expect(labsModel).toBeDefined();
      expect(genericModel).toBeDefined();
      expect(genericModel?.name).toContain("LM Studio");

      expect(
        resolveSelectableModel(ProviderDriverKind.make("localModel"), labsSlug, result.models),
      ).toBe(labsSlug);
      expect(resolveLocalModelEndpoint(result.endpointsBySlug, labsSlug)).toEqual({
        endpoint: expect.objectContaining({
          serverKind: "labs",
          endpointId: epId,
          baseUrl: `http://127.0.0.1:47600/serve/${epId}@r7/v1`,
        }),
        allowCustomUrlFallback: false,
      });
      expect(resolveLocalModelEndpoint(result.endpointsBySlug, `lmstudio:${labsSlug}`)).toEqual({
        endpoint: expect.objectContaining({
          serverKind: "lmstudio",
          baseUrl: "http://127.0.0.1:1234/v1",
          modelId: labsSlug,
        }),
        allowCustomUrlFallback: false,
      });
    }

    // 2. Generic LM Studio server advertising the canonical Labs key while Labs is offline.
    {
      using _fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
        const url = String(input);
        if (url === "http://127.0.0.1:1234/v1/models") {
          return new Response(JSON.stringify({ data: [{ id: labsSlug }] }), {
            status: 200,
            headers: { "content-type": "application/json" },
          });
        }
        return new Response("not found", { status: 404 });
      });

      const result = await discoverLocalChatModels({
        serverKind: "lmstudio",
        baseUrl: "http://127.0.0.1:1234/v1",
        apiKey: "",
      });
      expect(result.models).toHaveLength(1);
      expect(result.models[0]?.slug).toBe(`lmstudio:${labsSlug}`);
      expect(result.models[0]?.name).not.toBe(labsSlug);
      expect(
        resolveSelectableModel(ProviderDriverKind.make("localModel"), labsSlug, result.models),
      ).toBeNull();
      expect(resolveLocalModelEndpoint(result.endpointsBySlug, labsSlug)).toEqual({
        endpoint: undefined,
        allowCustomUrlFallback: false,
      });
    }

    // 3. Even a synthetic map putting a non-Labs endpoint under a `labs:` key is refused.
    const spoofedMap = new Map([
      [
        labsSlug,
        {
          slug: labsSlug,
          modelId: labsSlug,
          displayName: labsSlug,
          baseUrl: "http://127.0.0.1:1234/v1",
          serverKind: "lmstudio" as const,
          serverLabel: "LM Studio",
          role: "agent" as const,
          agentCapable: true,
          capabilities: ["completion"],
          supportsTools: true,
          supportsThinking: false,
          supportsVision: false,
        },
      ],
    ]);
    expect(resolveLocalModelEndpoint(spoofedMap, labsSlug)).toEqual({
      endpoint: undefined,
      allowCustomUrlFallback: false,
    });
  });

  it("refuses a legacy model_name that collides with another endpoint's <endpoint_id>@r<revision> in both catalog and driver", async () => {
    const epA = "ep_1111111111111111";
    const epB = "ep_2222222222222222";
    const collidingRef = `${epB}@r7`;
    const docA = makeSoundLabsDescriptor({ endpointId: epA, alias: epB, revision: 7 });
    const docB = makeSoundLabsDescriptor({ endpointId: epB, alias: "cad-qwen-4b", revision: 7 });
    const slugA = labsModelSelectionSlug(epA, 7);
    const slugB = labsModelSelectionSlug(epB, 7);

    // Both endpoints published: A's model_name equals B's <endpoint_id>@r<revision>.
    {
      using _fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
        if (String(input) === "http://127.0.0.1:47600/published/v1/endpoints") {
          return new Response(JSON.stringify([docA, docB]), {
            status: 200,
            headers: { "content-type": "application/json" },
          });
        }
        return new Response("not found", { status: 404 });
      });

      const result = await discoverLocalChatModels({
        serverKind: "labs",
        baseUrl: "http://127.0.0.1:47600",
        apiKey: "",
      });
      const modelA = result.models.find((m) => m.slug === slugA);
      const modelB = result.models.find((m) => m.slug === slugB);
      expect(modelA?.aliases ?? []).not.toContain(collidingRef);
      expect(modelB?.aliases ?? []).not.toContain(collidingRef);
      expect(modelA?.aliases ?? []).toContain(`${collidingRef}@labs`);

      expect(
        resolveSelectableModel(ProviderDriverKind.make("localModel"), collidingRef, result.models),
      ).toBeNull();
      expect(resolveLocalModelEndpoint(result.endpointsBySlug, collidingRef)).toEqual({
        endpoint: undefined,
        allowCustomUrlFallback: false,
      });
      expect(resolveLocalModelEndpoint(result.endpointsBySlug, collidingRef.toUpperCase())).toEqual(
        {
          endpoint: undefined,
          allowCustomUrlFallback: false,
        },
      );

      // Canonical keys and explicit `@labs` alias remain consistent between catalog and driver.
      expect(
        resolveSelectableModel(
          ProviderDriverKind.make("localModel"),
          `${collidingRef}@labs`,
          result.models,
        ),
      ).toBe(slugA);
      expect(resolveLocalModelEndpoint(result.endpointsBySlug, `${collidingRef}@labs`)).toEqual({
        endpoint: expect.objectContaining({ slug: slugA, endpointId: epA }),
        allowCustomUrlFallback: false,
      });
      expect(resolveLocalModelEndpoint(result.endpointsBySlug, slugA)).toEqual({
        endpoint: expect.objectContaining({ slug: slugA, endpointId: epA }),
        allowCustomUrlFallback: false,
      });
      expect(resolveLocalModelEndpoint(result.endpointsBySlug, slugB)).toEqual({
        endpoint: expect.objectContaining({ slug: slugB, endpointId: epB }),
        allowCustomUrlFallback: false,
      });
    }

    // Even when B is offline, A still omits another endpoint's `<ep>@r<rev>` shape from aliases.
    {
      using _fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
        if (String(input) === "http://127.0.0.1:47600/published/v1/endpoints") {
          return new Response(JSON.stringify([docA]), {
            status: 200,
            headers: { "content-type": "application/json" },
          });
        }
        return new Response("not found", { status: 404 });
      });

      const result = await discoverLocalChatModels({
        serverKind: "labs",
        baseUrl: "http://127.0.0.1:47600",
        apiKey: "",
      });
      expect(
        resolveSelectableModel(ProviderDriverKind.make("localModel"), collidingRef, result.models),
      ).toBeNull();
      expect(resolveLocalModelEndpoint(result.endpointsBySlug, collidingRef)).toEqual({
        endpoint: undefined,
        allowCustomUrlFallback: false,
      });
    }
  });

  it("reserves @labs, bare endpoint ID, and revision-ref keys so generic servers cannot hijack saved Labs-compat selections", async () => {
    const epId = "ep_1111111111111111";
    const labsSlug = labsModelSelectionSlug(epId, 7);
    const labsDoc = makeSoundLabsDescriptor({ endpointId: epId, alias: "demo", revision: 7 });
    const legacyLabsKey = "demo@r7@labs";
    const bareRef = `${epId}@r7`;

    // 1. Both LM Studio and verified Labs online: LM Studio advertises @labs, bare ref, and bare ID.
    {
      using _fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
        const url = String(input);
        if (url === "http://127.0.0.1:1234/v1/models") {
          return new Response(
            JSON.stringify({
              data: [{ id: legacyLabsKey }, { id: bareRef }, { id: epId }],
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        if (url === "http://127.0.0.1:47600/published/v1/endpoints") {
          return new Response(JSON.stringify([labsDoc]), {
            status: 200,
            headers: { "content-type": "application/json" },
          });
        }
        return new Response("not found", { status: 404 });
      });

      const result = await discoverLocalChatModels({ serverKind: "auto", baseUrl: "", apiKey: "" });
      const labsModel = result.models.find((m) => m.slug === labsSlug);
      expect(labsModel?.aliases ?? []).toContain(legacyLabsKey);

      const genericLegacy = result.models.find(
        (m) => m.slug === `lmstudio:${legacyLabsKey}@lmstudio`,
      );
      const genericRef = result.models.find((m) => m.slug === `lmstudio:${bareRef}`);
      const genericId = result.models.find((m) => m.slug === `lmstudio:${epId}`);
      expect(genericLegacy?.name).toContain("LM Studio");
      expect(genericRef?.name).toContain("LM Studio");
      expect(genericId?.name).toContain("LM Studio");

      expect(
        resolveSelectableModel(ProviderDriverKind.make("localModel"), legacyLabsKey, result.models),
      ).toBe(labsSlug);

      for (const compatKey of [legacyLabsKey, bareRef, epId]) {
        expect(resolveLocalModelEndpoint(result.endpointsBySlug, compatKey)).toEqual({
          endpoint: expect.objectContaining({
            serverKind: "labs",
            slug: labsSlug,
            baseUrl: `http://127.0.0.1:47600/serve/${epId}@r7/v1`,
          }),
          allowCustomUrlFallback: false,
        });
      }

      // Disambiguated generic slugs remain independently routable to LM Studio.
      expect(
        resolveLocalModelEndpoint(result.endpointsBySlug, `lmstudio:${legacyLabsKey}@lmstudio`),
      ).toEqual({
        endpoint: expect.objectContaining({
          serverKind: "lmstudio",
          baseUrl: "http://127.0.0.1:1234/v1",
          modelId: legacyLabsKey,
        }),
        allowCustomUrlFallback: false,
      });
    }

    // 2. Labs offline while LM Studio advertises @labs, bare ref, and bare ID: all refused.
    {
      using _fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
        if (String(input) === "http://127.0.0.1:1234/v1/models") {
          return new Response(
            JSON.stringify({
              data: [{ id: legacyLabsKey }, { id: bareRef }, { id: epId }],
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        return new Response("not found", { status: 404 });
      });

      const result = await discoverLocalChatModels({
        serverKind: "lmstudio",
        baseUrl: "http://127.0.0.1:1234/v1",
        apiKey: "",
      });
      for (const compatKey of [legacyLabsKey, bareRef, epId]) {
        expect(
          resolveSelectableModel(ProviderDriverKind.make("localModel"), compatKey, result.models),
        ).toBeNull();
        expect(resolveLocalModelEndpoint(result.endpointsBySlug, compatKey)).toEqual({
          endpoint: undefined,
          allowCustomUrlFallback: false,
        });
      }
    }

    // 3. Even if a synthetic map places generic entries directly at Labs-compat keys, verified Labs wins.
    const genericStub = (slug: string) => ({
      slug,
      modelId: slug,
      displayName: slug,
      baseUrl: "http://127.0.0.1:1234/v1",
      serverKind: "lmstudio" as const,
      serverLabel: "LM Studio",
      role: "agent" as const,
      agentCapable: true,
      capabilities: ["completion"],
      supportsTools: true,
      supportsThinking: false,
      supportsVision: false,
    });
    const labsEntry = {
      slug: labsSlug,
      modelId: "demo@r7",
      displayName: "demo@r7",
      baseUrl: `http://127.0.0.1:47600/serve/${epId}@r7/v1`,
      serverKind: "labs" as const,
      serverLabel: "Nabla Labs",
      role: "agent" as const,
      agentCapable: true,
      capabilities: ["completion", "tools"],
      supportsTools: true,
      supportsThinking: false,
      supportsVision: false,
      endpointId: epId,
      revision: 7,
    };
    const syntheticWithLabs = new Map<string, LocalModelEndpointInfo>([
      [legacyLabsKey, genericStub(legacyLabsKey)],
      [bareRef, genericStub(bareRef)],
      [epId, genericStub(epId)],
      [labsSlug, labsEntry],
    ]);
    for (const compatKey of [legacyLabsKey, bareRef, epId]) {
      expect(resolveLocalModelEndpoint(syntheticWithLabs, compatKey)).toEqual({
        endpoint: labsEntry,
        allowCustomUrlFallback: false,
      });
    }
    const syntheticWithoutLabs = new Map<string, LocalModelEndpointInfo>([
      [legacyLabsKey, genericStub(legacyLabsKey)],
      [bareRef, genericStub(bareRef)],
      [epId, genericStub(epId)],
    ]);
    for (const compatKey of [legacyLabsKey, bareRef, epId]) {
      expect(resolveLocalModelEndpoint(syntheticWithoutLabs, compatKey)).toEqual({
        endpoint: undefined,
        allowCustomUrlFallback: false,
      });
    }
  });

  it("never lets a disambiguated generic slug steal another generic model's real raw ID", async () => {
    const epId = "ep_1111111111111111";
    const spoofedLabsId = labsModelSelectionSlug(epId, 7);
    const realPrefixedId = `lmstudio:${spoofedLabsId}`;
    const realSuffixedId = `${realPrefixedId}@lmstudio`;
    const spoofedLegacyLabsId = "demo@r7@labs";
    const realLegacyDisambiguatedId = `lmstudio:${spoofedLegacyLabsId}@lmstudio`;

    using _fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      if (String(input) === "http://127.0.0.1:1234/v1/models") {
        // Spoofed reserved-namespace IDs appear BEFORE the models whose real raw IDs match the
        // disambiguated forms.
        return new Response(
          JSON.stringify({
            data: [
              { id: spoofedLabsId },
              { id: realPrefixedId },
              { id: realSuffixedId },
              { id: spoofedLegacyLabsId },
              { id: realLegacyDisambiguatedId },
            ],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      return new Response("not found", { status: 404 });
    });

    const result = await discoverLocalChatModels({
      serverKind: "lmstudio",
      baseUrl: "http://127.0.0.1:1234/v1",
      apiKey: "",
    });

    expect(result.endpointsBySlug.get(realPrefixedId)?.modelId).toBe(realPrefixedId);
    expect(result.endpointsBySlug.get(realSuffixedId)?.modelId).toBe(realSuffixedId);
    expect(result.endpointsBySlug.get(realLegacyDisambiguatedId)?.modelId).toBe(
      realLegacyDisambiguatedId,
    );

    const rewrittenLabs = [...result.endpointsBySlug.values()].find(
      (entry) => entry.modelId === spoofedLabsId,
    );
    const rewrittenLegacy = [...result.endpointsBySlug.values()].find(
      (entry) => entry.modelId === spoofedLegacyLabsId,
    );
    expect(rewrittenLabs?.slug).toBe(`${realPrefixedId}@lmstudio-2`);
    expect(rewrittenLegacy?.slug).toBe(`${realLegacyDisambiguatedId}-2`);
    expect(new Set(result.models.map((m) => m.slug)).size).toBe(5);
  });

  it("reserves raw IDs of non-agent models so disambiguated chat slugs never steal them", async () => {
    using _fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url === "http://127.0.0.1:11434/api/tags") {
        return new Response(JSON.stringify({ models: [{ name: "chat" }] }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      if (url === "http://127.0.0.1:11434/api/show") {
        return new Response(JSON.stringify({ capabilities: ["completion", "tools"] }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      if (url === "http://127.0.0.1:1234/v1/models") {
        return new Response(JSON.stringify({ data: [{ id: "chat" }] }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      if (url === "http://127.0.0.1:8080/v1/models") {
        return new Response(
          JSON.stringify({ data: [{ id: "chat@lmstudio", capabilities: ["embedding"] }] }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      return new Response("not found", { status: 404 });
    });

    const result = await discoverLocalChatModels({ serverKind: "auto", baseUrl: "", apiKey: "" });
    expect(result.excludedSpecializedCount).toBe(1);
    expect(result.endpointsBySlug.has("chat@lmstudio")).toBe(false);
    expect(result.endpointsBySlug.get("chat")).toMatchObject({ serverKind: "ollama" });
    expect(result.endpointsBySlug.get("chat@lmstudio-2")).toMatchObject({
      serverKind: "lmstudio",
      modelId: "chat",
    });

    const whileOwnerIsDown = await discoverLocalChatModels({
      serverKind: "auto",
      baseUrl: "",
      apiKey: "",
      keyOwners: new Map([["chat@lmstudio-2", { serverKind: "vllm" }]]),
    });
    expect(whileOwnerIsDown.endpointsBySlug.has("chat@lmstudio-2")).toBe(false);
    expect(whileOwnerIsDown.endpointsBySlug.get("chat@lmstudio-3")).toMatchObject({
      serverKind: "lmstudio",
      modelId: "chat",
    });
  });
});

describe("LocalModelDriver Labs endpoint routing", () => {
  const instanceId = ProviderInstanceId.make("localModel");
  const testLayer = (httpClient: HttpClient.HttpClient) =>
    Layer.mergeAll(
      TestProviderHost.layer().pipe(Layer.provideMerge(NodeServices.layer)),
      Layer.succeed(HttpClient.HttpClient, httpClient),
    );

  const oldListing = (slug: string, name: string, label: string, found = 1): ServerProvider => ({
    instanceId,
    driver: ProviderDriverKind.make("localModel"),
    status: "ready",
    enabled: true,
    installed: true,
    auth: { status: "authenticated", label },
    message: `${label} · ${found} agent models`,
    checkedAt: "2026-12-01T00:00:00.000Z",
    version: null,
    models: [{ slug, name, isCustom: false, capabilities: null }],
    slashCommands: [],
    skills: [],
  });
  /** Writes what the instance listed when the server last ran. */
  const saveListing = (provider: ServerProvider) =>
    Effect.gen(function* () {
      const host = yield* ProviderHost.ProviderHost;
      yield* writeProviderStatusCache({
        filePath: yield* resolveProviderStatusCachePath({
          cacheDir: host.paths.providerStatusCacheDir,
          instanceId,
        }),
        provider,
      });
    });

  // Before `labs:` keys every server listed a model under its bare name, and an upgrade may start
  // while only one of them answers. Old rows name their server only if several answered.
  it.live.each([
    { savedFor: "Labs", tag: " (Labs)", answers: "Labs", slug: "labs:ep_5555555555555555@r1" },
    { savedFor: "Labs", tag: " (Labs)", answers: "a Labs namesake", slug: null },
    { savedFor: "Labs", tag: " (Labs)", answers: "Ollama", slug: null },
    { savedFor: "Ollama", tag: "", answers: "Ollama", slug: "runner@r1" },
    { savedFor: "Ollama", tag: " (Ollama)", answers: "LM Studio", slug: null },
    { savedFor: "Ollama", tag: "", answers: "Labs", slug: null },
    { key: "qwen2.5", savedFor: "Ollama", tag: " (Ollama)", answers: "LM Studio", slug: null },
    { key: "qwen2.5", savedFor: "Ollama", tag: "", answers: "Ollama", slug: "qwen2.5" },
    { key: "qwen2.5", savedFor: "LM Studio", tag: "", answers: "Ollama", slug: null },
    // A row kept from a check before the last one may be any server's.
    { key: "qwen2.5", savedFor: "Ollama", tag: "", found: 0, answers: "Ollama", slug: null },
  ])(
    "sends a bare key saved for $savedFor nowhere else when $answers answers",
    ({ key = "runner@r1", savedFor, tag, found, answers, slug }) => {
      const calls: Array<string> = [];
      const httpClient = HttpClient.make((request) =>
        Effect.sync(() => {
          calls.push(request.url);
          return HttpClientResponse.fromWeb(
            request,
            Response.json({ choices: [{ message: { content: '{"title":"ok"}' } }] }),
          );
        }),
      );
      return Effect.gen(function* () {
        yield* saveListing(oldListing(key, `${key}${tag}`, savedFor, found));
        using _fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
          const url = String(input);
          const published = makeSoundLabsDescriptor({
            endpointId: "ep_5555555555555555",
            alias: "runner",
            revision: 1,
          });
          if (url === "http://127.0.0.1:47600/published/v1/endpoints") {
            if (answers === "Labs") return Response.json([published]);
            if (answers === "a Labs namesake") {
              const failing = { ...published, endpoint_id: "ep_3333333333333333" };
              return Response.json([failing, published]);
            }
          }
          if (answers === "Ollama" && url === "http://127.0.0.1:11434/api/tags") {
            return Response.json({ models: [{ name: key }] });
          }
          if (answers === "LM Studio" && url === "http://127.0.0.1:1234/v1/models") {
            return Response.json({ data: [{ id: key }] });
          }
          return new Response("down", { status: 503 });
        });
        const driver = yield* LocalModelDriver.create({
          instanceId,
          displayName: "Local Models",
          accentColor: undefined,
          enabled: true,
          environment: [],
          config: LocalModelDriver.defaultConfig(),
        });
        const { models } = yield* driver.snapshot.refresh;
        expect(resolveSelectableModel(ProviderDriverKind.make("localModel"), key, models)).toBe(
          slug,
        );

        const exit = yield* Effect.exit(
          driver.textGeneration.generateThreadTitle({
            cwd: process.cwd(),
            message: "saved before the upgrade",
            modelSelection: { instanceId, model: key },
          }),
        );
        expect(Exit.isSuccess(exit)).toBe(slug !== null);
        expect(calls).toHaveLength(slug === null ? 0 : 1);
      }).pipe(Effect.provide(testLayer(httpClient)), Effect.scoped);
    },
  );

  it.live("asks for a title without thinking, where the server takes that", () => {
    const asked: Array<unknown> = [];
    const httpClient = HttpClient.make((request) =>
      Effect.sync(() => {
        if (request.body._tag !== "Uint8Array") throw new Error("a title is asked for in JSON");
        asked.push(JSON.parse(new TextDecoder().decode(request.body.body)).reasoning_effort);
        return HttpClientResponse.fromWeb(
          request,
          Response.json({ choices: [{ message: { content: '{"title":"ok"}' } }] }),
        );
      }),
    );
    return Effect.gen(function* () {
      using _fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
        const url = String(input);
        if (url === "http://127.0.0.1:47600/published/v1/endpoints") {
          return Response.json([makeSoundLabsDescriptor({ endpointId: "ep_5555555555555555" })]);
        }
        if (url === "http://127.0.0.1:11434/api/tags") {
          return Response.json({ models: [{ name: "does-not-think" }] });
        }
        if (url === "http://127.0.0.1:1234/v1/models") {
          return Response.json({ data: [{ id: "thinks", capabilities: ["thinking"] }] });
        }
        return new Response("down", { status: 503 });
      });
      const driver = yield* LocalModelDriver.create({
        instanceId,
        displayName: "Local Models",
        accentColor: undefined,
        enabled: true,
        environment: [],
        config: LocalModelDriver.defaultConfig(),
      });
      yield* driver.snapshot.refresh;
      for (const model of ["labs:ep_5555555555555555@r7", "does-not-think", "thinks"]) {
        yield* driver.textGeneration.generateThreadTitle({
          cwd: process.cwd(),
          message: "which three products does this shop sell",
          modelSelection: { instanceId, model },
        });
      }
      expect(asked).toEqual(["none", undefined, undefined]);
    }).pipe(Effect.provide(testLayer(httpClient)), Effect.scoped);
  });

  // Before `labs:` keys a saved Labs name did not say which endpoint it meant.
  it.live.each([
    { sharedWith: "nothing else", moves: true, customModels: [] },
    { sharedWith: "another live endpoint", moves: false, customModels: [] },
    { sharedWith: "an endpoint to reconnect", moves: false, customModels: [] },
    { sharedWith: "a saved entry", moves: false, customModels: ["runner@r1"] },
    { sharedWith: "a saved entry in capitals", moves: false, customModels: ["RUNNER@r1"] },
  ])("moves a Labs name shared with $sharedWith: $moves", ({ sharedWith, moves, customModels }) =>
    Effect.gen(function* () {
      yield* saveListing(oldListing("runner@r1", "runner@r1 (Labs)", "Nabla Labs"));
      const published = (endpointId: string) =>
        makeSoundLabsDescriptor({ endpointId, alias: "runner", revision: 1 });
      const endpoints = [published("ep_5555555555555555")];
      if (sharedWith === "another live endpoint") endpoints.push(published("ep_3333333333333333"));
      if (sharedWith === "an endpoint to reconnect") {
        endpoints.push({ ...published("ep_4444444444444444"), endpoint_id: "ep_3333333333333333" });
      }
      using _fetch = vi
        .spyOn(globalThis, "fetch")
        .mockImplementation(async (input) =>
          String(input) === "http://127.0.0.1:47600/published/v1/endpoints"
            ? Response.json(endpoints)
            : new Response("down", { status: 503 }),
        );
      const driver = yield* LocalModelDriver.create({
        instanceId,
        displayName: "Local Models",
        accentColor: undefined,
        enabled: true,
        environment: [],
        config: { ...LocalModelDriver.defaultConfig(), customModels },
      });

      const saved = (bare: string, suffixed: string) => ({
        defaultModelSelection: { instanceId, model: bare },
        fallbackModelSelection: { instanceId, model: suffixed },
        favorites: [{ provider: instanceId, model: bare }],
        providerModelPreferences: {
          [instanceId]: { hiddenModels: [bare], modelOrder: [suffixed] },
        },
      });
      const live = "labs:ep_5555555555555555@r1";
      const listing = yield* driver.snapshot.refresh;
      expect(listing.reconnectNeededModels?.flatMap((row) => row.savedSlugs ?? []) ?? []).toEqual(
        customModels,
      );
      expect(
        reconcileServerSettingsLabsSelections(
          { ...DEFAULT_SERVER_SETTINGS, ...saved("runner@r1", "runner@r1@labs") },
          [listing],
        ),
      ).toEqual(
        moves
          ? saved(live, live)
          : {
              defaultModelSelection: null,
              fallbackModelSelection: null,
              labsModelReselectionInstances: [instanceId],
            },
      );
    }).pipe(Effect.provide(testLayer(HttpClient.make(() => Effect.never))), Effect.scoped),
  );

  it.live.each([
    { key: "runner@r1", answering: [["LM Studio"], ["Ollama", "LM Studio"]] },
    { key: "qwen2.5", answering: [["Ollama"], ["LM Studio"], ["Ollama", "LM Studio"]] },
  ])("sends $key only to the server it was picked on across restarts", ({ key, answering }) => {
    const calls: Array<string> = [];
    const httpClient = HttpClient.make((request) =>
      Effect.sync(() => {
        calls.push(request.url);
        return HttpClientResponse.fromWeb(
          request,
          Response.json({ choices: [{ message: { content: '{"title":"ok"}' } }] }),
        );
      }),
    );
    return Effect.gen(function* () {
      let servers: ReadonlyArray<string> = [];
      using _fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
        const url = String(input);
        if (servers.includes("Ollama") && url === "http://127.0.0.1:11434/api/tags") {
          return Response.json({ models: [{ name: key }] });
        }
        if (servers.includes("LM Studio") && url === "http://127.0.0.1:1234/v1/models") {
          return Response.json({ data: [{ id: key }] });
        }
        return new Response("down", { status: 503 });
      });

      let saved = oldListing(key, key, "Ollama");
      for (servers of answering) {
        yield* saveListing(saved);
        const driver = yield* LocalModelDriver.create({
          instanceId,
          displayName: "Local Models",
          accentColor: undefined,
          enabled: true,
          environment: [],
          config: LocalModelDriver.defaultConfig(),
        });
        // The registry saves each listing merged into the one before.
        saved = mergeProviderSnapshot(saved, yield* driver.snapshot.refresh);
        const exit = yield* Effect.exit(
          driver.textGeneration.generateThreadTitle({
            cwd: process.cwd(),
            message: "picked on Ollama",
            modelSelection: { instanceId, model: key },
          }),
        );
        expect(Exit.isSuccess(exit)).toBe(servers.includes("Ollama"));
      }
      expect(new Set(calls)).toEqual(new Set(["http://127.0.0.1:11434/v1/chat/completions"]));
    }).pipe(Effect.provide(testLayer(httpClient)), Effect.scoped);
  });

  it.live("leaves no saved key without an owner on an instance that reads one server", () =>
    Effect.gen(function* () {
      yield* saveListing(oldListing("qwen2.5", "qwen2.5", "Local loopback", 0));
      for (const serverKind of ["auto", "ollama"] as const) {
        const driver = yield* LocalModelDriver.create({
          instanceId,
          displayName: "Local Models",
          accentColor: undefined,
          enabled: true,
          environment: [],
          config: { ...LocalModelDriver.defaultConfig(), serverKind },
        });
        const { localKeyOwners } = yield* driver.snapshot.getSnapshot;
        expect(localKeyOwners).toEqual(serverKind === "auto" ? { "qwen2.5": {} } : {});
      }
    }).pipe(Effect.provide(testLayer(HttpClient.make(() => Effect.never))), Effect.scoped),
  );

  it.live.each([
    {
      cached: "runner@r1",
      key: "runner@r1",
      customModels: ["runner@r1"],
      serverKind: "auto" as const,
    },
    {
      cached: "runner@r1@labs",
      key: "runner@r1@labs",
      customModels: [],
      serverKind: "auto" as const,
    },
    {
      cached: "runner@r1@labs",
      key: "runner@r1",
      customModels: ["runner@r1"],
      serverKind: "labs" as const,
    },
    {
      cached: "runner@r1",
      key: "runner@r1@labs",
      customModels: ["runner@r1@labs"],
      serverKind: "auto" as const,
    },
  ])(
    "moves $key to the new revision of the endpoint the cache gave $cached",
    ({ cached, key, customModels, serverKind }) =>
      Effect.gen(function* () {
        const endpointId = "ep_5555555555555555";
        yield* saveListing({
          ...oldListing("runner@r1", "runner@r1 (Labs)", "Nabla Labs"),
          localKeyOwners: { [cached]: { serverKind: "labs", endpointId } },
        });
        using _fetch = vi
          .spyOn(globalThis, "fetch")
          .mockImplementation(async (input) =>
            String(input) === "http://127.0.0.1:47600/published/v1/endpoints"
              ? Response.json([
                  makeSoundLabsDescriptor({ endpointId, alias: "runner", revision: 2 }),
                ])
              : new Response("down", { status: 503 }),
          );
        const driver = yield* LocalModelDriver.create({
          instanceId,
          displayName: "Local Models",
          accentColor: undefined,
          enabled: true,
          environment: [],
          config: { ...LocalModelDriver.defaultConfig(), customModels, serverKind },
        });
        const listing = yield* driver.snapshot.refresh;

        expect(listing.reconnectNeededModels).toBeUndefined();
        expect(
          reconcileServerSettingsLabsSelections(
            { ...DEFAULT_SERVER_SETTINGS, defaultModelSelection: { instanceId, model: key } },
            [listing],
          ),
        ).toEqual({ defaultModelSelection: { instanceId, model: `labs:${endpointId}@r2` } });
      }).pipe(Effect.provide(testLayer(HttpClient.make(() => Effect.never))), Effect.scoped),
  );

  it.live("moves a legacy pick to its Labs endpoint once that endpoint passes again", () =>
    Effect.gen(function* () {
      const endpointId = "ep_3333333333333333";
      const failing = {
        ...makeSoundLabsDescriptor({
          endpointId: "ep_4444444444444444",
          alias: "helper",
          revision: 1,
        }),
        endpoint_id: endpointId,
      };
      const passing = makeSoundLabsDescriptor({ endpointId, alias: "helper", revision: 2 });
      const picked = {
        ...DEFAULT_SERVER_SETTINGS,
        defaultModelSelection: { instanceId, model: "helper@r1" },
      };
      const changes: Array<ReturnType<typeof reconcileServerSettingsLabsSelections>> = [];
      for (const published of [failing, passing]) {
        using _fetch = vi
          .spyOn(globalThis, "fetch")
          .mockImplementation(async () => Response.json([published]));
        const driver = yield* LocalModelDriver.create({
          instanceId,
          displayName: "Local Models",
          accentColor: undefined,
          enabled: true,
          environment: [],
          config: { ...LocalModelDriver.defaultConfig(), serverKind: "labs" },
        });
        const listing = yield* driver.snapshot.refresh;
        yield* saveListing(listing);
        changes.push(reconcileServerSettingsLabsSelections(picked, [listing]));
      }

      expect(changes).toEqual([
        null,
        { defaultModelSelection: { instanceId, model: `labs:${endpointId}@r2` } },
      ]);
    }).pipe(Effect.provide(testLayer(HttpClient.make(() => Effect.never))), Effect.scoped),
  );

  it.live("asks again for a Labs name two rows without an endpoint share", () =>
    Effect.gen(function* () {
      const nameless = {
        ...makeSoundLabsDescriptor({
          endpointId: "ep_5555555555555555",
          alias: "runner",
          revision: 1,
        }),
        endpoint_id: "not-an-endpoint",
      };
      using _fetch = vi
        .spyOn(globalThis, "fetch")
        .mockImplementation(async () => Response.json([nameless, nameless]));
      const driver = yield* LocalModelDriver.create({
        instanceId,
        displayName: "Local Models",
        accentColor: undefined,
        enabled: true,
        environment: [],
        config: { ...LocalModelDriver.defaultConfig(), serverKind: "labs" },
      });

      expect(
        reconcileServerSettingsLabsSelections(
          { ...DEFAULT_SERVER_SETTINGS, defaultModelSelection: { instanceId, model: "runner@r1" } },
          [yield* driver.snapshot.refresh],
        ),
      ).toEqual({ defaultModelSelection: null, labsModelReselectionInstances: [instanceId] });
    }).pipe(Effect.provide(testLayer(HttpClient.make(() => Effect.never))), Effect.scoped),
  );

  it.live("keeps a saved name with its Labs endpoint when a later one takes that name", () =>
    Effect.gen(function* () {
      const failing = {
        ...makeSoundLabsDescriptor({
          endpointId: "ep_4444444444444444",
          alias: "helper",
          revision: 1,
        }),
        endpoint_id: "ep_3333333333333333",
      };
      const namesake = makeSoundLabsDescriptor({
        endpointId: "ep_5555555555555555",
        alias: "helper",
        revision: 1,
      });
      for (const published of [failing, namesake]) {
        using _fetch = vi
          .spyOn(globalThis, "fetch")
          .mockImplementation(async () => Response.json([published]));
        const driver = yield* LocalModelDriver.create({
          instanceId,
          displayName: "Local Models",
          accentColor: undefined,
          enabled: true,
          environment: [],
          config: {
            ...LocalModelDriver.defaultConfig(),
            serverKind: "labs",
            customModels: ["helper@r1"],
          },
        });
        const listing = yield* driver.snapshot.refresh;
        yield* saveListing(listing);
        expect(
          resolveSelectableModel(
            ProviderDriverKind.make("localModel"),
            "helper@r1",
            listing.models,
          ),
        ).toBeNull();
        // Either endpoint may be the saved one's, so the pick is asked again and the entry stays.
        expect(listing.reconnectNeededModels).toContainEqual(
          expect.objectContaining({ id: "labs-reconnect:saved:0", savedSlugs: ["helper@r1"] }),
        );
        expect(
          reconcileServerSettingsLabsSelections(
            {
              ...DEFAULT_SERVER_SETTINGS,
              defaultModelSelection: { instanceId, model: "helper@r1" },
            },
            [listing],
          ),
        ).toEqual({ defaultModelSelection: null, labsModelReselectionInstances: [instanceId] });
      }
    }).pipe(Effect.provide(testLayer(HttpClient.make(() => Effect.never))), Effect.scoped),
  );

  it.live("shows local builder cards and keeps refused tools out of checkpoints", () =>
    Effect.gen(function* () {
      const baseUrl = "http://127.0.0.1:1234/v1";
      const model = "fixture-model";
      let rounds = 0;
      const card = {
        question: "Research first?",
        choices: [
          { label: "Yes", icon: "search" },
          { label: "Skip", icon: "pen" },
        ],
      };
      const mcpEndpoint = "http://127.0.0.1:8001/mcp";
      const calls: unknown[] = [];
      using _fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (url, init) => {
        if (String(url) === mcpEndpoint) {
          const { method, id, params } = JSON.parse(String(init?.body));
          if (method === "notifications/initialized") return new Response(null, { status: 202 });
          if (method === "tools/call") calls.push(params);
          return Response.json({
            jsonrpc: "2.0",
            id,
            result: { structuredContent: { shown: true } },
          });
        }
        const request = JSON.parse(String(init?.body));
        expect(request.messages[0].content).toContain("nabla_build_agent");
        const offered = request.tools.map(
          (tool: { function: { name: string } }) => tool.function.name,
        );
        expect(offered).toEqual(
          expect.arrayContaining([
            "nabla_build_agent",
            "nabla_build_ask",
            "nabla_apps_list",
            "nabla_agent_kit",
            "nabla_skills_read",
            "nabla_memory_search",
          ]),
        );
        // Plan mode keeps nothing, so the call below names a tool the model was never given.
        expect(offered).not.toContain("nabla_memory_write");
        const delta =
          rounds++ === 0
            ? {
                tool_calls: [
                  {
                    index: 0,
                    id: "plan-mode",
                    type: "function",
                    function: { name: "nabla_memory_write", arguments: "{}" },
                  },
                  {
                    index: 1,
                    id: "refused",
                    type: "function",
                    function: { name: "run_command", arguments: '{"command":"echo fixture"}' },
                  },
                  {
                    index: 2,
                    id: "ask",
                    type: "function",
                    function: { name: "nabla_build_ask", arguments: JSON.stringify(card) },
                  },
                ],
              }
            : { content: "No changes." };
        const sse =
          "data: " +
          JSON.stringify({
            choices: [{ delta, finish_reason: rounds === 1 ? "tool_calls" : "stop" }],
          }) +
          "\n\ndata: [DONE]\n\n";
        return new Response(sse, {
          status: 200,
          headers: { "content-type": "text/event-stream" },
        });
      });
      const adapter = makeLocalModelAdapterV2({
        instanceId,
        sessions: {
          read: (threadId) =>
            Effect.succeed({
              threadId,
              providerInstanceId: instanceId,
              providerSessionId: "session-local-refused",
              environmentId: EnvironmentId.make("local"),
              endpoint: mcpEndpoint,
              authorizationHeader: "",
              capabilities: new Set(["nabla", "orchestration"]),
              nablaMemory: true,
              browserToolsAvailable: false,
            }),
        },
        resolveEndpoint: () =>
          Effect.succeed({
            slug: model,
            modelId: model,
            displayName: model,
            baseUrl,
            apiKey: "",
            serverKind: "lmstudio",
            serverLabel: "Fixture",
            role: "agent",
            agentCapable: true,
            capabilities: [],
            supportsTools: true,
            supportsThinking: false,
            supportsVision: false,
          }),
      });
      const now = yield* DateTime.now;
      const threadId = ThreadId.make("thread-local-refused");
      const runtimePolicy = {
        runtimeMode: "full-access" as const,
        interactionMode: "plan" as const,
        cwd: process.cwd(),
      };
      const modelSelection = { instanceId, model };
      const session = yield* adapter.openSession({
        threadId,
        providerSessionId: ProviderSessionId.make("session-local-refused"),
        modelSelection,
        runtimePolicy,
      });
      const providerThread = yield* session.ensureThread({
        threadId,
        modelSelection,
        runtimePolicy,
      });
      const appThread: OrchestrationV2AppThread = {
        id: threadId,
        projectId: ProjectId.make("project-local-refused"),
        title: "Refusal",
        providerInstanceId: instanceId,
        modelSelection,
        runtimeMode: "full-access",
        interactionMode: "plan",
        branch: null,
        worktreePath: null,
        activeProviderThreadId: providerThread.id,
        lineage: { parentThreadId: null, relationshipToParent: null, rootThreadId: threadId },
        forkedFrom: null,
        createdAt: now,
        updatedAt: now,
        archivedAt: null,
        lastVisitedAt: null,
        deletedAt: null,
        settledOverride: null,
        settledAt: null,
        createdBy: "user",
        creationSource: "web",
      };
      const receiving = yield* session.events.pipe(
        Stream.takeUntil((event) => event.type === "turn.terminal"),
        Stream.runCollect,
        Effect.forkScoped,
      );
      yield* Effect.yieldNow;
      yield* session.startTurn({
        appThread,
        threadId,
        runId: RunId.make("run-local-refused"),
        runOrdinal: 1,
        providerTurnOrdinal: 1,
        attemptId: RunAttemptId.make("attempt-local-refused"),
        rootNodeId: NodeId.make("node-local-refused"),
        providerThread,
        message: {
          messageId: MessageId.make("msg-local-refused"),
          text: "Plan",
          attachments: [],
          createdBy: "user",
          creationSource: "web",
        },
        modelSelection,
        runtimePolicy,
      });
      const events = yield* Fiber.join(receiving);
      expect(calls).toEqual([{ name: "nabla_build_ask", arguments: card }]);
      expect(events).toContainEqual(
        expect.objectContaining({
          type: "turn_item.updated",
          turnItem: expect.objectContaining({
            type: "dynamic_tool",
            toolName: "nabla-engine.nabla_build_ask",
            status: "completed",
            input: card,
          }),
        }),
      );
      const refused = events.flatMap((event) =>
        event.type === "turn_item.updated" &&
        event.turnItem.status === "failed" &&
        event.lifecycle !== undefined
          ? [event.lifecycle]
          : [],
      );
      expect(refused.map((item) => item.rawToolName)).toEqual([
        "nabla_memory_write",
        "run_command",
      ]);
      expect(
        refused.every(
          (item) => item.executed === false && item.classification === "non_substantive",
        ),
      ).toBe(true);
      expect(events.at(-1)).toMatchObject({ type: "turn.terminal", status: "completed" });
      expect(rounds).toBe(2);
    }).pipe(Effect.scoped),
  );

  it.live(
    "routes text generation and chat turns independently when two Labs endpoints share a model_name, and refuses ambiguous legacy keys",
    () =>
      Effect.gen(function* () {
        const ep1 = makeSoundLabsDescriptor({ endpointId: "ep_1111111111111111", revision: 7 });
        const ep2 = makeSoundLabsDescriptor({ endpointId: "ep_2222222222222222", revision: 7 });
        const ep1Slug = labsModelSelectionSlug("ep_1111111111111111", 7);
        const ep2Slug = labsModelSelectionSlug("ep_2222222222222222", 7);
        const ep1ChatUrl =
          "http://127.0.0.1:47600/serve/ep_1111111111111111@r7/v1/chat/completions";
        const ep2ChatUrl =
          "http://127.0.0.1:47600/serve/ep_2222222222222222@r7/v1/chat/completions";

        const textGenCalls: Array<{ readonly url: string; readonly model: string }> = [];
        const chatTurnCalls: Array<{ readonly url: string; readonly model: string }> = [];

        using _fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (url, init) => {
          const target = String(url);
          if (target === "http://127.0.0.1:47600/published/v1/endpoints") {
            return new Response(JSON.stringify([ep1, ep2]), { status: 200 });
          }
          if (target === ep1ChatUrl || target === ep2ChatUrl) {
            const payload = JSON.parse(String(init?.body ?? "{}")) as { readonly model?: string };
            expect(String(init?.body)).toContain("nabla-capability");
            expect(String(init?.body)).toContain("nabla_skills_save");
            expect(String(init?.body)).toContain("nabla_tools_save");
            chatTurnCalls.push({ url: target, model: String(payload.model ?? "") });
            const reply = target === ep1ChatUrl ? "answer-from-ep1" : "answer-from-ep2";
            const sse = [
              `data: ${JSON.stringify({ choices: [{ delta: { content: reply }, finish_reason: "stop" }] })}`,
              "data: [DONE]",
              "",
            ].join("\n");
            return new Response(sse, {
              status: 200,
              headers: { "content-type": "text/event-stream" },
            });
          }
          return new Response("not found", { status: 404 });
        });

        const httpClient = HttpClient.make((request) =>
          Effect.sync(() => {
            const rawBody =
              request.body._tag === "Uint8Array"
                ? new TextDecoder().decode(request.body.body)
                : "{}";
            const payload = JSON.parse(rawBody) as { readonly model?: string };
            textGenCalls.push({ url: request.url, model: String(payload.model ?? "") });
            const title =
              request.url === ep1ChatUrl
                ? "Endpoint one title"
                : request.url === ep2ChatUrl
                  ? "Endpoint two title"
                  : "Unexpected endpoint";
            return HttpClientResponse.fromWeb(
              request,
              new Response(
                JSON.stringify({
                  choices: [{ message: { content: JSON.stringify({ title }) } }],
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              ),
            );
          }),
        );

        const driver = yield* LocalModelDriver.create({
          instanceId,
          displayName: "Local Models",
          accentColor: undefined,
          enabled: true,
          environment: [],
          config: {
            ...LocalModelDriver.defaultConfig(),
            enabled: true,
            serverKind: "labs",
            baseUrl: "http://127.0.0.1:47600",
          },
        }).pipe(Effect.provide(testLayer(httpClient)));

        yield* driver.snapshot.refresh;
        const snapshot = yield* driver.snapshot.getSnapshot;
        expect(snapshot.models.map((m) => m.slug)).toEqual([ep1Slug, ep2Slug]);

        // Text generation routes each endpoint-ID slug to its own /serve/<ep>@r<rev>/v1 URL
        // while keeping the contract model_name in the request payload.
        const title1 = yield* driver.textGeneration.generateThreadTitle({
          cwd: process.cwd(),
          message: "hello from ep1",
          modelSelection: { instanceId, model: ep1Slug },
        });
        const title2 = yield* driver.textGeneration.generateThreadTitle({
          cwd: process.cwd(),
          message: "hello from ep2",
          modelSelection: { instanceId, model: ep2Slug },
        });
        expect(title1).toEqual({ title: "Endpoint one title" });
        expect(title2).toEqual({ title: "Endpoint two title" });
        expect(textGenCalls).toEqual([
          { url: ep1ChatUrl, model: "cad-qwen-4b@r7" },
          { url: ep2ChatUrl, model: "cad-qwen-4b@r7" },
        ]);

        // Ambiguous legacy keys and unknown Labs keys fail cleanly without sending any request.
        for (const badModel of [
          "cad-qwen-4b@r7",
          "cad-qwen-4b@r7@labs",
          "labs:ep_9999999999999999@r7",
        ]) {
          const exit = yield* Effect.exit(
            driver.textGeneration.generateThreadTitle({
              cwd: process.cwd(),
              message: "should not route",
              modelSelection: { instanceId, model: badModel },
            }),
          );
          expect(Exit.isFailure(exit)).toBe(true);
        }
        expect(textGenCalls).toHaveLength(2);

        // Chat adapter turns route to the exact chosen Labs endpoint and reject ambiguous legacy keys.
        const now = yield* DateTime.now;
        const threadId = ThreadId.make("thread-labs-routing");
        const runtimePolicy = {
          runtimeMode: "approval-required" as const,
          interactionMode: "default" as const,
          cwd: null,
        };
        const session = yield* driver.orchestrationAdapter.openSession({
          threadId,
          providerSessionId: ProviderSessionId.make("session-labs-routing"),
          modelSelection: { instanceId, model: ep2Slug },
          runtimePolicy,
        });
        const providerThread = yield* session.ensureThread({
          threadId,
          modelSelection: { instanceId, model: ep2Slug },
          runtimePolicy,
        });
        const appThread: OrchestrationV2AppThread = {
          id: threadId,
          projectId: ProjectId.make("project-labs-routing"),
          title: "Labs routing",
          providerInstanceId: instanceId,
          modelSelection: { instanceId, model: ep2Slug },
          runtimeMode: "approval-required",
          interactionMode: "default",
          branch: null,
          worktreePath: null,
          activeProviderThreadId: providerThread.id,
          lineage: {
            parentThreadId: null,
            relationshipToParent: null,
            rootThreadId: threadId,
          },
          forkedFrom: null,
          createdAt: now,
          updatedAt: now,
          archivedAt: null,
          lastVisitedAt: null,
          deletedAt: null,
          settledOverride: null,
          settledAt: null,
          createdBy: "user",
          creationSource: "web",
        };
        const terminalWaiters = new Map<number, Deferred.Deferred<string>>();
        yield* session.events.pipe(
          Stream.runForEach((event) =>
            event.type === "turn.terminal"
              ? Effect.suspend(() => {
                  const waiter = terminalWaiters.get(event.runOrdinal);
                  return waiter
                    ? Deferred.succeed(waiter, event.status).pipe(Effect.asVoid)
                    : Effect.void;
                })
              : Effect.void,
          ),
          Effect.forkScoped,
        );
        yield* Effect.yieldNow;

        // Ambiguous legacy selection fails before starting a turn.
        const ambiguousTurnExit = yield* Effect.exit(
          session.startTurn({
            appThread,
            threadId,
            runId: RunId.make("run-ambiguous"),
            runOrdinal: 1,
            providerTurnOrdinal: 1,
            attemptId: RunAttemptId.make("attempt-ambiguous"),
            rootNodeId: NodeId.make("node-ambiguous"),
            providerThread,
            message: {
              messageId: MessageId.make("msg-ambiguous"),
              text: "hi",
              attachments: [],
              createdBy: "user",
              creationSource: "web",
            },
            modelSelection: { instanceId, model: "cad-qwen-4b@r7" },
            runtimePolicy,
          }),
        );
        expect(Exit.isFailure(ambiguousTurnExit)).toBe(true);
        expect(chatTurnCalls).toHaveLength(0);

        // Selecting ep1 and ep2 explicitly routes each chat turn to its own /serve URL.
        const runTurnAndWait = (slug: string, ordinal: number, suffix: string) =>
          Effect.gen(function* () {
            const done = yield* Deferred.make<string>();
            terminalWaiters.set(ordinal, done);
            yield* session.startTurn({
              appThread,
              threadId,
              runId: RunId.make(`run-${suffix}`),
              runOrdinal: ordinal,
              providerTurnOrdinal: ordinal,
              attemptId: RunAttemptId.make(`attempt-${suffix}`),
              rootNodeId: NodeId.make(`node-${suffix}`),
              providerThread,
              message: {
                messageId: MessageId.make(`msg-${suffix}`),
                text: `hi ${suffix}`,
                attachments: [],
                createdBy: "user",
                creationSource: "web",
              },
              modelSelection: { instanceId, model: slug },
              runtimePolicy,
            });
            const status = yield* Deferred.await(done);
            expect(status).toBe("completed");
          });

        yield* runTurnAndWait(ep2Slug, 2, "ep2");
        yield* runTurnAndWait(ep1Slug, 3, "ep1");
        expect(chatTurnCalls).toEqual([
          { url: ep2ChatUrl, model: "cad-qwen-4b@r7" },
          { url: ep1ChatUrl, model: "cad-qwen-4b@r7" },
        ]);
      }).pipe(Effect.scoped),
  );

  it.live("falls back cleanly for legacy saved Labs selections when unambiguous", () =>
    Effect.gen(function* () {
      const ep1 = makeSoundLabsDescriptor({ endpointId: "ep_1111111111111111", revision: 7 });
      const ep1ChatUrl = "http://127.0.0.1:47600/serve/ep_1111111111111111@r7/v1/chat/completions";
      const calls: Array<{ readonly url: string; readonly model: string }> = [];

      using _fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
        if (String(url) === "http://127.0.0.1:47600/published/v1/endpoints") {
          return new Response(JSON.stringify([ep1]), { status: 200 });
        }
        return new Response("not found", { status: 404 });
      });

      const httpClient = HttpClient.make((request) =>
        Effect.sync(() => {
          const rawBody =
            request.body._tag === "Uint8Array" ? new TextDecoder().decode(request.body.body) : "{}";
          const payload = JSON.parse(rawBody) as { readonly model?: string };
          calls.push({ url: request.url, model: String(payload.model ?? "") });
          return HttpClientResponse.fromWeb(
            request,
            new Response(
              JSON.stringify({
                choices: [{ message: { content: JSON.stringify({ title: "Legacy routed" }) } }],
              }),
              { status: 200, headers: { "content-type": "application/json" } },
            ),
          );
        }),
      );

      const driver = yield* LocalModelDriver.create({
        instanceId,
        displayName: "Local Models",
        accentColor: undefined,
        enabled: true,
        environment: [],
        config: {
          ...LocalModelDriver.defaultConfig(),
          enabled: true,
          serverKind: "labs",
          baseUrl: "http://127.0.0.1:47600",
        },
      }).pipe(Effect.provide(testLayer(httpClient)));

      yield* driver.snapshot.refresh;

      for (const legacyKey of ["cad-qwen-4b@r7", "cad-qwen-4b@r7@labs"]) {
        const result = yield* driver.textGeneration.generateThreadTitle({
          cwd: process.cwd(),
          message: "legacy selection",
          modelSelection: { instanceId, model: legacyKey },
        });
        expect(result).toEqual({ title: "Legacy routed" });
      }
      expect(calls).toEqual([
        { url: ep1ChatUrl, model: "cad-qwen-4b@r7" },
        { url: ep1ChatUrl, model: "cad-qwen-4b@r7" },
      ]);
    }).pipe(Effect.scoped),
  );

  it.live(
    "refuses unmatched labs: and bare endpoint refs without falling through to a non-Labs custom baseUrl",
    () =>
      Effect.gen(function* () {
        const calls: Array<{ readonly url: string; readonly model: string }> = [];
        using _fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
          if (String(input) === "http://127.0.0.1:1234/v1/models") {
            return new Response(JSON.stringify({ data: [{ id: "qwen3:4b" }] }), {
              status: 200,
              headers: { "content-type": "application/json" },
            });
          }
          return new Response("not found", { status: 404 });
        });

        const httpClient = HttpClient.make((request) =>
          Effect.sync(() => {
            const rawBody =
              request.body._tag === "Uint8Array"
                ? new TextDecoder().decode(request.body.body)
                : "{}";
            const payload = JSON.parse(rawBody) as { readonly model?: string };
            calls.push({ url: request.url, model: String(payload.model ?? "") });
            return HttpClientResponse.fromWeb(
              request,
              new Response(
                JSON.stringify({
                  choices: [{ message: { content: JSON.stringify({ title: "Custom ok" }) } }],
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              ),
            );
          }),
        );

        const driver = yield* LocalModelDriver.create({
          instanceId,
          displayName: "Local Models",
          accentColor: undefined,
          enabled: true,
          environment: [],
          config: {
            ...LocalModelDriver.defaultConfig(),
            enabled: true,
            serverKind: "lmstudio",
            baseUrl: "http://127.0.0.1:1234/v1",
          },
        }).pipe(Effect.provide(testLayer(httpClient)));

        yield* driver.snapshot.refresh;

        for (const labsRef of [
          "labs:ep_9999999999999999@r7",
          "LABS:ep_9999999999999999@r7",
          "ep_9999999999999999@r7",
          "ep_9999999999999999",
          "cad-qwen-4b@r7@labs",
        ]) {
          const exit = yield* Effect.exit(
            driver.textGeneration.generateThreadTitle({
              cwd: process.cwd(),
              message: "must refuse",
              modelSelection: { instanceId, model: labsRef },
            }),
          );
          expect(Exit.isFailure(exit)).toBe(true);
        }
        expect(calls).toEqual([]);

        const customResult = yield* driver.textGeneration.generateThreadTitle({
          cwd: process.cwd(),
          message: "custom model fallback",
          modelSelection: { instanceId, model: "my-custom-gguf" },
        });
        expect(customResult).toEqual({ title: "Custom ok" });
        expect(calls).toEqual([
          { url: "http://127.0.0.1:1234/v1/chat/completions", model: "my-custom-gguf" },
        ]);
      }).pipe(Effect.scoped),
  );

  it.effect(
    "retains failing Labs entries as reconnect-needed (not deleted or active) and recovers them after republish",
    () =>
      Effect.gen(function* () {
        const instanceId = ProviderInstanceId.make("localModel");
        const epFailId = "ep_3333333333333333";
        const epGoodId = "ep_2222222222222222";
        const goodDescriptor = makeSoundLabsDescriptor({
          endpointId: epGoodId,
          alias: "legacy-helper",
          revision: 1,
          origin: "http://127.0.0.1:47600",
        });
        const badDescriptor = {
          ...makeSoundLabsDescriptor({
            endpointId: epFailId,
            alias: "legacy-helper",
            revision: 1,
            origin: "http://127.0.0.1:47600",
          }),
          // Remote URL with mismatched descriptor simulates a saved entry failing validation.
          base_url: "https://remote.example/serve/ep_3333333333333333@r1/v1",
        };
        const republishedDescriptor = makeSoundLabsDescriptor({
          endpointId: epFailId,
          alias: "legacy-helper",
          revision: 2,
          origin: "http://127.0.0.1:47600",
        });

        let republished = false;
        using _fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
          if (String(input) === "http://127.0.0.1:47600/published/v1/endpoints") {
            return new Response(
              JSON.stringify([goodDescriptor, republished ? republishedDescriptor : badDescriptor]),
              { status: 200, headers: { "content-type": "application/json" } },
            );
          }
          return new Response("not found", { status: 404 });
        });

        const calls: Array<{ url: string; model: string }> = [];
        const httpClient = HttpClient.make((request) =>
          Effect.sync(() => {
            const body =
              request.body._tag === "Uint8Array"
                ? (JSON.parse(new TextDecoder().decode(request.body.body)) as { model?: string })
                : {};
            calls.push({ url: request.url, model: body.model ?? "" });
            return HttpClientResponse.fromWeb(
              request,
              new Response(
                JSON.stringify({
                  choices: [{ message: { content: JSON.stringify({ title: "Recovered ok" }) } }],
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              ),
            );
          }),
        );

        const savedCustomModels = [`labs:${epFailId}@r1`, "legacy-helper@r1", "my-custom-gguf"];

        const driver = yield* saveListing(
          oldListing("legacy-helper@r1", "legacy-helper@r1 (Labs)", "Nabla Labs"),
        ).pipe(
          Effect.andThen(
            LocalModelDriver.create({
              instanceId,
              displayName: "Local Models",
              accentColor: undefined,
              enabled: true,
              environment: [],
              config: {
                ...LocalModelDriver.defaultConfig(),
                enabled: true,
                serverKind: "auto",
                baseUrl: "",
                customModels: savedCustomModels,
              },
            }),
          ),
          Effect.provide(testLayer(httpClient)),
        );

        // 1. Before republish: failing Labs entry is NOT active/selectable, NOT deleted from settings,
        // and IS surfaced in reconnectNeededModels with savedSlugs, loopback reconnectUrl, and a clean name.
        const before = yield* driver.snapshot.refresh;
        expect(before.labsCatalogVerified).toBe(true);
        expect(before.models.map((m) => m.slug)).toEqual([`labs:${epGoodId}@r1`, "my-custom-gguf"]);
        // The saved name may mean either endpoint, so it stays an entry of its own.
        const savedByName = {
          id: "labs-reconnect:saved:1",
          name: "legacy-helper",
          savedSlugs: ["legacy-helper@r1"],
          reconnectUrl: "http://127.0.0.1:47600/publish",
        };
        expect(before.reconnectNeededModels).toEqual([
          {
            id: `labs-reconnect:${epFailId}`,
            name: "legacy-helper",
            savedSlugs: [`labs:${epFailId}@r1`],
            reconnectUrl: "http://127.0.0.1:47600/publish",
          },
          savedByName,
        ]);
        expect(before.reconnectNeededModels![0]!.name).not.toContain("labs:");
        expect(before.reconnectNeededModels![0]!.name).not.toContain("ep_");
        expect(savedCustomModels).toEqual([
          `labs:${epFailId}@r1`,
          "legacy-helper@r1",
          "my-custom-gguf",
        ]);

        // Failing entry cannot be dispatched while reconnect-needed.
        const blockedExit = yield* Effect.exit(
          driver.textGeneration.generateThreadTitle({
            cwd: process.cwd(),
            message: "should not route while reconnect needed",
            modelSelection: { instanceId, model: `labs:${epFailId}@r1` },
          }),
        );
        expect(Exit.isFailure(blockedExit)).toBe(true);
        expect(calls).toEqual([]);

        // 2. After republish + refresh: entry recovers, leaves reconnectNeededModels, and becomes usable again.
        republished = true;
        const after = yield* driver.snapshot.refresh;
        expect(after.reconnectNeededModels).toEqual([savedByName]);
        expect(after.models.map((m) => m.slug)).toEqual([
          `labs:${epGoodId}@r1`,
          `labs:${epFailId}@r2`,
          "my-custom-gguf",
        ]);
        expect(
          resolveSelectableModel(
            ProviderDriverKind.make("localModel"),
            "legacy-helper@r1",
            after.models,
          ),
        ).toBeNull();

        const recoveredResult = yield* driver.textGeneration.generateThreadTitle({
          cwd: process.cwd(),
          message: "now routable",
          modelSelection: { instanceId, model: `labs:${epFailId}@r2` },
        });
        expect(recoveredResult).toEqual({ title: "Recovered ok" });
        expect(calls).toEqual([
          {
            url: `http://127.0.0.1:47600/serve/${epFailId}@r2/v1/chat/completions`,
            model: "legacy-helper@r2",
          },
        ]);
      }).pipe(Effect.scoped),
  );
});

describe("LocalModelDriver on a Nabla agent's instance", () => {
  const instanceId = ProviderInstanceId.make("nabla-tickets");

  /** The agent's instance on `baseUrl`, over a fake of the servers there; `sent` is every message. */
  const bind = (
    baseUrl: string,
    boundModel: string,
    server: (url: string, init: RequestInit | undefined) => Response | undefined,
    watched: () => boolean = () => false,
  ) =>
    Effect.gen(function* () {
      const sent: Array<{ readonly url: string; readonly model: string }> = [];
      const httpClient = HttpClient.make((request) =>
        Effect.sync(() => {
          const body =
            request.body._tag === "Uint8Array"
              ? (JSON.parse(new TextDecoder().decode(request.body.body)) as { model?: string })
              : {};
          sent.push({ url: request.url, model: body.model ?? "" });
          return HttpClientResponse.fromWeb(
            request,
            Response.json({ choices: [{ message: { content: '{"title":"ok"}' } }] }),
          );
        }),
      );
      const fetch = vi
        .spyOn(globalThis, "fetch")
        .mockImplementation(
          async (input, init) =>
            server(String(input), init) ?? new Response("down", { status: 503 }),
        );
      yield* Effect.addFinalizer(() => Effect.sync(() => fetch.mockRestore()));
      const driver = yield* LocalModelDriver.create({
        instanceId,
        displayName: "Tickets",
        accentColor: undefined,
        enabled: true,
        environment: [],
        config: { ...LocalModelDriver.defaultConfig(), baseUrl, boundModel },
      }).pipe(
        Effect.updateService(ProviderHost.ProviderHost, (host) => ({
          ...host,
          shouldRunBackgroundWork: () => Effect.sync(watched),
        })),
        Effect.provide(
          Layer.mergeAll(
            TestProviderHost.layer().pipe(Layer.provideMerge(NodeServices.layer)),
            Layer.succeed(HttpClient.HttpClient, httpClient),
          ),
        ),
      );
      /** Whether the instance finds a server for `model` and sends it something. */
      const reaches = (model: string) =>
        driver.textGeneration
          .generateThreadTitle({
            cwd: process.cwd(),
            message: "Printer on fire",
            modelSelection: { instanceId, model },
          })
          .pipe(Effect.exit, Effect.map(Exit.isSuccess));
      return { driver, sent, reaches };
    });

  it.effect("carries only explicit Labs vision flags to the bound agent's model", () =>
    Effect.gen(function* () {
      const endpointId = "ep_5555555555555555";
      const list = "http://127.0.0.1:47600/published/v1/endpoints";
      let published = makeSoundLabsDescriptor({ endpointId, vision: true });
      const { driver } = yield* bind(list, endpointId, () => Response.json([published]));
      for (const [index, vision] of [true, false, null].entries()) {
        published = makeSoundLabsDescriptor({ endpointId, vision, revision: index + 1 });
        const { models } = yield* driver.snapshot.refresh;
        expect(models).toHaveLength(1);
        expect(models[0]?.slug).toBe(endpointId);
        if (vision === null) expect(models[0]).not.toHaveProperty("acceptsImages");
        else expect(models[0]?.acceptsImages).toBe(vision);
      }
    }).pipe(Effect.scoped),
  );

  it.effect("keeps the agent's one model, follows its new address, and says when it stops", () =>
    Effect.gen(function* () {
      const endpoint = "ep_5555555555555555";
      const other = makeSoundLabsDescriptor({ endpointId: "ep_2222222222222222", alias: "other" });
      const tickets = (revision: number) =>
        makeSoundLabsDescriptor({ endpointId: endpoint, alias: "tickets", revision });
      let published = [other, tickets(1)];
      const list = "http://127.0.0.1:47600/published/v1/endpoints";
      const { driver, sent, reaches } = yield* bind(list, endpoint, (url) =>
        url === list ? Response.json(published) : undefined,
      );
      // Never empty, not even before the first look: a chat with the agent has nothing to choose.
      expect((yield* driver.snapshot.getSnapshot).models).toEqual([
        expect.objectContaining({ slug: endpoint, isDefault: true }),
      ]);

      const running = yield* driver.snapshot.refresh;
      expect(running).toMatchObject({ status: "ready", labsCatalogVerified: true });
      // Under the name Nabla binds the agent to, which a new address does not change.
      expect(running.models).toEqual([
        expect.objectContaining({ slug: endpoint, isDefault: true }),
      ]);
      expect(running.models[0]?.name).toContain("tickets");
      expect(running.reconnectNeededModels).toBeUndefined();

      // Labs restarted the model at a new address; the thread still names the old one.
      published = [other, tickets(2)];
      yield* TestClock.adjust("6 seconds");
      expect(yield* reaches(`labs:${endpoint}@r1`)).toBe(true);
      expect(yield* reaches(endpoint)).toBe(true);
      const address = `http://127.0.0.1:47600/serve/${endpoint}@r2/v1/chat/completions`;
      expect(sent.splice(0)).toEqual([
        { url: address, model: "tickets@r2" },
        { url: address, model: "tickets@r2" },
      ]);

      const { models } = yield* driver.snapshot.getSnapshot;
      published = [other];
      expect(yield* driver.snapshot.refresh).toMatchObject({
        status: "error",
        message: "Its model isn't running.",
        models,
      });
      expect(yield* reaches(endpoint)).toBe(false);
      expect(sent).toEqual([]);

      published = [other, tickets(3)];
      expect(yield* reaches(endpoint)).toBe(true);
    }).pipe(Effect.scoped),
  );

  it.effect("looks for a stopped model again within seconds, and only while someone watches", () =>
    Effect.gen(function* () {
      const endpoint = "ep_5555555555555555";
      const list = "http://127.0.0.1:47600/published/v1/endpoints";
      let published: ReadonlyArray<unknown> = [];
      let asked = 0;
      let watched = false;
      const { driver } = yield* bind(
        list,
        endpoint,
        (url) => {
          if (url !== list) return undefined;
          asked += 1;
          return Response.json(published);
        },
        () => watched,
      );
      expect(yield* driver.snapshot.refresh).toMatchObject({ status: "error" });
      const ready = yield* driver.snapshot.streamChanges.pipe(
        Stream.filter((snapshot) => snapshot.status === "ready"),
        Stream.runHead,
        Effect.forkScoped,
      );
      const before = asked;
      yield* TestClock.adjust("30 seconds");
      expect(asked).toBe(before);

      watched = true;
      published = [makeSoundLabsDescriptor({ endpointId: endpoint, alias: "tickets" })];
      yield* TestClock.adjust("10 seconds");
      yield* Fiber.join(ready);
      expect(asked).toBe(before + 1);
      // A running model is looked at every minute, like any provider.
      yield* TestClock.adjust("10 seconds");
      expect(asked).toBe(before + 1);
    }).pipe(Effect.scoped),
  );

  it.live("lets an open chat go on with the model the agent has now", () =>
    Effect.gen(function* () {
      const list = "http://127.0.0.1:47600/published/v1/endpoints";
      const before = "ep_1111111111111111";
      const now = "ep_2222222222222222";
      const asked: string[] = [];
      const server = (url: string) => {
        if (url === list) {
          return Response.json([
            makeSoundLabsDescriptor({ endpointId: before }),
            makeSoundLabsDescriptor({ endpointId: now }),
          ]);
        }
        asked.push(url);
        const chunk = { choices: [{ delta: { content: "Hello." }, finish_reason: "stop" }] };
        return new Response(`data: ${JSON.stringify(chunk)}\n\ndata: [DONE]\n\n`, {
          headers: { "content-type": "text/event-stream" },
        });
      };
      const { driver } = yield* bind(list, before, server);
      const runtimePolicy = {
        runtimeMode: "approval-required" as const,
        interactionMode: "default" as const,
        cwd: null,
      };
      const opened = {
        threadId: ThreadId.make("thread-1"),
        modelSelection: { instanceId, model: before },
        runtimePolicy,
      };
      const session = yield* driver.orchestrationAdapter.openSession({
        ...opened,
        providerSessionId: ProviderSessionId.make("session-1"),
      });
      /** The first message of a new chat in that session, on `model`; gives how its turn ended. */
      const say = Effect.fn(function* (name: string, model: string) {
        const threadId = ThreadId.make(name);
        const modelSelection = { instanceId, model };
        const providerThread = yield* session.ensureThread({
          threadId,
          modelSelection,
          runtimePolicy,
        });
        const at = yield* DateTime.now;
        const ended = yield* session.events.pipe(
          Stream.filter((event) => event.type === "turn.terminal"),
          Stream.runHead,
          Effect.forkScoped,
        );
        yield* Effect.yieldNow;
        yield* session.startTurn({
          appThread: {
            id: threadId,
            projectId: ProjectId.make("project-1"),
            title: name,
            providerInstanceId: instanceId,
            modelSelection,
            runtimeMode: "approval-required",
            interactionMode: "default",
            branch: null,
            worktreePath: null,
            activeProviderThreadId: providerThread.id,
            lineage: { parentThreadId: null, relationshipToParent: null, rootThreadId: threadId },
            forkedFrom: null,
            createdAt: at,
            updatedAt: at,
            archivedAt: null,
            lastVisitedAt: null,
            deletedAt: null,
            settledOverride: null,
            settledAt: null,
            createdBy: "user",
            creationSource: "web",
          },
          threadId,
          runId: RunId.make(`run-${name}`),
          runOrdinal: 1,
          providerTurnOrdinal: 1,
          attemptId: RunAttemptId.make(`attempt-${name}`),
          rootNodeId: NodeId.make(`node-${name}`),
          providerThread,
          message: {
            messageId: MessageId.make(`message-${name}`),
            text: "Hi",
            attachments: [],
            createdBy: "user",
            creationSource: "web",
          },
          modelSelection,
          runtimePolicy,
        });
        return Option.getOrThrow(yield* Fiber.join(ended));
      });
      expect(yield* say("thread-1", before)).toMatchObject({ status: "completed" });

      // The person gives the agent another model: its instance is built again, the session stays.
      yield* bind(list, now, server);
      expect(yield* say("thread-2", now)).toMatchObject({ status: "completed" });
      expect(asked).toEqual([
        `http://127.0.0.1:47600/serve/${before}@r7/v1/chat/completions`,
        `http://127.0.0.1:47600/serve/${now}@r7/v1/chat/completions`,
      ]);
    }).pipe(Effect.scoped),
  );

  it.live("asks Ollama about the agent's model alone", () =>
    Effect.gen(function* () {
      const asked: Array<unknown> = [];
      const { driver, sent, reaches } = yield* bind(
        "http://127.0.0.1:11434/v1",
        "writer",
        (url, init) => {
          if (url === "http://127.0.0.1:11434/api/tags") {
            return Response.json({
              models: [{ name: "llama3:70b" }, { name: "writer:latest" }, { name: "writer:4b" }],
            });
          }
          if (url === "http://127.0.0.1:11434/api/show") {
            asked.push(JSON.parse(String(init?.body)));
            return Response.json({ capabilities: ["completion", "tools"] });
          }
          return undefined;
        },
      );
      const snapshot = yield* driver.snapshot.refresh;
      // Under the name the agent is bound to, the only one Nabla lets it run.
      expect(snapshot.models.map((model) => model.slug)).toEqual(["writer"]);
      expect([...new Set(asked.map((body) => JSON.stringify(body)))]).toEqual([
        '{"name":"writer:latest"}',
      ]);
      expect(yield* reaches("writer")).toBe(true);
      expect(yield* reaches("writer:4b")).toBe(false);
      expect(sent).toEqual([
        { url: "http://127.0.0.1:11434/v1/chat/completions", model: "writer:latest" },
      ]);
    }).pipe(Effect.scoped),
  );

  // LM Studio and llama.cpp answer any name with the model they have loaded.
  it.live("sends nothing to a server that has another model loaded", () =>
    Effect.gen(function* () {
      const { driver, sent, reaches } = yield* bind("http://127.0.0.1:1234/v1", "writer", (url) =>
        url === "http://127.0.0.1:1234/v1/models"
          ? Response.json({ data: [{ id: "someone-elses-model" }] })
          : undefined,
      );
      expect(yield* driver.snapshot.refresh).toMatchObject({
        status: "error",
        models: [{ slug: "writer" }],
      });
      expect(yield* reaches("writer")).toBe(false);
      expect(sent).toEqual([]);
    }).pipe(Effect.scoped),
  );
});

/** A loopback HTTP server that records the request targets it receives, closed with its scope. */
const recordingServer = (reply: (url: string, response: NodeHttp.ServerResponse) => void) =>
  Effect.acquireRelease(
    Effect.promise(async () => {
      const hits: Array<string> = [];
      const server = NodeHttp.createServer((request, response) => {
        hits.push(request.url ?? "");
        request.resume();
        reply(request.url ?? "", response);
      });
      await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
      const { port } = server.address() as NodeNet.AddressInfo;
      return { url: `http://127.0.0.1:${port}`, hits, server };
    }),
    ({ server }) =>
      Effect.promise(
        () =>
          new Promise<void>((resolve) => {
            server.closeAllConnections();
            server.close(() => resolve());
          }),
      ),
  );

describe("loopback model requests and an env proxy", () => {
  it.live("reach the loopback server directly while other requests go through the proxy", () =>
    Effect.gen(function* () {
      const model = yield* recordingServer((url, response) => {
        if (url.endsWith("/models")) {
          response.writeHead(200, { "content-type": "application/json" });
          response.end(JSON.stringify({ data: [{ id: "local-chat-model" }] }));
          return;
        }
        response.writeHead(500).end();
      });
      const proxy = yield* recordingServer((_url, response) => {
        response.writeHead(502).end();
      });
      // What --use-env-proxy / NODE_USE_ENV_PROXY installs when HTTP_PROXY names a proxy.
      yield* Effect.acquireRelease(
        Effect.sync(() => {
          const previous = Undici.getGlobalDispatcher();
          Undici.setGlobalDispatcher(
            new Undici.EnvHttpProxyAgent({
              httpProxy: proxy.url,
              httpsProxy: proxy.url,
              noProxy: "",
            }),
          );
          return previous;
        }),
        (previous) => Effect.sync(() => Undici.setGlobalDispatcher(previous)),
      );

      // The proxy is live: a plain fetch to the same loopback server goes through it.
      yield* HttpClient.get(`${model.url}/v1/models`).pipe(
        Effect.provide(FetchHttpClient.layer),
        Effect.ignore,
      );
      expect(proxy.hits).toEqual([`${model.url}/v1/models`]);

      yield* Effect.promise(() =>
        discoverLocalChatModels({ serverKind: "lmstudio", baseUrl: `${model.url}/v1`, apiKey: "" }),
      );
      yield* Effect.promise(() =>
        streamChatCompletionRound({
          baseUrl: `${model.url}/v1`,
          apiKey: "",
          model: "local-chat-model",
          messages: [{ role: "user", content: "hi" }],
          tools: [],
          signal: new AbortController().signal,
          onContentDelta: async () => {},
          onReasoningDelta: async () => {},
        }).catch(() => undefined),
      );
      yield* TEXT_GENERATOR_DRIVERS.openaiCompatible
        .listModels({ baseUrl: `${model.url}/v1`, apiKey: "", label: "Local" })
        .pipe(Effect.provide(FetchHttpClient.layer), Effect.ignore);

      expect(proxy.hits).toHaveLength(1);
      expect(model.hits).toEqual(expect.arrayContaining(["/v1/models", "/v1/chat/completions"]));
      expect(model.hits.filter((hit) => hit === "/v1/models").length).toBeGreaterThanOrEqual(2);
    }).pipe(Effect.scoped),
  );
});
