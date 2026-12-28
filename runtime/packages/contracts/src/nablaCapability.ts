import * as Schema from "effect/Schema";
import * as SchemaTransformation from "effect/SchemaTransformation";

import {
  isNablaLabelText,
  NablaProfileFields,
  NablaMcpToolSaveInput,
  NABLA_STUDIO_SAVE_TOOLS,
} from "./nabla.ts";
import {
  NablaBuildAgent,
  NablaBuildItem,
  NablaBuildSkill,
  NablaProposalItem,
} from "./nablaBuild.ts";

/** Whether a text holds nothing that looks like a key, a password or a signed address. */
export const isCredentialFreeText = (value: string) =>
  !/(?:\bbearer\s+\S+|\bbasic\s+[a-z0-9+/]{16,}={0,2}\b|(?<![a-z])[a-z]+:\/\/[^/\s]+@|(?:api[_ -]?key|token|password|secret|cookie|authorization)\s*[:=]|\b(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-|eyJ[A-Za-z0-9_-]+\.)[\w.-]{6,})/iu.test(
    value,
  );

export const isNablaCapabilityText = (value: string) =>
  isCredentialFreeText(value) && !/https?:\/\//iu.test(value);

const line = (max: number) =>
  Schema.String.check(
    Schema.makeFilter((value) => isNablaLabelText(value, max) && value.trim().length > 0),
  );
const Key = Schema.String.check(Schema.isPattern(/^[a-z][a-z0-9-]{0,31}$/u));
const AgentId = Schema.String.check(Schema.isPattern(/^[a-z][a-z0-9_-]{0,31}$/u));
const ItemId = Schema.String.check(Schema.isPattern(/^[a-z][a-z0-9_-]{0,63}$/u));
const isItemId = Schema.is(ItemId);
const Status = NablaProposalItem.fields.status;
const CONTROL_CHAR = /[\x00-\x1f\x7f]/u;

// Fallback proposals have no tool schema, so models sometimes emit `tools: []` or line arrays.
const normalizeSkillTools = (value: string | ReadonlyArray<string>): string => {
  if (typeof value === "string") {
    if (CONTROL_CHAR.test(value)) return value;
    const trimmed = value.trim();
    return trimmed.length === 0 ? "none" : trimmed;
  }
  const parts: Array<string> = [];
  for (const item of value) {
    if (CONTROL_CHAR.test(item)) return item;
    const trimmed = item.trim();
    if (trimmed.length > 0) parts.push(trimmed);
  }
  return parts.length === 0 ? "none" : parts.join(", ");
};

const normalizeSkillLines = (value: string | ReadonlyArray<string>): string =>
  typeof value === "string"
    ? value
    : value
        .map((item) => item.trim())
        .filter((item) => item.length > 0)
        .join("\n");

const StringOrLines = Schema.Union([
  Schema.String,
  Schema.Array(Schema.String).check(Schema.isMaxLength(32)),
]);
const SkillTools = StringOrLines.pipe(
  Schema.decodeTo(
    NablaBuildSkill.fields.tools,
    SchemaTransformation.transform({
      decode: normalizeSkillTools,
      encode: (value: string): string | ReadonlyArray<string> => value,
    }),
  ),
);
const SkillProcedure = StringOrLines.pipe(
  Schema.decodeTo(
    NablaBuildSkill.fields.procedure,
    SchemaTransformation.transform({
      decode: normalizeSkillLines,
      encode: (value: string): string | ReadonlyArray<string> => value,
    }),
  ),
);
const SkillChecks = StringOrLines.pipe(
  Schema.decodeTo(
    NablaBuildSkill.fields.checks,
    SchemaTransformation.transform({
      decode: normalizeSkillLines,
      encode: (value: string): string | ReadonlyArray<string> => value,
    }),
  ),
);

const fields = {
  id: ItemId,
  kind: NablaBuildItem.fields.kind,
  mode: NablaBuildItem.fields.mode,
  title: line(60),
  description: line(200),
  icon: Key,
  // Words for the card, as in `nabla_build_agent`. Nabla never keeps them.
  step: NablaBuildItem.fields.step,
  reason: NablaBuildItem.fields.reason,
  tags: Schema.optionalKey(Schema.Array(Key).check(Schema.isMaxLength(8))),
  target_agent_id: Schema.optionalKey(AgentId),
  target_agent_name: Schema.optionalKey(line(80)),
  provider: Schema.optionalKey(Schema.Literals(["mcp", "app", "manual"])),
  template: Schema.optionalKey(Schema.Literals(["filter_lines", "count_matches", "unique_lines"])),
  skill: Schema.optionalKey(
    Schema.Struct({
      whenToUse: NablaBuildSkill.fields.whenToUse,
      tools: SkillTools,
      task: NablaBuildSkill.fields.task,
      procedure: SkillProcedure,
      checks: SkillChecks,
    }),
  ),
};

