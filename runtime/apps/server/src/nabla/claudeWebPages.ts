import type { ProviderApprovalOption } from "@nabla-engine/contracts";

/** Antigravity's card says the same, where the engine keeps the answer (`antigravityApproval.ts`). */
export const ALLOW_ALL_SEARCHES = "Always allow web searches";

const WEB_TOOLS = {
  WebFetch: { shows: "url", always: "Always allow web pages", appName: undefined },
  WebSearch: { shows: "query", always: ALLOW_ALL_SEARCHES, appName: "web search" },
} as const;

export const isClaudeWebTool = (toolName: string): toolName is keyof typeof WEB_TOOLS =>
  Object.hasOwn(WEB_TOOLS, toolName);

/**
 * How Claude's request to open a page or to search is asked, null for every other tool. Claude's own
 * standing answer is for one site and leaves the requests that already wait, so a job that reads its
 * sources stops at every new one. Nabla's covers the kind of the whole chat (Nabla D845).
 */
export const claudeWebRequest = (toolName: string, toolInput: Record<string, unknown>) => {
  if (!isClaudeWebTool(toolName)) return null;
  const { shows, always, appName } = WEB_TOOLS[toolName];
  const shown = toolInput[shows];
  return {
    prompt: typeof shown === "string" && shown.trim() !== "" ? shown : undefined,
    appName,
    options: [
      { decision: "accept", label: "Allow once" },
      { decision: "acceptForSession", label: always },
      { decision: "decline", label: "Deny" },
    ] satisfies ReadonlyArray<ProviderApprovalOption>,
  };
};
