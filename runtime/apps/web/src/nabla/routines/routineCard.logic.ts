import {
  ProviderDriverKind,
  type OrchestrationV2ProjectedTurnItem,
  type OrchestrationV2TurnItem,
} from "@nabla-engine/contracts";
import { resolveEngineMcpToolId } from "@nabla-engine/shared/engineMcpToolPresentation";
import { compactDynamicToolOutput } from "@nabla-engine/shared/toolOutput";

import { reviewText } from "../inlineCard/inlineCard.logic";
import type { InlineCardCopy } from "../inlineCard/inlineCardCopy";
import { readNablaHost } from "../native/host";

/** What the person reads before they let a Routine start by itself. */
export interface NablaRoutineFact {
  readonly title: string;
  readonly text: string;
}

/** A Routine an agent saved from the chat, as Nabla has it now (interface 6, `routines`). */
export interface NablaRoutineNow {
  readonly name: string;
  /** Who does the work: an agent, or a saved team. */
  readonly owner: {
    readonly kind: "agent" | "team";
    readonly id: string;
    readonly name: string;
    readonly driverKind: ProviderDriverKind | null;
  };
  /** When it starts, in words. */
  readonly when: string;
  /** What it may do, in words. */
  readonly permission: string;
  readonly condition?: string;
  readonly sends?: string;
  readonly task: string;
  readonly on: boolean;
  readonly turnedOff: {
    readonly by: string;
    readonly reason: string;
    readonly changed?: boolean;
  } | null;
  readonly running: boolean;
  /** When it starts next; null while it is off or waits for an event. */
  readonly next: Date | null;
  /** The chat of the run that goes on, or of the last one; null for a Routine that has none. */
  readonly threadId: string | null;
  readonly facts: ReadonlyArray<NablaRoutineFact>;
}

const MOST_FACTS = 15;

type Raw = { readonly [key: string]: unknown };
const isRecord = (value: unknown): value is Raw =>
  typeof value === "object" && value !== null && !Array.isArray(value);
const text = (value: unknown, most: number) =>
  typeof value === "string" ? value.trim().slice(0, most) : "";

function readDate(value: unknown): Date | null {
  const at = typeof value === "string" ? Date.parse(value) : Number.NaN;
  return Number.isNaN(at) ? null : new Date(at);
}

function readFact(raw: unknown): ReadonlyArray<NablaRoutineFact> {
  if (!isRecord(raw)) return [];
  const title = text(raw.title, 40);
  // The server accepts 65,536 code points of fixed input, up to two UTF-16 units each.
  const value =
    title === "Fixed text" && typeof raw.text === "string"
      ? raw.text.slice(0, 2 * 65_536)
      : text(raw.text, 20_000);
  return title === "" || value === "" ? [] : [{ title, text: value }];
}

/** What Nabla says of a Routine; null while it has not read it, and where it has no such one. */
export function readNablaRoutine(
  input: unknown,
  hidden = "Content hidden",
): NablaRoutineNow | null {
  if (!isRecord(input) || !isRecord(input.owner)) return null;
  const { owner } = input;
  const id = text(owner.id, 200);
  const name = text(input.name, 120);
  if (id === "" || name === "") return null;
  const driver = text(owner.driver, 200);
  const on = input.on === true;
  const off = !on && isRecord(input.turnedOff) ? input.turnedOff : null;
  const turnedOff =
    off && typeof off.by === "string" && off.by.trim() && typeof off.reason === "string"
      ? {
          by: reviewText(off.by.trim(), hidden).slice(0, 120),
          ...(off.changed === true && { changed: true }),
          reason: Array.from(reviewText(off.reason.trim(), hidden)).slice(0, 200).join(""),
        }
      : null;
  return {
    name,
    owner: {
      kind: owner.kind === "team" ? "team" : "agent",
      id,
      name: text(owner.name, 120) || id,
      driverKind: driver === "" ? null : ProviderDriverKind.make(driver),
    },
    when: text(input.when, 200),
    permission: text(input.permission, 40),
    ...(typeof input.condition === "string" && { condition: reviewText(input.condition, hidden) }),
    ...(typeof input.sends === "string" && { sends: reviewText(input.sends, hidden) }),
    task: text(input.task, 20_000),
    on,
    turnedOff,
    running: input.running === true,
    next: on ? readDate(input.next) : null,
    threadId: text(input.threadId, 200) || null,
    facts: Array.isArray(input.facts) ? input.facts.slice(0, MOST_FACTS).flatMap(readFact) : [],
  };
}

type FieldKey = keyof InlineCardCopy["routine"]["setup"]["fields"];
export interface SetupField {
  readonly key: FieldKey;
  readonly before: string | null;
  readonly after: string | null;
  readonly raised: boolean;
}

export type SetupKey = "permission" | "time_limit";
export interface SetupOption {
  readonly value: string | number;
  readonly label: string;
}
export interface SetupChoice {
  readonly value: string | number;
  readonly options: readonly SetupOption[];
}
type SetupChoices = Partial<Record<SetupKey, SetupChoice>>;

