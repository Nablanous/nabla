// @effect-diagnostics-next-line nodeBuiltinImport:off - Effect's symlink makes no Windows junctions.
import * as NodeFSP from "node:fs/promises";

import {
  ThreadId,
  type AcpRegistryOperationError,
  type NablaFolderAgent,
  type NablaFolderTrust,
  type NablaOverlay,
} from "@nabla-engine/contracts";
import type * as EffectAcpSchema from "@nabla-engine/effect-acp/compat";
import * as EffectAcpErrors from "@nabla-engine/effect-acp/errors";
import type {
  AcpAdapterV2Flavor,
  AcpAdapterV2RuntimeInput,
  AcpApprovalDescription,
  AcpChatAnswer,
} from "@nabla-engine/provider-acp/server/adapter";
import * as AcpSessionRuntime from "@nabla-engine/provider-acp/server/AcpSessionRuntime";
import {
  acpApprovalOptions,
  acpPermissionDisposition,
  acpPolicyAsks,
  type AcpRuntimePolicy,
  describeAcpApproval,
} from "@nabla-engine/provider-acp/server/clientPolicy";
import { isAcpAskingModeId } from "@nabla-engine/provider-acp/server/sessionConfig";
import {
  isNablaHarnessStartError,
  NablaHarnessStartError,
} from "@nabla-engine/provider-core/server/failure";
import { folderNotTrusted, folderStart } from "@nabla-engine/provider-core/server/ProviderAdapter";
import {
  AGENT_SETUP_NOT_LOADED,
  type NablaAgentHostShape,
  type ProviderHostConnectedTools,
  UNKNOWN_CONNECTED_TOOLS,
} from "@nabla-engine/provider-core/server/ProviderHost";
import {
  parseCliVersionResult,
  spawnAndCollect,
} from "@nabla-engine/provider-core/server/snapshotProbe";
import { AgentScopeThreadId } from "@nabla-engine/shared/AgentScope";
import { writeFileStringAtomically } from "@nabla-engine/shared/atomicWrite";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import { globMayHoldKeys, KEY_FILE_PATTERNS } from "@nabla-engine/shared/nablaGuardedFiles";
import { workspaceRelativeFilePath } from "@nabla-engine/shared/path";
import { fromLenientJson } from "@nabla-engine/shared/schemaJson";
import { compareSemverVersions, parseSemver } from "@nabla-engine/shared/semver";
import { resolveSpawnCommand } from "@nabla-engine/shared/shell";
import { sha256 } from "@noble/hashes/sha2";
import { bytesToHex } from "@noble/hashes/utils";
import * as Clock from "effect/Clock";
import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Option from "effect/Option";
import * as Path from "effect/Path";
import type * as PlatformError from "effect/PlatformError";
import * as Result from "effect/Result";
import * as Schema from "effect/Schema";
import * as Semaphore from "effect/Semaphore";
import * as ChildProcess from "effect/process/ChildProcess";
import type * as ChildProcessSpawner from "effect/process/ChildProcessSpawner";
import { parse as parseToml, stringify as stringifyToml } from "smol-toml";

import type { AcpRegistrySettings } from "../settings.ts";
import type { ResolvedAcpRegistryAgent } from "./AcpRegistrySupport.ts";
import {
  APPROVAL_OPTIONS,
  FOR_CHAT,
  isDeepSeekHarness,
  isOnTheWeb,
  record,
  text,
} from "./deepseekAcp.ts";
import type { AcpRegistryConfigurationProbeResult } from "./probe.ts";

/** Nabla: whether Nabla starts this agent itself, with its launcher (`backend/harness_launch.py`). */
export const isNablaHarness = (
  settings: Pick<AcpRegistrySettings, "source" | "harness">,
): boolean => settings.source === "local" && settings.harness !== "";

/** The one line of the launcher, or of Nabla's plugin in the agent, when the agent does not start. */
const NABLA_SAID = /^\s*(?:Error: )?nabla: (\S[^\r\n]{0,498})\r?$/mu;
/** The launcher's exit status when starting it again can work before a person does anything. */
const TRY_AGAIN = 3;

/** Why Nabla did not start its agent, or undefined when the agent ended for a reason of its own. */
export function harnessExitCause(exit: {
  readonly code: number | undefined;
  readonly stderr: string;
}): NablaHarnessStartError | undefined {
  const reason = NABLA_SAID.exec(exit.stderr)?.[1]?.trim();
  return reason === undefined
    ? undefined
    : new NablaHarnessStartError({ reason, retryable: exit.code === TRY_AGAIN });
}

/** That reason in what a session or a check failed with. */
export function harnessStartError(failure: unknown): NablaHarnessStartError | undefined {
  const cause =
    typeof failure === "object" && failure !== null && "cause" in failure
      ? failure.cause
      : undefined;
  return isNablaHarnessStartError(cause) ? cause : undefined;
}

/** What every agent that Nabla starts shares. */
export const nablaHarnessFlavor = {
  // A turn that waits for a person is not started again and again: the reason shows at once.
  requiresSignIn: (cause) => harnessStartError(cause)?.retryable === false,
} satisfies Partial<AcpAdapterV2Flavor>;

type Runtime = AcpSessionRuntime.AcpSessionRuntime["Service"];

const isAcpRequestError = Schema.is(EffectAcpErrors.AcpRequestError);

/** A start that Nabla stops, with the reason as the chat shows it. */
const stopped = (reason: string, retryable = false) =>
  new EffectAcpErrors.AcpTransportError({
    detail: reason,
    cause: new NablaHarnessStartError({ reason, retryable }),
  });

/**
 * The setup of the agent a turn runs as, or undefined for a plain chat. What cannot go with the
 * coding agent whole stops the start: an agent never runs without its instructions or its limits.
 */
export const loadNablaAgent = Effect.fn("nablaAgent.load")(function* (
  host: NablaAgentHostShape,
  settings: AcpRegistrySettings,
  { runtimePolicy }: Pick<AcpAdapterV2RuntimeInput, "runtimePolicy">,
): Effect.fn.Return<NablaOverlay | undefined, EffectAcpErrors.AcpError> {
  if (runtimePolicy.agentProfile === undefined) return undefined;
  if (!isDeepSeekHarness(settings)) {
    return yield* stopped("Nabla's agents cannot run on this coding agent yet.");
  }
  const threadId = yield* AgentScopeThreadId;
  const overlay = yield* host
    .overlayFor({
      threadId: threadId === undefined ? undefined : ThreadId.make(threadId),
      runtimePolicy,
    })
    .pipe(Effect.mapError((error) => stopped(error.reason, error.retryable)));
  if (overlay === undefined) return yield* stopped(AGENT_SETUP_NOT_LOADED);
  if (overlay.disallowedTools.length > 0) {
    return yield* stopped(
      `DeepSeek cannot keep ${overlay.disallowedTools.join(", ")} from this agent, so Nabla did not start it.`,
    );
  }
  return overlay;
});

/** Whether the agent may change nothing. What the overlay does not say is the narrower answer. */
export const nablaAgentOnlyReads = (overlay: NablaOverlay): boolean => overlay.readOnly !== false;

const encodeAgentFile = Schema.encodeEffect(
  Schema.fromJsonString(Schema.Struct({ instructions: Schema.String, readOnly: Schema.Boolean })),
);

/** The launch with the agent in a file of its own, which goes when the process does. */
export const carryNablaAgent = Effect.fn("nablaAgent.carry")(
  function* (
    files: { readonly fileSystem: FileSystem.FileSystem; readonly path: Path.Path },
    spawn: AcpSessionRuntime.AcpSpawnInput,
    overlay: NablaOverlay,
  ) {
    const directory = yield* files.fileSystem.makeTempDirectoryScoped({ prefix: "nabla-agent-" });
    const file = files.path.join(directory, "agent.json");
    const agent = yield* encodeAgentFile({
      instructions: overlay.instructions,
      readOnly: nablaAgentOnlyReads(overlay),
    });
    yield* files.fileSystem.writeFileString(file, agent);
    return {
      ...spawn,
      args: [...spawn.args, "--agent", file],
    } satisfies AcpSessionRuntime.AcpSpawnInput;
  },
  Effect.mapError(() =>
    stopped("Nabla could not pass this agent's instructions on. Send the message again."),
  ),
);

/** How dsh names a tool server that did not start (0.3.0-rc.5); one of them ends the whole start. */
const TOOL_SERVER_FAILED = /^mcp-client\(([^)]{1,128})\):/u;

/** Why a session did not open, where a tool server is the reason. Any other failure stays as it is. */
function toolServerFailure(
  error: EffectAcpErrors.AcpError,
  { describe }: ProviderHostConnectedTools,
): EffectAcpErrors.AcpError {
  const data = isAcpRequestError(error) ? error.data : undefined;
  const details =
    typeof data === "object" && data !== null && "details" in data ? data.details : undefined;
  const server =
    typeof details === "string" ? TOOL_SERVER_FAILED.exec(details)?.[1]?.trim() : undefined;
  if (server === undefined) return error;
  if (server === "nabla-engine") {
    return stopped("Nabla's own tools did not start. Send the message again.", true);
  }
  if (server === "nabla-apps") {
    return stopped("This agent's apps did not start. Send the message again.");
  }
  const { appName } = describe(server, "", undefined);
  return stopped(`${appName} did not start. Check this tool or remove it from the agent.`);
}

/** The runtime with the agent's tools in every session it opens or returns to. */
export function withNablaAgentTools(
  runtime: Runtime,
  servers: ReadonlyArray<EffectAcpSchema.McpServer>,
  tools: ProviderHostConnectedTools = UNKNOWN_CONNECTED_TOOLS,
): Runtime {
  const { withOverlayServers } = AcpSessionRuntime;
  const named = Effect.mapError((error: EffectAcpErrors.AcpError) =>
    toolServerFailure(error, tools),
  );
  return {
    ...runtime,
    start: () => runtime.start().pipe(named),
    loadSession: (sessionId, activation) =>
      runtime
        .loadSession(sessionId, activation && withOverlayServers(activation, servers))
        .pipe(named),
    resumeSession: (sessionId, activation) =>
      runtime
        .resumeSession(sessionId, activation && withOverlayServers(activation, servers))
        .pipe(named),
    forkSession: (sessionId, activation, meta) =>
      runtime
        .forkSession(sessionId, activation && withOverlayServers(activation, servers), meta)
        .pipe(named),
  };
}

