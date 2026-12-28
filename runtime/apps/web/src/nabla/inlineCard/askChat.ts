import { useAtomValue } from "@effect/atom-react";
import { scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import {
  type EnvironmentId,
  MessageId,
  type OrchestrationV2RunStatus,
  type ThreadId,
} from "@nabla-engine/contracts";
import { use, useRef } from "react";

import { TimelineRowCtx } from "../../components/chat/timelineRowContext";
import { toastManager } from "../../components/ui/toast";
import { randomUUID } from "../../lib/utils";
import { environmentThreadDetails, threadEnvironment } from "../../state/threads";
import { useOrchestrationCommand } from "../../state/use-orchestration-command";
import { ASK_PREFIX } from "../builder/buildItem";
import type { NablaBuilder } from "../builder/builderHost";
import { useCapabilityThreadOpen } from "../builder/capabilityScope";
import { useHostSource } from "../builder/useHostSource";
import type { NablaComputer } from "../nablaComputers";
import type { CardAsk } from "./cardAnswers";
import { cardText } from "./inlineCard.logic";
import { useInlineCardCopy } from "./inlineCardCopy";

/** Requests a card's parts send to this chat's agent, such as to install the program a skill needs. */
interface AskChat {
  /** Sends the request now. The card it is on stays open. */
  readonly ask: (part: string, text: string) => void;
  /** The parts whose requests the agent hasn't finished. */
  readonly working: ReadonlySet<string>;
}

const AT_IT: ReadonlySet<OrchestrationV2RunStatus> = new Set([
  "preparing",
  "queued",
  "starting",
  "running",
  "waiting",
]);

/** One card's requests to its chat, whose ids name the part; null where nobody can send from here. */
function useAskChat(
  environmentId: EnvironmentId,
  threadId: ThreadId,
  cardId: string,
): AskChat | null {
  const { canOperateThread } = use(TimelineRowCtx);
  const open = useCapabilityThreadOpen(environmentId, threadId);
  const copy = useInlineCardCopy();
  const threadAtom = environmentThreadDetails.threadAtom(scopeThreadRef(environmentId, threadId));
  const thread = useAtomValue(threadAtom, (value) => value?.projection.thread);
  const prefix = `${ASK_PREFIX}${cardId}:`;
  // A string, so a change elsewhere in the thread doesn't render the card again.
  const parts = useAtomValue(threadAtom, (value) =>
    (value?.projection.runs ?? [])
      .filter(({ status, userMessageId }) => AT_IT.has(status) && userMessageId.startsWith(prefix))
      .map(({ userMessageId }) => userMessageId.slice(prefix.length).replace(/:[^:]*$/u, ""))
      .join("\n"),
  );
  const startTurn = useOrchestrationCommand(threadEnvironment.startTurn);
  // Two clicks can land before the first one's run does.
  const sending = useRef(new Set<string>());
  if (!canOperateThread || !open || !thread) return null;

  const send = async (part: string, text: string) => {
    if (sending.current.has(part)) return;
    sending.current.add(part);
    const result = await startTurn({
      environmentId,
      input: {
        threadId: thread.id,
        message: {
          messageId: MessageId.make(`${prefix}${part}:${randomUUID()}`),
          role: "user",
          text,
          attachments: [],
        },
        runtimeMode: thread.runtimeMode,
        interactionMode: thread.interactionMode,
        dispatchMode: "queue",
      },
    }).finally(() => sending.current.delete(part));
    if (result._tag === "Failure") toastManager.add({ type: "error", title: copy.askFailed });
  };
  return {
    ask: (part, text) => void send(part, text),
    working: new Set(parts.split("\n").filter(Boolean)),
  };
}

interface Part {
  readonly id: string;
  readonly title: string;
}

/** The agent a part is for. */
interface PartOf {
  readonly id: string;
  readonly name: string;
}

/** What a part that isn't ready asks the chat for, as the button it gets. */
export interface PartAsks {
  /** The programs the skills show how to use, by the skill's id; `here` is null until Nabla looked. */
  readonly programs: ReadonlyArray<{
    readonly id: string;
    readonly name: string;
    readonly here: boolean | null;
  }>;
  /** To install the program a skill shows how to use, while this computer doesn't have it. */
  readonly install: (skill: Part, who?: string) => CardAsk | undefined;
  /** To connect an app that failed to connect to an agent that exists. */
  readonly connect: (app: Part, agent: PartOf, problem: string) => CardAsk | undefined;
  /** To find something else for a part the agent can't use, on a card that is still `open` or not. */
  readonly replace: (
    part: Part,
    agent: PartOf,
    problem: string,
    open: boolean,
  ) => CardAsk | undefined;
}

/**
 * A part that isn't ready is no dead end: its button sends what it needs straight into this chat, in
 * the person's name. They read the first line; the rest tells the agent what Nabla knows.
 */
export function usePartAsks({
  builder,
  environmentId,
  threadId,
  cardId,
  skills,
  computer = null,
}: {
  readonly builder: NablaBuilder | null;
  readonly environmentId: EnvironmentId;
  readonly threadId: ThreadId;
  readonly cardId: string;
  readonly skills: ReadonlyArray<Part>;
  /** The person's other computer that the chat runs on, which they call by its name. */
  readonly computer?: NablaComputer | null;
}): PartAsks {
  const copy = useInlineCardCopy();
  const chat = useAskChat(environmentId, threadId, cardId);
  const known = skills.flatMap(({ id, title }) => {
    const name = builder?.knownTool?.(id, title)?.name;
    return name === undefined ? [] : [{ id, name }];
  });
  const looked = useHostSource(
    known.length > 0 ? builder?.tools?.(known.map(({ id }) => id)) : undefined,
  );
  const programs = known.map((program) => {
    const found = looked?.data?.find(({ id }) => id === program.id);
    return { ...program, here: found?.here ?? null, get: found?.get ?? "" };
  });
  const button = (
    part: string,
    label: string,
    working: string,
    lines: ReadonlyArray<string>,
  ): CardAsk | undefined =>
    chat === null
      ? undefined
      : {
          label,
          onAsk: () => chat.ask(part, lines.join("\n")),
          ...(chat.working.has(part) && { working }),
        };
  const named = (text: string) => cardText(text, copy.hidden);
  return {
    programs,
    install: ({ id }, who) => {
      const tool = programs.find((program) => program.id === id);
      return tool?.here === false
        ? button(id, copy.install, copy.installing, [
            copy.requests.install(tool.name, computer?.name),
            `${who ? named(who) : "This card"} needs it, and it isn't on this computer${computer ? ` (${computer.name})` : ""} yet. Its maker's way to get it: ${tool.get}`,
            "Run only that install. Leave signing in, keys and payments to me.",
            "The card sees by itself when it is there, so don't show the card again. Say in one sentence how it went.",
          ])
        : undefined;
    },
    connect: ({ id, title }, agent, problem) =>
      button(`${id}@${agent.id}`, copy.fix, copy.fixing, [
        copy.requests.connect(named(title), named(agent.name)),
        `It didn't connect: ${cardText(problem, "no reason given")}`,
        "Find out why and put it right. Then offer the app to the agent again as `build_capability` says, so I can press Connect.",
      ]),
    replace: ({ id, title }, agent, problem, open) =>
      button(`${id}@${agent.id}`, copy.fix, copy.fixing, [
        copy.requests.replace(named(title)),
        `${named(agent.name)} can't use it: ${cardText(problem, "no reason given")}`,
        open
          ? "The card is still open. If something fits, show a new card with it. If nothing does, say so in one sentence."
          : "If something fits, offer it to the agent as `build_capability` says. If nothing does, say so in one sentence.",
      ]),
  };
}
