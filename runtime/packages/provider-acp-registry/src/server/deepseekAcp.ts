import type {
  ProviderApprovalOption,
  ProviderOptionDescriptor,
  ProviderRequestKind,
  RuntimeMode,
} from "@nabla-engine/contracts";
import type * as EffectAcpSchema from "@nabla-engine/effect-acp/compat";
import type {
  AcpAdapterV2Flavor,
  AcpApprovalDescription,
} from "@nabla-engine/provider-acp/server/adapter";
import type * as AcpSessionRuntime from "@nabla-engine/provider-acp/server/AcpSessionRuntime";
import { findModelConfigOption } from "@nabla-engine/provider-acp/server/runtimeModel";
import { flattenSelectChoices } from "@nabla-engine/provider-acp/server/sessionConfig";
import type { ProviderAdapterV2RuntimePolicy } from "@nabla-engine/provider-core/server/ProviderAdapter";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Option from "effect/Option";
import * as Path from "effect/Path";
import * as Schema from "effect/Schema";

import type { AcpRegistrySettings } from "../settings.ts";
import type { AcpRegistryLiveConfiguration } from "./probe.ts";

/** Nabla: DeepSeek Harness (`dsh --profile acp`), by its id in Nabla's harness catalog. */
const DEEPSEEK_HARNESS_ID = "dsh";

/** Whether an instance runs DeepSeek Harness from Nabla's engine list. */
export const isDeepSeekHarness = (
  settings: Pick<AcpRegistrySettings, "source" | "harness">,
): boolean => settings.source === "local" && settings.harness === DEEPSEEK_HARNESS_ID;

/** What dsh 0.3's own sandbox lets a session do, from the narrowest. `DSH_PERMISSION_MODE` sets it. */
const SANDBOX_MODES = ["read-only", "workspace-write", "danger-full-access"] as const;
export type DeepSeekSandboxMode = (typeof SANDBOX_MODES)[number];

/**
 * The access levels a chat offers for it. `auto` is left out: dsh has nothing between editing the
 * project and full access.
 */
export const DEEPSEEK_RUNTIME_MODES: ReadonlyArray<RuntimeMode> = [
  "approval-required",
  "auto-accept-edits",
  "full-access",
];

const record = (value: unknown): Record<string, unknown> | undefined =>
  typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : undefined;

const narrowest = (modes: ReadonlyArray<DeepSeekSandboxMode>): DeepSeekSandboxMode =>
  SANDBOX_MODES.find((mode) => modes.includes(mode)) ?? "read-only";

function modeForAccess(mode: RuntimeMode): DeepSeekSandboxMode {
  switch (mode) {
    case "full-access":
      return "danger-full-access";
    case "auto-accept-edits":
    case "auto":
      return "workspace-write";
    default:
      return "read-only";
  }
}

function modeForSandboxPolicy(policy: unknown): DeepSeekSandboxMode {
  switch (record(policy)?.type) {
    case "dangerFullAccess":
      return "danger-full-access";
    case "workspaceWrite":
      return "workspace-write";
    default:
      return "read-only";
  }
}

/**
 * The sandbox a turn's process starts in: the narrowest of the chat's access, its plan mode, an
 * administrator's ceiling and any policy that names a sandbox or asks before it acts. Whatever this
 * does not know is read-only, where dsh asks before every change.
 */
export function deepSeekSandboxMode(policy: ProviderAdapterV2RuntimePolicy): DeepSeekSandboxMode {
  if (policy.interactionMode === "plan") return "read-only";
  return narrowest([
    modeForAccess(policy.runtimeMode),
    ...(policy.maxRuntimeMode === undefined ? [] : [modeForAccess(policy.maxRuntimeMode)]),
    ...(policy.sandboxPolicy === undefined ? [] : [modeForSandboxPolicy(policy.sandboxPolicy)]),
    ...(policy.approvalPolicy === undefined || policy.approvalPolicy === "never"
      ? []
      : policy.sandboxPolicy === undefined
        ? (["read-only"] as const)
        : (["workspace-write"] as const)),
  ]);
}

// dsh names a model by the JSON text of its provider and the provider's name for it.
const ModelRoute = Schema.fromJsonString(Schema.Tuple([Schema.String, Schema.String]));
const decodeModelRoute = Schema.decodeUnknownOption(ModelRoute);
const encodeModelRoute = Schema.encodeSync(ModelRoute);

