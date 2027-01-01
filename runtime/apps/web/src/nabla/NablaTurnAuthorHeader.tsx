import { useAtomValue } from "@effect/atom-react";
import type { HandoffTimelineRun } from "@nabla-engine/client-runtime/handoff";
import { resolveThreadProviderStack } from "@nabla-engine/client-runtime/state/models";
import { resolveProviderInstanceDisplayName } from "@nabla-engine/client-runtime/state/provider-instance-display";
import {
  defaultInstanceIdForDriver,
  isNablaInstanceId,
  nablaHarnessOfIconUrl,
  PROVIDER_DISPLAY_NAMES,
  ProviderDriverKind,
  type ProviderInstanceId,
  type RunId,
  type ScopedThreadRef,
} from "@nabla-engine/contracts";

import { ProviderInstanceIcon } from "../components/chat/ProviderInstanceIcon";
import { getTriggerDisplayModelName } from "../components/chat/providerIconUtils";
import { EngineWordmark } from "../components/EngineWordmark";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../components/ui/tooltip";
import { useQuietThreadShell } from "../state/entities";
import { environmentPresentations } from "../state/presentation";
import { AgentFace, HarnessMark } from "./AgentFace";
import { nablaChatAgent, nablaFormerProvider, type NablaAgentIdentity } from "./agentNames";
import { useNablaAgents } from "./nablaAgents";
import "./nablaTimeline.css";
import { formatNablaProviderName, isNablaDelAgent, turnModelLabel } from "./nablaTimeline.logic";
import { onlyWhenCut } from "./onlyWhenCut";

export interface NablaTurnAuthor {
  readonly name: string;
  /** The specialized agent that wrote the turn, with its face; null for a default agent. */
  readonly agent: NablaAgentIdentity | null;
  readonly driverKind: ProviderDriverKind | null;
  readonly accentColor: string | undefined;
  readonly iconUrl: string | undefined;
  readonly modelLabel: string | null;
  readonly modelRaw: string | null;
}

function knownDriverFromInstanceId(instanceId: ProviderInstanceId): ProviderDriverKind | null {
  if (isNablaInstanceId(instanceId)) return null;
  return Object.hasOwn(PROVIDER_DISPLAY_NAMES, instanceId)
    ? ProviderDriverKind.make(instanceId)
    : null;
}

/**
 * Resolves the visible author identity (face or logo, bold name, optional model label) for an
 * assistant turn inside Nabla. Uses primitive atom selectors so streaming provider status pushes
 * that leave this turn's instance unchanged do not re-render timeline rows.
 */
export function useNablaTurnAuthor(
  threadRef: ScopedThreadRef | null,
  runs: ReadonlyArray<HandoffTimelineRun>,
  runId: RunId | null | undefined,
  fallbackName: string,
): NablaTurnAuthor {
  const thread = useQuietThreadShell(threadRef);
  const stack = thread === null ? null : resolveThreadProviderStack(thread);
  const currentInstanceId = stack === null ? null : stack[stack.length - 1]!;
  const run = runId == null ? undefined : runs.find((candidate) => candidate.id === runId);
  const instanceId = run?.providerInstanceId ?? currentInstanceId;
  const modelRaw = run?.modelSelection.model ?? thread?.modelSelection.model ?? null;
  const environmentId = threadRef?.environmentId ?? null;
  const isNablaAgent = instanceId !== null && isNablaInstanceId(instanceId);

  const registeredDriver = useAtomValue(
    environmentPresentations.providersByEnvironmentAtom,
    (byEnvironment) => {
      if (environmentId === null || instanceId === null) return null;
      return (
        byEnvironment.get(environmentId)?.find((p) => p.instanceId === instanceId)?.driver ?? null
      );
    },
  );
  const registeredName = useAtomValue(
    environmentPresentations.providersByEnvironmentAtom,
    (byEnvironment) => {
      if (environmentId === null || instanceId === null) return null;
      const snapshot = byEnvironment.get(environmentId)?.find((p) => p.instanceId === instanceId);
      return snapshot === undefined ? null : resolveProviderInstanceDisplayName(snapshot);
    },
  );
  const accentColor = useAtomValue(
    environmentPresentations.providersByEnvironmentAtom,
    (byEnvironment) => {
      if (environmentId === null || instanceId === null) return undefined;
      return (
        byEnvironment.get(environmentId)?.find((p) => p.instanceId === instanceId)?.accentColor ??
        undefined
      );
    },
  );
  const iconUrl = useAtomValue(
    environmentPresentations.providersByEnvironmentAtom,
    (byEnvironment) => {
      if (environmentId === null || instanceId === null) return undefined;
      return (
        byEnvironment.get(environmentId)?.find((p) => p.instanceId === instanceId)?.iconUrl ??
        undefined
      );
    },
  );

  const agents = useNablaAgents(isNablaAgent ? environmentId : null);
  const listedAgent =
    isNablaAgent && instanceId !== null
      ? (agents.find((candidate) => candidate.instanceId === instanceId) ?? null)
      : null;
  const registeredEntry =
    registeredDriver === null || registeredName === null
      ? null
      : { displayName: registeredName, driverKind: ProviderDriverKind.make(registeredDriver) };
  // An agent that moved ran its older turns on another company's CLI (Nabla D848).
  const former = useAtomValue(
    environmentPresentations.providersByEnvironmentAtom,
    (byEnvironment) => {
      if (environmentId === null || instanceId === null || modelRaw === null) return undefined;
      const providers = byEnvironment.get(environmentId) ?? [];
      return nablaFormerProvider(providers, { instanceId, model: modelRaw });
    },
  );
  const currentIdentity =
    isNablaAgent && instanceId !== null
      ? nablaChatAgent(instanceId, registeredEntry, agents, environmentId ?? undefined)
      : null;
  const agentIdentity =
    currentIdentity !== null && former !== undefined
      ? {
          ...currentIdentity,
          driverKind: former.driver,
          harness: nablaHarnessOfIconUrl(former.iconUrl),
        }
      : currentIdentity;
  const driverKind =
    agentIdentity !== null
      ? agentIdentity.driverKind
      : registeredDriver !== null
        ? ProviderDriverKind.make(registeredDriver)
        : instanceId !== null
          ? knownDriverFromInstanceId(instanceId)
          : null;

  const modelDisplayName = useAtomValue(
    environmentPresentations.providersByEnvironmentAtom,
    (byEnvironment) => {
      if (environmentId === null || modelRaw === null) return null;
      const providers = byEnvironment.get(environmentId);
      if (!providers) return null;
      const direct = instanceId
        ? providers.find((candidate) => candidate.instanceId === instanceId)
        : undefined;
      const directModel = direct?.models.find((candidate) => candidate.slug === modelRaw);
      if (directModel) {
        return getTriggerDisplayModelName(directModel, direct?.driver ?? driverKind);
      }
      if (driverKind !== null) {
        const baseInstanceId = defaultInstanceIdForDriver(driverKind);
        const base = providers.find((candidate) => candidate.instanceId === baseInstanceId);
        const baseModel = base?.models.find((candidate) => candidate.slug === modelRaw);
        if (baseModel) return getTriggerDisplayModelName(baseModel, driverKind);
      }
      return null;
    },
  );

  const isDel = isNablaDelAgent(instanceId, listedAgent);
  const name = formatNablaProviderName({
    instanceId,
    driverKind,
    registeredName,
    nablaAgentName: agentIdentity?.name,
    fallbackName,
  });
  const modelLabel = isDel
    ? null
    : turnModelLabel({
        ran: modelRaw,
        listedName: modelDisplayName,
        driverKind,
        agent: listedAgent,
      });

  return {
    name,
    agent: agentIdentity,
    driverKind,
    accentColor: listedAgent?.accentColor ?? accentColor,
    iconUrl,
    modelLabel,
    modelRaw,
  };
}