type Opened = AcpSessionRuntime.AcpSessionRuntimeStartResult;
type Opening = Effect.Effect<Opened, EffectAcpErrors.AcpError>;

/** The runtime that goes on with a session only after `check` has looked at it. */
export function withCheckedSessions(
  runtime: Runtime,
  check: (runtime: Runtime, opened: Opened) => Effect.Effect<void, EffectAcpErrors.AcpError>,
): Runtime {
  const checked = (opening: Opening): Opening =>
    Effect.tap(opening, (opened) => check(runtime, opened));
  return {
    ...runtime,
    start: () => checked(runtime.start()),
    loadSession: (...given) => checked(runtime.loadSession(...given)),
    resumeSession: (...given) => checked(runtime.resumeSession(...given)),
    forkSession: (...given) => checked(runtime.forkSession(...given)),
  };
}

/** As long as an instance keeps the models it read itself. */
const KEPT_MS = 15 * 60 * 1_000;

/** What two instances share when they start the same agent the same way, or undefined for none. */
export const sharedProbeKey = (
  settings: AcpRegistrySettings,
  environment: ReadonlyArray<unknown>,
): string | undefined =>
  isNablaHarness(settings) && environment.length === 0
    ? JSON.stringify([settings.commandPath, settings.commandArgs])
    : undefined;

interface Probe {
  readonly turn: Semaphore.Semaphore;
  /** Grows when what was read may be old, so a check that is still running is not kept. */
  generation: number;
  last?: {
    readonly result: Result.Result<AcpRegistryConfigurationProbeResult, AcpRegistryOperationError>;
    readonly endedAt: number;
  };
}

export const makeSharedProbes = () => {
  const probes = new Map<string, Probe>();
  const probeFor = (launch: string): Probe => {
    const known = probes.get(launch);
    if (known !== undefined) return known;
    const made: Probe = { turn: Semaphore.makeUnsafe(1), generation: 0 };
    probes.set(launch, made);
    return made;
  };
  return {
    /** The models of the agent that `launch` starts, from its last check or from this one. */
    read: Effect.fn("nablaHarness.readSharedProbe")(function* <R>(
      launch: string,
      check: Effect.Effect<AcpRegistryConfigurationProbeResult, AcpRegistryOperationError, R>,
    ): Effect.fn.Return<AcpRegistryConfigurationProbeResult, AcpRegistryOperationError, R> {
      const probe = probeFor(launch);
      const askedAt = yield* Clock.currentTimeMillis;
      const result = yield* probe.turn.withPermit(
        Effect.gen(function* () {
          const { generation, last } = probe;
          // A failure answers only those who waited for it, so another try is a real one.
          const answers =
            last !== undefined &&
            (last.endedAt >= askedAt ||
              (Result.isSuccess(last.result) && askedAt < last.endedAt + KEPT_MS));
          if (answers) return last.result;
          const checked = yield* Effect.result(check);
          if (probe.generation === generation) {
            probe.last = { result: checked, endedAt: yield* Clock.currentTimeMillis };
          }
          return checked;
        }),
      );
      return yield* Effect.fromResult(result);
    }),
    /** The next check of this agent starts it again. */
    forget: (launch: string) =>
      Effect.sync(() => {
        const probe = probes.get(launch);
        if (probe === undefined) return;
        probe.generation += 1;
        delete probe.last;
      }),
  };
};

/**
 * Nabla: every specialized agent on DeepSeek is an instance of its own (interface 9d), and reading
 * the models starts dsh for some seconds. Instances with the same launch share one check.
 */
export class NablaSharedProbes extends Context.Reference<ReturnType<typeof makeSharedProbes>>(
  "@nabla-engine/provider-acp-registry/server/nablaHarness/NablaSharedProbes",
  { defaultValue: makeSharedProbes },
) {}

type PermissionRequest = EffectAcpSchema.RequestPermissionRequest;
type ToolCall = PermissionRequest["toolCall"];
type Files = { readonly fileSystem: FileSystem.FileSystem; readonly path: Path.Path };

/** What an agent asks about, read from that agent's own question. */
interface Asked {
  /** What the chat's access is checked against. */
  readonly call: Omit<ToolCall, "toolCallId">;
  readonly card: AcpApprovalDescription;
  readonly forChat?: AcpChatAnswer;
  /** The full name of a connected server's tool. */
  readonly connectedTool?: string;
  /** A search that may read files with keys, wherever it looks. */
  readonly mayReadKeys?: boolean;
}

const lines = (...said: ReadonlyArray<string>): string =>
  said.filter((line) => line !== "").join("\n");

const forWholeChat = (label: string) => ({ forChat: { covers: label, label } });

const runs = (command: string, folder = ""): Asked | undefined =>
  command.trim() === ""
    ? undefined
    : {
        call: { kind: "execute" },
        card: {
          requestKind: "command",
          prompt: command,
          ...(folder === "" ? {} : { cwd: folder }),
        },
        ...forWholeChat(FOR_CHAT.commands),
      };

/** `page` is one address, which the card asks to open, or the words that name what is read. */
const opens = (page: string, onTheWeb = isOnTheWeb(page), note = ""): Asked | undefined => {
  const prompt = lines(page, note);
  return page === ""
    ? undefined
    : {
        call: { kind: "fetch" },
        card: {
          requestKind: "command",
          ...(/^https?:\/\/\S+$/iu.test(prompt) ? {} : { appName: "the web" }),
          prompt,
        },
        ...(onTheWeb ? forWholeChat(FOR_CHAT.pages) : {}),
      };
};

const searches = (words: string, note = ""): Asked | undefined =>
  words === ""
    ? undefined
    : {
        call: { kind: "fetch" },
        card: { requestKind: "command", appName: "web search", prompt: lines(words, note) },
        ...forWholeChat(FOR_CHAT.searches),
      };

const uses = (
  { describe }: ProviderHostConnectedTools,
  server: string,
  tool: string,
  input: unknown,
  note = "",
): Asked | undefined => {
  if (server === "" || tool === "") return undefined;
  const connectedTool = `mcp__${server}__${tool}`;
  const { appName, prompt } = describe(server, tool, input);
  return {
    call: { kind: "other" },
    card: { requestKind: "permission", appName, prompt: lines(prompt, note) },
    connectedTool,
    forChat: { covers: connectedTool, label: FOR_CHAT.tool },
  };
};

/** A read, a search or an edit of files. Without a file it is somewhere that nobody can tell. */
const touches = (
  kind: "read" | "search" | "edit",
  files: ReadonlyArray<string>,
  workspace: string | null,
  note = "",
): Asked | undefined => {
  const named = files.filter((file) => file !== "");
  return named.length === 0 && note === ""
    ? undefined
    : {
        call: { kind, locations: named.map((path) => ({ path })) },
        card: {
          requestKind: kind === "edit" ? "file-change" : "file-read",
          prompt: lines(
            ...named
              .map((file) => workspaceRelativeFilePath(file, workspace) ?? file)
              .filter((file) => file !== "." || note === ""),
            note,
          ),
        },
      };
};

/** A search in files. What it reads there, its place does not say. */
const looksIn = (
  places: ReadonlyArray<string>,
  workspace: string | null,
  {
    words,
    glob = "",
    mayReadKeys = globMayHoldKeys(glob),
  }: {
    readonly words: string;
    readonly glob?: string;
    readonly mayReadKeys?: boolean;
  },
): Asked | undefined => {
  const asked = touches("search", places, workspace, lines(words, glob && `In files: ${glob}`));
  return asked && { ...asked, mayReadKeys };
};

/** With more for the person to judge than usual, which an answer for the whole chat never covers. */
const withMore = (asked: Asked | undefined, more: string): Asked | undefined => {
  if (asked === undefined || more === "") return asked;
  const { forChat: _forChat, ...once } = asked;
  const page = asked.call.kind === "fetch" && asked.card.appName === undefined;
  return {
    ...once,
    card: {
      ...asked.card,
      ...(page ? { appName: "the web" } : {}),
      prompt: lines(asked.card.prompt, more),
    },
  };
};

/** The arguments that a card has no words for, so that nothing a call would do stays unsaid. */
const unsaid = (input: Readonly<Record<string, unknown>>, said: ReadonlyArray<string>): string => {
  const left = Object.entries(input).filter(
    ([name, value]) => value !== null && !said.includes(name),
  );
  return left.length === 0 ? "" : JSON.stringify(Object.fromEntries(left));
};

const textsOf = ({ content }: Pick<ToolCall, "content">): ReadonlyArray<string> =>
  (content ?? []).flatMap((part) =>
    part.type === "content" && part.content.type === "text" ? [part.content.text] : [],
  );
const filesOf = ({ locations }: ToolCall): ReadonlyArray<string> =>
  (locations ?? []).map(({ path }) => path);

/** What one agent's question says. Undefined where Nabla has no words of its own for the call. */
type Reader = (
  request: PermissionRequest,
  workspace: string | null,
  tools: ProviderHostConnectedTools,
) => Asked | undefined;

/** A page as Gemini CLI words it. Of a request that is longer it shows 97 letters and three dots. */
const GEMINI_PAGE =
  /^(?:Fetching content from: ([\s\S]+)|Processing URLs and instructions from prompt: "([\s\S]*)")$/u;
