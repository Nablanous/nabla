import { tokenizeCliArgs } from "@nabla-engine/shared/cliArgs";

/**
 * Claude Code flags through which the user's own launch arguments would set what Nabla sets for
 * an agent: its permission mode, tools, model, settings and MCP servers, system prompt and
 * directories. Names as `parseCliArgs` reads them, without the leading `--`.
 */
const CLAUDE_AGENT_LIMIT_FLAGS: ReadonlySet<string> = new Set([
  "permission-mode",
  "dangerously-skip-permissions",
  "allow-dangerously-skip-permissions",
  "permission-prompt-tool",
  "allowedTools",
  "allowed-tools",
  "disallowedTools",
  "disallowed-tools",
  "tools",
  "model",
  "fallback-model",
  "agents",
  "settings",
  "setting-sources",
  "mcp-config",
  "strict-mcp-config",
  "plugin-dir",
  "append-system-prompt",
  "append-system-prompt-file",
  "system-prompt",
  "system-prompt-file",
  "add-dir",
]);

// The Claude adapter reads these with the next token as their value, even one that starts `--`.
const CLAUDE_VALUE_FLAGS: ReadonlySet<string> = new Set(["append-system-prompt"]);

const PLAIN_TOKEN = /^[\w@%+=:,./-]+$/u;

// Double quotes keep every character literal except these four, which `tokenizeCliArgs` unescapes.
const quoteToken = (token: string) =>
  PLAIN_TOKEN.test(token) ? token : `"${token.replaceAll(/["\\$`]/gu, (char) => `\\${char}`)}"`;

/**
 * `launchArgs` without the Claude flags in `CLAUDE_AGENT_LIMIT_FLAGS`, read the way the adapter
 * reads them: a flag takes its `=value`, or the tokens after it up to the next flag, which also
 * covers `--add-dir`'s several directories. Other tokens stay; unchanged input comes back as is.
 */
export function withoutClaudeAgentLimitFlags(launchArgs: string): string {
  const tokens = tokenizeCliArgs(launchArgs);
  const kept: Array<string> = [];
  for (let index = 0; index < tokens.length; index++) {
    const token = tokens[index]!;
    if (token === "--") {
      kept.push(...tokens.slice(index));
      break;
    }
    const name = token.startsWith("--") ? token.slice(2).split("=", 1)[0]! : undefined;
    if (name === undefined || !CLAUDE_AGENT_LIMIT_FLAGS.has(name)) {
      kept.push(token);
      continue;
    }
    if (token.includes("=")) continue;
    if (CLAUDE_VALUE_FLAGS.has(name)) {
      index++;
      continue;
    }
    while (index + 1 < tokens.length && !tokens[index + 1]!.startsWith("-")) index++;
  }
  return kept.length === tokens.length ? launchArgs : kept.map(quoteToken).join(" ");
}

/**
 * The default instance's config as a `nabla-*` instance may carry it: Claude launch arguments
 * without the flags Nabla sets for the agent, and no Codex launch arguments at all, since each of
 * those (`-c`, `--profile`, `--model`, sandbox and approval flags) can raise what Nabla allows.
 */
export function withoutAgentLimitLaunchArgs(
  driver: string,
  config: Readonly<Record<string, unknown>>,
): Readonly<Record<string, unknown>> {
  const launchArgs = config.launchArgs;
  if (typeof launchArgs !== "string") return config;
  if (driver === "codex") {
    const { launchArgs: _launchArgs, ...rest } = config;
    return rest;
  }
  const limited = withoutClaudeAgentLimitFlags(launchArgs);
  return limited === launchArgs ? config : { ...config, launchArgs: limited };
}
