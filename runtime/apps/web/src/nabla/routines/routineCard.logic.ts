import {
  ProviderDriverKind,
  type OrchestrationV2ProjectedTurnItem,
  type OrchestrationV2TurnItem,
} from "@nabla-engine/contracts";
import { resolveEngineMcpToolId } from "@nabla-engine/shared/engineMcpToolPresentation";
import { compactDynamicToolOutput } from "@nabla-engine/shared/toolOutput";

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
  readonly task: string;
  readonly on: boolean;
  readonly running: boolean;
  /** When it starts next; null while it is off or waits for an event. */
  readonly next: Date | null;
  /** The chat of the run that goes on, or of the last one; null for a Routine that has none. */
  readonly threadId: string | null;
  readonly facts: ReadonlyArray<NablaRoutineFact>;
}

const MOST_FACTS = 12;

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
  const value = text(raw.text, 20_000);
  return title === "" || value === "" ? [] : [{ title, text: value }];
}

/** What Nabla says of a Routine; null while it has not read it, and where it has no such one. */
export function readNablaRoutine(input: unknown): NablaRoutineNow | null {
  if (!isRecord(input) || !isRecord(input.owner)) return null;
  const { owner } = input;
  const id = text(owner.id, 200);
  const name = text(input.name, 120);
  if (id === "" || name === "") return null;
  const driver = text(owner.driver, 200);
  const on = input.on === true;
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
    task: text(input.task, 20_000),
    on,
    running: input.running === true,
    next: on ? readDate(input.next) : null,
    threadId: text(input.threadId, 200) || null,
    facts: Array.isArray(input.facts) ? input.facts.slice(0, MOST_FACTS).flatMap(readFact) : [],
  };
}

const SAVES: ReadonlySet<string | null> = new Set(["nabla_routine_create", "nabla_routine_update"]);

/** The Routine a chat agent saved or changed with this call; undefined where Nabla has no card. */
export function savedRoutineOf(item: OrchestrationV2TurnItem): string | undefined {
  if (item.type !== "dynamic_tool" || item.status !== "completed") return undefined;
  if (!SAVES.has(resolveEngineMcpToolId(item.toolName))) return undefined;
  if (readNablaHost()?.routines == null) return undefined;
  const output = compactDynamicToolOutput(item.output);
  return output?.isError === true ? undefined : output?.routine?.id;
}

/**
 * The calls whose place in the chat a Routine's card takes. A Routine has one card: at the last call
 * that changed it, while the earlier ones stay tool lines.
 */
export function routineCardItems(
  rows: ReadonlyArray<Pick<OrchestrationV2ProjectedTurnItem, "item">>,
): ReadonlySet<OrchestrationV2TurnItem["id"]> {
  const last = new Map<string, OrchestrationV2TurnItem["id"]>();
  for (const { item } of rows) {
    const routineId = savedRoutineOf(item);
    if (routineId !== undefined) last.set(routineId, item.id);
  }
  return new Set(last.values());
}
