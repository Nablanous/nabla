import {
  isNablaInstanceId,
  PROVIDER_DISPLAY_NAMES,
  isNablaBuildToolName,
  type NablaEngineAgent,
  type OrchestrationV2ProviderTurn,
  type OrchestrationV2Run,
  type ProviderDriverKind,
  type ProviderInstanceId,
  type RunId,
  type RuntimeRequestId,
} from "@nabla-engine/contracts";
import { resolveEngineMcpToolId } from "@nabla-engine/shared/engineMcpToolPresentation";
import { isAllowedAgentModel } from "@nabla-engine/shared/model";
import {
  fileBasename,
  isWindowsAbsolutePath,
  stripSlashPrefixedWindowsDrive,
} from "@nabla-engine/shared/path";
import * as DateTime from "effect/DateTime";

import type { TimelineEntry } from "../session-logic";
import { unlistedModelLabel } from "./unlistedModel";

const CLAUDE_CODE_DISPLAY_NAME = "Claude Code";
const DEFAULT_ASSISTANT_NAME = "Nabla";

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/gu, "\\$&");
}

function humanizeDriver(driver: string): string {
  return driver
    .replace(/([a-z])([A-Z])/gu, "$1 $2")
    .replace(/[_-]+/gu, " ")
    .trim()
    .replace(/\b\w/gu, (char) => char.toUpperCase());
}

/** Whether the instance or listed agent is Nabla's built-in Del design assistant. */
export function isNablaDelAgent(
  instanceId: string | null | undefined,
  agent?: { readonly agentId: string; readonly builtIn: boolean } | null,
): boolean {
  if (instanceId === "nabla-del") return true;
  return agent?.builtIn === true && agent.agentId === "del";
}

/**
 * The model beside an answer's name: the one the turn `ran`, by the name its provider lists, null
 * when unknown. Nabla's name for an agent's model holds only while the agent still has that model.
 */
export function turnModelLabel(input: {
  readonly ran: string | null;
  readonly listedName: string | null;
  readonly driverKind: ProviderDriverKind | null;
  readonly agent: Pick<NablaEngineAgent, "allowedModels" | "modelLabel"> | null;
}): string | null {
  const { ran, listedName, driverKind, agent } = input;
  const named = agent?.modelLabel?.trim();
  if (agent && named && (ran === null || isAllowedAgentModel(agent.allowedModels, ran))) {
    return named;
  }
  return listedName || (ran ? unlistedModelLabel(ran, driverKind) : null);
}

/**
 * Resolves the bold display name shown on Nabla's visible assistant turn header: specialized agent
 * names (`Del`, custom agents), `Claude Code` for the default Claude instance, provider display
 * names (`Codex`, `Cursor`, `OpenCode`, ...), or `fallbackName`.
 */
export function formatNablaProviderName(input: {
  readonly instanceId: ProviderInstanceId | null | undefined;
  readonly driverKind: ProviderDriverKind | null | undefined;
  readonly registeredName: string | null | undefined;
  readonly nablaAgentName: string | null | undefined;
  readonly fallbackName?: string;
}): string {
  if (input.nablaAgentName?.trim()) return input.nablaAgentName.trim();
  const instanceId = input.instanceId ?? null;
  const driverKind = input.driverKind ?? null;
  const registered = input.registeredName?.trim() || null;

  if (driverKind === "claudeAgent") {
    if (
      (instanceId === null || instanceId === "claudeAgent") &&
      (registered === null || registered === "Claude")
    ) {
      return CLAUDE_CODE_DISPLAY_NAME;
    }
    return registered ?? CLAUDE_CODE_DISPLAY_NAME;
  }

  if (registered !== null) return registered;
  if (driverKind !== null) {
    return PROVIDER_DISPLAY_NAMES[driverKind] ?? humanizeDriver(driverKind);
  }
  if (instanceId !== null && !isNablaInstanceId(instanceId)) {
    const known = PROVIDER_DISPLAY_NAMES[instanceId as ProviderDriverKind];
    if (known) return known === "Claude" ? CLAUDE_CODE_DISPLAY_NAME : known;
  }
  return input.fallbackName?.trim() || DEFAULT_ASSISTANT_NAME;
}

