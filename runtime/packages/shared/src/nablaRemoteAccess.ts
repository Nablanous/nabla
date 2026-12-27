/**
 * Remote browsers over the owner's tailnet (interface section 6b, Nabla D667). Off by default: the
 * owner turns it on per machine through the environment, and while it is off every proxied request
 * is refused. A peer that is not loopback is refused in either mode. The server's gate and the dev
 * web's (Vite) gate both decide here, so the two can never disagree about a request.
 */
import { NABLA_FRAME_ANCESTORS_ENV, parseFrameAncestors } from "./nablaIdentity.ts";
import {
  X_NABLA_RUNTIME_BASE_URL_HEADER,
  X_NABLA_RUNTIME_REMOTE_HEADER,
} from "./runtimeBasePath.ts";

export const NABLA_REMOTE_ORIGIN_ENV = "NABLA_REMOTE_ORIGIN";
export const NABLA_REMOTE_LOGINS_ENV = "NABLA_REMOTE_LOGINS";
export const NABLA_CONNECT_TUNNEL_SECRET_FILE_ENV = "NABLA_CONNECT_TUNNEL_SECRET_FILE";
export const NABLA_CONNECT_DIRECT_MODE_ENV = "NABLA_CONNECT_DIRECT_MODE";
export const X_NABLA_CONNECT_TUNNEL_HEADER = "x-nabla-connect-tunnel";
const CONNECT_MCP_BASE_HEADER = "x-nabla-connect-mcp-base";

export function connectMcpBase(headers: NablaRequestHeaders): string | undefined {
  const raw = headerValue(headers, CONNECT_MCP_BASE_HEADER);
  if (typeof raw !== "string" || !hasConnectTunnelHeader(headers)) return undefined;
  const url = URL.parse(raw);
  if (
    !url ||
    url.protocol !== "https:" ||
    raw !== url.origin + url.pathname ||
    !/^\/v1\/devices\/dev_[a-z2-7]{26}\/engine$/u.test(url.pathname)
  )
    return undefined;
  return raw;
}
export const NABLA_CONNECT_DIRECT_MODES = ["off", "private"] as const;
export type NablaConnectDirectMode = (typeof NABLA_CONNECT_DIRECT_MODES)[number];
const NABLA_EMBED_SECRET_FILE_ENV = "NABLA_EMBED_SECRET_FILE";

/** What remote access allows while it is on. */
export interface NablaRemoteAccess {
  /** The origin remote browsers use for the engine web (`URL.origin`). */
  readonly origin: string;
  /** Its host with the port as a browser writes it (`URL.host`). */
  readonly host: string;
  readonly hostname: string;
  /** Tailscale logins, matched exactly. */
  readonly logins: ReadonlySet<string>;
  /** The origins of `NABLA_FRAME_ANCESTORS`, exactly as listed. */
  readonly shellOrigins: ReadonlyArray<string>;
}

export type NablaRemoteAccessProblem =
  | "remote_origin_missing"
  | "invalid_remote_origin"
  | "invalid_remote_login"
  | "remote_needs_embed_secret"
  | "remote_needs_frame_ancestor";

/** The variable each problem names. The value is never echoed. */
export const NABLA_REMOTE_ACCESS_PROBLEM_VARIABLE: Readonly<
  Record<NablaRemoteAccessProblem, string>
> = {
  remote_origin_missing: NABLA_REMOTE_ORIGIN_ENV,
  invalid_remote_origin: NABLA_REMOTE_ORIGIN_ENV,
  invalid_remote_login: NABLA_REMOTE_LOGINS_ENV,
  remote_needs_embed_secret: NABLA_EMBED_SECRET_FILE_ENV,
  remote_needs_frame_ancestor: NABLA_FRAME_ANCESTORS_ENV,
};

export const NABLA_REMOTE_ACCESS_PROBLEM_MESSAGE: Readonly<
  Record<NablaRemoteAccessProblem, string>
> = {
  remote_origin_missing:
    "NABLA_REMOTE_LOGINS is set, so NABLA_REMOTE_ORIGIN must name the engine web's remote origin.",
  invalid_remote_origin:
    "NABLA_REMOTE_ORIGIN must be an https origin on a tailnet host name, such as https://my-pc.my-tailnet.ts.net:8444.",
  invalid_remote_login:
    "NABLA_REMOTE_LOGINS must list Tailscale logins such as name@example.com, separated by spaces.",
  remote_needs_embed_secret:
    "Remote access needs NABLA_EMBED_SECRET_FILE: remote browsers sign in only with Nabla's tickets.",
  remote_needs_frame_ancestor:
    "Remote access needs NABLA_FRAME_ANCESTORS to list the Nabla web's remote origin on the same host.",
};

/** The one line logged when an origin is set without logins. */
export const NABLA_REMOTE_LOGINS_EMPTY_MESSAGE =
  "Remote access is off: NABLA_REMOTE_LOGINS is empty.";

