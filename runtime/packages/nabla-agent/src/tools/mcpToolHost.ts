import * as McpClient from "effect/ai/McpClient";
import * as McpProtocol from "effect/ai/McpProtocol";
import type * as McpSchema from "effect/ai/McpSchema";
import * as Context from "effect/Context";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as Option from "effect/Option";
import * as Result from "effect/Result";
import * as Schema from "effect/Schema";
import * as Scope from "effect/Scope";
import * as Sink from "effect/Sink";
import * as ChildProcess from "effect/process/ChildProcess";
import * as ChildProcessSpawner from "effect/process/ChildProcessSpawner";

import {
  makeToolPairMap,
  type NameCollision,
  type SendBoundary,
  type ServerTools,
  ToolCallNotSent,
  type ToolHost,
  type ToolPolicy,
  type ToolRef,
  ToolServerFailure,
  toolCatalog,
} from "./ToolHost.ts";

/** A `tools/call` the client sends, and how it hears that its boundary kept the frame back. */
interface Outgoing {
  readonly boundary: SendBoundary;
  readonly refused: Deferred.Deferred<void>;
}

/** The call whose request the client is sending; the guarded transport reads it. */
const Sending = Context.Reference<Outgoing | undefined>("nabla-agent/mcp/Sending", {
  defaultValue: () => undefined,
});

const NOTHING = new Uint8Array(0);

/** The fields of an outgoing JSON-RPC frame the send guard reads. */
const decodeFrame = Schema.decodeUnknownOption(
  Schema.fromJsonString(
    Schema.Struct({
      id: Schema.optionalKey(Schema.Unknown),
      method: Schema.optionalKey(Schema.Unknown),
      params: Schema.optionalKey(Schema.Unknown),
    }),
  ),
);
const decodeCancelled = Schema.decodeUnknownOption(
  Schema.Struct({ requestId: Schema.Union([Schema.String, Schema.Number]) }),
);

/**
 * Where a `tools/call` counts as sent on one stdio connection: as its frame is handed to the
 * server's stdin. Effect's transport queues a request and writes it from a fiber of its own, so
 * a check before that queue would leave a window; this one runs in the stdin sink, after it.
 */
const makeSendGuard = () => {
  /** Requests the client waits on, by JSON-RPC id, until their frame reaches the stdin. */
  const waiting = new Map<unknown, Outgoing>();
  /** Requests whose frame was kept back: their cancel is kept back too. */
  const keptBack = new Set<unknown>();
  const decoder = new TextDecoder();

  /** The bytes to write for one frame: the frame itself, or nothing. */
  const write = (frame: Uint8Array): Effect.Effect<Uint8Array> =>
    Effect.suspend(() => {
      const decoded = decodeFrame(decoder.decode(frame));
      // Effect's client wrote the frame; one it could not have written is no call of ours.
      if (Option.isNone(decoded)) return Effect.succeed(frame);
      const message = decoded.value;
      if (message.method === "notifications/cancelled") {
        const cancelled = decodeCancelled(message.params);
        const ofKeptBack = Option.exists(cancelled, ({ requestId }) => keptBack.has(requestId));
        return Effect.succeed(ofKeptBack ? NOTHING : frame);
      }
      if (message.method !== "tools/call") return Effect.succeed(frame);
      const outgoing = waiting.get(message.id);
      waiting.delete(message.id);
      // Its call ended before the frame came this far: it wants nothing sent.
      if (outgoing === undefined) {
        keptBack.add(message.id);
        return Effect.succeed(NOTHING);
      }
      return outgoing.boundary.cross.pipe(
        Effect.flatMap((open) => {
          if (open) return Effect.succeed(frame);
          keptBack.add(message.id);
          return Deferred.succeed(outgoing.refused, undefined).pipe(Effect.as(NOTHING));
        }),
      );
    });

  return {
    /** Spawns as `spawner` does, with every frame to the server's stdin passing `write`. */
    spawner: (spawner: ChildProcessSpawner.ChildProcessSpawner["Service"]) =>
      ChildProcessSpawner.make((command) =>
        spawner.spawn(command).pipe(
          Effect.map((handle) =>
            ChildProcessSpawner.makeHandle({
              ...handle,
              stdin: Sink.mapInputArrayEffect(handle.stdin, (frames) =>
                Effect.forEach(frames, write),
              ),
            }),
          ),
        ),
      ),
    /** `transport`, with each `tools/call` registered under its id before it is queued. */
    transport: (transport: McpClient.Transport): McpClient.Transport => ({
      ...transport,
      request: (message, tool) =>
        message.method !== "tools/call"
          ? transport.request(message, tool)
          : Effect.gen(function* () {
              const sending = yield* Sending;
              waiting.set(
                message.id,
                sending ?? {
                  boundary: { cross: Effect.succeed(true) },
                  refused: Deferred.makeUnsafe(),
                },
              );
              return yield* transport.request(message, tool);
            }).pipe(Effect.ensuring(Effect.sync(() => waiting.delete(message.id)))),
    }),
  };
};

