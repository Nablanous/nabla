/**
 * What an Antigravity permission request asks for, and how it can be answered. The CLI writes a
 * command, a file and a tool of a connected server into fields of its own, so without this every
 * card would only say "Ran command".
 */
import type { ProviderApprovalOption } from "@nabla-engine/contracts";
import type * as EffectAcpSchema from "@nabla-engine/effect-acp/compat";
import type { AcpApprovalDescription } from "@nabla-engine/provider-acp/server/adapter";
import { workspaceRelativeFilePath } from "@nabla-engine/shared/path";
import * as Predicate from "effect/Predicate";

import { CLAUDE_READ_ONLY_ENGINE_MCP_ALLOWED_TOOLS } from "../orchestration-v2/Adapters/ClaudeAdapterV2.ts";
import { antigravityApprovalOptions } from "../provider/acp/AntigravityProtocol.ts";
import { ALLOW_ALL_COMMANDS } from "./codexApprovalOptions.ts";
import { connectedToolRequest } from "./nablaAppsApproval.ts";

type ToolCall = EffectAcpSchema.RequestPermissionRequest["toolCall"];

const ENGINE_SERVER = "nabla-engine";
/** Tools that change nothing, and `computer_use`, before which the engine itself asks per app. */
const UNASKED_ENGINE_TOOLS: ReadonlySet<string> = new Set([
  ...CLAUDE_READ_ONLY_ENGINE_MCP_ALLOWED_TOOLS,
  `mcp__${ENGINE_SERVER}__computer_use`,
]);

const text = (value: unknown) => (typeof value === "string" ? value.trim() : "");

/** The model may write a tool's arguments as JSON text. */
function argumentsOf(value: unknown): unknown {
  if (typeof value !== "string") return value;
  try {
    return JSON.parse(value);
  } catch {
    return value;
  }
}

/** The CLI sets `name`; the model writes `rawInput`, and could put a server's name in a command. */
function connectedCall(toolCall: ToolCall) {
  if (toolCall.name !== "call_mcp_tool" || !Predicate.isObject(toolCall.rawInput)) return undefined;
  const { ServerName, ToolName, Arguments } = toolCall.rawInput as Record<string, unknown>;
  const server = text(ServerName);
  const tool = text(ToolName);
  return server && tool ? { server, tool, input: argumentsOf(Arguments) } : undefined;
}

/** Nabla's own tools that only read run without a question, as they do on Claude and Codex. */
export function antigravityRunsUnasked(request: EffectAcpSchema.RequestPermissionRequest): boolean {
  const call = connectedCall(request.toolCall);
  return (
    call?.server === ENGINE_SERVER &&
    UNASKED_ENGINE_TOOLS.has(`mcp__${ENGINE_SERVER}__${call.tool}`)
  );
}

/** A command the CLI can only be told to run once (`agy` 1.6.4 offers no lasting answer for any). */
export function antigravityAsksEveryTime({
  toolCall,
  options,
}: EffectAcpSchema.RequestPermissionRequest): boolean {
  return toolCall.name === "run_command" && !options.some(({ kind }) => kind === "allow_always");
}

/**
 * The answers every agent's card has. The CLI's own stand first, a command also gets the lasting one
 * of Codex, which the engine keeps, and nothing says "Cancel" beside "Deny": Stop ends the turn.
 */
export function antigravityAnswers(
  request: EffectAcpSchema.RequestPermissionRequest,
): ReadonlyArray<ProviderApprovalOption> {
  const options = antigravityApprovalOptions(request).filter(
    ({ decision }) => decision !== "cancel",
  );
  return antigravityAsksEveryTime(request)
    ? [...options, { decision: "acceptForSession", label: ALLOW_ALL_COMMANDS }]
    : options;
}

export function describeAntigravityApproval(
  request: EffectAcpSchema.RequestPermissionRequest,
  workspace: string | null,
): AcpApprovalDescription | undefined {
  const { toolCall } = request;
  const call = connectedCall(toolCall);
  if (call !== undefined) {
    return {
      requestKind: "permission",
      ...connectedToolRequest(call.server, call.tool, call.input),
    };
  }
  if (toolCall.kind === "edit") {
    const files = (toolCall.locations ?? []).map(({ path }) =>
      workspace === null ? path : (workspaceRelativeFilePath(path, workspace) ?? path),
    );
    return files.length === 0 ? undefined : { prompt: [...new Set(files)].join("\n") };
  }
  if (toolCall.name !== "run_command" || !Predicate.isObject(toolCall.rawInput)) return undefined;
  const { CommandLine, Cwd } = toolCall.rawInput as Record<string, unknown>;
  const command = text(CommandLine);
  const cwd = text(Cwd);
  return command ? { prompt: command, ...(cwd ? { cwd } : {}) } : undefined;
}
