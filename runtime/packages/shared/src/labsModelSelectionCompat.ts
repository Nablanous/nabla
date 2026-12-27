import {
  LocalModelSettings,
  type LocalModelServerKind,
  type ServerProvider,
} from "@nabla-engine/contracts";
import * as Option from "effect/Option";
import * as Schema from "effect/Schema";

const LABS_SELECTION_PREFIX = "labs:";
const LEGACY_LABS_SUFFIX = "@labs";
const LABS_ENDPOINT_ID_RE = /^ep_[0-9a-f]{16}$/i;
const LABS_ENDPOINT_REF_RE = /^ep_[0-9a-f]{16}@r[1-9][0-9]{0,8}$/i;
const LABS_CANONICAL_OR_REF_RE =
  /^(?:labs(?:-reconnect)?:)?(ep_[0-9a-f]{16})(?:@r([1-9][0-9]{0,8}))?$/i;
const LABS_SERVE_PATH_RE = /\/serve\/ep_[0-9a-f]{16}@r[1-9][0-9]{0,8}(?:\/|$)/;
const LABS_MODEL_NAME_RE = /^([a-z0-9][a-z0-9._-]{0,62})@r[1-9][0-9]{0,8}$/i;
const VALID_LABS_ALIAS_RE = /^[a-z0-9][a-z0-9._-]{0,62}$/i;
const EMBEDDED_LABS_KEY_RE =
  /(?:labs:|ep_[0-9a-f]{16}|@labs(?=$|[\s).,;:])|@r[1-9][0-9]{0,8}(?=$|[\s).,;:]))/i;
// Error forms rather than error words, so a name such as "Error Correction Model" stays.
const RAW_ERROR_LIKE_RE =
  /(?:error|exception)\s*:(?:\s|$)|^(?:invalid|failed)\s|\b(?:failed|unable)\s+to\b|\b(?:fetch|request|connection)\s+failed\b|\be(?:connrefused|connreset|timedout|notfound|ai_again|hostunreach)\b|\b(?:http|status(?:\s+code)?)\s+\d{3}\b|:\/\/|[\r\n]/i;
const EXPLICIT_NON_LABS_SERVER_PREFIX_RE = /^(?:ollama|lmstudio|llamacpp|vllm|generic):/i;

const SENTINEL_ALIASES = new Set(["default", "auto", "antigravity-default"]);

const decodeLocalModelSettings = Schema.decodeUnknownOption(LocalModelSettings);

/** The server a saved Local Models instance reads; one saved without a config looks for every server. */
export function readLocalModelServer(
  config: unknown,
): Pick<LocalModelSettings, "serverKind" | "baseUrl"> {
  return Option.getOrElse(decodeLocalModelSettings(config ?? {}), () => ({
    serverKind: "auto",
    baseUrl: "",
  }));
}

/** Whether Local Models settings point at Nabla Labs rather than a generic OpenAI-compatible server. */
export function isLabsServerConfig(serverKind: LocalModelServerKind, baseUrl: string): boolean {
  if (serverKind === "labs") return true;
  if (serverKind !== "auto") return false;
  const trimmed = baseUrl.trim();
  if (!trimmed) return false;
  try {
    const parsed = new URL(trimmed);
    return (
      parsed.port === "47600" ||
      parsed.pathname.includes("/published/") ||
      LABS_SERVE_PATH_RE.test(parsed.pathname)
    );
  } catch {
    return false;
  }
}

/** Whether `value` carries an explicit non-Labs local server prefix (`ollama:`, `lmstudio:`, etc.). */
export function hasExplicitNonLabsServerPrefix(value: string | null | undefined): boolean {
  const trimmed = value?.trim();
  return Boolean(trimmed && EXPLICIT_NON_LABS_SERVER_PREFIX_RE.test(trimmed));
}

/** Whether `value` resembles a raw error/URL/multiline string that should not be displayed as a model label. */
export function isRawErrorLikeModelText(value: string | null | undefined): boolean {
  const trimmed = value?.trim();
  if (!trimmed) return false;
  return RAW_ERROR_LIKE_RE.test(trimmed);
}

export const DEFAULT_LABS_MODEL_DISPLAY_NAME = "Nabla Labs model";
const LABS_PUBLISH_PATH = "/publish";

const LOOPBACK_HOSTS = new Set(["127.0.0.1", "localhost", "::1"]);

