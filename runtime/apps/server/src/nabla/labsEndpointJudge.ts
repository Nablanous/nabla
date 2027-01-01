// Decides whether a Nabla Labs endpoint descriptor (`nabla.endpoint/1`) may be listed as a local
// model. Core's `backend/labs_descriptor.py` makes the same decision, and `labsEndpointCases.ndjson`
// holds the cases both must answer alike: change one side and the table in the same commit.
//
// A model Labs runs on another computer is listed too (D811), and Labs passes its calls on, so its
// address is on this computer as well. Never read "runs here" off the address: `elsewhere` says it.
// @effect-diagnostics-next-line nodeBuiltinImport:off -- Effect's Digest is effectful; this judge is a plain synchronous function.
import * as NodeCrypto from "node:crypto";
import {
  DEFAULT_LABS_MODEL_DISPLAY_NAME,
  extractLabsEndpointId,
  isLabsRevisionModelName,
  sanitizeLabsDisplayName,
  sanitizeLabsFailingEntryName,
} from "@nabla-engine/shared/model";

export const LABS_REASON_CODES = [
  "schema_invalid",
  "digest_mismatch",
  "not_ready",
  "metered",
  "locality_mismatch",
  "billing_mismatch",
  "auth_not_none",
  "evidence_missing",
  "store_not_dedicated",
  "weights_unverified",
  "weights_mismatch",
  "front_mismatch",
  "path_mismatch",
] as const;

export type LabsReasonCode = (typeof LABS_REASON_CODES)[number];

/** A JSON number kept as written, so the digest can print it the way Labs' Python did. */
export class JsonNumber {
  readonly source: string;
  constructor(source: string) {
    this.source = source;
  }
}

export type Json =
  | null
  | boolean
  | string
  | JsonNumber
  | ReadonlyArray<Json>
  | { readonly [key: string]: Json };

type JsonObject = { readonly [key: string]: Json };

/** What a person in Labs suggests the model is for. It fills in names; it never decides a verdict. */
export interface LabsSuggestedUse {
  readonly kind: "agent" | "tool";
  readonly title: string;
}

export interface LabsEndpoint {
  readonly endpointId: string;
  readonly revision: number;
  readonly modelName: string;
  readonly baseUrl: string;
  /** Another computer runs it, so what the model is told leaves this one. */
  readonly elsewhere: boolean;
  /** What the person calls that computer in Labs. */
  readonly runsOn: string | null;
  readonly quantization: string | null;
  readonly context: number;
  readonly role: string | null;
  readonly embedding: boolean | null;
  readonly toolCalling: string;
  readonly thinking: boolean;
  readonly vision: boolean | null;
  readonly use: LabsSuggestedUse | null;
}

export interface LabsEntry {
  /** Null when the item is not a descriptor; its only reason is then `schema_invalid`. */
  readonly endpoint: LabsEndpoint | null;
  readonly reasons: ReadonlyArray<LabsReasonCode>;
}

const INT_SOURCE = /^-?(?:0|[1-9][0-9]*)$/;
const LONE_SURROGATE = /[\uD800-\uDFFF]/u;
const DEPTH_MAX = 32;
const LOOPBACK_HOST = "127.0.0.1";

// ── Strict JSON ────────────────────────────────────────────────────────────────

/**
 * One JSON text, refusing what Core's `labs_descriptor.loads` refuses: a repeated key, a number
 * that is not finite, an integer past 2^53 - 1, an unpaired surrogate, nesting past 32 levels.
 */
export function parseStrictJson(text: string): Json {
  const reviver = (_key: string, raw: unknown, context?: { readonly source?: string }): unknown => {
    if (typeof raw !== "number") return raw;
    const source = context?.source;
    if (source === undefined) throw new SyntaxError("number source text is unavailable");
    if (INT_SOURCE.test(source)) {
      if (source.replace(/^-/, "").length > 16 || Math.abs(raw) > Number.MAX_SAFE_INTEGER) {
        throw new SyntaxError("integer out of range");
      }
    } else if (!Number.isFinite(raw)) {
      throw new SyntaxError("non-finite number");
    }
    return new JsonNumber(source);
  };
  const value = JSON.parse(text, reviver) as Json;
  assertNoRepeatedKeys(text);
  assertSound(value);
  return value;
}

