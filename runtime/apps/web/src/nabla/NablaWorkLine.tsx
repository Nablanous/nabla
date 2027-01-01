import { useAtomValue } from "@effect/atom-react";
import type { ProviderInstanceId } from "@nabla-engine/contracts";
import { ChevronRightIcon } from "lucide-react";
import { createContext, use, type ReactNode } from "react";

import { formatWorkingTimerNow } from "../components/chat/TimelineWorkGroupRows.logic";
import { TimelineRowCtx, type TimelineWorkEntry } from "../components/chat/timelineRowContext";
import { tickTextContent } from "../lib/tickTextContent";
import { observeVisibleAnimation } from "../lib/visibleAnimation";
import { providersIgnoringCheckedAtAtom } from "../state/server";
import { failedAccountName } from "./providerTrouble";
import "./nablaTimeline.css";
import type { NablaWorkLine } from "./nablaWork.logic";

/** The steps of a turn that still goes on. Of those that run, only `movingId` shimmers. */
interface NablaLiveSteps {
  readonly runningIds: ReadonlySet<string>;
  readonly movingId: string | null;
}

const NO_LIVE_STEPS: NablaLiveSteps = { runningIds: new Set(), movingId: null };

export const NablaLiveStepsCtx = createContext<NablaLiveSteps>(NO_LIVE_STEPS);

export function nablaLiveSteps(
  entries: ReadonlyArray<TimelineWorkEntry>,
  live: boolean,
): NablaLiveSteps {
  if (!live) return NO_LIVE_STEPS;
  const running = entries.filter((entry) => entry.toolLifecycleStatus === "inProgress");
  // A thought that is still written has its own "Thinking" line under the steps.
  const moving = running.findLast((entry) => entry.itemType !== "reasoning");
  return { runningIds: new Set(running.map((entry) => entry.id)), movingId: moving?.id ?? null };
}

/** The parts of a line in Nabla: picture, words and right end, in the metrics of the App's list. */
export function NablaWorkRow({
  icon,
  label,
  trailing,
  wrapLabel = false,
}: {
  icon?: ReactNode;
  label: ReactNode;
  trailing?: ReactNode;
  wrapLabel?: boolean;
}) {
  return (
    <div data-nabla-work-row="" data-wrap={wrapLabel ? "" : undefined}>
      {icon ? <span data-nabla-work-icon="">{icon}</span> : null}
      <div data-nabla-work-what="">{label}</div>
      {trailing ? <span data-nabla-work-end="">{trailing}</span> : null}
    </div>
  );
}

/** Subscribe only for failed turns, on the computer that ran the turn. */
export function NablaFailureAccount({ instanceId }: { instanceId: ProviderInstanceId }) {
  const { activeThreadEnvironmentId } = use(TimelineRowCtx);
  const providers = useAtomValue(providersIgnoringCheckedAtAtom(activeThreadEnvironmentId));
  const name = failedAccountName(providers, instanceId);
  return name && <span data-nabla-failure-account="">{name}</span>;
}

/** What a step did and to what. The step that runs now is the only thing that moves. */
export function NablaWorkText({ line, moving }: { line: NablaWorkLine; moving: boolean }) {
  return (
    <span data-nabla-work-text="" data-running={line.since === undefined ? undefined : ""}>
      <span
        ref={moving ? observeVisibleAnimation : undefined}
        data-nabla-work-verb=""
        className={moving ? "live-tool-shine" : undefined}
      >
        {line.verb}
      </span>
      {line.code === undefined ? null : <code data-nabla-work-code="">{line.code}</code>}
      {line.target === undefined ? null : <span data-nabla-work-target="">{line.target}</span>}
    </span>
  );
}

/** The right end of a step: how it ended, or how long it has run. */
export function NablaWorkResult({ line }: { line: NablaWorkLine }) {
  const { activeThreadEnvironmentId } = use(TimelineRowCtx);
  const { since } = line;
  if (since !== undefined) {
    const elapsed = () => {
      const text = formatWorkingTimerNow(since, activeThreadEnvironmentId);
      return text === "0s" ? "" : text;
    };
    return <span ref={tickTextContent(elapsed, true)} data-nabla-work-result="" />;
  }
  if (!line.result) return null;
  return (
    <span data-nabla-work-result="" data-failed={line.failed ? "" : undefined}>
      {line.result}
    </span>
  );
}

/** Shown while the row is pointed at, focused or open; its room is kept so nothing shifts. */
export function NablaWorkChevron({ open }: { open: boolean }) {
  return (
    <ChevronRightIcon aria-hidden data-nabla-work-chevron="" data-open={open ? "" : undefined} />
  );
}

/** A plain line for what the agent is doing when it is not a step: thinking, starting, waiting. */
export function NablaWorkStatus({ children, moving }: { children: ReactNode; moving: boolean }) {
  return (
    <div data-nabla-work-status="">
      <span
        ref={moving ? observeVisibleAnimation : undefined}
        className={moving ? "live-tool-shine" : undefined}
      >
        {children}
      </span>
    </div>
  );
}