// Only the host may label choices. The current label must agree with the reviewed field.
function readChoices(raw: unknown, fields: readonly SetupField[], hidden: string) {
  if (raw === undefined || raw === null) return null;
  if (!isRecord(raw) || !Object.keys(raw).length) return undefined;
  const choices: SetupChoices = {};
  for (const [key, choice] of Object.entries(raw)) {
    if (key !== "permission" && key !== "time_limit") return undefined;
    if (!isRecord(choice) || !Array.isArray(choice.options)) return undefined;
    // Full access is never picked here. The agent may have asked for a time outside Nabla's own.
    const allowed = (value: unknown) =>
      key === "permission"
        ? value === "plan" || value === "ask" || value === "edits" || value === "auto"
        : Number.isSafeInteger(value) && Number(value) > 0;
    const options: SetupOption[] = [];
    for (const option of choice.options) {
      if (!isRecord(option)) return undefined;
      const { value, label } = option;
      if (
        (typeof value !== "string" && typeof value !== "number") ||
        !allowed(value) ||
        typeof label !== "string" ||
        !label.trim() ||
        label !== text(label, 40) ||
        label !== reviewText(label, hidden) ||
        /[\r\n]/.test(label) ||
        options.some((o) => o.value === value || o.label === label)
      )
        return undefined;
      options.push({ value, label });
    }
    const current = options.find((o) => o.value === choice.value);
    if (!current || current.label !== fields.find((f) => f.key === key)?.after) return undefined;
    choices[key] = { value: current.value, options };
  }
  return choices;
}

export interface PendingSetup {
  readonly state: "pending";
  readonly routine: NablaRoutineNow;
  readonly fields: ReadonlyArray<SetupField>;
  readonly choices: SetupChoices | null;
  readonly create: boolean;
  readonly turnsOn: boolean;
  readonly revision: number;
  readonly redacted: boolean;
  readonly warnings: ReadonlyArray<string>;
  readonly problem: string | null;
}

type Setup =
  | PendingSetup
  | { readonly state: "applied" | "declined" | "replaced" | "expired" | "local" | "failed" };

/** An incomplete review must never lead to a decision. */
export function readRoutineSetup(
  value: unknown,
  labels: Record<FieldKey, string>,
  hidden: string,
): Setup | null {
  if (!isRecord(value)) return null;
  const { state, fields, create, turnsOn, problem } = value;
  switch (state) {
    case "applied":
    case "declined":
    case "replaced":
    case "expired":
    case "local":
    case "failed":
      return { state };
    case "pending":
      break;
    default:
      return null;
  }
  const routine = readNablaRoutine(value.routine, hidden);
  if (
    !routine ||
    !routine.task ||
    !Array.isArray(fields) ||
    typeof create !== "boolean" ||
    typeof turnsOn !== "boolean" ||
    (problem !== null && (typeof problem !== "string" || !problem.trim()))
  )
    return null;
  // Review both sides before folding or shortening anything. The original display stays with the host.
  let redacted = false;
  const show = (raw: string) => {
    const shown = reviewText(raw, hidden);
    if (shown !== raw) redacted = true;
    return shown;
  };
  const checked: SetupField[] = [];
  const keys = new Set<string>();
  for (const field of fields) {
    if (!isRecord(field)) return null;
    const { key, before, after, raised } = field;
    if (
      typeof key !== "string" ||
      !Object.hasOwn(labels, key) ||
      keys.has(key) ||
      (before !== null && (create || typeof before !== "string" || !before.trim())) ||
      (after !== null && (typeof after !== "string" || !after.trim())) ||
      (before === null && after === null) ||
      typeof raised !== "boolean"
    )
      return null;
    keys.add(key);
    checked.push({
      key: key as FieldKey,
      before: before === null ? null : show(before),
      after: after === null ? null : show(after),
      raised,
    });
  }
  if (
    !["task", "permission", "schedule", "time_limit"].every((key) =>
      checked.some((f) => f.key === key && f.after),
    )
  )
    return null;
  const choices = readChoices(value.choices, checked, hidden);
  if (choices === undefined) return null;
  const revision =
    typeof value.revision === "number" && Number.isSafeInteger(value.revision) ? value.revision : 0;
  const header = {
    ...routine,
    name: show(routine.name),
    owner: { ...routine.owner, name: show(routine.owner.name) },
    when: show(routine.when),
    task: show(routine.task),
  };
  return {
    state,
    routine: header,
    fields: checked,
    choices,
    create,
    turnsOn,
    problem: problem && show(problem),
    warnings: Array.isArray(value.warnings)
      ? value.warnings.flatMap((line) =>
          typeof line === "string" && line.trim() ? [reviewText(line, hidden)] : [],
        )
      : [],
    revision,
    redacted,
  };
}

/** Allows more, with no earlier value to show beside it. A row of several marks that on the value itself. */
export const raisedAlone = ({ create }: PendingSetup, { raised, before, after }: SetupField) =>
  raised && (create || before === after);

