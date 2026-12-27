import {
  type AuthMcpApprovalDecision,
  type AuthMcpApprovalDetails,
  type AuthMcpClientAccess,
  GROK_BOT_MCP_CALLBACK,
  isRuntimeModeAbove,
  parseMcpApprovalCode,
} from "@nabla-engine/contracts";
import { isLoopbackHost } from "@nabla-engine/shared/preview";

export function resolveMcpAccess(
  requested: AuthMcpClientAccess | null,
  ceiling: AuthMcpApprovalDetails["runtimeModeCeiling"],
): AuthMcpClientAccess {
  const access = requested ?? "read-only";
  return access !== "read-only" &&
    ceiling !== undefined &&
    isRuntimeModeAbove(access, ceiling.maxRuntimeMode)
    ? ceiling.maxRuntimeMode
    : access;
}

/**
 * What Approve sends. A typed code is always checked as a code, even when the browser's
 * session could approve, and a level-bound code sends its own level. Null: nothing to send.
 */
export function resolveApprovalDecision(input: {
  readonly code: string;
  readonly access: AuthMcpClientAccess;
  readonly details: AuthMcpApprovalDetails;
}): Exclude<AuthMcpApprovalDecision, { readonly _tag: "deny" }> | null {
  const code = input.code.trim();
  if (code.length > 0) {
    return {
      _tag: "pairing-code",
      access: parseMcpApprovalCode(code)?.access ?? input.access,
      code,
    };
  }
  const { csrfToken, oneClickAccess } = input.details;
  return csrfToken !== undefined && (oneClickAccess ?? []).includes(input.access)
    ? { _tag: "browser-session", access: input.access, csrfToken }
    : null;
}

export function agentRedirectUrl(url: string, registered?: string): string | null {
  if (url === GROK_BOT_MCP_CALLBACK) return url;
  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    return null;
  }
  // 등록 주소에는 쿼리가 없다. 승인 응답에만 서버가 붙인 OAuth 필드를 허용한다.
  if (registered === GROK_BOT_MCP_CALLBACK && url.startsWith(`${registered}?`)) {
    const params = parsed.searchParams;
    const allowed = params.has("code")
      ? ["code", "state", "iss"]
      : ["error", "error_description", "state", "iss"];
    return !url.includes("#") &&
      url === `${registered}?${params.toString()}` &&
      params.get("iss") &&
      (params.get("code") || params.get("error")) &&
      [...params.keys()].every((key) => allowed.includes(key) && params.getAll(key).length === 1)
      ? url
      : null;
  }
  return parsed.protocol === "https:" ||
    (parsed.protocol === "http:" && isLoopbackHost(parsed.hostname))
    ? parsed.toString()
    : null;
}
