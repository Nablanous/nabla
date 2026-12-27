import { useAtomValue } from "@effect/atom-react";
import { Atom } from "effect/reactivity";

import { appAtomRegistry } from "../rpc/atomRegistry";

/** One organization Nabla reports (interface 6, `nabla:orgs`). */
export interface NablaOrganization {
  readonly id: string;
  readonly name: string;
}

/** One of MY engine threads that belongs to an organization project. */
export interface NablaOrgThread {
  readonly threadId: string;
  readonly orgId: string;
  readonly projectName: string;
}

export type NablaTeamSessionState = "running" | "waiting" | "idle" | "done";

/** A TEAMMATE's session in an organization project. */
export interface NablaTeamSession {
  readonly id: string;
  readonly orgId: string;
  readonly projectName: string;
  readonly title: string;
  readonly person: { readonly name: string; readonly initials: string };
  readonly agent: { readonly name: string };
  readonly state: NablaTeamSessionState;
  readonly updatedAt: string;
}

/** What the last valid `nabla:orgs` said. */
export interface NablaOrgs {
  readonly organizations: ReadonlyArray<NablaOrganization>;
  readonly threads: ReadonlyArray<NablaOrgThread>;
  readonly sessions: ReadonlyArray<NablaTeamSession>;
}

// 계약(interface 6 "Organization region")의 상한. 하나라도 넘으면 메시지 전체를 버린다.
const NABLA_ORGS_LIMITS = {
  organizations: 20,
  threads: 500,
  sessions: 200,
  orgId: 64,
  orgName: 80,
  threadId: 512,
  projectName: 80,
  sessionId: 128,
  title: 120,
  personName: 60,
  initials: 3,
  agentName: 60,
} as const;

const SESSION_STATES: ReadonlySet<string> = new Set(["running", "waiting", "idle", "done"]);
const SESSION_ID_PATTERN = /^[A-Za-z0-9._:-]+$/;
const ISO_TIME_PATTERN =
  /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,9})?)?(?:Z|[+-]\d{2}:\d{2})$/;
// 제어 문자는 어떤 필드에도 들어오지 않는다(줄바꿈 포함: U+2028 줄 구분자와 U+2029 문단 구분자도).
// 방향 덮어쓰기·격리·표지도 막는다: 동료가 정한 제목이 행이나 빵부스러기 글자 순서를 뒤집어
// 다른 글처럼 보이게 할 수 있다. 소스에 보이지 않는 글자를 두지 않도록 전부 이스케이프로 쓴다.
const CONTROL_CHARACTERS =
  /[\u0000-\u001f\u007f-\u009f\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]/;

type Fields = { readonly [key: string]: unknown };

/** A plain object whose keys are exactly `keys`, else null. */
function exactRecord(value: unknown, keys: ReadonlyArray<string>): Fields | null {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return null;
  const prototype = Object.getPrototypeOf(value);
  if (prototype !== Object.prototype && prototype !== null) return null;
  const own = Object.keys(value);
  if (own.length !== keys.length || !keys.every((key) => Object.hasOwn(value, key))) return null;
  return value as Fields;
}

/** A string of 1 to `max` characters (code points) with no control character and no edge space. */
function text(value: unknown, max: number): string | null {
  if (typeof value !== "string") return null;
  const length = [...value].length;
  return length > 0 && length <= max && value.trim() === value && !CONTROL_CHARACTERS.test(value)
    ? value
    : null;
}

function list(value: unknown, max: number): ReadonlyArray<unknown> | null {
  return Array.isArray(value) && value.length <= max ? value : null;
}

/** Every item read by `read`, or null when one does not read or two share a key. */
function readAll<T>(
  items: ReadonlyArray<unknown>,
  read: (item: unknown) => T | null,
  keyOf: (item: T) => string,
): ReadonlyArray<T> | null {
  const out: T[] = [];
  const seen = new Set<string>();
  for (const item of items) {
    const parsed = read(item);
    if (parsed === null) return null;
    const key = keyOf(parsed);
    if (seen.has(key)) return null;
    seen.add(key);
    out.push(parsed);
  }
  return out;
}

/**
 * The organizations, my organization threads and my teammates' sessions of a `nabla:orgs` payload
 * from Nabla's host (interface 6), else null. Strict: a key the contract does not name, at any level, a value of
 * another shape, a list over its limit, a duplicate id, or a thread or session of an organization
 * the message does not list, and the whole message is dropped.
 */
