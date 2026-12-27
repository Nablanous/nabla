import type { NablaEngineAgent } from "@nabla-engine/contracts";
import type { AsyncResult } from "effect/reactivity";

import type { NablaOpenRequest } from "./nablaOpen";
import type { NablaView } from "./nablaViews";

export const NABLA_SLASH_COMMANDS = [
  "agent",
  "del",
  "hub",
  "delegate",
  "team",
  "swarm",
  "memory",
  "skills",
  "eval",
  "routines",
  "tasks",
  "inbox",
  "spend",
  "apps",
] as const;

export type NablaSlashCommand = (typeof NABLA_SLASH_COMMANDS)[number];

const NABLA_SLASH_COMMAND_SET: ReadonlySet<string> = new Set(NABLA_SLASH_COMMANDS);

export function isNablaSlashCommand(command: string): command is NablaSlashCommand {
  return NABLA_SLASH_COMMAND_SET.has(command);
}

/** Del's commands (`/del`, Chat with Del) exist only while the engine lists Del unrefused (D707). */
export function isDelAvailable(
  agents: ReadonlyArray<Pick<NablaEngineAgent, "agentId" | "refusal">>,
): boolean {
  return agents.some((agent) => agent.agentId === "del" && agent.refusal === null);
}

/**
 * Del's availability from the engine's agent subscription as it stands now: a failed or lost
 * subscription, which still carries its last list, hides Del's commands rather than keeping them.
 */
export function isDelAvailableNow(
  result: AsyncResult.AsyncResult<
    { readonly agents: ReadonlyArray<Pick<NablaEngineAgent, "agentId" | "refusal">> },
    unknown
  >,
): boolean {
  return result._tag === "Success" && isDelAvailable(result.value.agents);
}

/** Typed before a Nabla command whose bare name the provider already answers, e.g. `/nabla-memory`. */
export const NABLA_SLASH_PREFIX = "nabla-";

const NO_NATIVE_COMMANDS: ReadonlySet<string> = new Set();

/** The provider's own command and skill names, folded the way the composer matches them. */
export function nativeSlashCommandNames(names: Iterable<string>): ReadonlySet<string> {
  const folded = new Set<string>();
  for (const name of names) {
    const trimmed = name.trim().toLowerCase();
    if (trimmed) folded.add(trimmed);
  }
  return folded;
}

/**
 * What the user types for `command`: the bare name, or `nabla-<name>` when the selected provider
 * has a native command or skill of that name. The provider's command always keeps its own name.
 */
export function nablaSlashToken(
  command: NablaSlashCommand,
  nativeCommands: ReadonlySet<string> = NO_NATIVE_COMMANDS,
): string {
  return nativeCommands.has(command) ? `${NABLA_SLASH_PREFIX}${command}` : command;
}

/** `/agent` opens the agent picker from any cursor position, matching `/model`. */
export function isMidPromptNablaSlashCommand(command: string): boolean {
  return command === "agent";
}

export interface NablaSlashCommandItem {
  readonly id: string;
  readonly type: "slash-command";
  readonly command: NablaSlashCommand;
  readonly label: string;
  readonly description: string;
}

export type NablaSlashAction =
  | { readonly kind: "open-agents-picker" }
  | { readonly kind: "open-agent"; readonly agentId: string }
  | { readonly kind: "open-shell"; readonly request: NablaOpenRequest }
  | { readonly kind: "open-view"; readonly view: NablaView };

export type NablaSlashResolution =
  | { readonly kind: "action"; readonly action: NablaSlashAction }
  | { readonly kind: "prompt"; readonly prompt: string };

export function buildNablaSlashCommandItems(options: {
  readonly embedded: boolean;
  readonly hasNablaViews: boolean;
  readonly delAvailable: boolean;
  readonly nativeCommands?: ReadonlySet<string> | undefined;
}): ReadonlyArray<NablaSlashCommandItem> {
  const items = nablaSlashCommandItems(options).filter(
    (item) => item.command !== "del" || options.delAvailable,
  );
  return items.map((item) => {
    const token = nablaSlashToken(item.command, options.nativeCommands);
    return token === item.command ? item : { ...item, id: `slash:${token}`, label: `/${token}` };
  });
}

