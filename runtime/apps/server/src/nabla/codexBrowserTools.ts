/**
 * The browser tools Codex lists from its first request. Codex always lists its own Computer Use and
 * keeps MCP tools behind Code Mode or tool search, so a model that had to look for the browser drove
 * the user's real desktop instead. This one does all of a job; the rest are found when needed.
 */
export const CODEX_LISTED_BROWSER_TOOLS: ReadonlyArray<string> = ["browser_use"];

/** Follows the browser instructions every provider gets. */
export const CODEX_COMPUTER_USE_INSTRUCTIONS =
  "Codex's own Computer Use (`cua_repl`) drives the user's real desktop and their own browser. Use it for native apps when there is no `computer_use` tool, and never for web pages unless the user asks for that browser.";
