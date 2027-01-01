import type { RuntimeMode } from "@nabla-engine/contracts";

import {
  ComposerPermissionsSection,
  type RuntimeModeOption,
} from "../../components/chat/ComposerFooterControls";
import { runtimeModeConfig } from "../../components/chat/runtimeModeConfig";
import {
  Menu,
  MenuGroup,
  MenuGroupLabel,
  MenuPopup,
  MenuRadioGroup,
  MenuRadioItem,
  MenuTrigger,
} from "../../components/ui/menu";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../../components/ui/tooltip";
import { cardText } from "../inlineCard/inlineCard.logic";
import { effortName, useInlineCardCopy } from "../inlineCard/inlineCardCopy";
import type { AgentModelChoice, agentReview } from "./agentReview";
import { Control, controlLook } from "./parts";

type Planned = ReturnType<typeof agentReview>;

/**
 * What a new agent runs with: its model, its effort and what it may do without asking, in words the
 * person presses to change until the agent is saved.
 */
export function AgentControls({
  planned,
  loading,
  modelName,
  named,
  choosing,
  onModel,
  onEffort,
  onRuntimeMode,
}: {
  readonly planned: Planned;
  /** Nabla's lists are on their way: neither the model's name nor what it can do is known yet. */
  readonly loading: boolean;
  readonly modelName: (driver: string | null, model: string | null) => string;
  /** Other agents on the card have the same controls, so each one's names say whose it is. */
  readonly named: boolean;
  readonly choosing: boolean;
  readonly onModel: (model: string) => void;
  readonly onEffort: (effort: string | null) => void;
  readonly onRuntimeMode: ((mode: RuntimeMode) => void) | undefined;
}) {
  const copy = useInlineCardCopy();
  if (loading) {
    const expectsControls =
      planned.agent.model !== undefined ||
      planned.agent.provider !== undefined ||
      planned.agent.effort !== undefined;
    return expectsControls ? <span aria-hidden className="inline-block h-6" /> : null;
  }
  const { agent, place, models, model, efforts, effort, invalidEffort } = planned;
  const nameOf = (what: string, value: string) =>
    `${named ? `${cardText(agent.name, agent.id)} ` : ""}${what}: ${value}`;
  const modelLabel = cardText(modelLabelOf(planned, modelName), copy.hidden);
  const unavailable = place !== null && invalidEffort;
  const effortLabel =
    effort === null
      ? copy.effortDefault
      : unavailable
        ? copy.effortUnavailable(effortName(copy, effort))
        : effortName(copy, effort);
  // 지금 자리에서 못 도는 에이전트는 되는 모델 하나로도 옮길 수 있다.
  const picksModel =
    choosing &&
    (place === null
      ? models.length > 0
      : models.length > 1 && models.some((entry) => entry.id === model));
  const picksEffort = choosing && (efforts.length > 0 || unavailable);
  return (
    <>
      {modelLabel === "" ? null : (
        <Control
          place="head"
          label={modelLabel}
          name={nameOf(copy.model, modelLabel)}
          hint={planned.reason === undefined ? "" : cardText(planned.reason, copy.hidden)}
          menu={picksModel && <ModelMenu models={models} model={model} onModel={onModel} />}
        />
      )}
      {picksEffort || effort !== null ? (
        <Control
          place="head"
          label={effort === null ? copy.effortUnset : effortLabel}
          name={nameOf(copy.effort, effortLabel)}
          menu={
            picksEffort && (
              <MenuRadioGroup
                value={effort ?? ""}
                onValueChange={(value: string) => onEffort(value || null)}
              >
                <MenuRadioItem value="" closeOnClick>
                  {copy.effortDefault}
                </MenuRadioItem>
                {unavailable && effort !== null ? (
                  <MenuRadioItem value={effort} disabled>
                    {effortLabel}
                  </MenuRadioItem>
                ) : null}
                {efforts.map((id) => (
                  <MenuRadioItem key={id} value={id} closeOnClick>
                    {effortName(copy, id)}
                  </MenuRadioItem>
                ))}
              </MenuRadioGroup>
            )
          }
        />
      ) : null}
      {place && place.kind !== "api" && planned.runtimeModeOptions.length > 0 ? (
        <PermissionControl
          agentId={agent.id}
          runtimeMode={planned.runtimeMode}
          options={planned.runtimeModeOptions}
          nameOf={nameOf}
          onRuntimeMode={onRuntimeMode}
        />
      ) : null}
    </>
  );
}

