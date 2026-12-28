/**
 * Turns the engine's ask before a tool of Nabla's Apps relay (`nabla-apps`, interface 4.2 and
 * 9/9a; tools named `<app>__<tool>`) into an app approval: the app's name and the plain tool
 * name, never the raw MCP or relay name. The engine's own browser tools ask the same way, as
 * "Browser" and what the call does there.
 */
import {
  resolveEngineMcpToolDefinition,
  resolveEngineMcpToolId,
} from "@nabla-engine/shared/engineMcpToolPresentation";

// The overlay MCP server name of Nabla's Apps relay (interface 4.2).
const NABLA_APPS_SERVER = "nabla-apps";

const CLAUDE_PREFIX = `mcp__${NABLA_APPS_SERVER}__`;
const CLAUDE_TOOL = /^mcp__(.+?)__(.+)$/;
// `<app>__<tool>`: a catalog app id, then the app's own tool name.
const APP_TOOL = /^([a-z][a-z0-9-]{0,31})__([A-Za-z0-9][A-Za-z0-9_.-]*)$/;
// Codex: Allow the nabla-apps MCP server to run tool "filesystem__list_directory"?
const CODEX_MESSAGE = /run tool "([^"]+)"/;
// Words an app id spells with other casing than the first-letter capital.
const APP_WORDS: Readonly<Record<string, string>> = { github: "GitHub" };
// The tool argument a person reads first, in the order a tool usually names it.
const MAIN_ARGUMENTS = ["path", "file_path", "url", "query", "command"] as const;
// The person judges the call by this text: a whole message or note fits in most calls.
const DETAIL_MAX = 4_000;
const NAMING_ARGUMENTS: ReadonlyArray<string> = ["title", "name"];

export interface NablaAppToolRequest {
  /** The app's name as a person reads it, e.g. "Filesystem" or "Google Drive". */
  readonly appName: string;
  /**
   * The tool name the app gives, with what the call acts on: the main argument first
   * ("list_directory: C:\\work"), then every other argument as JSON
   * ('move_file: {"source":"a.txt","destination":"b.txt"}'). A tool of Nabla itself says what it
   * does in the first line and each argument on a line of its own.
   */
  readonly prompt: string;
}

/** An app id as a person reads it: "google-drive" is "Google Drive", "github" is "GitHub". */
export function nablaAppName(appId: string): string {
  const name = appId
    .split("-")
    .filter((word) => word !== "")
    .map((word) => APP_WORDS[word] ?? word.charAt(0).toUpperCase() + word.slice(1))
    .join(" ");
  // A card of "Nabla" is one of Nabla's own tools, and says in its first line what that one does.
  return /^\s*nabla\s*$/iu.test(name) ? `a server named "${appId}"` : name;
}

function serialize(value: unknown): string {
  try {
    return JSON.stringify(value) ?? String(value);
  } catch {
    return String(value);
  }
}

const shortened = (text: string, max: number) =>
  text.length <= max ? text : `${text.slice(0, Math.max(0, max - 3))}...`;

/** The texts, the long ones cut so that all fit in `max`: a long one never takes another's place. */
function fitted(texts: ReadonlyArray<string>, max: number): ReadonlyArray<string> {
  let left = max;
  let open = texts.length;
  for (const { length } of texts.toSorted((one, other) => one.length - other.length)) {
    const share = Math.floor(left / open);
    if (length > share) return texts.map((text) => shortened(text, share));
    left -= length;
    open -= 1;
  }
  return texts;
}

/**
 * What the call acts on, so the ask never shows a bare tool name when the call has arguments:
 * the main argument, then the remaining arguments as JSON (a move's destination, a message's
 * text, an issue's fields). Under approval-required this card is the only guard on the call.
 */
function argumentSummary(input: unknown, max: number): string | undefined {
  if (input === undefined || input === null) return undefined;
  if (typeof input !== "object" || Array.isArray(input)) return serialize(input);
  let main: { readonly key: string; readonly value: string } | undefined;
  for (const key of MAIN_ARGUMENTS) {
    const value: unknown = Reflect.get(input, key);
    if (typeof value === "string" && value.trim() !== "") {
      main = { key, value: value.trim() };
      break;
    }
  }
  const rest = Object.entries(input).filter(
    ([key, value]) => key !== main?.key && value !== undefined,
  );
  const named = rest.map(([key, value]) => `${serialize(key)}:${serialize(value)}`);
  const texts = main === undefined ? named : [main.value, ...named];
  // Beside them stand two braces, the commas between them and a space.
  const signs = named.length === 0 ? 0 : texts.length + 1;
  const shown = fitted(texts, max - signs);
  const [first, others] = main === undefined ? [undefined, shown] : [shown[0], shown.slice(1)];
  const restText = others.length === 0 ? undefined : `{${others.join(",")}}`;
  if (first === undefined) return restText;
  return restText === undefined ? first : `${first} ${restText}`;
}

function toolRequest(appName: string, action: string, input: unknown): NablaAppToolRequest {
  const argument = argumentSummary(input, DETAIL_MAX - action.length - 2);
  const prompt = argument === undefined ? action : `${action}: ${argument}`;
  return { appName, prompt: shortened(prompt, DETAIL_MAX) };
}

const isWords = (value: unknown): value is ReadonlyArray<string> =>
  Array.isArray(value) && value.every((entry) => typeof entry === "string");

