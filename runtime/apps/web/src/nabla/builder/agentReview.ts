import {
  buildItemsFor,
  clampManagedRuntimeMode,
  isNablaInstanceId,
  isRuntimeModeAbove,
  managedRuntimeModeDenial,
  proposalBinding,
  proposalKey,
  selectedAgent,
  type ManagedPolicySummary,
  type NablaBuildAgent,
  type NablaProposalItem,
  type RuntimeMode,
  type ServerProvider,
} from "@nabla-engine/contracts";
import {
  resolveCompatibleRuntimeMode,
  resolveRuntimeModeOptions,
} from "../../components/chat/runtimeModeConfig";
import type { RuntimeModeOption } from "../../components/chat/ComposerFooterControls";
import type { NablaApp } from "../connectApps/appConnections";
import { replyShown } from "../inlineCard/inlineCard.logic";
import { appStanding, placePicked, type AgentPlacement, type ChatModel } from "./buildCard.logic";
import type { BuilderBase } from "./builderHost";
import type { BuildCardState } from "./useBuildCard";

export interface AgentModelChoice {
  readonly id: string;
  readonly name: string;
  readonly efforts?: ReadonlyArray<string>;
  readonly baseId: string;
  readonly baseName: string;
}

export type ProviderRuntimeSupport = Pick<
  ServerProvider,
  "driver" | "instanceId" | "supportedRuntimeModes"
>;

export const defaultAgentRuntimeMode = (
  input: Pick<NablaBuildAgent, "access" | "runtimeMode">,
): RuntimeMode =>
  input.runtimeMode ?? (input.access === "edits" ? "auto-accept-edits" : "approval-required");

/**
 * Resolves the active permission mode for a base driver without silently escalating.
 * Unsupported modes step down to the broadest supported mode at or below the requested one,
 * then clamp within any administrator managed policy ceiling.
 */
export function resolveAgentRuntimeMode(
  requested: RuntimeMode,
  supportedRuntimeModes: ReadonlyArray<RuntimeMode> | undefined,
  managedPolicy: ManagedPolicySummary | undefined,
) {
  const compatible = resolveCompatibleRuntimeMode(requested, supportedRuntimeModes);
  const { modes } = compatible;
  const matched = modes.includes(requested)
    ? requested
    : (modes.findLast((candidate) => !isRuntimeModeAbove(candidate, requested)) ?? compatible.mode);
  const options: ReadonlyArray<RuntimeModeOption> = resolveRuntimeModeOptions(modes, managedPolicy);
  const mode: RuntimeMode =
    managedRuntimeModeDenial(managedPolicy, matched) === undefined
      ? matched
      : (clampManagedRuntimeMode(managedPolicy, matched, modes) ?? matched);
  return { runtimeMode: mode, runtimeModeOptions: options };
}

export function supportedRuntimeModesFor(
  place: AgentPlacement | null,
  bases: ReadonlyArray<BuilderBase>,
  providers: ReadonlyArray<ProviderRuntimeSupport> = [],
): ReadonlyArray<RuntimeMode> | undefined {
  if (!place || place.kind === "api") return undefined;
  const baseModes = bases.find(({ id }) => id === place.base)?.supportedRuntimeModes;
  if (baseModes !== undefined && baseModes.length > 0) return baseModes;
  if (place.driver === null) return undefined;
  const matching = providers.filter(
    (provider) =>
      provider.driver === place.driver &&
      provider.supportedRuntimeModes !== undefined &&
      provider.supportedRuntimeModes.length > 0,
  );
  const baseProvider = matching.find((provider) => !isNablaInstanceId(provider.instanceId));
  return (baseProvider ?? matching[0])?.supportedRuntimeModes;
}

/**
 * The models the person may put the agent on: those of where it runs first, then every other
 * company's that is ready. An agent on an API key stays on that key's models, since it costs per
 * call; one that can't run yet may go to any that can.
 */
function modelChoicesFor(
  bases: ReadonlyArray<BuilderBase>,
  place: AgentPlacement | null,
): ReadonlyArray<AgentModelChoice> {
  const active = bases.find(({ id }) => id === place?.base);
  if (place && !active) return [];
  const others =
    place?.kind === "api"
      ? []
      : bases.filter(
          (base) =>
            base.id !== active?.id && base.kind !== "api" && base.ready && base.disabled !== true,
        );
  const seen = new Set<string>();
  return [...(active ? [active] : []), ...others].flatMap((base) =>
    base.models.flatMap((entry) => {
      if (seen.has(entry.id)) return [];
      seen.add(entry.id);
      return [{ ...entry, baseId: base.id, baseName: base.name }];
    }),
  );
}

// 등록과 응답 유실 후 대조에 같은 승인본을 쓴다.
export function approvedAgent(
  input: NablaBuildAgent,
  items: Parameters<typeof selectedAgent>[1],
  model: string | null,
  effort: string | null,
  runtimeMode?: RuntimeMode,
) {
  const { effort: _effort, ...plan } = input;
  return selectedAgent(
    {
      ...plan,
      ...(model ? { model } : {}),
      ...(effort ? { effort } : {}),
      ...(runtimeMode ? { runtimeMode } : {}),
    },
    items,
  );
}

/** What the agent would have to run on to use this part; undefined when it can where it is. */
const missingBase = (
  place: AgentPlacement | null,
  binding: ReturnType<typeof proposalBinding>,
): string | undefined => {
  if (place?.kind === "api" && (binding === "custom" || binding === "library"))
    return "Requires a chat engine";
  if (place?.driver === "antigravity" && binding === "app") return "Requires Claude Code or Codex";
  return undefined;
};

