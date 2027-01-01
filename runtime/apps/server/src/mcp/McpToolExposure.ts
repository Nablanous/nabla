import {
  isNablaBuildToolName,
  EngineActions,
  type EngineAction,
  LEGACY_NABLA_TEAM_TOOLS,
  NABLA_STUDIO_SAVE_TOOLS,
} from "@nabla-engine/contracts";
import { LEGACY_ENGINE_TOOL_PREFIX } from "@nabla-engine/shared/engineMcpToolPresentation";
import * as Context from "effect/Context";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import { isReadOnlyClient, type McpInvocationScope } from "./McpInvocationContext.ts";

import * as McpInvocationContext from "./McpInvocationContext.ts";

export const TOOL_SEARCH = "tool_search";

/** What a deferring client lists before it searches. Pi's extension declares the same three. */
const DIRECT_TOOLS: ReadonlySet<string> = new Set([
  "orchestrator_capabilities",
  "delegate_task",
  "task_status",
  TOOL_SEARCH,
]);

/**
 * Nabla: listed and found only on a server linked to Nabla, by a session that holds `nabla`; a
 * deferring client lists Universal Memory and Skills read tools before it searches. Write/forget
 * memory tools are hidden from discovery when effective memory access is read-only.
 */
const NABLA_MEMORY_READ_TOOLS: ReadonlySet<string> = new Set([
  "nabla_memory_core",
  "nabla_memory_search",
  "nabla_memory_read",
]);

const NABLA_MEMORY_WRITE_TOOLS: ReadonlySet<string> = new Set([
  "nabla_memory_write",
  "nabla_memory_forget",
]);

const NABLA_SKILLS_TOOLS: ReadonlySet<string> = new Set([
  "nabla_skills_search",
  "nabla_skills_read",
]);

const NABLA_STUDIO_WRITE_TOOLS: ReadonlySet<string> = new Set(
  Object.values(NABLA_STUDIO_SAVE_TOOLS),
);

const NABLA_STUDIO_THREAD_TOOLS: ReadonlySet<string> = new Set([
  ...NABLA_STUDIO_WRITE_TOOLS,
  "nabla_tools_search",
  "nabla_tools_read",
  "nabla_tools_call",
]);

export const NABLA_REPORT_REVIEW_TOOLS: ReadonlySet<string> = new Set([
  "nabla_reports_list",
  "nabla_report_read",
  "nabla_report_update",
]);

const NABLA_DIRECT_TOOLS: ReadonlySet<string> = new Set([
  "nabla_report_problem",
  ...NABLA_REPORT_REVIEW_TOOLS,
  ...NABLA_MEMORY_READ_TOOLS,
  ...NABLA_MEMORY_WRITE_TOOLS,
  ...NABLA_SKILLS_TOOLS,
  ...NABLA_STUDIO_THREAD_TOOLS,
]);

// 외부 앱에는 검토한 도구만 연다. 새 도구와 승인·병합·기기 제어는 기본적으로 닫힌다.
const CLIENT_READ = new Set([
  "engine_project_list",
  "engine_project_read",
  "engine_thread_list",
  "engine_thread_read",
  "engine_thread_wait",
  "engine_thread_search",
  "orchestrator_capabilities",
]);
const CLIENT_NABLA_READ = new Set([
  ...NABLA_MEMORY_READ_TOOLS,
  ...NABLA_SKILLS_TOOLS,
  "nabla_agents_list",
  "nabla_evals_search",
  "nabla_evals_read",
  "nabla_routines_list",
  "nabla_routine_read",
  "nabla_routine_proposals",
  "nabla_spend_status",
  "nabla_apps_list",
]);

// 이전 이름으로 실제 제공했던 세 도구만 호출을 허용한다. 표시용 이름 파서는 더 넓은 입력을 받는다.
const renamedActions = [
  "engine_mcp_server_update",
  "engine_mcp_servers_read",
  "engine_workflow",
] satisfies EngineAction[];
export const legacyActionNames: ReadonlyMap<string, string> = new Map(
  renamedActions.map((name) => [name, name.replace(/^engine_/u, LEGACY_ENGINE_TOOL_PREFIX)]),
);
const canonicalActions = new Map([...legacyActionNames].map(([name, alias]) => [alias, name]));
export const isLegacyAction = (name: string) => canonicalActions.has(name);
const canonicalToolName = (name: string) =>
  canonicalActions.get(name) ?? LEGACY_NABLA_TEAM_TOOLS.get(name) ?? name;
export const isLegacyTool = (name: string) => canonicalToolName(name) !== name;

