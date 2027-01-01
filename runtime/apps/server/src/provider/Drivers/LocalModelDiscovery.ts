// @effect-diagnostics globalFetch:off -- Loopback HTTP discovery uses fetch directly for unit-test stubbing.
// @effect-diagnostics globalTimers:off -- Discovery abort timeout runs in a plain async fetch helper.
import type {
  LocalModelServerKind,
  ServerProvider,
  ServerProviderKeyOwner,
  ServerProviderModel,
} from "@nabla-engine/contracts";
import {
  buildLabsPublishUrl,
  createModelCapabilities,
  extractLabsEndpointId,
  hasExplicitNonLabsServerPrefix,
  isLabsListedModel,
  isLabsModelKey,
  isLabsRevisionModelName,
  isLabsServerConfig,
} from "@nabla-engine/shared/model";

import { inspectLabsEndpointList } from "../../nabla/labsEndpointJudge.ts";
import { directFetchInit } from "../../outboundHttp.ts";

export type LocalModelRole =
  | "agent"
  | "utility_text"
  | "embedding"
  | "stt"
  | "ocr_parsing"
  | "vision"
  | "other";

export interface LocalModelEndpointInfo {
  readonly slug: string;
  readonly modelId: string;
  readonly displayName: string;
  readonly baseUrl: string;
  readonly serverKind: Exclude<LocalModelServerKind, "auto">;
  readonly serverLabel: string;
  readonly role: LocalModelRole;
  readonly agentCapable: boolean;
  readonly capabilities: ReadonlyArray<string>;
  readonly supportsTools: boolean;
  readonly supportsThinking: boolean;
  readonly supportsVision?: boolean;
  readonly contextLength?: number;
  /** Labs runs it on another computer. Its address is on this one all the same. */
  readonly elsewhere?: boolean;
  readonly endpointId?: string;
  readonly revision?: number;
  /** Saved names without an endpoint id that mean this Labs endpoint; only its own when absent. */
  readonly savedNames?: ReadonlyArray<string>;
}

/**
 * Whether what this model is told stays on this computer. Ollama lists the models it runs in its
 * cloud next to its own, and Labs the ones on other computers.
 */
export const runsOnThisComputer = (endpoint: LocalModelEndpointInfo): boolean =>
  endpoint.serverKind === "labs"
    ? endpoint.elsewhere === false
    : !/cloud(?:@.*)?$/u.test(endpoint.modelId);

const LABS_SELECTION_PREFIX = "labs:";
const LEGACY_LABS_SUFFIX = "@labs";
const LABS_ENDPOINT_ID_RE = /^ep_[0-9a-f]{16}$/i;
const LABS_ENDPOINT_REF_RE = /^ep_[0-9a-f]{16}@r[1-9][0-9]{0,8}$/i;

const isReservedLabsSlug = (value: string): boolean =>
  value.trim().toLowerCase().startsWith(LABS_SELECTION_PREFIX);

const hasLegacyLabsSuffix = (value: string): boolean =>
  value.trim().toLowerCase().endsWith(LEGACY_LABS_SUFFIX);

const isLabsEndpointRefOrId = (value: string): boolean => {
  const trimmed = value.trim();
  return LABS_ENDPOINT_REF_RE.test(trimmed) || LABS_ENDPOINT_ID_RE.test(trimmed);
};

/** Selection keys reserved for Nabla Labs so generic servers cannot claim or hijack them. */
const isReservedLabsKey = (value: string): boolean =>
  isReservedLabsSlug(value) || hasLegacyLabsSuffix(value) || isLabsEndpointRefOrId(value);

const labsNameOf = (key: string): string =>
  hasLegacyLabsSuffix(key) ? key.slice(0, -LEGACY_LABS_SUFFIX.length) : key;

/** The endpoint an earlier check listed a saved Labs name for, under its bare or `@labs` key. */
export function savedLabsEndpointOf(
  keyOwners: ReadonlyMap<string, ServerProviderKeyOwner> | undefined,
  key: string,
): string | undefined {
  const name = labsNameOf(key.trim()).toLowerCase();
  return (
    keyOwners?.get(name)?.endpointId ?? keyOwners?.get(`${name}${LEGACY_LABS_SUFFIX}`)?.endpointId
  );
}

/** Canonical Chat selection key for a published Nabla Labs endpoint (`labs:<endpoint_id>@r<revision>`). */
export function labsModelSelectionSlug(endpointId: string, revision: number): string {
  return `${LABS_SELECTION_PREFIX}${endpointId}@r${revision}`;
}

/** Whose each saved key is. What answers now cannot tell, because that server may be down. */
export function readSavedKeyOwners(
  listing: Pick<ServerProvider, "models" | "auth" | "message" | "localKeyOwners">,
): ReadonlyMap<string, ServerProviderKeyOwner> {
  if (listing.localKeyOwners) return new Map(Object.entries(listing.localKeyOwners));
  const owners = new Map<string, ServerProviderKeyOwner>();
  const labelled = (labels: ReadonlyArray<string | undefined>) =>
    GENERIC_SERVER_KINDS.find((kind) => labels.includes(SERVER_PRESETS[kind].label));
  // An older listing tags a row with its server only if several answered. The rows of its last check
  // come first; one kept from an earlier check may be any server's, so it stays without an owner.
  const found = Number(/ · (\d+) agent /.exec(listing.message ?? "")?.[1] ?? 0);
  for (const [index, model] of listing.models.entries()) {
    if (model.isCustom) continue;
    const tags = / \(([^()]*)\)$/.exec(model.name)?.[1]?.split(" · ") ?? [];
    const owner: ServerProviderKeyOwner = isLabsListedModel(model)
      ? { serverKind: "labs", endpointId: extractLabsEndpointId(model.slug) ?? undefined }
      : { serverKind: labelled(index < found ? [...tags, listing.auth.label] : tags) };
    for (const key of [model.slug, ...(model.aliases ?? [])]) owners.set(key.toLowerCase(), owner);
  }
  return owners;
}