/** A tool of Nabla itself, as text: a memory note reads as the note, under its title. */
function ownToolRequest(action: string, input: unknown): NablaAppToolRequest {
  if (typeof input !== "object" || input === null || Array.isArray(input)) {
    return toolRequest("Nabla", action, input);
  }
  const given = Object.entries(input).filter(([, value]) => value !== undefined);
  const lines = [
    ...given.filter(([key]) => NAMING_ARGUMENTS.includes(key)),
    ...given.filter(([key]) => !NAMING_ARGUMENTS.includes(key)),
  ].map(([key, value]) => {
    if (isWords(value)) return `${key}: ${value.join(", ")}`;
    return `${key}: ${typeof value === "string" ? value : serialize(value)}`;
  });
  const shown = fitted(lines, DETAIL_MAX - action.length - lines.length);
  return { appName: "Nabla", prompt: shortened([action, ...shown].join("\n"), DETAIL_MAX) };
}

function appToolRequest(qualified: string, input: unknown): NablaAppToolRequest | null {
  const match = APP_TOOL.exec(qualified);
  if (match === null) return null;
  const [, appId, tool] = match;
  return toolRequest(nablaAppName(appId!), tool!, input);
}

/** One step of `browser_use` as it is written: "fill Kim into Name". */
const stepText = (step: unknown) =>
  typeof step !== "object" || step === null
    ? serialize(step)
    : Object.entries(step)
        .map(([key, value]) => `${key} ${typeof value === "string" ? value : serialize(value)}`)
        .join(" ");

/** `mcpToolName` names its server, so another server's tool of the same name never matches. */
function browserToolRequest(mcpToolName: string, input: unknown): NablaAppToolRequest | null {
  const definition = resolveEngineMcpToolDefinition(mcpToolName, input);
  if (definition?.icon !== "browser") return null;
  if (typeof input !== "object" || input === null) {
    return toolRequest("Browser", definition.displayName, input);
  }
  if (resolveEngineMcpToolId(mcpToolName) === "browser_use") {
    const { actions, url } = input as { readonly actions?: unknown; readonly url?: unknown };
    const steps = Array.isArray(actions) ? actions.map(stepText) : [];
    if (typeof url === "string") steps.unshift(`Open ${url}`);
    return toolRequest("Browser", steps.join("; ") || definition.displayName, undefined);
  }
  // The label already names the action ("Type in the preview browser"); a tab id tells nobody much.
  const { action: _action, tabId: _tabId, ...rest } = input as Readonly<Record<string, unknown>>;
  return toolRequest("Browser", definition.displayName, rest);
}

/**
 * Claude's permission ask for a connected server's tool, or null for a tool of Claude's own.
 * `serverName` is the callback's `mcpServer.name` when the CLI reports it; older CLIs leave only
 * the tool name.
 */
export function claudeNablaAppToolRequest(
  toolName: string,
  serverName: string | undefined,
  input: unknown,
): NablaAppToolRequest | null {
  if (toolName.startsWith(CLAUDE_PREFIX)) {
    // Another server cannot pass for the relay.
    if (serverName !== undefined && serverName !== NABLA_APPS_SERVER) return null;
    return appToolRequest(toolName.slice(CLAUDE_PREFIX.length), input);
  }
  const [, server, tool] = CLAUDE_TOOL.exec(toolName) ?? [];
  return server && tool ? connectedToolRequest(server, tool, input) : null;
}

/** A tool of any connected server: the relay's app, the browser, Nabla itself, else that server. */
export function connectedToolRequest(
  server: string,
  tool: string,
  input: unknown,
): NablaAppToolRequest {
  const qualified = `mcp__${server}__${tool}`;
  const app =
    server === NABLA_APPS_SERVER
      ? appToolRequest(tool, input)
      : browserToolRequest(qualified, input);
  if (app !== null) return app;
  const own = resolveEngineMcpToolDefinition(qualified, input);
  return own
    ? ownToolRequest(own.displayName, input)
    : toolRequest(nablaAppName(server), tool, input);
}

/**
 * Claude's reason line repeats the raw tool name ("Claude requested permissions to use
 * mcp__nabla-apps__..."); an app approval drops a reason that names it and keeps any other.
 */
export function withoutRawToolReason<T extends { readonly reason?: string }>(
  presentation: T,
  toolName: string,
): T {
  if (presentation.reason === undefined || !presentation.reason.includes(toolName)) {
    return presentation;
  }
  const { reason: _reason, ...rest } = presentation;
  return rest as T;
}

/**
 * Codex's elicitation before a relay or browser tool runs, or null for any other. The tool name
 * comes from the request's `_meta.tool_name` when Codex sends it, else from its message; the
 * arguments come from `_meta.tool_params` when it is an object (codex-cli 0.169.1's guardian
 * reads both keys from an MCP tool elicitation). Without them the ask names the tool alone.
 */
export function codexNablaAppToolRequest(payload: {
  readonly serverName: string;
  readonly message: string;
  readonly _meta?: unknown;
}): NablaAppToolRequest | null {
  const meta =
    typeof payload._meta === "object" && payload._meta !== null && !Array.isArray(payload._meta)
      ? payload._meta
      : undefined;
  const metaTool = meta === undefined ? undefined : Reflect.get(meta, "tool_name");
  const tool = typeof metaTool === "string" ? metaTool : CODEX_MESSAGE.exec(payload.message)?.[1];
  if (tool === undefined) return null;
  const params: unknown = meta === undefined ? undefined : Reflect.get(meta, "tool_params");
  const input =
    typeof params === "object" && params !== null && !Array.isArray(params) ? params : undefined;
  return payload.serverName === NABLA_APPS_SERVER
    ? appToolRequest(tool, input)
    : browserToolRequest(`mcp__${payload.serverName}__${tool}`, input);
}
