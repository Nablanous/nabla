import * as ProviderHost from "@nabla-engine/provider-core/server/ProviderHost";
import { ProviderCredentialError } from "@nabla-engine/provider-core/server/errors";
import type { ProviderAdapterV2RuntimePolicy } from "@nabla-engine/provider-core/server/ProviderAdapter";
import * as Digest from "effect/crypto/Digest";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Predicate from "effect/Predicate";

import { resolveAttachmentPath } from "../attachmentStore.ts";
import * as ServerSecretStore from "../auth/ServerSecretStore.ts";
import * as BackgroundPolicy from "../background/BackgroundPolicy.ts";
import * as ServerConfig from "../config.ts";
import { claudeAllowedTools } from "../mcp/claudeAllowedTools.ts";
import { ActionToolkit } from "../mcp/toolkits/actions/tools.ts";
import { connectedToolRequest } from "../nabla/nablaAppsApproval.ts";
import { CLAUDE_READ_ONLY_ENGINE_MCP_ALLOWED_TOOLS } from "../orchestration-v2/Adapters/ClaudeAdapterV2.ts";
import * as ServerLifecycleEvents from "../serverLifecycleEvents.ts";
import * as ServerSettings from "../serverSettings.ts";
import * as DocumentText from "./DocumentText.ts";
import * as ProviderCredentialStore from "./ProviderCredentialStore.ts";

/** A turn that may change nothing: a plan, a read-only sandbox, or a ceiling that asks first. */
const onlyReads = (policy: ProviderAdapterV2RuntimePolicy): boolean =>
  policy.interactionMode === "plan" ||
  policy.maxRuntimeMode === "approval-required" ||
  (Predicate.hasProperty(policy.sandboxPolicy, "type") && policy.sandboxPolicy.type === "readOnly");

const OWN_TOOLS: ReadonlySet<string> = new Set(claudeAllowedTools);
const READING_TOOLS: ReadonlySet<string> = new Set(CLAUDE_READ_ONLY_ENGINE_MCP_ALLOWED_TOOLS);

/**
 * Nabla: the lists Claude's chats use. The engine itself asks inside those of its tools that need a
 * person; the ones that merge, review and rerun are in neither list, so they ask here.
 */
export const connectedTools: ProviderHost.ProviderHostConnectedTools = {
  runsUnasked: (tool, policy) => (onlyReads(policy) ? READING_TOOLS : OWN_TOOLS).has(tool),
  actions: Object.keys(ActionToolkit.tools),
  describe: connectedToolRequest,
};

export const layer = Layer.effect(
  ProviderHost.ProviderHost,
  Effect.gen(function* () {
    const config = yield* ServerConfig.ServerConfig;
    const serverSettings = yield* ServerSettings.ServerSettingsService;
    const backgroundPolicy = yield* BackgroundPolicy.BackgroundPolicy;
    const secrets = yield* ServerSecretStore.ServerSecretStore;
    const digest = yield* Digest.Digest;
    const fileSystem = yield* FileSystem.FileSystem;
    // Optional so standalone provider layers in tests probe at once.
    const lifecycleEvents = yield* Effect.serviceOption(
      ServerLifecycleEvents.ServerLifecycleEvents,
    );
    return ProviderHost.ProviderHost.of({
      paths: {
        cwd: config.cwd,
        baseDir: config.baseDir,
        stateDir: config.stateDir,
        providerStatusCacheDir: config.providerStatusCacheDir,
        attachmentsDir: config.attachmentsDir,
      },
      settings: {
        get: serverSettings.getSettings,
        withSnapshot: serverSettings.withSettingsSnapshot,
        changes: serverSettings.streamChanges,
        subscribe: serverSettings.subscribeChanges,
      },
      shouldRunBackgroundWork: backgroundPolicy.shouldRunScopeWork,
      connectedTools,
      ...Option.match(lifecycleEvents, {
        onNone: () => ({}),
        onSome: (events) => ({ awaitServerReady: events.awaitReady }),
      }),
      resolveAttachmentPath: (attachment) =>
        resolveAttachmentPath({ attachmentsDir: config.attachmentsDir, attachment }),
      // DocumentText owns the path-resolution span.
      resolveExtractedTextPath: Effect.fnUntraced(
        function* (path) {
          return yield* DocumentText.resolveExtractedTextPath(path);
        },
        Effect.provideService(FileSystem.FileSystem, fileSystem),
      ),
      credentials: Effect.fn("ProviderHost.credentials")(function (namespace, bindingId) {
        return ProviderCredentialStore.make(namespace, bindingId).pipe(
          Effect.map((store) => ({
            binding: store.binding,
            get: store.get.pipe(
              Effect.mapError((cause) => new ProviderCredentialError({ operation: "get", cause })),
            ),
            set: (credentials: Uint8Array) =>
              store
                .set(credentials)
                .pipe(
                  Effect.mapError(
                    (cause) => new ProviderCredentialError({ operation: "set", cause }),
                  ),
                ),
            remove: store.remove.pipe(
              Effect.mapError(
                (cause) => new ProviderCredentialError({ operation: "remove", cause }),
              ),
            ),
          })),
          Effect.provideService(ServerSecretStore.ServerSecretStore, secrets),
          Effect.provideService(Digest.Digest, digest),
        );
      }),
    });
  }),
);