export function clientMayUse(scope: McpInvocationScope, requested: string): boolean {
  const name = canonicalToolName(requested);
  const client = scope.client;
  if (client?.grant) {
    return (
      client.relayed === true &&
      !client.linked &&
      scope.thread === undefined &&
      client.grant.thread !== null &&
      requested === name &&
      name !== "pull_request_merge" &&
      Object.hasOwn(EngineActions, name) &&
      client.grant.operations.includes(name) &&
      scope.capabilities.has("orchestration") &&
      scope.capabilities.has(name === "engine_workflow" ? "nabla" : "pull-requests")
    );
  }
  if (NABLA_REPORT_REVIEW_TOOLS.has(name)) {
    return (
      !client &&
      scope.thread !== undefined &&
      scope.linkedThread !== true &&
      scope.capabilities.has("nabla")
    );
  }
  if (NABLA_STUDIO_THREAD_TOOLS.has(name)) {
    return !client && scope.thread !== undefined && scope.capabilities.has("nabla");
  }
  if (Object.hasOwn(EngineActions, name)) {
    return (
      !client &&
      scope.thread !== undefined &&
      scope.capabilities.has("orchestration") &&
      (name === "engine_workflow"
        ? scope.capabilities.has("nabla")
        : name === "engine_mcp_servers_read" ||
          name === "engine_mcp_server_update" ||
          scope.capabilities.has("pull-requests"))
    );
  }
  if (client && /^(?:engine_)?(?:terminal|preview|browser|device|computer)_/u.test(name))
    return false;
  if (!client?.relayed) return true;
  const nabla = scope.capabilities.has("nabla");
  const orchestration = scope.capabilities.has("orchestration");
  if ((nabla && CLIENT_NABLA_READ.has(name)) || (orchestration && CLIENT_READ.has(name)))
    return true;
  if (!orchestration || client.access !== "approval-required" || isReadOnlyClient(client))
    return false;
  return name === "engine_thread_launch" || name === "engine_thread_send";
}

const MAX_RESULTS = 10;
// Sessions that ended are never reported here, so keep only the newest.
const MAX_SESSIONS = 256;

/** Per registry. Discovery by search is cumulative, but a tools/list replaces the whole answer. */
export function makeSessionListings() {
  const sessions = new Map<
    string,
    { names: ReadonlySet<string>; stillVisible: (() => boolean) | undefined }
  >();
  return {
    read(id: string) {
      const listing = sessions.get(id);
      if (listing?.stillVisible?.() === false) {
        sessions.delete(id);
        return undefined;
      }
      return listing?.names;
    },
    replace(
      id: string,
      tools: ReadonlyArray<{ readonly name: string }>,
      stillVisible?: () => boolean,
    ) {
      sessions.delete(id);
      sessions.set(id, { names: new Set(tools.map((tool) => tool.name)), stillVisible });
      for (const oldest of sessions.keys()) {
        if (sessions.size <= MAX_SESSIONS) break;
        sessions.delete(oldest);
      }
    },
    forget: (id: string) => sessions.delete(id),
  };
}

// A client that never lists again still gets its answer.
const LISTING_TIMEOUT = "2 seconds";
// The list it just asked for has to reach it before the answer does.
const LISTING_ARRIVES = "100 millis";

export interface ListedTool {
  readonly name: string;
  readonly description: string;
}

export class McpToolExposure extends Context.Service<
  McpToolExposure,
  {
    /**
     * Finds tools for the query and lists them to the session from now on. `allow` narrows the
     * candidates (a Nabla task thread searches only `nabla_*`), so a tool it may not list is never
     * named in the answer nor takes one of its results. `awaitListing` answers once the session has
     * listed what is new to it: OpenCode 1 builds its next request from the tools it knows by then.
     */
    readonly search: (
      providerSessionId: string,
      query: string,
      allow?: (tool: string) => boolean,
      awaitListing?: boolean,
    ) => Effect.Effect<ReadonlyArray<ListedTool>>;
    /** Asked once per tool of every listing, so it also tells a waiting search what was listed. */
    readonly isListed: (
      providerSessionId: string,
      tool: string,
      capabilities?: ReadonlySet<string>,
      memoryReadOnly?: boolean,
    ) => boolean;
    /** Nabla: whether any client, deferring or not, may list and find `tool` for this session. */
    readonly mayList: (
      tool: string,
      capabilities?: ReadonlySet<string>,
      memoryReadOnly?: boolean,
    ) => boolean;
  }
>()("@nabla-engine/server/mcp/McpToolExposure") {}

/** A search that answers once its session has listed these tools. */
interface AwaitedListing {
  readonly providerSessionId: string;
  readonly tools: Set<string>;
  readonly listed: Deferred.Deferred<void>;
}

const score = (tool: ListedTool, terms: ReadonlyArray<string>) => {
  const name = tool.name.toLowerCase();
  const description = tool.description.toLowerCase();
  let total = 0;
  for (const term of terms) {
    if (term === name) total += 100;
    else if (name.includes(term)) total += 3;
    else if (description.includes(term)) total += 1;
  }
  return total;
};

