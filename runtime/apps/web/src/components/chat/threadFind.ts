import type { OrchestrationV2SearchThreadInput, RunId } from "@nabla-engine/contracts";
import {
  countThreadSearchOccurrences,
  findThreadSearchOccurrences,
} from "@nabla-engine/shared/threadSearch";

export type ThreadFindStart = NonNullable<OrchestrationV2SearchThreadInput["start"]>;
export type ThreadFindPositionReader = (
  query: string,
  caseSensitive?: boolean,
) => ThreadFindStart | undefined;

export interface ThreadFindMatch {
  readonly entryId: string;
  readonly runId: RunId | null;
  readonly occurrence: number;
}

export function findThreadFindOccurrences(
  text: string,
  query: string,
  caseSensitive = false,
): number[] {
  return findThreadSearchOccurrences(text, query, caseSensitive);
}

export function countThreadFindOccurrences(
  text: string,
  query: string,
  caseSensitive = false,
): number {
  return countThreadSearchOccurrences(text, query, caseSensitive);
}

function clampThreadFindIndex(index: number, total: number): number {
  if (total <= 0 || !Number.isFinite(index) || index < 0) return 0;
  return Math.min(Math.trunc(index), total - 1);
}

export function stepThreadFindIndex(index: number, total: number, delta: number): number {
  if (total <= 0) return 0;
  const clamped = clampThreadFindIndex(index, total);
  return (((clamped + delta) % total) + total) % total;
}

export function formatThreadFindCount(index: number, total: number): string {
  return total <= 0 ? "0/0" : `${clampThreadFindIndex(index, total) + 1}/${total}`;
}
