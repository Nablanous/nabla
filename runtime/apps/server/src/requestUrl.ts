import {
  connectMcpBase,
  hasConnectTunnelHeader,
  isLoopbackAddress,
  isProxiedRequest,
} from "@nabla-engine/shared/nablaRemoteAccess";
import {
  joinBasePathname,
  normalizeBasePathname,
  normalizeRuntimeBasePathStrict,
  parseTrustedRuntimeBaseUrl,
  X_NABLA_RUNTIME_BASE_URL_HEADER,
} from "@nabla-engine/shared/runtimeBasePath";
import * as Option from "effect/Option";
import { HttpServerRequest } from "effect/http";

export interface PublicRequestUrlOptions {
  /**
   * Optional configured mount prefix (e.g. `"/api/runtime"`). When non-empty,
   * any proxy-supplied mount prefix must match it.
   */
  readonly expectedBasePath?: string | undefined;
}

const readPeerAddress = (request: HttpServerRequest.HttpServerRequest): string | undefined => {
  if (Option.isOption(request.peerAddress) && Option.isSome(request.peerAddress)) {
    return request.peerAddress.value;
  }
  const source = request.source;
  if (!source || typeof source !== "object") {
    return undefined;
  }
  const candidate = source as {
    readonly remoteAddress?: string | null;
    readonly socket?: {
      readonly remoteAddress?: string | null;
    };
  };
  const address = candidate.socket?.remoteAddress ?? candidate.remoteAddress;
  return typeof address === "string" && address.trim().length > 0 ? address.trim() : undefined;
};

const isTrustedLoopbackPeer = (request: HttpServerRequest.HttpServerRequest): boolean =>
  isLoopbackAddress(readPeerAddress(request));

// 공개 주소는 검증된 Connect 터널에서 PC가 덧붙인다. 외부의 전달 헤더는 사용하지 않는다.
export const relayMcpIssuer = (request: HttpServerRequest.HttpServerRequest) =>
  isTrustedLoopbackPeer(request) ? connectMcpBase(request.headers) : undefined;

export const mcpIssuer = (request: HttpServerRequest.HttpServerRequest) =>
  relayMcpIssuer(request) ??
  Option.match(publicRequestUrl(request), {
    onNone: () => "http://localhost",
    onSome: (url) => url.origin + (trustedForwardedPrefix(request) ?? ""),
  });

export const mcpResourceMetadataUrl = (request: HttpServerRequest.HttpServerRequest) => {
  const issuer = new URL(mcpIssuer(request));
  const mount = issuer.pathname === "/" ? "" : issuer.pathname;
  return `${issuer.origin}/.well-known/oauth-protected-resource${mount}/mcp`;
};

const singleTrimmedHeader = (value: string | undefined): string | undefined => {
  if (value === undefined || value.includes(",") || /[\r\n]/u.test(value)) {
    return undefined;
  }
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : undefined;
};