export const NablaCapabilityItem = Schema.Struct({
  ...fields,
  status: Status,
  error_message: Schema.optionalKey(line(300)),
});
export type NablaCapabilityItem = typeof NablaCapabilityItem.Type;

// 모델은 결과나 승인 상태를 쓸 수 없다. 카드와 실제 쓰기 요청이 같은 입력을 검증한다.
const Pending = Schema.Struct({ ...fields, status: Schema.Literal("pending") }).check(
  Schema.makeFilter((item) => {
    if (item.kind === "skill" && !/^[a-z][a-z0-9_]{0,63}$/u.test(item.id)) return false;
    if (item.kind === "tool" && item.id.length > 32) return false;
    if ((item.skill !== undefined) !== (item.kind === "skill" && item.mode === "create"))
      return false;
    if ((item.template !== undefined) !== (item.kind === "tool" && item.mode === "create"))
      return false;
    if (item.kind === "skill" || item.kind === "tool") return item.provider === undefined;
    return (
      item.mode === "attach" &&
      (item.kind === "app"
        ? item.provider === undefined || item.provider === "app"
        : item.provider !== undefined)
    );
  }),
);

const agent = NablaBuildAgent.fields;
export const NablaBuildCapabilityInput = Schema.Struct({
  version: Schema.Literal(1),
  type: Schema.Literal("capability_suggestion"),
  id: ItemId,
  question: line(300),
  reason: line(300),
  agent: Schema.optionalKey(
    Schema.Struct({
      id: AgentId,
      name: agent.name,
      description: agent.description,
      instructions: agent.instructions,
      access: agent.access,
      delegatable: agent.delegatable,
    }),
  ),
  model: agent.model,
  effort: Schema.optionalKey(Schema.String.check(Schema.isPattern(/^[a-z]{1,16}$/u))),
  items: Schema.Array(Pending).check(Schema.isMaxLength(16)),
}).check(
  Schema.makeFilter((card) => {
    if (!isCredentialFreeText(JSON.stringify(card))) return false;
    const ids = new Set(card.items.map((item) => item.id));
    const targets = new Set(card.items.map((item) => item.target_agent_id).filter(Boolean));
    if (card.agent) targets.add(card.agent.id);
    if (!card.agent && (ids.size === 0 || card.model || card.effort)) return false;
    return ids.size === card.items.length && targets.size <= 1;
  }),
);
export type NablaBuildCapabilityInput = typeof NablaBuildCapabilityInput.Type;

export const NABLA_CAPABILITY_ENDPOINT = "/api/engine/capability-suggestions";

export const NablaCapabilityDecision = Schema.Struct({
  threadId: line(512).check(Schema.makeFilter(isNablaCapabilityText)),
  messageId: line(512).check(Schema.makeFilter(isNablaCapabilityText)),
  action: Schema.Literals(["accept", "dismiss"]),
  suggestion: NablaBuildCapabilityInput,
  item_id: Schema.optionalKey(ItemId),
  selected_ids: Schema.optionalKey(Schema.Array(ItemId).check(Schema.isMaxLength(16))),
  target_agent_id: Schema.optionalKey(AgentId),
  baseAgent: Schema.optionalKey(AgentId),
}).check(
  Schema.makeFilter(
    ({ action, suggestion, item_id, selected_ids = [], target_agent_id, baseAgent }) => {
      if (
        item_id &&
        (suggestion.agent ||
          !suggestion.items.some((item) => item.id === item_id) ||
          (action === "accept" && (selected_ids.length !== 1 || selected_ids[0] !== item_id)))
      )
        return false;
      if (action === "dismiss") return !selected_ids.length && !target_agent_id && !baseAgent;
      const target = suggestion.agent?.id ?? target_agent_id;
      return (
        (suggestion.agent
          ? Boolean(baseAgent && !target_agent_id)
          : Boolean(target_agent_id && !baseAgent && selected_ids.length)) &&
        new Set(selected_ids).size === selected_ids.length &&
        selected_ids.every((id) => suggestion.items.some((item) => item.id === id)) &&
        suggestion.items.every((item) => !item.target_agent_id || item.target_agent_id === target)
      );
    },
  ),
);
export type NablaCapabilityDecision = typeof NablaCapabilityDecision.Type;

