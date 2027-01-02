// @effect-diagnostics nodeBuiltinImport:off
import type {
  ProviderApprovalOption,
  ProviderRequestKind,
  RuntimeMode,
} from "@nabla-engine/contracts";
import type * as EffectAcpSchema from "@nabla-engine/effect-acp/compat";
import {
  globMayHoldKeys,
  holdsKeys,
  isGitSettingsName,
  isGuardedFile,
} from "@nabla-engine/shared/nablaGuardedFiles";
import { isNetworkPath, workspaceRelativeFilePath } from "@nabla-engine/shared/path";
import * as NodeFS from "node:fs";
import * as NodePath from "node:path";

export interface AcpRuntimePolicy {
  readonly runtimeMode: RuntimeMode;
  readonly cwd: string | null;
  readonly approvalPolicy?: unknown;
  readonly sandboxPolicy?: unknown;
}

export type AcpPermissionDisposition = "allow" | "ask" | "deny";

export function unknownRecord(value: unknown): Record<string, unknown> | undefined {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : undefined;
}

function resolveAcpPermissionPath(path: string, cwd: string | null): string | undefined {
  const trimmed = path.trim();
  if (trimmed.length === 0) return undefined;
  if (NodePath.isAbsolute(trimmed)) return trimmed;
  if (cwd === null || cwd.trim().length === 0) return undefined;
  return `${cwd}${cwd.endsWith(NodePath.sep) ? "" : NodePath.sep}${trimmed}`;
}

export function acpPathIsWithinRoot(
  path: string,
  root: string,
  paths: NodePath.PlatformPath = NodePath,
): boolean {
  const relative = paths.relative(root, path);
  return (
    relative === "" ||
    (relative !== ".." && !relative.startsWith(`..${paths.sep}`) && !paths.isAbsolute(relative))
  );
}

// Canonicalize existing ancestors for symlink-aware checks of new paths; fail closed on errors.
export function acpCanonicalPathForContainment(path: string): string | undefined {
  // realpath must resolve symlinks before ..; lexical normalization can hide traversal.
  let candidate = path;
  const missingSuffix: Array<string> = [];

  while (true) {
    try {
      return NodePath.resolve(NodeFS.realpathSync.native(candidate), ...missingSuffix);
    } catch (cause) {
      if ((cause as NodeJS.ErrnoException | undefined)?.code !== "ENOENT") {
        return undefined;
      }
    }

    try {
      NodeFS.lstatSync(candidate);
      return undefined;
    } catch (cause) {
      if ((cause as NodeJS.ErrnoException | undefined)?.code !== "ENOENT") {
        return undefined;
      }
    }

    const parent = NodePath.dirname(candidate);
    if (parent === candidate) return undefined;
    missingSuffix.unshift(NodePath.basename(candidate));
    candidate = parent;
  }
}

/**
 * Nabla: a file's paths inside the project, with links followed and as written. Undefined when the
 * file is outside it or nobody can tell.
 */
function pathsInProject(cwd: string | null, path: string): ReadonlyArray<string> | undefined {
  // Before anything opens the path: Windows signs in to the computer a network path names.
  // An agent may read `~` or an address in a way of its own.
  if (isNetworkPath(path.trim()) || /^(?:~|[a-z][a-z\d+.-]+:\/\/)/i.test(path.trim())) {
    return undefined;
  }
  const root = cwd === null ? undefined : resolveAcpPermissionPath(cwd, process.cwd());
  const target = resolveAcpPermissionPath(path, root ?? null);
  if (root === undefined || target === undefined) return undefined;
  const realRoot = acpCanonicalPathForContainment(root);
  const realTarget = acpCanonicalPathForContainment(target);
  return realRoot === undefined ||
    realTarget === undefined ||
    !acpPathIsWithinRoot(realTarget, realRoot)
    ? undefined
    : [NodePath.relative(realRoot, realTarget), NodePath.relative(root, target)];
}

