import {
  formatSubagentDisplayTitle,
  subagentCardDetail,
  subagentDetailPreview,
} from "@nabla-engine/client-runtime/state/subagent-display";
import {
  deriveWorkflowGroups,
  projectedSubagentsToRuntime,
  type RuntimeSubagent,
  type RuntimeSubagentStatus,
} from "@nabla-engine/client-runtime/state/subagentRuntime";
import {
  isOrchestrationV2WorkActive,
  isProviderNativeSubagentThread,
  type NodeId,
  type OrchestrationV2RemoteTaskChild,
  type OrchestrationV2Run,
  type OrchestrationV2Subagent,
  type OrchestrationV2ThreadShell,
  type OrchestrationV2TurnItem,
  type ProviderDriverKind,
  type ProviderInstanceId,
  type RunId,
  type ThreadId,
} from "@nabla-engine/contracts";
import * as DateTime from "effect/DateTime";

/** A sentence's words without its links and emphasis; a name such as `snake_case` keeps its signs. */
const plainWords = (text: string) =>
  text
    .replace(/!?\[([^\]]*)\]\([^)]*\)/gu, "$1")
    .replace(/(\*\*|~~)(?=\S)(.+?)(?<=\S)\1/gu, "$2")
    .replace(/(?<![\w*])\*(?=[^\s*])(.+?)(?<=[^\s*])\*(?![\w*])/gu, "$1")
    .replace(/(?<![\w_])(__?)(?=[^\s_])(.+?)(?<=[^\s_])\1(?![\w_])/gu, "$2");