/** Resolves a selection key to the one server it names; a key no server lists never crosses to another. */
export function resolveLocalModelEndpoint(
  endpointsBySlug: ReadonlyMap<string, LocalModelEndpointInfo>,
  modelSlug: string,
): {
  readonly endpoint: LocalModelEndpointInfo | undefined;
  readonly allowCustomUrlFallback: boolean;
} {
  const trimmed = modelSlug.trim();
  if (trimmed === "default" || !trimmed) {
    return { endpoint: endpointsBySlug.values().next().value, allowCustomUrlFallback: false };
  }

  if (isReservedLabsSlug(trimmed)) {
    const directLabs = endpointsBySlug.get(trimmed);
    return {
      endpoint: directLabs?.serverKind === "labs" ? directLabs : undefined,
      allowCustomUrlFallback: false,
    };
  }

  const entries = [...new Set(endpointsBySlug.values())];

  if (hasLegacyLabsSuffix(trimmed)) {
    const legacyModelId = trimmed.slice(0, -LEGACY_LABS_SUFFIX.length);
    if (!legacyModelId) return { endpoint: undefined, allowCustomUrlFallback: false };
    const matches = entries.filter(
      (entry) =>
        entry.serverKind === "labs" &&
        (entry.savedNames ?? [entry.modelId]).includes(legacyModelId),
    );
    return {
      endpoint: matches.length === 1 ? matches[0] : undefined,
      allowCustomUrlFallback: false,
    };
  }

  if (isLabsEndpointRefOrId(trimmed)) {
    const byRefOrId = LABS_ENDPOINT_REF_RE.test(trimmed)
      ? entries.filter(
          (entry) =>
            entry.serverKind === "labs" &&
            entry.endpointId !== undefined &&
            entry.revision !== undefined &&
            `${entry.endpointId}@r${entry.revision}` === trimmed,
        )
      : entries.filter((entry) => entry.serverKind === "labs" && entry.endpointId === trimmed);
    if (byRefOrId.length !== 1) {
      return { endpoint: undefined, allowCustomUrlFallback: false };
    }
    const candidate = byRefOrId[0]!;
    const trimmedLower = trimmed.toLowerCase();
    const collidesWithOtherLabsModelName = entries.some(
      (entry) =>
        entry.serverKind === "labs" &&
        entry.slug !== candidate.slug &&
        entry.modelId.toLowerCase() === trimmedLower,
    );
    return {
      endpoint: collidesWithOtherLabsModelName ? undefined : candidate,
      allowCustomUrlFallback: false,
    };
  }

  if (hasExplicitNonLabsServerPrefix(trimmed)) {
    const directPrefixed = endpointsBySlug.get(trimmed);
    return {
      endpoint: directPrefixed && directPrefixed.serverKind !== "labs" ? directPrefixed : undefined,
      allowCustomUrlFallback: false,
    };
  }

  const direct = endpointsBySlug.get(trimmed);
  return {
    endpoint: direct,
    allowCustomUrlFallback: !direct && !entries.some((entry) => entry.modelId === trimmed),
  };
}

export interface LocalModelReconnectEntry {
  readonly id: string;
  readonly name: string;
  readonly endpointId?: string | undefined;
  readonly origin: string;
  readonly reconnectUrl?: string | undefined;
  /** Saved keys without an endpoint id that mean this endpoint. */
  readonly aliases?: ReadonlyArray<string> | undefined;
}

export interface LocalDiscoveryResult {
  readonly reachableServers: ReadonlyArray<{
    readonly kind: Exclude<LocalModelServerKind, "auto">;
    readonly label: string;
    readonly baseUrl: string;
    readonly agentCount: number;
    readonly excludedCount: number;
  }>;
  readonly models: ReadonlyArray<ServerProviderModel>;
  readonly endpointsBySlug: ReadonlyMap<string, LocalModelEndpointInfo>;
  readonly reconnectNeededLabs: ReadonlyArray<LocalModelReconnectEntry>;
  /** Whose each key is that this check listed. */
  readonly keyOwners: ReadonlyMap<string, ServerProviderKeyOwner>;
  /** True only when a live Labs `/published/v1/endpoints` list was successfully read for this probe. */
  readonly labsCatalogVerified: boolean;
  readonly excludedSpecializedCount: number;
  readonly excludedRoles: ReadonlyArray<LocalModelRole>;
  readonly validationError?: string;
}

const KNOWN_ROLES = new Set<LocalModelRole>([
  "agent",
  "utility_text",
  "embedding",
  "stt",
  "ocr_parsing",
  "vision",
  "other",
]);

const EMBED_PATTERNS = [
  "embed",
  "bge-",
  "bge_",
  "e5-",
  "e5_",
  "gte-",
  "gte_",
  "snowflake-arctic-embed",
  "mxbai-embed",
  "nomic-embed",
  "minilm",
  "rerank",
  "bge-reranker",
  "jina-reranker",
] as const;

const STT_PATTERNS = [
  "whisper",
  "faster-whisper",
  "parakeet",
  "sensevoice",
  "wav2vec",
  "hubert",
  "canary-",
  "moonshine",
  "distil-whisper",
  "asr",
] as const;

const OCR_PATTERNS = [
  "ocr",
  "docling",
  "nougat",
  "surya",
  "pix2tex",
  "trocr",
  "olmocr",
  "got-ocr",
  "dots-ocr",
  "marker-pdf",
  "layoutlm",
  "donut-",
] as const;

const VISION_ONLY_PATTERNS = [
  "clip-",
  "siglip",
  "eva-clip",
  "dino",
  "sam-",
  "sam2",
  "yolo",
  "florence",
  "stable-diffusion",
  "sdxl",
  "flux-",
  "flux.",
  "imagen",
  "kandinsky",
] as const;

const TTS_PATTERNS = [
  "kokoro",
  "piper-",
  "bark-",
  "chatterbox",
  "f5-tts",
  "xtts",
  "orpheus-tts",
  "cosyvoice",
] as const;

const UTILITY_NAME_PATTERNS = [
  "guard",
  "shield",
  "moderation",
  "classifier",
  "summarizer",
  "title-gen",
  "commit-gen",
] as const;

const SERVER_PRESETS: Readonly<
  Record<
    Exclude<LocalModelServerKind, "auto">,
    { readonly label: string; readonly baseUrl: string }
  >