/** `JSON.parse` keeps the last of a repeated key; Core refuses the document. Runs on valid JSON. */
function assertNoRepeatedKeys(text: string): void {
  const open: Array<Set<string> | null> = [];
  let keyNext = false;
  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i];
    if (ch === '"') {
      let end = i + 1;
      while (text[end] !== '"') end += text[end] === "\\" ? 2 : 1;
      const keys = open.at(-1);
      if (keys && keyNext) {
        const key = JSON.parse(text.slice(i, end + 1)) as string;
        if (keys.has(key)) throw new SyntaxError("repeated key");
        keys.add(key);
        keyNext = false;
      }
      i = end;
    } else if (ch === "{") {
      open.push(new Set());
      keyNext = true;
    } else if (ch === "[") {
      open.push(null);
    } else if (ch === "}" || ch === "]") {
      open.pop();
    } else if (ch === ",") {
      keyNext = open.at(-1) instanceof Set;
    }
  }
}

function assertSound(value: Json): void {
  const stack: Array<readonly [Json, number]> = [[value, 0]];
  for (let next = stack.pop(); next !== undefined; next = stack.pop()) {
    const [item, depth] = next;
    if (depth > DEPTH_MAX) throw new SyntaxError("nested too deep");
    if (typeof item === "string") {
      if (LONE_SURROGATE.test(item)) throw new SyntaxError("unpaired surrogate");
    } else if (Array.isArray(item)) {
      for (const inner of item) stack.push([inner, depth + 1]);
    } else if (isObject(item)) {
      for (const [key, inner] of Object.entries(item)) {
        if (LONE_SURROGATE.test(key)) throw new SyntaxError("unpaired surrogate");
        stack.push([inner, depth + 1]);
      }
    }
  }
}

// ── Contract digest ────────────────────────────────────────────────────────────

/** `repr(float)` in Python: shortest round-trip digits, exponent form below 1e-4 and from 1e16. */
function pythonFloat(value: number): string {
  if (value === 0) return Object.is(value, -0) ? "-0.0" : "0.0";
  const [mantissa = "", exponent = "0"] = value.toExponential().split("e");
  const sign = mantissa.startsWith("-") ? "-" : "";
  const digits = mantissa.replace("-", "").replace(".", "");
  const exp = Number(exponent);
  if (exp < -4 || exp >= 16) {
    const lead = digits.length > 1 ? `${digits[0]}.${digits.slice(1)}` : digits;
    return `${sign}${lead}e${exp < 0 ? "-" : "+"}${String(Math.abs(exp)).padStart(2, "0")}`;
  }
  if (exp < 0) return `${sign}0.${"0".repeat(-exp - 1)}${digits}`;
  const whole = digits.slice(0, exp + 1).padEnd(exp + 1, "0");
  return `${sign}${whole}.${digits.slice(exp + 1) || "0"}`;
}

/** Python `json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=False)`. */
function canonical(value: Json): string {
  if (value === null) return "null";
  if (typeof value === "boolean") return value ? "true" : "false";
  if (typeof value === "string") return JSON.stringify(value);
  if (value instanceof JsonNumber) {
    return INT_SOURCE.test(value.source)
      ? String(Number(value.source))
      : pythonFloat(Number(value.source));
  }
  if (Array.isArray(value)) return `[${value.map((item) => canonical(item)).join(",")}]`;
  const object = value as JsonObject;
  const keys = Object.keys(object).toSorted();
  return `{${keys.map((key) => `${JSON.stringify(key)}:${canonical(object[key] ?? null)}`).join(",")}}`;
}

// `status` changes all the time and `use` is text a person edits, so neither names a revision.
const OUTSIDE_DIGEST: ReadonlySet<string> = new Set(["status", "descriptor_digest", "use"]);

function contractDigest(doc: JsonObject): string {
  const content: Record<string, Json> = {};
  for (const [key, value] of Object.entries(doc)) {
    if (!OUTSIDE_DIGEST.has(key)) content[key] = value;
  }
  return `sha256:${NodeCrypto.createHash("sha256").update(canonical(content), "utf8").digest("hex")}`;
}

// ── Field shapes ───────────────────────────────────────────────────────────────

type Check = (value: Json | undefined) => boolean;