export type NablaRemoteAccessParse =
  | {
      readonly access: NablaRemoteAccess | undefined;
      /** True when an origin is set but no login is, which keeps remote access off. */
      readonly loginsEmpty: boolean;
      readonly problem?: undefined;
    }
  | { readonly access?: undefined; readonly problem: NablaRemoteAccessProblem };

const LOGIN_PATTERN = /^[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,253}$/u;
const HOSTNAME_PATTERN = /^[a-z0-9-]+(?:\.[a-z0-9-]+)+$/u;

const present = (value: string | undefined): string | undefined => {
  const trimmed = value?.trim();
  return trimmed === undefined || trimmed.length === 0 ? undefined : trimmed;
};

const isLoopbackHostname = (hostname: string) =>
  hostname === "localhost" || hostname.endsWith(".localhost");

/** An `https:` origin on a DNS host name that is not an IP literal or a loopback name. */
function remoteOrigin(raw: string): URL | undefined {
  if (!URL.canParse(raw)) return undefined;
  const url = new URL(raw);
  if (url.protocol !== "https:") return undefined;
  if (url.username !== "" || url.password !== "") return undefined;
  if (url.pathname !== "/" || url.search !== "" || url.hash !== "") return undefined;
  // Nothing but the origin as written (a stray `?` or `#`, or an explicit default port, is refused).
  const written = raw.toLowerCase();
  if (written !== url.origin && written !== `${url.origin}/`) return undefined;
  const { hostname } = url;
  if (!HOSTNAME_PATTERN.test(hostname)) return undefined;
  if (/^[\d.]+$/u.test(hostname) || isLoopbackHostname(hostname)) return undefined;
  return url;
}

/**
 * Reads the remote access settings (interface sections 3 and 6b). Empty values count as unset.
 * Remote access is on exactly when the origin is valid and at least one login is listed.
 */
export function parseNablaRemoteAccess(input: {
  readonly origin: string | undefined;
  readonly logins: string | undefined;
  readonly frameAncestors: string | undefined;
  readonly embedSecretFile: string | undefined;
}): NablaRemoteAccessParse {
  const rawOrigin = present(input.origin);
  const rawLogins = present(input.logins);
  if (rawOrigin === undefined) {
    return rawLogins === undefined
      ? { access: undefined, loginsEmpty: false }
      : { problem: "remote_origin_missing" };
  }
  const url = remoteOrigin(rawOrigin);
  if (url === undefined) return { problem: "invalid_remote_origin" };
  if (rawLogins === undefined) return { access: undefined, loginsEmpty: true };
  const logins = rawLogins.split(/\s+/u);
  if (!logins.every((login) => LOGIN_PATTERN.test(login))) {
    return { problem: "invalid_remote_login" };
  }
  if (present(input.embedSecretFile) === undefined) return { problem: "remote_needs_embed_secret" };
  const rawAncestors = present(input.frameAncestors);
  if (rawAncestors === undefined) return { problem: "remote_needs_frame_ancestor" };
  const shellOrigins = parseFrameAncestors(rawAncestors);
  const hasRemoteShell = shellOrigins.some((origin) => {
    const shell = new URL(origin);
    return (
      shell.protocol === "https:" && shell.hostname === url.hostname && shell.origin !== url.origin
    );
  });
  if (!hasRemoteShell) return { problem: "remote_needs_frame_ancestor" };
  return {
    access: {
      origin: url.origin,
      host: url.host,
      hostname: url.hostname,
      logins: new Set(logins),
      shellOrigins,
    },
    loginsEmpty: false,
  };
}

const REMOTE_ENV_NAMES: ReadonlySet<string> = new Set([
  NABLA_REMOTE_ORIGIN_ENV,
  NABLA_REMOTE_LOGINS_ENV,
  NABLA_CONNECT_TUNNEL_SECRET_FILE_ENV,
  NABLA_CONNECT_DIRECT_MODE_ENV,
]);

/**
 * The value of `name` in `environment`, in any case, as Windows reads it. Undefined when unset.
 */
export function readEnvironmentName(
  environment: Readonly<Record<string, string | undefined>>,
  name: string,
): string | undefined {
  for (const key of Object.keys(environment)) {
    if (key.toUpperCase() === name) return environment[key];
  }
  return undefined;
}

/**
 * Removes from `merged` the remote access names (in any case) that `launch` did not hold, so a
 * `.env` merged under the launch environment never turns remote access on.
 */
export function keepLaunchRemoteNames(
  merged: Record<string, string | undefined>,
  launch: Readonly<Record<string, string | undefined>>,
): void {
  for (const key of Object.keys(merged)) {
    const name = key.toUpperCase();
    if (REMOTE_ENV_NAMES.has(name) && readEnvironmentName(launch, name) === undefined) {
      delete merged[key];
    }
  }
}