> = {
  ollama: { label: "Ollama", baseUrl: "http://127.0.0.1:11434/v1" },
  lmstudio: { label: "LM Studio", baseUrl: "http://127.0.0.1:1234/v1" },
  llamacpp: { label: "llama.cpp", baseUrl: "http://127.0.0.1:8080/v1" },
  vllm: { label: "vLLM", baseUrl: "http://127.0.0.1:8000/v1" },
  labs: { label: "Nabla Labs", baseUrl: "http://127.0.0.1:47600" },
};

const GENERIC_SERVER_KINDS = ["ollama", "lmstudio", "llamacpp", "vllm"] as const;

/** llama-server listens on 9931 by default now and on 8080 in older builds. */
const LLAMACPP_URLS = [SERVER_PRESETS.llamacpp.baseUrl, "http://127.0.0.1:9931/v1"] as const;

const PARAM_BILLIONS_RE = /(\d+(?:\.\d+)?)\s*([bm])/i;

export function isLoopbackUrl(raw: string): boolean {
  const trimmed = raw.trim();
  if (!trimmed) return false;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return false;
    if (parsed.username || parsed.password) return false;
    const host = parsed.hostname.toLowerCase();
    return (
      host === "localhost" ||
      host === "::1" ||
      host === "[::1]" ||
      host === "127.0.0.1" ||
      /^127(?:\.\d{1,3}){3}$/.test(host)
    );
  } catch {
    return false;
  }
}

/** Fetch options for a model server request: a loopback one never goes through an env proxy. */
export const loopbackFetchInit = (url: string): RequestInit =>
  isLoopbackUrl(url) ? directFetchInit() : {};

function parseParamBillions(parameterSize: string | undefined): number | null {
  if (!parameterSize) return null;
  const match = PARAM_BILLIONS_RE.exec(parameterSize);
  if (!match) return null;
  const value = Number(match[1]);
  if (!Number.isFinite(value)) return null;
  return match[2]?.toLowerCase() === "m" ? value / 1000 : value;
}

export function classifyLocalModelRole(
  modelId: string,
  options?: {
    readonly capabilities?: ReadonlyArray<string>;
    readonly family?: string;
    readonly parameterSize?: string;
    readonly descriptorCaps?: Readonly<Record<string, unknown>>;
  },
): LocalModelRole {
  const desc = options?.descriptorCaps;
  if (desc) {
    const explicit = typeof desc.role === "string" ? desc.role.trim().toLowerCase() : "";
    if (KNOWN_ROLES.has(explicit as LocalModelRole)) {
      return explicit as LocalModelRole;
    }
    if (desc.embedding === true && desc.tool_calling !== true) {
      return "embedding";
    }
  }

  const caps = new Set(
    (options?.capabilities ?? []).map((c) => c.trim().toLowerCase()).filter(Boolean),
  );
  if (caps.has("embedding") && !caps.has("completion")) {
    return "embedding";
  }

  const hay = `${modelId} ${options?.family ?? ""}`.toLowerCase();
  if (EMBED_PATTERNS.some((p) => hay.includes(p))) return "embedding";
  if (STT_PATTERNS.some((p) => hay.includes(p))) return "stt";
  if (OCR_PATTERNS.some((p) => hay.includes(p))) return "ocr_parsing";
  if (VISION_ONLY_PATTERNS.some((p) => hay.includes(p))) return "vision";
  if (TTS_PATTERNS.some((p) => hay.includes(p))) return "other";

  if (caps.size > 0) {
    if (caps.has("tools") || caps.has("thinking")) return "agent";
    if (caps.has("completion")) {
      if (UTILITY_NAME_PATTERNS.some((p) => hay.includes(p))) return "utility_text";
      const billions = parseParamBillions(options?.parameterSize);
      if (billions !== null && billions <= 2.0) return "utility_text";
      return "agent";
    }
    if (caps.has("vision")) return "vision";
  }

  if (UTILITY_NAME_PATTERNS.some((p) => hay.includes(p))) return "utility_text";
  return "agent";
}

/** Excludes embedding, STT, OCR, vision-only, and TTS models from text generation pickers. */
export function isTextGenerationEligibleModel(
  modelId: string,
  capabilities?: ReadonlyArray<string>,
): boolean {
  const role = classifyLocalModelRole(modelId, capabilities ? { capabilities } : undefined);
  return role === "agent" || role === "utility_text";
}

async function fetchJsonWithTimeout(
  url: string,
  options: {
    readonly method?: "GET" | "POST";
    readonly body?: unknown;
    readonly apiKey?: string;
    readonly timeoutMs: number;
  },
): Promise<{ readonly ok: boolean; readonly status: number; readonly json: unknown }> {
  const res = await fetchWithTimeout(url, options, (resp) => resp.json().catch(() => null));
  return { ok: res.ok, status: res.status, json: res.value };
}

async function fetchWithTimeout<T>(
  url: string,
  options: {
    readonly method?: "GET" | "POST";
    readonly body?: unknown;
    readonly apiKey?: string;
    readonly timeoutMs: number;
  },
  read: (resp: Response) => Promise<T>,
): Promise<{ readonly ok: boolean; readonly status: number; readonly value: T | null }> {
  if (!isLoopbackUrl(url)) {
    return { ok: false, status: 0, value: null };
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), options.timeoutMs);
  try {
    const headers: Record<string, string> = {};
    if (options.apiKey) headers.Authorization = `Bearer ${options.apiKey}`;
    if (options.body !== undefined) headers["Content-Type"] = "application/json";
    const resp = await fetch(url, {
      ...loopbackFetchInit(url),
      method: options.method ?? "GET",
      headers,
      ...(options.body !== undefined ? { body: JSON.stringify(options.body) } : {}),
      redirect: "error",
      signal: controller.signal,
    });
    if (!resp.ok) return { ok: false, status: resp.status, value: null };
    return { ok: true, status: resp.status, value: await read(resp) };
  } catch {
    return { ok: false, status: 0, value: null };
  } finally {
    clearTimeout(timer);
  }
}

/**
 * The saved API key goes only to the server at the origin of the custom URL it was saved with.
 * Auto-discovered and preset servers never receive it, whatever is listening on their port.
 */
