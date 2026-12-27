import type { ProviderApprovalOption, ProviderRequestKind } from "@nabla-engine/contracts";

/** Antigravity's card says the same, where the engine keeps the answer (`antigravityApproval.ts`). */
export const ALLOW_ALL_COMMANDS = "Allow all commands in this chat";

const answers = (always: string): ReadonlyArray<ProviderApprovalOption> => [
  { decision: "accept", label: "Allow once" },
  { decision: "acceptForSession", label: always },
  { decision: "decline", label: "Deny" },
];

const ANSWERS: Partial<Record<ProviderRequestKind, ReadonlyArray<ProviderApprovalOption>>> = {
  command: answers(ALLOW_ALL_COMMANDS),
  "file-change": answers("Allow all edits in this chat"),
};

/**
 * The answers to an ask of Codex, or undefined for the ones every ask has. "Always" covers more
 * here than the command it stands under: every later one of the chat, until its access changes.
 */
export const codexApprovalOptions = (
  kind: ProviderRequestKind,
): ReadonlyArray<ProviderApprovalOption> | undefined => ANSWERS[kind];
