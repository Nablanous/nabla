import { UserIcon } from "lucide-react";
import { type ReactNode, useLayoutEffect, useRef, useState } from "react";

import { Tooltip, TooltipPopup, TooltipTrigger } from "../../components/ui/tooltip";
import { observeResize } from "../../lib/observeResize";
import { cn } from "../../lib/utils";
import { useInlineCardCopy } from "../inlineCard/inlineCardCopy";
import { flowColumns, flowLinks } from "./buildCard.logic";
import { type Cell as CellSize, flowShape, SHAPE, treeShape } from "./teamShape";

export interface PictureMember {
  readonly id: string;
  /** An agent's name, or a step's. */
  readonly name: string;
  /** What the agent does, or who does the step. */
  readonly sub?: string | undefined;
  readonly face: (size: number) => ReactNode;
}

export type PictureStep = PictureMember & Parameters<typeof flowLinks>[0][number];

/** What a member's cell grows by for the second line of a role, in px. */
const ROLE_LINE = 8;

/**
 * A lead over the members it hands work to, their faces joined by lines. Where two members can't
 * stand side by side the team is a list.
 */
export function LeadPicture(props: {
  readonly lead: PictureMember;
  readonly members: ReadonlyArray<PictureMember>;
  readonly label: string;
}) {
  const { lead, members, label } = props;
  return (
    <Measured>
      {(room) => {
        const shape = treeIn(room, members.length);
        if (shape === null) {
          return <List label={label} columns={[[lead], ...members.map((member) => [member])]} />;
        }
        return (
          <Canvas label={label} width={shape.width} height={shape.height} lines={shape.path}>
            <Cell member={lead} at={shape.lead} size={SHAPE.lead} />
            {members.map((member, index) => {
              const at = shape.cells[index];
              return at && <Cell key={member.id} member={member} at={at} size={shape.cell} />;
            })}
          </Canvas>
        );
      }}
    </Measured>
  );
}

/** The widest tree that fits, or null. Its members share the room that is left: a role is a few words. */
function treeIn(room: number, count: number) {
  for (let { perRow } = SHAPE; perRow > 1; perRow -= 1) {
    const { cells, width } = treeShape(count, { perRow });
    if (width > room) continue;
    const beside = cells.filter(({ y }) => y === cells[0]?.y).length || 1;
    const w = Math.min(SHAPE.lead.w, Math.floor(SHAPE.cell.w + (room - width) / beside));
    const cell = { ...SHAPE.cell, w, h: SHAPE.cell.h + ROLE_LINE };
    return { ...treeShape(count, { perRow, cell }), cell };
  }
  return null;
}

/**
 * A workflow's steps from left to right, those that run together one under the other. A dashed line
 * takes the work back to an earlier step, and a person stands on the line where the chat asks them.
 * Where the steps can't stand side by side the workflow is a numbered list.
 */
export function FlowPicture(props: {
  readonly steps: ReadonlyArray<PictureStep>;
  readonly label: string;
}) {
  const { steps, label } = props;
  const copy = useInlineCardCopy();
  const columns = flowColumns(steps);
  const rows = Math.max(1, ...columns.map((column) => column.length));
  const size = rows > 2 ? SHAPE.tight : SHAPE.cell;
  const shape = flowShape(
    columns.flatMap((column, col) =>
      column.map((step, index) => ({ id: step.id, col, row: index + (rows - column.length) / 2 })),
    ),
    flowLinks(steps),
    { cell: size },
  );
  const nameOf = (id: string) => steps.find((step) => step.id === id)?.name ?? id;
  const listed = columns.map((column) =>
    column.map((step) => ({
      ...step,
      notes: [
        step.approval && copy.asksFirst,
        step.sendBack && copy.sendsBack(nameOf(step.sendBack.to), step.sendBack.rounds ?? 2),
      ].flatMap((note) => note || []),
    })),
  );
  return (
    <Measured>
      {(room) =>
        shape.width > room ? (
          <List label={label} numbered columns={listed} />
        ) : (
          <Canvas
            label={label}
            width={shape.width}
            height={shape.height}
            lines={shape.links
              .map(({ path, tip, ...link }) => ("back" in link ? tip : path + tip))
              .join("")}
            dashed={shape.links.map((link) => ("back" in link ? link.path : "")).join("")}
          >
            {shape.cells.map((at) => {
              const step = steps.find(({ id }) => id === at.id);
              return step && <Cell key={at.id} member={step} at={at} size={size} />;
            })}
            {shape.links.map((link) => {
              const back = "back" in link;
              if (!back && link.asks === undefined) return null;
              return (
                <li
                  key={`${link.from} ${link.to} ${back}`}
                  className="absolute flex -translate-1/2 items-center bg-card px-1.5 text-2xs text-muted-foreground"
                  style={{ left: link.at[0], top: link.at[1] }}
                >
                  {back ? copy.rounds(link.rounds) : <AsksFirst label={copy.asksFirst} />}
                </li>
              );
            })}
          </Canvas>
        )
      }
    </Measured>
  );
}