const ACTIVATION_FIELDS: ReadonlySet<FieldKey> = new Set([
  "schedule",
  "permission",
  "time_limit",
  "web",
  "webhook",
  "condition",
  "sends",
  "project",
]);

export function visibleSetupFields(setup: PendingSetup, editable = false) {
  const permission = setup.fields.find(({ key }) => key === "permission")?.after;
  const edits = permission === "Auto-accept edits" || permission === "Auto";
  const newCondition = setup.fields.some(({ key, raised }) => key === "condition" && raised);
  return setup.fields
    .filter(({ key, before, after, raised }) => {
      if (key === "fixed_text" || key === "equals") return false;
      if (key === "sends" && newCondition) return true;
      if (editable && (key === "permission" || key === "time_limit") && setup.choices?.[key])
        return true;
      if (raised || (!setup.create && before !== after)) return true;
      if (!setup.create && !setup.turnsOn) return false;
      return ACTIVATION_FIELDS.has(key) || (key === "worktree" && edits);
    })
    .map(previewChange);
}

// Leave the full values for the name dialog. Work in code points so a cut never splits a pair.
function previewChange(field: SetupField): SetupField {
  const { before, after } = field;
  if (field.key !== "task" || !before || !after || before === after) return field;
  const left = Array.from(before);
  const right = Array.from(after);
  let common = 0;
  while (common < left.length && left[common] === right[common]) common++;
  if (common < 20) return field;
  const tail = (text: string[]) => "…" + text.slice(common - 6).join("");
  return { ...field, before: tail(left), after: tail(right) };
}

const SAVES: ReadonlySet<string | null> = new Set(["nabla_routine_create", "nabla_routine_update"]);

export interface RoutineCardRef {
  readonly routineId: string;
  readonly request?: { readonly id: string; readonly threadId: string };
}

/** A tool answer only locates a card. Never take the review or its state from the agent. */
export function routineCardOf(item: OrchestrationV2TurnItem): RoutineCardRef | undefined {
  if (item.type !== "dynamic_tool" || item.status !== "completed") return undefined;
  if (!SAVES.has(resolveEngineMcpToolId(item.toolName))) return undefined;
  if (readNablaHost()?.routines == null) return undefined;
  const output = compactDynamicToolOutput(item.output);
  if (output?.isError === true) return undefined;
  if (output?.request) {
    const { id, routineId } = output.request;
    if (
      output.routine ||
      !/^sur_[0-9a-f]{32}$/.test(id) ||
      !/^[a-z][a-z0-9_-]{0,63}$/.test(routineId)
    )
      return undefined;
    return { routineId, request: { id, threadId: item.threadId } };
  }
  return output?.routine ? { routineId: output.routine.id } : undefined;
}

export function savedRoutineOf(item: OrchestrationV2TurnItem): string | undefined {
  return routineCardOf(item)?.routineId;
}

export interface RoutineCardRow extends RoutineCardRef {
  readonly create: boolean;
}

/**
 * Keep each request at its first mention. Another tool answer cannot vouch for its replacement.
 * A saved Routine still follows the latest save unless a request has taken its place.
 * Only then group the remaining rows by run, using the first remaining item's place.
 */
export function routineCardItems(
  rows: ReadonlyArray<Pick<OrchestrationV2ProjectedTurnItem, "item">>,
  grouped: Set<OrchestrationV2TurnItem["id"]> = new Set(),
): ReadonlyMap<OrchestrationV2TurnItem["id"], ReadonlyArray<RoutineCardRow>> {
  type ItemId = OrchestrationV2TurnItem["id"];
  const saved = new Map<string, ItemId>();
  const requests = new Set<string>();
  const cards = new Map<ItemId, { runId: OrchestrationV2TurnItem["runId"]; row: RoutineCardRow }>();
  for (const { item } of rows) {
    if (item.type !== "dynamic_tool") continue;
    const card = routineCardOf(item);
    if (!card) continue;
    const { routineId, request } = card;
    if (request && requests.has(request.id)) continue;
    const previous = saved.get(routineId);
    // A repeated save in this answer already follows the live value. Keep its first position.
    if (previous && !request && item.runId && cards.get(previous)?.runId === item.runId) continue;
    if (previous) cards.delete(previous);
    if (request) {
      requests.add(request.id);
      saved.delete(routineId);
    } else {
      saved.set(routineId, item.id);
    }
    const create = resolveEngineMcpToolId(item.toolName) === "nabla_routine_create";
    cards.set(item.id, { runId: item.runId, row: { ...card, create } });
  }
  const groups = new Map<ItemId, RoutineCardRow[]>();
  const runs = new Map<string, RoutineCardRow[]>();
  for (const [id, { runId, row }] of cards) {
    const group = runId && runs.get(runId);
    if (group) {
      // Only these calls are represented by another event. Superseded calls stay in the work log.
      grouped.add(id);
      group.push(row);
    } else {
      const first = [row];
      groups.set(id, first);
      if (runId) runs.set(runId, first);
    }
  }
  return groups;
}