/** Header names as a lower-case record, values as Node gives them. */
export type NablaRequestHeaders = Readonly<
  Record<string, string | ReadonlyArray<string> | undefined>
>;

const PROXY_HEADER_NAMES: ReadonlySet<string> = new Set([
  "forwarded",
  "x-forwarded-for",
  "x-forwarded-host",
  "x-forwarded-proto",
  "x-real-ip",
  "cf-connecting-ip",
  "cf-ray",
  "via",
]);
const PROXY_HEADER_PREFIXES = ["x-forwarded-", "x-original-", "tailscale-", "ngrok-", "cf-"];

const isProxyHeaderName = (name: string) =>
  PROXY_HEADER_NAMES.has(name) || PROXY_HEADER_PREFIXES.some((prefix) => name.startsWith(prefix));

const presentHeaderNames = (headers: NablaRequestHeaders) =>
  Object.keys(headers)
    .filter((name) => headers[name] !== undefined)
    .map((name) => name.toLowerCase());

/**
 * A request a local proxy relayed: it carries a forwarding or tunnel marker. `tailscale serve`
 * connects from loopback, so only these headers tell such a request from one made on this machine.
 */
export function isProxiedRequest(headers: NablaRequestHeaders): boolean {
  return presentHeaderNames(headers).some(
    (name) => isProxyHeaderName(name) || name === X_NABLA_CONNECT_TUNNEL_HEADER,
  );
}

/** Whether the request carries the Nabla Connect tunnel header (Mode 3 indicator). */
export function hasConnectTunnelHeader(headers: NablaRequestHeaders): boolean {
  return presentHeaderNames(headers).includes(X_NABLA_CONNECT_TUNNEL_HEADER);
}

/**
 * The single trimmed non-empty value of `x-nabla-connect-tunnel`, else undefined.
 * Repeated headers or comma-joined values are rejected so an attacker cannot smuggle a second value.
 */
export function singleConnectTunnelHeader(headers: NablaRequestHeaders): string | undefined {
  const value = headerValue(headers, X_NABLA_CONNECT_TUNNEL_HEADER);
  if (typeof value !== "string") return undefined;
  if (value.includes(",")) return undefined;
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : undefined;
}

// What `tailscale serve` adds on its own; any other marker means another proxy is in the path.
const TAILSCALE_SERVE_HEADER_NAMES: ReadonlySet<string> = new Set([
  "x-forwarded-for",
  "x-forwarded-host",
  "x-forwarded-proto",
  "tailscale-user-login",
  "tailscale-user-name",
  "tailscale-user-profile-pic",
  "tailscale-headers-info",
]);

export const REFUSED_PATHS: ReadonlyArray<string> = [
  "/oauth",
  "/mcp",
  "/api/nabla",
  "/api/connect",
  "/api/nabla-engine-connect",
  "/api/guest",
  "/api/hooks",
  "/api/auth/pairing-token",
  "/api/auth/connect-devices",
  "/connect-agent",
  "/approve-agent",
];
export const REFUSED_PATH_PREFIX = "/.well-known/oauth-";

/**
 * Defense-in-depth blocklist for Mode 3 (Connect Tunneled) and Mode 4 (Direct Private) (D684).
 * Everything not in the strict Connect allowlist is also denied by default.
 */
const CONNECT_REFUSED_EXACT_PATHS: ReadonlyArray<string> = ["/"];
const CONNECT_REFUSED_PATHS: ReadonlyArray<string> = [
  "/api/nabla",
  "/api/connect",
  "/api/nabla-engine-connect",
  "/api/guest",
  "/api/hooks",
  "/connect-agent",
  "/approve-agent",
  "/api/auth/bootstrap",
  "/api/auth/connect-devices",
  "/api/auth/browser-session",
  "/pair",
  "/settings",
  "/index.html",
];

export type NablaRemoteAccessMode =
  | "direct_local"
  | "tailscale_remote_browser"
  | "connect_tunneled"
  | "connect_direct_private";

/** Whether the classified mode is a Nabla Connect remote mode (Mode 3 or Mode 4). */
export const isConnectAccessMode = (
  mode: NablaRemoteAccessMode | "untrusted_peer" | undefined,
): mode is "connect_tunneled" | "connect_direct_private" =>
  mode === "connect_tunneled" || mode === "connect_direct_private";

export interface NablaConnectRemoteOptions {
  /** Direct private-network mode: `"private"` allows Mode 4 private peers; default `"off"`. */
  readonly directMode?: NablaConnectDirectMode;
  /**
   * Whether `x-nabla-connect-tunnel` passed timing-safe verification against the host's per-boot
   * secret file. Defaults to `false` (fail-closed; never falls back to Mode 1).
   */
  readonly tunnelSecretValid?: boolean;
}

