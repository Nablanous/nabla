import { NABLA_HARNESS_DRIVER, nablaHarnessIconUrl } from "@nabla-engine/contracts";
import { BotIcon, UsersIcon } from "lucide-react";
import type { ReactNode } from "react";

import { hasProviderLogo, ProviderInstanceIcon } from "../components/chat/ProviderInstanceIcon";
import { EngineWordmark } from "../components/EngineWordmark";
import { cn } from "../lib/utils";
import type { NablaAgentIdentity, NablaAgentLook } from "./agentNames";
import { type AgentPicture, readNablaHost } from "./native/host";

/** What a face is drawn from. An agent on a card may not be saved yet, so it has no instance. */
type FacedAgent = Pick<NablaAgentIdentity, "agentId" | "name" | "driverKind"> &
  Partial<Pick<NablaAgentIdentity, "kind" | "teamId" | "harness" | keyof NablaAgentLook>> & {
    /** On another computer: Nabla draws it as given, and never as its own agent of that id. */
    readonly away?: boolean;
    readonly picture?: AgentPicture | undefined;
  };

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
  const mark = markSize(size);
  if (agent.kind === "team") {
    return <TeamFace teamId={agent.away ? undefined : agent.teamId} size={size} />;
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
        away={agent.away === true}
        fallback={logo}
      />
    </HostPicture>
  );
}

/** A team's picture (Nabla D855): the faces of its agents in one group, which only Nabla can draw. */
function TeamFace(props: { readonly teamId: string | undefined; readonly size: number }) {
  const HostTeam = readNablaHost()?.views?.teamIcon ?? null;
  if (HostTeam === null || props.teamId === undefined) {
    return <UsersIcon size={markSize(props.size)} className="text-muted-foreground" />;
  }
  return (
    <HostPicture>
      <HostTeam teamId={props.teamId} size={props.size} />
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
  const { agent, size = 12 } = props;
  if (agent === null || (agent.kind ?? "agent") !== "agent") return null;
  if (agent.driverKind === null || !hasProviderLogo(agent.driverKind)) return null;
  const HostMark =
    agent.driverKind === "localModel" ? (readNablaHost()?.views?.agentMark ?? null) : null;
  return (
    <span
      aria-hidden="true"
      data-nabla-harness={harnessOf(agent) ?? agent.driverKind}
      // A button sizes and pulls in the icons inside it, which would set the mark against the next word.
      className={cn(
        "inline-flex shrink-0 items-center self-center [&_svg]:mx-0!",
        size === 16 ? "[&_svg]:size-4!" : "[&_svg]:size-3!",
      )}
    >
      {HostMark === null ? (
        <ProviderInstanceIcon
          driverKind={agent.driverKind}
          displayName={agent.name}
          acpRegistryIconUrl={harnessIconUrl(agent)}
          className="z-auto"
          iconClassName={cn("text-foreground", size === 16 ? "size-4" : "size-3")}
        />
      ) : (
        <HostMark agentId={agent.agentId} driver={agent.driverKind} size={size} />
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
    <span className="flex min-w-0 items-center gap-1">
      {/* With its space, the line's text reads `<agent> · <model>`. */}
      <span className="min-w-0 truncate">{props.agent.name} </span>
      <HarnessMark agent={props.agent} />
      {props.model === null ? null : <span className="min-w-0 truncate">· {props.model}</span>}
    </span>
  );
}