/** One line of Markdown as a reader sees it. The full parser would load with the first picture. */
function plainMarkdownPreview(markdown: string): string {
  return markdown
    .replace(/```[\s\S]*?(?:```|$)/gu, " ")
    .replace(/^\s{0,3}(?:#{1,6}\s+|>\s*|[-*+]\s+|\d+\.\s+)/gmu, "")
    .split(/(`[^`\n]+`)/u)
    .map((part, index) => (index % 2 === 1 ? part.slice(1, -1) : plainWords(part)))
    .join("")
    .replace(/\s+/gu, " ")
    .trim();
}

/** How an agent of a thread's crew stands, in the words its row shows. */
export type NablaCrewState = "working" | "queued" | "waiting" | "done" | "failed" | "stopped";

/** An agent another agent put to work: a subagent of its harness, a team member, or one of theirs. */
export interface NablaCrewAgent {
  readonly key: string;
  /** Its own conversation; null when its harness keeps none, or it runs on a linked environment. */
  readonly threadId: ThreadId | null;
  /** The thread whose agent started it. */
  readonly ownerThreadId: ThreadId;
  readonly remote: OrchestrationV2RemoteTaskChild | null;
  /** Started by the harness itself, so it goes by its task; any other is an agent of its own. */
  readonly native: boolean;
  readonly providerInstanceId: ProviderInstanceId;
  readonly driver: ProviderDriverKind | null;
  readonly model: string | null;
  /** What it was asked to do. */
  readonly task: string;
  /** What it does now, or what came of it. */
  readonly news: string | null;
  readonly state: NablaCrewState;
  readonly status: RuntimeSubagentStatus;
  readonly startedAt: string | null;
  readonly completedAt: string | null;
  readonly runId: RunId | null;
  /** What Stop names; null when nothing can stop it from here. */
  readonly stop: NodeId | null;
  /** The whole workflow is one agent of the crew; Stop ends all of it. */
  readonly workflow: boolean;
  readonly crew: ReadonlyArray<NablaCrewAgent>;
}

export const NABLA_CREW_STATE: Readonly<Record<RuntimeSubagentStatus, NablaCrewState>> = {
  running: "working",
  pending: "queued",
  waiting: "waiting",
  failed: "failed",
  cancelled: "stopped",
  interrupted: "stopped",
  completed: "done",
  idle: "done",
};
const BUSY: ReadonlySet<NablaCrewState> = new Set(["working", "queued", "waiting"]);

export const nablaCrewIsBusy = (agent: Pick<NablaCrewAgent, "state">) => BUSY.has(agent.state);

const iso = (value: DateTime.Utc | null | undefined) => (value ? DateTime.formatIso(value) : null);

/** A child thread's own status, in the words of a subagent. */
function shellStatus(shell: OrchestrationV2ThreadShell): RuntimeSubagentStatus {
  const status = shell.activityRunStatus ?? shell.status;
  if (status === "queued" || status === "preparing" || status === "starting") return "pending";
  return status === "rolled_back" ? "interrupted" : status;
}

/** The first words of an agent's Markdown as a reader sees them; the row shows one line of it. */
const readAs = (markdown: string) => plainMarkdownPreview(markdown.slice(0, 1_500));

/** What the agent said last, for one whose harness reports no progress. */
const lastWords = (shell: OrchestrationV2ThreadShell | undefined) =>
  shell?.latestVisibleMessage?.role === "assistant"
    ? readAs(shell.latestVisibleMessage.text)
    : null;

/** A subagent asked again keeps the record of its first task; its thread knows the newer run. */
function askedAgain(agent: RuntimeSubagent, shell: OrchestrationV2ThreadShell | undefined) {
  if (shell === undefined || isOrchestrationV2WorkActive(agent.status)) return false;
  if (shell.activityRunStatus != null || shell.status === "queued") return true;
  const requestedAt = shell.latestRunRequestedAt;
  return (
    requestedAt != null &&
    DateTime.toEpochMillis(requestedAt) >
      Date.parse(agent.completedAt ?? agent.startedAt ?? agent.updatedAt)
  );
}

type Shells = ReadonlyMap<string, OrchestrationV2ThreadShell>;
type Standing = Pick<NablaCrewAgent, "news" | "state" | "status" | "startedAt" | "completedAt">;

const taskOf = (title: string) => formatSubagentDisplayTitle(title.trim() || "Agent");
const newsOf = ({ result, ...input }: Parameters<typeof subagentDetailPreview>[0]) =>
  subagentCardDetail(subagentDetailPreview({ ...input, result: result && readAs(result) }));

function shellStanding(shell: OrchestrationV2ThreadShell): Standing {
  const status = shellStatus(shell);
  const live = isOrchestrationV2WorkActive(status);
  return {
    news: newsOf({ status, progress: lastWords(shell) }),
    state: NABLA_CREW_STATE[status],
    status,
    startedAt: iso(live ? shell.activityRunStartedAt : shell.latestRunStartedAt),
    completedAt: live ? null : iso(shell.latestRunCompletedAt),
  };
}

const childrenOf = (threadId: ThreadId, shells: Shells): ReadonlyArray<NablaCrewAgent> =>
  [...shells.values()]
    .filter(
      ({ lineage }) =>
        lineage.relationshipToParent === "subagent" && lineage.parentThreadId === threadId,
    )
    .toSorted((a, b) => DateTime.toEpochMillis(a.createdAt) - DateTime.toEpochMillis(b.createdAt))
    .map((shell) => ({
      key: shell.id,
      threadId: shell.id,
      ownerThreadId: threadId,
      remote: null,
      native: isProviderNativeSubagentThread(shell),
      providerInstanceId: shell.providerInstanceId,
      driver: null,
      model: shell.modelSelection.model,
      task: taskOf(shell.title),
      ...shellStanding(shell),
      runId: null,
      stop: null,
      workflow: false,
      crew: childrenOf(shell.id, shells),
    }));

/** An agent of a Claude workflow, which the workflow's own record lists. */
function workflowMember(
  member: RuntimeSubagent,
  owner: OrchestrationV2Subagent,
  shells: Shells,
): NablaCrewAgent {
  const threadId = member.childThreadId as ThreadId | null;
  return {
    key: `${owner.id}:${member.id}`,
    threadId,
    ownerThreadId: owner.threadId,
    remote: null,
    native: true,
    providerInstanceId: owner.providerInstanceId,
    driver: owner.driver,
    model: member.model,
    task: taskOf(member.title),
    news: newsOf({ ...member, result: member.result ?? member.error }),
    state: NABLA_CREW_STATE[member.status],
    status: member.status,
    startedAt: member.startedAt,
    completedAt: member.completedAt,
    runId: owner.runId,
    stop: null,
    workflow: false,
    crew: threadId === null ? [] : childrenOf(threadId, shells),
  };
}

const canStop = (agent: OrchestrationV2Subagent, status: RuntimeSubagentStatus) =>
  agent.remoteChild === undefined &&
  agent.startedAt !== null &&
  isOrchestrationV2WorkActive(status) &&
  (agent.origin === "app_owned" ||
    (agent.driver === "claudeAgent" &&
      agent.runId !== null &&
      agent.nativeTaskRef?.strength === "strong" &&
      agent.nativeTaskRef.nativeId !== null &&
      isOrchestrationV2WorkActive(agent.status)));

/**
 * The agents a thread put to work, in the order they started, each with the ones it put to work
 * itself. A thread's own record names its agents; the shells add those further down, of which the
 * server lists only the ones still at work. An agent asked again is here once for every task:
 * `nablaCrewMembers` has each agent once.
 */
export function nablaCrew(
  subagents: ReadonlyArray<OrchestrationV2Subagent>,
  threads: ReadonlyArray<OrchestrationV2ThreadShell>,
): ReadonlyArray<NablaCrewAgent> {
  const shells: Shells = new Map(threads.map((shell) => [shell.id, shell]));
  const tasks = new Map<string, Array<OrchestrationV2Subagent>>();
  for (const agent of subagents) {
    const id = agent.childThreadId ?? agent.id;
    const known = tasks.get(id);
    if (known) known.push(agent);
    else tasks.set(id, [agent]);
  }
  const tasksOf = (agent: OrchestrationV2Subagent) => tasks.get(agent.childThreadId ?? agent.id)!;
  const isFollowUp = (agent: OrchestrationV2Subagent) => tasksOf(agent)[0] !== agent;
  const runtime = projectedSubagentsToRuntime(
    // The record of a follow-up has the title of its thread's first task, so its words name it.
    subagents.map((agent) =>
      isFollowUp(agent)
        ? { ...agent, title: null, prompt: agent.prompt.trim().split("\n", 1)[0]! }
        : agent,
    ),
  );
  const byId = new Map(runtime.map((agent) => [agent.id, agent]));
  const workflows = new Map(
    deriveWorkflowGroups(runtime).map((group) => [group.workflow.id, group]),
  );
  return subagents.flatMap((agent): ReadonlyArray<NablaCrewAgent> => {
    const own = byId.get(agent.id);
    if (own === undefined) return [];
    const workflow = workflows.get(agent.id);
    const shell = agent.childThreadId === null ? undefined : shells.get(agent.childThreadId);
    const live = isOrchestrationV2WorkActive(own.status);
    const siblings = tasksOf(agent);
    // What the thread does now belongs to its open task, else to its newest one.
    const speaksForThread =
      siblings.at(-1) === agent &&
      !siblings.some(({ status }) => isOrchestrationV2WorkActive(status));
    const standing: Standing =
      workflow === undefined && shell !== undefined && speaksForThread && askedAgain(own, shell)
        ? shellStanding(shell)
        : {
            news: newsOf({
              status: own.status,
              result: own.result,
              progress: own.progress ?? (live ? lastWords(shell) : null),
            }),
            state: NABLA_CREW_STATE[own.status],
            status: own.status,
            startedAt: own.startedAt,
            completedAt: own.completedAt,
          };
    const members = workflow
      ? [...workflow.phases.flatMap((phase) => phase.members), ...workflow.unphasedMembers]
      : [];
    return [
      {
        key: agent.id,
        threadId: agent.childThreadId,
        ownerThreadId: agent.threadId,
        remote: agent.remoteChild ?? null,
        native: agent.origin === "provider_native",
        providerInstanceId: agent.providerInstanceId,
        driver: agent.driver,
        model: agent.modelSelection?.model ?? agent.model,
        task: taskOf(
          own.workflowName ?? (isFollowUp(agent) ? undefined : shell?.title) ?? own.title,
        ),
        ...standing,
        runId: agent.runId,
        stop: canStop(agent, standing.status) ? agent.id : null,
        workflow: workflow !== undefined,
        crew:
          workflow !== undefined
            ? members.map((member) => workflowMember(member, agent, shells))
            : agent.childThreadId === null
              ? []
              : childrenOf(agent.childThreadId, shells),
      },
    ];
  });
}

/**
 * Each agent once, in the order they first started, with the task it is at: an agent asked again
 * has one entry for every task. The conversation keeps a line for each of them.
 */
export function nablaCrewMembers(
  crew: ReadonlyArray<NablaCrewAgent>,
): ReadonlyArray<NablaCrewAgent> {
  const members = new Map<string, NablaCrewAgent>();
  for (const agent of crew) {
    const id = agent.threadId ?? agent.key;
    const before = members.get(id);
    // A task that waits its turn is not what the agent is at.
    if (before === undefined || agent.state !== "queued" || !nablaCrewIsBusy(before)) {
      members.set(id, agent);
    }
  }
  return [...members.values()];
}

/** Where a conversation says that it put an agent to work. */
export type NablaCrewItem = Extract<OrchestrationV2TurnItem, { readonly type: "subagent" }>;

/** The agent such a line names, from the line alone: for turns older than the thread's records. */
export function nablaCrewOfItem(item: NablaCrewItem): NablaCrewAgent | null {
  const { subagentId, nodeId, ...known } = item;
  const record = {
    ...known,
    id: subagentId,
    parentNodeId: nodeId ?? subagentId,
    createdBy: "agent",
    nativeTaskRef: null,
    model: null,
  } as const;
  return nablaCrew([record], [])[0] ?? null;
}

/** The threads under `threadId` in its line of subagents, however deep. */
export function nablaCrewShells(
  threadId: ThreadId,
  threads: ReadonlyArray<OrchestrationV2ThreadShell>,
): ReadonlyArray<OrchestrationV2ThreadShell> {
  const under = new Map<ThreadId, OrchestrationV2ThreadShell[]>();
  for (const thread of threads) {
    const { parentThreadId, relationshipToParent } = thread.lineage;
    if (parentThreadId === null || relationshipToParent !== "subagent") continue;
    const siblings = under.get(parentThreadId);
    if (siblings) siblings.push(thread);
    else under.set(parentThreadId, [thread]);
  }
  const found = new Set<OrchestrationV2ThreadShell>();
  const parents = [threadId];
  for (const parent of parents) {
    for (const thread of under.get(parent) ?? []) {
      if (found.has(thread)) continue;
      found.add(thread);
      parents.push(thread.id);
    }
  }
  return [...found];
}

/** `next` with every agent that did not change taken from `previous`, so its row stays as it is. */
export function keepNablaCrew(
  previous: ReadonlyArray<NablaCrewAgent>,
  next: ReadonlyArray<NablaCrewAgent>,
): ReadonlyArray<NablaCrewAgent> {
  const known = new Map(previous.map((agent) => [agent.key, agent]));
  const kept = next.map((agent) => {
    const before = known.get(agent.key);
    if (before === undefined) return agent;
    const now = { ...agent, crew: keepNablaCrew(before.crew, agent.crew) };
    const fields = Object.keys(now) as ReadonlyArray<keyof NablaCrewAgent>;
    return fields.every((field) => before[field] === now[field]) ? before : now;
  });
  return kept.length === previous.length && kept.every((agent, index) => agent === previous[index])
    ? previous
    : kept;
}

/** Every agent of a crew, each before the ones it put to work. */
export const nablaCrewList = (crew: ReadonlyArray<NablaCrewAgent>): ReadonlyArray<NablaCrewAgent> =>
  crew.flatMap((agent) => [agent, ...nablaCrewList(agent.crew)]);

/** The turn a thread is at: the latest that began, so a message that waits its turn is not one. */
export const nablaCrewTurn = (
  runs: ReadonlyArray<Pick<OrchestrationV2Run, "id" | "status">>,
): RunId | null =>
  runs.findLast((run) => run.status !== "queued" && run.status !== "rolled_back")?.id ?? null;

/** Whether an agent or one of its own is at work. */
const works = (agent: NablaCrewAgent) => nablaCrewList([agent]).some(nablaCrewIsBusy);

/** Who is at work, and whom `turn` put to work. */
const present = (crew: ReadonlyArray<NablaCrewAgent>, turn: RunId | null) =>
  crew.filter((agent) => works(agent) || (turn !== null && agent.runId === turn));

/**
 * Whether a thread's agents are worth a place beside the chat: one is at work, or the present turn
 * put them to work. Older turns keep theirs in the conversation.
 */
export const nablaCrewIsCurrent = (
  crew: ReadonlyArray<NablaCrewAgent>,
  turn: RunId | null,
): boolean => present(crew, turn).length > 0;

/**
 * What a list shows, and the agents it folds away. While someone works, the finished ones of the
 * same turn fold too, apart from what failed; a lone one stays, since its fold would be as tall.
 */
export function nablaCrewSplit(
  crew: ReadonlyArray<NablaCrewAgent>,
  turn: RunId | null,
): {
  readonly shown: ReadonlyArray<NablaCrewAgent>;
  readonly folded: ReadonlyArray<NablaCrewAgent>;
} {
  const now = present(crew, turn);
  const wanted = now.filter((agent) => works(agent) || agent.state === "failed");
  const shown = wanted.length > 0 && now.length - wanted.length > 1 ? wanted : now;
  return { shown, folded: crew.filter((agent) => !shown.includes(agent)) };
}

const MOST_LINES = 5;

/**
 * The lines a group of agents takes in the conversation. Of a large one those that tell something
 * come first, and the last line counts the others.
 */
export function nablaCrewLines<Agent>(
  crew: ReadonlyArray<Agent>,
  tells: (agent: Agent) => boolean,
): { readonly shown: ReadonlyArray<Agent>; readonly more: number } {
  if (crew.length <= MOST_LINES) return { shown: crew, more: 0 };
  const first = [...crew.filter(tells), ...crew.filter((agent) => !tells(agent))].slice(
    0,
    MOST_LINES - 1,
  );
  const shown = crew.filter((agent) => first.includes(agent));
  return { shown, more: crew.length - shown.length };
}

/** Whether an agent's line says more than that its task is over. */
export const nablaCrewTells = (agent: NablaCrewAgent): boolean =>
  works(agent) || agent.state === "failed";

/** "2 working", or how many there are when none works. */
export function nablaCrewCount(crew: ReadonlyArray<NablaCrewAgent>): string {
  const working = crew.filter(works).length;
  return working > 0 ? `${working} working` : nablaCrewSize(crew);
}

export const nablaCrewSize = ({ length }: ReadonlyArray<NablaCrewAgent>): string =>
  `${length} ${length === 1 ? "agent" : "agents"}`;