export type NablaRemoteRefusalReason =
  /** A proxied request while remote access is off. */
  | "remote_off"
  /** A TCP peer that is not loopback (or not an allowed private peer in Mode 4). */
  | "not_loopback_peer"
  | "funnel"
  | "foreign_proxy"
  | "login"
  | "forwarded_for"
  | "forwarded_proto"
  | "forwarded_host"
  | "origin"
  | "authorization"
  | "path"
  /** Mode 3 `x-nabla-connect-tunnel` header present but secret missing, empty, or mismatched. */
  | "connect_tunnel_invalid"
  /** Mode 3/4 path explicitly blocklisted or outside the strict Connect allowlist. */
  | "connect_path_refused"
  /** Mode 3/4 request carried a Cookie header (cookies are never accepted over Nabla Connect). */
  | "connect_cookie_refused";

export interface NablaRemoteRequest {
  readonly method: string;
  /** The request target as received: a path with an optional query. */
  readonly path: string;
  readonly upgrade: boolean;
  /** The TCP peer's address. */
  readonly peerAddress: string | undefined;
  readonly headers: NablaRequestHeaders;
}

const headerValue = (headers: NablaRequestHeaders, name: string) => {
  for (const key of Object.keys(headers)) {
    if (key.toLowerCase() === name) return headers[key];
  }
  return undefined;
};

/** Every value of a header; Node joins repeated headers with `,`, so a `,` counts as several. */
const headerValues = (headers: NablaRequestHeaders, name: string): ReadonlyArray<string> => {
  const value = headerValue(headers, name);
  if (value === undefined) return [];
  const raw: ReadonlyArray<string> = typeof value === "string" ? [value] : value;
  return raw.flatMap((entry) => entry.split(",")).map((entry) => entry.trim());
};

const singleHeader = (headers: NablaRequestHeaders, name: string): string | undefined => {
  const values = headerValues(headers, name);
  return values.length === 1 ? values[0] : undefined;
};

const hasNonEmptyCookieHeader = (headers: NablaRequestHeaders): boolean => {
  const value = headerValue(headers, "cookie");
  if (value === undefined) return false;
  const raw: ReadonlyArray<string> = typeof value === "string" ? [value] : value;
  return raw.some((entry) => entry.trim().length > 0);
};

const ipv4Octets = (value: string): ReadonlyArray<number> | undefined => {
  if (!/^\d{1,3}(?:\.\d{1,3}){3}$/u.test(value)) return undefined;
  const octets = value.split(".").map(Number);
  return octets.every((octet) => octet <= 255) ? octets : undefined;
};

/**
 * The eight 16-bit groups of an IPv6 address (plain hex or mixed IPv4-mapped dotted-quad form,
 * both compressed and fully expanded), else undefined. Rejects zone IDs (`%...`).
 */
const ipv6Groups = (value: string): ReadonlyArray<number> | undefined => {
  const lower = value.toLowerCase();
  if (lower.includes("%")) return undefined;
  if (lower.includes(".")) {
    const lastColon = lower.lastIndexOf(":");
    if (lastColon === -1) return undefined;
    const octets = ipv4Octets(lower.slice(lastColon + 1));
    if (octets === undefined) return undefined;
    const high = ((octets[0]! << 8) | octets[1]!).toString(16);
    const low = ((octets[2]! << 8) | octets[3]!).toString(16);
    return ipv6Groups(`${lower.slice(0, lastColon + 1)}${high}:${low}`);
  }
  if (!/^[0-9a-f:]+$/u.test(lower)) return undefined;
  const halves = lower.split("::");
  if (halves.length > 2) return undefined;
  const parse = (part: string) => (part.length === 0 ? [] : part.split(":"));
  const head = parse(halves[0] ?? "");
  const tail = halves.length === 2 ? parse(halves[1] ?? "") : [];
  const groups = [...head, ...tail];
  if (!groups.every((group) => /^[0-9a-f]{1,4}$/u.test(group))) return undefined;
  if (halves.length === 1 ? groups.length !== 8 : groups.length > 7) return undefined;
  const zeros = Array.from({ length: 8 - groups.length }, () => "0");
  return [...head, ...zeros, ...tail].map((group) => Number.parseInt(group, 16));
};

const mappedIpv4OctetsFromGroups = (
  groups: ReadonlyArray<number>,
): ReadonlyArray<number> | undefined => {
  if (
    groups[0] === 0 &&
    groups[1] === 0 &&
    groups[2] === 0 &&
    groups[3] === 0 &&
    groups[4] === 0 &&
    groups[5] === 0xffff
  ) {
    const high = groups[6]!;
    const low = groups[7]!;
    return [high >>> 8, high & 0xff, low >>> 8, low & 0xff];
  }
  return undefined;
};

const normalizeIpCandidate = (address: string | undefined): string | undefined => {
  if (address === undefined) return undefined;
  const trimmed = address.trim().replace(/^\[(.*)\]$/u, "$1");
  return trimmed.length > 0 ? trimmed : undefined;
};

/**
 * Loopback address in IPv4 (`127.0.0.0/8`), IPv6 (`::1`, expanded or compressed), or
 * IPv4-mapped IPv6 (`::ffff:127.0.0.1`, hex, or expanded) form.
 */