export interface StdioServerConfig {
  readonly name: string;
  readonly command: string;
  readonly args: ReadonlyArray<string>;
  readonly env: Readonly<Record<string, string>>;
  /** Tool names of this server the model may see; absent means all. */
  readonly allowTools?: ReadonlyArray<string> | undefined;
}

export interface ConnectedTools {
  readonly host: ToolHost;
  readonly failures: ReadonlyArray<{ readonly server: string; readonly message: string }>;
  /** Tools hidden because their model names collide. */
  readonly collisions: ReadonlyArray<NameCollision>;
  /** Tools hidden because their names hold a control character. */
  readonly hidden: ReadonlyArray<ToolRef>;
}

export const AGENT_VERSION = "0.1.0";

/** What a platform needs to start a process. Credentials in the agent's environment stay there. */
const INHERITED_VARIABLES = {
  win32: [
    "SystemRoot",
    "windir",
    "PATH",
    "PATHEXT",
    "TEMP",
    "TMP",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "ComSpec",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
    // libuv copies these into every Windows child whatever the given environment says.
    "HOMEDRIVE",
    "HOMEPATH",
    "LOGONSERVER",
    "SYSTEMDRIVE",
    "USERDOMAIN",
    "USERNAME",
  ],
  posix: ["PATH", "HOME", "LANG", "TMPDIR"],
} as const;

/** The variables of `env` an MCP server inherits on `platform`; Windows names match in any case. */
export const inheritedEnvironment = (
  env: Readonly<Record<string, string | undefined>>,
  platform: string,
): Readonly<Record<string, string>> => {
  const windows = platform === "win32";
  const fold = (name: string) => (windows ? name.toUpperCase() : name);
  const wanted = new Set<string>(
    (windows ? INHERITED_VARIABLES.win32 : INHERITED_VARIABLES.posix).map(fold),
  );
  return Object.fromEntries(
    Object.entries(env).flatMap(([name, value]) =>
      value !== undefined && wanted.has(fold(name)) ? [[name, value]] : [],
    ),
  );
};

/**
 * Declared variables win over inherited ones. Names are one variable regardless of case on
 * Windows only, so there a declared `Path` replaces `PATH`, and of two declared names that
 * differ in case the later one is kept; elsewhere `path` and `PATH` are two variables.
 */
export const childEnvironment = (
  inherited: Readonly<Record<string, string>>,
  declared: Readonly<Record<string, string>>,
  platform: string,
): Record<string, string> => {
  const key = platform === "win32" ? (name: string) => name.toUpperCase() : (name: string) => name;
  const merged = new Map<string, readonly [string, string]>();
  for (const [name, value] of Object.entries(inherited)) merged.set(key(name), [name, value]);
  for (const [name, value] of Object.entries(declared)) {
    // Deleted first, so the declared spelling of the name is the one the child sees.
    merged.delete(key(name));
    merged.set(key(name), [name, value]);
  }
  return Object.fromEntries(merged.values());
};

/**
 * Starts each stdio MCP server, lists its tools, and returns one host over all of them. A server
 * that fails to start or list is left out and reported, so one broken server costs only its tools.
 * The caller's scope owns the processes.
 */