export function readNablaOrgsPayload(data: unknown): NablaOrgs | null {
  const message = exactRecord(data, ["type", "version", "organizations", "threads", "sessions"]);
  if (message === null || message.type !== "nabla:orgs" || message.version !== 1) return null;
  const L = NABLA_ORGS_LIMITS;
  const organizationItems = list(message.organizations, L.organizations);
  const threadItems = list(message.threads, L.threads);
  const sessionItems = list(message.sessions, L.sessions);
  if (organizationItems === null || threadItems === null || sessionItems === null) return null;

  const organizations = readAll(
    organizationItems,
    (item): NablaOrganization | null => {
      const fields = exactRecord(item, ["id", "name"]);
      const id = text(fields?.id, L.orgId);
      const name = text(fields?.name, L.orgName);
      return id === null || name === null ? null : { id, name };
    },
    (organization) => organization.id,
  );
  if (organizations === null) return null;
  const orgIds = new Set(organizations.map((organization) => organization.id));
  const orgId = (value: unknown) => (typeof value === "string" && orgIds.has(value) ? value : null);

  const threads = readAll(
    threadItems,
    (item): NablaOrgThread | null => {
      const fields = exactRecord(item, ["threadId", "orgId", "projectName"]);
      const threadId = text(fields?.threadId, L.threadId);
      const org = orgId(fields?.orgId);
      const projectName = text(fields?.projectName, L.projectName);
      return threadId === null || org === null || projectName === null
        ? null
        : { threadId, orgId: org, projectName };
    },
    (thread) => thread.threadId,
  );
  if (threads === null) return null;

  const sessions = readAll(
    sessionItems,
    (item): NablaTeamSession | null => {
      const fields = exactRecord(item, [
        "id",
        "orgId",
        "projectName",
        "title",
        "person",
        "agent",
        "state",
        "updatedAt",
      ]);
      if (fields === null) return null;
      const id = text(fields.id, L.sessionId);
      const org = orgId(fields.orgId);
      const projectName = text(fields.projectName, L.projectName);
      const title = text(fields.title, L.title);
      const person = exactRecord(fields.person, ["name", "initials"]);
      const personName = text(person?.name, L.personName);
      const initials = text(person?.initials, L.initials);
      const agent = exactRecord(fields.agent, ["name"]);
      const agentName = text(agent?.name, L.agentName);
      const state = typeof fields.state === "string" ? fields.state : "";
      const updatedAt = typeof fields.updatedAt === "string" ? fields.updatedAt : "";
      if (
        id === null ||
        !SESSION_ID_PATTERN.test(id) ||
        org === null ||
        projectName === null ||
        title === null ||
        personName === null ||
        initials === null ||
        agentName === null ||
        !SESSION_STATES.has(state) ||
        !ISO_TIME_PATTERN.test(updatedAt) ||
        !Number.isFinite(Date.parse(updatedAt))
      ) {
        return null;
      }
      return {
        id,
        orgId: org,
        projectName,
        title,
        person: { name: personName, initials },
        agent: { name: agentName },
        state: state as NablaTeamSessionState,
        updatedAt,
      };
    },
    (session) => session.id,
  );
  if (sessions === null) return null;
  return { organizations, threads, sessions };
}

/** Whether `id` can name a teammate's session (the `/nabla/team/$sessionId` route checks it). */
export function isNablaTeamSessionId(id: string): boolean {
  return id.length <= NABLA_ORGS_LIMITS.sessionId && SESSION_ID_PATTERN.test(id);
}

// 유효한 `nabla:orgs` 가 오기 전에는 null: Nabla 의 Chat 탭 밖에서는 아무것도 그리지 않는다.
const nablaOrgsAtom = Atom.make<NablaOrgs | null>(null).pipe(
  Atom.keepAlive,
  Atom.withLabel("nabla:orgs"),
);

export function setNablaOrgs(orgs: NablaOrgs | null): void {
  appAtomRegistry.set(nablaOrgsAtom, orgs);
}

export function useNablaOrgs(): NablaOrgs | null {
  return useAtomValue(nablaOrgsAtom);
}

/** The organizations to draw a region for: none until a message lists at least one (O8). */
export function activeNablaOrgs(orgs: NablaOrgs | null): NablaOrgs | null {
  return orgs !== null && orgs.organizations.length > 0 ? orgs : null;
}