/**
 * Nabla: whether "Auto-accept edits" leaves this edit to the person, because it leaves the project
 * or changes a file that starts programs by itself.
 */
export function editNeedsApproval(cwd: string | null, path: string): boolean {
  const isGitSettings = (inside: string) =>
    isGitSettingsName(inside) && NodeFS.existsSync(NodePath.join(cwd ?? "", inside, "..", "HEAD"));
  return (
    pathsInProject(cwd, path)?.some((inside) => isGuardedFile(inside) || isGitSettings(inside)) ??
    true
  );
}

/** Nabla: whether the person answers this read, because it leaves the project or holds keys. */
function readNeedsApproval(cwd: string | null, path: string): boolean {
  return pathsInProject(cwd, path)?.some(holdsKeys) ?? true;
}

const recordsIn = (value: unknown) =>
  (Array.isArray(value) ? value : [value])
    .map(unknownRecord)
    .filter((entry) => entry !== undefined);

/** Nabla: a call's arguments. Kimi writes them as JSON text until the person has answered. */
function argumentsOf(
  toolCall: Record<string, unknown> | undefined,
): Record<string, unknown> | undefined {
  const given = unknownRecord(toolCall?.rawInput);
  if (given !== undefined) return given;
  for (const { content } of recordsIn(toolCall?.content)) {
    const text = unknownRecord(content)?.text;
    if (typeof text !== "string" || !text.startsWith("{")) continue;
    try {
      return unknownRecord(JSON.parse(text));
    } catch {
      // Words that only begin with a brace.
    }
  }
  return undefined;
}

/** Nabla: every file a tool call names. Agents put them in its locations, diffs or arguments. */
function filesNamedBy(toolCall: Record<string, unknown> | undefined): ReadonlyArray<string> {
  const content = recordsIn(toolCall?.content);
  return [
    ...recordsIn(toolCall?.locations),
    ...content,
    ...content.flatMap((entry) => recordsIn(entry.changes)),
    ...recordsIn(argumentsOf(toolCall)),
  ]
    .flatMap((entry) => [entry.path, entry.oldPath, entry.filePath, entry.file_path])
    .filter((path): path is string => typeof path === "string" && path.trim().length > 0);
}

/** Nabla: the names of the texts that a search of files, or a read of one, is given. */
const FILE_SEARCH_ARGUMENT =
  /^(?:(?:file_?|dir_?)?path|pattern|regex|glob|include|exclude|type|output_?mode|variant)$/iu;
/** Nabla: those that name the files a search reads, which it then reads though they are hidden. */
const NARROWS_SEARCH = /^(?:glob|include)$/iu;

/**
 * Nabla: where a read or search looks, or none when nobody can tell. The agent itself writes the
 * locations. The model writes the arguments, so without locations they count only when a search of
 * files takes every one of them: a `path` added to a web search does not make it one.
 */
function placesReadBy(
  toolCalls: ReadonlyArray<Record<string, unknown> | undefined>,
): ReadonlyArray<string> {
  const files = toolCalls.flatMap(filesNamedBy);
  const given = toolCalls
    .flatMap((toolCall) => Object.entries(argumentsOf(toolCall) ?? {}))
    .filter(([, value]) => typeof value === "string" || typeof value === "object")
    .filter(([, value]) => value !== null);
  // Wherever it looks, such a search may read files with keys.
  const readsKeys = given.some(
    ([name, value]) =>
      NARROWS_SEARCH.test(name) && typeof value === "string" && globMayHoldKeys(value),
  );
  if (readsKeys) return [];
  if (toolCalls.some((toolCall) => recordsIn(toolCall?.locations).length > 0)) return files;
  return given.every(
    ([name, value]) => FILE_SEARCH_ARGUMENT.test(name) && typeof value === "string",
  )
    ? given.map(([, value]) => value as string)
    : [];
}