/** The model a new agent asks for, as the card names it. */
function modelLabelOf(
  { place, blocked, models, model, agent }: Planned,
  modelName: (driver: string | null, model: string | null) => string,
) {
  if (place?.kind === "api") return [place.providerLabel, model].filter(Boolean).join(" · ");
  if (place) return models.find((m) => m.id === model)?.name ?? modelName(place.driver, model);
  // 이 카드에서 이을 공급자는 이은 뒤와 같은 이름으로 부른다.
  const connect = blocked?.connect;
  if (connect) return model === null ? connect.name : modelName(connect.driver, model);
  return [agent.provider, model].filter(Boolean).join(" · ");
}

function ModelMenu(props: {
  readonly models: ReadonlyArray<AgentModelChoice>;
  readonly model: string | null;
  readonly onModel: (model: string) => void;
}) {
  const copy = useInlineCardCopy();
  const groups = new Map<string, Array<AgentModelChoice>>();
  for (const entry of props.models) {
    groups.set(entry.baseId, [...(groups.get(entry.baseId) ?? []), entry]);
  }
  const itemsOf = (models: ReadonlyArray<AgentModelChoice>) =>
    models.map(({ id, name }) => (
      <MenuRadioItem key={id} value={id} closeOnClick>
        {cardText(name, copy.hidden)}
      </MenuRadioItem>
    ));
  return (
    <MenuRadioGroup value={props.model ?? ""} onValueChange={props.onModel}>
      {groups.size > 1
        ? [...groups].map(([baseId, models]) => (
            <MenuGroup key={baseId}>
              <MenuGroupLabel>
                {cardText(models[0]?.baseName ?? baseId, copy.hidden)}
              </MenuGroupLabel>
              {itemsOf(models)}
            </MenuGroup>
          ))
        : itemsOf(props.models)}
    </MenuRadioGroup>
  );
}

function PermissionControl({
  agentId,
  runtimeMode,
  options,
  nameOf,
  onRuntimeMode,
}: {
  readonly agentId: string;
  readonly runtimeMode: RuntimeMode;
  readonly options: ReadonlyArray<RuntimeModeOption>;
  readonly nameOf: (what: string, value: string) => string;
  readonly onRuntimeMode: ((mode: RuntimeMode) => void) | undefined;
}) {
  const copy = useInlineCardCopy();
  const { label, description } =
    options.find((option) => option.mode === runtimeMode) ?? runtimeModeConfig[runtimeMode];
  const marks = { "data-agent-permission": agentId, "data-runtime-mode": runtimeMode };
  if (!onRuntimeMode) {
    return (
      <span {...marks} className={controlLook("head")}>
        <span className="truncate">{label}</span>
      </span>
    );
  }
  return (
    <Menu>
      <Tooltip>
        <TooltipTrigger
          render={
            <MenuTrigger
              render={
                <button
                  type="button"
                  {...marks}
                  aria-label={nameOf(copy.permissions, label)}
                  className={controlLook("head", true)}
                />
              }
            />
          }
        >
          <span className="truncate">{label}</span>
        </TooltipTrigger>
        <TooltipPopup side="top">{`${label}: ${description}`}</TooltipPopup>
      </Tooltip>
      <MenuPopup align="start">
        <ComposerPermissionsSection
          runtimeMode={runtimeMode}
          runtimeModeOptions={options}
          onRuntimeModeChange={onRuntimeMode}
        />
      </MenuPopup>
    </Menu>
  );
}