function isObject(value: Json | undefined): value is JsonObject {
  return (
    value !== null &&
    typeof value === "object" &&
    !Array.isArray(value) &&
    !(value instanceof JsonNumber)
  );
}

const text =
  (pattern?: RegExp, nonempty = false): Check =>
  (v) =>
    typeof v === "string" && (!nonempty || v.length > 0) && (pattern?.test(v) ?? true);
/** Counts characters as Python does, so an emoji is one and not two. */
const sized =
  (low: number, high: number): Check =>
  (v) => {
    if (typeof v !== "string") return false;
    const length = Array.from(v).length;
    return length >= low && length <= high;
  };
const integer =
  (low: number, high = Number.MAX_SAFE_INTEGER): Check =>
  (v) =>
    v instanceof JsonNumber &&
    INT_SOURCE.test(v.source) &&
    Number(v.source) >= low &&
    Number(v.source) <= high;
const number =
  (low: number, high = Number.POSITIVE_INFINITY): Check =>
  (v) =>
    v instanceof JsonNumber && Number(v.source) >= low && Number(v.source) <= high;
const oneOf =
  (...values: ReadonlyArray<string>): Check =>
  (v) =>
    typeof v === "string" && values.includes(v);
const flag: Check = (v) => typeof v === "boolean";
const maybe =
  (check: Check): Check =>
  (v) =>
    v === null || check(v);
const items =
  (check: Check, atLeast = 0): Check =>
  (v) =>
    Array.isArray(v) && v.length >= atLeast && v.every((item) => check(item));
const object =
  (
    fields: Readonly<Record<string, Check>>,
    optional: Readonly<Record<string, Check>> = {},
  ): Check =>
  (v) => {
    if (!isObject(v)) return false;
    for (const [key, check] of Object.entries(fields)) {
      if (!Object.hasOwn(v, key) || !check(v[key])) return false;
    }
    for (const key of Object.keys(v)) {
      if (Object.hasOwn(fields, key)) continue;
      if (!Object.hasOwn(optional, key) || !optional[key]?.(v[key])) return false;
    }
    return true;
  };

// Hand-checked parts rather than `Date.parse`, which accepts more than Core does (`24:00`, years 0-99).
const STAMP =
  /^([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.[0-9]{1,6})?(?:Z|[+-]([0-9]{2}):([0-9]{2}))$/;
const DAY = /^([0-9]{4})-([0-9]{2})-([0-9]{2})$/;

function calendarDay(year: string, month: string, day: string): boolean {
  const [y, m, d] = [Number(year), Number(month), Number(day)];
  const leap = y % 4 === 0 && (y % 100 !== 0 || y % 400 === 0);
  const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1] ?? 0;
  return y >= 1 && d >= 1 && d <= days;
}

const timestamp: Check = (v) => {
  const match = typeof v === "string" ? STAMP.exec(v) : null;
  if (!match) return false;
  const [, year = "", month = "", day = "", hour, minute, second, offHour, offMinute] = match;
  return (
    calendarDay(year, month, day) &&
    Number(hour) <= 23 &&
    Number(minute) <= 59 &&
    Number(second) <= 59 &&
    (offHour === undefined || (Number(offHour) <= 23 && Number(offMinute) <= 59))
  );
};

const calendarDate: Check = (v) => {
  const match = typeof v === "string" ? DAY.exec(v) : null;
  return match !== null && calendarDay(match[1] ?? "", match[2] ?? "", match[3] ?? "");
};

const SHA = text(/^sha256:[0-9a-f]{64}$/);
const LISTENER = object({ host: oneOf("127.0.0.1", "::1"), port: integer(1, 65535) });
const PROCESS = { pid: integer(1), created_at: timestamp, executable: text(undefined, true) };

