import {
  NABLA_HARNESS_DRIVER,
  nablaHarnessIconUrl,
  type ProviderDriverKind,
} from "@nabla-engine/contracts";
import { BotIcon, UsersIcon } from "lucide-react";
import type { ReactNode } from "react";

import { hasProviderLogo, ProviderInstanceIcon } from "../components/chat/ProviderInstanceIcon";
import { EngineWordmark } from "../components/EngineWordmark";
import { cn } from "../lib/utils";
import { usePrimaryEnvironmentId } from "../state/environments";
import type { NablaAgentIdentity, NablaAgentLook } from "./agentNames";
import { type AgentPicture, type NablaTeamIconProps, readNablaHost } from "./native/host";

/** What a face is drawn from. An agent on a card may not be saved yet, so it has no instance. */
type FacedAgent = Pick<NablaAgentIdentity, "agentId" | "name" | "driverKind"> &
  Partial<
    Pick<
      NablaAgentIdentity,
      "environmentId" | "kind" | "teamId" | "faces" | "harness" | keyof NablaAgentLook
    >
  > & {
    /** On another computer, for an agent whose `environmentId` is not at hand. */
    readonly away?: boolean;
    readonly picture?: AgentPicture | undefined;
  };

/** Whether an agent is on another computer: Nabla draws it as given, never as its own of that id. */
function useAway({ away, environmentId }: FacedAgent): boolean {
  const here = usePrimaryEnvironmentId();
  return away ?? (environmentId !== undefined && here !== null && environmentId !== here);
}

/** The coding agent that a face's shared driver stands for: DeepSeek, not the driver's own logo. */
const harnessOf = ({ driverKind, harness }: FacedAgent) =>
  driverKind === NABLA_HARNESS_DRIVER ? (harness ?? null) : null;

const harnessIconUrl = (agent: FacedAgent) =>
  nablaHarnessIconUrl(harnessOf(agent) ?? "") ?? undefined;

// A logo or a line icon reads larger than a face, so it stands a little smaller in the same slot.
const markSize = (size: number) => Math.min(22, 2 * Math.round(size * 0.42));

/**
 * A picture Nabla draws. Buttons and list rows size and pull in the icons inside them, which would
 * move a bot's eyes. A logo carries its size in its style, which a revert would drop.
 */
export function HostPicture(props: { readonly children: ReactNode }) {
  return (
    <span className="contents [&_svg:not([style])]:mx-[revert-layer]! [&_svg:not([class*='size-'],[style])]:size-[revert-layer]!">
      {props.children}
    </span>
  );
}

/**
 * A specialized agent's face (interface 12c), drawn by Nabla on no plate: its photo or its 3D bot.
 * Where there is none, its base's bare logo stands in, as large as a default agent's. Decorative,
 * since the agent's name stands beside it.
 */
export function AgentFace(props: {
  readonly agent: FacedAgent;
  readonly size: number;
  /** False where the logo stands after the name instead. */
  readonly harness?: boolean;
  readonly className?: string;
}) {
  const { agent, size } = props;
  return (
    <span
      aria-hidden="true"
      data-nabla-face={agent.kind ?? "agent"}
      data-profile-icon={agent.profileIcon ?? undefined}
      data-profile-color={agent.profileColor ?? undefined}
      data-profile-head={agent.profileHead ?? undefined}
      className={cn("inline-flex shrink-0 items-center justify-center", props.className)}
      style={{ width: size, height: size }}
    >
      <Face agent={agent} size={size} harness={props.harness ?? true} />
    </span>
  );
}

function Face(props: {
  readonly agent: FacedAgent;
  readonly size: number;
  readonly harness: boolean;
}) {
  const { agent, size } = props;
  const away = useAway(agent);
  const mark = markSize(size);
  if (agent.kind === "team") {
    return <TeamFace {...(away ? { faces: agent.faces } : { teamId: agent.teamId })} size={size} />;
  }
  if (agent.kind === "del") {
    return <EngineWordmark width={mark} height={mark} className="text-foreground" />;
  }
  const HostFace = readNablaHost()?.views?.agentIcon ?? null;
  const logo = <BaseLogo agent={agent} size={mark} />;
  if (HostFace === null) return logo;
  return (
    <HostPicture>
      <HostFace
        agentId={agent.agentId}
        picture={agent.picture}
        driver={harnessOf(agent) ?? agent.driverKind}
        name={agent.name}
        profileIcon={agent.profileIcon ?? null}
        profileColor={agent.profileColor ?? null}
        profileHead={agent.profileHead ?? null}
        size={size}
        harness={props.harness}
        away={away}
        fallback={logo}
      />
    </HostPicture>
  );
}

/**
 * The face of an assistant that has no chat here, such as Claude Duet (Nabla D909), as Agent Hub
 * draws it. Only Nabla knows which service an address stands for.
 */
