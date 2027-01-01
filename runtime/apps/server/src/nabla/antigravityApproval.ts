/**
 * What an Antigravity permission request asks for, and how it can be answered: the CLI writes a
 * command, a file and a connected tool into fields of its own. And the hook that makes it ask:
 * alone it searches the web, reads connected apps and files with keys, and types into a running
 * command without a word.
 */
import type { ProviderApprovalOption } from "@nabla-engine/contracts";
import type * as EffectAcpSchema from "@nabla-engine/effect-acp/compat";
import type {
  AcpApprovalDescription,
  AcpChatAnswer,
} from "@nabla-engine/provider-acp/server/adapter";
import { writeFileStringAtomically } from "@nabla-engine/shared/atomicWrite";
import { KEY_FILE_PATTERNS } from "@nabla-engine/shared/nablaGuardedFiles";
import { workspaceRelativeFilePath } from "@nabla-engine/shared/path";
import { compareSemverVersions, parseSemver } from "@nabla-engine/shared/semver";
import * as SecureRandom from "effect/crypto/SecureRandom";
import * as Effect from "effect/Effect";
import * as Hex from "effect/encoding/Hex";
import * as FileSystem from "effect/FileSystem";
import * as Path from "effect/Path";
import * as Predicate from "effect/Predicate";
import * as ChildProcess from "effect/process/ChildProcess";
import * as ChildProcessSpawner from "effect/process/ChildProcessSpawner";

import { CLAUDE_READ_ONLY_ENGINE_MCP_ALLOWED_TOOLS } from "../orchestration-v2/Adapters/ClaudeAdapterV2.ts";
import { antigravityToolDescriptions } from "../provider/acp/AntigravityProfilePaths.ts";
import { antigravityApprovalOptions } from "../provider/acp/AntigravityProtocol.ts";
import type { AntigravityProfile } from "../provider/antigravityAuthSupport.ts";
import { ALLOW_ALL_SEARCHES } from "./claudeWebPages.ts";
import { ALLOW_ALL_COMMANDS } from "./codexApprovalOptions.ts";
import { connectedToolRequest } from "./nablaAppsApproval.ts";

// Keep the order used by 0.7.7 through 0.7.14: it determines the exact matcher in hooks.json.
const PREVIOUS_HARMLESS_TOOLS: ReadonlyArray<string> = [
  "ask_question",
  "define_subagent",
  "invoke_subagent",
  "manage_subagents",
  "schedule",
  "send_message",
  "swarm",
  "update_steps",
];

/**
 * Tools that reach nothing outside the chat. What a subagent, a timer or a swarm then does passes
 * the hook by itself.
 */
const HARMLESS_TOOLS: ReadonlyArray<string> = [
  ...PREVIOUS_HARMLESS_TOOLS,
  "post_message",
  "read_board",
  "swarm_wait",
];

/** A pattern for every name but these: the CLI's patterns have no "not", and a new tool must ask. */
function everyNameBut(names: ReadonlyArray<string>, start = ""): string {
  const next = new Set(
    names
      .filter((name) => name.length > start.length && name.startsWith(start))
      .map((name) => name.charAt(start.length)),
  );
  const ways = [
    ...(names.includes(start) ? [] : [""]),
    next.size === 0 ? ".+" : `[^${[...next].join("")}].*`,
    ...[...next].map((letter) => letter + everyNameBut(names, start + letter)),
  ];
  return `(?:${ways.join("|")})`;
}

/** "ask", not "force_ask": that one also lifts what the CLI refuses by itself, once a person agrees. */
const ASKS = '{"decision":"ask","reason":"Nabla asks first"}';
/** For a read of the project's files, about which the CLI asks only when it is forced to. */
const FORCES = '{"decision":"force_ask","reason":"Nabla asks first"}';

/**
 * Forces the question before a file with keys. The call comes as one line of JSON, and only one
 * that names no such file gets through the first program: when either of them fails, it asks too.
 */
const asksAboutKeys = (windows: boolean): string =>
  windows
    ? `findstr /i /r /v "${KEY_FILE_PATTERNS.join(" ")}" | findstr /r "^{.*toolCall.*}" >nul && echo ${ASKS}|| echo ${FORCES}`
    : `grep -v -i -E '${KEY_FILE_PATTERNS.join("|")}' | grep -q '^{.*toolCall.*}' && echo '${ASKS}' || echo '${FORCES}'`;

const askHook = (name: string, windows: boolean, harmless = HARMLESS_TOOLS): string => {
  const before = (matcher: string, command: string) => ({
    matcher,
    hooks: [{ type: "command", command, timeout: 60 }],
  });
  return JSON.stringify({
    [name]: {
      PreToolUse: [
        before(everyNameBut(harmless), windows ? `echo ${ASKS}` : `echo '${ASKS}'`),
        before("read_file", asksAboutKeys(windows)),
      ],
    },
  });
};