export const NablaCapabilityResult = Schema.Struct({
  ...NablaProfileFields,
  version: Schema.Literal(1),
  id: ItemId,
  status: Status,
  error_message: Schema.optionalKey(line(300)),
  items: Schema.Array(
    Schema.Struct({ id: ItemId, status: Status, error_message: Schema.optionalKey(line(300)) }),
  ),
  agentId: Schema.optionalKey(AgentId),
  studio_saved_ids: Schema.optionalKey(Schema.Array(ItemId)),
  attached_ids: Schema.optionalKey(Schema.Array(ItemId)),
  connections: Schema.optionalKey(
    Schema.Array(
      Schema.Struct({
        action: Schema.Literals(["connect", "manual"]),
        agentId: AgentId,
        id: ItemId,
      }),
    ),
  ),
  launch: Schema.optionalKey(
    Schema.Struct({
      action: Schema.Literal("openAgent"),
      agentId: AgentId,
      instanceId: line(128),
    }),
  ),
}).check(Schema.makeFilter((receipt) => isNablaCapabilityText(JSON.stringify(receipt))));
export type NablaCapabilityResult = typeof NablaCapabilityResult.Type;

// 모든 공급자가 전달하는 완료된 답변 하나를 쓴다. 인용, 설명 속 예제, 미완성 스트림은 카드가 아니다.
const decode = Schema.decodeUnknownOption(Schema.fromJsonString(NablaBuildCapabilityInput), {
  onExcessProperty: "error",
});
export function nablaCapabilityOf(message: {
  readonly role: string;
  readonly text: string;
  readonly completed: boolean;
}): NablaBuildCapabilityInput | undefined {
  if (message.role !== "assistant" || !message.completed || message.text.length > 64_000) return;
  const json = /^\x60{3}nabla-capability\r?\n([\s\S]+)\r?\n\x60{3}$/u.exec(
    message.text.trim(),
  )?.[1];
  if (!json) return;
  const result = decode(json);
  return result._tag === "Some" ? result.value : undefined;
}

// 제안을 화면에 투영한다. 승인 가능한 요청 본문은 호스트만 보관한다.
export const NABLA_CAPABILITY_ACTIONS = {
  register_agent: { label: "Create", method: "POST", endpoint: "/api/engine/agents" },
  register_api_agent: { label: "Create", method: "POST", endpoint: "/api/registry/roster" },
  save_structure: { label: "Create", method: "POST", endpoint: "/api/structures" },
  [NABLA_STUDIO_SAVE_TOOLS.skill]: { label: "Add", tool: NABLA_STUDIO_SAVE_TOOLS.skill },
  [NABLA_STUDIO_SAVE_TOOLS.tool]: { label: "Add", tool: NABLA_STUDIO_SAVE_TOOLS.tool },
  capability: { label: "Approve", method: "POST", endpoint: NABLA_CAPABILITY_ENDPOINT },
  connect_app: {
    label: "Connect",
    method: "POST",
    endpoint: "/api/apps/connections",
    status_method: "GET",
    status_endpoint: "/api/apps/agents",
  },
  unsupported: { label: "Unavailable" },
} as const;

export type NablaCapabilityAction = keyof typeof NABLA_CAPABILITY_ACTIONS;
const actionKinds = {
  agent_create: ["register_agent", "register_api_agent", "capability"],
  team_create: ["save_structure"],
  workflow_create: ["save_structure"],
  tool_add: [NABLA_STUDIO_SAVE_TOOLS.tool, "capability"],
  skill_add: [NABLA_STUDIO_SAVE_TOOLS.skill, "capability"],
  plugin_add: ["connect_app", "capability"],
  app_connect: ["connect_app"],
} as const satisfies Record<string, ReadonlyArray<NablaCapabilityAction>>;
export type NablaCapabilityActionKind = keyof typeof actionKinds;

export const NABLA_CAPABILITY_ITEM_KINDS = {
  skill: "skill_add",
  tool: "tool_add",
  app: "app_connect",
  plugin: "plugin_add",
  oss_program: "plugin_add",
} as const satisfies Record<NablaCapabilityItem["kind"], NablaCapabilityActionKind>;

export const NablaCapabilityActionStatus = Schema.Literals([
  "pending",
  "running",
  "succeeded",
  "failed",
  "declined",
]);
export type NablaCapabilityActionStatus = typeof NablaCapabilityActionStatus.Type;

export const NABLA_CAPABILITY_ITEM_STATUS = {
  pending: "pending",
  accepted: "running",
  applied: "succeeded",
  failed: "failed",
  dismissed: "declined",
} as const satisfies Record<NablaCapabilityItem["status"], NablaCapabilityActionStatus>;

export const NABLA_CAPABILITY_CONNECTION_STATUS = {
  idle: "pending",
  needs_connection: "pending",
  connecting: "running",
  needs_sign_in: "running",
  connected: "succeeded",
  failed: "failed",
  cancelled: "declined",
  declined: "declined",
} as const satisfies Record<string, NablaCapabilityActionStatus>;

