import { EnvironmentId, NablaRoutineId, ProviderInstanceId } from "@nabla-engine/contracts";
import * as Schema from "effect/Schema";
import { isNablaEmbedded } from "./nablaEmbedded";
import { readNablaHost } from "./native/host";
import { readEnvironmentRequestId } from "./openEnvironment.logic";

/**
 * `nabla:open` (interface 6, "Open a Nabla place"): the one request the runtime makes of Nabla.
 * It only asks Nabla to show one of its own places, from closed lists, and never carries anything
 * Nabla would write.
 */

/** The ids of Nabla's Settings sections (Nabla's `openSettings`), exactly as the shell takes them. */
export const NABLA_SETTINGS_SECTIONS = [
  "account",
  "appearance",
  "notifications",
  "privacy",
  "chat",
  "voice",
  "new-threads",
  "diffs",
  "projects-git",
  "scheduled-prompts",
  "shortcuts",
  "connect-apps",
  "approvals",
  "spend",
  "api-keys",
  "agent-access",
  "memory",
  "power",
  "browser",
  "computer-use",
  "connect",
  "maintenance",
  "about",
] as const;

export type NablaSettingsSection = (typeof NABLA_SETTINGS_SECTIONS)[number];

/** The sources Nabla's Create project dialog opens on (D697), the engine's Sources rows it takes. */
export const NABLA_PROJECT_SOURCES = ["new", "local", "url", "github"] as const;

export type NablaProjectSource = (typeof NABLA_PROJECT_SOURCES)[number];

/** What a `nabla:open` asks for, without its `type`. */
export type NablaOpenRequest =
  | { readonly place: "settings"; readonly section?: NablaSettingsSection }
  | {
      readonly place: "agents";
      readonly providers?: true;
      readonly agentId?: string;
      /** Only with `agentId`: the person pressed Sign in, so that agent's sign-in opens with it. */
      readonly signIn?: true;
      /** Only with `agentId`: the person pressed Update, so that agent's update opens with it. */
      readonly update?: true;
      /** Only with `signIn`: `agentId` is an agent of this other computer of the person's. */
      readonly environmentId?: string;
    }
  | { readonly place: "teams"; readonly teamId?: string }
  | { readonly place: "usage" }
  | { readonly place: "routines"; readonly routineId?: string }
  | { readonly place: "runs"; readonly runId?: string }
  | { readonly place: "studio"; readonly teamId?: string }
  | {
      readonly place: "workspace";
      readonly action?: "create-project";
      /** Only with `create-project`: the source the dialog opens on. */
      readonly source?: NablaProjectSource;
      /** Only with `create-project`: correlates the handle's `projectCreated` reply to this request. */
      readonly requestId?: string;
    };

export type NablaOpenMessage = { readonly type: "nabla:open" } & NablaOpenRequest;

// A Nabla roster id, as Nabla checks an agent it asks the runtime to open (interface 6).
const NABLA_AGENT_ID = /^[a-z][a-z0-9_-]{0,31}$/;
// A saved team's id, or a workflow's: Nabla keeps both as teams.
const NABLA_TEAM_ID = /^[A-Za-z0-9가-힣_.-]{1,80}$/u;
// A run's id, as Nabla's store checks it.
const NABLA_RUN_ID = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
const MAX_REQUEST_ID_LENGTH = 128;
const CONTROL_CHARACTER = /[\u0000-\u001f\u007f]/u;

const isEnvironmentId = Schema.is(EnvironmentId);
const isNablaRoutineId = Schema.is(NablaRoutineId);
const isProviderInstanceId = Schema.is(ProviderInstanceId);

export function providerRecoveryTarget(pathname: string, search: Record<string, unknown>) {
  const { environmentId, instanceId } = search;
  if (
    !/^\/settings\/providers\/?$/i.test(pathname) ||
    !isEnvironmentId(environmentId) ||
    !isProviderInstanceId(instanceId)
  )
    return null;
  return {
    environmentId,
    instanceId,
    ...(typeof search.providerDriver === "string" ? { driver: search.providerDriver } : {}),
  };
}

interface RecoveryAgent {
  readonly agentId: string;
  readonly name: string;
  readonly instanceId: string | null;
}

