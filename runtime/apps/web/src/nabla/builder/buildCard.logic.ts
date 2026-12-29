import {
  type MessageId,
  NABLA_BUILD_INPUTS,
  NABLA_HARNESS_DRIVER,
  teamToolArguments,
  type NablaBuildStep,
  type NablaBuildTeamInput,
  type NablaBuildToolName,
  type NablaEngineAgent,
  type OrchestrationV2ProjectedTurnItem,
  type OrchestrationV2TurnItem,
} from "@nabla-engine/contracts";
import * as Option from "effect/Option";
import * as Schema from "effect/Schema";

import type { NablaApp, NablaAppTarget } from "../connectApps/appConnections";
import { cardText } from "../inlineCard/inlineCard.logic";
import type { AgentModel, BuilderBase } from "./builderHost";
import { ASK_PREFIX, AWAY_PREFIX, buildToolOf, REPLY_PREFIX } from "./buildItem";

const call = <Tool extends NablaBuildToolName>(tool: Tool) =>
  Schema.Struct({ tool: Schema.Literal(tool), input: NABLA_BUILD_INPUTS[tool] });

// The codec the server reads a call with: a model may send null for a field it leaves out.
const decodeCall = Schema.decodeUnknownOption(
  Schema.toCodecJson(
    Schema.Union([
      call("nabla_build_ask"),
      call("nabla_build_agent"),
      call("nabla_change_agents"),
      call("nabla_build_team"),
      call("nabla_build_workflow"),
      call("nabla_build_tools"),
      call("nabla_build_evals"),
      call("nabla_build_summary"),
      call("nabla_build_swarm"),
      call("nabla_build_test"),
      call("nabla_build_provider"),
    ]),
  ),
);

/** What a builder row asks for; null when the row isn't one, or doesn't carry its whole call. */
export const buildCallOf = (item: OrchestrationV2TurnItem | null | undefined) => {
  if (item?.type !== "dynamic_tool") return null;
  const tool = buildToolOf(item);
  if (!tool || !item.input || typeof item.input !== "object" || Array.isArray(item.input))
    return null;
  const input = teamToolArguments(tool, item.input as Record<string, unknown>);
  return Option.getOrNull(decodeCall({ tool, input }));
};

/** The members that take no work from other agents yet. Approving their team turns that on. */
export const closedMembers = (
  { lead, members }: Pick<NablaBuildTeamInput, "lead" | "members">,
  agents: ReadonlyArray<NablaEngineAgent>,
) =>
  agents.filter(
    ({ agentId, delegatable, refusal }) =>
      !delegatable &&
      refusal === null &&
      agentId !== lead &&
      members.some(({ agent }) => agent === agentId),
  );

/** Whether the chosen model matched Nabla's catalog (`confirmed`) or is an unlisted custom API ID (`unverified`). */
export type AgentModelCatalogStatus = "confirmed" | "unverified";

/** Where a new agent would run, as its card says before the person approves it. */
export interface AgentPlacement extends AgentModel {
  readonly driver: string | null;
  /** The effort in the model's name, where a name says one ("Gemini Neon (High)"). */
  readonly effort?: string;
  readonly providerLabel?: string;
  readonly modelStatus?: AgentModelCatalogStatus;
}

/** Why a card cannot save its requested agent without silently switching provider or model. */
export interface AgentPlacementBlocked {
  readonly reason:
    | "no_base"
    | "not_signed_in"
    | "not_connected"
    | "key_missing"
    | "unsupported_provider"
    | "model_unavailable"
    | "missing_model"
    | "person_only";
  readonly title: string;
  readonly action?: "agents" | "connect";
  /** The installed agent that only needs a sign-in, by its id. */
  readonly signIn?: string;
  /** The provider Nabla can connect from the card, with the id `NablaBuilder.connect` takes. */
  readonly connect?: {
    readonly id: string;
    readonly name: string;
    readonly driver: string | null;
  };
}