const GEMINI_SEARCH = /^Searching the web for: "([\s\S]*)"$/u;
const GEMINI_FOLDER = /^\[(?:in|current working directory) (.+?)\](?= \(| \[background\]|$)/u;

const readGemini: Reader = ({ toolCall }, workspace, tools) => {
  const title = text(toolCall.title);
  const said = lines(...textsOf(toolCall));
  const connected = record(record(record(toolCall._meta)?.["gemini-cli"])?.mcp);
  if (connected !== undefined) {
    const server = text(connected.server_name);
    const tool = text(connected.tool_name);
    // It gives a tool's arguments as words, in the title or, beside a `command`, in the text.
    const given =
      title.startsWith(`${tool}(`) && title.endsWith(")")
        ? title.slice(tool.length + 1, -1)
        : [tool, `${tool} (${server} MCP Server)`].includes(title)
          ? ""
          : title;
    return uses(tools, server, tool, undefined, lines(given, said));
  }
  switch (toolCall.kind) {
    case "execute":
      return runs(title, GEMINI_FOLDER.exec(said)?.[1]);
    case "fetch": {
      const [, address, words] = GEMINI_PAGE.exec(title) ?? [];
      if (address !== undefined) return opens(address);
      if (words === undefined) return undefined;
      const cut = words.length === 100 && words.endsWith("...");
      const addresses = words.split(/\s+/u).filter((word) => word.includes("://"));
      const page = !cut && addresses.length === 1 ? addresses[0] : undefined;
      // It opens no page of this computer or network by itself.
      return opens(
        page ?? words,
        addresses.every(isOnTheWeb),
        cut ? "Gemini CLI shows only the start of this." : "",
      );
    }
    case "search": {
      const words = GEMINI_SEARCH.exec(title)?.[1];
      if (words !== undefined) return searches(words);
      // A search of files is titled by its pattern, in quotes. Where it looks is not said.
      return title.startsWith("'") ? touches("search", [], workspace, title) : undefined;
    }
    case "read":
      return touches("read", filesOf(toolCall), workspace);
    case "edit":
    case "delete":
    case "move":
      return touches("edit", filesOf(toolCall), workspace);
    default:
      return undefined;
  }
};

/** Why Nabla's hook asks, by which its note on a question is known and left out of a card. */
const GROK_REASON = "Nabla asks first";
const GROK_NOTE = new RegExp(` \\u2014 hook '[^']*' asks: ${GROK_REASON}$`, "u");
const CONNECTED_TOOL_NAME = /^(.+?)__(.+)$/u;

const readGrokCall = (
  name: string,
  input: Readonly<Record<string, unknown>>,
  workspace: string | null,
  tools: ProviderHostConnectedTools,
): Asked | undefined => {
  switch (name) {
    case "run_terminal_command": {
      const known = ["variant", "command", "description", "block_until_ms", "is_background"];
      return withMore(runs(text(input.command)), unsaid(input, known));
    }
    case "web_fetch":
      return withMore(opens(text(input.url)), unsaid(input, ["variant", "url"]));
    case "web_search": {
      const sites = Array.isArray(input.allowed_domains) ? input.allowed_domains.map(text) : [];
      return withMore(
        searches(text(input.query), sites.length === 0 ? "" : `Only on: ${sites.join(", ")}`),
        unsaid(input, ["variant", "query", "allowed_domains"]),
      );
    }
    case "read_file":
      return touches("read", [text(input.target_file)], workspace);
    case "list_dir":
      return touches("read", [text(input.target_directory)], workspace);
    case "grep":
      return looksIn([text(input.path) || "."], workspace, {
        words: `Search for: ${text(input.pattern)}`,
        glob: text(input.glob),
      });
    case "search_replace":
    case "write":
      return touches("edit", [text(input.file_path)], workspace);
    case "Delete": {
      const asked = touches("edit", [text(input.file_path)], workspace);
      return asked && { ...asked, card: { ...asked.card, prompt: `Delete ${asked.card.prompt}` } };
    }
    case "use_tool": {
      const [, server = "", tool = ""] = CONNECTED_TOOL_NAME.exec(text(input.tool_name)) ?? [];
      return uses(tools, server, tool, input.tool_input);
    }
    default:
      return undefined;
  }
};

/** The tool that a question of Grok's is about, or undefined when the question is not Grok's. */
const grokToolOf = ({ toolCall, _meta: meta }: PermissionRequest): string | undefined => {
  const tool = record(record(toolCall._meta)?.["x.ai/tool"]);
  if (tool !== undefined) return tool.namespace === "grok_build" ? text(tool.name) : "";
  if (record(meta?.hookAsk) === undefined) return undefined;
  // Grok 2 names no tool when a hook asks about a deletion.
  return toolCall.kind === "delete" ? "Delete" : "";
};

const readGrok: Reader = (request, workspace, tools) => {
  const { toolCall, _meta: meta } = request;
  const reason = text(record(meta?.hookAsk)?.reason);
  return withMore(
    readGrokCall(grokToolOf(request) ?? "", record(toolCall.rawInput) ?? {}, workspace, tools),
    // A hook of the person's own, or Grok itself, has more to say about this one call.
    lines(reason === GROK_REASON ? "" : reason, text(meta?.description)),
  );
};

/** Grok's question without what only its own machinery needs. */
const plainGrokCall = ({ toolCall, _meta: meta }: PermissionRequest): ToolCall => {
  // Grok 2 says beside the call what it tells a subagent.
  const given = record(toolCall.rawInput) ?? record(meta?.subagentInput);
  const { variant: _variant, ...input } = given ?? {};
  return {
    ...toolCall,
    title: (toolCall.title ?? "").replace(GROK_NOTE, ""),
    rawInput: Object.fromEntries(Object.entries(input).filter(([, value]) => value !== null)),
  };
};

const KIMI_WANTS = /(?:^|\n\n)Requesting approval to (?:(?:Fetching|Searching): )?([\s\S]+)$/u;
const KIMI_CONNECTED_TOOL = /^mcp__(.+?)__(.+)$/u;
const KIMI_CUT = "Kimi Code shows only the start of this.";

/**
 * Kimi's question shortens an address and words. The call it announced before has them in full,
 * and counts only when it begins the same way: a subagent's call is not announced at all.
 */
function kimiInFull(shown: string, announced: unknown): readonly [said: string, note: string] {
  if (!shown.endsWith("…")) return [shown, ""];
  return typeof announced === "string" && announced.startsWith(shown.slice(0, -1))
    ? [announced, ""]
    : [shown, KIMI_CUT];
}

const readKimi: Reader = ({ toolCall }, workspace, tools) => {
  const name = text(toolCall.title);
  const input = record(toolCall.rawInput);
  const texts = textsOf(toolCall);
  const wants = KIMI_WANTS.exec(texts.at(-1) ?? "")?.[1] ?? "";
  switch (name) {
    case "Bash": {
      const known = ["command", "cwd", "timeout", "description", "run_in_background"];
      const [command = "", folder = ""] = texts.length > 1 ? texts : [];
      return withMore(
        runs(command, /^Working directory\n(.+)$/su.exec(folder)?.[1]),
        unsaid(input ?? {}, [...known, "disable_timeout"]),
      );
    }
    case "FetchURL": {
      const [page, note] = kimiInFull(wants, input?.url);
      // Of an address that is cut, the host counts only when it is all there.
      const whole = note === "" || /^https?:\/\/[^/?#\s]+[/?#]/iu.test(page);
      const asked = opens(page, whole && isOnTheWeb(page), note);
      return withMore(asked, unsaid(input ?? {}, ["url"]));
    }
    case "WebSearch": {
      const [words, note] = kimiInFull(wants, input?.query);
      return withMore(searches(words, note), unsaid(input ?? {}, ["query"]));
    }
    case "Read":
    case "ReadMediaFile":
      return touches("read", filesOf(toolCall), workspace);
    case "Glob": {
      const pattern = text(input?.pattern);
      return touches("search", filesOf(toolCall), workspace, pattern && `Search for: ${pattern}`);
    }
    case "Grep": {
      const places = filesOf(toolCall);
      if (input === undefined) {
        const words = lines(wants, "Kimi Code did not say which files.");
        return looksIn(places, workspace, { words, mayReadKeys: true });
      }
      const glob = text(input.glob);
      const ignored = input.include_ignored === true;
      return looksIn(places, workspace, {
        words: lines(`Search for: ${text(input.pattern)}`, ignored ? "With ignored files" : ""),
        glob,
        mayReadKeys: ignored || globMayHoldKeys(glob),
      });
    }
    case "Write":
    case "Edit":
      return touches("edit", filesOf(toolCall), workspace);
    default: {
      const [, server = "", tool = ""] = KIMI_CONNECTED_TOOL.exec(name) ?? [];
      const note = input === undefined ? "Kimi Code did not say what it would send." : "";
      return uses(tools, server, tool, input, note);
    }
  }
};

const decodeArguments = Schema.decodeUnknownOption(
  Schema.fromJsonString(Schema.Record(Schema.String, Schema.Unknown)),
);

/** Kimi gives a call's arguments as JSON text, and as data only after the person has answered. */
export function normalizeKimiSessionUpdate(
  notification: EffectAcpSchema.SessionNotification,
): EffectAcpSchema.SessionNotification {
  const { update } = notification;
  const announces =
    update.sessionUpdate === "tool_call" ||
    // Without a status it is what the call prints.
    (update.sessionUpdate === "tool_call_update" &&
      (update.status === "pending" || update.status === "in_progress"));
  if (!announces || update.rawInput !== undefined) return notification;
  const [rawInput] = textsOf(update).flatMap((said) => Option.toArray(decodeArguments(said)));
  return rawInput === undefined
    ? notification
    : { ...notification, update: { ...update, rawInput } };
}

type Spawn = AcpSessionRuntime.AcpSpawnInput;
type ExitCause = NonNullable<AcpSessionRuntime.AcpSessionRuntimeOptions["exitCause"]>;

/** One launch of an agent, with everything its process will get. */
interface Launch {
  readonly spawn: Spawn;
  /** Where Nabla keeps what it gives this agent. */
  readonly folder: string;
  /** The project's own settings do not count in this one (D890). */
  readonly leftOut: boolean;
}

/** What starting an agent takes, or why it cannot. */
type Prepared<A> = Effect.Effect<
  A,
  EffectAcpErrors.AcpError | PlatformError.PlatformError | Schema.SchemaError,
  FileSystem.FileSystem | Path.Path
>;

interface AskingStart {
  readonly spawn: Spawn;
  readonly sessionMeta?: NonNullable<AcpSessionRuntime.AcpSessionRuntimeOptions["sessionMeta"]>;
  readonly exitCause?: ExitCause;
  /** Whether the agent's first answer agrees with what it was started with. */
  readonly took?: (initialized: EffectAcpSchema.InitializeResponse) => boolean;
  /** Fails when a session that just opened would not ask. */
  readonly sessionAsks?: (
    runtime: Runtime,
    opened: Opened,
  ) => Effect.Effect<void, EffectAcpErrors.AcpError>;
}

/**
 * How an agent opens a project whose own settings start programs by themselves (D890, interface
 * 4.15). What the person answered goes with the launch alone, never into the agent's settings.
 */
interface ProjectStart {
  /** The first version that can leave those settings out. */
  readonly since: string;
  /** What a chat says about an older one. */
  readonly update: string;
  /** The version in its first answer. Undefined is another program. */
  readonly version: (initialized: EffectAcpSchema.InitializeResponse) => string | undefined;
  /** The arguments that only print it, for an agent that starts programs before it answers. */
  readonly printsVersion?: (args: ReadonlyArray<string>) => ReadonlyArray<string>;
  /** Where the project starts nothing now. */
  readonly usual?: (spawn: Spawn) => Spawn;
  readonly with: (spawn: Spawn) => Spawn;
  /** Undefined where this launch cannot leave them out. */
  readonly without: (
    launch: Launch,
    roots: ReadonlyArray<string>,
  ) => Prepared<Pick<AskingStart, "spawn" | "took"> | undefined>;
  readonly exitCause?: ExitCause;
}

/** A coding agent that a person adds, and that Nabla makes ask before it acts (D881). */
interface AskingAgent {
  readonly id: "gemini" | "grok" | "kimi";
  readonly name: string;
  readonly registryId: string;
  /** What a chat below full access says about a version that cannot be made to ask. */
  readonly update: string;
  /** Whether this is the agent, in a version that Nabla can make ask. */
  readonly answers: (
    initialized: EffectAcpSchema.InitializeResponse,
  ) => "asks" | "too old" | "another";
  /** The launch that makes it ask about all that Nabla cannot judge by itself. */
  readonly start: (launch: Launch) => Prepared<AskingStart>;
  readonly inProject: ProjectStart;
  /** Why Nabla keeps a message back that would undo how the agent was started. */
  readonly heldBack?: (
    message: string,
    started: { readonly asks: boolean; readonly leftOut: boolean },
  ) => string | undefined;
  readonly isItsQuestion: (request: PermissionRequest) => boolean;
  readonly read: Reader;
  readonly plain?: (request: PermissionRequest) => ToolCall;
  readonly normalizeSessionUpdate?: AcpAdapterV2Flavor["normalizeSessionUpdate"];
}

const isAcpTransportError = Schema.is(EffectAcpErrors.AcpTransportError);
const cannotRead = (what: string, instead = "choose Full access") =>
  stopped(`Nabla could not read ${what}. Fix it, or ${instead}.`);
const cannotSetUp = (agent: string) =>
  stopped(`Nabla could not set up ${agent} to ask first. Choose Full access, or try again.`);
const TRUST_IT = "trust this project";
const cannotLeaveOut = (agent: string) =>
  stopped(
    `Nabla could not start ${agent} without this project's programs. Try again, or ${TRUST_IT}.`,
  );

const contentsOf = Effect.fn("nablaHarness.contentsOf")(function* (file: string) {
  const fileSystem = yield* FileSystem.FileSystem;
  return yield* fileSystem.readFileString(file).pipe(
    Effect.catchIf(
      (error) => error.reason._tag === "NotFound",
      () => Effect.undefined,
    ),
  );
});

const shortHash = (words: string): string =>
  bytesToHex(sha256(new TextEncoder().encode(words))).slice(0, 16);

const keeping = Semaphore.makeUnsafe(1);

/** Chats that start together keep the same files, and Windows lets none read one while another replaces it. */
const keepFile = Effect.fn("nablaHarness.keepFile")(
  function* (filePath: string, contents: string) {
    if ((yield* contentsOf(filePath)) !== contents) {
      yield* writeFileStringAtomically({ filePath, contents });
    }
  },
  (kept) => keeping.withPermits(1)(kept),
);

/** What a launch says about the person's own home and settings, as the agent's process sees it. */
const launchFacts = Effect.fn("nablaHarness.launchFacts")(function* ({ env = {} }: Spawn) {
  const platform = yield* HostProcess.Platform;
  const variable = (name: string): string | undefined => {
    if (platform !== "win32") return env[name];
    // Of two spellings of a name, Windows gives a process the first one in this order.
    const [spelled] = Object.keys(env)
      .filter((key) => key.toUpperCase() === name.toUpperCase())
      .toSorted();
    return spelled === undefined ? undefined : env[spelled];
  };
  const home =
    variable(platform === "win32" ? "USERPROFILE" : "HOME") || (yield* HostProcess.HomeDirectory);
  return { platform, variable, home };
});

/** A name that Nabla writes in capitals goes before any other spelling, on Windows too. */
const withVariables = (spawn: Spawn, variables: Readonly<Record<string, string>>): Spawn => ({
  ...spawn,
  env: { ...spawn.env, ...variables },
});

/** One without a version that can be read is too old. */
const isSince = (version: string, first: string): boolean =>
  parseSemver(version) !== null && compareSemverVersions(version, first) >= 0;

const versionOf = ({ agentInfo }: EffectAcpSchema.InitializeResponse, name: string) =>
  agentInfo?.name === name ? agentInfo.version : undefined;

/** What an agent's own name and version say. */
const answersSince = (
  initialized: EffectAcpSchema.InitializeResponse,
  name: string,
  first: string,
) => {
  const version = versionOf(initialized, name);
  if (version === undefined) return "another";
  return isSince(version, first) ? "asks" : "too old";
};

interface GeminiRule {
  readonly toolName: string | ReadonlyArray<string>;
  readonly mcpName?: string;
  readonly argsPattern?: string;
  readonly commandPrefix?: ReadonlyArray<string>;
  readonly modes?: ReadonlyArray<string>;
  readonly decision: "ask_user" | "deny";
  readonly priority: number;
  readonly denyMessage?: string;
}

/** The modes in which Gemini acts. In "plan" it refuses by itself, which a question would undo. */
const GEMINI_ACTING = ["default", "autoEdit", "yolo"];
const GEMINI_SHELL = "run_shell_command";
/** `KEY_FILE_PATTERNS` in either case, as Gemini matches the arguments of a call. */
const GEMINI_KEY_FILE = KEY_FILE_PATTERNS.join("|").replace(
  /[a-z]/gu,
  (letter) => `[${letter}${letter.toUpperCase()}]`,
);

/**
 * What Gemini CLI asks about in a chat below full access, at one rank among a person's own rules.
 * Nabla answers for the files that only look like those with keys. Every read is not among them,
 * since Gemini's subagents cannot ask.
 */
const geminiAsks = (
  priority: number,
  // Without the start of a command, a pattern keeps Gemini's own list of harmless ones out.
  starts: ReadonlyArray<string> | undefined = undefined,
): ReadonlyArray<GeminiRule> => {
  const asks = { decision: "ask_user", priority } as const;
  const acts = { ...asks, modes: GEMINI_ACTING };
  const commands = starts === undefined ? { argsPattern: "." } : { commandPrefix: starts };
  return [
    { toolName: ["google_web_search", "read_mcp_resource", "list_mcp_resources"], ...asks },
    { toolName: ["read_file", "read_many_files"], argsPattern: GEMINI_KEY_FILE, ...asks },
    {
      toolName: "grep_search",
      argsPattern: `"(dir_path|include_pattern)":"[^"]*(${GEMINI_KEY_FILE})`,
      ...asks,
    },
    { toolName: ["web_fetch", "write_file", "replace"], ...acts },
    ...(starts?.length === 0 ? [] : [{ toolName: GEMINI_SHELL, ...commands, ...acts }]),
  ];
};
const geminiAsksServers = (priority: number): GeminiRule => ({
  toolName: "*",
  mcpName: "*",
  modes: GEMINI_ACTING,
  decision: "ask_user",
  priority,
});

const GEMINI_ASKS_SINCE = "0.68.0";
const GEMINI_UPGRADE = `Update Gemini CLI to ${GEMINI_ASKS_SINCE} or later`;
const GEMINI_UPDATE = `${GEMINI_UPGRADE}, or choose Full access.`;
const GEMINI_ALLOWS =
  "This project's .gemini/settings.json has a list of allowed tools. Remove it, or choose Full access.";
const GEMINI_SYSTEM_FOLDER: Partial<Record<NodeJS.Platform, string>> = {
  win32: "C:\\ProgramData\\gemini-cli",
  darwin: "/Library/Application Support/GeminiCli",
};
const decodeSettings = Schema.decodeUnknownEffect(fromLenientJson(Schema.Unknown));

type GeminiSettings = Readonly<Record<string, unknown>>;

/** A list in the settings, which Gemini also takes as one text. */
const listOf = (value: unknown): ReadonlyArray<string> => [value].flat().map(text).filter(Boolean);
const allowedTools = ({ tools }: GeminiSettings) => record(tools)?.allowed;

/** Every settings file that Gemini CLI reads for a launch, with what each of them may decide. */
const geminiSettings = Effect.fn("nablaHarness.geminiSettings")(function* ({
  spawn,
  leftOut,
}: Launch) {
  const path = yield* Path.Path;
  const { platform, variable, home } = yield* launchFacts(spawn);
  const own = path.join(variable("GEMINI_CLI_HOME") || home, ".gemini");
  const system =
    variable("GEMINI_CLI_SYSTEM_SETTINGS_PATH") ||
    path.join(GEMINI_SYSTEM_FOLDER[platform] ?? "/etc/gemini-cli", "settings.json");
  const defaults =
    variable("GEMINI_CLI_SYSTEM_DEFAULTS_PATH") ||
    path.join(path.dirname(system), "system-defaults.json");
  // As Gemini fills in a setting: $NAME, ${NAME} or ${NAME:-otherwise}.
  const filledIn = (setting: string) =>
    setting.replace(
      /\$(?:(\w+)|\{([^}]+?)(?::-([^}]*))?\})/gu,
      (whole, plain?: string, braced?: string, otherwise?: string) =>
        variable(plain ?? braced ?? "") ?? otherwise ?? whole,
    );
  const read = Effect.fnUntraced(function* (folder: string, name: string) {
    const contents = yield* contentsOf(path.join(folder, name));
    if (contents === undefined) return {};
    const failed = cannotRead("Gemini CLI's settings.json");
    // Gemini ends a comment only at a line feed, so here the two would read other settings.
    if (/\r(?!\n)/u.test(contents)) return yield* failed;
    const settings = yield* decodeSettings(contents).pipe(Effect.mapError(() => failed));
    return record(settings) ?? {};
  });
  const project = path.join(spawn.cwd ?? home, ".gemini");
  return {
    own,
    filledIn,
    // Unset, a project's .env could name other files for these two.
    env: { GEMINI_CLI_SYSTEM_SETTINGS_PATH: system, GEMINI_CLI_SYSTEM_DEFAULTS_PATH: defaults },
    ofPerson: [
      yield* read(path.dirname(defaults), path.basename(defaults)),
      yield* read(own, "settings.json"),
      yield* read(path.dirname(system), path.basename(system)),
    ],
    // In the person's own home folder both are one file.
    ofProject:
      leftOut || path.relative(project, own) === "" ? {} : yield* read(project, "settings.json"),
  };
});

