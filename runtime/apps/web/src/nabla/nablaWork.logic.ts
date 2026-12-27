import type { OrchestrationV2TurnItem } from "@nabla-engine/contracts";
import { commandDisplayText } from "@nabla-engine/client-runtime/work-log/command-label";
import {
  liveActivityToolStatus,
  resolveWorkEntryToolPresentation,
  toolGroupAction,
  workEntryDisplayIndicatesToolFailure,
} from "@nabla-engine/client-runtime/work-log/presentation";
import { formatDuration } from "@nabla-engine/shared/orchestrationTiming";
import { claudeSkillInvocation, dynamicToolTitle } from "@nabla-engine/shared/toolActivity";
import * as DateTime from "effect/DateTime";

import { workEntryReadOutput } from "../components/chat/MessagesTimeline.logic";
import type { WorkLogEntry } from "../session-logic";
import { compactNablaWorkLabel } from "./nablaTimeline.logic";

/** One step of an agent's work in words: what it did, to what, and how it ended. */
export interface NablaWorkLine {
  readonly verb: string;
  /** A command or a search pattern, set in the code typeface. */
  readonly code?: string;
  readonly target?: string;
  /** The right end of the line: `+12 −3`, `3 of 7`, `4s`, `Failed`. */
  readonly result?: string;
  readonly failed?: boolean;
  /** Start of a step that still runs; the right end counts from it. */
  readonly since?: string;
}

type Said = Pick<NablaWorkLine, "verb" | "code" | "target">;
type Item<Type extends OrchestrationV2TurnItem["type"]> = Extract<
  OrchestrationV2TurnItem,
  { type: Type }
>;

const LONGEST_CODE = 400;
const LONGEST_TARGET = 120;
/** File names that say nothing without their folder. */
const UNTELLING_FILE = /^(?:index|main|mod|page|route|layout|package|readme|__init__)\.\w+$/iu;
/** Titles that repeat what the verb already says. */
const GENERIC_COMMAND_TITLE =
  /^(?:(?:run|ran|running|execute|executed) )?(?:a )?(?:shell |bash )?command$/iu;
const QUERY_KEYS = ["pattern", "query", "searchTerm", "regex", "grep", "needle"];
const GLOB_KEYS = ["glob", "globPattern", "glob_pattern", "include", "filePattern", "file_pattern"];
const FOLDER_KEYS = ["path", "target_directory", "targetDirectory", "directory", "cwd", "root"];
const ARGUMENT_KEYS = [
  "title",
  "name",
  "query",
  "url",
  "path",
  "file_path",
  "filePath",
  "description",
  "id",
];

function oneLine(text: string, longest: number): string {
  const line = text.trim().replace(/\s+/gu, " ");
  return line.length > longest ? `${line.slice(0, longest - 1).trimEnd()}…` : line;
}

function inputText(input: unknown, keys: ReadonlyArray<string>): string {
  if (input === null || typeof input !== "object") return "";
  const record = input as Record<string, unknown>;
  for (const key of keys) {
    const value = record[key];
    if (typeof value === "string" && value.trim()) return value.trim();
  }
  return "";
}

function shownPath(path: string): string {
  const parts = path.split(/[\\/]+/u).filter(Boolean);
  const name = parts.at(-1) ?? path;
  const folder = parts.at(-2);
  return folder && !folder.endsWith(":") && UNTELLING_FILE.test(name) ? `${folder}/${name}` : name;
}

function filesText(paths: ReadonlyArray<string>): string {
  return paths.length === 1 ? shownPath(paths[0]!) : `${paths.length} files`;
}