export type AgentPlacementResult =
  | { readonly ok: true; readonly placement: AgentPlacement }
  | { readonly ok: false; readonly blocked: AgentPlacementBlocked };

/** What a plan says about where its agent runs. */
export interface PlacementRequest {
  readonly model?: string | undefined;
  readonly provider?: string | undefined;
  readonly delegatable?: boolean | undefined;
}

/** The provider and the model that a card's turn ran on. */
export interface ChatModel {
  readonly driver: string | undefined;
  readonly model: string | undefined;
}

const API_PROVIDER_LABELS: Readonly<Record<string, string>> = {
  anthropic: "Anthropic",
  openai: "OpenAI",
  google: "Google",
  xai: "xAI",
  deepseek: "DeepSeek",
  openrouter: "OpenRouter",
  sakana: "Sakana AI",
};

const ENGINE_PROVIDERS: Readonly<
  Record<string, { readonly driver: string; readonly label: string }>
> = {
  claude: { driver: "claudeAgent", label: "Claude Code" },
  codex: { driver: "codex", label: "Codex" },
  antigravity: { driver: "antigravity", label: "Antigravity" },
};

const PROVIDER_ALIASES: Readonly<Record<string, string>> = {
  grok: "xai",
  gemini: "google",
  kimi: "moonshot",
  claudeagent: "claude",
  "claude-code": "claude",
  agy: "antigravity",
  dsh: "deepseek",
  "deepseek-harness": "deepseek",
  "deepseek harness": "deepseek",
};

// A company's own plan runs its models without a key.
const COMPANY_PLANS: Readonly<Record<string, string>> = {
  anthropic: "claude",
  openai: "codex",
  google: "antigravity",
};

const KIMI_MODEL_PREFIX = /^(?:kimi|moonshot)(?:[-_/:\s]|$)/u;
const INVALID_MODEL_CHARS = /[\s\u0000-\u001f\u007f]/u;

const isApiBase = (base: BuilderBase) => base.kind === "api";
const isUsable = (base: BuilderBase) => base.ready && base.disabled !== true;

/** A coding agent that Nabla starts itself, such as DeepSeek Harness. */
const isCodingAgent = (base: BuilderBase) =>
  !isApiBase(base) && base.driver === NABLA_HARNESS_DRIVER;

const canonicalProvider = (raw: string | undefined): string => {
  const lower = raw?.trim().toLowerCase() ?? "";
  if (lower.length === 0) return "";
  return PROVIDER_ALIASES[lower] ?? lower;
};

/** Chat lists a second account by its id with "hub-" before it, and shows its name. */
const isAccount = (base: BuilderBase, asked: string) =>
  [base.id, `hub-${base.id}`, base.name].some((name) => name.toLowerCase() === asked) ||
  (isCodingAgent(base) && canonicalProvider(base.provider) === asked);

const inferFixedApiProvider = (model: string): string | null => {
  const lower = model.toLowerCase();
  if (lower.startsWith("deepseek")) return "deepseek";
  if (lower.startsWith("grok")) return "xai";
  if (lower.startsWith("gemini")) return "google";
  if (lower.startsWith("sakana") || lower.startsWith("fugu")) return "sakana";
  if (lower.startsWith("claude")) return "anthropic";
  if (lower.startsWith("gpt-")) return "openai";
  return null;
};

const inferApiProvider = (model: string): string | null => {
  const lower = model.toLowerCase();
  if (lower.startsWith("openrouter/") || (model.includes("/") && !lower.startsWith("opencode/"))) {
    return "openrouter";
  }
  return inferFixedApiProvider(model);
};

interface ModelHit {
  readonly base: BuilderBase;
  readonly model: BuilderBase["models"][number];
  readonly effort?: string | undefined;
}

const slug = (name: string) =>
  name
    .toLowerCase()
    .replace(/[^a-z0-9]+/gu, "-")
    .replace(/^-|-$/gu, "");