export const connectStdioTools = Effect.fn("NablaAgent.connectStdioTools")(function* (
  servers: ReadonlyArray<StdioServerConfig>,
  options: {
    readonly cwd: string;
    readonly policy: ToolPolicy;
    /** From `inheritedEnvironment`; each server adds its declared `env` on top. */
    readonly inheritedEnv: Readonly<Record<string, string>>;
    /** `process.platform`, which decides whether variable names ignore case. */
    readonly platform: string;
  },
) {
  const parent = yield* Effect.scope;
  const spawner = yield* ChildProcessSpawner.ChildProcessSpawner;
  const connections = new Map<
    string,
    { readonly client: McpClient.McpClient; readonly tools: ReadonlyMap<string, McpSchema.Tool> }
  >();
  const listed: Array<ServerTools> = [];
  const failures: Array<{ readonly server: string; readonly message: string }> = [];

  for (const server of servers) {
    const scope = yield* Scope.fork(parent);
    const guard = makeSendGuard();
    // Each step fails with what the user is told; the client's own text can carry paths.
    const connected = yield* Effect.gen(function* () {
      const transport = yield* McpClient.stdio({
        command: ChildProcess.make(server.command, [...server.args], {
          cwd: options.cwd,
          env: childEnvironment(options.inheritedEnv, server.env, options.platform),
          extendEnv: false,
        }),
        // effect/ai pins one revision; servers that only speak an older one fail to connect.
        protocol: McpProtocol.v2025_11_25,
      }).pipe(
        Effect.provideService(ChildProcessSpawner.ChildProcessSpawner, guard.spawner(spawner)),
        Effect.mapError(() => "It could not be started."),
      );
      const client = yield* McpClient.make({ name: "nabla-agent", version: AGENT_VERSION }).pipe(
        Effect.provideService(McpClient.Transport, guard.transport(transport)),
        Effect.mapError(
          () =>
            `It did not complete the MCP handshake on protocol revision ${McpProtocol.v2025_11_25.protocolVersion}.`,
        ),
      );
      const listed = yield* client
        .listTools()
        .pipe(Effect.mapError(() => "It did not list its tools."));
      return { client, tools: listed };
    }).pipe(Effect.provideService(Scope.Scope, scope), Effect.result);
    if (Result.isFailure(connected)) {
      yield* Scope.close(scope, Exit.void);
      failures.push({ server: server.name, message: connected.failure });
      continue;
    }
    const allowed =
      server.allowTools === undefined
        ? connected.success.tools
        : connected.success.tools.filter((tool) => server.allowTools!.includes(tool.name));
    connections.set(server.name, {
      client: connected.success.client,
      tools: new Map(allowed.map((tool) => [tool.name, tool])),
    });
    listed.push({
      server: server.name,
      tools: allowed.map((tool) => ({
        name: tool.name,
        description: tool.description,
        inputSchema: tool.inputSchema as Readonly<Record<string, unknown>>,
      })),
    });
  }

  const catalog = toolCatalog(listed, options.policy);
  // Only what the catalog offers can run, each entry bound to its own server's client and tool.
  const offered = makeToolPairMap<{
    readonly client: McpClient.McpClient;
    readonly tool: McpSchema.Tool;
  }>();
  for (const definition of catalog.tools) {
    const connection = connections.get(definition.server);
    const tool = connection?.tools.get(definition.tool);
    if (connection !== undefined && tool !== undefined) {
      offered.set(definition, { client: connection.client, tool });
    }
  }
  const host: ToolHost = {
    tools: catalog.tools,
    call: (definition, args, boundary) => {
      const bound = offered.get(definition);
      if (bound === undefined) {
        return Effect.fail(
          new ToolServerFailure({ server: definition.server, tool: definition.tool }),
        );
      }
      return Effect.gen(function* () {
        const refused = yield* Deferred.make<void>();
        // The whole result goes to the engine, `_meta` included; only the model's copy is cut.
        return yield* bound.client.callTool({ tool: bound.tool, arguments: { ...args } }).pipe(
          Effect.map((result) => ({
            content: JSON.parse(JSON.stringify(result.content)) as ReadonlyArray<unknown>,
            ...(result.structuredContent === undefined
              ? {}
              : { structuredContent: result.structuredContent }),
            ...(result.isError === undefined ? {} : { isError: result.isError }),
            ...(result._meta === undefined ? {} : { _meta: result._meta }),
          })),
          Effect.mapError(
            (cause) =>
              new ToolServerFailure({ server: definition.server, tool: definition.tool, cause }),
          ),
          Effect.provideService(Sending, { boundary, refused }),
          // Kept back at the stdin: the server never got the request, so no answer comes.
          Effect.raceFirst(
            Deferred.await(refused).pipe(
              Effect.andThen(
                Effect.fail(
                  new ToolCallNotSent({ server: definition.server, tool: definition.tool }),
                ),
              ),
            ),
          ),
        );
      });
    },
  };
  return {
    host,
    failures,
    collisions: catalog.collisions,
    hidden: catalog.hidden,
  } satisfies ConnectedTools;
});
