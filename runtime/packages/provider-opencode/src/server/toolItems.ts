import type { OrchestrationV2TurnItem } from "@nabla-engine/contracts";
import type { NablaLifecycleItemEvidence } from "@nabla-engine/provider-core/server/ProviderAdapter";
import {
  isCanonicalNablaMemoryWriteTool,
  resolveEngineMcpToolId,
} from "@nabla-engine/shared/engineMcpToolPresentation";
import { formatReadToolLabel, formatSearchToolLabel } from "@nabla-engine/shared/toolActivity";
import {
  MAX_TOOL_OUTPUT_IMAGES,
  readToolOutputImage,
  type ToolOutputImage,
  hasMemoryWriteFailure,
  isSuccessfulMemoryWriteOutput,
} from "@nabla-engine/shared/toolOutput";

export function openCodeToolOutput(
  output: string | undefined,
  files: ReadonlyArray<{ readonly uri: string; readonly mime: string }> = [],
) {
  const images: Array<ToolOutputImage & { type: "image" }> = [];
  for (const file of files) {
    const match = /^data:(image\/[a-z0-9.+-]+);base64,([A-Za-z0-9+/]+={0,2})$/i.exec(file.uri);
    if (match?.[1]?.toLowerCase() !== file.mime.toLowerCase()) continue;
    const image = readToolOutputImage({ type: "image", mimeType: file.mime, data: match?.[2] });
    if (image === null) continue;
    images.push({ type: "image", ...image });
    if (images.length === MAX_TOOL_OUTPUT_IMAGES) break;
  }
  return images.length === 0
    ? output
    : { content: [...(output ? [{ type: "text", text: output }] : []), ...images] };
}

// Search results stay on the timeline wire, so keep their text a preview.
const SEARCH_PREVIEW_MAX_CHARS = 8_000;

type ToolItemBase = Omit<
  Extract<OrchestrationV2TurnItem, { type: "dynamic_tool" }>,
  "type" | "toolName" | "input" | "output"
>;

function openCodeToolProjectionKind(
  toolName: string,
): "command_execution" | "file_change" | "file_search" | "web_search" | "dynamic_tool" {
  if (toolName.startsWith("mcp__") || resolveEngineMcpToolId(toolName) !== null)
    return "dynamic_tool";
  const normalized = toolName.toLowerCase();
  if (normalized === "todowrite") {
    return "dynamic_tool";
  }
  if (normalized.includes("bash") || normalized.includes("shell")) {
    return "command_execution";
  }
  if (normalized.includes("edit") || normalized.includes("write") || normalized.includes("patch")) {
    return "file_change";
  }
  if (normalized.includes("web") || normalized === "codesearch" || normalized === "code_search") {
    return "web_search";
  }
  if (normalized === "read") {
    return "dynamic_tool";
  }
  if (
    normalized.includes("glob") ||
    normalized.includes("grep") ||
    normalized.includes("search") ||
    normalized.includes("lsp")
  ) {
    return "file_search";
  }
  return "dynamic_tool";
}

function recordString(input: unknown, ...keys: ReadonlyArray<string>): string | undefined {
  if (typeof input !== "object" || input === null) return undefined;
  for (const key of keys) {
    const value = (input as Record<string, unknown>)[key];
    if (typeof value === "string" && value.trim().length > 0) return value;
  }
  return undefined;
}

function recordText(input: Record<string, unknown>, ...keys: ReadonlyArray<string>) {
  for (const key of keys) {
    const value = input[key];
    if (typeof value === "string") return value;
  }
  return undefined;
}

function recordNumber(input: unknown, ...keys: ReadonlyArray<string>): number | undefined {
  if (typeof input !== "object" || input === null) return undefined;
  for (const key of keys) {
    const value = (input as Record<string, unknown>)[key];
    if (typeof value === "number" && Number.isFinite(value)) return value;
  }
  return undefined;
}