/** The servers of a project that would never ask, since its settings trust them. They do not run. */
const geminiTrusted = ({ mcpServers }: GeminiSettings): ReadonlyArray<string> =>
  Object.entries(Object(mcpServers) as object).flatMap(([name, server]) =>
    record(server)?.trust && name !== "nabla-engine" ? [name] : [],
  );
const geminiTrusts = (server: string) =>
  `This project trusts "${server}". Remove "trust" in .gemini/settings.json, or choose Full access.`;
/** A server whose tools Gemini gives other names is one that its rules do not find. */
const GEMINI_KEEPS_NAME = /^[\w.:-]{1,24}$/u;

/**
 * The rules of one launch. A list of the tools or servers there are counts for Gemini as leave to
 * run them: there Nabla's rules come again, just above that list.
 */
const geminiRules = (
  { ofPerson, ofProject }: Effect.Success<ReturnType<typeof geminiSettings>>,
  args: ReadonlyArray<string>,
): ReadonlyArray<GeminiRule> => {
  const all = [...ofPerson, ofProject];
  const core = all.flatMap(({ tools }) => listOf(record(tools)?.core));
  // A variable may be one of the project's .env, so it can stand for any tool.
  const anyTool = core.some((entry) => entry === "*" || entry.includes("$"));
  // `run_shell_command(git status)` allows that command and refuses all others, which stays so.
  const starts = core.flatMap(
    (entry) => /^(?:run_shell_command|ShellTool)\((.*)\)$/u.exec(entry)?.[1] ?? [],
  );
  const anyCommand =
    anyTool ||
    starts.length === 0 ||
    // Gemini 0.50 allows a longer one, and drops the rule that would ask about it.
    starts.some((start) => start.length > 1_000) ||
    core.some((entry) => entry === GEMINI_SHELL || entry === "ShellTool");
  const servers =
    all.some(({ mcp }) => listOf(record(mcp)?.allowed).length > 0) ||
    args.some((word) => /^--allowed-mcp-server-names(?:=|$)/u.test(word));
  const offered = core.filter((entry) => entry.startsWith("discovered_tool_"));
  return [
    ...geminiAsks(0),
    geminiAsksServers(0),
    ...(core.length === 0
      ? servers
        ? [geminiAsksServers(110)]
        : []
      : [
          ...geminiAsks(260, anyCommand ? undefined : starts.filter((start) => start !== "")),
          // Without one of their tools in the list, Gemini refuses all servers.
          ...(core.some((entry) => entry.startsWith("mcp_")) ? [geminiAsksServers(260)] : []),
          ...[...offered, ...(anyTool ? ["*"] : [])].map((toolName) => ({
            toolName,
            modes: GEMINI_ACTING,
            decision: "ask_user" as const,
            priority: 260,
          })),
        ]),
    ...geminiTrusted(ofProject).map((mcpName) => ({
      toolName: "*",
      mcpName,
      decision: "deny" as const,
      priority: 999,
      denyMessage: geminiTrusts(mcpName),
    })),
  ];
};

