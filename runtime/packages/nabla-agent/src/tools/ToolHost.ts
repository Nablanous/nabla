import * as Effect from "effect/Effect";
import * as Schema from "effect/Schema";

import type { ChatTool } from "../model/ModelChannel.ts";

export interface ToolDefinition {
  readonly server: string;
  readonly tool: string;
  /** `<server>__<tool>`, made safe for function-name rules and unique within the session. */
  readonly modelName: string;
  readonly description: string | undefined;
  readonly inputSchema: Readonly<Record<string, unknown>>;
}

/** MCP `CallToolResult`, as plain JSON. */
export interface ToolCallResult {
  readonly content: ReadonlyArray<unknown>;
  readonly structuredContent?: unknown;
  readonly isError?: boolean;
  readonly _meta?: Readonly<Record<string, unknown>>;
}

export class ToolServerFailure extends Schema.TaggedError<ToolServerFailure>()(
  "ToolServerFailure",
  {
    server: Schema.String,
    tool: Schema.optionalKey(Schema.String),
    cause: Schema.optionalKey(Schema.Defect()),
  },
) {
  override get message(): string {
    return this.tool === undefined
      ? `MCP server "${this.server}" failed.`
      : `MCP server "${this.server}" failed while running "${this.tool}".`;
  }
}

/** Nothing of the call reached its server: its boundary refused it. */
export class ToolCallNotSent extends Schema.TaggedError<ToolCallNotSent>()("ToolCallNotSent", {
  server: Schema.String,
  tool: Schema.String,
}) {
  override get message(): string {
    return `The call to "${this.tool}" of MCP server "${this.server}" was not sent.`;
  }
}

/**
 * The one point where a call counts as sent. A host runs `cross` exactly where its request leaves
 * for the server; on `false` it sends nothing and fails with `ToolCallNotSent`.
 */
export interface SendBoundary {
  readonly cross: Effect.Effect<boolean>;
}

/** The tools one session exposes to the model, and the way to run them. */
export interface ToolHost {
  readonly tools: ReadonlyArray<ToolDefinition>;
  readonly call: (
    tool: ToolDefinition,
    args: Readonly<Record<string, unknown>>,
    boundary: SendBoundary,
  ) => Effect.Effect<ToolCallResult, ToolServerFailure | ToolCallNotSent>;
}

/** For a host whose request leaves the moment the call starts: `run` only once it crossed. */
export const callAtBoundary = <E>(
  tool: { readonly server: string; readonly tool: string },
  boundary: SendBoundary,
  run: Effect.Effect<ToolCallResult, E>,
): Effect.Effect<ToolCallResult, E | ToolCallNotSent> =>
  Effect.flatMap(boundary.cross, (open): Effect.Effect<ToolCallResult, E | ToolCallNotSent> =>
    open ? run : Effect.fail(new ToolCallNotSent({ server: tool.server, tool: tool.tool })),
  );

export interface ServerTools {
  readonly server: string;
  readonly tools: ReadonlyArray<{
    readonly name: string;
    readonly description?: string | undefined;
    readonly inputSchema: Readonly<Record<string, unknown>>;
  }>;
}

const MAX_FUNCTION_NAME_LENGTH = 64;

/** One MCP tool, by its server's name and its own. */
export interface ToolRef {
  readonly server: string;
  readonly tool: string;
}

/**
 * Values by `(server, tool)`. Nested by server, so two pairs never share a key whatever
 * characters their names hold; a name is never joined to another to make one.
 */
export interface ToolPairMap<V> {
  readonly get: (ref: ToolRef) => V | undefined;
  readonly has: (ref: ToolRef) => boolean;
  readonly set: (ref: ToolRef, value: V) => void;
}

export const makeToolPairMap = <V>(): ToolPairMap<V> => {
  const byServer = new Map<string, Map<string, V>>();
  return {
    get: ({ server, tool }) => byServer.get(server)?.get(tool),
    has: ({ server, tool }) => byServer.get(server)?.has(tool) ?? false,
    set: ({ server, tool }, value) => {
      const tools = byServer.get(server) ?? new Map<string, V>();
      byServer.set(server, tools.set(tool, value));
    },
  };
};