/** The words an agent gave a command, when they add something to the command itself. */
function commandPurpose(title: string | null, code: string): string {
  const purpose = title?.trim() ?? "";
  if (!purpose.includes(" ") || /[`\r\n]/u.test(purpose)) return "";
  if (GENERIC_COMMAND_TITLE.test(purpose)) return "";
  const [said, ran] = [purpose.toLowerCase(), code.toLowerCase()];
  return ran.includes(said) || said.includes(ran) ? "" : oneLine(purpose, LONGEST_TARGET);
}

function commandLine(item: Item<"command_execution">, running: boolean): Said {
  const code = oneLine(commandDisplayText(item.input), LONGEST_CODE);
  const verb = (code && commandPurpose(item.title, code)) || (running ? "Running" : "Ran");
  return code ? { verb, code } : { verb, target: "a command" };
}

const FILE_VERBS: Record<string, readonly [string, string]> = {
  add: ["Creating", "Created"],
  create: ["Creating", "Created"],
  delete: ["Deleting", "Deleted"],
  move: ["Moving", "Moved"],
  rename: ["Moving", "Moved"],
};

function fileLine(item: Item<"file_change">, running: boolean): Said {
  const changes = item.changes ?? [];
  const operation = changes.length === 1 ? changes[0]!.operation : "update";
  const verbs = FILE_VERBS[operation] ?? ["Editing", "Edited"];
  const paths = changes.length > 0 ? changes.map((change) => change.path) : [item.fileName];
  return { verb: verbs[running ? 0 : 1], target: filesText(paths) };
}

function searchLine(input: unknown, root: string | undefined, running: boolean): Said {
  const code = inputText(input, QUERY_KEYS) || inputText(input, GLOB_KEYS);
  const path = inputText(input, FOLDER_KEYS);
  const folder = path ? compactNablaWorkLabel(path, root).replace(/^(?:\.[\\/])+/u, "") : "";
  const place = folder && folder !== "." && folder !== path ? folder : shownPath(folder);
  if (!code) {
    return { verb: running ? "Listing" : "Listed", target: place || "the project" };
  }
  const verb = running ? "Searching for" : "Searched for";
  const named = { verb, code: oneLine(code, LONGEST_CODE) };
  return place && place !== "." ? { ...named, target: `in ${place}` } : named;
}

function webLine(patterns: ReadonlyArray<string>, running: boolean): Said {
  const asked = patterns.map((pattern) => pattern.trim()).filter(Boolean);
  const first = asked[0];
  if (!first) return { verb: running ? "Searching the web" : "Searched the web" };
  if (/^https?:\/\//iu.test(first)) {
    const address = first.replace(/^https?:\/\/(?:www\.)?/iu, "").replace(/\/$/u, "");
    return { verb: running ? "Opening" : "Opened", target: oneLine(address, LONGEST_TARGET) };
  }
  const more = asked.length > 1 ? ` +${asked.length - 1}` : "";
  return {
    verb: running ? "Searching the web for" : "Searched the web for",
    target: `${oneLine(first, LONGEST_TARGET)}${more}`,
  };
}

function spokenName(name: string): string {
  const words = name
    .replace(/([a-z0-9])([A-Z])/gu, "$1 $2")
    .replace(/[\s_.-]+/gu, " ")
    .trim()
    .toLowerCase();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function toolLine(entry: WorkLogEntry, item: Item<"dynamic_tool">, running: boolean): Said {
  const skill = claudeSkillInvocation(item.toolName, item.input);
  if (skill) return { verb: running ? "Using skill" : "Used skill", target: skill.name };
  // Claude looks a tool up by the raw names on the wire before it uses it the first time.
  if (item.toolName === "ToolSearch") {
    return { verb: running ? "Looking up a tool" : "Looked up a tool" };
  }
  const title = dynamicToolTitle(item.toolName, item.input, item.title);
  if (title) return { verb: oneLine(title, LONGEST_TARGET) };
  const name = item.toolName ?? item.title ?? "";
  const mcp = /^mcp__(.+?)__(.+)$/u.exec(name) ?? /^([\w-]+)\.([\w-]+)$/u.exec(name);
  const verb = spokenName(mcp?.[2] ?? name) || (running ? "Using a tool" : "Used a tool");
  const target =
    oneLine(inputText(item.input, ARGUMENT_KEYS), LONGEST_TARGET) ||
    entry.toolSource?.name ||
    (mcp?.[1] ? spokenName(mcp[1]) : "");
  return target ? { verb, target } : { verb };
}

function planLine(item: Item<"todo_list">, running: boolean): Said {
  const step = item.steps.find((one) => one.status === "running");
  const verb = running ? "Updating the plan" : "Updated the plan";
  return step ? { verb, target: oneLine(step.text, LONGEST_TARGET) } : { verb };
}

function said(
  entry: WorkLogEntry,
  item: OrchestrationV2TurnItem,
  root: string | undefined,
  running: boolean,
): Said | null {
  const own = resolveWorkEntryToolPresentation({
    ...entry,
    toolLifecycleStatus: liveActivityToolStatus(entry.toolLifecycleStatus, running),
  });
  if (own) return { verb: own.displayName };
  if (item.type === "command_execution") return commandLine(item, running);
  if (item.type === "file_change") return fileLine(item, running);
  if (item.type === "todo_list") return planLine(item, running);
  if (item.type === "file_search") return searchLine(item, root, running);
  if (item.type === "web_search") return webLine(item.patterns ?? [], running);
  if (item.type !== "dynamic_tool") return null;
  const action = toolGroupAction(entry);
  if (action === "read") {
    const paths = workEntryReadOutput(entry, root)?.split("\n") ?? [];
    return {
      verb: running ? "Reading" : "Read",
      target: paths.length > 0 ? filesText(paths) : "a file",
    };
  }
  if (action === "code-search") return searchLine(item.input, root, running);
  if (action === "search") return webLine([inputText(item.input, ["query", "url"])], running);
  return toolLine(entry, item, running);
}

function counted(added: number | undefined, removed: number | undefined): string {
  return [added ? `+${added}` : "", removed ? `−${removed}` : ""].filter(Boolean).join(" ");
}

function tookText(item: OrchestrationV2TurnItem): string {
  if (!item.startedAt || !item.completedAt) return "";
  const took = DateTime.toEpochMillis(item.completedAt) - DateTime.toEpochMillis(item.startedAt);
  return took >= 1_000 ? formatDuration(Math.round(took / 1_000) * 1_000) : "";
}

function resultText(item: OrchestrationV2TurnItem, own: boolean, line: Said): string {
  if (item.type === "file_change") return counted(item.additions, item.deletions);
  if (item.type === "todo_list") {
    const done = item.steps.filter((step) => step.status === "completed").length;
    return item.steps.length > 0 ? `${done} of ${item.steps.length}` : "";
  }
  // Looking something up takes no time worth telling; a command or a tool may.
  const looked = /^(?:Read|Listed|Searched)/u.test(line.verb);
  return own || looked || item.type === "web_search" ? "" : tookText(item);
}

/**
 * The line Nabla shows for one step, or null for entries that keep their own words (thoughts,
 * notices, approvals, questions). `running` is true only while the entry's turn still goes on.
 */
export function nablaWorkLine(
  entry: WorkLogEntry,
  workspaceRoot: string | undefined,
  running: boolean,
): NablaWorkLine | null {
  const item = entry.structuredPayload;
  if (!item || entry.questionAnswer !== undefined) return null;
  const line = said(entry, item, workspaceRoot, running);
  if (!line) return null;
  if (running) {
    const since = item.startedAt ? DateTime.formatIso(item.startedAt) : entry.createdAt;
    return { ...line, since };
  }
  const own = resolveWorkEntryToolPresentation(entry) !== null;
  if (entry.toolLifecycleStatus === "declined") return { ...line, result: "Declined" };
  if (workEntryDisplayIndicatesToolFailure(entry)) {
    // The engine's own tools already say "Failed to …" in the line.
    return own ? { ...line, failed: true } : { ...line, result: "Failed", failed: true };
  }
  if (entry.toolLifecycleStatus === "stopped") return { ...line, result: "Stopped" };
  const result = resultText(item, own, line);
  return result ? { ...line, result } : line;
}

/** The whole line in one breath, for screen readers and tooltips. */
export function nablaWorkLineText(line: NablaWorkLine): string {
  return [line.verb, line.code, line.target, line.result && `(${line.result})`]
    .filter(Boolean)
    .join(" ");
}

/** How many of the last steps stay in sight while an agent works. */
const RECENT_STEPS = 4;

/**
 * Splits the steps of a running turn into the ones to draw and the number behind "earlier steps".
 * `keepIds` stay whatever their age. A single earlier step takes the room of the line that would
 * hide it, so it is drawn instead.
 */
export function nablaLiveWorkView<Entry extends { readonly id: string }>(
  entries: ReadonlyArray<Entry>,
  keepIds: ReadonlyArray<string>,
): { readonly earlier: number; readonly shown: ReadonlyArray<Entry> } {
  const shown = entries.filter(
    (entry, index) => index >= entries.length - RECENT_STEPS || keepIds.includes(entry.id),
  );
  const earlier = entries.length - shown.length;
  return earlier > 1 ? { earlier, shown } : { earlier: 0, shown: entries };
}