export function isLoopbackAddress(address: string | undefined): boolean {
  const ip = normalizeIpCandidate(address);
  if (ip === undefined) return false;
  const octets = ipv4Octets(ip);
  if (octets !== undefined) return octets[0] === 127;
  const groups = ipv6Groups(ip);
  if (groups === undefined) return false;
  const mapped = mappedIpv4OctetsFromGroups(groups);
  if (mapped !== undefined) return mapped[0] === 127;
  return (
    groups[0] === 0 &&
    groups[1] === 0 &&
    groups[2] === 0 &&
    groups[3] === 0 &&
    groups[4] === 0 &&
    groups[5] === 0 &&
    groups[6] === 0 &&
    groups[7] === 1
  );
}

const isLoopbackPeer = isLoopbackAddress;

const isPrivateIpv4Octets = (octets: ReadonlyArray<number>): boolean => {
  const [first = 0, second = 0] = octets;
  // RFC1918: 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16
  if (first === 10) return true;
  if (first === 172 && second >= 16 && second <= 31) return true;
  if (first === 192 && second === 168) return true;
  // Tailscale CGNAT: 100.64.0.0/10
  if (first === 100 && second >= 64 && second <= 127) return true;
  return false;
};

/**
 * Private non-loopback network address allowed for Mode 4 Direct Private Connect (D684):
 * RFC1918, Tailscale CGNAT (`100.64.0.0/10`), and IPv6 ULA (`fc00::/7`); rejects loopback,
 * link-local (`169.254.0.0/16`, `fe80::/10`), multicast, unspecified, and public IPs.
 */
export function isPrivateNetworkAddress(address: string | undefined): boolean {
  const trimmed = normalizeIpCandidate(address);
  if (trimmed === undefined) return false;
  const octets = ipv4Octets(trimmed);
  if (octets !== undefined) return isPrivateIpv4Octets(octets);
  const groups = ipv6Groups(trimmed);
  if (groups === undefined) return false;
  const mapped = mappedIpv4OctetsFromGroups(groups);
  if (mapped !== undefined) return isPrivateIpv4Octets(mapped);
  // IPv6 ULA: fc00::/7 (excludes fe80::/10 link-local, ::1 loopback, ff00::/8 multicast, 2000::/3 global).
  return (groups[0]! & 0xfe00) === 0xfc00;
}

/**
 * Loopback or private-network address (RFC1918, Tailscale CGNAT `100.64.0.0/10`, IPv6 ULA
 * `fc00::/7`, and IPv4-mapped IPv6 forms), excluding link-local, unspecified, multicast, and public.
 * Shared across both TCP socket filtering and HTTP Mode 4 classification.
 */
export function isPrivateOrLoopbackNetworkAddress(address: string | undefined): boolean {
  return isLoopbackAddress(address) || isPrivateNetworkAddress(address);
}

/** One address in Tailscale's ranges: `100.64.0.0/10` or `fd7a:115c:a1e0::/48`. */
const isTailnetAddress = (value: string) => {
  const octets = ipv4Octets(value);
  if (octets !== undefined) {
    const [first = 0, second = 0] = octets;
    return first === 100 && second >= 64 && second <= 127;
  }
  const groups = ipv6Groups(value);
  return (
    groups !== undefined && groups[0] === 0xfd7a && groups[1] === 0x115c && groups[2] === 0xa1e0
  );
};

/** Every form of the path a router could act on, in lower case. */
const pathForms = (target: string): ReadonlyArray<string> | undefined => {
  const path = target.split("?", 1)[0]?.split("#", 1)[0] ?? "";
  if (!path.startsWith("/")) return undefined;
  let decoded: string;
  try {
    decoded = decodeURIComponent(path);
  } catch {
    return undefined;
  }
  const forms = new Set<string>();
  for (const form of [path, decoded]) {
    const lower = form.toLowerCase();
    const collapsed = lower.replace(/\/{2,}/gu, "/");
    for (const variant of [lower, collapsed]) {
      forms.add(variant);
      // A router may end a segment at `;`.
      forms.add(variant.split(";", 1)[0] ?? variant);
    }
  }
  return [...forms];
};

const isRefusedPath = (form: string) =>
  form.startsWith(REFUSED_PATH_PREFIX) ||
  REFUSED_PATHS.some((path) => form === path || form.startsWith(`${path}/`));

const isConnectRefusedPath = (form: string): boolean =>
  CONNECT_REFUSED_EXACT_PATHS.includes(form) ||
  CONNECT_REFUSED_PATHS.some((path) => form === path || form.startsWith(`${path}/`));

