import type { EnvironmentId } from "@nabla-engine/contracts";
import { TriangleAlertIcon, XIcon } from "lucide-react";
import { useEffect, useState } from "react";

import { Button } from "../components/ui/button";
import { MenuItem, MenuItemDetail, MenuSeparator } from "../components/ui/menu";
import type { ProviderInstanceEntry } from "../providerInstances";
import { serverEnvironment } from "../state/server";
import { useAtomCommand } from "../state/use-atom-command";
import {
  type NablaFolderQuestion,
  reopenFolderQuestion,
  useFolderQuestion,
  useReopenedFolder,
} from "./folderTrust";
import { NablaApprovalActions } from "./ui";

const TITLE = "This project starts programs by itself";
/** How long a changed list stands before it can be trusted, so no press meets a line nobody saw. */
export const LIST_STANDS_MS = 1_000;
const answerOf = ({ trusted }: NablaFolderQuestion) =>
  trusted === null ? "Not decided" : trusted ? "Trusted" : "Left out";

/** Asks once for each project folder whether what it starts by itself may run (Nabla D890). */
export function NablaFolderTrustCard({
  question,
}: {
  readonly question: NablaFolderQuestion | null;
}) {
  const reopened = useReopenedFolder() === question?.folder;
  if (question === null || !(question.asks || reopened)) return null;
  return <Card key={question.folder} question={question} />;
}

/** Whether the list is another one than the card opened with, and whether it stood for a moment. */
function useListed(things: NablaFolderQuestion["things"]) {
  const now = things.map((thing) => thing.key).join(" ");
  const [first] = useState(now);
  const [stood, setStood] = useState(now);
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- timer that lets a changed list stand
  useEffect(() => {
    if (stood === now) return;
    const timer = setTimeout(() => setStood(now), LIST_STANDS_MS);
    return () => clearTimeout(timer);
  }, [now, stood]);
  return { moved: first !== now, stands: stood === now };
}

function Card({ question }: { readonly question: NablaFolderQuestion }) {
  const { environmentId, folder, host, picked, asks, trusted, things, canTrust, bound } = question;
  const refreshProviders = useAtomCommand(serverEnvironment.refreshProviders, {
    reportFailure: false,
  });
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const { moved, stands } = useListed(things);
  // Asked again after a change, so the person sees which part they have not answered yet.
  const changed = things.some((thing) => thing.trust !== null);
  const answer = async (trust: boolean) => {
    setSaving(true);
    setProblem(null);
    try {
      await host.answer(
        folder,
        things.map((thing) => thing.key),
        trust,
      );
      reopenFolderQuestion(null);
      // The composer's commands and skills are those of the answer before.
      for (const { instanceId } of picked) {
        void refreshProviders({ environmentId, input: { instanceId, cwd: folder, fresh: true } });
      }
    } catch (error) {
      setProblem(error instanceof Error ? error.message : "Couldn't save your answer");
    }
    setSaving(false);
  };
  return (
    <div
      role="group"
      aria-label={TITLE}
      data-nabla-folder-trust=""
      className="mb-2 space-y-2.5 rounded-lg border border-border bg-card p-3 text-sm text-foreground"
    >
      <div className="flex min-w-0 items-center gap-2">
        <TriangleAlertIcon aria-hidden className="size-4 shrink-0 text-warning" />
        <span className="min-w-0 font-semibold wrap-anywhere">{TITLE}</span>
        {asks ? (
          things.length > 1 && (
            <span className="ml-auto shrink-0 text-xs text-muted-foreground">
              {things.length} items
            </span>
          )
        ) : (
          <>
            <span className="ml-auto text-xs text-muted-foreground">{answerOf(question)}</span>
            <Button
              size="icon-xs"
              variant="ghost"
              aria-label="Close"
              onClick={() => reopenFolderQuestion(null)}
            >
              <XIcon />
            </Button>
          </>
        )}
      </div>
      <ul
        aria-label="What it starts"
        className="max-h-40 min-w-0 space-y-1.5 overflow-auto rounded-lg bg-muted px-3 py-2 text-xs leading-5 select-text [scrollbar-width:thin] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring/70"
        tabIndex={0}
      >
        {things.map((thing) => (
          <li key={thing.key} className="flex items-start gap-3">
            <div className="min-w-0 flex-1 wrap-anywhere">
              <code className="block font-mono whitespace-pre-wrap text-foreground">
                {thing.what}
              </code>
              <span className="block text-muted-foreground">{thing.where}</span>
            </div>
            {changed && thing.trust === null ? <span className="font-medium">New</span> : null}
          </li>
        ))}
      </ul>
      {moved ? (
        <p role="status" className="text-xs font-medium">
          This list changed while it was open.
        </p>
      ) : null}
      {canTrust ? null : (
        <p className="text-xs text-muted-foreground">
          Nabla can't read all of it, so it can't be trusted.
        </p>
      )}
      {bound === null ? null : (
        <p className="text-xs text-muted-foreground">{bound} can't run here without them.</p>
      )}
      <div className="flex justify-end">
        <NablaApprovalActions
          approve={
            trusted === true
              ? undefined
              : {
                  label: "Trust and use",
                  disabled: saving || !canTrust || !stands,
                  onClick: () => void answer(true),
                }
          }
          reject={
            things.every((thing) => thing.trust === false)
              ? undefined
              : {
                  label: "Use without them",
                  disabled: saving,
                  onClick: () => void answer(false),
                }
          }
        />
      </div>
      {problem === null ? null : (
        <p role="alert" className="text-xs text-destructive">
          {problem}
        </p>
      )}
    </div>
  );
}

/**
 * In the permissions menu, for a project that starts something with any agent: the answer, and the
 * way to it. A team's step may run with another agent than this chat, and has nobody to ask.
 */
export function NablaFolderTrustItem(props: {
  readonly environmentId: EnvironmentId;
  readonly folder: string | null | undefined;
  readonly picked: ReadonlyArray<ProviderInstanceEntry>;
}) {
  const question = useFolderQuestion(props);
  if (question === null || question.asks) return null;
  return (
    <>
      <MenuSeparator />
      <MenuItem onClick={() => reopenFolderQuestion(question.folder)}>
        This project's programs
        <MenuItemDetail>{answerOf(question)}</MenuItemDetail>
      </MenuItem>
    </>
  );
}

/** Beside the line of a turn whose agent would not start without them: opens the question again. */
export function NablaFolderTrustAction(props: {
  readonly environmentId: EnvironmentId;
  readonly folder: string | undefined;
}) {
  const question = useFolderQuestion(props);
  if (question === null) return null;
  return (
    <Button
      type="button"
      size="xs"
      variant="secondary"
      aria-label="Review this project's programs"
      onClick={() => reopenFolderQuestion(question.folder)}
    >
      Review
    </Button>
  );
}