export function AssistantFace(props: {
  readonly address: string;
  readonly name: string;
  readonly size: number;
}) {
  const HostFace = readNablaHost()?.views?.assistantIcon ?? null;
  return (
    <span
      aria-hidden="true"
      data-nabla-face="assistant"
      className="inline-flex shrink-0 items-center justify-center"
      style={{ width: props.size, height: props.size }}
    >
      {HostFace === null ? (
        <BotIcon size={markSize(props.size)} className="text-muted-foreground" />
      ) : (
        <HostPicture>
          <HostFace {...props} />
        </HostPicture>
      )}
    </span>
  );
}

/**
 * A team's picture (Nabla D855): the faces of its agents in one group, which only Nabla can draw. It
 * finds a team of this computer by its id; a team on another computer brings its faces along.
 */
function TeamFace(props: NablaTeamIconProps & { readonly size: number }) {
  const HostTeam = readNablaHost()?.views?.teamIcon ?? null;
  if (HostTeam === null || (props.teamId === undefined && props.faces === undefined)) {
    return <UsersIcon size={markSize(props.size)} className="text-muted-foreground" />;
  }
  return (
    <HostPicture>
      <HostTeam {...props} />
    </HostPicture>
  );
}

/** The logo that stands in for a face. */
function BaseLogo(props: { readonly agent: FacedAgent; readonly size: number }) {
  const { agent, size } = props;
  if (agent.driverKind === null || !hasProviderLogo(agent.driverKind)) {
    return <BotIcon size={size} className="text-muted-foreground" />;
  }
  return (
    <span className="inline-flex text-foreground" style={{ width: size, height: size }}>
      <ProviderInstanceIcon
        driverKind={agent.driverKind}
        displayName={agent.name}
        acpRegistryIconUrl={harnessIconUrl(agent)}
        className="z-auto size-full"
        iconClassName="size-full"
      />
    </span>
  );
}

/**
 * The logo of the harness a specialized agent runs on, small and right after its name, since the
 * face does not say it. An agent on a model of the person's own shows the model maker's instead,
 * which Nabla draws. Nothing for a default agent (null), whose icon is that logo, nor for a team,
 * Del or a base with no logo. The name truncates; this never does.
 */
export function HarnessMark(props: {
  readonly agent: FacedAgent | null;
  /** 12 beside a name, 16 where the model stands after it on a card. */
  readonly size?: 12 | 16;
}) {
  const { agent, size } = props;
  if (agent === null || (agent.kind ?? "agent") !== "agent") return null;
  if (agent.driverKind === null || !hasProviderLogo(agent.driverKind)) return null;
  return <BaseMark agent={agent} driverKind={agent.driverKind} size={size ?? 12} />;
}

function BaseMark(props: {
  readonly agent: FacedAgent;
  readonly driverKind: ProviderDriverKind;
  readonly size: 12 | 16;
}) {
  const { agent, driverKind, size } = props;
  const away = useAway(agent);
  // Nabla knows the maker by the agent's id, which on another computer is another agent's.
  const HostMark =
    driverKind === "localModel" && !away ? (readNablaHost()?.views?.agentMark ?? null) : null;
  return (
    <span
      aria-hidden="true"
      data-nabla-harness={harnessOf(agent) ?? driverKind}
      // A button sizes and pulls in the icons inside it, which would set the mark against the next word.
      className={cn(
        "inline-flex shrink-0 items-center self-center [&_svg]:mx-0!",
        size === 16 ? "[&_svg]:size-4!" : "[&_svg]:size-3!",
      )}
    >
      {HostMark === null ? (
        <ProviderInstanceIcon
          driverKind={driverKind}
          displayName={agent.name}
          acpRegistryIconUrl={harnessIconUrl(agent)}
          className="z-auto"
          iconClassName={cn("text-foreground", size === 16 ? "size-4" : "size-3")}
        />
      ) : (
        <HostMark agentId={agent.agentId} driver={driverKind} size={size} />
      )}
    </span>
  );
}

/** A hover card's line for an agent and its model: `<agent> <harness logo> · <model>`. */
export function AgentModelLine(props: {
  readonly agent: FacedAgent;
  readonly model: string | null;
}) {
  return (
    <span className="min-w-0 wrap-anywhere leading-snug">
      {/* With its space, the line's text reads `<agent> · <model>`. */}
      <span>{props.agent.name} </span>
      <span className="inline-flex align-[-2px]">
        <HarnessMark agent={props.agent} />
      </span>
      {props.model === null ? null : (
        // The dot goes to the next line together with the model it stands before.
        <span className="ml-1 inline-block max-w-full">· {props.model}</span>
      )}
    </span>
  );
}
