/**
 * The Nabla fork's identity. Every fork default (product name, ports, homes, framing) reads
 * from here, so it can never drift into the live T3 Code install it shares a machine with.
 */

export const NABLA_PRODUCT_NAME = "Nabla";

export const NABLA_DEFAULT_SERVER_PORT = 43773;
export const NABLA_DEFAULT_WEB_DEV_PORT = 43733;
export const NABLA_DEFAULT_HOST = "127.0.0.1";

/** Folder name of the fork's state, under the OS user home and inside a linked worktree. */
export const NABLA_DEFAULT_HOME_DIR_NAME = ".nabla-engine";

/** Folder name of the fork's caches under a shared cache root (`XDG_CACHE_HOME`, the temp dir). */
export const NABLA_CACHE_DIR_NAME = "nabla-engine";

/** What the live install owns: `<OS user home>/.t3` and these ports. */
export const LIVE_INSTALL_HOME_DIR_NAME = ".t3";
export const LIVE_INSTALL_PORTS: ReadonlyArray<number> = [3773, 13773];

/** The prefix of what a live T3 Code server hands its agent shells (`T3CODE_HOME` and the rest). */
export const LIVE_INSTALL_ENV_PREFIX: string = "T3CODE_";

/** The prefix of the engine's own environment names (the rebrand codemod renames this value). */
export const ENGINE_ENV_PREFIX: string = "NABLAENGINE_";

/** MCP server names a live T3 Code install registers in Claude/Codex configs; Nabla shadows or denies them. */
export const LIVE_INSTALL_MCP_SERVER_NAMES: ReadonlyArray<string> = ["t3-code", "t3-code-direct"];

/** Claude.ai managed connector for a live T3 Code install, denied in every Nabla Claude session. */
export const LIVE_INSTALL_CLAUDE_AI_CONNECTOR: string = "mcp__claude_ai_T3_Code";

/** Git ref namespace owned by a live T3 Code install, kept distinct from this engine's own refs. */
export const UPSTREAM_REF_ROOT: string = "refs/t3/";

/** Path segment inside a live T3 Code install's worktree root, built from the live home folder name. */
export const LIVE_INSTALL_WORKTREES_SEGMENT: string = `/${LIVE_INSTALL_HOME_DIR_NAME}/worktrees/`;

/**
 * Stands in for upstream's hosted app, which the fork does not use. `.invalid` never resolves
 * (RFC 6761), so links built on it stay recognizable to the app without reaching anyone.
 */
export const NABLA_HOSTED_APP_URL = "https://hosted-app.invalid";

export const NABLA_FRAME_ANCESTORS_ENV = "NABLA_FRAME_ANCESTORS";
export const NABLA_DEFAULT_FRAME_ANCESTORS = "http://127.0.0.1:5273 http://localhost:5273";
/** The resident Nabla web (port 5173), which frames the resident engine; its launcher sets the env. */
export const NABLA_RESIDENT_FRAME_ANCESTORS = "http://127.0.0.1:5173 http://localhost:5173";

/** Unset means the default list. A value with no usable origin, such as `'none'`, denies all. */
export function parseFrameAncestors(raw: string | undefined): ReadonlyArray<string> {
  const origins = new Set<string>();
  for (const entry of (raw ?? NABLA_DEFAULT_FRAME_ANCESTORS).split(/\s+/)) {
    if (entry.length === 0) continue;
    let url: URL;
    try {
      url = new URL(entry);
    } catch {
      continue;
    }
    if (url.protocol !== "http:" && url.protocol !== "https:") continue;
    if (url.username || url.password || url.pathname !== "/" || url.search || url.hash) continue;
    if (!entry.toLowerCase().startsWith(url.origin.toLowerCase())) continue;
    origins.add(url.origin);
  }
  return [...origins];
}

/**
 * The exact origins a dev web trusts as Nabla's shell: those of a space separated list, never a
 * host with a wildcard (`http://*.example.com` parses as an origin) and never the default list
 * for an empty one.
 */
export function parseExactShellOrigins(raw: string): ReadonlyArray<string> {
  return raw.trim().length === 0
    ? []
    : parseFrameAncestors(raw).filter((origin) => !origin.includes("*"));
}