/** Control characters (Unicode category Cc) never appear in a name the agent uses or shows. */
export const hasControlCharacter = (name: string): boolean => /\p{Cc}/u.test(name);
/** `name` as it may be shown: each control character replaced with `?`. */
export const printableName = (name: string): string => name.replace(/\p{Cc}/gu, "?");

/** A policy entry whose `tool` is this names every tool of its server. */
export const ANY_TOOL = "*";

/**
 * Entries are `(server, tool)` pairs on the raw MCP names, never strings split apart: a name may
 * join two pairs, a pair names one tool.
 */
export interface ToolPolicy {
  readonly allow?: ReadonlyArray<ToolRef> | undefined;
  readonly deny?: ReadonlyArray<ToolRef> | undefined;
}

const policyMatches = (entries: ReadonlyArray<ToolRef>, server: string, tool: string) =>
  entries.some(
    (entry) => entry.server === server && (entry.tool === ANY_TOOL || entry.tool === tool),
  );

/** A tool the policy hides is absent: the model never sees it, and calling it is an unknown tool. */
export const applyToolPolicy = (
  servers: ReadonlyArray<ServerTools>,
  policy: ToolPolicy,
): ReadonlyArray<ServerTools> =>
  servers.map(({ server, tools }) => ({
    server,
    tools: tools.filter(
      (tool) =>
        (policy.allow === undefined || policyMatches(policy.allow, server, tool.name)) &&
        !policyMatches(policy.deny ?? [], server, tool.name),
    ),
  }));

/** The name the model sees for a tool: `<server>__<tool>`, made safe for function-name rules. */
export const modelToolName = (server: string, tool: string): string =>
  `${server}__${tool}`.replace(/[^A-Za-z0-9_-]/g, "_").slice(0, MAX_FUNCTION_NAME_LENGTH);

/** Tools that would share one model name; none of them is offered. */
export interface NameCollision {
  readonly modelName: string;
  readonly tools: ReadonlyArray<ToolRef>;
}

export interface ToolCatalog {
  readonly tools: ReadonlyArray<ToolDefinition>;
  readonly collisions: ReadonlyArray<NameCollision>;
  /** Tools left out because their names hold a control character. */
  readonly hidden: ReadonlyArray<ToolRef>;
}

/**
 * The tools the model sees, after the policy. Each model name maps to exactly one pair, and a
 * call is looked up by that name in this table, never split back into server and tool. When two
 * visible pairs make the same name, the name could run either, so every tool on it is hidden.
 * A tool whose name holds a control character is hidden before any of that.
 */
export const toolCatalog = (
  servers: ReadonlyArray<ServerTools>,
  policy: ToolPolicy,
): ToolCatalog => {
  const byName = new Map<string, Array<ToolDefinition>>();
  const hidden: Array<ToolRef> = [];
  for (const { server, tools } of applyToolPolicy(servers, policy)) {
    for (const tool of tools) {
      if (hasControlCharacter(tool.name)) {
        hidden.push({ server, tool: tool.name });
        continue;
      }
      const modelName = modelToolName(server, tool.name);
      const definition: ToolDefinition = {
        server,
        tool: tool.name,
        modelName,
        description: tool.description,
        inputSchema: tool.inputSchema,
      };
      const named = byName.get(modelName);
      if (named === undefined) byName.set(modelName, [definition]);
      else named.push(definition);
    }
  }
  const named = [...byName.entries()];
  return {
    tools: named.flatMap(([, definitions]) => (definitions.length === 1 ? definitions : [])),
    collisions: named.flatMap(([modelName, definitions]) =>
      definitions.length > 1
        ? [{ modelName, tools: definitions.map(({ server, tool }) => ({ server, tool })) }]
        : [],
    ),
    hidden,
  };
};

export const chatTools = (tools: ReadonlyArray<ToolDefinition>): ReadonlyArray<ChatTool> =>
  tools.map((tool) => ({
    type: "function",
    function: {
      name: tool.modelName,
      ...(tool.description === undefined ? {} : { description: tool.description }),
      parameters: tool.inputSchema,
    },
  }));