export function apiKeyForEndpoint(endpointUrl: string, configuredBaseUrl: string, apiKey: string) {
  if (!apiKey || !configuredBaseUrl.trim()) return "";
  return normalizeOrigin(endpointUrl) === normalizeOrigin(configuredBaseUrl) ? apiKey : "";
}

function normalizeOllamaRoot(baseUrl: string): string {
  const trimmed = baseUrl.trim().replace(/\/+$/, "");
  return trimmed.endsWith("/v1") ? trimmed.slice(0, -3) : trimmed;
}

function normalizeOrigin(baseUrl: string): string {
  try {
    const u = new URL(baseUrl.trim());
    return `${u.protocol}//${u.host}`;
  } catch {
    return baseUrl.trim().replace(/\/+$/, "");
  }
}

function extractContextLength(modelInfo: unknown): number | undefined {
  if (!modelInfo || typeof modelInfo !== "object" || Array.isArray(modelInfo)) return undefined;
  for (const [k, v] of Object.entries(modelInfo as Record<string, unknown>)) {
    if (k.endsWith(".context_length") && typeof v === "number" && Number.isInteger(v) && v > 0) {
      return v;
    }
  }
  return undefined;
}

async function probeOllamaServer(
  baseUrl: string,
  apiKey: string,
  timeoutMs: number,
  onlyModel = "",
): Promise<{
  readonly reachable: boolean;
  readonly models: ReadonlyArray<LocalModelEndpointInfo>;
}> {
  const root = normalizeOllamaRoot(baseUrl);
  const v1 = `${root}/v1`;
  const tags = await fetchJsonWithTimeout(`${root}/api/tags`, { apiKey, timeoutMs });
  if (
    !tags.ok ||
    !tags.json ||
    typeof tags.json !== "object" ||
    !Array.isArray((tags.json as Record<string, unknown>).models)
  ) {
    return { reachable: false, models: [] };
  }
  const listed = (tags.json as { readonly models: ReadonlyArray<Record<string, unknown>> }).models;
  // Each model's details are a request of their own, so an instance bound to one asks for that one.
  const rows = onlyModel
    ? listed.filter((row) => [onlyModel, `${onlyModel}:latest`].includes(String(row?.name ?? "")))
    : listed;
  const models: LocalModelEndpointInfo[] = [];
  for (const [index, row] of rows.entries()) {
    const modelId = String(row?.name ?? row?.model ?? "").trim();
    if (!modelId) continue;
    const details =
      row?.details && typeof row.details === "object"
        ? (row.details as Record<string, unknown>)
        : {};
    let family = typeof details.family === "string" ? details.family : undefined;
    let parameterSize =
      typeof details.parameter_size === "string" ? details.parameter_size : undefined;
    let capabilities: string[] = [];
    let contextLength: number | undefined;
    if (index < 24) {
      const show = await fetchJsonWithTimeout(`${root}/api/show`, {
        method: "POST",
        body: { name: modelId },
        apiKey,
        timeoutMs: Math.min(timeoutMs, 1500),
      });
      if (show.ok && show.json && typeof show.json === "object") {
        const doc = show.json as Record<string, unknown>;
        if (Array.isArray(doc.capabilities)) {
          capabilities = doc.capabilities.filter((c): c is string => typeof c === "string");
        }
        const showDetails =
          doc.details && typeof doc.details === "object"
            ? (doc.details as Record<string, unknown>)
            : {};
        if (typeof showDetails.family === "string") family = showDetails.family;
        if (typeof showDetails.parameter_size === "string") {
          parameterSize = showDetails.parameter_size;
        }
        contextLength = extractContextLength(doc.model_info);
      }
    }
    const role = classifyLocalModelRole(modelId, {
      capabilities,
      ...(family !== undefined ? { family } : {}),
      ...(parameterSize !== undefined ? { parameterSize } : {}),
    });
    const capsLower = capabilities.map((c) => c.toLowerCase());
    models.push({
      slug: modelId,
      modelId,
      displayName: modelId,
      baseUrl: v1,
      serverKind: "ollama",
      serverLabel: "Ollama",
      role,
      agentCapable: role === "agent",
      capabilities: capsLower,
      supportsTools: capsLower.includes("tools"),
      supportsThinking: capsLower.includes("thinking"),
      ...(capsLower.length > 0 ? { supportsVision: capsLower.includes("vision") } : {}),
      ...(contextLength === undefined ? {} : { contextLength }),
    });
  }
  return { reachable: true, models };
}

async function probeOpenAICompatServer(
  baseUrl: string,
  serverKind: Exclude<LocalModelServerKind, "auto" | "ollama" | "labs">,
  apiKey: string,
  timeoutMs: number,
  requireOpenAIListShape: boolean,
): Promise<{
  readonly reachable: boolean;
  readonly models: ReadonlyArray<LocalModelEndpointInfo>;
}> {
  const cleanUrl = baseUrl.trim().replace(/\/+$/, "");
  const res = await fetchJsonWithTimeout(`${cleanUrl}/models`, { apiKey, timeoutMs });
  if (!res.ok || !res.json) return { reachable: false, models: [] };
  const obj = res.json as Record<string, unknown>;
  if (requireOpenAIListShape) {
    // Port :8000 is also Nabla Backend; only accept an OpenAI /v1/models list envelope.
    if (typeof obj !== "object" || obj.object !== "list" || !Array.isArray(obj.data)) {
      return { reachable: false, models: [] };
    }
  }
  const rows = Array.isArray(obj.data) ? obj.data : Array.isArray(res.json) ? res.json : null;
  if (!rows) return { reachable: false, models: [] };
  const label = SERVER_PRESETS[serverKind].label;
  const seen = new Set<string>();
  const models: LocalModelEndpointInfo[] = [];
  for (const raw of rows) {
    if (!raw || typeof raw !== "object") continue;
    const row = raw as Record<string, unknown>;
    const modelId = typeof row.id === "string" ? row.id.trim() : "";
    if (!modelId || seen.has(modelId)) continue;
    seen.add(modelId);
    const caps = Array.isArray(row.capabilities)
      ? row.capabilities
          .filter((c): c is string => typeof c === "string")
          .map((c) => c.toLowerCase())
      : [];
    const role = classifyLocalModelRole(modelId, { capabilities: caps });
    // OpenAI-compatible servers rarely return tool capability in /v1/models; assume tool calling works unless specialized.
    const supportsTools = caps.length > 0 ? caps.includes("tools") : role === "agent";
    models.push({
      slug: modelId,
      modelId,
      displayName: modelId,
      baseUrl: cleanUrl,
      serverKind,
      serverLabel: label,
      role,
      agentCapable: role === "agent",
      capabilities: caps.length > 0 ? caps : role === "agent" ? ["completion"] : [],
      supportsTools,
      supportsThinking: caps.includes("thinking"),
      // These servers share no words for it, so a list without "vision" is no refusal.
      ...(caps.includes("vision") ? { supportsVision: true } : {}),
      ...(typeof row.max_model_len === "number" && row.max_model_len > 0
        ? { contextLength: row.max_model_len }
        : {}),
    });
  }
  return { reachable: true, models };
}