export function NablaTurnAuthorAvatar(props: {
  readonly author: Pick<
    NablaTurnAuthor,
    "name" | "agent" | "driverKind" | "accentColor" | "iconUrl"
  >;
  readonly size?: number;
}) {
  const { author, size = 24 } = props;
  const logo = size >= 24 ? "size-5" : "size-4";
  return (
    <span
      aria-hidden="true"
      data-nabla-turn-avatar=""
      className="inline-flex shrink-0 items-center justify-center text-foreground"
      style={{ width: size, height: size }}
    >
      {author.agent !== null ? (
        <AgentFace agent={author.agent} size={size} harness={size >= 24} />
      ) : author.driverKind === null ? (
        <EngineWordmark className={logo} />
      ) : (
        <ProviderInstanceIcon
          driverKind={author.driverKind}
          displayName={author.name}
          accentColor={author.accentColor}
          acpRegistryIconUrl={author.iconUrl}
          className="z-auto"
          iconClassName={logo}
        />
      )}
    </span>
  );
}

/** One line of the header, whose whole text a tooltip shows where the line is cut. */
function TruncatedLabel(props: {
  readonly as?: "h3" | "span";
  readonly className: string;
  readonly text: string;
}) {
  const Tag = props.as ?? "span";
  return (
    <Tooltip onOpenChange={onlyWhenCut}>
      <TooltipTrigger render={<Tag className={props.className} />}>{props.text}</TooltipTrigger>
      <TooltipPopup side="top">{props.text}</TooltipPopup>
    </Tooltip>
  );
}

/**
 * Visible Nabla assistant turn header: the agent's 24px face or the provider's bare 20px logo, the
 * bold 13px name, an agent's harness logo, and a subtle muted model label when distinct from the
 * name. Rendered only inside Nabla.
 */
export function NablaTurnAuthorHeader(props: {
  readonly fallbackName: string;
  readonly threadRef: ScopedThreadRef | null;
  readonly runs: ReadonlyArray<HandoffTimelineRun>;
  readonly runId: RunId | null | undefined;
  readonly heading?: boolean;
}) {
  const author = useNablaTurnAuthor(props.threadRef, props.runs, props.runId, props.fallbackName);
  const showModelLabel =
    author.modelLabel !== null && author.modelLabel.toLowerCase() !== author.name.toLowerCase();
  const team = author.agent?.teamName;
  const heading = props.heading ?? true;

  return (
    <div data-nabla-turn-header="" className="mb-1.5 flex min-w-0 items-center gap-2 select-none">
      <NablaTurnAuthorAvatar author={author} />
      <TruncatedLabel
        as={heading ? "h3" : "span"}
        className="min-w-0 truncate text-sm font-semibold leading-5 text-foreground"
        text={author.name}
      />
      <HarnessMark agent={author.agent} />
      {team && !author.name.toLowerCase().includes(team.toLowerCase()) ? (
        <TruncatedLabel className="min-w-0 truncate text-xs text-muted-foreground" text={team} />
      ) : null}
      {showModelLabel && author.modelLabel !== null ? (
        <TruncatedLabel
          className="max-w-48 shrink-0 truncate text-2xs font-normal text-muted-foreground"
          text={author.modelLabel}
        />
      ) : null}
    </div>
  );
}