/** Antigravity says a model and its effort in one: `gemini-4-neon-high` or "Gemini Neon (High)". */
const readAntigravityName = ({ base, model }: ModelHit, text: string): ModelHit | undefined => {
  const wanted = slug(text);
  const names = [slug(model.id), slug(model.name)];
  if (base.driver !== "antigravity") return undefined;
  if (names.includes(wanted)) return { base, model };
  const effort = model.efforts?.find((level) =>
    names.some((name) => wanted === `${name}-${level}`),
  );
  return effort === undefined ? undefined : { base, model, effort };
};

/** DeepSeek Harness says who serves a model first: `deepseek-official/deepseek-v4-pro`. */
const readCodingAgentName = ({ base, model }: ModelHit, text: string): ModelHit | undefined => {
  if (!isCodingAgent(base)) return undefined;
  const names = [model.id.slice(model.id.lastIndexOf("/") + 1), model.name];
  return names.some((name) => slug(name) === slug(text)) ? { base, model } : undefined;
};

/** Exact catalog match only (id or display name, case-insensitive) — never fuzzy-substitutes another model. */
const findModelChoice = (pool: ReadonlyArray<BuilderBase>, text: string): ModelHit | undefined => {
  const name = text.trim().toLowerCase();
  if (name.length === 0) return undefined;
  const choices = pool.flatMap((base) => base.models.map((model) => ({ base, model })));
  return (
    choices.find(
      ({ model }) => model.id.toLowerCase() === name || model.name.toLowerCase() === name,
    ) ??
    choices
      .flatMap(
        (choice) => readAntigravityName(choice, name) ?? readCodingAgentName(choice, name) ?? [],
      )
      .at(0)
  );
};

const isDiscontinuedOn = (base: BuilderBase, text: string) => {
  const name = text.trim().toLowerCase();
  return (
    name.length > 0 && (base.discontinued ?? []).some((id) => id.trim().toLowerCase() === name)
  );
};

const findDiscontinued = (pool: ReadonlyArray<BuilderBase>, text: string) =>
  pool.find((base) => isDiscontinuedOn(base, text));

const enginePlacement = (
  base: BuilderBase,
  model: ModelHit["model"] | undefined,
  effort?: string,
): AgentPlacementResult => ({
  ok: true,
  placement: {
    base: base.id,
    driver: base.driver,
    kind: "engine",
    ...(base.provider === undefined ? {} : { provider: base.provider }),
    model: model?.id ?? null,
    ...(effort === undefined ? {} : { effort }),
    modelStatus: "confirmed",
  },
});

const apiPlacement = (
  base: BuilderBase,
  provider: string,
  exactModel: string,
  modelStatus: AgentModelCatalogStatus,
): AgentPlacementResult => ({
  ok: true,
  placement: {
    base: base.id,
    driver: base.driver,
    kind: "api",
    provider,
    providerLabel: base.name,
    model: exactModel,
    modelStatus,
  },
});

const blocked = (
  reason: AgentPlacementBlocked["reason"],
  title: string,
  action?: AgentPlacementBlocked["action"],
  signIn?: BuilderBase,
): AgentPlacementResult => ({
  ok: false,
  blocked: {
    reason,
    title,
    ...(action === undefined ? {} : { action }),
    ...(signIn === undefined ? {} : { signIn: signIn.id }),
  },
});

/** What an installed agent that isn't ready needs first: Nabla's own window, where it has one. */
const notReady = (base: BuilderBase | undefined, label: string): AgentPlacementResult =>
  base?.connect === undefined
    ? blocked("not_signed_in", `Sign in to ${label} first`, "agents", base)
    : {
        ok: false,
        blocked: {
          reason: "not_connected",
          title: `Connect ${label} first`,
          action: "connect",
          connect: { id: base.connect, name: label, driver: base.driver ?? null },
        },
      };

const takesNoWork = ({ name }: BuilderBase) =>
  blocked("person_only", `${name} agents can't work for other agents yet`, "agents");

