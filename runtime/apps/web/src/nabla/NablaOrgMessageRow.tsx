import { scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import type { HandoffTimelineRun } from "@nabla-engine/client-runtime/handoff";
import { type EnvironmentId, type RunId, type ScopedThreadRef } from "@nabla-engine/contracts";
import { ArrowRightIcon, BotIcon } from "lucide-react";
import { use, useState, type ReactNode } from "react";

import { findRevealRef } from "../components/chat/markdownFindContext";
import { markdownPlainText } from "../components/chat/timelineMinimapItems";
import { MessageAuthorHeading } from "../components/chat/TimelineRowParts";
import { TimelineRowCtx, type TimelineRow } from "../components/chat/timelineRowContext";
import { InlineButton } from "../components/ui/button";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../components/ui/tooltip";
import { useQuietThreadShell } from "../state/entities";
import { formatChatTimestampTooltip, formatDayAwareTimestamp } from "../timestampFormat";
import { AssistantFace } from "./AgentFace";
import { useNablaEmbedded } from "./nablaEmbedded";
import {
  type NablaOrgMessage,
  type NablaOrgMessagePerson,
  nablaOrgMessageFirstLine,
  useNablaOrgMessage,
} from "./nablaOrgMessages";
import { useNablaTeamSession } from "./nablaOrgs";
import { NablaTurnAuthorAvatar, useNablaTurnAuthor } from "./NablaTurnAuthorHeader";
import { NablaWorkChevron, NablaWorkRow } from "./NablaWorkLine";
import {
  assistantNameFrom,
  orgMessageAssistant,
  orgMessageSession,
  orgMessageThread,
  type ReceivedOrgMessage,
  type ReceivedOrgNotice,
  receivedOrgMessageOf,
  type SentOrgMessage,
} from "./orgMessage.logic";
import "./nablaTimeline.css";

type MessageRow = Extract<TimelineRow, { kind: "message" }>;

const FACE = 20;

/** Who stands at one end of a message. */
interface MailEnd {
  readonly name: string;
  readonly face: ReactNode;
  /** The chat it sits in, where that is a chat of this computer. */
  readonly chat: ScopedThreadRef | null;
}

/** A person's initials, as the organization region draws them. */
function Initials({ children }: { readonly children: string }) {
  return (
    <span aria-hidden data-nabla-mail-person="">
      {children}
    </span>
  );
}

/**
 * The agent at one end: the one its chat runs, or the lead of the team that works there. Another
 * person's agent goes by both names; one whose chat is elsewhere goes by what the message calls it.
 * An assistant such as Claude Duet has no chat here, only its own name and face.
 */
function useAgentEnd(input: {
  readonly environmentId: EnvironmentId;
  readonly address: string | null;
  readonly runs?: ReadonlyArray<HandoffTimelineRun>;
  readonly runId?: RunId | null;
  readonly called?: string | null;
  /** Whose agent it is, when it is not the reader's own. */
  readonly owner?: NablaOrgMessagePerson | null;
}): MailEnd {
  const threadId = orgMessageThread(input.address);
  const threadRef = threadId === null ? null : scopeThreadRef(input.environmentId, threadId);
  const chat = useQuietThreadShell(threadRef) === null ? null : threadRef;
  const session = useNablaTeamSession(orgMessageSession(input.address));
  const author = useNablaTurnAuthor(
    chat,
    input.runs ?? [],
    input.runId,
    input.called ?? session?.agent.name ?? "Another agent",
  );
  const assistant = orgMessageAssistant(input.address);
  if (assistant !== null) {
    const called = input.called ?? assistantNameFrom(assistant);
    return {
      name: called,
      face: <AssistantFace address={assistant} name={called} size={FACE} />,
      chat: null,
    };
  }
  const owner = input.owner ?? session?.person ?? null;
  const name = author.name;
  return {
    name: owner === null ? name : `${owner.name}'s ${name}`,
    face:
      chat !== null ? (
        <NablaTurnAuthorAvatar author={author} size={FACE} />
      ) : owner !== null ? (
        <Initials>{owner.initials}</Initials>
      ) : (
        <BotIcon aria-hidden className="size-4 text-muted-foreground" />
      ),
    chat,
  };
}

/** The person who wrote a message, whom only Nabla's list names. */
const personEnd = (listed: NablaOrgMessage | null): MailEnd => ({
  name: listed === null ? "A member" : listed.you ? "You" : listed.person.name,
  face: <Initials>{listed?.person.initials ?? ""}</Initials>,
  chat: null,
});

/**
 * A message between two agents: one line in the metrics of the steps around it, which says who wrote
 * to whom and how the message starts, and opens to all of it.
 */
function MailLine(props: {
  readonly kind: "agent" | "person" | "sent";
  readonly from: MailEnd;
  readonly to: MailEnd;
  readonly words: string;
  readonly end: ReactNode;
  /** Why it did not go straight through, in Nabla's words. */
  readonly note?: string;
  /** All of what the agent was given to read. */
  readonly read?: string;
  /** The words as the chat draws a message; without it they stand as they were written. */
  readonly children?: ReactNode;
}) {
  const { from, to, words } = props;
  const ctx = use(TimelineRowCtx);
  const [open, setOpen] = useState(false);
  const [showRead, setShowRead] = useState(false);
  const revealRef = findRevealRef(() => setOpen(true));
  // The line reads as plain words, as in the channel; the open message keeps every sign.
  const start = nablaOrgMessageFirstLine(words);
  const firstLine = markdownPlainText(start) || start;
  const { chat } = props.kind === "sent" ? to : from;

  return (
    <div data-nabla-org-message="true" data-nabla-org-message-kind={props.kind}>
      <MessageAuthorHeading>{`${from.name} to ${to.name}`}</MessageAuthorHeading>
      <button
        type="button"
        aria-expanded={open}
        data-scroll-anchor-ignore
        onClick={() => setOpen((value) => !value)}
      >
        <NablaWorkRow
          icon={from.face}
          label={
            <span data-nabla-work-text="">
              <span data-nabla-mail-ends="">
                <span data-nabla-crew-who="">{from.name}</span>
                <ArrowRightIcon aria-hidden data-nabla-mail-arrow="" />
                <span className="sr-only">to</span>
                <span data-nabla-mail-face="">{to.face}</span>
                <span data-nabla-crew-who="">{to.name}</span>
              </span>
              {firstLine === "" ? null : <span data-nabla-work-target="">{firstLine}</span>}
            </span>
          }
          trailing={
            <>
              {props.end}
              <NablaWorkChevron open={open} />
            </>
          }
        />
      </button>
      {/* Find reads the page, so the words stay in it, hidden, while find is open. */}
      {open || ctx.findActive ? (
        <div
          ref={revealRef}
          hidden={!open}
          data-nabla-work-details="panel"
          data-thread-find-text="true"
        >
          {props.note ? <p data-nabla-mail-note="">{props.note}</p> : null}
          <div
            data-nabla-org-message-body={props.children === undefined ? "plain" : "drawn"}
            // Find scrolls the chat, not a box inside it.
            data-nabla-mail-short={ctx.findActive ? undefined : ""}
          >
            {props.children ?? words}
          </div>
          {chat === null && props.read === undefined ? null : (
            <div data-nabla-mail-more="">
              {chat === null ? null : (
                <InlineButton
                  tone="muted"
                  onClick={() => ctx.onOpenThread(chat.threadId, chat.environmentId)}
                >
                  Open chat
                </InlineButton>
              )}
              {props.read === undefined ? null : (
                <InlineButton
                  tone="muted"
                  aria-expanded={showRead}
                  onClick={() => setShowRead((value) => !value)}
                >
                  Show what the agent read
                </InlineButton>
              )}
            </div>
          )}
          {showRead ? <pre data-nabla-org-message-raw="true">{props.read}</pre> : null}
        </div>
      ) : null}
    </div>
  );
}

function MailTime({ at }: { readonly at: string }) {
  const { timestampFormat } = use(TimelineRowCtx);
  return (
    <Tooltip>
      <TooltipTrigger render={<span data-nabla-work-result="" />}>
        {formatDayAwareTimestamp(at, timestampFormat)}
      </TooltipTrigger>
      <TooltipPopup>{formatChatTimestampTooltip(at, timestampFormat)}</TooltipPopup>
    </Tooltip>
  );
}

/** Local 24-hour clock for an `ask` deadline (`Answer by 14:20`, Nabla D915). */
function MailDeadline({ at }: { readonly at: string }) {
  const { timestampFormat } = use(TimelineRowCtx);
  const date = new Date(at);
  const clock = Number.isNaN(date.getTime())
    ? ""
    : `${String(date.getHours()).padStart(2, "0")}:${String(date.getMinutes()).padStart(2, "0")}`;
  const label = clock === "" ? "Answer by" : `Answer by ${clock}`;
  return (
    <Tooltip>
      <TooltipTrigger render={<span data-nabla-work-result="" />}>{label}</TooltipTrigger>
      <TooltipPopup>{formatChatTimestampTooltip(at, timestampFormat)}</TooltipPopup>
    </Tooltip>
  );
}

interface ReceivedMail extends ReceivedOrgMessage {
  readonly listed: NablaOrgMessage | null;
}

/**
 * The words of another agent, or of a member, that a user row holds; null for any other row, and
 * outside Nabla. The message says at once who sent it, and Nabla's list of the organization's
 * messages, which comes a little later, whose agent that is.
 */
export function useReceivedOrgMessage(row: MessageRow): ReceivedMail | null {
  const insideNabla = useNablaEmbedded();
  const { threadRef } = use(TimelineRowCtx);
  const listed = useNablaOrgMessage(row.message.id, threadRef?.threadId);
  if (!insideNabla) return null;
  const { text } = row.message;
  const received = receivedOrgMessageOf(row.message);
  if (received !== null) return { ...received, listed };
  if (listed === null || listed.bodyEnd > text.length) return null;
  const words = text.slice(listed.bodyStart, listed.bodyEnd);
  return { from: null, called: listed.agent?.name ?? null, listed, words };
}

/** A message this chat's agent got. It waits until the agent reads it, between two of its steps. */
export function NablaOrgMessageRow(props: {
  readonly row: MessageRow;
  readonly mail: ReceivedMail;
  /** The words of an assistant or another chat, which the chat draws as it draws a message. */
  readonly children?: ReactNode;
}) {
  const { row, mail } = props;
  const { called, listed } = mail;
  const ctx = use(TimelineRowCtx);
  const item = row.projectedItem?.item;
  const own = item?.threadId ?? ctx.threadRef?.threadId;
  const environmentId = ctx.activeThreadEnvironmentId;
  const agent = useAgentEnd({
    environmentId: mail.environmentId ?? environmentId,
    address: mail.from,
    called,
    owner: listed === null || listed.you ? null : listed.person,
  });
  const to = useAgentEnd({
    environmentId,
    address: own === undefined ? null : `thread:${own}`,
    runs: ctx.runs,
    runId: row.message.runId ?? null,
  });
  const person = called === null && mail.from === null;
  const { text } = row.message;
  return (
    <MailLine
      kind={person ? "person" : "agent"}
      from={person ? personEnd(listed) : agent}
      to={to}
      words={mail.words}
      end={
        item?.status === "pending" ? (
          <span data-nabla-work-result="">Waiting</span>
        ) : (
          <MailTime at={row.message.createdAt} />
        )
      }
      {...(text === mail.words ? {} : { read: text })}
    >
      {props.children}
    </MailLine>
  );
}

/** The notices and answers prepended to a turn: a line for each message (Nabla D915). */
export function NablaReceivedOrgNoticeRows(props: {
  readonly row: Extract<TimelineRow, { kind: "event" }>;
  readonly notices: ReadonlyArray<ReceivedOrgNotice>;
}) {
  return props.notices.map((notice) => (
    <NoticeLine key={notice.id} row={props.row} notice={notice} />
  ));
}

function NoticeLine(props: {
  readonly row: Extract<TimelineRow, { kind: "event" }>;
  readonly notice: ReceivedOrgNotice;
}) {
  const { row, notice } = props;
  const { item } = row.projectedItem;
  const ctx = use(TimelineRowCtx);
  const environmentId = ctx.activeThreadEnvironmentId;
  const from = useAgentEnd({
    environmentId,
    address: notice.from,
    called: notice.called,
  });
  const to = useAgentEnd({
    environmentId,
    address: `thread:${item.threadId}`,
    runs: ctx.runs,
    runId: item.runId,
  });
  return (
    <MailLine
      kind="agent"
      from={from}
      to={to}
      words={notice.words}
      end={<MailTime at={notice.sentAt || row.createdAt} />}
      {...(notice.read === "" ? {} : { read: notice.read })}
    />
  );
}

/** The messages this chat's agent sent with one call, in its place: a line for each recipient. */
export function NablaSentOrgMessageRows(props: {
  readonly row: Extract<TimelineRow, { kind: "event" }>;
  readonly sent: ReadonlyArray<SentOrgMessage>;
}) {
  return props.sent.map((sent) => <SentLine key={sent.to} row={props.row} sent={sent} />);
}

function SentLine(props: {
  readonly row: Extract<TimelineRow, { kind: "event" }>;
  readonly sent: SentOrgMessage;
}) {
  const { row, sent } = props;
  const { item } = row.projectedItem;
  const ctx = use(TimelineRowCtx);
  const environmentId = ctx.activeThreadEnvironmentId;
  const from = useAgentEnd({
    environmentId,
    address: `thread:${item.threadId}`,
    runs: ctx.runs,
    runId: item.runId,
  });
  const to = useAgentEnd({ environmentId, address: sent.to, called: sent.called ?? null });
  const showNote = sent.state !== "delivered" || (sent.note !== "" && sent.note !== "Delivered.");
  return (
    <MailLine
      kind="sent"
      from={from}
      to={to}
      words={sent.words}
      {...(showNote ? { note: sent.note } : {})}
      end={
        sent.state === "refused" ? (
          <span data-nabla-work-result="" data-failed="">
            Not sent
          </span>
        ) : sent.state === "held" ? (
          <span data-nabla-work-result="">Held</span>
        ) : sent.deadlineAt !== undefined ? (
          <MailDeadline at={sent.deadlineAt} />
        ) : (
          <MailTime at={row.createdAt} />
        )
      }
    />
  );
}