const FILE_ACTION_PREFIX =
  /^(Read|Reading|Edit|Edited|Editing|Write|Wrote|Writing|Create|Created|Creating|Delete|Deleted|Deleting|View|Viewed|Viewing|Open|Opened|Opening|List|Listed|Listing|Search|Searched|Searching|Update|Updated|Updating|Inspect|Inspected|Inspecting)\s+/u;

/**
 * Compacts raw workspace-root paths in work log labels into short relative paths inside Nabla
 * (e.g. `Read C:/Users/.../proj/src/math.ts` -> `Read src/math.ts`).
 */
export function compactNablaWorkLabel(label: string, workspaceRoot: string | undefined): string {
  if (!label || !workspaceRoot) return label;
  const normalizedRoot = stripSlashPrefixedWindowsDrive(
    workspaceRoot.trim().replaceAll("\\", "/").replace(/\/+$/u, ""),
  );
  if (!normalizedRoot) return label;

  const caseInsensitive = isWindowsAbsolutePath(normalizedRoot);
  const rootParts = normalizedRoot.split("/").map(escapeRegExp);
  const rootWithSeparatorPattern = new RegExp(
    `/?${rootParts.join("[\\\\/]")}[\\\\/]([^\\s"'\`,)\\]]*)`,
    caseInsensitive ? "giu" : "gu",
  );

  let compacted = label.replace(rootWithSeparatorPattern, (_match, suffix: string) =>
    suffix.replaceAll("\\", "/"),
  );

  const bareRootPattern = new RegExp(
    `/?${rootParts.join("[\\\\/]")}(?=$|[\\s"'\`,)\\]:])`,
    caseInsensitive ? "giu" : "gu",
  );
  const workspaceName = fileBasename(normalizedRoot);
  if (workspaceName) {
    compacted = compacted.replace(bareRootPattern, workspaceName);

    // Strip redundant `<workspaceBasename>/` added by upstream `formatWorkspaceRelativePath`.
    const actionMatch = FILE_ACTION_PREFIX.exec(compacted);
    if (actionMatch) {
      const rest = compacted.slice(actionMatch[0].length);
      const basenamePrefix = new RegExp(
        `^${escapeRegExp(workspaceName)}[\\\\/](.+)`,
        caseInsensitive ? "iu" : "u",
      );
      const stripped = basenamePrefix.exec(rest);
      if (stripped?.[1]) {
        compacted = `${actionMatch[0]}${stripped[1].replaceAll("\\", "/")}`;
      }
    } else {
      const bareBasenamePrefix = new RegExp(
        `^${escapeRegExp(workspaceName)}[\\\\/](.+)`,
        caseInsensitive ? "iu" : "u",
      );
      const stripped = bareBasenamePrefix.exec(compacted);
      if (stripped?.[1]) {
        compacted = stripped[1].replaceAll("\\", "/");
      }
    }
  }

  return compacted;
}

/** Computes a settled run's elapsed duration in milliseconds, or null when unavailable. */
export function computeNablaRunDurationMs(
  run:
    | Pick<OrchestrationV2Run, "workStartedAt" | "startedAt" | "requestedAt" | "completedAt">
    | null
    | undefined,
): number | null {
  if (!run || run.completedAt === null) return null;
  const start = run.workStartedAt ?? run.startedAt ?? run.requestedAt;
  const durationMs = DateTime.toEpochMillis(run.completedAt) - DateTime.toEpochMillis(start);
  return Number.isFinite(durationMs) && durationMs > 0 ? durationMs : null;
}