const DESCRIPTOR_FIELDS = {
  schema_id: oneOf("nabla.endpoint/1"),
  endpoint_id: text(/^ep_[0-9a-f]{16}$/),
  alias: text(/^[a-z0-9][a-z0-9._-]{0,62}$/),
  // Labs' `parse_endpoint_ref` allows 1..9 digits (`1..999_999_999`).
  revision: integer(1, 999_999_999),
  model_name: text(),
  protocols: items(oneOf("openai_chat"), 1),
  base_url: text(),
  auth: object({
    scheme: oneOf("none", "bearer"),
    credential_ref: maybe(text(/^keyring:[A-Za-z0-9._-]+\/[A-Za-z0-9._@-]+$/)),
  }),
  cost_class: oneOf("local", "compute", "metered"),
  locality: oneOf("local", "remote"),
  billing: object({
    compute: maybe(object({ basis: oneOf("owned", "rented") })),
    per_token: maybe(object({ input_usd_per_mtok: number(0), output_usd_per_mtok: number(0) })),
  }),
  pin: object({
    model_id: text(/^mdl_[0-9a-f]{16}$/),
    weights_digest: SHA,
    format: text(undefined, true),
    quantization: maybe(text()),
    base_model: maybe(text()),
    adapter_digests: items(SHA),
    template_digest: maybe(SHA),
    params_digest: maybe(SHA),
    context: integer(1),
    runtime: object({
      kind: oneOf("llamacpp", "ollama", "vllm"),
      version: text(undefined, true),
    }),
    weights_verified: flag,
  }),
  capabilities: object(
    {
      context: integer(1),
      max_output: maybe(integer(1)),
      tool_calling: oneOf("native", "none", "unknown"),
      parallel_tools: maybe(flag),
      structured_output: maybe(flag),
      vision: maybe(flag),
      thinking: maybe(flag),
      tool_validity: maybe(
        object({
          score: number(0, 1),
          n: integer(1),
          suite: text(undefined, true),
          measured_on: calendarDate,
        }),
      ),
    },
    {
      role: maybe(
        oneOf("agent", "utility_text", "embedding", "stt", "ocr_parsing", "vision", "other"),
      ),
      embedding: maybe(flag),
    },
  ),
  limits: object({ max_concurrency: integer(1) }),
  owner: object({
    product: oneOf("nabla-labs"),
    instance_id: text(/^labs_[0-9a-f]{16}$/),
    deployment_id: text(/^dep_[0-9a-f]{16}$/),
    host_id: text(/^host_[0-9a-z_]{1,32}$/),
  }),
  open_url: maybe(text()),
  descriptor_digest: SHA,
  status: object({
    state: oneOf("created", "starting", "ready", "stopped", "failed"),
    since: timestamp,
    reason: maybe(text()),
    runs_on: maybe(sized(1, 80)),
    front: maybe(object({ listener: LISTENER, process: object(PROCESS) })),
    local_evidence: maybe(
      object({
        listener: LISTENER,
        serving_process: object({ ...PROCESS, launched_by: oneOf("nabla-labs") }),
        upstream: oneOf("none"),
        weights: object({ location: oneOf("local-file"), digest: SHA }),
        model_store: oneOf("dedicated", "shared"),
      }),
    ),
    checked_at: maybe(timestamp),
  }),
};

const DESCRIPTOR = object(DESCRIPTOR_FIELDS, {
  use: maybe(
    object({
      kind: oneOf("agent", "tool"),
      title: sized(1, 80),
      summary: maybe(sized(0, 500)),
      instructions: maybe(sized(0, 8000)),
    }),
  ),
});

// ── Verdict ────────────────────────────────────────────────────────────────────

const field = (value: Json | undefined, ...path: ReadonlyArray<string>): Json | undefined =>
  path.reduce<Json | undefined>((at, key) => (isObject(at) ? at[key] : undefined), value);
const str = (value: Json | undefined): string => (typeof value === "string" ? value : "");
const int = (value: Json | undefined): number =>
  value instanceof JsonNumber ? Number(value.source) : 0;

const REFUSED: LabsEntry = { endpoint: null, reasons: ["schema_invalid"] };

function parseLabsOrigin(
  labsOrigin: string | number,
): { readonly scheme: string; readonly host: string; readonly port: number } | null {
  if (typeof labsOrigin === "number") {
    if (!Number.isInteger(labsOrigin) || labsOrigin < 1 || labsOrigin > 65535) return null;
    return { scheme: "http", host: LOOPBACK_HOST, port: labsOrigin };
  }
  try {
    const parsed = new URL(labsOrigin.trim());
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return null;
    if (parsed.username || parsed.password || parsed.search || parsed.hash) return null;
    if (parsed.pathname !== "" && parsed.pathname !== "/") return null;
    const rawHost = parsed.hostname.toLowerCase();
    const host = rawHost.startsWith("[") && rawHost.endsWith("]") ? rawHost.slice(1, -1) : rawHost;
    if (!host) return null;
    const scheme = parsed.protocol.slice(0, -1);
    const port = parsed.port ? Number(parsed.port) : scheme === "https" ? 443 : 80;
    if (!Number.isInteger(port) || port < 1 || port > 65535) return null;
    return { scheme, host, port };
  } catch {
    return null;
  }
}

