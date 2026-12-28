import type { NablaBuildProviderInput } from "@nabla-engine/contracts";

import { Button } from "../../components/ui/button";
import { Skeleton } from "../../components/ui/skeleton";
import { ensureLocalApi } from "../../localApi";
import { cardAnswers } from "../inlineCard/cardAnswers";
import { CardFoot } from "../inlineCard/CardFoot";
import { builderShown, CANCELLED_REPLY, cardText } from "../inlineCard/inlineCard.logic";
import { useInlineCardCopy } from "../inlineCard/inlineCardCopy";
import { Answers } from "../inlineCard/NablaInlineCard";
import { openInNabla } from "../nablaOpen";
import { NablaErrorState } from "../ui";
import { outcomeText } from "./buildCard.logic";
import type { ProviderLook } from "./builderHost";
import { BuildFrame, Note, signInThere } from "./parts";
import { type BuildCardState, reasonOf } from "./useBuildCard";
import { useHostSource } from "./useHostSource";

/** Where it works, for the agent that reads the reply. */
const PLACES: Record<ProviderLook["worksIn"], string> = {
  chat: "Chat and teams",
  chat_only: "Chat",
  teams: "teams",
  terminal: "teams, in a terminal",
};

const connectedReply = ({ name, worksIn }: ProviderLook, agentId: string) =>
  outcomeText([name], [], [`${name} works in ${PLACES[worksIn]} now. Its agent id is ${agentId}.`]);

/**
 * A provider or a coding agent to connect (`nabla_build_provider`). The card shows the next step and
 * the exact command an install runs. The person's press opens Nabla's own window for it, so no key
 * and no sign-in ever passes through the chat. On another of their computers they can only sign in
 * from here, and the card says what is left to do there (Nabla D886).
 */
export function ProviderCard({
  input,
  card,
}: {
  readonly input: NablaBuildProviderInput;
  readonly card: BuildCardState;
}) {
  const copy = useInlineCardCopy();
  const words = copy.provider;
  const { computer, open, problem } = card;
  const host = card.builder?.connect;
  const start = host?.run;
  const source = host?.look(input.provider);
  const read = useHostSource(source);
  const look = read?.data ?? null;
  const name = cardText(look?.name ?? input.provider, copy.hidden);
  const title = words.title(name);
  const Logo = look?.icon;
  const guide = look?.guide;
  const asks = open && !card.busy && problem === null;
  const checking = read?.phase === "loading" || (look === null && read?.phase !== "failed");
  // The maker has no command for this computer, so the person installs it and Nabla looks again.
  const byHand = look?.step === "install" && look.command === null;

  const run =
    start && look
      ? () =>
          void card.save(async () => {
            const agentId = await start(input.provider, look.command);
            return agentId === null ? null : connectedReply(look, agentId);
          })
      : undefined;
  const next = () => {
    if (checking || !look || !source) return undefined;
    // They connected it somewhere else, and the agent still waits to hear so.
    const { agentId, connected, step } = look;
    if (connected && agentId !== null)
      return { label: copy.continue, onClick: () => card.answer(connectedReply(look, agentId)) };
    if (computer !== null) {
      return step === "signin" && agentId !== null
        ? { label: words.steps.signin, onClick: () => signInThere(computer, agentId, source.retry) }
        : { label: words.check, onClick: source.retry };
    }
    if (!run) return undefined;
    // Nabla's window tries it again, so only a program they install by hand is looked for here.
    return byHand
      ? { label: words.check, onClick: source.retry }
      : { label: step === null ? words.check : words.steps[step], onClick: run };
  };

  return (
    <BuildFrame
      tool="nabla_build_provider"
      label={title}
      place={computer && copy.runsOn(computer.name)}
      foot={
        <CardFoot
          answers={
            <Answers
              {...cardAnswers({
                card: {
                  kind: "app_connect",
                  action: "connect_app",
                  status: builderShown(card, name).status,
                },
                title,
                copy,
                onReopen: card.reopen,
                // A closed card doesn't show the command that a press would run.
                fix: open ? next() : undefined,
                onAction: open && problem !== null ? (card.resend ?? run) : undefined,
                onDismiss: open ? () => card.answer(CANCELLED_REPLY) : undefined,
              })}
            />
          }
        >
          {asks && look?.connected ? (
            <p className="px-2 text-sm text-muted-foreground">{copy.done.connect}</p>
          ) : null}
        </CardFoot>
      }
    >
      <div className="flex min-w-0 items-center gap-3">
        {Logo ? (
          <span aria-hidden className="flex size-8 shrink-0 items-center justify-center">
            <Logo size={28} variant="bare" />
          </span>
        ) : null}
        <div className="flex min-w-0 flex-1 flex-col">
          <p className="truncate text-base font-medium text-foreground">{title}</p>
          {look ? (
            <p className="truncate text-sm text-muted-foreground">{words.worksIn[look.worksIn]}</p>
          ) : null}
        </div>
      </div>
      {!open ? null : !host ? (
        <Note title={copy.notHere} />
      ) : problem !== null ? (
        <NablaErrorState title={problem.title} detail={problem.detail} />
      ) : read?.phase === "failed" ? (
        <NablaErrorState title={reasonOf(read.error) || words.loadFailed} onRetry={source?.retry} />
      ) : checking || !look ? (
        <Skeleton className="h-9" aria-label="Loading" />
      ) : look.connected ? null : byHand ? (
        <Note title={words.byHand}>
          {guide ? (
            <Button
              size="sm"
              variant="ghost"
              onClick={() => void ensureLocalApi().shell.openExternal(guide)}
            >
              {words.guide}
            </Button>
          ) : null}
        </Note>
      ) : look.step === null ? (
        <Note title={look.why ?? words.notReady}>
          {computer === null ? (
            <Button size="sm" variant="ghost" onClick={() => void openInNabla({ place: "agents" })}>
              {copy.openAgentHub}
            </Button>
          ) : null}
        </Note>
      ) : look.step === "install" ? (
        <>
          <pre
            aria-label={words.command}
            className="max-h-40 overflow-auto rounded-md bg-muted/50 px-3 py-2 font-mono text-xs leading-5 wrap-anywhere whitespace-pre-wrap text-foreground"
          >
            {look.command}
          </pre>
          {look.note ? <Note title={look.note} /> : null}
        </>
      ) : null}
    </BuildFrame>
  );
}