/** Nabla: the command a call carries. Such a call runs it, whatever kind the agent gives it. */
function commandOf(toolCall: Record<string, unknown> | undefined): string | undefined {
  const input = argumentsOf(toolCall);
  const words = [input?.executable, input?.command, input?.args].flat();
  const command = words
    .filter((word) => typeof word === "string")
    .join(" ")
    .trim();
  return input?.command === undefined && input?.executable === undefined
    ? undefined
    : command || undefined;
}

interface AcpPolicyOperation {
  readonly kind: string | null | undefined;
  readonly locations: ReadonlyArray<{ readonly path: string }> | null | undefined;
  /** Nabla: every file the call names, and where it looks when it is a read or a search. */
  readonly files?: ReadonlyArray<string>;
  readonly places?: ReadonlyArray<string>;
  readonly runsCommand?: boolean;
}

function acpPolicyRequiresApproval(runtimePolicy: AcpRuntimePolicy): boolean {
  return runtimePolicy.approvalPolicy === undefined
    ? runtimePolicy.runtimeMode === "approval-required"
    : runtimePolicy.approvalPolicy !== "never";
}

/** Nabla: whether this access leaves anything to the person. Only full access does not. */
export function acpPolicyAsks(runtimePolicy: AcpRuntimePolicy): boolean {
  return runtimePolicy.approvalPolicy === undefined
    ? runtimePolicy.runtimeMode !== "full-access"
    : runtimePolicy.approvalPolicy !== "never";
}

function isAcpReadKind(toolKind: string): boolean {
  return toolKind === "read" || toolKind === "search" || toolKind === "think";
}

/**
 * Reads of the project never ask; an absent sandbox implies read-only in approval-required mode.
 * Nabla: the person answers for any other file, and when the agent does not say what it reads.
 */
function acpReadDisposition(
  runtimePolicy: AcpRuntimePolicy,
  operation: AcpPolicyOperation,
): AcpPermissionDisposition {
  switch (unknownRecord(runtimePolicy.sandboxPolicy)?.type) {
    case undefined:
    case "readOnly":
    case "workspaceWrite":
    case "dangerFullAccess":
    case "externalSandbox": {
      if (!acpPolicyAsks(runtimePolicy)) return "allow";
      const places = operation.places ?? [];
      return operation.runsCommand ||
        places.length === 0 ||
        places.some((place) => readNeedsApproval(runtimePolicy.cwd, place))
        ? "ask"
        : "allow";
    }
    default:
      return "deny";
  }
}

function acpWorkspaceWriteAllowsMutation(
  runtimePolicy: AcpRuntimePolicy,
  sandboxPolicy: Record<string, unknown>,
  locations: AcpPolicyOperation["locations"],
): boolean {
  const cwd =
    typeof runtimePolicy.cwd === "string" && runtimePolicy.cwd.trim().length > 0
      ? (resolveAcpPermissionPath(runtimePolicy.cwd, process.cwd()) ?? null)
      : null;
  const roots: Array<string> = [];
  if (cwd !== null) {
    const canonicalCwd = acpCanonicalPathForContainment(cwd);
    if (canonicalCwd !== undefined) roots.push(canonicalCwd);
  }
  const writableRoots = sandboxPolicy.writableRoots;
  if (Array.isArray(writableRoots)) {
    for (const writableRoot of writableRoots) {
      if (typeof writableRoot !== "string") continue;
      const resolved = resolveAcpPermissionPath(writableRoot, cwd);
      if (resolved === undefined) continue;
      const canonicalRoot = acpCanonicalPathForContainment(resolved);
      if (canonicalRoot !== undefined) roots.push(canonicalRoot);
    }
  }
  if (roots.length === 0) return false;

  if (locations === undefined || locations === null || locations.length === 0) {
    return false;
  }
  for (const location of locations) {
    const resolved = resolveAcpPermissionPath(location.path, cwd);
    const canonicalPath =
      resolved === undefined ? undefined : acpCanonicalPathForContainment(resolved);
    if (
      canonicalPath === undefined ||
      !roots.some((root) => acpPathIsWithinRoot(canonicalPath, root))
    ) {
      return false;
    }
  }
  return true;
}