export const make = (
  tools: () => ReadonlyArray<ListedTool>,
  announceListChanged: () => Effect.Effect<void>,
  nablaLinked = false,
) => {
  const canBuild = (capabilities?: ReadonlySet<string>) =>
    nablaLinked &&
    capabilities?.has("nabla") === true &&
    capabilities.has("orchestration") &&
    McpInvocationContext.hiddenFromOutsideClients() &&
    McpInvocationContext.hiddenFromSubagents();
  const mayList = (tool: string, capabilities?: ReadonlySet<string>, memoryReadOnly = false) => {
    if (tool === "nabla_report_problem" && !McpInvocationContext.canReportProblem()) return false;
    if (NABLA_REPORT_REVIEW_TOOLS.has(tool) && !McpInvocationContext.canReviewReports())
      return false;
    if (isNablaBuildToolName(tool)) return canBuild(capabilities);
    if (!NABLA_DIRECT_TOOLS.has(tool)) return true;
    if (!nablaLinked || capabilities?.has("nabla") !== true) return false;
    // Delegated work hands what it made to its parent, and the parent saves it.
    if (NABLA_STUDIO_WRITE_TOOLS.has(tool) && !McpInvocationContext.hiddenFromSubagents())
      return false;
    return (
      !memoryReadOnly || !(NABLA_MEMORY_WRITE_TOOLS.has(tool) || NABLA_STUDIO_WRITE_TOOLS.has(tool))
    );
  };
  const isDirect = (tool: string) =>
    DIRECT_TOOLS.has(tool) || NABLA_DIRECT_TOOLS.has(tool) || isNablaBuildToolName(tool);
  const loaded = new Map<string, Set<string>>();
  const isLoaded = (providerSessionId: string, tool: string) =>
    loaded.get(providerSessionId)?.has(tool) === true;
  const load = (providerSessionId: string, names: ReadonlyArray<string>) => {
    const listed = loaded.get(providerSessionId) ?? new Set<string>();
    loaded.delete(providerSessionId);
    loaded.set(providerSessionId, listed);
    for (const name of names) listed.add(name);
    for (const oldest of loaded.keys()) {
      if (loaded.size <= MAX_SESSIONS) break;
      loaded.delete(oldest);
    }
  };
  const awaited = new Set<AwaitedListing>();
  const announceAndAwait = (providerSessionId: string, tools: ReadonlyArray<string>) =>
    Effect.suspend(() => {
      const listing: AwaitedListing = {
        providerSessionId,
        tools: new Set(tools),
        listed: Deferred.makeUnsafe<void>(),
      };
      awaited.add(listing);
      return announceListChanged().pipe(
        Effect.andThen(Deferred.await(listing.listed)),
        Effect.andThen(Effect.sleep(LISTING_ARRIVES)),
        Effect.timeoutOption(LISTING_TIMEOUT),
        Effect.ensuring(Effect.sync(() => awaited.delete(listing))),
      );
    });
  const noteListed = (providerSessionId: string, tool: string) => {
    for (const listing of awaited) {
      if (listing.providerSessionId !== providerSessionId || !listing.tools.delete(tool)) continue;
      if (listing.tools.size === 0) Deferred.doneUnsafe(listing.listed, Effect.void);
    }
  };
  return McpToolExposure.of({
    search: Effect.fn("McpToolExposure.search")(function* (
      providerSessionId,
      query,
      allow,
      awaitListing = false,
    ) {
      const terms = query
        .toLowerCase()
        .split(/[^a-z0-9_]+/u)
        .filter(Boolean)
        .map(canonicalToolName);
      const found = tools()
        .filter((tool) => !isLegacyTool(tool.name))
        .filter((tool) => tool.name !== TOOL_SEARCH && (allow === undefined || allow(tool.name)))
        .map((tool) => ({ tool, score: score(tool, terms) }))
        .filter((match) => match.score > 0)
        .sort((a, b) => b.score - a.score)
        .slice(0, MAX_RESULTS)
        .map((match) => match.tool);
      if (found.length > 0) {
        const names = found.map((tool) => tool.name);
        const unlisted = names.filter(
          (name) => !isDirect(name) && !isLoaded(providerSessionId, name),
        );
        load(providerSessionId, names);
        yield* awaitListing && unlisted.length > 0
          ? announceAndAwait(providerSessionId, unlisted)
          : announceListChanged();
      }
      return found;
    }),
    isListed: (providerSessionId, tool, capabilities, memoryReadOnly = false) => {
      const listed =
        mayList(tool, capabilities, memoryReadOnly) &&
        (isDirect(tool) ||
          ((tool === "nabla_apps_list" || tool === "nabla_agent_kit") && canBuild(capabilities)) ||
          isLoaded(providerSessionId, tool));
      if (listed) noteListed(providerSessionId, tool);
      return listed;
    },
    mayList,
  });
};