/** Whether the plan means DeepSeek Harness itself, by its name or by its own id of a model. */
const namesCodingAgent = (base: BuilderBase, { provider, model }: PlacementRequest) => {
  const asked = provider?.trim().toLowerCase() ?? "";
  const wanted = model?.trim().toLowerCase() ?? "";
  return (
    (Object.hasOwn(PROVIDER_ALIASES, asked) &&
      canonicalProvider(asked) === canonicalProvider(base.provider)) ||
    base.models.some(({ id }) => id.toLowerCase() === wanted)
  );
};

/**
 * The bases a plan can use. A company's name means the coding agent that Nabla starts for it, also
 * before it is connected: agents on the company's API key don't work in Chat. The key serves only
 * what the coding agent can't, unless the plan names that agent itself.
 */
const basesFor = (all: ReadonlyArray<BuilderBase>, request: PlacementRequest) => {
  const model = request.model?.trim() ?? "";
  const companyOf = ({ provider }: BuilderBase) => canonicalProvider(provider);
  const able = all.filter(
    (base) => !(isCodingAgent(base) && base.personOnly === true && request.delegatable === true),
  );
  const served = new Set(
    able
      .filter(
        (base) =>
          isCodingAgent(base) &&
          (namesCodingAgent(base, request) ||
            (base.disabled !== true &&
              (model === "" || findModelChoice([base], model) !== undefined))),
      )
      .map(companyOf),
  );
  const onKey = new Set(able.filter((base) => isApiBase(base) && isUsable(base)).map(companyOf));
  return able.filter((base) => {
    if (isApiBase(base)) return !served.has(companyOf(base));
    return !isCodingAgent(base) || served.has(companyOf(base)) || !onKey.has(companyOf(base));
  });
};

const checkApiModelSupport = (
  apiBase: BuilderBase,
  wantedProvider: string,
  wantedModel: string,
  allBases: ReadonlyArray<BuilderBase>,
):
  | {
      readonly ok: true;
      readonly exactModel: string;
      readonly modelStatus: AgentModelCatalogStatus;
    }
  | { readonly ok: false; readonly blocked: AgentPlacementBlocked } => {
  const unavailable = (
    title: string,
  ): { readonly ok: false; readonly blocked: AgentPlacementBlocked } => ({
    ok: false,
    blocked: { reason: "model_unavailable", title },
  });
  if (isDiscontinuedOn(apiBase, wantedModel))
    return unavailable("That model is no longer supported");
  const exactHit = findModelChoice([apiBase], wantedModel);
  if (exactHit !== undefined) {
    return { ok: true, exactModel: exactHit.model.id, modelStatus: "confirmed" };
  }
  if (wantedProvider !== "openrouter" && KIMI_MODEL_PREFIX.test(wantedModel.toLowerCase())) {
    return {
      ok: false,
      blocked: { reason: "unsupported_provider", title: "Kimi agents aren't ready yet" },
    };
  }
  const notOnBase = `That model isn't available on ${apiBase.name}`;
  if (wantedModel.length > 128 || INVALID_MODEL_CHARS.test(wantedModel))
    return unavailable(notOnBase);
  if (wantedProvider !== "openrouter") {
    const prefixed = inferFixedApiProvider(wantedModel);
    const otherBases = allBases.filter(
      (other) => other !== apiBase && canonicalProvider(other.provider) !== wantedProvider,
    );
    if (
      wantedModel.includes("/") ||
      (prefixed !== null && prefixed !== wantedProvider) ||
      findModelChoice(otherBases, wantedModel) !== undefined ||
      findDiscontinued(otherBases, wantedModel) !== undefined
    ) {
      return unavailable(notOnBase);
    }
  }
  return { ok: true, exactModel: wantedModel, modelStatus: "unverified" };
};

/**
 * Resolves where a new agent runs without ever silently switching an explicit provider or model.
 * Unsupported, discontinued, or disconnected explicit picks return a short plain one-line block reason.
 */