function acpOperationDisposition(
  runtimePolicy: AcpRuntimePolicy,
  operation: AcpPolicyOperation,
): AcpPermissionDisposition {
  const toolKind = operation.kind ?? "other";
  if (isAcpReadKind(toolKind)) {
    return acpReadDisposition(runtimePolicy, operation);
  }
  if (acpPolicyRequiresApproval(runtimePolicy)) {
    return "ask";
  }

  const sandboxPolicy = unknownRecord(runtimePolicy.sandboxPolicy);
  switch (sandboxPolicy?.type) {
    case "readOnly":
      return "deny";
    case "workspaceWrite":
      if (isAcpMutationKind(toolKind)) {
        return acpWorkspaceWriteAllowsMutation(
          runtimePolicy,
          sandboxPolicy ?? {},
          operation.locations,
        )
          ? "allow"
          : "deny";
      }
      return "deny";
    case "dangerFullAccess":
    case "externalSandbox":
      return "allow";
    case undefined:
      if (runtimePolicy.runtimeMode === "approval-required") return "deny";
      if (
        runtimePolicy.runtimeMode === "auto-accept-edits" &&
        runtimePolicy.approvalPolicy === undefined
      ) {
        // Nabla: a change that names no file may be anywhere, like "Permit write_file on *".
        const { files = [] } = operation;
        return !isAcpMutationKind(toolKind) ||
          files.length === 0 ||
          files.some((file) => editNeedsApproval(runtimePolicy.cwd, file))
          ? "ask"
          : "allow";
      }
      return "allow";
    default:
      return "deny";
  }
}

function isAcpMutationKind(toolKind: string): boolean {
  return toolKind === "edit" || toolKind === "delete" || toolKind === "move";
}

export function acpPermissionDisposition(
  runtimePolicy: AcpRuntimePolicy,
  request: EffectAcpSchema.RequestPermissionRequest,
  /** Nabla: the call the request points at, when the agent announced it before. */
  trackedToolCall?: Record<string, unknown>,
): AcpPermissionDisposition {
  const calls = [{ ...request.toolCall }, trackedToolCall];
  return acpOperationDisposition(runtimePolicy, {
    kind: request.toolCall.kind,
    locations: request.toolCall.locations,
    files: calls.flatMap(filesNamedBy),
    places: placesReadBy(calls),
    runsCommand: calls.some((call) => commandOf(call) !== undefined),
  });
}

/**
 * Nabla: what a card asks when the agent's adapter has no words of its own: the command, the page,
 * or the agent's title with the files and arguments it leaves out.
 */