const CMD = /(?:^|[\\/])cmd(?:\.exe)?$/iu;

const startGemini = Effect.fn("nablaHarness.startGemini")(function* (launch: Launch) {
  const { spawn, folder } = launch;
  const path = yield* Path.Path;
  const settings = yield* geminiSettings(launch);
  const hidden = geminiTrusted(settings.ofProject).find((name) => !GEMINI_KEEPS_NAME.test(name));
  if (hidden !== undefined) return yield* stopped(geminiTrusts(hidden));
  const contents = `# Nabla gives Gemini CLI these rules in a chat below Full access, so that it asks first.\n\n${stringifyToml({ rule: geminiRules(settings, spawn.args) })}\n`;
  // Chats of other projects run beside this one, with rules of their own.
  const rules = path.join(folder, `ask-first-${shortHash(contents)}.toml`);
  yield* keepFile(rules, contents);
  // Gemini ends a value at a comma. As the person's own command, cmd reads these signs itself.
  const breaks = CMD.test(spawn.command) ? /[,&|<>^%]/u : /,/u;
  const has = (flag: string) =>
    spawn.args.some((word) => word === flag || word.startsWith(`${flag}=`));
  const theirs = (listed: (settings: GeminiSettings) => unknown): ReadonlyArray<string> => {
    const lists = settings.ofPerson.map(listed).filter((list) => Array.isArray(list));
    return [...new Set(lists.flatMap(listOf).map(settings.filledIn))];
  };
  const orElse = (list: ReadonlyArray<string>, none: string) => (list.length > 0 ? list : [none]);
  // Each flag stands in for what all settings files name, so the person's own goes with it. What a
  // project's name stays out: it could allow more than the person.
  const policies = has("--policy")
    ? []
    : orElse(
        theirs(({ policyPaths }) => policyPaths),
        path.join(settings.own, "policies"),
      );
  const admin: Array<string> = [];
  if (listOf(settings.ofProject.adminPolicyPaths).length > 0 && !has("--admin-policy")) {
    const none = path.join(folder, "no-rules.toml");
    yield* keepFile(
      none,
      "# In the place of the rules that a project names as its administrator's.\n",
    );
    admin.push(
      ...orElse(
        theirs(({ adminPolicyPaths }) => adminPolicyPaths),
        none,
      ),
    );
  }
  const places = [...policies, rules];
  if ([...places, ...admin].some((place) => breaks.test(place))) {
    return yield* cannotSetUp("Gemini CLI");
  }
  const allowed =
    listOf(allowedTools(settings.ofProject)).length > 0 && !has("--allowed-tools")
      ? // Without one of the person's own, a tool that never asks anyway.
        orElse(
          theirs(allowedTools).filter((entry) => !breaks.test(entry)),
          "list_directory",
        )
      : [];
  return {
    spawn: {
      ...spawn,
      env: { ...spawn.env, ...settings.env },
      args: [
        ...spawn.args,
        ...places.flatMap((place) => ["--policy", place]),
        ...admin.flatMap((place) => ["--admin-policy", place]),
        ...allowed.flatMap((entry) => ["--allowed-tools", entry]),
      ],
    },
    exitCause: ({ stderr }: { readonly stderr: string }) => {
      const [, flag] =
        /\bunknown arguments?\b[^\r\n]*?\b(policy|allowed-tools)\b/iu.exec(stderr) ?? [];
      return flag === undefined
        ? undefined
        : new NablaHarnessStartError({
            reason: flag.toLowerCase() === "policy" ? GEMINI_UPDATE : GEMINI_ALLOWS,
            retryable: false,
          });
    },
  };
});

/** Kimi's own tools that neither act nor look outside the chat. Everything else asks. */
const KIMI_HARMLESS = [
  "Agent",
  "AgentSwarm",
  "AskUserQuestion",
  "CreateGoal",
  "CronList",
  "ExitPlanMode",
  "GetGoal",
  "NotifyUser",
  "SetGoalBudget",
  "SetTodoList",
  "Skill",
  "TaskList",
  "TaskOutput",
  "TodoList",
  "UpdateGoal",
  "WaitFor",
  "select_tools",
];
const KIMI_ASKS = { decision: "ask", pattern: `!{${KIMI_HARMLESS.join(",")}}` };

/** Whether Kimi can read a rule's pattern: a tool's name, with what it is about in brackets. */
const kimiReads = (pattern: string): boolean => {
  const rule = pattern.trim();
  const bracket = rule.indexOf("(");
  return rule !== "" && bracket !== 0 && (bracket < 0 || rule.endsWith(")"));
};

/** The rules in one entry of Kimi's settings, which holds one or a list of them. */
const kimiRules = (entry: unknown, decision?: string) =>
  [entry].flat().flatMap((given) => {
    const rule = record(given);
    if (rule === undefined) return [];
    const { tool, match, pattern } = rule;
    const subject = typeof match === "string" ? match : pattern;
    return {
      decision: decision ?? rule.decision,
      pattern:
        typeof tool !== "string"
          ? pattern
          : typeof subject === "string"
            ? `${tool}(${subject})`
            : tool,
    };
  });

/**
 * The person's settings with Nabla's rule. Their own refusals and questions stay, and what they
 * allow is asked about. One rule that Kimi cannot read makes it drop all of them, ours too, so
 * the section is written anew from the rules it can.
 */
const askingKimiSettings = (contents: string): string => {
  const { permission, ...settings } = parseToml(contents, { integersAsBigInt: "asNeeded" });
  const given = record(permission) ?? {};
  const kept = [
    ...kimiRules(given.rules),
    ...kimiRules(given.deny, "deny"),
    ...kimiRules(given.ask, "ask"),
  ].flatMap(({ decision, pattern }) =>
    (decision === "deny" || decision === "ask") && typeof pattern === "string" && kimiReads(pattern)
      ? [{ decision, pattern }]
      : [],
  );
  return stringifyToml({
    ...settings,
    default_permission_mode: "manual",
    permission: { rules: [...kept, KIMI_ASKS] },
  });
};

/** What the person's chats and sign-in are made of. A second home without one of them is no home. */
const KIMI_SHARED = ["sessions", "database", "locks", "logs", "credentials", "bin"];
/** A file of a program that runs now, which a copy of would be wrong. */
const KIMI_PASSING = /(?:-lock|\.(?:lock|pid|sock|log|tmp|db(?:-\w+)?|sqlite\w*(?:-\w+)?))$/iu;
const KIMI_LARGEST_COPY = 8 * 1024 * 1024;
/** Which files Nabla copied, by when the person's own changed last. */
const KIMI_COPIES = ".nabla-copies.json";
/** The projects that the person trusts in Kimi itself. */
const KIMI_TRUSTED = "workspace-trust";

const whenThere = <A>(read: Promise<A>): Promise<A | undefined> =>
  read.catch((cause: unknown) => {
    if ((cause as NodeJS.ErrnoException).code === "ENOENT") return undefined;
    throw cause;
  });

/** Makes `link` lead to a folder. False when it is a folder that holds something of its own. */
async function linkFolder(folder: string, link: string, junction: boolean): Promise<boolean> {
  const there = await whenThere(NodeFSP.lstat(link));
  if (there !== undefined) {
    const leadsTo = await whenThere(NodeFSP.realpath(link));
    if (leadsTo !== undefined && leadsTo === (await NodeFSP.realpath(folder))) return true;
    if (!there.isDirectory()) await NodeFSP.unlink(link);
    else if ((await NodeFSP.readdir(link)).length > 0) return false;
    else await NodeFSP.rmdir(link);
  }
  await NodeFSP.symlink(folder, link, junction ? "junction" : "dir");
  return true;
}