/**
 * The verdict on one list item. `labsOrigin` is the exact origin (`http://127.0.0.1:47600`,
 * `http://[::1]:47600`, ...) of the Labs this engine actually reached (or a port on 127.0.0.1).
 */
export function judgeLabsDescriptor(doc: Json, labsOrigin: string | number): LabsEntry {
  if (!DESCRIPTOR(doc) || !isObject(doc)) return REFUSED;
  const auth = field(doc, "auth");
  // Rules across fields that Labs' own validator enforces and that have no reason of their own.
  if ((field(auth, "scheme") === "bearer") !== (field(auth, "credential_ref") !== null)) {
    return REFUSED;
  }
  if (int(field(doc, "capabilities", "context")) !== int(field(doc, "pin", "context"))) {
    return REFUSED;
  }
  const front = field(doc, "status", "front");
  const evidence = field(doc, "status", "local_evidence");
  const runsOn = field(doc, "status", "runs_on");
  const local = field(doc, "cost_class") === "local";
  const metered = field(doc, "cost_class") === "metered";
  // A model on this computer names no other one, and one elsewhere has no proof of running here.
  if ((local ? runsOn : evidence) !== null) return REFUSED;
  const here = field(doc, "locality") === "local";
  const billing = field(doc, "billing");
  const revision = int(field(doc, "revision"));
  const endpointId = str(field(doc, "endpoint_id"));
  const baseUrl = str(field(doc, "base_url"));
  const modelName = str(field(doc, "model_name"));
  const weightsDigest = str(field(doc, "pin", "weights_digest"));
  const parsedOrigin = parseLabsOrigin(labsOrigin);
  const origin =
    parsedOrigin === null
      ? null
      : `${parsedOrigin.scheme}://${parsedOrigin.host.includes(":") ? `[${parsedOrigin.host}]` : parsedOrigin.host}:${parsedOrigin.port}/`;
  const failed: Readonly<Record<LabsReasonCode, boolean>> = {
    schema_invalid: false,
    digest_mismatch: contractDigest(doc) !== field(doc, "descriptor_digest"),
    not_ready: field(doc, "status", "state") !== "ready",
    metered,
    locality_mismatch: local !== here,
    billing_mismatch:
      !metered &&
      (field(billing, "per_token") !== null || (field(billing, "compute") === null) !== local),
    auth_not_none: !metered && field(auth, "scheme") !== "none",
    evidence_missing: !metered && (front === null || (local && evidence === null)),
    store_not_dedicated: evidence !== null && field(evidence, "model_store") !== "dedicated",
    weights_unverified: !metered && field(doc, "pin", "weights_verified") !== true,
    weights_mismatch: evidence !== null && field(evidence, "weights", "digest") !== weightsDigest,
    front_mismatch:
      origin === null ||
      parsedOrigin === null ||
      !baseUrl.startsWith(origin) ||
      (front !== null &&
        (field(front, "listener", "host") !== parsedOrigin.host ||
          int(field(front, "listener", "port")) !== parsedOrigin.port)),
    path_mismatch:
      origin === null ||
      baseUrl !== `${origin}serve/${endpointId}@r${revision}/v1` ||
      modelName !== `${str(field(doc, "alias"))}@r${revision}`,
  };
  const quantization = field(doc, "pin", "quantization");
  const roleVal = field(doc, "capabilities", "role");
  const embeddingVal = field(doc, "capabilities", "embedding");
  const visionVal = field(doc, "capabilities", "vision");
  const use = field(doc, "use");
  return {
    endpoint: {
      endpointId,
      revision,
      modelName,
      baseUrl,
      elsewhere: !here,
      runsOn: typeof runsOn === "string" ? runsOn : null,
      quantization: typeof quantization === "string" ? quantization : null,
      context: int(field(doc, "pin", "context")),
      role: typeof roleVal === "string" ? roleVal : null,
      embedding: typeof embeddingVal === "boolean" ? embeddingVal : null,
      toolCalling: str(field(doc, "capabilities", "tool_calling")),
      thinking: field(doc, "capabilities", "thinking") === true,
      vision: typeof visionVal === "boolean" ? visionVal : null,
      use: isObject(use)
        ? { kind: use.kind === "tool" ? "tool" : "agent", title: str(use.title) }
        : null,
    },
    reasons: LABS_REASON_CODES.filter((code) => failed[code]),
  };
}