// 도구 목록을 확인하지 못했으면 대체 쓰기도 허용하지 않는다. 실패·거절은 노출 여부와 무관하다.
export function nablaStudioAction(
  kind: "skill" | "tool",
  exposed: ReadonlySet<string> | undefined,
): NablaCapabilityAction {
  if (!exposed) return "unsupported";
  const name = NABLA_STUDIO_SAVE_TOOLS[kind];
  return exposed.has(name) ? name : "capability";
}

// 이 형식은 채팅 모델의 입력이 아니다. 주소·인증값·원본 오류·실행 인자를 받는 칸이 없다.
export const NablaCapabilityActionCard = Schema.Struct({
  id: NablaMcpToolSaveInput.fields.id,
  kind: Schema.Literals(Object.keys(actionKinds) as NablaCapabilityActionKind[]),
  mode: fields.mode,
  title: fields.title,
  subtitle: Schema.optionalKey(fields.description),
  icon: fields.icon,
  color: Schema.optionalKey(Key),
  head: Schema.optionalKey(Key),
  target_agent_id: fields.target_agent_id,
  target_agent_name: fields.target_agent_name,
  model: Schema.optionalKey(line(128)),
  effort: Schema.optionalKey(Key),
  requires: Schema.optionalKey(
    Schema.Struct({
      apps: Schema.optionalKey(Schema.Array(ItemId).check(Schema.isMaxLength(16))),
      permissions: Schema.optionalKey(Schema.Array(Key).check(Schema.isMaxLength(16))),
    }),
  ),
  action: Schema.Literals(Object.keys(NABLA_CAPABILITY_ACTIONS) as NablaCapabilityAction[]),
  status: NablaCapabilityActionStatus,
  error_message: Schema.optionalKey(line(160)),
  result: Schema.optionalKey(
    Schema.Struct({
      id: NablaMcpToolSaveInput.fields.id,
      agentId: NablaCapabilityResult.fields.agentId,
      launch: NablaCapabilityResult.fields.launch,
      defaultProjectId: Schema.optionalKey(Schema.NullOr(line(128))),
    }),
  ),
}).check(
  Schema.makeFilter((card) => {
    if (
      !isItemId(card.id) &&
      card.action !== NABLA_STUDIO_SAVE_TOOLS.tool &&
      card.action !== NABLA_STUDIO_SAVE_TOOLS.skill &&
      card.action !== "unsupported"
    )
      return false;
    const actions: ReadonlyArray<NablaCapabilityAction> = actionKinds[card.kind];
    if (card.action !== "unsupported" && !actions.includes(card.action)) return false;
    if (card.action === "unsupported" && !["pending", "declined"].includes(card.status))
      return false;
    if (card.kind.endsWith("_create") && card.mode !== "create") return false;
    if ((card.kind === "app_connect" || card.kind === "plugin_add") && card.mode !== "attach")
      return false;
    if (card.kind !== "agent_create" && (card.model || card.effort)) return false;
    if ((card.status === "failed") !== (card.error_message !== undefined)) return false;
    if (
      card.result &&
      (card.status !== "succeeded" ||
        card.result.id !== card.id ||
        (card.result.agentId &&
          card.result.agentId !== (card.kind === "agent_create" ? card.id : card.target_agent_id)))
    )
      return false;
    if (
      card.result?.launch &&
      (card.kind !== "agent_create" ||
        card.result.launch.agentId !== card.result.agentId ||
        card.result.agentId !== card.id ||
        card.result.launch.instanceId !== "nabla-" + card.id)
    )
      return false;
    return [
      card.id,
      card.title,
      card.subtitle,
      card.icon,
      card.color,
      card.target_agent_name,
      card.target_agent_id,
      card.model,
      card.effort,
      card.error_message,
      card.result?.id,
      card.result?.agentId,
      card.result?.launch?.instanceId,
      card.result?.defaultProjectId,
      ...(card.requires?.apps ?? []),
      ...(card.requires?.permissions ?? []),
    ].every((value) => !value || isNablaCapabilityText(value));
  }),
);
export type NablaCapabilityActionCard = typeof NablaCapabilityActionCard.Type;

const decodeCard = Schema.decodeUnknownOption(NablaCapabilityActionCard, {
  onExcessProperty: "error",
});

// 검증 오류에도 원문을 싣지 않는다.
export function decodeNablaCapabilityActionCard(input: unknown): NablaCapabilityActionCard {
  const card = decodeCard(input);
  if (card._tag === "None") throw new Error("Invalid capability card");
  return card.value;
}