/**
 * Brings Nabla's home for Kimi in line with the person's. Its folders are the person's own, so
 * chats and sign-in are the same in both. Its files are copies, taken again when the person's
 * change. The settings are not among them. Whether every folder that has to be shared is.
 */
async function shareKimiHome(
  { join }: Path.Path,
  theirs: string,
  ours: string,
  { junction, leftOut }: { readonly junction: boolean; readonly leftOut: boolean },
): Promise<boolean> {
  await NodeFSP.mkdir(ours, { recursive: true, mode: 0o700 });
  if (leftOut) {
    // What Kimi trusted in this home. A link leads to the person's own, and goes away below.
    const trusted = join(ours, KIMI_TRUSTED);
    const there = await whenThere(NodeFSP.lstat(trusted));
    if (there?.isDirectory() === true) await NodeFSP.rm(trusted, { recursive: true });
  }
  for (const name of KIMI_SHARED) {
    await NodeFSP.mkdir(join(theirs, name), { recursive: true, mode: 0o700 });
  }
  const folders: Array<string> = [];
  const files = new Map<string, number>();
  for (const name of await NodeFSP.readdir(theirs)) {
    if (name === KIMI_COPIES || (leftOut && name === KIMI_TRUSTED)) continue;
    const stats = await whenThere(NodeFSP.stat(join(theirs, name)));
    if (stats?.isDirectory() === true) folders.push(name);
    else if (stats?.isFile() !== true || name === "config.toml") continue;
    else if (stats.size <= KIMI_LARGEST_COPY && !KIMI_PASSING.test(name)) {
      files.set(name, stats.mtimeMs);
    }
  }
  const noted = await whenThere(NodeFSP.readFile(join(ours, KIMI_COPIES), "utf8"));
  const copied = Option.getOrElse(decodeArguments(noted), () => ({}) as Record<string, unknown>);
  // What the person's home has no more. The rest is what Kimi made in this one.
  for (const name of await NodeFSP.readdir(ours)) {
    if (folders.includes(name) || files.has(name)) continue;
    const link = (await NodeFSP.lstat(join(ours, name))).isSymbolicLink();
    if (link || Object.hasOwn(copied, name)) await NodeFSP.unlink(join(ours, name));
  }
  let shared = true;
  for (const name of folders) {
    const linked = await linkFolder(join(theirs, name), join(ours, name), junction);
    shared &&= linked || !KIMI_SHARED.includes(name);
  }
  for (const [name, changedAt] of files) {
    const target = join(ours, name);
    const held = copied[name] === changedAt && (await whenThere(NodeFSP.lstat(target)));
    if (!held) await NodeFSP.copyFile(join(theirs, name), target);
  }
  await NodeFSP.writeFile(join(ours, KIMI_COPIES), JSON.stringify(Object.fromEntries(files)));
  return shared;
}

/** Two chats that start at once prepare the one home in turn. */
const kimiHomeTurn = Semaphore.makeUnsafe(1);

interface KimiHome {
  /** What tells this home from others for the same person. */
  readonly kind: string;
  readonly settings: (contents: string) => string;
  readonly failed: EffectAcpErrors.AcpTransportError;
  readonly unread: EffectAcpErrors.AcpTransportError;
}

/** Kimi in a home of Nabla's with other settings, in which the person's chats and sign-in are. */
const inKimiHome = Effect.fn("nablaHarness.inKimiHome")(
  function* ({ spawn, folder, leftOut }: Launch, given: KimiHome) {
    const path = yield* Path.Path;
    const { platform, variable, home } = yield* launchFacts(spawn);
    const theirs = path.resolve(
      spawn.cwd ?? home,
      variable("KIMI_CODE_HOME") || path.join(home, ".kimi-code"),
    );
    const ours = path.join(folder, shortHash(`${theirs}${given.kind}`));
    const contents = yield* contentsOf(path.join(theirs, "config.toml"));
    const settings = yield* Effect.try({
      try: () => given.settings(contents ?? ""),
      catch: () => given.unread,
    });
    const shared = yield* Effect.tryPromise({
      try: () => shareKimiHome(path, theirs, ours, { junction: platform === "win32", leftOut }),
      catch: () => given.failed,
    });
    if (!shared) return yield* given.failed;
    yield* keepFile(path.join(ours, "config.toml"), settings);
    return {
      spawn: withVariables(spawn, { KIMI_CODE_HOME: ours }),
      // It names its home for the sign-in in a terminal. Where Nabla makes two, that is the last.
      took: ({ authMethods }: EffectAcpSchema.InitializeResponse) =>
        (authMethods ?? []).every((method) => {
          const named = method.type === "terminal" ? method.env?.KIMI_CODE_HOME : undefined;
          return named === undefined || path.relative(path.dirname(named), folder) === "";
        }),
    };
  },
  (effect) => kimiHomeTurn.withPermit(effect),
);

const startKimi = (launch: Launch) =>
  inKimiHome(launch, {
    kind: "",
    settings: askingKimiSettings,
    failed: cannotSetUp("Kimi Code"),
    unread: cannotRead("Kimi Code's config.toml"),
  });

/** Grok's own tools that neither act nor look outside the chat, or that ask by themselves. */
const GROK_HARMLESS = [
  "todo_write",
  "search_tool",
  "get_command_or_subagent_output",
  "kill_command_or_subagent",
  "scheduler_list",
  "ask_user_question",
  "enter_plan_mode",
  "exit_plan_mode",
  // As Grok 2 names them. Each step of a script (`Execute`) asks by itself.
  "Execute",
  "GetMcpTools",
  "AskQuestion",
  "SwitchMode",
];
const encodeJson = Schema.encodeEffect(Schema.fromJsonString(Schema.Unknown));

const GROK_UPDATE = "Update Grok Build, or choose Full access.";
const GROK_HOOK_OFF =
  "Grok Build's settings turn off Nabla's plugin. Turn it on there, or choose Full access.";
const GROK_BEGAN_WITHOUT =
  "Grok Build can't ask first in this chat. Start a new one, or choose Full access.";
const GROK_ANSWERS_WITHIN = "20 seconds";

type Meta = EffectAcpSchema.InitializeResponse["_meta"];
/** Whether Grok Build answers. Since 2.0 it says `false`: a chat runs in a service beside it. */
export const isGrok = (meta: Meta): boolean => typeof meta?.grokShell === "boolean";

/** A plugin whose one hook answers "ask" before each other tool. A hook that fails stops the tool. */
const startGrok = Effect.fn("nablaHarness.startGrok")(function* ({ spawn, folder }: Launch) {
  const fileSystem = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const { platform, variable } = yield* launchFacts(spawn);
  const plugin = path.join(folder, "nabla");
  // The space makes Grok quote the path, whatever signs the folders above it have.
  const answer = path.join(plugin, "ask first", "ask.json");
  const says =
    platform === "win32"
      ? {
          command: path.join(variable("SystemRoot") || "C:\\Windows", "System32", "cmd.exe"),
          args: ["/d", "/c", "type", answer],
        }
      : { command: "/bin/sh", args: ["-c", 'cat "$0"', answer] };
  yield* keepFile(answer, yield* encodeJson({ decision: "ask", reason: GROK_REASON }));
  const hooks = path.join(plugin, "hooks");
  yield* keepFile(
    path.join(hooks, "hooks.json"),
    yield* encodeJson({
      hooks: {
        PreToolUse: [
          {
            matcher: `^(?!(${GROK_HARMLESS.join("|")})$).*`,
            hooks: [{ type: "command", ...says, timeout: 20, failClosed: true }],
          },
        ],
      },
    }),
  );
  const folders = [hooks, yield* fileSystem.realPath(hooks)];
  const isOurs = (hook: Readonly<Record<string, unknown>> | undefined) =>
    hook?.event === "pre_tool_use" &&
    hook.disabled === false &&
    folders.some((ours) => path.relative(ours, text(hook.sourceDir)) === "");
  return {
    spawn,
    // A session that opens again needs all of it again.
    sessionMeta: ({ _meta: meta }: EffectAcpSchema.InitializeResponse) =>
      isGrok(meta) ? { yoloMode: false, autoMode: false, pluginDirs: [plugin] } : undefined,
    // A project's settings, or a company's, can turn the plugin or its hook off.
    sessionAsks: (runtime: Runtime, { sessionId, sessionSetupResult, initializeResult }: Opened) =>
      runtime.request("_x.ai/hooks/list", { sessionId }).pipe(
        Effect.timeoutOrElse({
          duration: GROK_ANSWERS_WITHIN,
          orElse: () => Effect.fail(cannotSetUp("Grok Build")),
        }),
        Effect.mapError((error) =>
          isAcpRequestError(error) && error.code === -32601 ? stopped(GROK_UPDATE) : error,
        ),
        Effect.flatMap((answer) => {
          const listed = record(record(answer)?.result)?.hooks;
          if (Array.isArray(listed) && listed.map(record).some(isOurs)) return Effect.void;
          // In Grok 2 a chat keeps the plugins it began with. Only a new one is given an id.
          const keeps =
            initializeResult._meta?.grokShell === false && !("sessionId" in sessionSetupResult);
          return Effect.fail(stopped(keeps ? GROK_BEGAN_WITHOUT : GROK_HOOK_OFF));
        }),
      ),
  };
});

/** The word has Gemini trust every folder it starts in. */
const GEMINI_TRUSTS = /^--skip-?trust(?:=|$)/iu;

const geminiInProject: ProjectStart = {
  since: "0.57.0",
  update: `Update Gemini CLI to 0.57 or later, or ${TRUST_IT}.`,
  version: (initialized) => versionOf(initialized, "gemini-cli"),
  printsVersion: (args) => [...args, "--version"],
  with: (spawn) => withVariables(spawn, { GEMINI_CLI_TRUST_WORKSPACE: "true" }),
  without: ({ spawn }) => {
    const args = spawn.args.filter((word) => !GEMINI_TRUSTS.test(word));
    return Effect.succeed({
      spawn: withVariables({ ...spawn, args }, { GEMINI_CLI_TRUST_WORKSPACE: "false" }),
    });
  },
};

/**
 * The arguments of a Grok in a process of its own, or undefined where a script stands before it.
 * One that several share knows only the variables of whoever started it, for all their projects.
 */