export function resolveAgentPlacement(
  all: ReadonlyArray<BuilderBase>,
  requested: PlacementRequest,
  chat: ChatModel,
): AgentPlacementResult {
  const bases = basesFor(all, requested);
  // Several coding agents share one driver, so it doesn't say which of them the chat runs on.
  const runsChat = (base: BuilderBase) => !isCodingAgent(base) && base.driver === chat.driver;
  const byChatDriver = (left: BuilderBase, right: BuilderBase) =>
    Number(runsChat(right)) - Number(runsChat(left));
  const engineBases = bases.filter((base) => !isApiBase(base)).toSorted(byChatDriver);
  const readyEngines = engineBases.filter(isUsable);
  const apiBases = bases.filter(isApiBase);
  const readyApis = apiBases.filter(isUsable);

  const wantedProvider = canonicalProvider(requested.provider);
  const wantedModel = requested.model?.trim() ?? "";
  const leftOut = all.find((base) => base.personOnly === true && !bases.includes(base));
  if (leftOut !== undefined && namesCodingAgent(leftOut, requested)) {
    return takesNoWork(leftOut);
  }

  if (wantedProvider.length > 0) {
    const plan = COMPANY_PLANS[wantedProvider];
    if (
      plan !== undefined &&
      !readyApis.some((base) => canonicalProvider(base.provider) === wantedProvider)
    ) {
      const onPlan = resolveAgentPlacement(all, { ...requested, provider: plan }, chat);
      if (onPlan.ok) return onPlan;
    }
    if (wantedProvider === "moonshot") {
      return blocked("unsupported_provider", "Kimi agents aren't ready yet");
    }
    if (wantedProvider === "custom") {
      return blocked("unsupported_provider", "Set up custom providers in Agent Hub", "agents");
    }
    const engineSpec = ENGINE_PROVIDERS[wantedProvider];
    const allMatching = engineBases.filter((base) =>
      engineSpec === undefined
        ? isAccount(base, wantedProvider)
        : base.driver === engineSpec.driver,
    );
    const label = engineSpec?.label ?? allMatching[0]?.name;
    if (label !== undefined) {
      const enabledMatching = allMatching.filter((base) => base.disabled !== true);
      if (allMatching.length > 0 && enabledMatching.length === 0) {
        return blocked("model_unavailable", `${label} is turned off in Agent Hub`, "agents");
      }
      if (wantedModel.length > 0 && findDiscontinued(enabledMatching, wantedModel) !== undefined) {
        return blocked("model_unavailable", "That model is no longer supported");
      }
      const matching = enabledMatching.filter((base) => base.ready);
      const first = matching[0];
      if (first === undefined) return notReady(enabledMatching[0], label);
      if (wantedModel.length === 0) {
        return enginePlacement(first, first.models[0]);
      }
      const hit = findModelChoice(matching, wantedModel);
      if (hit === undefined) {
        return blocked("model_unavailable", `That model isn't available on ${label}`);
      }
      return enginePlacement(hit.base, hit.model, hit.effort);
    }
    const apiLabel = API_PROVIDER_LABELS[wantedProvider];
    if (apiLabel !== undefined) {
      const apiBase = apiBases.find((base) => canonicalProvider(base.provider) === wantedProvider);
      if (apiBase === undefined) {
        return blocked("unsupported_provider", `${apiLabel} isn't available here yet`);
      }
      if (apiBase.disabled === true) {
        return blocked("model_unavailable", `${apiBase.name} is turned off in Agent Hub`, "agents");
      }
      if (wantedModel.length > 0) {
        const support = checkApiModelSupport(apiBase, wantedProvider, wantedModel, bases);
        if (!support.ok) return support;
        if (!apiBase.ready) {
          return blocked(
            "key_missing",
            `Add your ${apiBase.name} key in Agent Hub first`,
            "connect",
          );
        }
        return apiPlacement(apiBase, wantedProvider, support.exactModel, support.modelStatus);
      }
      if (!apiBase.ready) {
        return blocked("key_missing", `Add your ${apiBase.name} key in Agent Hub first`, "connect");
      }
      return blocked("missing_model", `Choose a ${apiBase.name} model first`);
    }
    return blocked("unsupported_provider", "That provider isn't supported yet");
  }

  if (wantedModel.length > 0) {
    if (KIMI_MODEL_PREFIX.test(wantedModel.toLowerCase())) {
      return blocked("unsupported_provider", "Kimi agents aren't ready yet");
    }
    const readyEngineHit = findModelChoice(readyEngines, wantedModel);
    if (readyEngineHit !== undefined) {
      return enginePlacement(readyEngineHit.base, readyEngineHit.model, readyEngineHit.effort);
    }
    const readyApiExact = findModelChoice(readyApis, wantedModel);
    if (readyApiExact !== undefined) {
      return apiPlacement(
        readyApiExact.base,
        canonicalProvider(readyApiExact.base.provider) || readyApiExact.base.id,
        readyApiExact.model.id,
        "confirmed",
      );
    }
    if (findDiscontinued(bases, wantedModel) !== undefined) {
      return blocked("model_unavailable", "That model is no longer supported");
    }
    const disabledHit = findModelChoice(
      bases.filter((base) => base.disabled === true),
      wantedModel,
    );
    if (disabledHit !== undefined) {
      return blocked(
        "model_unavailable",
        `${disabledHit.base.name} is turned off in Agent Hub`,
        "agents",
      );
    }
    const signedOutHit = findModelChoice(
      engineBases.filter((base) => !base.ready && base.disabled !== true),
      wantedModel,
    );
    if (signedOutHit !== undefined) return notReady(signedOutHit.base, signedOutHit.base.name);
    const unreadyApiHit = findModelChoice(
      apiBases.filter((base) => !base.ready && base.disabled !== true),
      wantedModel,
    );
    if (unreadyApiHit !== undefined) {
      return blocked(
        "key_missing",
        `Add your ${unreadyApiHit.base.name} key in Agent Hub first`,
        "connect",
      );
    }
    if (wantedModel.length <= 128 && !INVALID_MODEL_CHARS.test(wantedModel)) {
      const inferred = inferApiProvider(wantedModel);
      if (inferred !== null) {
        const apiBase = apiBases.find((base) => canonicalProvider(base.provider) === inferred);
        if (apiBase !== undefined) {
          if (apiBase.disabled === true) {
            return blocked(
              "model_unavailable",
              `${apiBase.name} is turned off in Agent Hub`,
              "agents",
            );
          }
          const dualUseProvider = inferred === "anthropic" || inferred === "openai";
          if (!apiBase.ready) {
            if (dualUseProvider) {
              return blocked("model_unavailable", "That model isn't available here");
            }
            return blocked(
              "key_missing",
              `Add your ${apiBase.name} key in Agent Hub first`,
              "connect",
            );
          }
          const support = checkApiModelSupport(apiBase, inferred, wantedModel, bases);
          if (!support.ok) return support;
          return apiPlacement(apiBase, inferred, support.exactModel, support.modelStatus);
        }
      }
    }
    return blocked("model_unavailable", "That model isn't available here");
  }

  const first = readyEngines[0];
  if (first === undefined) {
    return leftOut !== undefined && isUsable(leftOut)
      ? takesNoWork(leftOut)
      : blocked(
          "no_base",
          "Connect a provider first",
          "agents",
          engineBases.find(
            (base) => !base.ready && base.disabled !== true && base.connect === undefined,
          ),
        );
  }
  const chatHit =
    chat.model === undefined || chat.model.trim().length === 0
      ? undefined
      : findModelChoice(readyEngines, chat.model);
  const chosen = chatHit ?? { base: first, model: first.models[0] };
  return enginePlacement(chosen.base, chosen.model);
}