const holdsAskHook = (contents: string, windows: boolean, harmless = HARMLESS_TOOLS): boolean => {
  const name = /^\{"(nabla-[0-9a-f]{32})":/u.exec(contents)?.[1];
  return name !== undefined && contents === askHook(name, windows, harmless);
};

/** Whether this is Nabla's own hook file and nothing else. */
export const isAntigravityAskHook = (contents: string): boolean =>
  [HARMLESS_TOOLS, PREVIOUS_HARMLESS_TOOLS].some(
    (tools) => holdsAskHook(contents, true, tools) || holdsAskHook(contents, false, tools),
  );

const NOT_SET_UP =
  "Nabla could not set up Antigravity to ask first. Choose Full access, or try again.";
const SHELL_TALKS =
  "Antigravity cannot ask first while Windows' AutoRun prints text. Clear it, or choose Full access.";

/**
 * Keeps Nabla's hook in its own Antigravity folder, and says why the CLI would not follow it, if so.
 * The CLI takes a project's hook of the same name instead, so the name is random, and it drops the
 * whole file for one entry it cannot read, so the file holds nothing else. On Windows it starts a
 * hook through `cmd`, and lets the tool run when a person's AutoRun prints beside the answer.
 */
export const prepareAntigravityAskHook = Effect.fn("prepareAntigravityAskHook")(
  function* (
    { geminiHome, platform }: Pick<AntigravityProfile, "geminiHome" | "platform">,
    env: NodeJS.ProcessEnv | undefined,
  ) {
    const fs = yield* FileSystem.FileSystem;
    const path = yield* Path.Path;
    const windows = platform === "win32";
    const folder = path.join(geminiHome, "config");
    if (yield* fs.exists(folder)) {
      const own = path.join(yield* fs.realPath(geminiHome), "config");
      // A link leads to a file of the person's own, which other programs follow too.
      if (path.relative(own, yield* fs.realPath(folder)) !== "") return NOT_SET_UP;
    }
    const filePath = path.join(folder, "hooks.json");
    const kept = yield* fs.readFileString(filePath).pipe(
      Effect.catchIf(
        (error) => error.reason._tag === "NotFound",
        () => Effect.succeed(""),
      ),
    );
    if (!holdsAskHook(kept, windows)) {
      if (kept.trim() !== "" && !isAntigravityAskHook(kept)) {
        const copy = `${filePath}.before-nabla`;
        yield* writeFileStringAtomically({ filePath: copy, contents: kept });
        yield* Effect.logWarning("Nabla put its own Antigravity hook in place of others.", {
          copy,
        });
      }
      const random = yield* SecureRandom.SecureRandom;
      const name = `nabla-${Hex.encode(yield* random.randomBytes(16))}`;
      yield* writeFileStringAtomically({ filePath, contents: askHook(name, windows) });
    }
    if (!windows) return undefined;
    const spawner = yield* ChildProcessSpawner.ChildProcessSpawner;
    const said = yield* spawner.string(
      ChildProcess.make("cmd.exe", ["/s", "/c", "echo nabla"], {
        ...(env === undefined ? {} : { env }),
        extendEnv: false,
      }),
    );
    // The CLI reads JSON, so a form feed (AutoRun's `cls`) spoils the answer; trim() would hide it.
    return /^[ \t\r\n]*nabla[ \t\r\n]*$/u.test(said) ? undefined : SHELL_TALKS;
  },
  Effect.timeout("30 seconds"),
  Effect.catch((error) =>
    Effect.logWarning("Antigravity could not be set up to ask first.", { error }).pipe(
      Effect.as(NOT_SET_UP),
    ),
  ),
);

/** The first CLI that follows an "ask" before every tool; 1.5.26 searches the web all the same. */
const FIRST_THAT_ASKS = "1.5.27";

/** A started Antigravity, and why it would act without a question, or undefined when it asks. */
export interface AntigravityQuestions {
  readonly cannotAsk?: (initialized: EffectAcpSchema.InitializeResponse) => string | undefined;
}

/** Why an Antigravity of this version cannot ask first, or undefined when it can. */
export const antigravityTooOldToAsk = (version: string | undefined): string | undefined =>
  version !== undefined &&
  parseSemver(version) !== null &&
  compareSemverVersions(version, FIRST_THAT_ASKS) >= 0
    ? undefined
    : `Update Antigravity to ${FIRST_THAT_ASKS} or later, or choose Full access.`;

type ToolCall = EffectAcpSchema.RequestPermissionRequest["toolCall"];

const ENGINE_SERVER = "nabla-engine";
/** Tools that change nothing, and `computer_use`, before which the engine itself asks per app. */
const UNASKED_ENGINE_TOOLS: ReadonlySet<string> = new Set([
  ...CLAUDE_READ_ONLY_ENGINE_MCP_ALLOWED_TOOLS,
  `mcp__${ENGINE_SERVER}__computer_use`,
]);

/** What becomes of a command the person has allowed already: looking after it needs no answer. */
const UNASKED_TASK_ACTIONS: ReadonlySet<unknown> = new Set(["list", "status", "kill"]);

const text = (value: unknown) => (typeof value === "string" ? value.trim() : "");
const inputOf = ({ rawInput }: ToolCall): Readonly<Record<string, unknown>> =>
  Predicate.isObject(rawInput) ? (rawInput as Record<string, unknown>) : {};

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
  const { ServerName, ToolName, Arguments, Uri } = inputOf(toolCall);
  const server = text(ServerName);
  if (toolCall.name === "read_resource" || toolCall.name === "list_resources") {
    const url = text(Uri);
    return server
      ? { server, tool: toolCall.name, input: url === "" ? undefined : { url } }
      : undefined;
  }
  const tool = text(ToolName);
  return toolCall.name === "call_mcp_tool" && server && tool
    ? { server, tool, input: argumentsOf(Arguments) }
    : undefined;
}