/** The names Nabla's cost check and its records take (`_SLUG_RE` in its `chat_engine.py`). */
const MODEL_NAME = /^[A-Za-z0-9][A-Za-z0-9._:/@+[\]-]{0,127}$/u;

/** A dsh model as `provider/model`, or undefined for one that has no such name. */
export function deepSeekModelName(value: string): string | undefined {
  const route = Option.getOrUndefined(decodeModelRoute(value));
  if (route === undefined || route.includes("") || route[0].includes("/")) return undefined;
  const name = route.join("/");
  return MODEL_NAME.test(name) ? name : undefined;
}

/** What dsh calls a model of `deepSeekModelName`. Any other text stays as it is. */
export function deepSeekModelValue(name: string): string {
  const slash = name.indexOf("/");
  return slash <= 0 ? name : encodeModelRoute([name.slice(0, slash), name.slice(slash + 1)]);
}

const MAX_MODELS_TRIED = 16;

/** The session's options with each of its other models chosen in turn. */
export const tryDeepSeekModels = Effect.fn("deepseekAcp.tryModels")(function* (
  runtime: Pick<
    AcpSessionRuntime.AcpSessionRuntime["Service"],
    "getConfigOptions" | "setConfigOption"
  >,
) {
  const option = findModelConfigOption(yield* runtime.getConfigOptions);
  const states: Array<ReadonlyArray<EffectAcpSchema.SessionConfigOption>> = [];
  if (option?.type !== "select") return states;
  const others = flattenSelectChoices(option.options).filter(
    ({ value }) => value !== option.currentValue,
  );
  for (const { value } of others.slice(0, MAX_MODELS_TRIED)) {
    const chosen = yield* Effect.isSuccess(runtime.setConfigOption(option.id, value));
    if (chosen) states.push(yield* runtime.getConfigOptions);
  }
  return states;
});

const isReasoning = (option: ProviderOptionDescriptor): boolean =>
  option.type === "select" && option.role === "reasoning";

// dsh calls it "Reasoning effort", which does not fit beside the model's name in the picker.
const withShortLabel = (option: ProviderOptionDescriptor): ProviderOptionDescriptor =>
  isReasoning(option) ? { ...option, label: "Reasoning" } : option;

/**
 * dsh's models from a new session (`start`) and the same session with each other model chosen
 * (`tried`). dsh tells the reasoning levels of the chosen model only. It lists a model outside its
 * catalog only while that one is chosen, as the model `--profile acp` starts on (0.3.0-rc.5): a
 * chat could leave it but not return, so the first of the catalog takes its place.
 */
export function deepSeekConfiguration(
  start: AcpRegistryLiveConfiguration,
  tried: ReadonlyArray<AcpRegistryLiveConfiguration>,
): AcpRegistryLiveConfiguration {
  const outside =
    tried.length > 0 &&
    !tried.some(({ models }) => models.some(({ id }) => id === start.currentModelId));
  const chosen = (outside ? tried[0] : undefined) ?? start;
  const configOptions = chosen.configOptions.map(withShortLabel);
  const levels = new Map(
    [start, ...tried].map((state) => [
      state.currentModelId,
      state.configOptions.map(withShortLabel).find(isReasoning) ?? null,
    ]),
  );
  const models = start.models.flatMap((model) => {
    const id = deepSeekModelName(model.id);
    if (id === undefined || (outside && model.id === start.currentModelId)) return [];
    const reasoningEffort = levels.get(model.id);
    return [{ ...model, id, ...(reasoningEffort === undefined ? {} : { reasoningEffort }) }];
  });
  const current = chosen.currentModelId === null ? null : deepSeekModelName(chosen.currentModelId);
  return {
    ...chosen,
    configOptions,
    models,
    currentModelId: models.some(({ id }) => id === current) ? (current ?? null) : null,
  };
}

// dsh reports every tool as `other` with its own name as the title (0.3.0-rc.5).
const TOOL_KINDS: Readonly<Record<string, EffectAcpSchema.ToolKind>> = {
  apply_patch: "edit",
  edit: "edit",
  write: "edit",
  read: "read",
  read_image: "read",
  glob: "search",
  grep: "search",
  bash: "execute",
  pwsh: "execute",
  web_fetch: "fetch",
  web_search: "fetch",
};