// 계정의 실제 연결은 엔진이 받은 목록이 정한다. 이름이나 instanceId 접두사로 추측하지 않는다. `list` 는 그 계정이 있는 컴퓨터의 것이다.
export function providerRecoveryAgents(
  instanceId: string,
  driver: string,
  list: {
    readonly installed: ReadonlyArray<RecoveryAgent & { readonly driver: string | null }>;
    readonly agents: ReadonlyArray<
      RecoveryAgent & { readonly baseDriver: string | null; readonly kind?: string | null }
    >;
  },
): ReadonlyArray<RecoveryAgent> {
  return [
    ...list.installed.filter((agent) => agent.driver === driver),
    ...list.agents.filter(
      (agent) => agent.kind !== "team" && agent.kind !== "squad" && agent.baseDriver === driver,
    ),
  ].filter((agent) => agent.instanceId === instanceId && NABLA_AGENT_ID.test(agent.agentId));
}

const OPTIONAL_KEY: Record<NablaOpenRequest["place"], string | null> = {
  settings: "section",
  agents: "agentId",
  teams: "teamId",
  usage: null,
  routines: "routineId",
  runs: "runId",
  studio: "teamId",
  workspace: "action",
};

// Create project's optional fields.
const SOURCE_KEY = "source";
const REQUEST_ID_KEY = "requestId";

const isValidRequestId = (value: unknown): value is string =>
  typeof value === "string" &&
  value.length > 0 &&
  value.length <= MAX_REQUEST_ID_LENGTH &&
  value === value.trim() &&
  !CONTROL_CHARACTER.test(value);

/**
 * The message when it is exactly one the contract allows, else null: `type`, a `place`, at most
 * that place's one optional field with a value from its closed list, `signIn` or `update` with an
 * `agentId`, `environmentId` with `signIn`, and `source` and `requestId` with `create-project`. The
 * engine checks what it sends with this, and the contract asks the shell to check the same.
 */
export function readNablaOpenMessage(data: unknown): NablaOpenMessage | null {
  if (typeof data !== "object" || data === null || Array.isArray(data)) return null;
  const record = data as { readonly [key: string]: unknown };
  if (record.type !== "nabla:open") return null;
  const place = record.place === "squads" ? "teams" : record.place;
  if (
    place !== "settings" &&
    place !== "agents" &&
    place !== "teams" &&
    place !== "usage" &&
    place !== "routines" &&
    place !== "runs" &&
    place !== "studio" &&
    place !== "workspace"
  ) {
    return null;
  }
  if (place === "agents" && Object.hasOwn(record, "providers")) {
    return record.providers === true && Object.keys(record).length === 3
      ? { type: "nabla:open", place, providers: true }
      : null;
  }
  const optionalKey =
    (place === "teams" || place === "studio") && Object.hasOwn(record, "squadId")
      ? "squadId"
      : OPTIONAL_KEY[place];
  const isCreateProject = place === "workspace" && record.action === "create-project";
  const isOneAgent = place === "agents" && Object.hasOwn(record, "agentId");
  const isSignIn = isOneAgent && Object.hasOwn(record, "signIn");
  const sourceKey = isCreateProject ? SOURCE_KEY : null;
  const requestIdKey = isCreateProject ? REQUEST_ID_KEY : null;
  for (const key of Object.keys(record)) {
    if (
      key !== "type" &&
      key !== "place" &&
      key !== optionalKey &&
      !(isOneAgent && (key === "signIn" || key === "update")) &&
      !(isSignIn && key === "environmentId") &&
      key !== sourceKey &&
      key !== requestIdKey
    ) {
      return null;
    }
  }
  if (optionalKey === null || !Object.hasOwn(record, optionalKey)) {
    return { type: "nabla:open", place };
  }
  const value = record[optionalKey];
  switch (place) {
    case "settings":
      return (NABLA_SETTINGS_SECTIONS as ReadonlyArray<unknown>).includes(value)
        ? { type: "nabla:open", place, section: value as NablaSettingsSection }
        : null;
    case "agents": {
      const signIn = Object.hasOwn(record, "signIn");
      const update = Object.hasOwn(record, "update");
      if ((signIn && record.signIn !== true) || (update && record.update !== true)) return null;
      if ((signIn && update) || typeof value !== "string" || !NABLA_AGENT_ID.test(value)) {
        return null;
      }
      const away = Object.hasOwn(record, "environmentId");
      const environmentId = readEnvironmentRequestId(record.environmentId);
      if (away && (environmentId === null || environmentId !== record.environmentId)) return null;
      return {
        type: "nabla:open",
        place,
        agentId: value,
        ...(signIn ? { signIn: true } : {}),
        ...(update ? { update: true } : {}),
        ...(away && environmentId !== null ? { environmentId } : {}),
      };
    }
    case "runs":
      return typeof value === "string" && NABLA_RUN_ID.test(value)
        ? { type: "nabla:open", place, runId: value }
        : null;
    case "routines":
      return isNablaRoutineId(value) ? { type: "nabla:open", place, routineId: value } : null;
    case "teams":
    case "studio":
      return typeof value === "string" && NABLA_TEAM_ID.test(value)
        ? { type: "nabla:open", place, teamId: value }
        : null;
    case "workspace": {
      if (value !== "create-project") return null;
      let source: NablaProjectSource | undefined;
      if (Object.hasOwn(record, SOURCE_KEY)) {
        const rawSource = record[SOURCE_KEY];
        if (!(NABLA_PROJECT_SOURCES as ReadonlyArray<unknown>).includes(rawSource)) return null;
        source = rawSource as NablaProjectSource;
      }
      let requestId: string | undefined;
      if (Object.hasOwn(record, REQUEST_ID_KEY)) {
        const rawRequestId = record[REQUEST_ID_KEY];
        if (!isValidRequestId(rawRequestId)) return null;
        requestId = rawRequestId;
      }
      return {
        type: "nabla:open",
        place,
        action: value,
        ...(source === undefined ? {} : { source }),
        ...(requestId === undefined ? {} : { requestId }),
      };
    }
    default:
      return null;
  }
}