/** Builds the fixed Labs publish URL on a verified loopback Labs origin (never trusts arbitrary ports/paths). */
export function buildLabsPublishUrl(verifiedOrigin: string | null | undefined): string | undefined {
  const trimmed = verifiedOrigin?.trim();
  if (!trimmed || trimmed.length > 2_048) return undefined;
  try {
    const parsed = new URL(trimmed);
    if (
      (parsed.protocol !== "http:" && parsed.protocol !== "https:") ||
      parsed.username ||
      parsed.password
    ) {
      return undefined;
    }
    const host = parsed.hostname.replace(/^\[|\]$/g, "").toLowerCase();
    if (!LOOPBACK_HOSTS.has(host) && !/^127\.\d+\.\d+\.\d+$/.test(host)) {
      return undefined;
    }
    return `${parsed.origin}${LABS_PUBLISH_PATH}`;
  } catch {
    return undefined;
  }
}

export interface LabsCompatModelOption {
  readonly slug: string;
  readonly name: string;
  readonly aliases?: ReadonlyArray<string> | undefined;
  readonly isCustom?: boolean | undefined;
}

export type LegacyLabsSelectionResolution =
  | { readonly kind: "unchanged"; readonly model: string }
  | { readonly kind: "migrated"; readonly model: string; readonly previousModel: string }
  | {
      readonly kind: "cleared";
      readonly reason: "zero_match" | "ambiguous";
      readonly previousModel: string;
    };

/** Whether `value` is a canonical Nabla Labs slug (`labs:<endpoint_id>@r<rev>`). */
export function isCanonicalLabsModelSlug(value: string | null | undefined): boolean {
  const trimmed = value?.trim();
  return Boolean(trimmed && trimmed.toLowerCase().startsWith(LABS_SELECTION_PREFIX));
}

/** Whether a listed model came from Nabla Labs; before `labs:` keys only its `(Labs)` tag said so. */
export function isLabsListedModel(model: Pick<LabsCompatModelOption, "slug" | "name">): boolean {
  return isCanonicalLabsModelSlug(model.slug) || / \(Labs(?: · |\))/.test(model.name);
}

/** Whether `value` uses a reserved Nabla Labs key format (`labs:`, `@labs`, or bare endpoint ref). */
export function isReservedLabsModelKey(value: string | null | undefined): boolean {
  const trimmed = value?.trim();
  if (!trimmed) return false;
  const lower = trimmed.toLowerCase();
  return (
    lower.startsWith(LABS_SELECTION_PREFIX) ||
    lower.endsWith(LEGACY_LABS_SUFFIX) ||
    LABS_ENDPOINT_ID_RE.test(trimmed) ||
    LABS_ENDPOINT_REF_RE.test(trimmed)
  );
}

/** Whether `value` matches the Nabla Labs contract `<alias>@r<revision>` model name shape. */
export function isLabsRevisionModelName(value: string | null | undefined): boolean {
  const trimmed = value?.trim();
  return Boolean(trimmed && LABS_MODEL_NAME_RE.test(trimmed));
}

/** Whether `value` is a canonical or legacy Nabla Labs model selection key. */
export function isLabsModelKey(value: string | null | undefined): boolean {
  return isReservedLabsModelKey(value) || isLabsRevisionModelName(value);
}

/** Whether `value` is or embeds an internal/legacy Labs key string that should never be shown verbatim. */
export function isRawLabsOrLegacyKey(value: string | null | undefined): boolean {
  const trimmed = value?.trim();
  if (!trimmed) return false;
  return isLabsModelKey(trimmed) || EMBEDDED_LABS_KEY_RE.test(trimmed);
}

/** Extracts `ep_<16hex>` from a Labs endpoint reference or reconnect entry id (internal matching only). */
export function extractLabsEndpointId(value: string | null | undefined): string | null {
  const trimmed = value?.trim();
  if (!trimmed) return null;
  const match = LABS_CANONICAL_OR_REF_RE.exec(trimmed);
  return match?.[1] ? match[1].toLowerCase() : null;
}

/**
 * Whether an agent bound to `allowed` models may run `model`; an empty list allows any. A Labs
 * endpoint keeps its id when Labs publishes a new revision, so all its keys name one model.
 */
export function isAllowedAgentModel(allowed: ReadonlyArray<string>, model: string): boolean {
  if (allowed.length === 0 || allowed.includes(model)) return true;
  const endpointId = extractLabsEndpointId(model);
  return (
    endpointId !== null && allowed.some((bound) => extractLabsEndpointId(bound) === endpointId)
  );
}