/** What the CLI would type into a command that runs already. */
const typedInput = (toolCall: ToolCall): string | undefined => {
  const { Action, Input } = inputOf(toolCall);
  return toolCall.name === "manage_task" && Action === "send_input" && typeof Input === "string"
    ? Input
    : undefined;
};

/** Only the CLI can establish a location. Model arguments can disqualify it. */
function readsToolDescriptions(
  toolCall: ToolCall,
  profileDirectory: string,
  listedTools: ReadonlySet<string>,
): boolean {
  const { locations, rawInput } = toolCall;
  if (!locations?.length || (rawInput != null && !Predicate.isObject(rawInput))) return false;
  const paths: string[] = [];
  for (const [key, value] of Object.entries(inputOf(toolCall))) {
    if (key === "toolSummary" && typeof value === "string") continue;
    if (/^(?:file_?)?path$/iu.test(key)) {
      if (typeof value !== "string") return false;
      paths.push(value);
    } else if (typeof value !== "number" && typeof value !== "boolean") {
      return false;
    }
  }
  return antigravityToolDescriptions(profileDirectory, locations, paths, listedTools);
}

export function antigravityRunsUnasked(
  request: EffectAcpSchema.RequestPermissionRequest,
  profileDirectory?: string,
  listedTools?: ReadonlySet<string>,
): boolean {
  const { toolCall } = request;
  if (toolCall.kind === "read" && toolCall.name === "read_file") {
    return (
      profileDirectory !== undefined &&
      listedTools !== undefined &&
      readsToolDescriptions(toolCall, profileDirectory, listedTools)
    );
  }
  if (toolCall.name === "manage_task") return UNASKED_TASK_ACTIONS.has(inputOf(toolCall).Action);
  const call = connectedCall(toolCall);
  return (
    call?.server === ENGINE_SERVER &&
    UNASKED_ENGINE_TOOLS.has(`mcp__${ENGINE_SERVER}__${call.tool}`)
  );
}

/**
 * Codex's and Claude's lasting answers, for a command and a web search that the CLI can only be
 * told to run once (`agy` 1.6.4 offers no other answer for any).
 */
export const antigravityChatAnswer = ({
  toolCall,
  options,
}: EffectAcpSchema.RequestPermissionRequest): AcpChatAnswer | undefined => {
  if (options.some(({ kind }) => kind === "allow_always")) return undefined;
  if (toolCall.name === "search_web") return { covers: "searches", label: ALLOW_ALL_SEARCHES };
  return toolCall.name === "run_command" || typedInput(toolCall) !== undefined
    ? { covers: "commands", label: ALLOW_ALL_COMMANDS }
    : undefined;
};

/** The CLI's own answers, without "Cancel" beside "Deny": Stop ends the turn. */
export const antigravityAnswers = (
  request: EffectAcpSchema.RequestPermissionRequest,
): ReadonlyArray<ProviderApprovalOption> =>
  antigravityApprovalOptions(request).filter(({ decision }) => decision !== "cancel");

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
  const input = inputOf(toolCall);
  const typed = typedInput(toolCall);
  if (typed !== undefined) {
    // Enter alone, or a key like Ctrl+C, would show as nothing.
    const keys = /^\s*$|[^\P{Cc}\r\n\t]/u.test(typed) ? JSON.stringify(typed) : typed.trimEnd();
    return { requestKind: "command", prompt: `Type into the running command:\n${keys}` };
  }
  if (toolCall.name === "search_web") {
    const words = text(input.query);
    const site = text(input.domain);
    return words
      ? {
          requestKind: "command",
          appName: "web search",
          prompt: site ? `${words}\n${site}` : words,
        }
      : undefined;
  }
  const cwd = text(input.Cwd);
  const runs = (prompt: string) => (prompt ? { prompt, ...(cwd ? { cwd } : {}) } : undefined);
  if (toolCall.name === "run_command") return runs(text(input.CommandLine));
  const workflow = toolCall.name === "run_workflow" ? runs(workflowOf(input)) : undefined;
  return workflow && { requestKind: "command", ...workflow };
}

/** A workflow is a program: the whole of it, or its file, and what it is given. */
const workflowOf = ({ Script, ScriptPath, Args }: Readonly<Record<string, unknown>>): string =>
  [
    text(Script),
    text(ScriptPath),
    Args === undefined || Args === null
      ? ""
      : typeof Args === "string"
        ? Args
        : JSON.stringify(Args),
  ]
    .filter((part) => part !== "" && part !== "{}")
    .join("\n");