/** The body of `GET /published/v1/endpoints`, or null when the whole list cannot be read. */
export function readLabsEndpointList(
  body: Uint8Array,
  labsOrigin: string | number,
): ReadonlyArray<LabsEntry> | null {
  let list: Json;
  try {
    // ignoreBOM keeps a byte order mark in the text, so JSON.parse refuses it as Core does.
    list = parseStrictJson(new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(body));
  } catch {
    return null;
  }
  return Array.isArray(list) ? list.map((item) => judgeLabsDescriptor(item, labsOrigin)) : null;
}

export interface LabsEndpointInspection extends LabsEntry {
  /** Safe user-facing display label with no raw key strings, endpoint IDs, or error text. */
  readonly displayLabel: string;
  /** Internal endpoint ID hint for deduplication and recovery matching; never displayed. */
  readonly endpointIdHint?: string | undefined;
  /** Published `<alias>@r<rev>` name for matching saved keys; never displayed. */
  readonly modelNameHint?: string | undefined;
}

function safeDisplayLabelFromRawItem(item: Json, entry: LabsEntry): string {
  if (entry.endpoint) {
    const { modelName, use } = entry.endpoint;
    // A person typed the title in Labs, so characters nobody can see are dropped from it.
    const title = use?.title.replace(/[\p{Cc}\s]+/gu, " ").replace(/\p{Cf}/gu, "");
    return (
      sanitizeLabsDisplayName(title, "") ||
      sanitizeLabsDisplayName(modelName, DEFAULT_LABS_MODEL_DISPLAY_NAME)
    );
  }
  if (!isObject(item)) return DEFAULT_LABS_MODEL_DISPLAY_NAME;
  // For failing entries, accept ONLY a valid alias (never arbitrary raw strings or embedded keys).
  for (const candidate of [item.alias, item.model_name]) {
    if (typeof candidate !== "string") continue;
    const label = sanitizeLabsFailingEntryName(candidate, "");
    if (label) return label;
  }
  return DEFAULT_LABS_MODEL_DISPLAY_NAME;
}

function endpointIdHintFromRawItem(item: Json, entry: LabsEntry): string | undefined {
  if (entry.endpoint) return entry.endpoint.endpointId.toLowerCase();
  if (!isObject(item)) return undefined;
  const raw = typeof item.endpoint_id === "string" ? item.endpoint_id : undefined;
  return extractLabsEndpointId(raw) ?? undefined;
}

/**
 * Like `readLabsEndpointList`, plus safe display metadata so endpoints failing the judge can stay
 * visible for reconnect without ever becoming active or exposing raw keys/error details.
 */
export function inspectLabsEndpointList(
  body: Uint8Array,
  labsOrigin: string | number,
): ReadonlyArray<LabsEndpointInspection> | null {
  let list: Json;
  try {
    list = parseStrictJson(new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(body));
  } catch {
    return null;
  }
  if (!Array.isArray(list)) return null;
  return list.map((item) => {
    const entry = judgeLabsDescriptor(item, labsOrigin);
    const endpointIdHint = endpointIdHintFromRawItem(item, entry);
    const modelName = entry.endpoint?.modelName ?? (isObject(item) ? item.model_name : undefined);
    return {
      ...entry,
      displayLabel: safeDisplayLabelFromRawItem(item, entry),
      ...(endpointIdHint !== undefined ? { endpointIdHint } : {}),
      ...(typeof modelName === "string" && isLabsRevisionModelName(modelName)
        ? { modelNameHint: modelName.trim() }
        : {}),
    };
  });
}
