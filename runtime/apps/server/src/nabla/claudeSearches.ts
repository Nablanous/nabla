const SEARCH_TOOLS: ReadonlySet<string> = new Set(["Glob", "Grep"]);

/**
 * What a search of Claude's shows when it asks, undefined for every other tool. Claude names only
 * what it looks for, and it asks because of where it looks.
 */
export const claudeSearchPrompt = (toolName: string, toolInput: Record<string, unknown>) => {
  const { path, pattern } = toolInput;
  return SEARCH_TOOLS.has(toolName) &&
    typeof path === "string" &&
    path.trim() !== "" &&
    typeof pattern === "string"
    ? `${path}\nSearch for: ${pattern}`
    : undefined;
};