/** Extracts `<alias>` from `<alias>@r<rev>` or `<alias>@r<rev>@labs` (internal matching only). */
function extractLabsAliasPrefix(value: string | null | undefined): string | null {
  const trimmed = value?.trim();
  if (!trimmed) return null;
  const withoutSuffix = trimmed.toLowerCase().endsWith(LEGACY_LABS_SUFFIX)
    ? trimmed.slice(0, -LEGACY_LABS_SUFFIX.length)
    : trimmed;
  if (
    withoutSuffix.toLowerCase().startsWith(LABS_SELECTION_PREFIX) ||
    LABS_ENDPOINT_ID_RE.test(withoutSuffix) ||
    LABS_ENDPOINT_REF_RE.test(withoutSuffix)
  ) {
    return null;
  }
  const match = LABS_MODEL_NAME_RE.exec(withoutSuffix);
  const alias = match?.[1] ?? null;
  if (!alias || EMBEDDED_LABS_KEY_RE.test(alias)) return null;
  return alias;
}

/** Extracts the base label portion of a discovered Labs display name (`"<name> (Labs...)"`). */
function liveLabsModelDisplayBase(name: string): string {
  const parenIndex = name.indexOf(" (");
  return (parenIndex > 0 ? name.slice(0, parenIndex) : name).trim();
}

/**
 * Produces a safe display label for a failing Nabla Labs entry: accepts ONLY a valid Labs alias
 * (directly or as the `<alias>` prefix of `<alias>@r<rev>` / `<alias>@r<rev>@labs`), never raw
 * keys, embedded keys, or arbitrary error-like strings. Falls back to the default Labs label.
 */
export function sanitizeLabsFailingEntryName(
  raw: string | null | undefined,
  fallback = DEFAULT_LABS_MODEL_DISPLAY_NAME,
): string {
  const trimmed = raw?.trim();
  if (!trimmed || trimmed.length > 80 || RAW_ERROR_LIKE_RE.test(trimmed)) {
    return fallback;
  }
  const base = liveLabsModelDisplayBase(trimmed);
  if (!base) return fallback;
  const aliasPrefix = extractLabsAliasPrefix(base);
  if (
    aliasPrefix &&
    VALID_LABS_ALIAS_RE.test(aliasPrefix) &&
    !EMBEDDED_LABS_KEY_RE.test(aliasPrefix)
  ) {
    return aliasPrefix;
  }
  const withoutSuffix = base.toLowerCase().endsWith(LEGACY_LABS_SUFFIX)
    ? base.slice(0, -LEGACY_LABS_SUFFIX.length).trim()
    : base;
  if (
    VALID_LABS_ALIAS_RE.test(withoutSuffix) &&
    !isReservedLabsModelKey(withoutSuffix) &&
    !EMBEDDED_LABS_KEY_RE.test(withoutSuffix) &&
    !RAW_ERROR_LIKE_RE.test(withoutSuffix)
  ) {
    return withoutSuffix;
  }
  return fallback;
}

/**
 * Produces a safe, user-facing display label for a Nabla Labs entry, stripping raw selection keys,
 * embedded endpoint IDs / `labs:` prefixes / revision keys, and error-like strings.
 */
export function sanitizeLabsDisplayName(
  raw: string | null | undefined,
  fallback = DEFAULT_LABS_MODEL_DISPLAY_NAME,
): string {
  const trimmed = raw?.trim();
  if (!trimmed || trimmed.length > 80) return fallback;
  if (RAW_ERROR_LIKE_RE.test(trimmed)) return fallback;

  const base = liveLabsModelDisplayBase(trimmed);
  if (!base) return fallback;
  const withoutSuffix = base.toLowerCase().endsWith(LEGACY_LABS_SUFFIX)
    ? base.slice(0, -LEGACY_LABS_SUFFIX.length).trim()
    : base;
  if (!withoutSuffix) return fallback;

  const aliasPrefix = extractLabsAliasPrefix(withoutSuffix);
  if (aliasPrefix) {
    return aliasPrefix;
  }

  if (
    isReservedLabsModelKey(withoutSuffix) ||
    EMBEDDED_LABS_KEY_RE.test(withoutSuffix) ||
    RAW_ERROR_LIKE_RE.test(withoutSuffix)
  ) {
    return fallback;
  }

  return withoutSuffix;
}

/**
 * Sanitizes any local model row label (including non-Labs rows): preserves normal display names
 * with tags like `(Labs · #1)` or `(Ollama)`, while replacing raw Labs keys and key-less error
 * strings with a safe fallback label.
 */