/**
 * Where a planned agent runs once the person may have picked another model on its card. The plan's
 * provider holds for the plan's own model; a picked one may be another company's.
 */
export function placePicked(
  bases: ReadonlyArray<BuilderBase>,
  { provider, delegatable, ...plan }: PlacementRequest,
  picked: string | null | undefined,
  chat: ChatModel,
): AgentPlacementResult {
  const model = picked ?? plan.model;
  const planned = resolveAgentPlacement(bases, { model, provider, delegatable }, chat);
  return planned.ok || model === undefined || model === plan.model
    ? planned
    : resolveAgentPlacement(bases, { model, delegatable }, chat);
}

/**
 * The model asked for (never silently substituted), or else the chat's own when none was asked.
 * Null when the requested provider/model is unavailable or no signed-in base is ready.
 */
export function placeAgent(
  bases: ReadonlyArray<BuilderBase>,
  wanted: string | undefined,
  chat: ChatModel,
  provider?: string | undefined,
): AgentPlacement | null {
  const result = resolveAgentPlacement(bases, { model: wanted, provider }, chat);
  return result.ok ? result.placement : null;
}

/** How an agent stands with an app, as Integrations says, and why it can't use it. */
export function appStanding(
  catalog: ReadonlyArray<NablaApp> | null,
  { appId, agentId }: NablaAppTarget,
) {
  const app = catalog?.find(({ id }) => id === appId);
  const status = app?.agents[agentId];
  const missing = catalog !== null && app === undefined ? "Not in Nabla yet" : null;
  return {
    app,
    state: status?.state ?? "idle",
    problem: status?.state === "failed" ? status.reason : (app?.unavailable ?? missing),
    canRetry: status?.state === "failed" && status.code !== "agent_unsupported",
  };
}