const READ_METHODS: ReadonlySet<string> = new Set(["GET", "HEAD", "OPTIONS"]);
const POST_METHODS: ReadonlySet<string> = new Set(["POST", "OPTIONS"]);
const WS_METHODS: ReadonlySet<string> = new Set(["GET", "OPTIONS"]);
const MCP_METHODS: ReadonlySet<string> = new Set(["GET", "POST", "DELETE", "OPTIONS"]);
const ORCHESTRATION_THREAD_SUBROUTES: ReadonlySet<string> = new Set([
  "transcript",
  "bounded",
  "history",
]);

const hasUnsafePathSyntax = (rawPath: string, decodedPath: string): boolean => {
  for (const candidate of [rawPath, decodedPath]) {
    if (
      candidate.includes("\\") ||
      candidate.includes("\0") ||
      candidate.includes(";") ||
      candidate.includes("//") ||
      /(?:^|\/)\.\.?(?:\/|$)/u.test(candidate)
    ) {
      return true;
    }
  }
  // Reject double-encoded traversal or separator smuggling (e.g. %252e%252e, %252f).
  try {
    const doubleDecoded = decodeURIComponent(decodedPath);
    if (
      doubleDecoded.includes("\\") ||
      doubleDecoded.includes("\0") ||
      /(?:^|\/)\.\.(?:\/|$)/u.test(doubleDecoded)
    ) {
      return true;
    }
  } catch {
    // Non-URI literal '%' after a single decode is harmless once raw/decoded checks pass.
  }
  return false;
};

/**
 * Case-accurate match against actual registered Engine API/WS/MCP/asset routes for Mode 3 & 4.
 * Unregistered prefixes, mismatched HTTP methods, extra segments, and case-variants of static
 * route segments are strictly rejected so nothing can fall through to the static UI handler.
 */
const matchesConnectAllowlist = (method: string, path: string): boolean => {
  // Public discovery (GET / HEAD / OPTIONS)
  if (
    path === "/.well-known/nabla-engine/environment" ||
    path === "/.well-known/oauth-protected-resource" ||
    path === "/.well-known/oauth-protected-resource/mcp" ||
    path === "/.well-known/oauth-authorization-server"
  ) {
    return READ_METHODS.has(method);
  }
  // OAuth & MCP OAuth endpoints (Client pairing token exchange + PeerLinks MCP OAuth)
  if (
    path === "/oauth/token" ||
    path === "/oauth/mcp/register" ||
    path === "/oauth/mcp/approval" ||
    path === "/oauth/mcp/decision" ||
    path === "/oauth/mcp/token"
  ) {
    return POST_METHODS.has(method);
  }
  if (path === "/oauth/mcp/authorize") {
    return READ_METHODS.has(method);
  }
  // Engine auth routes (Bearer / DPoP only; Cookie header rejected separately)
  if (path === "/api/auth/session") {
    return READ_METHODS.has(method);
  }
  if (
    path === "/api/auth/websocket-ticket" ||
    path === "/api/auth/websocket-ticket/rpc" ||
    path === "/api/auth/websocket-ticket/media" ||
    path === "/api/auth/clients/revoke" ||
    path === "/api/auth/clients/revoke-others" ||
    path === "/api/auth/pairing-token" ||
    path === "/api/auth/pairing-links/revoke"
  ) {
    return POST_METHODS.has(method);
  }
  // WebSocket RPC & MCP Streamable HTTP
  if (path === "/ws") {
    return WS_METHODS.has(method);
  }
  if (path === "/mcp") {
    return MCP_METHODS.has(method);
  }
  // Authenticated remote Engine client HTTP routes (shell/thread/project/diff snapshots)
  if (path === "/api/orchestration/shell" || path === "/api/projects") {
    return READ_METHODS.has(method);
  }
  if (path.startsWith("/api/orchestration/threads/")) {
    const segments = path.slice("/api/orchestration/threads/".length).split("/");
    if (segments.length === 1 && segments[0]!.length > 0) {
      return READ_METHODS.has(method);
    }
    if (
      segments.length === 2 &&
      segments[0]!.length > 0 &&
      ORCHESTRATION_THREAD_SUBROUTES.has(segments[1]!)
    ) {
      return READ_METHODS.has(method);
    }
    return false;
  }
  if (path === "/api/projects/mutate" || path === "/api/pull-requests/diff") {
    return POST_METHODS.has(method);
  }
  // Signed attachment uploads (POST /api/attachments/upload/<token>)
  if (path.startsWith("/api/attachments/upload/")) {
    const token = path.slice("/api/attachments/upload/".length);
    return token.length > 0 && !token.includes("/") && POST_METHODS.has(method);
  }
  // Signed assets (GET /api/assets/<token>/<name...>)
  if (path.startsWith("/api/assets/")) {
    const suffix = path.slice("/api/assets/".length);
    const separatorIndex = suffix.indexOf("/");
    return separatorIndex > 0 && separatorIndex < suffix.length - 1 && READ_METHODS.has(method);
  }
  return false;
};