function nablaSlashCommandItems(options: {
  readonly embedded: boolean;
  readonly hasNablaViews: boolean;
}): ReadonlyArray<NablaSlashCommandItem> {
  return [
    {
      id: "slash:agent",
      type: "slash-command",
      command: "agent",
      label: "/agent",
      description: "Pick a Nabla specialized agent for this thread",
    },
    {
      id: "slash:del",
      type: "slash-command",
      command: "del",
      label: "/del",
      description: "Start a chat with Del (Nabla design assistant)",
    },
    ...(options.embedded
      ? ([
          {
            id: "slash:hub",
            type: "slash-command",
            command: "hub",
            label: "/hub",
            description: "Open Nabla Agent Hub",
          },
        ] as const)
      : []),
    {
      id: "slash:delegate",
      type: "slash-command",
      command: "delegate",
      label: "/delegate",
      description: "Delegate a task to a specialized Nabla agent",
    },
    {
      id: "slash:team",
      type: "slash-command",
      command: "team",
      label: "/team",
      description: "List Nabla teams or request an Agent Team run",
    },
    {
      id: "slash:swarm",
      type: "slash-command",
      command: "swarm",
      label: "/swarm",
      description: "Give a big goal to a swarm of your agents",
    },
    {
      id: "slash:memory",
      type: "slash-command",
      command: "memory",
      label: "/memory",
      description: "Inspect Core Memory and search Nabla memory",
    },
    {
      id: "slash:skills",
      type: "slash-command",
      command: "skills",
      label: "/skills",
      description: "Search and read saved Nabla skills",
    },
    {
      id: "slash:eval",
      type: "slash-command",
      command: "eval",
      label: "/eval",
      description: "Test an agent on your own tasks, or look up evals",
    },
    {
      id: "slash:routines",
      type: "slash-command",
      command: "routines",
      label: "/routines",
      description: options.embedded
        ? "Open Nabla Routines, or add a query to inspect routines & proposals"
        : "Inspect Nabla routines and pending Team Routine proposals",
    },
    {
      id: "slash:tasks",
      type: "slash-command",
      command: "tasks",
      label: "/tasks",
      description: options.hasNablaViews
        ? "Open Nabla Tasks, or add a query to inspect the Tasks board"
        : "Inspect the Nabla Tasks board",
    },
    {
      id: "slash:inbox",
      type: "slash-command",
      command: "inbox",
      label: "/inbox",
      description: options.hasNablaViews
        ? "Open Nabla Inbox, or add a report to file in the Inbox"
        : "File a report in the Nabla Inbox",
    },
    {
      id: "slash:spend",
      type: "slash-command",
      command: "spend",
      label: "/spend",
      description: "Check today's Nabla spend cap and open cost approvals",
    },
    {
      id: "slash:apps",
      type: "slash-command",
      command: "apps",
      label: "/apps",
      description: "Check Nabla Apps catalog and connected status",
    },
  ];
}

/**
 * Fallback action when `/agent` is triggered while no provider is available (so the model/agent
 * picker control is unmounted in `ComposerControlsBar`).
 */
export function resolveUnavailableAgentPickerAction(options: {
  readonly showProviderUnavailable: boolean;
  readonly insideNabla: boolean;
  readonly hasProviderSetupInstance: boolean;
}): "open-hub" | "open-provider-setup" | "notify-unavailable" | "open-picker" {
  if (!options.showProviderUnavailable) return "open-picker";
  if (options.insideNabla) return "open-hub";
  return options.hasProviderSetupInstance ? "open-provider-setup" : "notify-unavailable";
}

/** Immediate UI action when a Nabla slash command is clicked/chosen from the `/` menu. */
export function immediateActionForNablaSlashSelection(
  command: NablaSlashCommand,
  options: {
    readonly embedded: boolean;
    readonly delAvailable: boolean;
    readonly allowUiAction?: boolean;
  },
): NablaSlashAction | null {
  if (options.allowUiAction === false) return null;
  switch (command) {
    case "agent":
      return { kind: "open-agents-picker" };
    case "del":
      return options.delAvailable ? { kind: "open-agent", agentId: "del" } : null;
    case "hub":
      return options.embedded
        ? { kind: "open-shell", request: { place: "agents" } }
        : { kind: "open-agents-picker" };
    default:
      return null;
  }
}

/**
 * A leading Nabla command. `/nabla-<name>` always names Nabla's; a bare `/<name>` does only when
 * the provider has no native command or skill of that name, so the provider's is never taken over.
 */
export function parseNablaSlashCommand(
  prompt: string,
  nativeCommands: ReadonlySet<string> = NO_NATIVE_COMMANDS,
): { readonly command: NablaSlashCommand; readonly args: string } | null {
  const match = /^\/([a-z][a-z-]*)(?:\s+([\s\S]*))?$/i.exec(prompt.trim());
  if (!match) return null;
  const name = match[1]!.toLowerCase();
  const prefixed = name.startsWith(NABLA_SLASH_PREFIX)
    ? name.slice(NABLA_SLASH_PREFIX.length)
    : null;
  if (prefixed === null && nativeCommands.has(name)) return null;
  const requested = prefixed ?? name;
  const command = requested === "squad" ? "team" : requested;
  if (!isNablaSlashCommand(command)) return null;
  return { command, args: (match[2] ?? "").trim() };
}