const parseForwardedHost = (raw: string): string | undefined => {
  if (/[\s/?#@\\]/u.test(raw)) {
    return undefined;
  }
  try {
    const parsed = new URL(`http://${raw}`);
    if (
      parsed.username !== "" ||
      parsed.password !== "" ||
      parsed.pathname !== "/" ||
      parsed.search !== "" ||
      parsed.hash !== "" ||
      parsed.host === ""
    ) {
      return undefined;
    }
    return parsed.host;
  } catch {
    return undefined;
  }
};

const parseForwardedProto = (raw: string): "http:" | "https:" | undefined => {
  const lower = raw.toLowerCase();
  if (lower === "http") return "http:";
  if (lower === "https") return "https:";
  return undefined;
};

/**
 * `HttpServerRequest.toURL` honoring `X-Forwarded-Proto: https` (except for known
 * non-loopback peers) while keeping internal engine pathnames unprefixed for route
 * matching. Use {@link publicRequestUrl} for DPoP.
 */
export const requestUrl = (request: HttpServerRequest.HttpServerRequest): Option.Option<URL> => {
  const peer = readPeerAddress(request);
  const canTrustForwardedProto = peer === undefined || isLoopbackAddress(peer);
  return HttpServerRequest.toURL(
    canTrustForwardedProto &&
      request.headers["x-forwarded-proto"] === "https" &&
      request.protocol !== "https"
      ? request.modify({ protocol: "https" })
      : request,
  );
};

/**
 * Reconstructs the public URL behind a trusted loopback proxy (`X-Nabla-Runtime-Base-Url`
 * on direct loopback, or `X-Forwarded-Proto`/`Host`/`Prefix` outside Connect tunnels).
 * Fail-closed for non-loopback peers, missing peer addresses, and tunneled Connect requests.
 */
export const publicRequestUrl = (
  request: HttpServerRequest.HttpServerRequest,
  options?: PublicRequestUrlOptions,
): Option.Option<URL> => {
  const base = requestUrl(request);
  if (Option.isNone(base)) {
    return Option.none();
  }

  const expectedBasePath = normalizeBasePathname(options?.expectedBasePath ?? "");
  if (!isTrustedLoopbackPeer(request)) {
    return base;
  }

  // Contract 1: Nabla's same-machine single-origin reverse proxy.
  // Ignored whenever any external forwarding or tunnel marker is present so
  // Mode 2 (Tailscale) and Mode 3 (Connect tunnel) clients cannot smuggle it.
  const rawNablaBaseUrl = request.headers[X_NABLA_RUNTIME_BASE_URL_HEADER];
  if (rawNablaBaseUrl !== undefined && !isProxiedRequest(request.headers)) {
    const parsed = parseTrustedRuntimeBaseUrl(rawNablaBaseUrl);
    if (parsed === undefined) {
      return Option.none();
    }
    if (expectedBasePath !== "" && parsed.basePath !== expectedBasePath) {
      return Option.none();
    }
    const reconstructed = new URL(parsed.origin);
    reconstructed.pathname = joinBasePathname(parsed.basePath, base.value.pathname);
    reconstructed.search = base.value.search;
    reconstructed.hash = base.value.hash;
    return Option.some(reconstructed);
  }

  // Contract 2: Standard loopback reverse proxy headers (never over Connect tunnels).
  if (hasConnectTunnelHeader(request.headers)) {
    return base;
  }

  const rawHostHeader = request.headers["x-forwarded-host"];
  const rawPrefixHeader = request.headers["x-forwarded-prefix"];
  if (rawHostHeader === undefined && rawPrefixHeader === undefined) {
    return base;
  }

  let forwardedHost = base.value.host;
  if (rawHostHeader !== undefined) {
    const singleHost = singleTrimmedHeader(rawHostHeader);
    const parsedHost = singleHost === undefined ? undefined : parseForwardedHost(singleHost);
    if (parsedHost === undefined) {
      return Option.none();
    }
    forwardedHost = parsedHost;
  }

  let forwardedProtocol = base.value.protocol;
  const rawProtoHeader = request.headers["x-forwarded-proto"];
  if (rawProtoHeader !== undefined) {
    const singleProto = singleTrimmedHeader(rawProtoHeader);
    const parsedProto = singleProto === undefined ? undefined : parseForwardedProto(singleProto);
    if (parsedProto === undefined) {
      return Option.none();
    }
    forwardedProtocol = parsedProto;
  }

  let forwardedPrefix = "";
  if (rawPrefixHeader !== undefined) {
    const singlePrefix = singleTrimmedHeader(rawPrefixHeader);
    if (singlePrefix === undefined) {
      return Option.none();
    }
    try {
      forwardedPrefix = normalizeRuntimeBasePathStrict(singlePrefix, "x-forwarded-prefix");
    } catch {
      return Option.none();
    }
    if (expectedBasePath !== "" && forwardedPrefix !== expectedBasePath) {
      return Option.none();
    }
  }

  const reconstructed = new URL(`${forwardedProtocol}//${forwardedHost}`);
  reconstructed.pathname =
    forwardedPrefix === ""
      ? base.value.pathname
      : joinBasePathname(forwardedPrefix, base.value.pathname);
  reconstructed.search = base.value.search;
  reconstructed.hash = base.value.hash;
  return Option.some(reconstructed);
};

/**
 * Returns the validated mount base path (e.g. `"/api/runtime"`) reported by a
 * trusted loopback reverse proxy, or `undefined` when absent or untrusted.
 */
export const trustedForwardedPrefix = (
  request: HttpServerRequest.HttpServerRequest,
  options?: PublicRequestUrlOptions,
): string | undefined => {
  if (!isTrustedLoopbackPeer(request)) {
    return undefined;
  }
  const expectedBasePath = normalizeBasePathname(options?.expectedBasePath ?? "");
  const rawNablaBaseUrl = request.headers[X_NABLA_RUNTIME_BASE_URL_HEADER];
  if (rawNablaBaseUrl !== undefined && !isProxiedRequest(request.headers)) {
    const parsed = parseTrustedRuntimeBaseUrl(rawNablaBaseUrl);
    if (parsed === undefined) {
      return undefined;
    }
    if (expectedBasePath !== "" && parsed.basePath !== expectedBasePath) {
      return undefined;
    }
    return parsed.basePath;
  }
  if (hasConnectTunnelHeader(request.headers)) {
    return undefined;
  }
  const rawPrefix = request.headers["x-forwarded-prefix"];
  if (rawPrefix === undefined) {
    return undefined;
  }
  const singlePrefix = singleTrimmedHeader(rawPrefix);
  if (singlePrefix === undefined) {
    return undefined;
  }
  try {
    const normalized = normalizeRuntimeBasePathStrict(singlePrefix, "x-forwarded-prefix");
    if (expectedBasePath !== "" && normalized !== expectedBasePath) {
      return undefined;
    }
    return normalized;
  } catch {
    return undefined;
  }
};
