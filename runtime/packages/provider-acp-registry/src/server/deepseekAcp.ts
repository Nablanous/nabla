import type {
  OrchestrationV2ProviderFailure,
  ProviderApprovalOption,
  ProviderOptionDescriptor,
  ProviderRequestKind,
  RuntimeMode,
} from "@nabla-engine/contracts";
import type * as EffectAcpSchema from "@nabla-engine/effect-acp/compat";
import * as EffectAcpErrors from "@nabla-engine/effect-acp/errors";
import type {
  AcpAdapterV2Flavor,
  AcpApprovalDescription,
  AcpChatAnswer,
} from "@nabla-engine/provider-acp/server/adapter";
import type * as AcpSessionRuntime from "@nabla-engine/provider-acp/server/AcpSessionRuntime";
import { findModelConfigOption } from "@nabla-engine/provider-acp/server/runtimeModel";
import { flattenSelectChoices } from "@nabla-engine/provider-acp/server/sessionConfig";
import { makeProviderFailure } from "@nabla-engine/provider-core/server/failure";
import type { ProviderAdapterV2RuntimePolicy } from "@nabla-engine/provider-core/server/ProviderAdapter";
import {
  type ProviderHostConnectedTools,
  UNKNOWN_CONNECTED_TOOLS,
} from "@nabla-engine/provider-core/server/ProviderHost";
import { isPrivateNetworkHost } from "@nabla-engine/shared/hostClassification";
import { workspaceRelativeFilePath } from "@nabla-engine/shared/path";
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

export const record = (value: unknown): Record<string, unknown> | undefined =>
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

/** `DeepSeek-V4-Pro` as the rest of Nabla writes it. A model of the person's own settings keeps its name. */
const withPlainName = (name: string): string =>
  name.startsWith("DeepSeek-") ? name.replaceAll("-", " ") : name;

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
    const name = withPlainName(model.name);
    return [{ ...model, id, name, ...(reasoningEffort === undefined ? {} : { reasoningEffort }) }];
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

type ToolInput = Readonly<Record<string, unknown>>;
export const text = (value: unknown): string => (typeof value === "string" ? value.trim() : "");

/** The files a patch names, by the lines dsh reads them from. */
const PATCHED_FILE = /^[\s\u0085]*\*\*\* (?:Add File|Update File|Delete File|Move to): ([\s\S]+)$/u;
const patchedFiles = (patch: unknown): ReadonlyArray<string> =>
  text(patch)
    .split(/\r?\n/u)
    .flatMap((line) => PATCHED_FILE.exec(line)?.[1]?.trim() ?? []);

/** The answers that cover all of a chat, in the words every agent's card has (D845). */
export const FOR_CHAT = {
  commands: "Allow all commands in this chat",
  pages: "Always allow web pages",
  searches: "Always allow web searches",
  files: "Always allow file searches",
  tool: "Always allow this session",
} as const;

/** How a card asks about one of dsh's own tools. */
interface ToolQuestion {
  readonly requestKind: ProviderRequestKind;
  readonly appName?: string;
  /** What the call acts on. */
  readonly target: (input: ToolInput) => ReadonlyArray<string>;
  /** Its arguments that are in `target`, or that a person need not judge. The rest is shown as it is. */
  readonly known: ReadonlyArray<string>;
  readonly forChat?: string;
}
/** More than its sandbox gives, which dsh asks with a reason. A card says both in words. */
const ESCALATION = ["sandbox_permissions", "justification"];

const SHELL: ToolQuestion = {
  requestKind: "command",
  target: ({ command }) => [text(command)],
  known: ["command", "description", "timeoutMs", "workdir", "run_in_background", ...ESCALATION],
  forChat: FOR_CHAT.commands,
};
const READER: ToolQuestion = {
  requestKind: "file-read",
  target: ({ file_path, path, pattern }) => [
    text(file_path) || text(path),
    text(pattern) && `Search for: ${text(pattern)}`,
  ],
  known: ["file_path", "path", "pattern", "offset", "limit"],
};
const EDITOR: ToolQuestion = {
  requestKind: "file-change",
  target: ({ file_path, input }) => [...new Set([text(file_path), ...patchedFiles(input)])],
  known: [
    "file_path",
    "input",
    "content",
    "old_string",
    "new_string",
    "replace_all",
    ...ESCALATION,
  ],
};
const TOOL_QUESTIONS: Readonly<Record<string, ToolQuestion>> = {
  bash: SHELL,
  pwsh: SHELL,
  // The card asks "Open this page?" about a command that is one web address.
  web_fetch: {
    requestKind: "command",
    target: ({ url }) => [text(url)],
    known: ["url"],
    forChat: FOR_CHAT.pages,
  },
  web_search: {
    requestKind: "command",
    appName: "web search",
    target: ({ queries }) => (Array.isArray(queries) ? queries.map(text) : []),
    known: ["queries"],
    forChat: FOR_CHAT.searches,
  },
  workflow: {
    requestKind: "command",
    target: ({ script }) => [text(script)],
    known: ["script", "meta"],
  },
  read: READER,
  read_image: READER,
  glob: READER,
  grep: READER,
  write: EDITOR,
  edit: EDITOR,
  apply_patch: EDITOR,
};

