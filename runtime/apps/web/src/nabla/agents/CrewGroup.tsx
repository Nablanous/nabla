import { UsersIcon } from "lucide-react";
import type { ComponentProps, ReactNode } from "react";

import { HarnessMark } from "../AgentFace";
import { NablaWorkChevron, NablaWorkRow } from "../NablaWorkLine";
import "./nablaAgents.css";

/** What an agent's line in the conversation says, in the metrics of the steps around it. */
export function CrewWorkRow(props: {
  readonly face: ReactNode;
  readonly name: string;
  readonly identity: ComponentProps<typeof HarnessMark>["agent"];
  readonly about: string;
  readonly end: ReactNode;
  /** Whether a click on the line opens the agent's conversation. */
  readonly opens: boolean;
}) {
  return (
    <NablaWorkRow
      icon={props.face}
      label={
        <span data-nabla-work-text="">
          <span data-nabla-crew-who="">{props.name}</span>
          <HarnessMark agent={props.identity} />
          {props.about ? <span data-nabla-work-target="">{props.about}</span> : null}
        </span>
      }
      trailing={
        <>
          {props.end}
          {props.opens ? <NablaWorkChevron open={false} /> : null}
        </>
      }
    />
  );
}

/** Who works together, said on one line, and under it a line for each of them. */
export function CrewWorkGroup(props: {
  readonly label: string;
  /** How the whole stands, when no line of an agent says it. */
  readonly end?: ReactNode;
  /** Opens all of them beside the chat; null when there is nothing to open. */
  readonly onDetails: (() => void) | null;
  /** How many agents have no line here. */
  readonly more?: number;
  readonly children?: ReactNode;
}) {
  const { onDetails, more = 0 } = props;
  return (
    <section aria-label={props.label} data-nabla-crew-group="">
      <NablaWorkRow
        icon={<UsersIcon className="size-4" />}
        label={props.label}
        trailing={
          <>
            {props.end}
            {onDetails === null ? null : (
              <button type="button" data-nabla-crew-details="" onClick={onDetails}>
                Details
              </button>
            )}
          </>
        }
      />
      <div data-nabla-work-card="">
        {props.children}
        {more === 0 || onDetails === null ? null : (
          <button type="button" data-nabla-crew-link="" onClick={onDetails}>
            <NablaWorkRow label={`${more} more`} trailing={<NablaWorkChevron open={false} />} />
          </button>
        )}
      </div>
    </section>
  );
}