export function describeAcpApproval(
  request: EffectAcpSchema.RequestPermissionRequest,
  workspace: string | null,
  trackedToolCall?: Record<string, unknown>,
): { readonly requestKind?: ProviderRequestKind; readonly prompt: string } | undefined {
  const toolCall = { ...request.toolCall };
  const kind = request.toolCall.kind ?? trackedToolCall?.kind;
  const changesFiles = typeof kind === "string" && isAcpMutationKind(kind);
  const input = argumentsOf(toolCall) ?? argumentsOf(trackedToolCall);
  const command = changesFiles ? undefined : (commandOf(toolCall) ?? commandOf(trackedToolCall));
  // The card asks "Open this page?" when all it gets is an address (D845).
  const address = Object.entries(input ?? {}).find(([name]) => /^url$/iu.test(name))?.[1];
  if (
    command === undefined &&
    typeof address === "string" &&
    /^https?:\/\/\S+$/iu.test(address.trim())
  ) {
    return { requestKind: "command", prompt: address.trim() };
  }

  const title = [command, request.toolCall.title, trackedToolCall?.title].find(
    (value) => typeof value === "string" && value.trim() !== "",
  );
  const said = typeof title === "string" ? title.trim() : "";
  const slashed = (text: string) => text.replaceAll("\\", "/");
  const files = [...filesNamedBy(toolCall), ...filesNamedBy(trackedToolCall)].map(
    (file) => workspaceRelativeFilePath(file, workspace) ?? file,
  );
  const words = recordsIn(toolCall.content).flatMap(({ content }) => {
    const text = unknownRecord(content)?.text;
    return typeof text === "string" ? [text] : [];
  });
  const details =
    files.length > 0
      ? files.filter((file) => file !== "." && !slashed(said).includes(slashed(file)))
      : command !== undefined
        ? []
        : input !== undefined && kind !== "switch_mode"
          ? Object.values(input).every((value) => said.includes(String(value)))
            ? []
            : [JSON.stringify(input)]
          : // A title of one word is the tool's name: what it would do is in the agent's own text.
            /\s/u.test(said) && kind !== "switch_mode"
            ? []
            : words;
  const prompt = [...new Set([said, ...details])].filter((line) => line !== "").join("\n");
  if (prompt === "") return undefined;
  if (changesFiles) return { requestKind: "file-change", prompt };
  const readsFiles = command === undefined && (kind === "read" || kind === "search");
  return { requestKind: readsFiles && files.length > 0 ? "file-read" : "command", prompt };
}

/**
 * Nabla: the answers a card offers. The lasting one is in the agent's own words, since it may cover
 * every later command or the whole project, and it is left out when the agent has none.
 */
export function acpApprovalOptions(
  options: ReadonlyArray<EffectAcpSchema.PermissionOption>,
): ReadonlyArray<ProviderApprovalOption> {
  const lasting = options.find(({ kind }) => kind === "allow_always")?.name.trim();
  return [
    { decision: "accept", label: "Approve" },
    ...(lasting === undefined
      ? []
      : [{ decision: "acceptForSession" as const, label: lasting || "Always allow this session" }]),
    { decision: "decline", label: "Decline" },
  ];
}

export function acpMcpToolApprovalElicitationDisposition(
  runtimePolicy: AcpRuntimePolicy,
  request: EffectAcpSchema.CreateElicitationRequest,
  nativeRequestId?: string,
): "ask" | "allow" | undefined {
  if (
    request.mode !== "form" ||
    (unknownRecord(request._meta)?.codex_approval_kind !== "mcp_tool_call" &&
      nativeRequestId?.startsWith("mcp_tool_call_approval_") !== true)
  ) {
    return undefined;
  }
  // Nabla: the tool may be one of the person's own servers, so only full access answers for them.
  return acpPolicyAsks(runtimePolicy) ? "ask" : "allow";
}

export function acpClientExecuteDisposition(
  runtimePolicy: AcpRuntimePolicy,
): AcpPermissionDisposition {
  return acpOperationDisposition(runtimePolicy, { kind: "execute", locations: undefined });
}

export interface AcpApprovalGrantInput {
  /** The approved request's ACP tool kind, after ID-only requests take their tracked call's kind. */
  readonly toolKind: string;
  readonly scope: "session" | "turn";
  readonly turnKey: string;
}

export interface AcpClientPolicyGrants {
  readonly recordApproval: (input: AcpApprovalGrantInput) => void;
  readonly allowsExecute: (turnKey: string | null) => boolean;
}

/** ACP cannot link commands to terminals; approved execute requests grant execution for the turn or accepted session. */
export function makeAcpClientPolicyGrants(): AcpClientPolicyGrants {
  let sessionExecute = false;
  let turnExecute: string | null = null;
  return {
    recordApproval: (input) => {
      // Other kinds also show as command cards, but approving them must not open terminals.
      if (input.toolKind !== "execute") return;
      if (input.scope === "session") {
        sessionExecute = true;
      } else {
        turnExecute = input.turnKey;
      }
    },
    allowsExecute: (turnKey) => sessionExecute || (turnKey !== null && turnExecute === turnKey),
  };
}
