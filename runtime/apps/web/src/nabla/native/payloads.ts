import { NABLA_THREAD_PROJECT_TITLE_MAX } from "@nabla-engine/contracts";

import type { NablaProjectSourcesState } from "../nablaProjectSources";
import type { NablaViewsBadges } from "../nablaViews";

// What Nabla hands its native runtime is read as strictly as the wire messages were (interface
// 6): a value of another shape is dropped whole, and fields the contract does not name are ignored.

const MAX_PROJECT_ID_LENGTH = 256;
const MAX_PROJECT_REQUEST_ID_LENGTH = 128;
const MAX_WORKSPACE_ROOT_LENGTH = 4096;
// An absolute local folder: POSIX, or a Windows drive. UNC paths are not workspaces (interface 6a).
const ABSOLUTE_FOLDER = /^(?:\/|[A-Za-z]:[\\/])/;
const CONTROL_CHARACTER = /[\u0000-\u001f\u007f]/u;
// What a project's title may not hold (interface 6a): control and bidirectional characters.
const UNSHOWN_CHARACTER =
  /[\u0000-\u001f\u007f-\u009f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]/u;
const MAX_PROJECTS = 1000;
const MAX_PROJECT_FOLDERS = 50;
// Nabla clamps the Inbox count it reports to this (interface 6).
const MAX_INBOX_COUNT = 9999;

function isRecord(value: unknown): value is { readonly [key: string]: unknown } {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

const isLocalFolder = (value: unknown): value is string =>
  typeof value === "string" &&
  value.length <= MAX_WORKSPACE_ROOT_LENGTH &&
  ABSOLUTE_FOLDER.test(value) &&
  !CONTROL_CHARACTER.test(value);

/** A project Nabla made from the composer's Sources (interface 6, D697). */
export interface NablaProjectCreated {
  readonly projectId: string;
  /** The project's folder, which the engine finds or adds its own project for; null if not sent. */
  readonly workspaceRoot: string | null;
  /** The correlation id of the request that opened Nabla's Create project, when sent. */
  readonly requestId?: string;
}

export function readNablaProjectCreated(input: unknown): NablaProjectCreated | null {
  if (!isRecord(input)) return null;
  if (
    Object.keys(input).some((key) => !["projectId", "workspaceRoot", "requestId"].includes(key))
  ) {
    return null;
  }
  const projectId = typeof input.projectId === "string" ? input.projectId.trim() : "";
  if (
    projectId.length === 0 ||
    projectId.length > MAX_PROJECT_ID_LENGTH ||
    CONTROL_CHARACTER.test(projectId)
  ) {
    return null;
  }
  let requestId: string | undefined;
  if (Object.hasOwn(input, "requestId")) {
    const raw = input.requestId;
    if (
      typeof raw !== "string" ||
      raw.length === 0 ||
      raw.length > MAX_PROJECT_REQUEST_ID_LENGTH ||
      raw !== raw.trim() ||
      CONTROL_CHARACTER.test(raw)
    ) {
      return null;
    }
    requestId = raw;
  }
  const suffix = requestId === undefined ? {} : { requestId };
  if (!Object.hasOwn(input, "workspaceRoot")) return { projectId, workspaceRoot: null, ...suffix };
  const root = input.workspaceRoot;
  return isLocalFolder(root) ? { projectId, workspaceRoot: root, ...suffix } : null;
}

/** One of Nabla's projects with a folder on this computer (interface 6, D697). */
export interface NablaProject {
  readonly projectId: string;
  /** What Workspace calls it. */
  readonly name: string;
  /** Its checkouts here; a chat that starts in the project works in the first one. */
  readonly folders: ReadonlyArray<string>;
}

/** Nabla's projects in the registry's order, else null. A row that does not read is left out. */
export function readNablaProjects(input: unknown): ReadonlyArray<NablaProject> | null {
  if (!Array.isArray(input)) return null;
  return input.slice(0, MAX_PROJECTS).flatMap((row: unknown): NablaProject[] => {
    if (!isRecord(row) || !Array.isArray(row.folders)) return [];
    const { projectId, name } = row;
    const folders = row.folders.slice(0, MAX_PROJECT_FOLDERS).filter(isLocalFolder);
    return folders.length > 0 &&
      typeof projectId === "string" &&
      projectId.length > 0 &&
      projectId.length <= MAX_PROJECT_ID_LENGTH &&
      !CONTROL_CHARACTER.test(projectId) &&
      typeof name === "string" &&
      name.length > 0 &&
      name === name.trim() &&
      Array.from(name).length <= NABLA_THREAD_PROJECT_TITLE_MAX &&
      !UNSHOWN_CHARACTER.test(name)
      ? [{ projectId, name, folders }]
      : [];
  });
}

/** Nabla's Inbox count and Tasks' live flag for the sidebar rows, else null. */
export function readNablaViewsBadges(input: unknown): NablaViewsBadges | null {
  if (!isRecord(input) || !isRecord(input.inbox) || !isRecord(input.tasks)) return null;
  const { count, unread } = input.inbox;
  const { live } = input.tasks;
  return typeof count === "number" &&
    Number.isInteger(count) &&
    count >= 0 &&
    count <= MAX_INBOX_COUNT &&
    typeof live === "boolean"
    ? { inbox: { count, ...(unread === true ? { unread } : {}) }, tasks: { live } }
    : null;
}

/** Whether Nabla can add a project from GitHub, else null. */
export function readNablaProjectSourcesState(input: unknown): NablaProjectSourcesState | null {
  return isRecord(input) && typeof input.githubReady === "boolean"
    ? { githubReady: input.githubReady }
    : null;
}
