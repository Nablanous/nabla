// 상류 고지 — T3 Code (https://github.com/pingdotgg/t3code), MIT License, Copyright (c) 2026 T3 Tools Inc.
// Contains upstream 59fe770e, changed here. See NOTICE and THIRD_PARTY_LICENSES.md at the repository root.
import { type PullRequestRef, PullRequestReviewCommentDraft } from "@nabla-engine/contracts";
import * as Option from "effect/Option";
import * as Schema from "effect/Schema";
import { create } from "zustand";

import { randomUUID } from "../../lib/utils";

export type PendingReviewComment = PullRequestReviewCommentDraft & { readonly id: string };

// Content-derived ids can collide across comments, and a counter restarts below persisted ids.
// Comments are restored in id order, so each id starts with the time it was added.
export function nextPendingReviewCommentId(): string {
  return `pending-review-comment-${Date.now()}-${randomUUID()}`;
}

export function pullRequestReviewKey(reference: PullRequestRef): string {
  return JSON.stringify([
    reference.projectId,
    reference.host?.toLowerCase() ?? null,
    reference.repository.toLowerCase(),
    reference.number,
  ]);
}

interface PullRequestReviewStoreState {
  readonly drafts: Readonly<Record<string, ReadonlyArray<PendingReviewComment>>>;
  readonly summaries: Readonly<Record<string, string>>;
  readonly addComment: (key: string, comment: PendingReviewComment) => void;
  readonly removeComment: (key: string, commentId: string) => void;
  readonly removeComments: (key: string, commentIds: ReadonlyArray<string>) => void;
  readonly clear: (key: string) => void;
  readonly setSummary: (key: string, body: string) => void;
  readonly clearSummary: (key: string, submittedBody: string) => void;
}

const EMPTY: ReadonlyArray<PendingReviewComment> = [];

export const usePullRequestReviewStore = create<PullRequestReviewStoreState>()((set) => ({
  drafts: {},
  summaries: {},
  addComment: (key, comment) =>
    set((state) => ({
      drafts: { ...state.drafts, [key]: [...(state.drafts[key] ?? EMPTY), comment] },
    })),
  removeComment: (key, commentId) =>
    set((state) => {
      const remaining = (state.drafts[key] ?? EMPTY).filter((entry) => entry.id !== commentId);
      if (remaining.length > 0) return { drafts: { ...state.drafts, [key]: remaining } };
      const { [key]: _removed, ...rest } = state.drafts;
      return { drafts: rest };
    }),
  removeComments: (key, commentIds) =>
    set((state) => {
      const submitted = new Set(commentIds);
      const remaining = (state.drafts[key] ?? EMPTY).filter((entry) => !submitted.has(entry.id));
      if (remaining.length > 0) return { drafts: { ...state.drafts, [key]: remaining } };
      const { [key]: _removed, ...rest } = state.drafts;
      return { drafts: rest };
    }),
  clear: (key) =>
    set((state) => {
      const { [key]: _removed, ...rest } = state.drafts;
      return { drafts: rest };
    }),
  setSummary: (key, body) => set((state) => ({ summaries: { ...state.summaries, [key]: body } })),
  clearSummary: (key, submittedBody) =>
    set((state) => {
      // Keep summary edits made during submission; the textarea stays editable.
      if (state.summaries[key] !== submittedBody) return state;
      const { [key]: _removed, ...rest } = state.summaries;
      return { summaries: rest };
    }),
}));

// Each comment and summary has its own key, so windows never overwrite each other's drafts.
const COMMENT_KEY_PREFIX = "nabla-engine:pull-request-review-comment:v1:";
const SUMMARY_KEY_PREFIX = "nabla-engine:pull-request-review-summary:v1:";

const decodeStoredComment = Schema.decodeUnknownOption(
  Schema.fromJsonString(
    Schema.Struct({
      reviewKey: Schema.String,
      comment: Schema.Struct({ ...PullRequestReviewCommentDraft.fields, id: Schema.String }),
    }),
  ),
);

