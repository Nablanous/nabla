import type {
  EnvironmentId,
  ProviderInstanceId,
  ProviderInteractionMode,
  RuntimeMode,
  ThreadId,
} from "@nabla-engine/contracts";
import type * as Effect from "effect/Effect";

/**
 * Sent by MCP clients that cannot defer tools themselves. The Nabla MCP server then
 * lists only a core set plus `tool_search`, which lists the rest on demand. Nabla: for a client
 * that sends `deferred-awaited`, a search answers once the client has listed what it found.
 */
export const MCP_TOOL_EXPOSURE_HEADER = "nabla-engine-tool-exposure";
export type McpToolExposureMode = "deferred" | "deferred-awaited";

export const parseMcpToolExposureMode = (
  value: string | undefined,
): McpToolExposureMode | undefined =>
  value === "deferred" || value === "deferred-awaited" ? value : undefined;

export interface McpListingAccess {
  readonly runtimeMode: RuntimeMode;
  readonly interactionMode: ProviderInteractionMode;
}

export interface McpProviderSessionConfig {
  readonly environmentId: EnvironmentId;
  readonly threadId: ThreadId;
  readonly providerSessionId: string;
  readonly providerInstanceId: ProviderInstanceId;
  readonly endpoint: string;
  readonly authorizationHeader: string;
  /** Nabla: names on the last tools/list for this credential. No listing grants no file reads. */
  readonly listedTools?: () => ReadonlySet<string> | undefined;
  readonly syncToolListing?: (
    access: McpListingAccess,
    newProcess?: boolean,
  ) => Effect.Effect<void>;
  /** Omit preview_* instructions when the user withholds agent browser access. */
  readonly browserToolsAvailable: boolean;
  readonly capabilities?: ReadonlySet<string>;
  readonly agentDeviceEnvironment?: Readonly<Record<string, string>>;
  /** True while a delegated task this thread started will wake it with its result. */
  readonly hasPendingWake?: Effect.Effect<boolean>;
  /** Nabla: the engine is linked to Nabla and the credential holds `nabla`: give the memory instructions. */
  readonly nablaMemory?: boolean;
  /** Nabla: true when effective memory access is read-only (Plan mode or a read-only agent ceiling). */
  readonly nablaMemoryReadOnly?: boolean;
}

export function withAgentDeviceEnvironment(
  base: NodeJS.ProcessEnv,
  config: Pick<McpProviderSessionConfig, "agentDeviceEnvironment"> | undefined,
): NodeJS.ProcessEnv {
  const extra = config?.agentDeviceEnvironment;
  if (!extra) return base;
  const separator = extra.PATH_SEPARATOR ?? ":";
  const basePath = base.PATH ?? base.Path;
  const { PATH: shimDir, PATH_SEPARATOR: _separator, ...rest } = extra;
  return {
    ...base,
    ...rest,
    ...(shimDir ? { PATH: basePath ? `${shimDir}${separator}${basePath}` : shimDir } : {}),
  };
}