export function sanitizeLocalModelDisplayName(
  raw: string | null | undefined,
  fallback = DEFAULT_LABS_MODEL_DISPLAY_NAME,
): string {
  const trimmed = raw?.trim();
  if (!trimmed) return fallback;
  if (isRawErrorLikeModelText(trimmed)) {
    return fallback;
  }
  if (isRawLabsOrLegacyKey(trimmed)) {
    return sanitizeLabsDisplayName(trimmed, fallback);
  }
  return trimmed;
}

/** What a screen calls a model that no provider lists: its id, but never a raw Labs key. */
export function unlistedModelName(model: string): string {
  return isRawLabsOrLegacyKey(model) ? sanitizeLabsDisplayName(model) : model;
}

function nonSentinelAliases(model: Pick<LabsCompatModelOption, "slug" | "aliases">): string[] {
  return (model.aliases ?? []).filter(
    (alias) => alias !== model.slug && !SENTINEL_ALIASES.has(alias.toLowerCase()),
  );
}

/** A published Labs endpoint that cannot be used until it is reconnected. */
export interface LabsReconnectEntry {
  readonly id: string;
  readonly name: string;
  readonly savedSlugs?: ReadonlyArray<string> | undefined;
  readonly aliases?: ReadonlyArray<string> | undefined;
}

/** Whether a saved key may mean several models, so only the user can tell which. */
export function isAmbiguousLocalModelKey(
  key: string,
  keyOwners: ServerProvider["localKeyOwners"],
): boolean {
  const keyLower = key.trim().toLowerCase();
  if (!keyOwners || !Object.hasOwn(keyOwners, keyLower)) return false;
  const owner = keyOwners[keyLower];
  return !owner?.serverKind || owner.isAmbiguous === true;
}

/**
 * Reconciles a saved Local Models key against discovered built-in models: live canonical keys and
 * keys of an endpoint waiting to be reconnected stay unchanged, unambiguous legacy keys migrate, and
 * unrecoverable conflicts clear for re-choose.
 */