interface ApprovedSelection {
  readonly model?: string | null | undefined;
  readonly effort?: string | null | undefined;
  readonly runtimeMode?: RuntimeMode | undefined;
  readonly kept: ReadonlyArray<string>;
  readonly unsupported?: ReadonlyArray<string> | undefined;
}

// 모델이 보낸 제안과 현재 사용자의 선택, 실제 저장 결과를 분리한다.
export function agentReview(
  input: NablaBuildAgent,
  card: BuildCardState,
  chat: ChatModel,
  bases: ReadonlyArray<BuilderBase>,
  catalog: ReadonlyArray<NablaApp> | null,
  saved?: ApprovedSelection,
  pending?: ApprovedSelection,
  providers: ReadonlyArray<ProviderRuntimeSupport> = [],
  managedPolicy?: ManagedPolicySummary,
) {
  const review = card.reviews.get(input.id);
  const approved = saved ?? pending;
  const registered = !!saved || !!review?.receipt;
  const unconfirmed =
    !registered && card.reply !== null && replyShown(card.reply, input.name).status === "succeeded";
  const resolved = placePicked(bases, input, approved?.model ?? review?.model, chat);
  const place = resolved.ok ? resolved.placement : null;
  const model =
    approved?.model !== undefined
      ? approved.model
      : (place?.model ?? review?.model ?? input.model ?? null);
  const models = modelChoicesFor(
    input.delegatable === true ? bases.filter(({ personOnly }) => personOnly !== true) : bases,
    place,
  );
  const efforts = models.find(({ id }) => id === model)?.efforts ?? [];
  const effort =
    approved?.effort !== undefined
      ? approved.effort
      : review?.effort === undefined
        ? (input.effort ?? place?.effort ?? null)
        : review.effort;
  const invalidEffort = effort !== null && !efforts.includes(effort);
  const requestedRuntimeMode =
    approved?.runtimeMode ?? review?.runtimeMode ?? defaultAgentRuntimeMode(input);
  const supportedRuntimeModes = supportedRuntimeModesFor(place, bases, providers);
  const { runtimeMode, runtimeModeOptions } =
    place?.kind === "api"
      ? { runtimeMode: requestedRuntimeMode, runtimeModeOptions: [] }
      : approved?.runtimeMode !== undefined
        ? {
            runtimeMode: approved.runtimeMode,
            runtimeModeOptions: resolveRuntimeModeOptions(
              resolveCompatibleRuntimeMode(approved.runtimeMode, supportedRuntimeModes).modes,
              managedPolicy,
            ),
          }
        : resolveAgentRuntimeMode(requestedRuntimeMode, supportedRuntimeModes, managedPolicy);
  const receipt = review?.receipt;
  const locked = !card.open || card.busy || !!card.problem || registered || card.builder === null;
  const failure = review?.failure;
  const items = buildItemsFor(input).map((item): NablaProposalItem => {
    const key = proposalKey(item);
    const binding = proposalBinding(item);
    const app =
      binding === "app" ? appStanding(catalog, { appId: item.id, agentId: input.id }) : null;
    const unavailable = app !== null && app.app?.unavailable !== null;
    const needs = missingBase(place, binding);
    const unsupported = needs !== undefined;
    const choice = review?.selected?.get(key) ?? (app && card.picked !== null ? false : undefined);
    const selected = unconfirmed
      ? app !== null && app.state !== "idle"
      : (approved?.kept.includes(key) ??
        choice ??
        (item.selected !== false && !unavailable && !unsupported));
    const unusable =
      approved?.unsupported?.includes(key) ??
      (choice !== false && (unsupported || (unavailable && !!app?.problem)));
    const error =
      failure?.key === "agent" && selected && !app ? failure.message : (app?.problem ?? needs);
    const status = !selected
      ? unusable
        ? "failed"
        : "dismissed"
      : error
        ? "failed"
        : app?.state === "cancelled"
          ? "dismissed"
          : registered && (!app || app.state === "connected")
            ? "applied"
            : card.busy || registered || choice === true
              ? "accepted"
              : "pending";
    return {
      ...item,
      title: app?.app?.name ?? item.title,
      target_agent_id: input.id,
      target_agent_name: input.name,
      selectable: !locked && !unavailable && !unsupported,
      selected,
      model,
      effort,
      status,
      ...(error ? { error_message: error } : {}),
    };
  });
  // 까닭은 제안한 모델과 강도의 것이라, 사람이 하나라도 바꾸면 보이지 않는다.
  const chosen = approved ?? review;
  const reason =
    (chosen?.model ?? input.model) === input.model &&
    ((chosen?.effort === undefined ? input.effort : chosen.effort) ?? null) ===
      (input.effort ?? null)
      ? input.modelReason
      : undefined;
  const engineMode = place?.kind === "api" ? undefined : runtimeMode;
  const agent = approvedAgent(input, items, model, effort, engineMode);
  return {
    agent,
    receipt,
    registered,
    unconfirmed,
    models,
    efforts,
    items,
    invalidEffort,
    locked,
    effort,
    model,
    reason,
    runtimeMode,
    runtimeModeOptions,
    place: place && { ...place, effort, ...(engineMode ? { runtimeMode: engineMode } : {}) },
    blocked: resolved.ok ? null : resolved.blocked,
    choose: (key: string, selected: boolean) =>
      card.review(input.id, { selected: new Map(review?.selected).set(key, selected) }),
  };
}