/** Formats aggregated provider turn token usage in en-US for the TurnDetails popover. */
export function formatNablaTurnTokens(
  turns: ReadonlyArray<Pick<OrchestrationV2ProviderTurn, "tokenUsage" | "turnTokenUsage">>,
): string | null {
  let inputTokens = 0;
  let outputTokens = 0;
  let cachedTokens = 0;
  let hasInputOutput = false;
  let maxUsedTokens = 0;

  for (const turn of turns) {
    const turnUsage = turn.turnTokenUsage;
    const contextUsage = turn.tokenUsage;
    if (
      turnUsage &&
      (turnUsage.inputTokens !== undefined || turnUsage.outputTokens !== undefined)
    ) {
      hasInputOutput = true;
      inputTokens += turnUsage.inputTokens ?? 0;
      outputTokens += turnUsage.outputTokens ?? 0;
      cachedTokens += turnUsage.cachedInputTokens ?? 0;
    } else if (
      contextUsage &&
      (contextUsage.inputTokens !== undefined || contextUsage.outputTokens !== undefined)
    ) {
      hasInputOutput = true;
      inputTokens += contextUsage.inputTokens ?? 0;
      outputTokens += contextUsage.outputTokens ?? 0;
      cachedTokens += contextUsage.cachedInputTokens ?? 0;
    }
    if (contextUsage && contextUsage.usedTokens > maxUsedTokens) {
      maxUsedTokens = contextUsage.usedTokens;
    }
  }

  if (hasInputOutput) {
    const parts = [
      `${inputTokens.toLocaleString("en-US")} in`,
      `${outputTokens.toLocaleString("en-US")} out`,
    ];
    if (cachedTokens > 0) {
      parts.push(`${cachedTokens.toLocaleString("en-US")} cached`);
    }
    return parts.join(" · ");
  }

  if (maxUsedTokens > 0) {
    return `${maxUsedTokens.toLocaleString("en-US")} tokens`;
  }

  return null;
}

const turnItemOf = (entry: TimelineEntry) =>
  entry.kind === "work" ? entry.entry.projectedItem?.item : undefined;

/**
 * The timeline without two kinds of steps that tell a person nothing: Claude's look-up of a tool
 * before its first use, and a card that did not fit its limits. The agent reads why and sends that
 * one again, so it stands as failed only when its turn ends without another.
 */
export function withoutInnerSteps(
  entries: ReadonlyArray<TimelineEntry>,
  liveRunId: RunId | null,
): ReadonlyArray<TimelineEntry> {
  const sentLater = new Set<string>();
  const inner = new Set<TimelineEntry>();
  for (const entry of entries.toReversed()) {
    // A card that came up is an event of the chat; one that was refused is a step.
    const item = entry.kind === "event" ? entry.projectedItem.item : turnItemOf(entry);
    if (item?.type !== "dynamic_tool") continue;
    if (item.toolName === "ToolSearch") inner.add(entry);
    const tool = resolveEngineMcpToolId(item.toolName);
    if (!tool || !isNablaBuildToolName(tool)) continue;
    const card = `${item.runId} ${tool}`;
    const goesOn = item.runId === liveRunId || sentLater.has(card);
    if (item.status === "failed" && goesOn) inner.add(entry);
    sentLater.add(card);
  }
  return inner.size === 0 ? entries : entries.filter((entry) => !inner.has(entry));
}

/**
 * What asked the person stands once. A provider gives a request the native id of the step it is
 * about, and the timeline holds both. An allowed step stands as the step, whose line says what came
 * of it; a question stands as the request, whose row holds the answer. A permission that still
 * waits, and a request whose step is elsewhere, stay.
 */
export function withoutRepeatedRequests(
  entries: ReadonlyArray<TimelineEntry>,
  pending: ReadonlySet<RuntimeRequestId> | undefined,
): ReadonlyArray<TimelineEntry> {
  const steps = new Set<string>();
  const questions = new Set<string>();
  const answered = new Set<TimelineEntry>();
  for (const entry of entries) {
    const item = turnItemOf(entry);
    const nativeId = item?.nativeItemRef?.nativeId;
    if (!item || !nativeId) continue;
    if (item.type === "user_input_request") questions.add(nativeId);
    else if (item.type !== "approval_request") steps.add(nativeId);
    else if (item.completedAt !== null && !pending?.has(item.requestId)) answered.add(entry);
  }
  if (answered.size === 0 && questions.size === 0) return entries;
  return entries.filter((entry) => {
    const item = turnItemOf(entry);
    const nativeId = item?.nativeItemRef?.nativeId;
    if (!item || !nativeId || item.type === "user_input_request") return true;
    return answered.has(entry) ? !steps.has(nativeId) : !questions.has(nativeId);
  });
}