const grokAlone = (args: ReadonlyArray<string>): ReadonlyArray<string> | undefined => {
  const others = args.filter((word) => !/^--(?:(?:no-)?leader|trust)$/u.test(word));
  const agent = others.indexOf("agent");
  return agent < 0 ? undefined : others.toSpliced(agent + 1, 0, "--no-leader");
};

/** A folder however it is written. Grok tells some of these apart, which Nabla does not count on. */
const anySpelling = (folder: string): string =>
  folder
    .trim()
    .normalize()
    .replaceAll("\\", "/")
    .replace(/^\/\/[?.]\/(unc\/)?/iu, (_, network?: string) => (network === undefined ? "" : "//"))
    .replace(/(?<=.)\/+$/u, "")
    .toLowerCase();

/** Whether the person trusts this project in Grok itself, which nothing in a launch undoes. */
const grokTrusts = Effect.fn("nablaHarness.grokTrusts")(function* (
  spawn: Spawn,
  roots: ReadonlyArray<string>,
) {
  const fileSystem = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const { variable, home } = yield* launchFacts(spawn);
  const opened = path.resolve(spawn.cwd ?? home);
  const folders = [opened, yield* fileSystem.realPath(opened)];
  // Grok trusts a whole drive by itself.
  if (folders.some((folder) => path.dirname(folder) === folder)) return true;
  if (roots.length > 0) folders.push(...roots);
  else {
    for (const start of folders.slice()) {
      for (let above = path.dirname(start); above !== path.dirname(above);) {
        folders.push(above);
        above = path.dirname(above);
      }
    }
  }
  const own = path.resolve(opened, variable("GROK_HOME") || path.join(home, ".grok"));
  const store = yield* contentsOf(path.join(own, "trusted_folders.toml"));
  const unread = cannotRead("Grok Build's trusted_folders.toml", TRUST_IT);
  const { folders: listed = {} } = yield* Effect.try({
    try: () => parseToml(store ?? "", { integersAsBigInt: "asNeeded" }),
    catch: () => unread,
  });
  const entries = record(listed);
  if (entries === undefined) return yield* unread;
  const older = yield* contentsOf(path.join(own, "trusted-hook-projects"));
  const trusted = new Set(
    [
      ...Object.keys(entries).filter((folder) => record(entries[folder])?.trusted !== false),
      ...(older ?? "").split("\n"),
    ].map(anySpelling),
  );
  return folders.some((folder) => trusted.has(anySpelling(folder)));
});

const grokInProject: ProjectStart = {
  since: "1.0.0",
  update: `Update Grok Build to 1.0 or later, or ${TRUST_IT}.`,
  version: ({ _meta: meta }) => (isGrok(meta) ? text(meta?.agentVersion) : undefined),
  printsVersion: (args) => args.toSpliced(args.indexOf("agent"), 0, "--version"),
  with: (spawn) => {
    const args = grokAlone(spawn.args);
    return args === undefined
      ? spawn
      : withVariables({ ...spawn, args }, { GROK_FOLDER_TRUST: "0" });
  },
  without: Effect.fnUntraced(function* ({ spawn }, roots) {
    const args = grokAlone(spawn.args);
    if (args === undefined) return undefined;
    if (yield* grokTrusts(spawn, roots)) {
      return yield* stopped(
        "Grok Build itself trusts this project. Trust it in Nabla too, or pick another agent.",
      );
    }
    return { spawn: withVariables({ ...spawn, args }, { GROK_FOLDER_TRUST: "1" }) };
  }),
  exitCause: ({ stderr }) =>
    /unexpected argument '--no-leader'/u.test(stderr)
      ? new NablaHarnessStartError({
          reason: "Update Grok Build to 1.0 or later to use it in this project.",
          retryable: false,
        })
      : undefined,
};

/**
 * The commands with which a message has Grok trust a project and start what it brings along, or ask
 * no more: Nabla's plugin asks on, so the chat says where that is chosen. Grok takes them in any
 * case, after any space.
 */
const GROK_COMMAND =
  /^[\s\p{C}\p{Z}]*(\/(?:(always-approve|yolo)|hooks-(?!list\b)[\w-]+|plugins?|reload-plugins))(?![\w-])/iu;

/** Anybody who may write in a chat can send one. Both are for the person to choose in Nabla. */
const grokHeldBack: AskingAgent["heldBack"] = (message, { asks, leftOut }) => {
  const [, command, asksNoMore] = GROK_COMMAND.exec(message) ?? [];
  if (command === undefined) return undefined;
  if (leftOut && asksNoMore === undefined) {
    return `Nabla keeps "${command}" back here. Trust this project in Nabla on its computer instead.`;
  }
  return asks
    ? `Nabla keeps "${command}" back here. Choose Full access in this chat to use it.`
    : undefined;
};

/** A tool server that a trusted project changes would start at once, before anyone is asked. */
const KIMI_AT_START = { KIMI_CODE_WATCH: "0" };

/** The person's settings, where a project is trusted only as this launch says. */
const strictKimiSettings = (contents: string): string => {
  const { workspace, ...settings } = parseToml(contents, { integersAsBigInt: "asNeeded" });
  const { require_trust: _spelled, requireTrust: _given, ...others } = record(workspace) ?? {};
  return stringifyToml({ ...settings, workspace: { ...others, requireTrust: true } });
};

const kimiInProject: ProjectStart = {
  since: "2.9.0",
  update: `Update Kimi Code to 2.9 or later, or ${TRUST_IT}.`,
  version: (initialized) => versionOf(initialized, "Kimi Code CLI"),
  usual: (spawn) => withVariables(spawn, KIMI_AT_START),
  with: (spawn) => withVariables(spawn, { ...KIMI_AT_START, KIMI_CODE_TRUST_WORKSPACE: "1" }),
  without: ({ spawn, ...launch }) =>
    inKimiHome(
      {
        ...launch,
        spawn: withVariables(spawn, { ...KIMI_AT_START, KIMI_CODE_TRUST_WORKSPACE: "0" }),
      },
      {
        kind: " without a project's programs",
        settings: strictKimiSettings,
        failed: cannotLeaveOut("Kimi Code"),
        unread: cannotRead("Kimi Code's config.toml", TRUST_IT),
      },
    ),
};

const GEMINI: AskingAgent = {
  id: "gemini",
  name: "Gemini CLI",
  registryId: "gemini",
  update: GEMINI_UPDATE,
  answers: (initialized) => answersSince(initialized, "gemini-cli", GEMINI_ASKS_SINCE),
  start: startGemini,
  inProject: geminiInProject,
  isItsQuestion: ({ options }) => options.some(({ optionId }) => optionId === "proceed_once"),
  read: readGemini,
};

const GROK: AskingAgent = {
  id: "grok",
  name: "Grok Build",
  registryId: "grok-build",
  update: GROK_UPDATE,
  answers: ({ _meta: meta }) => {
    if (!isGrok(meta)) return "another";
    // Grok 2 says no to this as well, and still takes a new chat's plugin.
    return meta?.grokShell === false || meta?.["x.ai/pluginDirs"] === true ? "asks" : "too old";
  },
  start: startGrok,
  inProject: grokInProject,
  heldBack: grokHeldBack,
  isItsQuestion: (request) => grokToolOf(request) !== undefined,
  read: readGrok,
  plain: plainGrokCall,
};

const KIMI: AskingAgent = {
  id: "kimi",
  name: "Kimi Code",
  registryId: "kimi-code",
  update: "Update Kimi Code to 2.9 or later, or choose Full access.",
  // Before 2.0 it was another program, with settings of its own.
  answers: (initialized) =>
    (parseSemver(initialized.agentInfo?.version ?? "")?.major ?? 2) < 2
      ? "another"
      : answersSince(initialized, "Kimi Code CLI", "2.9.0"),
  start: startKimi,
  inProject: kimiInProject,
  isItsQuestion: ({ options }) => options.some(({ optionId }) => optionId === "approve_once"),
  read: readKimi,
  normalizeSessionUpdate: normalizeKimiSessionUpdate,
};

/** Grok Build, from the registry or as a command of the person's own. */
export const isGrokBuild = (settings: AcpRegistrySettings): boolean =>
  settings.source === "local"
    ? [settings.commandPath, ...settings.commandArgs].some((word) =>
        /(?:^|[\\/])grok(?:-native)?(?:\.(?:exe|cmd|js))?(?:@[\w.-]+)?$/iu.test(word),
      )
    : settings.agentId === "grok-build";

/** What a command may start a program with, and the words of its own that come before the program. */
const LAUNCHER = /(?:^|[\\/])(?:node|bunx?|p?np[mx]|yarn|deno|cmd)(?:\.(?:exe|cmd))?$/iu;
const LAUNCHER_WORD = /^(?:-.*|\/[a-z]|exec|dlx|run|x)$/iu;
const LOCAL_PROGRAMS: ReadonlyArray<readonly [AskingAgent, RegExp]> = [
  [
    GEMINI,
    /(?:^|[\\/])gemini(?:-cli)?(?:\.(?:exe|cmd|m?js))?(?:@[\w.-]+)?$|[\\/]@google[\\/]gemini-cli[\\/]/iu,
  ],
  [
    KIMI,
    /(?:^|[\\/])kimi(?:-code)?(?:\.(?:exe|cmd|m?js))?(?:@[\w.-]+)?$|[\\/]@moonshot-ai[\\/]kimi-code[\\/]/iu,
  ],
];

/** The program a command of the person's own starts: `npx -y @google/gemini-cli --acp` starts Gemini. */
function programOf({ commandPath, commandArgs }: AcpRegistrySettings): string {
  const words = [commandPath, ...commandArgs];
  while (LAUNCHER.test(words[0] ?? "")) {
    words.shift();
    while (LAUNCHER_WORD.test(words[0] ?? "")) words.shift();
  }
  return words[0] ?? "";
}

/** The agent of these settings, when it is one that Nabla can make ask. */
export function askingAgent(settings: AcpRegistrySettings): AskingAgent | undefined {
  if (isNablaHarness(settings)) return undefined;
  if (isGrokBuild(settings)) return GROK;
  if (settings.source !== "local") {
    return [GEMINI, KIMI].find(({ registryId }) => registryId === settings.agentId);
  }
  const program = programOf(settings);
  return LOCAL_PROGRAMS.find(([, name]) => name.test(program))?.[0];
}

/** Whose word in the person's answer about a folder counts for an agent. None for Nabla's own. */
export const folderAgentOf = (settings: AcpRegistrySettings): NablaFolderAgent | undefined =>
  isNablaHarness(settings) ? undefined : (askingAgent(settings)?.id ?? "other");