// The engine's own Settings pages (`/settings/<page>`, the moved ones included) and the Nabla
// place each one opens instead (Nabla platform design 3.4).
const SETTINGS_PAGE_PLACES: Readonly<Record<string, NablaOpenRequest>> = {
  general: { place: "settings", section: "chat" },
  chat: { place: "settings", section: "chat" },
  voice: { place: "settings", section: "voice" },
  "snap-shot": { place: "settings", section: "chat" },
  labs: { place: "settings", section: "chat" },
  beta: { place: "settings", section: "chat" },
  appearance: { place: "settings", section: "appearance" },
  diffs: { place: "settings", section: "diffs" },
  keybindings: { place: "settings", section: "shortcuts" },
  providers: { place: "agents" },
  threads: { place: "settings", section: "new-threads" },
  browser: { place: "settings", section: "browser" },
  integrations: { place: "settings", section: "browser" },
  "computer-use": { place: "settings", section: "computer-use" },
  "scheduled-tasks": { place: "settings", section: "scheduled-prompts" },
  projects: { place: "workspace" },
  archived: { place: "workspace" },
  "source-control": { place: "settings", section: "projects-git" },
  worktrees: { place: "settings", section: "projects-git" },
  maintenance: { place: "settings", section: "maintenance" },
  diagnostics: { place: "settings", section: "maintenance" },
  storage: { place: "settings", section: "maintenance" },
  devices: { place: "settings", section: "connect" },
  connections: { place: "settings", section: "connect" },
  access: { place: "settings", section: "connect" },
  secrets: { place: "settings", section: "about" },
  about: { place: "settings", section: "about" },
  "open-source-licenses": { place: "settings", section: "about" },
};

/**
 * The Nabla place an engine Settings path opens: `/settings` itself, and a page this list does not
 * name, open Settings where the shell left it.
 */
export function nablaPlaceForSettingsPath(pathname: string): NablaOpenRequest {
  const page = /^\/settings\/([^/]+)\/?$/i.exec(pathname)?.[1]?.toLowerCase();
  return page !== undefined && Object.hasOwn(SETTINGS_PAGE_PLACES, page)
    ? SETTINGS_PAGE_PLACES[page]!
    : { place: "settings" };
}

/**
 * Inside Nabla's page, asks Nabla to show one of its places and says whether it asked: only a
 * request the closed lists above allow. On the runtime's own page, nothing.
 */
export function openInNabla(request: NablaOpenRequest, onRecovered?: () => void): boolean {
  const host = readNablaHost();
  if (host === null || !isNablaEmbedded()) return false;
  if (readNablaOpenMessage({ ...request, type: "nabla:open" }) === null) return false;
  if (onRecovered && request.place === "agents" && request.agentId) {
    return host.openPlace(request, onRecovered) !== false;
  }
  const opened = host.openPlace(request);
  if (opened === false && request.place === "agents" && request.providers) {
    return host.openPlace({ place: "agents" }) !== false;
  }
  return true;
}
