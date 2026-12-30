import { useAtomValue } from "@effect/atom-react";
import { scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import {
  isAtomCommandInterrupted,
  squashAtomCommandFailure,
} from "@nabla-engine/client-runtime/state/runtime";
import {
  MessageId,
  type NablaAgentRegistration,
  type OrchestrationV2ProjectedTurnItem,
  type RuntimeMode,
} from "@nabla-engine/contracts";
import { Atom } from "effect/reactivity";
import { use } from "react";

import { TimelineRowCtx } from "../../components/chat/timelineRowContext";
import { randomUUID } from "../../lib/utils";
import { appAtomRegistry } from "../../rpc/atomRegistry";
import { environmentThreadDetails, threadEnvironment } from "../../state/threads";
import { useOrchestrationCommand } from "../../state/use-orchestration-command";
import { waitForAtomValue } from "../../state/waitForAtomValue";
import type { NablaComputer } from "../nablaComputers";
import { answerTo, outcomeText, replyPrefix } from "./buildCard.logic";
import type { NablaBuilder } from "./builderHost";
import { buildToolOf } from "./buildItem";
import { useChatNabla } from "./chatNabla";
import type { SwarmEdits } from "./swarmCard.logic";

export interface AgentReview {
  readonly model?: string;
  readonly effort?: string | null;
  readonly runtimeMode?: RuntimeMode;
  readonly selected?: ReadonlyMap<string, boolean>;
  readonly receipt?: NablaAgentRegistration;
  readonly connecting?: { readonly appId: string; readonly controller: AbortController } | null;
  readonly failure?: {
    readonly key: string;
    readonly message: string;
    /** 거절한 쪽이 말한 까닭. 답을 못 받은 실패에는 없다. */
    readonly reason?: string | undefined;
  } | null;
}

export interface BuildCardState {
  readonly reviews: ReadonlyMap<string, AgentReview>;
  readonly review: (id: string, patch: Partial<AgentReview>) => void;
  readonly saved: ReadonlySet<string>;
  /** The card's own reply to the agent, once the person gave it here. */
  readonly reply: string | null;
  /** A reply in flight can still fail. */
  readonly answered: boolean;
  /** 대기열에서 취소된 이 카드의 마지막 답장. */
  readonly cancelledReply: string | undefined;
  /** Whether the card still waits for the person, and this person may answer it here. */
  readonly open: boolean;
  /** Opens a plan again that a later message closed, where it can be pressed. */
  readonly reopen: (() => void) | undefined;
  /** Nabla, when it can build for this chat: on this computer, or on another one it can ask. */
  readonly builder: NablaBuilder | null;
  /** The person's other computer that the chat runs on and `builder` saves to. Null for this one. */
  readonly computer: NablaComputer | null;
  /** Whether what the person approved is being saved. */
  readonly busy: boolean;
  readonly problem: BuildProblem | null;
  /** What the person picked on the card; null until they touch it. */
  readonly picked: ReadonlySet<string> | null;
  readonly pick: (picked: ReadonlySet<string>) => void;
  /** What the person changed in a swarm's plan. */
  readonly edits: SwarmEdits;
  readonly edit: (patch: Partial<SwarmEdits>) => void;
  /** Replies to the agent, which closes the card. */
  readonly answer: (text: string) => void;
  /** Sends the reply again, when that is what failed. */
  readonly resend: (() => void) | undefined;
  /** 다음 결정을 기다리면 null을 받는다. 수락된 답장만 메시지 ID를 돌려준다. */
  readonly save: (
    approved: () => Promise<string | null>,
    part?: StructurePart,
  ) => Promise<MessageId | undefined>;
  readonly activePart: StructurePart | undefined;
  /** Leaves out a save that already went through, so a second try starts at the one that failed. */
  readonly once: (key: string, save: () => Promise<void>) => Promise<void>;
}

/** What went wrong: one line for the person, then the whole reason. */
export interface BuildProblem {
  readonly title: string;
  readonly detail: string;
  /** Nabla on the chat's computer wasn't reached. `detail` says why, in one line for the person. */
  readonly unreached?: boolean;
  /** The reply that wasn't sent; otherwise a save failed. */
  readonly unsent?: string;
}

type StructurePart = "team" | "workflow";

interface CardProgress {
  readonly activePart: StructurePart | undefined;
  readonly reviews: ReadonlyMap<string, AgentReview>;
  readonly picked: ReadonlySet<string> | null;
  readonly edits: SwarmEdits;
  readonly saving: boolean;
  /** The reply on its way into the chat. */
  readonly sending: string | null;
  readonly accepted?: MessageId;
  /** The message after which the person opened the card again. A later one closes it once more. */
  readonly reopenedAfter?: MessageId;
  readonly problem: BuildProblem | null;
  readonly saved: ReadonlySet<string>;
}

const UNTOUCHED: CardProgress = {
  activePart: undefined,
  picked: null,
  edits: {},
  reviews: new Map(),
  saving: false,
  sending: null,
  problem: null,
  saved: new Set(),
};

// The timeline unmounts a card that scrolls away, and what the person approved goes on without it.
export const cardProgressAtom = Atom.family((_itemId: string) =>
  Atom.make(UNTOUCHED).pipe(Atom.keepAlive),
);

/** The full reason a request gave, in words the person can read; empty when it gave none. */
export const reasonOf = (error: unknown) =>
  error instanceof Error && typeof error.cause === "string" ? error.cause : "";

/** Nabla on the chat's computer never heard of the press, so nothing there happened. */
export const isUnreached = (error: unknown) => error instanceof Error && "unreached" in error;

/** A problem in one line. Only the person can do something about a computer that wasn't reached. */
export const problemLine = ({ title, detail, unreached }: BuildProblem) =>
  unreached ? `${title}: ${detail}` : title;

const asError = (problem: unknown) =>
  problem instanceof Error && problem.message.length > 0
    ? problem
    : new Error("Nabla couldn't do that.");

export function useBuildCard(row: OrchestrationV2ProjectedTurnItem): BuildCardState {
  const ctx = use(TimelineRowCtx);
  const environmentId = ctx.activeThreadEnvironmentId;
  const threadRef = scopeThreadRef(environmentId, row.item.threadId);
  const rowsAtom = environmentThreadDetails.visibleTurnItemsAtom(threadRef);
  const answered = useAtomValue(rowsAtom, (rows) => answerTo(rows, row).reply);
  const closedBy = useAtomValue(rowsAtom, (rows) => answerTo(rows, row).closedBy);
  // The timeline leaves out a message that waits for the agent to finish.
  const queued = useAtomValue(
    environmentThreadDetails.queueWorkflowAtom(threadRef),
    (queue) =>
      queue?.queuedRuns.find(({ messageId }) => messageId.startsWith(replyPrefix(row.item.id)))
        ?.text,
  );
  const thread = useAtomValue(
    environmentThreadDetails.threadAtom(threadRef),
    (value) => value?.projection.thread,
  );
  const cancelledReply = useAtomValue(environmentThreadDetails.threadAtom(threadRef), (value) => {
    const prefix = replyPrefix(row.item.id);
    const last = value?.projection.runs.findLast((run) => run.userMessageId.startsWith(prefix));
    return last?.status === "cancelled" ? last.userMessageId : undefined;
  });
  const startTurn = useOrchestrationCommand(threadEnvironment.startTurn, { reportFailure: false });

  const progressAtom = cardProgressAtom(
    JSON.stringify([environmentId, row.item.threadId, row.item.id]),
  );
  const {
    picked,
    edits,
    saving,
    sending,
    accepted,
    reopenedAfter,
    problem,
    saved,
    reviews,
    activePart,
  } = useAtomValue(progressAtom);
  const progress = () => appAtomRegistry.get(progressAtom);
  const update = (change: Partial<CardProgress>) =>
    appAtomRegistry.set(progressAtom, { ...progress(), ...change });
  // Two clicks can land before a render.
  const idle = () => !progress().saving && progress().sending === null;

  const send = async (text: string) => {
    if (thread === undefined) return;
    const messageId = MessageId.make(`${replyPrefix(row.item.id)}${randomUUID()}`);
    update({ saving: false, sending: text, problem: null });
    const result = await startTurn({
      environmentId,
      input: {
        threadId: thread.id,
        message: {
          messageId,
          role: "user",
          text,
          attachments: [],
        },
        runtimeMode: thread.runtimeMode,
        interactionMode: thread.interactionMode,
        dispatchMode: "queue",
      },
    });
    if (result._tag === "Success") {
      const { sequence: sent = 0 } = result.value;
      // The message can come after the command's own result.
      await waitForAtomValue({
        registry: appAtomRegistry,
        atom: environmentThreadDetails.sequenceAtom(threadRef),
        predicate: (applied) => applied >= sent,
        timeoutMs: 5_000,
      });
    } else if (!isAtomCommandInterrupted(result)) {
      const { message } = asError(squashAtomCommandFailure(result));
      update({ problem: { title: "Couldn't send your answer", detail: message, unsent: text } });
    }
    update({ sending: null, ...(result._tag === "Success" ? { accepted: messageId } : {}) });
    return result._tag === "Success" ? messageId : undefined;
  };
  const answer = (text: string) => {
    if (idle()) void send(text);
  };

  const reply = answered ?? queued ?? sending;
  const unsent = problem?.unsent;
  const { builder, computer } = useChatNabla(environmentId);
  const delivered = accepted !== undefined && accepted !== cancelledReply;
  const waits =
    !delivered &&
    reply === null &&
    thread !== undefined &&
    !thread.delegatedFrom &&
    !thread.linkOrigin &&
    thread.lineage.relationshipToParent !== "subagent" &&
    row.visibility === "local" &&
    ctx.canOperateThread;
  const closed = closedBy !== undefined && closedBy !== reopenedAfter;
  // A question was answered by the message that closed it, so only a plan opens again.
  const reopens =
    waits && closed && builder !== null && buildToolOf(row.item) !== "nabla_build_ask";
  return {
    reply,
    answered: delivered || answered !== undefined || queued !== undefined,
    cancelledReply,
    open: waits && !closed,
    reopen: reopens ? () => update({ reopenedAfter: closedBy }) : undefined,
    builder,
    computer,
    busy: saving,
    activePart,
    problem,
    picked,
    saved,
    reviews,
    review: (id, patch) => {
      const current = progress().reviews;
      update({ reviews: new Map(current).set(id, { ...current.get(id), ...patch }) });
    },
    pick: (next) => update({ picked: next, problem: null }),
    edits,
    edit: (patch) => update({ edits: { ...progress().edits, ...patch }, problem: null }),
    answer,
    resend: unsent === undefined ? undefined : () => answer(unsent),
    save: async (approved, part) => {
      if (!idle()) return;
      update({ saving: true, problem: null, activePart: part });
      return approved().then(
        (text) => {
          if (text === null) {
            update({ saving: false });
            return;
          }
          return send(text);
        },
        (error: unknown) => {
          const { message } = asError(error);
          const detail = reasonOf(error);
          const unreached = isUnreached(error);
          // Nabla refused it for the same reason again, so the agent has to change its plan.
          if (!part && !unreached && detail !== "" && detail === problem?.detail) {
            const completed = [...progress().saved].join(", ") || "nothing";
            return send(outcomeText([], [message], [detail, `Saved before that: ${completed}`]));
          }
          update({ saving: false, problem: { title: message, detail, unreached } });
          return;
        },
      );
    },
    once: async (key, save) => {
      if (progress().saved.has(key)) return;
      await save();
      update({ saved: new Set([...progress().saved, key]) });
    },
  };
}