async function probeLlamaCppServer(timeoutMs: number) {
  const answers = await Promise.all(
    LLAMACPP_URLS.map(async (baseUrl) => ({
      baseUrl,
      ...(await probeOpenAICompatServer(baseUrl, "llamacpp", "", timeoutMs, false)),
    })),
  );
  return answers.find((answer) => answer.reachable) ?? answers[0]!;
}

interface LabsReconnectProbe extends LocalModelReconnectEntry {
  readonly modelName: string | undefined;
}

async function probeLabsServer(
  baseUrl: string,
  timeoutMs: number,
): Promise<{
  readonly reachable: boolean;
  readonly models: ReadonlyArray<LocalModelEndpointInfo>;
  readonly reconnectNeeded: ReadonlyArray<LabsReconnectProbe>;
}> {
  const origin = normalizeOrigin(baseUrl);
  const res = await fetchWithTimeout(
    `${origin}/published/v1/endpoints`,
    { timeoutMs },
    async (resp) => new Uint8Array(await resp.arrayBuffer()),
  );
  const entries = res.ok && res.value ? inspectLabsEndpointList(res.value, origin) : null;
  if (!entries) return { reachable: false, models: [], reconnectNeeded: [] };
  const seen = new Set<string>();
  const models: LocalModelEndpointInfo[] = [];
  const reconnectNeeded: LabsReconnectProbe[] = [];
  // Only endpoints that pass Core's verdict are offered; failing entries stay surfaced for reconnect
  // without ever becoming active or selectable until republished.
  const verifiedPublishUrl = buildLabsPublishUrl(origin);
  for (const [index, entry] of entries.entries()) {
    const { endpoint, reasons, displayLabel, endpointIdHint } = entry;
    if (!endpoint || reasons.length > 0) {
      reconnectNeeded.push({
        id: endpointIdHint
          ? `labs-reconnect:${endpointIdHint}`
          : `labs-reconnect:${origin}:${index}`,
        name: displayLabel,
        ...(endpointIdHint !== undefined ? { endpointId: endpointIdHint } : {}),
        origin,
        ...(verifiedPublishUrl !== undefined ? { reconnectUrl: verifiedPublishUrl } : {}),
        modelName: entry.modelNameHint,
      });
      continue;
    }
    const slug = labsModelSelectionSlug(endpoint.endpointId, endpoint.revision);
    if (seen.has(slug)) continue;
    seen.add(slug);
    const caps = ["completion"];
    if (endpoint.toolCalling === "native") caps.push("tools");
    if (endpoint.thinking) caps.push("thinking");
    if (endpoint.vision) caps.push("vision");
    if (endpoint.embedding) caps.push("embedding");
    // The person chose this model as an agent in Labs, which calls every model without tools
    // `utility_text`, whatever its size. As an agent it only talks.
    const talks = endpoint.use?.kind === "agent" && endpoint.role === "utility_text";
    const role = classifyLocalModelRole(endpoint.modelName, {
      capabilities: caps,
      descriptorCaps: {
        ...(endpoint.role !== null ? { role: talks ? "agent" : endpoint.role } : {}),
        ...(endpoint.embedding !== null ? { embedding: endpoint.embedding } : {}),
        tool_calling: endpoint.toolCalling === "native",
      },
    });
    models.push({
      slug,
      modelId: endpoint.modelName,
      displayName: displayLabel,
      endpointId: endpoint.endpointId,
      revision: endpoint.revision,
      baseUrl: endpoint.baseUrl,
      serverKind: "labs",
      serverLabel: "Nabla Labs",
      role,
      agentCapable: role === "agent",
      capabilities: caps,
      supportsTools: endpoint.toolCalling === "native",
      supportsThinking: endpoint.thinking,
      ...(endpoint.vision === null ? {} : { supportsVision: endpoint.vision }),
      contextLength: endpoint.context,
      elsewhere: endpoint.elsewhere,
    });
  }
  return { reachable: true, models, reconnectNeeded };
}

function modelCapabilitiesFor(info: LocalModelEndpointInfo) {
  if (!info.supportsThinking) {
    return createModelCapabilities({ optionDescriptors: [] });
  }
  return createModelCapabilities({
    optionDescriptors: [
      {
        id: "reasoning_effort",
        label: "Reasoning effort",
        description: "Controls thinking depth for local reasoning models.",
        type: "select",
        role: "reasoning",
        options: [
          { id: "none", label: "Off" },
          { id: "low", label: "Low" },
          { id: "medium", label: "Medium", isDefault: true },
          { id: "high", label: "High" },
        ],
      },
    ],
  });
}