/**
 * Resolves a submitted Nabla slash command into either a client-side UI action or an expanded
 * natural-language prompt so providers never receive an unknown `/`-prefixed command.
 */
export function resolveNablaSlashCommand(
  prompt: string,
  options: {
    readonly embedded: boolean;
    readonly hasNablaViews: boolean;
    readonly allowUiAction: boolean;
    readonly delAvailable: boolean;
    readonly nativeCommands?: ReadonlySet<string> | undefined;
  },
): NablaSlashResolution | null {
  const parsed = parseNablaSlashCommand(prompt, options.nativeCommands);
  if (parsed === null) return null;
  const { command, args } = parsed;
  // Without Del, `/del` is no Nabla command: it neither opens Del nor becomes a prompt about it.
  if (command === "del" && !options.delAvailable) return null;

  if (args.length === 0 && options.allowUiAction) {
    switch (command) {
      case "agent":
        return { kind: "action", action: { kind: "open-agents-picker" } };
      case "del":
        return { kind: "action", action: { kind: "open-agent", agentId: "del" } };
      case "hub":
        return {
          kind: "action",
          action: options.embedded
            ? { kind: "open-shell", request: { place: "agents" } }
            : { kind: "open-agents-picker" },
        };
      case "routines":
        if (options.embedded) {
          return { kind: "action", action: { kind: "open-shell", request: { place: "routines" } } };
        }
        break;
      case "tasks":
        if (options.hasNablaViews) {
          return { kind: "action", action: { kind: "open-view", view: "tasks" } };
        }
        break;
      case "inbox":
        if (options.hasNablaViews) {
          return { kind: "action", action: { kind: "open-view", view: "inbox" } };
        }
        break;
      default:
        break;
    }
  }

  switch (command) {
    case "agent":
      return {
        kind: "prompt",
        prompt: args
          ? `List Nabla specialized agents using \`nabla_agents_list\` and recommend the best fit for this request:\n\n${args}`
          : "List Nabla specialized agents using `nabla_agents_list` and summarize their capabilities, availability, and delegatability.",
      };
    case "del":
      return {
        kind: "prompt",
        prompt: args
          ? `Check Del's status with \`nabla_agents_list\` (Del is Nabla's non-delegatable design assistant and can be opened directly via /del or the Agents tab). Context from the user:\n\n${args}`
          : "Check Del's availability using `nabla_agents_list` and explain how to open a chat with Del.",
      };
    case "hub":
      return {
        kind: "prompt",
        prompt: args
          ? `List Nabla specialized agents using \`nabla_agents_list\` and answer:\n\n${args}`
          : "List Nabla specialized agents using `nabla_agents_list` and summarize which ones are enabled and available.",
      };
    case "delegate":
      return {
        kind: "prompt",
        prompt: args
          ? `Delegate the following task to the best available specialized Nabla agent. First call \`nabla_agents_list\` and \`orchestrator_capabilities\`, then call \`delegate_task\` targeting that agent's \`nabla-*\` \`providerInstanceId\` (and its \`model\` when set). Never imitate a specialized agent with a native subagent; if no suitable delegatable agent is available, explain why.\n\nTask:\n${args}`
          : "List Nabla specialized agents using `nabla_agents_list` and summarize which ones are available and delegatable via `delegate_task`.",
      };
    case "team":
      return {
        kind: "prompt",
        prompt: args
          ? `Inspect available Nabla Agent Teams with \`nabla_teams_list\`, select the matching team, and file a run request with \`nabla_team_run\` using the least permission needed. Remember that nothing runs until a person approves it in Nabla Inbox.\n\nRequest:\n${args}`
          : "Use `nabla_teams_list` and `nabla_runs_list` to summarize available Nabla Agent Teams and recent team run requests.",
      };
    case "swarm":
      return {
        kind: "prompt",
        prompt: `Start a Nabla swarm with me. First read the \`build_swarm\` skill with \`nabla_skills_read\` and follow it: find out yourself which agents I have, what each does well and how much usage is left, then show me the goal with \`nabla_build_swarm\` so that I can start it. Ask me only what you can't find out and what would change the result.\n\n${
          args ? `Goal:\n${args}` : "Take the goal from this conversation. If it has none, ask me."
        }`,
      };
    case "memory":
      return {
        kind: "prompt",
        prompt: args
          ? `Check Nabla memory for the following request using \`nabla_memory_core\` and \`nabla_memory_search\`. Only call \`nabla_memory_write\` if I am explicitly asking you to save a lasting preference or decision (never secrets).\n\nRequest:\n${args}`
          : "Read active Nabla Core Memory blocks with `nabla_memory_core` and recent saved memories with `nabla_memory_search` (empty query), then summarize them.",
      };
    case "skills":
      return {
        kind: "prompt",
        prompt: args
          ? `Search saved Nabla skills with \`nabla_skills_search\` for "${args}" and read the relevant skill(s) with \`nabla_skills_read\`.`
          : "List saved Nabla skills using `nabla_skills_search` (empty query) and summarize what is available.",
      };
    case "eval":
      return {
        kind: "prompt",
        prompt: args
          ? `Help me with Nabla evals. If I want to test an agent or compare models, harnesses or instructions, first read the \`build_tests\` skill with \`nabla_skills_read\` and follow it: it ends in a \`nabla_build_test\` card that I can start. Otherwise find finished evals with \`nabla_evals_search\` and read the matching ones with \`nabla_evals_read\`.\n\nRequest:\n${args}`
          : "List my finished Nabla evals with `nabla_evals_search` (empty query), read what their last tests said with `nabla_evals_read`, and summarize both in a few lines. Then offer to test one of my agents, as the `build_tests` skill (`nabla_skills_read`) describes.",
      };
    case "routines":
      return {
        kind: "prompt",
        prompt: args
          ? `Inspect Nabla routines using \`nabla_routines_list\` and pending Team Routine proposals using \`nabla_routine_proposals\`, then answer:\n\n${args}`
          : "Inspect Nabla routines using `nabla_routines_list` and pending Team Routine proposals using `nabla_routine_proposals`, summarizing schedules, latest status, and proposals awaiting human review in Nabla Routines.",
      };
    case "tasks":
      return {
        kind: "prompt",
        prompt: args
          ? `Inspect the Nabla Tasks board using \`nabla_tasks_list\` and answer:\n\n${args}`
          : "Inspect the Nabla Tasks board using `nabla_tasks_list` and summarize in-progress, waiting/blocked, and recently completed tasks.",
      };
    case "inbox":
      return {
        kind: "prompt",
        prompt: args
          ? `File a concise, secret-free report in the Nabla Inbox using \`nabla_inbox_submit\` with a unique \`reportKey\`.\n\nReport request:\n${args}`
          : "Ask what report I would like to file in the Nabla Inbox (title, summary, and key details) before calling `nabla_inbox_submit`.",
      };
    case "spend":
      return {
        kind: "prompt",
        prompt: args
          ? `Check today's Nabla spend status using \`nabla_spend_status\` and answer:\n\n${args}`
          : "Check today's Nabla pay-as-you-go spend cap, spent/reserved/remaining USD, and open cost approvals using `nabla_spend_status`.",
      };
    case "apps":
      return {
        kind: "prompt",
        prompt: args
          ? `Check Nabla's official Apps catalog and connected status using \`nabla_apps_list\` for "${args}" and summarize what is available and connected.`
          : "Check Nabla's official Apps catalog and connected status using `nabla_apps_list` and summarize available and connected apps.",
      };
  }
}