/** Why an app isn't connected. Integrations' reasons often name the app themselves. */
export const reasonFor = (name: string, problem: string) =>
  problem.includes(name) ? problem : `${name}: ${problem}`;

/** Nabla keeps all evals in one list, so a new one's id says what it is for. */
export const evalIdFor = (targetId: string, id: string) =>
  `${targetId
    .toLowerCase()
    .replace(/[^a-z0-9]+/gu, "_")
    .slice(0, 31)}_${id}`;

interface FlowStep {
  readonly id: string;
  readonly after: ReadonlyArray<string>;
}

/** A planned workflow's steps, each with what it waits for: the step before it unless it says. */
export const stepsInOrder = (steps: ReadonlyArray<NablaBuildStep>) =>
  steps.map((step, index) => {
    const before = steps[index - 1];
    return { ...step, after: step.after ?? (before === undefined ? [] : [before.id]) };
  });

/** Steps side by side in a column can run together; each waits only for columns before its own. */
export function flowColumns<Step extends FlowStep>(
  steps: ReadonlyArray<Step>,
): ReadonlyArray<ReadonlyArray<Step>> {
  const columnOf = new Map<string, number>();
  const columns: Array<Array<Step>> = [];
  for (const step of steps) {
    const column = Math.max(-1, ...step.after.map((id) => columnOf.get(id) ?? -1)) + 1;
    columnOf.set(step.id, column);
    (columns[column] ??= []).push(step);
  }
  return columns;
}

interface CheckedStep extends FlowStep {
  readonly sendBack?: { readonly to: string; readonly rounds?: number | undefined } | undefined;
  readonly approval?: string | undefined;
}

/** How often a check may send the work back unless the plan says. */
const ROUNDS = 2;

/**
 * A workflow's lines. A wait that a longer chain already makes is left out, as is one Nabla can't
 * place. The person is asked on the last line into a step, since the step waits for all of them.
 */