export function reconcileLegacyLabsModelSelection(
  savedModel: string,
  models: ReadonlyArray<LabsCompatModelOption>,
  options?: {
    readonly isLabsInstance?: boolean | undefined;
    readonly reconnectNeededModels?: ReadonlyArray<LabsReconnectEntry> | undefined;
    readonly keyOwners?: ServerProvider["localKeyOwners"];
    /** False when Labs was not read, so what it lists cannot settle any key. */
    readonly labsCatalogVerified?: boolean | undefined;
  },
): LegacyLabsSelectionResolution {
  const trimmed = savedModel.trim();
  if (!trimmed || trimmed.toLowerCase() === "default") {
    return { kind: "unchanged", model: savedModel };
  }
  if (isAmbiguousLocalModelKey(trimmed, options?.keyOwners)) {
    return { kind: "cleared", reason: "ambiguous", previousModel: trimmed };
  }
  if (options?.labsCatalogVerified === false) {
    return { kind: "unchanged", model: savedModel };
  }

  const liveBuiltIn = models.filter((model) => !model.isCustom);
  const liveLabs = liveBuiltIn.filter((model) => isCanonicalLabsModelSlug(model.slug));
  const liveGeneric = liveBuiltIn.filter((model) => !isCanonicalLabsModelSlug(model.slug));

  if (liveLabs.some((model) => model.slug === trimmed)) {
    return { kind: "unchanged", model: trimmed };
  }
  if (isReconnectNeededLabsSlug(trimmed, options?.reconnectNeededModels)) {
    return { kind: "unchanged", model: savedModel };
  }

  const trimmedLower = trimmed.toLowerCase();
  // The server lists a legacy key as an alias only on the one endpoint it means.
  const aliasMatches = liveLabs.filter((model) =>
    nonSentinelAliases(model).some((alias) => alias.toLowerCase() === trimmedLower),
  );
  if (aliasMatches.length === 1) {
    return { kind: "migrated", model: aliasMatches[0]!.slug, previousModel: trimmed };
  }
  // Labs serves only an endpoint's current revision, so a republished endpoint replaces the saved one.
  const savedEndpointId = extractLabsEndpointId(trimmed);
  const republished = liveLabs.filter(
    (model) => savedEndpointId !== null && extractLabsEndpointId(model.slug) === savedEndpointId,
  );
  if (republished.length === 1) {
    return { kind: "migrated", model: republished[0]!.slug, previousModel: trimmed };
  }
  const keyOwners = options?.keyOwners;
  const ownedByLabs =
    keyOwners !== undefined &&
    Object.hasOwn(keyOwners, trimmedLower) &&
    keyOwners[trimmedLower]?.serverKind === "labs";
  if (!isReservedLabsModelKey(trimmed) && options?.isLabsInstance !== true && !ownedByLabs) {
    // A bare `<alias>@r<rev>` key may be another local server's: keep it as saved.
    return { kind: "unchanged", model: savedModel };
  }
  if (options?.reconnectNeededModels?.some((entry) => /^labs-reconnect:https?:/.test(entry.id))) {
    // A published descriptor that names no endpoint may be the saved one's.
    return { kind: "unchanged", model: savedModel };
  }

  const withoutLegacySuffixLower = trimmedLower.endsWith(LEGACY_LABS_SUFFIX)
    ? trimmedLower.slice(0, -LEGACY_LABS_SUFFIX.length)
    : trimmedLower;
  const savedAliasLower = extractLabsAliasPrefix(withoutLegacySuffixLower)?.toLowerCase() ?? null;

  // Count all Labs candidates matching this key by display base, alias prefix, or endpoint ID.
  let labsCandidateCount = 0;
  for (const model of liveLabs) {
    const modelBaseLower = liveLabsModelDisplayBase(model.name).toLowerCase();
    const modelAliasLower = extractLabsAliasPrefix(modelBaseLower)?.toLowerCase() ?? null;
    const modelEndpointId = extractLabsEndpointId(model.slug);
    const modelMatchesAlias = nonSentinelAliases(model).some(
      (alias) =>
        alias.toLowerCase() === trimmedLower || alias.toLowerCase() === withoutLegacySuffixLower,
    );
    if (
      modelMatchesAlias ||
      (withoutLegacySuffixLower.length > 0 &&
        (modelBaseLower === withoutLegacySuffixLower ||
          modelAliasLower === withoutLegacySuffixLower)) ||
      (savedAliasLower !== null &&
        (modelBaseLower === savedAliasLower || modelAliasLower === savedAliasLower)) ||
      (savedEndpointId !== null && modelEndpointId === savedEndpointId)
    ) {
      labsCandidateCount += 1;
    }
  }

  const genericExactMatches = liveGeneric.filter((model) => {
    const slugLower = model.slug.toLowerCase();
    const nameBaseLower = liveLabsModelDisplayBase(model.name).toLowerCase();
    return (
      slugLower === trimmedLower ||
      slugLower === withoutLegacySuffixLower ||
      slugLower.endsWith(`:${trimmedLower}`) ||
      nameBaseLower === trimmedLower
    );
  });

  if (aliasMatches.length > 1 || labsCandidateCount > 1) {
    return { kind: "cleared", reason: "ambiguous", previousModel: trimmed };
  }

  // Confirmed Labs origin with zero (or conflicting) live Labs match: clear rather than swapping.
  return {
    kind: "cleared",
    reason: genericExactMatches.length > 0 ? "ambiguous" : "zero_match",
    previousModel: trimmed,
  };
}

/**
 * The live Labs model of a saved entry's own endpoint. A key without an endpoint id recovers through
 * none, since another endpoint may have taken its name.
 */
export function findRecoveredLiveLabsModel<T extends LabsCompatModelOption>(
  savedEntry: { readonly slug: string },
  liveModels: ReadonlyArray<T>,
): T | null {
  const savedEndpointId = extractLabsEndpointId(savedEntry.slug);
  if (savedEndpointId === null) return null;
  return (
    liveModels.find(
      (model) =>
        !model.isCustom &&
        isCanonicalLabsModelSlug(model.slug) &&
        extractLabsEndpointId(model.slug) === savedEndpointId,
    ) ?? null
  );
}

/**
 * Whether a saved or custom model slug means a server-classified `reconnectNeededModels` entry. A
 * key that names no endpoint may mean another one, so only the server's own list matches it.
 */
export function isReconnectNeededLabsSlug(
  slug: string | null | undefined,
  reconnectNeededModels: ReadonlyArray<LabsReconnectEntry> | null | undefined,
): boolean {
  const trimmed = slug?.trim();
  if (!trimmed || !reconnectNeededModels || reconnectNeededModels.length === 0) {
    return false;
  }
  const trimmedLower = trimmed.toLowerCase();
  const slugEndpointId = extractLabsEndpointId(trimmed);

  for (const entry of reconnectNeededModels) {
    const savedKeys = [...(entry.savedSlugs ?? []), ...(entry.aliases ?? [])];
    if (savedKeys.some((saved) => saved.trim().toLowerCase() === trimmedLower)) {
      return true;
    }
    if (slugEndpointId !== null && extractLabsEndpointId(entry.id) === slugEndpointId) {
      return true;
    }
  }
  return false;
}