/** Stands for the person's own words while a command's prompt is taken apart. Nobody can type it. */
const REQUEST = "\u0000";

/** A command's prompt around the person's words, or all of it (`tail: null`) when nothing followed the command. */
interface CommandPrompt {
  readonly command: NablaSlashCommand;
  readonly head: string;
  readonly tail: string | null;
}

let commandPrompts: ReadonlyArray<CommandPrompt> | undefined;

/** Read off the commands themselves, so that no second copy of their prompts can fall behind. */
const promptsOfCommands = () =>
  (commandPrompts ??= NABLA_SLASH_COMMANDS.flatMap((command) =>
    [`/${command} ${REQUEST}`, `/${command}`].flatMap((typed): ReadonlyArray<CommandPrompt> => {
      const resolved = resolveNablaSlashCommand(typed, {
        embedded: true,
        hasNablaViews: true,
        allowUiAction: false,
        delAvailable: true,
      });
      if (resolved?.kind !== "prompt") return [];
      const [head = "", tail = null] = resolved.prompt.split(REQUEST);
      return [{ command, head, tail }];
    }),
  ));

/**
 * A message as the person typed it. The agent gets a Nabla command as a prompt that says which
 * tools to use; the chat shows `/swarm …`, which is what the person wrote.
 */
export function nablaCommandAsTyped(text: string): string {
  // Every such prompt names one of Nabla's tools, and most messages do not.
  if (!text.includes("`nabla_")) return text;
  for (const { command, head, tail } of promptsOfCommands()) {
    const start = text.indexOf(head);
    if (start < 0) continue;
    const rest = text.slice(start + head.length);
    if (tail === null) {
      if (rest === "") return `${text.slice(0, start)}/${command}`;
      continue;
    }
    const end = tail === "" ? rest.length : rest.lastIndexOf(tail);
    if (end < 0) continue;
    return `${text.slice(0, start)}/${command} ${rest.slice(0, end)}${rest.slice(end + tail.length)}`;
  }
  return text;
}