/** Why a call needs the person, where the call alone does not show it. */
function askedBecause(kind: ProviderRequestKind, input: ToolInput): string {
  if (kind === "file-read") return "DeepSeek wants to read files outside this project.";
  const wider = text(input.sandbox_permissions);
  switch (wider) {
    case "":
      // Nabla's plugin asks about an edit inside the project only for these files.
      return kind === "file-change" ? "This change can start programs." : "";
    case "workspace-write":
      return "DeepSeek wants to change files in this project.";
    case "danger-full-access":
      return kind === "file-change"
        ? "DeepSeek wants to change files outside this project."
        : "DeepSeek wants to use this computer without limits.";
    default:
      return `DeepSeek wants more access: ${wider}.`;
  }
}

/** How dsh names a tool of a connected server. */
const CONNECTED_TOOL = /^mcp__(.+?)__(.+)$/u;
/** dsh's own tools for what such a server keeps, which name the server in their arguments. */
const RESOURCE_TOOLS: ReadonlySet<string> = new Set([
  "list_mcp_resources",
  "list_mcp_resource_templates",
  "read_mcp_resource",
]);

/**
 * What a request asks for: a call that Nabla's plugin makes dsh ask about, or a way out of dsh's
 * sandbox. dsh sends no words of its own with either, so they come from the call itself.
 */
export function describeDeepSeekApproval(
  request: EffectAcpSchema.RequestPermissionRequest,
  workspace: string | null,
  describeTool: ProviderHostConnectedTools["describe"],
): AcpApprovalDescription {
  const { rawInput } = request.toolCall;
  const name = text(request.toolCall.title);
  const input: ToolInput = record(rawInput) ?? {};
  const [, server, tool] = CONNECTED_TOOL.exec(name) ?? [];
  if (server !== undefined && tool !== undefined) {
    return { requestKind: "permission", ...describeTool(server, tool, rawInput) };
  }
  if (RESOURCE_TOOLS.has(name) && text(input.server) !== "") {
    const { server: keeper, ...rest } = input;
    return { requestKind: "permission", ...describeTool(text(keeper), name, rest) };
  }
  const question = Object.hasOwn(TOOL_QUESTIONS, name) ? TOOL_QUESTIONS[name] : undefined;
  const target = question?.target(input).filter((line) => line !== "") ?? [];
  if (question === undefined || target.length === 0) {
    const call = rawInput === undefined ? name : `${name} ${JSON.stringify(rawInput)}`;
    return { requestKind: "command", prompt: call || "DeepSeek did not say what it would do." };
  }
  const { requestKind, appName, known } = question;
  const others = Object.entries(input).filter(([key]) => !known.includes(key));
  const folder = text(input.workdir);
  return {
    requestKind,
    ...(appName === undefined ? {} : { appName }),
    ...(folder === "" ? {} : { cwd: folder }),
    prompt: [
      ...(requestKind === "file-change"
        ? target.map((file) => workspaceRelativeFilePath(file, workspace) ?? file)
        : target),
      others.length === 0 ? "" : JSON.stringify(Object.fromEntries(others)),
      askedBecause(requestKind, input),
      text(input.justification),
    ]
      .filter((line) => line !== "")
      .join("\n"),
  };
}

/** For an agent that is told of the one request only: the chat keeps any lasting answer itself. */
export const APPROVAL_OPTIONS: ReadonlyArray<ProviderApprovalOption> = [
  { decision: "accept", label: "Approve" },
  { decision: "decline", label: "Decline" },
];

export const isOnTheWeb = (address: string) =>
  URL.canParse(address) && !isPrivateNetworkHost(new URL(address).hostname);

/**
 * The answer for the whole chat, which the session keeps in dsh's place. Whatever reaches past the
 * project has none, so it is asked about each time, and so is a page of this computer or network.
 */