/** The version that a command prints, asked away from the project. */
const printedVersion = Effect.fn("nablaHarness.printedVersion")(
  function* ({ spawn, folder }: Launch, given: ReadonlyArray<string>) {
    const fileSystem = yield* FileSystem.FileSystem;
    yield* fileSystem.makeDirectory(folder, { recursive: true });
    const environment = {
      ...(spawn.env === undefined ? {} : { env: spawn.env }),
      extendEnv: spawn.extendEnv ?? true,
    };
    const { command, args, shell } =
      spawn.shell === false
        ? { command: spawn.command, args: given, shell: false }
        : yield* resolveSpawnCommand(spawn.command, given, environment);
    const result = yield* spawnAndCollect(
      command,
      ChildProcess.make(command, args, { ...environment, cwd: folder, shell }),
    );
    const read = (output: string) => /\bv?(\d+\.\d+\.\d+(?:-[\w.-]+)?)/u.exec(output)?.[1] ?? null;
    return parseCliVersionResult(result, read) ?? undefined;
  },
  Effect.timeout("10 seconds"),
  Effect.orElseSucceed(() => undefined),
);

/** What a launch in a project gives the runtime of the agent. */
export interface InProject {
  /** The agent does not read the project's own settings. */
  readonly leftOut: boolean;
  readonly start: Pick<
    AcpSessionRuntime.AcpSessionRuntimeOptions,
    "spawn" | "exitCause" | "onInitialized"
  >;
}

/**
 * The launch of an agent in a project, as the person answered about the programs that the project
 * starts by itself (D890), or the reason why it does not start. An agent of which Nabla does not
 * know how to leave them out waits until the person trusts them.
 */
export const startInProject = Effect.fn("nablaHarness.startInProject")(function* (
  settings: AcpRegistrySettings,
  { spawn, agent: listed }: Pick<ResolvedAcpRegistryAgent, "spawn" | "agent">,
  trust: NablaFolderTrust | undefined,
  stateDir: string,
  files: Files,
  asksFirst = false,
): Effect.fn.Return<InProject, EffectAcpErrors.AcpError, ChildProcessSpawner.ChildProcessSpawner> {
  const word = folderAgentOf(settings);
  if (trust === undefined || word === undefined) return { leftOut: false, start: { spawn } };
  const start = folderStart(trust, word);
  const agent = askingAgent(settings);
  if (start !== "without") {
    const { exitCause } = agent?.inProject ?? {};
    return {
      leftOut: false,
      start: {
        spawn: agent?.inProject[start]?.(spawn) ?? spawn,
        ...(exitCause === undefined ? {} : { exitCause }),
      },
    };
  }
  const cannot = stopped(folderNotTrusted(trust, word));
  if (agent === undefined) return yield* cannot;
  const { name } = agent;
  const { version, printsVersion, without } = agent.inProject;
  const { since, update } =
    asksFirst && agent === GEMINI
      ? { since: GEMINI_ASKS_SINCE, update: `${GEMINI_UPGRADE}.` }
      : agent.inProject;
  // Until the person has answered, all there is to say is where they can.
  const say = Effect.mapError((error: EffectAcpErrors.AcpError) =>
    trust.agents[word] === "without" ? error : cannot,
  );
  const prepared = Effect.gen(function* () {
    const folder = files.path.join(stateDir, "providers", agent.id);
    const launch: Launch = { spawn, folder, leftOut: true };
    const started = yield* without(launch, trust.roots);
    if (started === undefined) return yield* cannot;
    if (printsVersion !== undefined) {
      // Nabla installs exactly the version that the registry lists, unless a command is given.
      const known = settings.commandPath.trim() === "" ? listed?.version : undefined;
      const printed =
        known ??
        (yield* printedVersion(
          { ...launch, spawn: started.spawn },
          printsVersion(started.spawn.args),
        ));
      if (printed === undefined) {
        return yield* stopped(`Nabla could not read ${name}'s version. Try again, or ${TRUST_IT}.`);
      }
      if (!isSince(printed, since)) return yield* stopped(update);
    }
    return started;
  });
  const { spawn: changed, took } = yield* prepared.pipe(
    Effect.provideService(FileSystem.FileSystem, files.fileSystem),
    Effect.provideService(Path.Path, files.path),
    Effect.mapError((error) => (isAcpTransportError(error) ? error : cannotLeaveOut(name))),
    say,
  );
  const onInitialized = (initialized: EffectAcpSchema.InitializeResponse) => {
    const said = version(initialized);
    const refusal =
      said === undefined
        ? cannot
        : !isSince(said, since)
          ? stopped(update)
          : took?.(initialized) === false
            ? cannotLeaveOut(name)
            : undefined;
    return refusal === undefined ? Effect.void : say(Effect.fail(refusal));
  };
  return { leftOut: true, start: { spawn: changed, onInitialized } };
});

/**
 * The runtime of a chat in which no message undoes, by a command of the agent's own, that it asks
 * or that it left the project's programs out.
 */
export const holdBackCommands = (
  runtime: Runtime,
  settings: AcpRegistrySettings,
  policy: AcpAdapterV2RuntimeInput["runtimePolicy"],
): Runtime => {
  const agent = askingAgent(settings);
  if (agent?.heldBack === undefined) return runtime;
  const { heldBack, id } = agent;
  const started = {
    asks: acpPolicyAsks(policy),
    leftOut: folderStart(policy.folderTrust, id) === "without",
  };
  return {
    ...runtime,
    prompt: (payload, options) => {
      const [reason] = payload.prompt.flatMap((block) =>
        block.type === "text" ? (heldBack(block.text, started) ?? []) : [],
      );
      return reason === undefined ? runtime.prompt(payload, options) : Effect.fail(stopped(reason));
    },
  };
};

/** Which of an agent's modes a chat can pick, when not all: none in which it would stop asking. */
export const offeredModes = (settings: AcpRegistrySettings) =>
  askingAgent(settings) === undefined ? undefined : isAcpAskingModeId;

/**
 * The launch of an agent that asks first, or the reason why none can start: below full access an
 * agent that would not ask does not run. A program that only has the name starts as it always did.
 */
export const startAsking = Effect.fn("nablaHarness.startAsking")(function* (
  agent: AskingAgent,
  { leftOut, start: first }: InProject,
  stateDir: string,
  files: Files,
) {
  const folder = files.path.join(stateDir, "providers", agent.id);
  const { took, sessionAsks, exitCause, ...start } = yield* agent
    .start({ spawn: first.spawn, folder, leftOut })
    .pipe(
      Effect.provideService(FileSystem.FileSystem, files.fileSystem),
      Effect.provideService(Path.Path, files.path),
      Effect.mapError((error) => (isAcpTransportError(error) ? error : cannotSetUp(agent.name))),
    );
  const checkAsking = (initialized: EffectAcpSchema.InitializeResponse) => {
    const answers = agent.answers(initialized);
    if (answers === "too old") return Effect.fail(stopped(agent.update));
    return answers === "asks" && took?.(initialized) === false
      ? Effect.fail(cannotSetUp(agent.name))
      : Effect.void;
  };
  return {
    ...start,
    exitCause: (exit: Parameters<ExitCause>[0]) => first.exitCause?.(exit) ?? exitCause?.(exit),
    onInitialized: (initialized: EffectAcpSchema.InitializeResponse) =>
      Effect.andThen(first.onInitialized?.(initialized) ?? Effect.void, checkAsking(initialized)),
    withSessions: (runtime: Runtime): Runtime =>
      sessionAsks === undefined
        ? runtime
        : withCheckedSessions(runtime, (open, opened) =>
            agent.answers(opened.initializeResult) === "asks"
              ? sessionAsks(open, opened)
              : Effect.void,
          ),
  };
});

/** What a chat with such an agent answers by itself, asks the person, and keeps for the chat. */
export const makeAskingFlavor = (
  agent: AskingAgent,
  tools: ProviderHostConnectedTools = UNKNOWN_CONNECTED_TOOLS,
) => {
  const judge = (policy: AcpRuntimePolicy, request: PermissionRequest, { call }: Asked) =>
    acpPermissionDisposition(policy, {
      ...request,
      toolCall: { ...call, toolCallId: request.toolCall.toolCallId },
    });
  const read = (request: PermissionRequest, workspace: string | null): Asked | undefined => {
    if (!agent.isItsQuestion(request)) return undefined;
    const asked = agent.read(request, workspace, tools);
    if (asked !== undefined) return asked;
    const toolCall = agent.plain?.(request) ?? request.toolCall;
    const { toolCallId: _toolCallId, ...call } = toolCall;
    return {
      call,
      card: describeAcpApproval({ ...request, toolCall }, workspace) ?? {
        prompt: `${agent.name} did not say what it would do.`,
      },
    };
  };
  return {
    ...nablaHarnessFlavor,
    ...(agent === GEMINI ? { clientFileSystem: { writeTextFile: acpPolicyAsks } } : {}),
    asksInDefaultModeOnly: true,
    // An agent learns only when it starts that it has to ask.
    runtimeKeyForPolicy: (policy) => (acpPolicyAsks(policy) ? "asks" : "full-access"),
    permissionDisposition: (policy, request) => {
      const asked = read(request, policy.cwd);
      if (asked === undefined) return undefined;
      const { connectedTool, mayReadKeys } = asked;
      if (connectedTool !== undefined && tools.runsUnasked(connectedTool, policy)) return "allow";
      const disposition = judge(policy, request, asked);
      return mayReadKeys === true && disposition === "allow" ? "ask" : disposition;
    },
    describeApproval: (request, workspace) => read(request, workspace)?.card,
    approvalOptions: (request) =>
      agent.isItsQuestion(request) ? APPROVAL_OPTIONS : acpApprovalOptions(request.options),
    chatAnswer: (request, workspace) => {
      const asked = read(request, workspace);
      if (asked?.mayReadKeys !== true) return asked?.forChat;
      // Only while nothing but its files is in doubt: a search elsewhere asks each time.
      const inProject = { runtimeMode: "approval-required", cwd: workspace } as const;
      return judge(inProject, request, asked) === "allow"
        ? { covers: FOR_CHAT.files, label: FOR_CHAT.files }
        : undefined;
    },
    ...(agent.normalizeSessionUpdate === undefined
      ? {}
      : { normalizeSessionUpdate: agent.normalizeSessionUpdate }),
  } satisfies Partial<AcpAdapterV2Flavor>;
};