function stableJson(value: unknown): string {
  if (typeof value === "string") return value;
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

function nativeReadOutput(output: string): string {
  const header = /^<path>[^\r\n]+<\/path>\r?\n<type>(directory|file)<\/type>\r?\n/.exec(output);
  if (header === null) return output;
  const body = output.slice(header[0].length);
  // File lines are numbered; only a closing tag on its own line ends the envelope.
  const envelope =
    header[1] === "directory"
      ? /^<entries>\r?\n([\s\S]*?)\r?\n<\/entries>(?=\r?\n|$)/.exec(body)
      : /^<content>(?:\r?\n)?([\s\S]*?)\r?\n<\/content>(?=\r?\n|$)/.exec(body);
  // OpenCode can append instructions after the envelope; keep that suffix verbatim.
  return envelope === null ? output : envelope[1] + body.slice(envelope[0].length);
}

/** OpenCode's shell tool succeeds when the command exits non-zero. */
export function openCodeCommandFailed(toolName: string, completedMetadata: unknown): boolean {
  const exitCode = recordNumber(completedMetadata, "exit", "exitCode");
  return (
    openCodeToolProjectionKind(toolName) === "command_execution" &&
    exitCode !== undefined &&
    exitCode !== 0
  );
}

/** Code Mode reports nested calls with their input but no result, so pages are found by input. */
export function openCodeCodeModeCalls(
  completedMetadata: unknown,
  mcpServerName: string,
  isShown: (toolName: string) => boolean,
): ReadonlyArray<{
  readonly index: number;
  readonly toolName: string;
  readonly input: Record<string, unknown>;
}> {
  if (typeof completedMetadata !== "object" || completedMetadata === null) return [];
  const toolCalls = (completedMetadata as Record<string, unknown>)["toolCalls"];
  if (!Array.isArray(toolCalls)) return [];
  return toolCalls.flatMap((call: unknown, index) => {
    if (typeof call !== "object" || call === null) return [];
    const { tool, status, input } = call as Record<string, unknown>;
    if (typeof tool !== "string" || !tool.startsWith(`${mcpServerName}.`)) return [];
    const toolName = tool.slice(mcpServerName.length + 1);
    return isShown(toolName) &&
      status === "completed" &&
      typeof input === "object" &&
      input !== null
      ? [{ index, toolName, input: input as Record<string, unknown> }]
      : [];
  });
}

function openCodeLeafToolName(rawName: string): string | null {
  const trimmed = rawName.trim();
  if (
    trimmed.length === 0 ||
    /\s/.test(trimmed) ||
    /(?:__|[.:/])$/.test(trimmed) ||
    /^(?:__|[.:/])/.test(trimmed) ||
    !/^[a-z0-9._:/-]+$/i.test(trimmed)
  ) {
    return null;
  }
  const engineId = resolveEngineMcpToolId(trimmed);
  if (engineId !== null) return engineId.toLowerCase();
  const mcpMatch = /^mcp__.+?__(?<tool>.+)$/i.exec(trimmed);
  if (mcpMatch?.groups?.tool) return mcpMatch.groups.tool.trim().toLowerCase();
  const qualifiedMatch = /^[a-z0-9_-]+[.:/](?<tool>.+)$/i.exec(trimmed);
  if (qualifiedMatch?.groups?.tool) return qualifiedMatch.groups.tool.trim().toLowerCase();
  return trimmed.toLowerCase();
}

function isOpenCodeNonSubstantiveName(leaf: string | null): boolean {
  if (leaf === null || leaf.length === 0) return true;
  if (leaf.startsWith("nabla_memory_")) return true;
  return (
    leaf === "toolsearch" ||
    leaf === "tool_search" ||
    leaf === "todowrite" ||
    leaf === "askuserquestion" ||
    leaf === "exitplanmode" ||
    leaf === "enterplanmode" ||
    leaf === "think" ||
    leaf === "tool" ||
    leaf === "mcp_tool" ||
    leaf === "other" ||
    leaf === "unknown"
  );
}

/**
 * Computes non-persisted Nabla checkpoint evidence from OpenCode's raw tool name and Code Mode
 * metadata BEFORE lossy projection (e.g. `ToolSearch` -> `file_search`).
 */
export function openCodeLifecycleEvidence(input: {
  readonly name: string;
  readonly status: string;
  readonly output?: string | undefined;
  readonly rawOutput?: unknown;
  readonly completedMetadata?: unknown;
  readonly executed?: boolean | undefined;
  readonly unprovenOrigin?: boolean | undefined;
  readonly configuredEngineServer?: string | undefined;
}): NablaLifecycleItemEvidence {
  if (input.unprovenOrigin === true) {
    return { unprovenOrigin: true, classification: "unknown", rawToolName: input.name };
  }
  if (input.status !== "completed" || input.executed === false) {
    return { classification: "non_substantive", rawToolName: input.name, executed: false };
  }
  const leaf = openCodeLeafToolName(input.name);
  if (leaf === null) {
    return { classification: "unknown", rawToolName: input.name, executed: false };
  }
  if (isCanonicalNablaMemoryWriteTool(input.name, input.configuredEngineServer)) {
    return isSuccessfulMemoryWriteOutput(input.output) &&
      !hasMemoryWriteFailure(input.rawOutput) &&
      !hasMemoryWriteFailure(input.completedMetadata)
      ? {
          classification: "memory_write_succeeded",
          rawToolName: isCanonicalNablaMemoryWriteTool(input.name)
            ? input.name
            : "nabla-engine.nabla_memory_write",
          executed: true,
        }
      : { classification: "non_substantive", rawToolName: input.name, executed: false };
  }
  if (isOpenCodeNonSubstantiveName(leaf)) {
    return { classification: "non_substantive", rawToolName: input.name, executed: true };
  }
  // Code Mode wrapper (`execute`): require explicit completed nested toolCalls; never fall through
  // to substantive when toolCalls is missing/non-array, and never treat aggregate success as a save.
  if (leaf === "execute") {
    if (
      typeof input.completedMetadata !== "object" ||
      input.completedMetadata === null ||
      !Array.isArray((input.completedMetadata as Record<string, unknown>)["toolCalls"])
    ) {
      return { classification: "unknown", rawToolName: input.name, executed: false };
    }
    const calls = (input.completedMetadata as Record<string, unknown>)[
      "toolCalls"
    ] as ReadonlyArray<unknown>;
    const hasSubstantiveNestedCall = calls.some((call) => {
      if (typeof call !== "object" || call === null) return false;
      const record = call as Record<string, unknown>;
      if (record["status"] !== "completed" || record["executed"] === false) return false;
      const nestedTool = typeof record["tool"] === "string" ? record["tool"] : "";
      const nestedLeaf = openCodeLeafToolName(nestedTool);
      if (nestedLeaf === null || nestedLeaf === "search") return false;
      return !isOpenCodeNonSubstantiveName(nestedLeaf);
    });
    return {
      classification: hasSubstantiveNestedCall ? "substantive" : "non_substantive",
      rawToolName: input.name,
      executed: true,
    };
  }
  return { classification: "substantive", rawToolName: input.name, executed: true };
}

export function openCodeToolTurnItem(
  base: ToolItemBase,
  tool: {
    readonly name: string;
    readonly input: Record<string, unknown>;
    readonly output: string | undefined;
    readonly completedMetadata: unknown;
    readonly files?: ReadonlyArray<{ readonly uri: string; readonly mime: string }> | undefined;
  },
): OrchestrationV2TurnItem {
  const { input, output } = tool;
  switch (openCodeToolProjectionKind(tool.name)) {
    case "command_execution": {
      const exitCode = recordNumber(tool.completedMetadata, "exit", "exitCode");
      return {
        ...base,
        type: "command_execution",
        input: recordString(input, "command", "cmd") ?? stableJson(input),
        ...(output === undefined ? {} : { output }),
        ...(exitCode === undefined ? {} : { exitCode }),
      };
    }
    case "file_change": {
      const oldStr = recordText(input, "oldString", "oldText");
      const newStr = recordText(input, "newString", "content", "newText");
      const diffStr =
        recordString(tool.completedMetadata, "diff", "patch") ??
        (base.status === "failed" && output?.trim() ? output : undefined);
      return {
        ...base,
        type: "file_change",
        fileName: recordString(input, "filePath", "path", "file") ?? tool.name,
        ...(oldStr === undefined ? {} : { oldStr }),
        ...(newStr === undefined ? {} : { newStr }),
        ...(diffStr === undefined ? {} : { diffStr }),
      };
    }
    case "file_search": {
      const pattern = recordString(input, "pattern", "query", "path", "filePath");
      const searchRoot = (recordString(input, "path", "filePath") ?? pattern)?.trim();
      return {
        ...base,
        title:
          formatSearchToolLabel({ input, ...(pattern === undefined ? {} : { pattern }) }) ??
          base.title,
        type: "file_search",
        ...(pattern === undefined ? {} : { pattern }),
        ...(!output?.trim() || searchRoot === undefined
          ? {}
          : {
              results: [
                { fileName: searchRoot, preview: output.slice(0, SEARCH_PREVIEW_MAX_CHARS) },
              ],
            }),
      };
    }
    case "web_search": {
      const pattern = recordString(input, "query", "url", "pattern");
      const url = recordString(input, "url")?.trim();
      return {
        ...base,
        type: "web_search",
        ...(pattern === undefined ? {} : { patterns: [pattern] }),
        ...(!output?.trim()
          ? {}
          : {
              results: [
                {
                  ...(url === undefined ? {} : { url }),
                  snippet: output.slice(0, SEARCH_PREVIEW_MAX_CHARS),
                },
              ],
            }),
      };
    }
    case "dynamic_tool": {
      const readPath = recordString(input, "filePath", "path", "file");
      const cleanedOutput =
        tool.name === "read" && output !== undefined ? nativeReadOutput(output) : output;
      return {
        ...base,
        title:
          tool.name.toLowerCase() === "read" && readPath !== undefined
            ? formatReadToolLabel(readPath)
            : base.title,
        type: "dynamic_tool",
        toolName: tool.name,
        input,
        ...(cleanedOutput === undefined && !tool.files?.length
          ? {}
          : { output: openCodeToolOutput(cleanedOutput, tool.files) }),
      };
    }
  }
}