export async function discoverLocalChatModels(input: {
  readonly serverKind: LocalModelServerKind;
  readonly baseUrl: string;
  readonly apiKey: string;
  readonly timeoutMs?: number;
  readonly keyOwners?: ReadonlyMap<string, ServerProviderKeyOwner>;
  /** Saved Labs entries that name no endpoint, so each may mean one of its own. */
  readonly savedLabsKeys?: ReadonlyArray<string>;
  /** The one model the instance runs, when it is bound to one. */
  readonly onlyModel?: string;
}): Promise<LocalDiscoveryResult> {
  const timeoutMs = input.timeoutMs ?? 2000;
  const override = input.baseUrl.trim();
  if (override && !isLoopbackUrl(override)) {
    return {
      reachableServers: [],
      models: [],
      reconnectNeededLabs: [],
      keyOwners: new Map(),
      labsCatalogVerified: false,
      endpointsBySlug: new Map(),
      excludedSpecializedCount: 0,
      excludedRoles: [],
      validationError:
        "Local Models only connects to loopback URLs (127.0.0.1 / localhost). Use Custom endpoint for remote LAN or Tailnet servers.",
    };
  }

  const probes: Array<
    Promise<{
      readonly kind: Exclude<LocalModelServerKind, "auto">;
      readonly label: string;
      readonly baseUrl: string;
      readonly reachable: boolean;
      readonly models: ReadonlyArray<LocalModelEndpointInfo>;
      readonly reconnectNeeded?: ReadonlyArray<LabsReconnectProbe>;
    }>
  > = [];

  if (override) {
    const kind: Exclude<LocalModelServerKind, "auto"> =
      input.serverKind === "auto"
        ? isLabsServerConfig("auto", override)
          ? "labs"
          : override.includes(":11434")
            ? "ollama"
            : override.includes(":1234")
              ? "lmstudio"
              : override.includes(":8080") || override.includes(":9931")
                ? "llamacpp"
                : "vllm"
        : input.serverKind;
    probes.push(
      (async () => {
        if (kind === "labs") {
          const res = await probeLabsServer(override, timeoutMs);
          return { kind, label: "Nabla Labs", baseUrl: override, ...res };
        }
        if (kind === "ollama") {
          const ollamaRes = await probeOllamaServer(
            override,
            input.apiKey,
            timeoutMs,
            input.onlyModel,
          );
          if (ollamaRes.reachable) {
            return { kind, label: "Ollama", baseUrl: override, ...ollamaRes };
          }
        }
        const compatKind = kind === "ollama" ? "llamacpp" : kind;
        const port = (() => {
          try {
            return new URL(override).port;
          } catch {
            return "";
          }
        })();
        const res = await probeOpenAICompatServer(
          override,
          compatKind,
          input.apiKey,
          timeoutMs,
          port === "8000",
        );
        return { kind, label: SERVER_PRESETS[kind].label, baseUrl: override, ...res };
      })(),
    );
  } else if (input.serverKind === "auto") {
    probes.push(
      probeOllamaServer(SERVER_PRESETS.ollama.baseUrl, "", timeoutMs).then((r) => ({
        kind: "ollama" as const,
        label: SERVER_PRESETS.ollama.label,
        baseUrl: SERVER_PRESETS.ollama.baseUrl,
        ...r,
      })),
      probeOpenAICompatServer(
        SERVER_PRESETS.lmstudio.baseUrl,
        "lmstudio",
        "",
        timeoutMs,
        false,
      ).then((r) => ({
        kind: "lmstudio" as const,
        label: SERVER_PRESETS.lmstudio.label,
        baseUrl: SERVER_PRESETS.lmstudio.baseUrl,
        ...r,
      })),
      probeLlamaCppServer(timeoutMs).then((r) => ({
        kind: "llamacpp" as const,
        label: SERVER_PRESETS.llamacpp.label,
        ...r,
      })),
      probeOpenAICompatServer(SERVER_PRESETS.vllm.baseUrl, "vllm", "", timeoutMs, true).then(
        (r) => ({
          kind: "vllm" as const,
          label: SERVER_PRESETS.vllm.label,
          baseUrl: SERVER_PRESETS.vllm.baseUrl,
          ...r,
        }),
      ),
      probeLabsServer(SERVER_PRESETS.labs.baseUrl, timeoutMs).then((r) => ({
        kind: "labs" as const,
        label: SERVER_PRESETS.labs.label,
        baseUrl: SERVER_PRESETS.labs.baseUrl,
        ...r,
      })),
    );
  } else {
    const preset = SERVER_PRESETS[input.serverKind];
    probes.push(
      (input.serverKind === "labs"
        ? probeLabsServer(preset.baseUrl, timeoutMs)
        : input.serverKind === "ollama"
          ? probeOllamaServer(preset.baseUrl, "", timeoutMs)
          : input.serverKind === "llamacpp"
            ? probeLlamaCppServer(timeoutMs)
            : probeOpenAICompatServer(
                preset.baseUrl,
                input.serverKind,
                "",
                timeoutMs,
                input.serverKind === "vllm",
              )
      ).then((r) => ({
        kind: input.serverKind as Exclude<LocalModelServerKind, "auto">,
        label: preset.label,
        baseUrl: preset.baseUrl,
        ...r,
      })),
    );
  }

  const settled = await Promise.all(probes);
  const reachableServers: Array<{
    readonly kind: Exclude<LocalModelServerKind, "auto">;
    readonly label: string;
    readonly baseUrl: string;
    readonly agentCount: number;
    readonly excludedCount: number;
  }> = [];
  const ownerOf = (key: string) => input.keyOwners?.get(key.toLowerCase());
  // A bare key is the instance's only server's, else the server's that last listed it.
  const ownsBareKey = (serverKind: LocalModelServerKind, key: string): boolean =>
    probes.length === 1 || ownerOf(key)?.serverKind === serverKind;
  // Another server's model under an `<alias>@r<rev>` name takes a `<server>:` prefix, never that key.
  const needsServerPrefix = (item: LocalModelEndpointInfo): boolean =>
    item.serverKind !== "labs" &&
    (isReservedLabsKey(item.slug) ||
      (isLabsModelKey(item.slug) && !ownsBareKey(item.serverKind, item.slug)));
  // A new name is the first server's that lists it; a saved one whose server is unknown is nobody's.
  const isOwnedElsewhere = (serverKind: LocalModelServerKind, key: string): boolean =>
    ownerOf(key) !== undefined && !ownsBareKey(serverKind, key);

  const labsEndpoints = settled.flatMap((result) => (result.kind === "labs" ? result.models : []));
  const failingLabs = settled.flatMap((result) => result.reconnectNeeded ?? []);
  // The endpoints a saved name may mean: the one it was listed for, else every one so named in any
  // letter case. A failing row that names no endpoint is a candidate of its own.
  const endpointsNamed = (name: string): ReadonlyArray<string | undefined> => {
    const savedFor = savedLabsEndpointOf(input.keyOwners, name);
    if (savedFor) return [savedFor];
    const isNamed = (other: string | undefined) => other?.toLowerCase() === name.toLowerCase();
    const isSaved = input.savedLabsKeys?.some((key) => isNamed(labsNameOf(key)));
    return [
      ...new Set([
        ...labsEndpoints.filter((entry) => isNamed(entry.modelId)).map((entry) => entry.endpointId),
        ...failingLabs
          .filter((entry) => isNamed(entry.modelName))
          .map((entry) => entry.endpointId ?? entry.id),
      ]),
      ...(isSaved ? [undefined] : []),
    ];
  };
  const endpointNamed = (name: string): string | undefined => {
    const endpointIds = endpointsNamed(name);
    return endpointIds.length === 1 ? endpointIds[0] : undefined;
  };
  // Without a server in it, a key may be another server's too.
  const labsKeysOf = (name: string): ReadonlyArray<string> => [
    ...(ownsBareKey("labs", name) ? [name] : []),
    `${name}${LEGACY_LABS_SUFFIX}`,
  ];
  // A republished endpoint keeps the names it was listed under before.
  const savedNamesOf = (endpointId: string | undefined, modelName: string | undefined): string[] =>
    [
      ...(modelName === undefined ? [] : [modelName]),
      ...[...new Set([...(input.keyOwners?.keys() ?? [])].map(labsNameOf))].filter(
        (key) =>
          key !== modelName?.toLowerCase() &&
          isLabsRevisionModelName(key) &&
          !isReservedLabsKey(key) &&
          !labsEndpoints.some(
            (entry) => entry.modelId.toLowerCase() === key && entry.endpointId === endpointId,
          ),
      ),
    ].filter((name) => endpointId !== undefined && endpointNamed(name) === endpointId);
  // Reserve raw slugs across ALL discovered models (including non-agent models) first so
  // disambiguated generic slugs can never steal another model's real saved key.
  const reservedRawSlugsLower = new Set<string>();
  for (const result of settled) {
    if (!result.reachable) continue;
    for (const item of result.models) {
      if (!needsServerPrefix(item)) reservedRawSlugsLower.add(item.slug.toLowerCase());
    }
  }

  const seenSlugsLower = new Set<string>();
  const isFreeFor = (serverKind: LocalModelServerKind, key: string): boolean =>
    !isReservedLabsKey(key) &&
    !seenSlugsLower.has(key.toLowerCase()) &&
    !reservedRawSlugsLower.has(key.toLowerCase()) &&
    !isOwnedElsewhere(serverKind, key);
  const allocateDisambiguatedSlug = (base: string, serverKind: LocalModelServerKind): string => {
    let candidate = `${base}@${serverKind}`;
    for (let suffix = 2; !isFreeFor(serverKind, candidate); suffix += 1) {
      candidate = `${base}@${serverKind}-${suffix}`;
    }
    return candidate;
  };

  const agentEntries: LocalModelEndpointInfo[] = [];
  const reconnectNeededLabs: LocalModelReconnectEntry[] = [];
  const keyOwners = new Map<string, ServerProviderKeyOwner>();
  // A name more than one endpoint or saved entry may mean is none of theirs, so a pick saved under it is asked again.
  const labsNames = new Set(
    [
      ...labsEndpoints.map((entry) => entry.modelId),
      ...failingLabs.flatMap((entry) => entry.modelName ?? []),
      ...(input.savedLabsKeys ?? []).map(labsNameOf),
    ].map((name) => name.toLowerCase()),
  );
  for (const name of labsNames) {
    if (endpointsNamed(name).length < 2) continue;
    for (const key of labsKeysOf(name)) {
      keyOwners.set(key.toLowerCase(), { serverKind: "labs", isAmbiguous: true });
    }
  }
  const seenReconnectIds = new Set<string>();
  const excludedRoles = new Set<LocalModelRole>();
  let excludedSpecializedCount = 0;

  for (const result of settled) {
    if (!result.reachable) continue;
    for (const { modelName, ...entry } of result.reconnectNeeded ?? []) {
      if (seenReconnectIds.has(entry.id)) continue;
      seenReconnectIds.add(entry.id);
      const aliases = savedNamesOf(entry.endpointId, modelName).flatMap(labsKeysOf);
      reconnectNeededLabs.push(aliases.length > 0 ? { ...entry, aliases } : entry);
      for (const key of aliases) {
        keyOwners.set(key.toLowerCase(), { serverKind: "labs", endpointId: entry.endpointId });
      }
    }
    const agents = result.models.filter((m) => m.agentCapable);
    const specialized = result.models.filter((m) => !m.agentCapable);
    reachableServers.push({
      kind: result.kind,
      label: result.label,
      baseUrl: result.baseUrl,
      agentCount: agents.length,
      excludedCount: specialized.length,
    });
    for (const s of specialized) {
      excludedSpecializedCount += 1;
      excludedRoles.add(s.role);
    }
    for (const item of agents) {
      let slug: string;
      if (needsServerPrefix(item)) {
        const prefixed = `${item.serverKind}:${item.slug}`;
        slug = isFreeFor(item.serverKind, prefixed)
          ? prefixed
          : allocateDisambiguatedSlug(prefixed, item.serverKind);
      } else if (
        !seenSlugsLower.has(item.slug.toLowerCase()) &&
        !isOwnedElsewhere(item.serverKind, item.slug)
      ) {
        slug = item.slug;
      } else {
        slug = allocateDisambiguatedSlug(item.slug, item.serverKind);
      }
      seenSlugsLower.add(slug.toLowerCase());
      agentEntries.push(
        item.serverKind === "labs"
          ? { ...item, slug, savedNames: savedNamesOf(item.endpointId, item.modelId) }
          : { ...item, slug },
      );
    }
  }

  // Prefer tool-capable models first so default selection gets full coding capability.
  agentEntries.sort((a, b) => {
    if (a.supportsTools !== b.supportsTools) return a.supportsTools ? -1 : 1;
    if (a.supportsThinking !== b.supportsThinking) return a.supportsThinking ? -1 : 1;
    return a.displayName.localeCompare(b.displayName) || a.slug.localeCompare(b.slug);
  });

  const endpointsBySlug = new Map<string, LocalModelEndpointInfo>();
  const slugSetLower = new Set<string>();
  const labsModelIdCountsLower = new Map<string, number>();
  const labsRefCountsLower = new Map<string, number>();
  const labsEndpointIdCountsLower = new Map<string, number>();
  const labsDisplayNameCounts = new Map<string, number>();
  const labsDisplayRevCounts = new Map<string, number>();

  for (const entry of agentEntries) {
    endpointsBySlug.set(entry.slug, entry);
    slugSetLower.add(entry.slug.toLowerCase());
    const modelLower = entry.modelId.toLowerCase();
    if (entry.serverKind === "labs") {
      labsModelIdCountsLower.set(modelLower, (labsModelIdCountsLower.get(modelLower) ?? 0) + 1);
      if (entry.endpointId !== undefined) {
        const epLower = entry.endpointId.toLowerCase();
        labsEndpointIdCountsLower.set(epLower, (labsEndpointIdCountsLower.get(epLower) ?? 0) + 1);
        if (entry.revision !== undefined) {
          const refLower = `${entry.endpointId}@r${entry.revision}`.toLowerCase();
          labsRefCountsLower.set(refLower, (labsRefCountsLower.get(refLower) ?? 0) + 1);
        }
      }
      labsDisplayNameCounts.set(
        entry.displayName,
        (labsDisplayNameCounts.get(entry.displayName) ?? 0) + 1,
      );
      const revKey = `${entry.displayName}\u0000${entry.revision ?? ""}`;
      labsDisplayRevCounts.set(revKey, (labsDisplayRevCounts.get(revKey) ?? 0) + 1);
    }
  }

  const labsDuplicateIndex = new Map<string, number>();
  const models: ServerProviderModel[] = agentEntries.map((item, idx) => {
    const tags: string[] = [];
    if (item.serverKind === "labs") {
      tags.push("Labs");
      if ((labsDisplayNameCounts.get(item.displayName) ?? 0) > 1) {
        const revKey = `${item.displayName}\u0000${item.revision ?? ""}`;
        if (item.revision !== undefined && (labsDisplayRevCounts.get(revKey) ?? 0) === 1) {
          tags.push(`rev ${item.revision}`);
        } else {
          const nextIndex = (labsDuplicateIndex.get(item.displayName) ?? 0) + 1;
          labsDuplicateIndex.set(item.displayName, nextIndex);
          tags.push(`#${nextIndex}`);
        }
      }
    } else if (
      reachableServers.length > 1 ||
      item.slug !== item.modelId ||
      isLabsModelKey(item.displayName)
    ) {
      tags.push(item.serverLabel);
    }
    if (!item.supportsTools) tags.push("Chat only");
    const name = tags.length > 0 ? `${item.displayName} (${tags.join(" · ")})` : item.displayName;
    const aliases: string[] = [];
    if (idx === 0) aliases.push("default");
    if (item.serverKind === "labs") {
      const modelLower = item.modelId.toLowerCase();
      const ownRef =
        item.endpointId !== undefined && item.revision !== undefined
          ? `${item.endpointId}@r${item.revision}`
          : null;
      const ownRefLower = ownRef?.toLowerCase() ?? null;
      for (const name of item.savedNames ?? []) {
        const nameLower = name.toLowerCase();
        if (
          ownsBareKey("labs", name) &&
          !slugSetLower.has(nameLower) &&
          nameLower !== "default" &&
          !isReservedLabsSlug(nameLower) &&
          !hasLegacyLabsSuffix(nameLower) &&
          (!isLabsEndpointRefOrId(nameLower) || nameLower === ownRefLower)
        ) {
          aliases.push(name);
          endpointsBySlug.set(name, item);
        }
        const legacyLabsKey = `${name}${LEGACY_LABS_SUFFIX}`;
        if (!slugSetLower.has(legacyLabsKey.toLowerCase()) && !isReservedLabsSlug(legacyLabsKey)) {
          aliases.push(legacyLabsKey);
        }
      }
      // Advertise non-colliding bare `<endpoint_id>@r<revision>` and `<endpoint_id>` compat refs
      // so catalog availability matches `resolveLocalModelEndpoint` 1:1.
      if (ownRef && ownRefLower) {
        const otherLabsModelNameCount =
          (labsModelIdCountsLower.get(ownRefLower) ?? 0) - (modelLower === ownRefLower ? 1 : 0);
        if (
          (labsRefCountsLower.get(ownRefLower) ?? 0) === 1 &&
          otherLabsModelNameCount === 0 &&
          !slugSetLower.has(ownRefLower) &&
          !aliases.some((alias) => alias.toLowerCase() === ownRefLower)
        ) {
          aliases.push(ownRef);
        }
      }
      if (item.endpointId) {
        const epLower = item.endpointId.toLowerCase();
        const otherLabsModelNameCount =
          (labsModelIdCountsLower.get(epLower) ?? 0) - (modelLower === epLower ? 1 : 0);
        if (
          (labsEndpointIdCountsLower.get(epLower) ?? 0) === 1 &&
          otherLabsModelNameCount === 0 &&
          !slugSetLower.has(epLower) &&
          !aliases.some((alias) => alias.toLowerCase() === epLower)
        ) {
          aliases.push(item.endpointId);
        }
      }
    }
    for (const key of [item.slug, ...aliases]) {
      const { serverKind, endpointId } = item;
      keyOwners.set(key.toLowerCase(), { serverKind, endpointId });
    }
    return {
      slug: item.slug,
      name,
      isCustom: false,
      ...(idx === 0 ? { isDefault: true } : {}),
      ...(aliases.length > 0 ? { aliases } : {}),
      ...(item.supportsVision === undefined ? {} : { acceptsImages: item.supportsVision }),
      capabilities: modelCapabilitiesFor(item),
    };
  });

  const labsCatalogVerified = settled.some((result) => result.kind === "labs" && result.reachable);

  return {
    reachableServers,
    models,
    reconnectNeededLabs,
    keyOwners,
    labsCatalogVerified,
    endpointsBySlug,
    excludedSpecializedCount,
    excludedRoles: [...excludedRoles],
  };
}