/** Names what each dsh tool does, so a chat shows an edit as an edit and a command as a command. */
export function normalizeDeepSeekSessionUpdate(
  notification: EffectAcpSchema.SessionNotification,
): EffectAcpSchema.SessionNotification {
  const { update } = notification;
  if (update.sessionUpdate !== "tool_call" || (update.kind ?? "other") !== "other") {
    return notification;
  }
  const name = update.title.trim();
  const kind = Object.hasOwn(TOOL_KINDS, name) ? TOOL_KINDS[name] : undefined;
  if (kind === undefined) return notification;
  const path = record(update.rawInput)?.file_path;
  return {
    ...notification,
    update: {
      ...update,
      kind,
      ...((update.locations?.length ?? 0) === 0 && typeof path === "string" && path.trim() !== ""
        ? { locations: [{ path }] }
        : {}),
    },
  };
}

const WIDER_ACCESS: Readonly<Record<string, string>> = {
  "workspace-write": "change files in this project",
  "danger-full-access": "use this computer without limits",
};

/** What a request asks for. dsh asks only to leave its sandbox, and says how far and why. */
export function describeDeepSeekApproval(
  request: EffectAcpSchema.RequestPermissionRequest,
): AcpApprovalDescription | undefined {
  const input = record(request.toolCall.rawInput);
  const wider = input?.sandbox_permissions;
  if (input === undefined || typeof wider !== "string") return undefined;
  const target = [input.command, input.file_path].find(
    (value): value is string => typeof value === "string" && value.trim() !== "",
  );
  const access = Object.hasOwn(WIDER_ACCESS, wider) ? WIDER_ACCESS[wider] : wider;
  const why = typeof input.justification === "string" ? input.justification.trim() : "";
  const requestKind: ProviderRequestKind =
    typeof input.command === "string" ? "command" : "file-change";
  return {
    requestKind,
    prompt: [target?.trim(), `DeepSeek wants to ${access}.`, why]
      .filter((line): line is string => line !== undefined && line !== "")
      .join("\n"),
  };
}

// dsh takes an answer for the one request only (0.3.0-rc.5), so its card promises no lasting one.
const APPROVAL_OPTIONS: ReadonlyArray<ProviderApprovalOption> = [
  { decision: "accept", label: "Approve" },
  { decision: "decline", label: "Decline" },
];

/** The parts of a dsh session that differ from any other ACP agent's. */
export const deepSeekFlavor = {
  // The sandbox belongs to the process, so another access level starts a new one.
  runtimeKeyForPolicy: deepSeekSandboxMode,
  // dsh asks only to leave its sandbox: a person answers, whatever the tool, or nobody does.
  permissionDisposition: (policy) => (policy.approvalPolicy === "never" ? "deny" : "ask"),
  describeApproval: describeDeepSeekApproval,
  approvalOptions: () => APPROVAL_OPTIONS,
  normalizeSessionUpdate: normalizeDeepSeekSessionUpdate,
  resolveModelId: ({ model }) => deepSeekModelValue(model),
} satisfies Partial<AcpAdapterV2Flavor>;

const encodePatch = Schema.encodeEffect(Schema.fromJsonString(Schema.Unknown));

/**
 * A probe opens a session only to read the models. dsh saves each session before any prompt and
 * offers no way to delete one, so a probe keeps its history in a folder that goes with it. It
 * starts in the narrowest sandbox.
 */
export const isolateDeepSeekProbe = Effect.fn("deepseekAcp.isolateProbe")(function* (
  spawn: AcpSessionRuntime.AcpSpawnInput,
) {
  const fileSystem = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const directory = yield* fileSystem.makeTempDirectoryScoped({ prefix: "nabla-dsh-probe-" });
  const patchPath = path.join(directory, "probe.json");
  const patch = yield* encodePatch([
    { id: "session-persistence-jsonl", config: { root: path.join(directory, "sessions") } },
    { id: "session-projection-cache", disabled: true },
  ]);
  yield* fileSystem.writeFileString(patchPath, patch);
  return {
    ...spawn,
    args: [...spawn.args, "--patch", patchPath],
    env: { ...spawn.env, DSH_PERMISSION_MODE: "read-only" },
  } satisfies AcpSessionRuntime.AcpSpawnInput;
});