export function flowLinks(steps: ReadonlyArray<CheckedStep>) {
  const known = new Map(steps.map((step) => [step.id, step]));
  const waitsFor = (id: string, wanted: string) => {
    const seen = new Set<string>();
    const ahead = [id];
    for (let next = ahead.pop(); next !== undefined; next = ahead.pop()) {
      if (seen.has(next)) continue;
      seen.add(next);
      for (const before of known.get(next)?.after ?? []) {
        if (before === wanted) return true;
        ahead.push(before);
      }
    }
    return false;
  };
  return steps.flatMap(({ id, after, approval, sendBack }) => [
    ...after.flatMap((from, index) => {
      const asks = index === after.length - 1 ? approval : undefined;
      const implied = after.some((other) => other !== from && waitsFor(other, from));
      return !known.has(from) || (implied && asks === undefined) ? [] : [{ from, to: id, asks }];
    }),
    ...(sendBack && known.has(sendBack.to)
      ? [{ from: id, to: sendBack.to, back: true, rounds: sendBack.rounds ?? ROUNDS }]
      : []),
  ]);
}

const listed = (names: ReadonlyArray<string>) =>
  [...new Set(names)].map((name) => cardText(name, "Hidden")).join(", ");

/**
 * A card's reply in the chat: what was made, then what was left out. The reasons follow on lines of
 * their own, which only the agent reads (`shownText`).
 */
export const outcomeText = (
  made: ReadonlyArray<string>,
  left: ReadonlyArray<string> = [],
  reasons: ReadonlyArray<string> = [],
) =>
  [
    [
      ...(made.length > 0 ? [`✓ ${listed(made)}`] : []),
      ...(left.length > 0 ? [`✕ ${listed(left)}`] : []),
    ].join("  "),
    ...reasons.filter((reason) => cardText(reason, "") !== ""),
  ].join("\n");

/** Whether what a card shows exists now, going by its reply. */
export const outcomeMark = (reply: string | null) =>
  reply === null ? undefined : reply.startsWith("✓") ? "ok" : "err";

/** Which labels a reply names, given in the order the reply joined them. */
export function labelsIn(reply: string, labels: ReadonlyArray<string>): ReadonlySet<string> {
  const named = new Set<string>();
  // What was left out, and why, comes after what was made.
  let rest = (reply.split(/\n| {2}✕ /u, 1)[0] ?? "").replace(/^✓ /u, "");
  for (const label of labels) {
    if (rest !== label && !rest.startsWith(`${label}, `)) continue;
    named.add(label);
    rest = rest.slice(label.length + 2);
  }
  return named;
}

export function toggled(picked: ReadonlySet<string>, label: string): ReadonlySet<string> {
  const next = new Set(picked);
  if (!next.delete(label)) next.add(label);
  return next;
}

/** Marks a message as the reply to one card, so the card knows it was answered. */
export const replyPrefix = (itemId: string) => `${REPLY_PREFIX}${itemId}:`;

/**
 * What became of a card: the text of its own reply, else the person's last message that closed it,
 * and neither while it waits. Any message of theirs answers a question. A plan closes only on one
 * they wrote where they could have pressed it: not on a phone, in a terminal or on another computer.
 * A request from a card's part answers no card, and neither does a compaction Nabla sent for them.
 */
export function answerTo(
  rows: ReadonlyArray<Pick<OrchestrationV2ProjectedTurnItem, "position" | "item">>,
  card: Pick<OrchestrationV2ProjectedTurnItem, "position" | "item">,
): { readonly reply?: string; readonly closedBy?: MessageId } {
  const question = buildToolOf(card.item) === "nabla_build_ask";
  let closedBy: MessageId | undefined;
  for (const { position, item } of rows) {
    if (position <= card.position || item.type !== "user_message" || item.createdBy !== "user") {
      continue;
    }
    const { messageId } = item;
    if (messageId.startsWith(ASK_PREFIX) || item.idleCompaction !== undefined) continue;
    if (messageId.startsWith(replyPrefix(card.item.id))) return { reply: item.text };
    const beside = item.creationSource === "web" && !messageId.startsWith(AWAY_PREFIX);
    if (question || beside) closedBy = messageId;
  }
  return closedBy === undefined ? {} : { closedBy };
}