function AsksFirst({ label }: { readonly label: string }) {
  return (
    <Tooltip>
      <TooltipTrigger render={<span role="img" aria-label={label} />}>
        <UserIcon aria-hidden className="size-3.5" />
      </TooltipTrigger>
      <TooltipPopup>{label}</TooltipPopup>
    </Tooltip>
  );
}

/** Gives a picture the width it has, measured before the first paint. */
function Measured({ children }: { readonly children: (room: number) => ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const [room, setRoom] = useState(0);
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- 카드의 너비(DOM)가 그림과 목록 가운데 하나를 고른다.
  useLayoutEffect(
    () =>
      ref.current
        ? observeResize(ref.current, ([entry]) => entry && setRoom(entry.contentRect.width))
        : undefined,
    [],
  );
  return (
    <div ref={ref} className="min-w-0">
      {children(room)}
    </div>
  );
}

function Canvas(props: {
  readonly label: string;
  readonly width: number;
  readonly height: number;
  readonly lines: string;
  readonly dashed?: string;
  readonly children: ReactNode;
}) {
  const { width, height } = props;
  return (
    // A cell has room for a name of two lines, so most pictures end in some of it.
    <ul aria-label={props.label} className="relative mx-auto -mb-3" style={{ width, height }}>
      <svg
        aria-hidden
        width={width}
        height={height}
        fill="none"
        stroke="currentColor"
        strokeWidth={1.5}
        strokeLinecap="round"
        strokeLinejoin="round"
        className="pointer-events-none absolute inset-0 overflow-visible text-input"
      >
        <path d={props.lines} />
        {props.dashed ? <path d={props.dashed} strokeDasharray="3 4" /> : null}
      </svg>
      {props.children}
    </ul>
  );
}

function Cell({
  member,
  at,
  size,
}: {
  readonly member: PictureMember;
  readonly at: { readonly x: number; readonly y: number };
  readonly size: CellSize;
}) {
  const tight = size === SHAPE.tight;
  // A step names its agent there, in one line: the steps under it stand close.
  const step = tight || size === SHAPE.cell;
  return (
    <li
      className="absolute flex flex-col items-center px-1.5 text-center"
      style={{ left: at.x, top: at.y, width: size.w, paddingTop: size.pad }}
    >
      {member.face(size.face)}
      <span
        className={cn(
          "max-w-full text-sm leading-4.5 font-medium break-keep wrap-anywhere text-foreground",
          tight ? "mt-1 line-clamp-1" : "mt-1.5 line-clamp-2",
        )}
      >
        {member.name}
      </span>
      {member.sub ? (
        <span
          className={cn(
            "mt-0.5 max-w-full text-xs leading-4 text-muted-foreground",
            step ? "truncate" : "line-clamp-2 break-keep wrap-anywhere",
          )}
        >
          {member.sub}
        </span>
      ) : null}
    </li>
  );
}

function List(props: {
  readonly label: string;
  /** The members of a column stand together: a numbered list gives them one number. */
  readonly columns: ReadonlyArray<
    ReadonlyArray<PictureMember & { readonly notes?: ReadonlyArray<string> }>
  >;
  readonly numbered?: boolean;
}) {
  return (
    <ul aria-label={props.label} className="flex flex-col gap-2.5">
      {props.columns.flatMap((column, index) =>
        column.map((member) => (
          <li key={member.id} className="flex min-w-0 items-center gap-3">
            {props.numbered ? (
              <span className="w-3 shrink-0 text-right text-xs text-muted-foreground tabular-nums">
                {index + 1}
              </span>
            ) : null}
            {member.face(32)}
            <span className="flex min-w-0 flex-1 flex-col">
              <span className="truncate text-sm text-foreground">{member.name}</span>
              {member.sub ? (
                <span className="truncate text-xs text-muted-foreground">{member.sub}</span>
              ) : null}
            </span>
            {member.notes?.length ? (
              <span className="flex max-w-1/2 shrink-0 flex-col text-right text-xs break-keep wrap-anywhere text-muted-foreground">
                {member.notes.map((note) => (
                  <span key={note}>{note}</span>
                ))}
              </span>
            ) : null}
          </li>
        )),
      )}
    </ul>
  );
}