const browserStorage = typeof localStorage === "undefined" ? undefined : localStorage;

/** What storage held when this window last looked. */
const savedCommentIds = new Set<string>();
const savedSummaries = new Map<string, string>();

/** Full storage refuses a draft. It stays in memory, and the next change tries again. */
function save(name: string, value: string): boolean {
  try {
    if (value === "") browserStorage?.removeItem(name);
    else browserStorage?.setItem(name, value);
    return true;
  } catch {
    return false;
  }
}

/** Saves the summary typed here, and keeps text that another window saved in the meantime. */
function syncSummary(reviewKey: string): void {
  const name = `${SUMMARY_KEY_PREFIX}${reviewKey}`;
  const { summaries, setSummary } = usePullRequestReviewStore.getState();
  const typed = summaries[reviewKey] ?? "";
  const known = savedSummaries.get(reviewKey) ?? "";
  const stored = browserStorage?.getItem(name) ?? "";
  let summary = typed;
  if (typed === known) summary = stored;
  else if (stored !== known && stored !== typed) {
    summary = [stored, typed].filter(Boolean).join("\n\n");
  }
  if (summary !== stored) save(name, summary);
  savedSummaries.set(reviewKey, browserStorage?.getItem(name) ?? "");
  if (summary !== typed) setSummary(reviewKey, summary);
}

function saveDrafts({ drafts, summaries }: PullRequestReviewStoreState): void {
  const comments = new Map(
    Object.entries(drafts).flatMap(([reviewKey, entries]) =>
      entries.map((comment) => [comment.id, { reviewKey, comment }] as const),
    ),
  );
  for (const id of savedCommentIds) {
    if (comments.has(id)) continue;
    save(`${COMMENT_KEY_PREFIX}${id}`, "");
    savedCommentIds.delete(id);
  }
  for (const [id, draft] of comments) {
    if (savedCommentIds.has(id)) continue;
    if (save(`${COMMENT_KEY_PREFIX}${id}`, JSON.stringify(draft))) savedCommentIds.add(id);
  }
  for (const reviewKey of new Set([...savedSummaries.keys(), ...Object.keys(summaries)])) {
    if ((summaries[reviewKey] ?? "") !== (savedSummaries.get(reviewKey) ?? "")) {
      syncSummary(reviewKey);
    }
  }
}

/** Shows what storage holds under one key. */
function loadDraft(name: string): void {
  if (name.startsWith(SUMMARY_KEY_PREFIX)) syncSummary(name.slice(SUMMARY_KEY_PREFIX.length));
  if (!name.startsWith(COMMENT_KEY_PREFIX)) return;
  const id = name.slice(COMMENT_KEY_PREFIX.length);
  const { drafts, addComment, removeComment } = usePullRequestReviewStore.getState();
  const shownIn = Object.keys(drafts).find((key) => drafts[key]?.some((entry) => entry.id === id));
  const stored = Option.getOrUndefined(decodeStoredComment(browserStorage?.getItem(name)));
  if (stored !== undefined && shownIn === undefined) {
    savedCommentIds.add(id);
    addComment(stored.reviewKey, stored.comment);
  } else if (stored === undefined && shownIn !== undefined) {
    savedCommentIds.delete(id);
    removeComment(shownIn, id);
  }
}

const storedNames = Array.from(
  { length: browserStorage?.length ?? 0 },
  (_, index) => browserStorage?.key(index) ?? "",
);
for (const name of storedNames.toSorted()) loadDraft(name);
usePullRequestReviewStore.subscribe(saveDrafts);

// Another window can submit these drafts; a stale copy here could post them twice.
if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
  window.addEventListener("storage", ({ key }) => {
    if (key !== null) loadDraft(key);
  });
}

export function usePendingReviewComments(
  reference: PullRequestRef,
): ReadonlyArray<PendingReviewComment> {
  return usePullRequestReviewStore(
    (store) => store.drafts[pullRequestReviewKey(reference)] ?? EMPTY,
  );
}