/**
 * Strict Mode 3 & Mode 4 path policy (D684): explicit defense-in-depth blocklist plus strict
 * default-deny, case-accurate allowlist covering only actual registered Engine Connect,
 * OAuth/MCP, RPC, and signed asset routes.
 */
export function isConnectAllowedRequest(method: string, target: string): boolean {
  const rawPath = target.split("?", 1)[0]?.split("#", 1)[0] ?? "";
  if (!rawPath.startsWith("/")) return false;
  let decodedPath: string;
  try {
    decodedPath = decodeURIComponent(rawPath);
  } catch {
    return false;
  }
  if (hasUnsafePathSyntax(rawPath, decodedPath)) return false;
  const forms = pathForms(target);
  if (forms === undefined || forms.some(isConnectRefusedPath)) return false;
  const upperMethod = method.toUpperCase();
  return (
    matchesConnectAllowlist(upperMethod, rawPath) &&
    matchesConnectAllowlist(upperMethod, decodedPath)
  );
}

/** Classifies a request into one of the 4 Nabla access modes (or `"untrusted_peer"`). */
export function classifyNablaRemoteMode(
  request: Pick<NablaRemoteRequest, "peerAddress" | "headers">,
  directMode: NablaConnectDirectMode = "off",
): NablaRemoteAccessMode | "untrusted_peer" {
  if (isLoopbackPeer(request.peerAddress)) {
    if (hasConnectTunnelHeader(request.headers)) return "connect_tunneled";
    const names = presentHeaderNames(request.headers);
    if (names.some(isProxyHeaderName)) return "tailscale_remote_browser";
    return "direct_local";
  }
  if (directMode === "private" && isPrivateNetworkAddress(request.peerAddress)) {
    return "connect_direct_private";
  }
  return "untrusted_peer";
}

/**
 * Why the 4-mode gate (D667 remote browser + D684 Connect) refuses a request, or undefined:
 * Mode 3 (`x-nabla-connect-tunnel`) never falls back to Mode 1 when secret verification fails;
 * Modes 3 & 4 enforce the strict Connect path allowlist and reject non-empty Cookie headers.
 */
export function nablaRemoteRefusal(
  request: NablaRemoteRequest,
  access: NablaRemoteAccess | undefined,
  connect?: NablaConnectRemoteOptions,
): NablaRemoteRefusalReason | undefined {
  const mode = classifyNablaRemoteMode(request, connect?.directMode ?? "off");
  const { headers } = request;

  if (mode === "untrusted_peer") return "not_loopback_peer";
  if (headerValue(headers, CONNECT_MCP_BASE_HEADER) !== undefined) {
    if (mode !== "connect_tunneled" || !connectMcpBase(headers)) return "foreign_proxy";
    const path = request.path;
    if (
      ![
        "/mcp",
        "/.well-known/oauth-protected-resource/mcp",
        "/.well-known/oauth-authorization-server",
        "/oauth/mcp/register",
        "/oauth/mcp/approval",
        "/oauth/mcp/decision",
        "/oauth/mcp/token",
      ].includes(path)
    )
      return "connect_path_refused";
    if (
      headerValue(headers, "origin") !== undefined ||
      (path !== "/mcp" && headerValue(headers, "authorization") !== undefined)
    )
      return "foreign_proxy";
  }
  if (mode === "direct_local") {
    const hasRuntimeBaseUrl = headerValue(headers, X_NABLA_RUNTIME_BASE_URL_HEADER) !== undefined;
    const hasRuntimeRemote = headerValue(headers, X_NABLA_RUNTIME_REMOTE_HEADER) !== undefined;
    if (hasRuntimeRemote && !hasRuntimeBaseUrl) return "foreign_proxy";
    if (hasRuntimeBaseUrl || hasRuntimeRemote) {
      const forms = pathForms(request.path);
      if (forms === undefined || forms.some(isRefusedPath)) return "path";
    }
    return undefined;
  }

  if (mode === "connect_tunneled") {
    if (connect?.tunnelSecretValid !== true) return "connect_tunnel_invalid";
    if (hasNonEmptyCookieHeader(headers)) return "connect_cookie_refused";
    if (!isConnectAllowedRequest(request.method, request.path)) return "connect_path_refused";
    return undefined;
  }

  if (mode === "connect_direct_private") {
    if (hasConnectTunnelHeader(headers)) return "connect_tunnel_invalid";
    if (presentHeaderNames(headers).some(isProxyHeaderName)) return "foreign_proxy";
    if (hasNonEmptyCookieHeader(headers)) return "connect_cookie_refused";
    if (!isConnectAllowedRequest(request.method, request.path)) return "connect_path_refused";
    return undefined;
  }

  // Mode 2: D667 Tailscale Remote Browser (unchanged)
  const names = presentHeaderNames(headers);
  if (access === undefined) return "remote_off";

  if (names.includes("tailscale-funnel-request")) return "funnel";
  if (names.some((name) => isProxyHeaderName(name) && !TAILSCALE_SERVE_HEADER_NAMES.has(name))) {
    return "foreign_proxy";
  }
  const login = singleHeader(headers, "tailscale-user-login");
  if (login === undefined || !LOGIN_PATTERN.test(login) || !access.logins.has(login)) {
    return "login";
  }
  const forwardedFor = singleHeader(headers, "x-forwarded-for");
  if (forwardedFor === undefined || !isTailnetAddress(forwardedFor)) return "forwarded_for";
  if (singleHeader(headers, "x-forwarded-proto") !== "https") return "forwarded_proto";
  if (singleHeader(headers, "x-forwarded-host")?.toLowerCase() !== access.host) {
    return "forwarded_host";
  }
  const origins = headerValues(headers, "origin");
  const method = request.method.toUpperCase();
  if (origins.length === 0) {
    if (request.upgrade || (method !== "GET" && method !== "HEAD")) return "origin";
  } else if (origins.length !== 1 || origins[0]?.toLowerCase() !== access.origin) {
    return "origin";
  }
  if (names.includes("authorization")) return "authorization";
  const forms = pathForms(request.path);
  if (forms === undefined || forms.some(isRefusedPath)) return "path";
  return undefined;
}