export function deepSeekChatAnswer({
  toolCall,
}: EffectAcpSchema.RequestPermissionRequest): AcpChatAnswer | undefined {
  const name = text(toolCall.title);
  if (CONNECTED_TOOL.test(name)) return { covers: name, label: FOR_CHAT.tool };
  const question = Object.hasOwn(TOOL_QUESTIONS, name) ? TOOL_QUESTIONS[name] : undefined;
  const input = record(toolCall.rawInput);
  if (question?.forChat === undefined || input === undefined) return undefined;
  if (name === "web_fetch" && !isOnTheWeb(text(input.url))) return undefined;
  const wider = input.sandbox_permissions;
  return (wider === undefined || wider === "workspace-write") &&
    Object.keys(input).every((key) => question.known.includes(key))
    ? { covers: question.forChat, label: question.forChat }
    : undefined;
}

const isAcpRequestError = Schema.is(EffectAcpErrors.AcpRequestError);
/** How dsh 0.3.0-rc.5 passes on what ended a turn, DeepSeek's own answer included. */
const TURN_FAILED = /^Internal error: turn failed: ([\s\S]+)$/u;

/** What ends a turn on DeepSeek's side, and what the person can do about it. */
const TURN_REASONS: ReadonlyArray<{
  readonly said: RegExp;
  readonly reason: string;
  /** Whether it is about the key, which dsh reads only when it starts. */
  readonly key?: true;
}> = [
  {
    said: /^llm-deepseek: no API key\b/iu,
    reason: "Add your DeepSeek API key in Agent Hub › Providers.",
    key: true,
  },
  {
    said: /^Authentication Fails\b/iu,
    reason: "DeepSeek did not accept your API key. Save a new one in Agent Hub › Providers.",
    key: true,
  },
  {
    said: /^Insufficient Balance\b/iu,
    reason: "Your DeepSeek balance is used up. Top up at platform.deepseek.com, then try again.",
  },
  {
    said: /^Rate limit reached\b/iu,
    reason: "DeepSeek is getting too many requests from your account. Try again in a minute.",
  },
  { said: /\boverloaded\b|\bis too busy\b/iu, reason: "DeepSeek is busy. Try again in a minute." },
  {
    said: /^DeepSeek Messages (?:transport failed|stream (?:idle timeout|ended before))\b/iu,
    reason: "Nabla could not reach DeepSeek. Check your internet connection and try again.",
  },
];

const turnReason = (failure: unknown) => {
  const said = isAcpRequestError(failure)
    ? TURN_FAILED.exec(failure.errorMessage)?.[1]?.trim()
    : undefined;
  return said === undefined ? undefined : TURN_REASONS.find((row) => row.said.test(said));
};

/** Why a turn ended without an answer. What is not in the list keeps the general sentence. */
export function deepSeekPromptFailure(failure: unknown): OrchestrationV2ProviderFailure {
  const known = turnReason(failure);
  return makeProviderFailure({
    cause: failure,
    class: "provider_error",
    ...(known !== undefined
      ? { message: known.reason, fromNabla: true }
      : isAcpRequestError(failure)
        ? { message: failure.errorMessage, code: String(failure.code) }
        : {}),
  });
}

/** The parts of a dsh session that differ from any other ACP agent's. */
export const makeDeepSeekFlavor = ({
  runsUnasked,
  describe,
}: ProviderHostConnectedTools = UNKNOWN_CONNECTED_TOOLS) =>
  ({
    // What the agent is told it runs on. The driver's own name says nothing to a person who asks.
    runtimeHarness: "DeepSeek",
    promptFailure: deepSeekPromptFailure,
    // The key belongs to the process: the next message starts one with the key that is saved then.
    restartRuntimeAfterPromptError: (error) => turnReason(error)?.key === true,
    // The sandbox and the agent belong to the process, so another one of either starts a new one.
    runtimeKeyForPolicy: (policy) => {
      const sandbox = deepSeekSandboxMode(policy);
      const agent = policy.agentProfile;
      return agent === undefined ? sandbox : `${sandbox} ${agent.id}@${agent.revision}`;
    },
    // Nabla's own tools run as they do for Claude. About all else a person answers, or nobody does.
    permissionDisposition: (policy, request) => {
      if (runsUnasked(request.toolCall.title ?? "", policy)) return "allow";
      return policy.approvalPolicy === "never" ? "deny" : "ask";
    },
    describeApproval: (request, workspace) =>
      describeDeepSeekApproval(request, workspace, describe),
    approvalOptions: () => APPROVAL_OPTIONS,
    chatAnswer: deepSeekChatAnswer,
    normalizeSessionUpdate: normalizeDeepSeekSessionUpdate,
    resolveModelId: ({ model }) => deepSeekModelValue(model),
  }) satisfies Partial<AcpAdapterV2Flavor>;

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
