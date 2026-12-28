import type {
  BackgroundScope,
  ChatAttachment,
  NablaOverlay,
  ServerSettings,
  ServerSettingsError,
  ThreadId,
} from "@nabla-engine/contracts";
import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import type * as Option from "effect/Option";
import type * as Scope from "effect/Scope";
import type * as Stream from "effect/Stream";

import type { ProviderCredentialError } from "./errors.ts";
import { NablaHarnessStartError } from "./failure.ts";
import type { ProviderAdapterV2RuntimePolicy } from "./ProviderAdapter.ts";

export interface ProviderHostPaths {
  readonly cwd: string;
  readonly baseDir: string;
  readonly stateDir: string;
  readonly providerStatusCacheDir: string;
  /** Where chat attachments are stored; agents that sandbox file reads must be granted it. */
  readonly attachmentsDir: string;
}

export interface ProviderCredentials {
  /** Instances whose bindings are equal share these credentials. */
  readonly binding: { readonly owner: "nabla-engine"; readonly key: string };
  readonly get: Effect.Effect<Option.Option<Uint8Array>, ProviderCredentialError>;
  readonly set: (credentials: Uint8Array) => Effect.Effect<void, ProviderCredentialError>;
  readonly remove: Effect.Effect<void, ProviderCredentialError>;
}

/** Nabla: the tools of connected servers, for an agent that asks Chat before every one of them. */
export interface ProviderHostConnectedTools {
  /** Whether Nabla's own tool of this full name (`mcp__<server>__<tool>`) runs without a question. */
  readonly runsUnasked: (tool: string, runtimePolicy: ProviderAdapterV2RuntimePolicy) => boolean;
  /** Nabla's own tools, by name alone, that act for the person on GitHub or change the chat's servers. */
  readonly actions: ReadonlyArray<string>;
  /** What a call asks a person: the app and what it does there. */
  readonly describe: (
    server: string,
    tool: string,
    input: unknown,
  ) => { readonly appName: string; readonly prompt: string };
}

/** For a host that knows none of the connected tools. */
export const UNKNOWN_CONNECTED_TOOLS: ProviderHostConnectedTools = {
  runsUnasked: () => false,
  actions: [],
  describe: (server, tool, input) => ({
    appName: server,
    prompt: input === undefined ? tool : `${tool} ${JSON.stringify(input)}`,
  }),
};

export class ProviderHost extends Context.Service<
  ProviderHost,
  {
    readonly paths: ProviderHostPaths;
    readonly settings: {
      readonly get: Effect.Effect<ServerSettings, ServerSettingsError>;
      /** Runs `use` on a settings snapshot that no settings write can change until it finishes. */
      readonly withSnapshot: <A, E, R>(
        use: (settings: ServerSettings) => Effect.Effect<A, E, R>,
      ) => Effect.Effect<A, E | ServerSettingsError, R>;
      readonly changes: Stream.Stream<ServerSettings>;
      /** Changes buffered from the moment the scoped subscription is acquired. */
      readonly subscribe: Effect.Effect<Stream.Stream<ServerSettings>, never, Scope.Scope>;
    };
    readonly shouldRunBackgroundWork: (scope: BackgroundScope) => Effect.Effect<boolean>;
    /** Completes once server startup finishes; first provider checks wait for it. */
    readonly awaitServerReady?: Effect.Effect<void>;
    /** Absolute attachment path, or null if the ID does not resolve inside attachmentsDir. */
    readonly resolveAttachmentPath: (attachment: ChatAttachment) => string | null;
    readonly resolveExtractedTextPath?: (path: string) => Effect.Effect<string | undefined>;
    /** Nabla: without it every tool of a connected server asks. */
    readonly connectedTools?: ProviderHostConnectedTools;
    readonly credentials: (
      namespace: string,
      bindingId: string,
    ) => Effect.Effect<ProviderCredentials>;
  }
>()("@nabla-engine/provider-core/server/ProviderHost") {}

/** Nabla: what a turn of a specialized agent shows when its setup is gone. Only a new message loads it. */
export const AGENT_SETUP_NOT_LOADED =
  "This agent's setup from Nabla is no longer loaded. Send the message again.";

export interface NablaAgentHostShape {
  /** The overlay of the agent a turn runs as, or undefined for a basic instance. */
  readonly overlayFor: (input: {
    readonly threadId: ThreadId | undefined;
    readonly runtimePolicy: ProviderAdapterV2RuntimePolicy;
  }) => Effect.Effect<NablaOverlay | undefined, NablaHarnessStartError>;
}

/**
 * Nabla: what a provider package needs from the engine to run a specialized agent (interface 9d).
 * Without the engine's own, no agent starts.
 */
export class NablaAgentHost extends Context.Reference<NablaAgentHostShape>(
  "@nabla-engine/provider-core/server/ProviderHost/NablaAgentHost",
  {
    defaultValue: () => ({
      overlayFor: ({ runtimePolicy }) =>
        runtimePolicy.agentProfile === undefined
          ? Effect.undefined
          : Effect.fail(
              new NablaHarnessStartError({ reason: AGENT_SETUP_NOT_LOADED, retryable: false }),
            ),
    }),
  },
) {}