const NABLA_REMOTE_REFUSED_CODE = "remote_refused";
const NABLA_REMOTE_REFUSED_MESSAGE = "This engine does not accept this remote request.";

/** The interface section 4 error body a refused remote request gets, with status 403. */
const NABLA_REMOTE_REFUSED_BODY = {
  error: { code: NABLA_REMOTE_REFUSED_CODE, message: NABLA_REMOTE_REFUSED_MESSAGE },
  detail: NABLA_REMOTE_REFUSED_MESSAGE,
} as const;

const NABLA_LOOPBACK_ONLY_CODE = "loopback_only";
const NABLA_LOOPBACK_ONLY_MESSAGE =
  "This route only answers requests made directly from this machine.";

/**
 * The section 4 error body, with status 403, of the section 6 routes' `loopback_only`, which every
 * refused request gets while remote access is off.
 */
export const NABLA_LOOPBACK_ONLY_BODY = {
  error: { code: NABLA_LOOPBACK_ONLY_CODE, message: NABLA_LOOPBACK_ONLY_MESSAGE },
  detail: NABLA_LOOPBACK_ONLY_MESSAGE,
} as const;

const NABLA_CONNECT_TUNNEL_INVALID_MESSAGE =
  "The Nabla Connect tunnel header is missing or invalid.";
export const NABLA_CONNECT_TUNNEL_INVALID_BODY = {
  error: { code: "connect_tunnel_invalid", message: NABLA_CONNECT_TUNNEL_INVALID_MESSAGE },
  detail: NABLA_CONNECT_TUNNEL_INVALID_MESSAGE,
} as const;

const NABLA_CONNECT_PATH_REFUSED_MESSAGE = "This route is not available over Nabla Connect.";
export const NABLA_CONNECT_PATH_REFUSED_BODY = {
  error: { code: "connect_path_refused", message: NABLA_CONNECT_PATH_REFUSED_MESSAGE },
  detail: NABLA_CONNECT_PATH_REFUSED_MESSAGE,
} as const;

const NABLA_CONNECT_COOKIE_REFUSED_MESSAGE =
  "Cookie authentication is not allowed over Nabla Connect.";
export const NABLA_CONNECT_COOKIE_REFUSED_BODY = {
  error: { code: "connect_cookie_refused", message: NABLA_CONNECT_COOKIE_REFUSED_MESSAGE },
  detail: NABLA_CONNECT_COOKIE_REFUSED_MESSAGE,
} as const;

export type NablaRefusalErrorBody =
  | typeof NABLA_LOOPBACK_ONLY_BODY
  | typeof NABLA_REMOTE_REFUSED_BODY
  | typeof NABLA_CONNECT_TUNNEL_INVALID_BODY
  | typeof NABLA_CONNECT_PATH_REFUSED_BODY
  | typeof NABLA_CONNECT_COOKIE_REFUSED_BODY;

/**
 * The body of a refusal: specific D684 Connect codes for Connect refusals, else `loopback_only`
 * while D667 remote browser access is off, or `remote_refused` while it is on.
 */
export const nablaRefusalBody = (
  access: NablaRemoteAccess | undefined,
  reason?: NablaRemoteRefusalReason,
): NablaRefusalErrorBody => {
  switch (reason) {
    case "connect_tunnel_invalid":
      return NABLA_CONNECT_TUNNEL_INVALID_BODY;
    case "connect_path_refused":
      return NABLA_CONNECT_PATH_REFUSED_BODY;
    case "connect_cookie_refused":
      return NABLA_CONNECT_COOKIE_REFUSED_BODY;
    default:
      return access === undefined ? NABLA_LOOPBACK_ONLY_BODY : NABLA_REMOTE_REFUSED_BODY;
  }
};
