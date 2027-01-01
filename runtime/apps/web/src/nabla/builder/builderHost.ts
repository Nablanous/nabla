import type {
  NablaChangeAgentsInput,
  NablaBuildAgent,
  NablaCapabilityDecision,
  NablaAgentRegistration,
  NablaProposalItem,
  NablaBuildEval,
  NablaBuildEvalsInput,
  NablaBuildTeamInput,
  NablaBuildStep,
  NablaBuildSummaryInput,
  NablaBuildSwarmInput,
  NablaBuildTestInput,
  NablaBuildWorkflowInput,
  NablaToolCheckRequest,
  RuntimeMode,
} from "@nabla-engine/contracts";
import type { ComponentType } from "react";

import type { NablaApp, NablaAppConnections, NablaAppTarget } from "../connectApps/appConnections";
import type { AgentPicture, NablaHostSource } from "../native/host";

/**
 * What the chat's builder cards read from Nabla and save through it (interface 6, "Builder cards").
 * A save is one request, only from the person's click. It rejects with what failed, and Nabla's
 * reason as the cause if Nabla refused it; `unreached` when the chat's computer never heard of it.
 */
export interface NablaBuilder {
  /** The installed agents a new agent can run on. */
  readonly bases: BuilderSource<ReadonlyArray<BuilderBase>>;
  /** What a summary card shows; a part is undefined when there is none. */
  readonly saved: (shown: NablaBuildSummaryInput) => BuilderSource<{
    readonly team: SavedBuild | undefined;
    readonly workflow: SavedBuild | undefined;
  }>;
  /**
   * The faces new agents are saved with, in the order given: unlike each other's and those of the
   * agents Nabla has. Missing in an older host.
   */
  readonly faces?: (agents: ReadonlyArray<FacelessAgent>) => ReadonlyArray<AgentFacePick>;
  /**
   * The app an MCP server or a program belongs to, by its id and its name, such as GitHub's; null
   * for one the person added themselves. Missing in an older host.
   */
  readonly knownApp?: (id: string, name: string) => Pick<NablaApp, "name" | "icon"> | null;
  /**
   * The expert tool a skill shows how to use, by the skill's id and title: `use_blender` is Blender.
   * Its icon is null when Nabla has no mark for it, and the answer is null for every other part.
   * Missing in an older host.
   */
  readonly knownTool?: (
    id: string,
    title: string,
  ) => { readonly name: string; readonly icon: NablaApp["icon"] | null } | null;
  /**
   * Which of those tools this computer has, by the skills' ids. Nabla looks again by itself while a
   * card shows one that is missing. A tool Nabla doesn't know is left out. Missing in an older host.
   */
  readonly tools?: (ids: ReadonlyArray<string>) => BuilderSource<ReadonlyArray<ExpertTool>>;
  /** Only the name and recipient of the pinned Studio tool. Absent on older hosts. */
  readonly decisionTool?: (ref: {
    readonly tool: string;
    readonly version: string;
  }) => BuilderSource<{ readonly name: string; readonly destination: string }>;
  readonly agentChanges?: {
    readonly preview: (plan: AgentChangePlan) => BuilderSource<AgentChangeResult>;
    readonly decide: (
      plan: AgentChangePlan,
      versions?: Readonly<Record<string, string>>,
    ) => Promise<AgentChangeResult>;
  };
  readonly decideCapability?: (decision: NablaCapabilityDecision) => Promise<unknown>;
  readonly saveAgent: (
    agent: NablaBuildAgent & { readonly items: ReadonlyArray<NablaProposalItem> },
    model: AgentModel,
    /** 서버가 등록을 확인한 직후, Agent Hub 목록을 갱신하기 전에 알린다. */
    onRegistered?: () => void,
  ) => Promise<NablaAgentRegistration>;
  /** 등록 응답을 놓친 경우 동일한 에이전트가 저장됐는지 읽기만 한다. */
  readonly matchesAgent?: (agent: NablaBuildAgent, model: AgentModel) => Promise<boolean>;
  /** The team's workflow is saved separately. */
  readonly saveTeam: (team: NablaBuildTeamInput) => Promise<void>;
  readonly saveWorkflow: (workflow: PlannedWorkflow) => Promise<void>;
  /** 저장 응답 전에 탭이 닫히면 같은 ID에 실제로 같은 계획이 저장됐는지 확인한다. */
  readonly matchesStructure?: (plan: NablaBuildTeamInput | PlannedWorkflow) => Promise<boolean>;
  /**
   * Runs the tests of a tool made of code and saves it if they pass, as a new tool or over the
   * `baseVersion` it changes. Its refusal, as the error's cause, says what the agent has to fix.
   * Missing in an older host.
   */
  readonly saveTool?: (tool: NablaToolCheckRequest) => Promise<void>;
  readonly providerLogo?: ComponentType<{ readonly provider: string; readonly size: number }>;
  readonly decisionProviders?: () => Promise<
    ReadonlyArray<{
      readonly provider: string;
      readonly model: string;
      readonly destination: string;
    }>
  >;
  readonly saveEval: (item: NablaBuildEval) => Promise<void>;
  readonly attachEval: (
    item: NablaBuildEval,
    to: Pick<NablaBuildEvalsInput, "target" | "targetId">,
  ) => Promise<void>;
  readonly apps: NablaAppConnections & ComingAppConnections;
  /** The swarms a chat starts. Missing in an older host. */
  readonly swarm?: NablaSwarmHost;
  /** The tests a chat starts. Missing in an older host. */
  readonly test?: NablaTestHost;
  /** The providers a chat's cards connect. Missing in an older host. */
  readonly connect?: NablaProviderHost;
}

export interface AgentChangePlan extends NablaChangeAgentsInput {
  readonly threadId: string;
  readonly messageId: string;
  readonly proposedAt: string;
}

type FieldValue = string | readonly string[];

export interface AgentChangeRow {
  readonly picture?: AgentPicture;
  readonly harnessId?: string | null;
  readonly id: string;
  readonly name?: string;
  readonly action: "edit" | "remove";
  readonly status: "ready" | "saved" | "removed" | "stale" | "failed" | "unchanged";
  readonly version?: string;
  readonly reason?: string;
  readonly affected?: readonly string[];
  readonly removesInstructions?: boolean;
  readonly diff?: Readonly<Record<string, readonly [FieldValue, FieldValue]>>;
}

export interface AgentChangeResult {
  readonly retryable?: boolean;
  readonly status: "preview" | "applied" | "reviewed" | "failed" | "dismissed";
  readonly rows: readonly AgentChangeRow[];
}

/** A program or a library an agent works with, such as Blender. */
export interface ExpertTool {
  /** The id of the skill that shows how to use it. */
  readonly id: string;
  /** Whether this computer has it. */
  readonly here: boolean;
  /** How its maker says to get it, in one line for the agent that installs it. */
  readonly get: string;
}

/** What a face is picked from; one the proposal names is kept. */
export type FacelessAgent = Pick<
  NablaBuildAgent,
  "id" | "name" | "description" | keyof AgentFacePick
>;
export type AgentFacePick = Pick<NablaBuildAgent, "profileIcon" | "profileColor" | "profileHead">;

interface BuilderSource<T> extends NablaHostSource<{
  readonly phase: "idle" | "loading" | "ready" | "failed";
  /** Null until Nabla has read it, and after a read that failed. */
  readonly data: T | null;
  /** Why the read failed. Its cause is a line for the person, where Nabla has one. */
  readonly error?: unknown;
}> {
  readonly retry: () => void;
}

/** What Integrations adds to `NablaAppConnections` next. Delete a member here once it is there. */
interface ComingAppConnections {
  /** 다른 창에서 처리한 연결을 현재 창의 목록에 반영한다. */
  readonly refresh?: () => Promise<void>;
  /** CA7. A connected app's tools; null when they can't be read, which is always until then. */
  readonly tools: (
    target: NablaAppTarget,
  ) => Promise<ReadonlyArray<{ readonly name: string; readonly description: string }> | null>;
}

export interface BuilderBase {
  readonly id: string;
  readonly name: string;
  /** The engine's driver for it, for the logo (null when an API-key provider uses plain text). */
  readonly driver: string | null;
  /** Installed CLI base (`engine`, default) or fixed-host API-key provider (`api`). */
  readonly kind?: "engine" | "api";
  /** Canonical provider id (e.g. `claude`, `codex`, `deepseek`, `openrouter`, `xai`). */
  readonly provider?: string;
  /** Installed and signed in (`engine`), or API key saved (`api`). */
  readonly ready: boolean;
  /** True when this provider row is turned off in Agent Hub. */
  readonly disabled?: boolean;
  /** Discontinued catalog model ids (`retire_after`) that cannot be used for new agents. */
  readonly discontinued?: ReadonlyArray<string>;
  /** Runtime modes this base driver supports when known ahead of provider status. */
  readonly supportedRuntimeModes?: ReadonlyArray<RuntimeMode>;
  /** In Chat only the person gives its agents work: no other agent can, and no team's lead. */
  readonly personOnly?: boolean;
  /** What `NablaBuilder.connect` calls it, where the person can set it up from the card. */
  readonly connect?: string;
  /** Its default model first. */
  readonly models: ReadonlyArray<{
    readonly id: string;
    readonly name: string;
    readonly efforts?: ReadonlyArray<string>;
  }>;
}

/** Where a new agent runs: an installed agent or API-key provider, and its exact model. */
export interface AgentModel {
  readonly base: string;
  readonly effort?: string | null;
  readonly model: string | null;
  readonly runtimeMode?: RuntimeMode;
  readonly kind?: "engine" | "api";
  readonly provider?: string;
}

/** A workflow whose every step says what it waits for. */
export interface PlannedWorkflow extends Omit<NablaBuildWorkflowInput, "steps"> {
  readonly steps: ReadonlyArray<NablaBuildStep & { readonly after: ReadonlyArray<string> }>;
}

export interface SavedBuild {
  readonly id: string;
  readonly name: string;
  /** Empty for a workflow. */
  readonly lead: string | null;
  readonly nodes: ReadonlyArray<{
    readonly id: string;
    readonly agent: string;
    readonly name: string;
    readonly after: ReadonlyArray<string>;
    /** On a step that checks an earlier one, which does its work again until it passes. */
    readonly sendBack?: NablaBuildStep["sendBack"];
    readonly decision?: NablaBuildStep["decision"];
    readonly when?: NablaBuildStep["when"];
    /** What the person is asked before the step runs. */
    readonly approval?: NablaBuildStep["approval"];
  }>;
}

/** The swarms the chat's cards start (`nabla_build_swarm`). One card starts one swarm. */
export interface NablaSwarmHost {
  /** Where a card's swarm stands. Nabla reads it again while the swarm runs and the card is shown. */
  readonly look: (card: SwarmCardRef) => BuilderSource<SwarmLook>;
  /** Who can work on a goal now, on which model each would run, and how much of its plan is left. */
  readonly crew: (ask: SwarmAsk) => BuilderSource<SwarmCrew>;
  /** Keeps how an account of `SwarmCrew.asks` is paid for. The next read of the crew knows it. */
  readonly bill?: (agent: string, billing: SwarmBilling) => Promise<void>;
  /** Starts it and gives the run's id; null when the person has to approve its cost first. */
  readonly start: (card: SwarmCardRef, order: SwarmOrder) => Promise<string | null>;
  /** Goes on from where it ended early, as a new run. Null as for `start`. */
  readonly resume: (card: SwarmCardRef) => Promise<string | null>;
  readonly stop: (card: SwarmCardRef) => Promise<void>;
}

/** The tool call that showed the card. */
export interface SwarmCardRef {
  readonly thread: string;
  readonly item: string;
}

export type SwarmAccess = NonNullable<NablaBuildSwarmInput["access"]>;
export type SwarmBilling = "subscription" | "metered";

export interface SwarmLook {
  /** Null until the person starts it. */
  readonly run: SwarmRun | null;
  /** What the chat itself may do. */
  readonly access: SwarmAccess;
}

export interface SwarmRun {
  readonly id: string;
  /** What it was started with, which the person may have changed. */
  readonly goal: string;
  readonly status: "running" | "completed" | "usage_limited" | "stopped" | "failed";
  /** What it does now, as Nabla's engine calls it: `planning`, `working`, `judging`… */
  readonly phase: string | null;
  readonly paused: boolean;
  /** What keeps more agents from working, as Nabla's engine calls it: `cpu`, `memory`, `account`… */
  readonly held: string | null;
  /** Pieces with a result, of those the work was split into. */
  readonly done: number;
  readonly total: number;
  /** What has to be true at the end, and whether it is. */
  readonly points: ReadonlyArray<SwarmPoint>;
  /** Why it ended early. */
  readonly error: string | null;
  /** When a usage limit resets, as an ISO time. */
  readonly resetsAt: string | null;
  readonly canResume: boolean;
  /** What a test found so far; `done` and `total` count its answers. Missing for a swarm. */
  readonly test?: TestRun | null;
}

export interface SwarmPoint {
  readonly text: string;
  readonly state: "met" | "unmet" | "unsure" | "unchecked";
  readonly why: string | null;
}

/** What the person wants an agent to run on in this swarm, as they or the menu name it. */
export type SwarmChoice = NonNullable<NablaBuildSwarmInput["chosen"]>[number];

/** The goal models are picked for. `agents` is null for everyone who joins by themselves. */
export interface SwarmAsk extends Pick<
  NablaBuildSwarmInput,
  "goal" | "pieces" | "specialists" | "tools" | "chosen"
> {
  readonly agents: ReadonlyArray<string> | null;
}

/** The plan as the person starts it. */
export interface SwarmOrder extends Pick<
  NablaBuildSwarmInput,
  | "title"
  | "goal"
  | "doneWhen"
  | "pieces"
  | "specialists"
  | "tools"
  | "checkPieces"
  | "chosen"
  | "atOnce"
> {
  readonly agents: ReadonlyArray<string>;
  readonly access: SwarmAccess;
}

/** What an agent runs on for this goal. */
interface SwarmModel {
  /** As Nabla names it; null for the agent's own default. */
  readonly model: string | null;
  readonly effort: string | null;
  readonly why: ReadonlyArray<string>;
}

export interface SwarmAgent extends SwarmModel {
  readonly id: string;
  readonly name: string;
  /** Percent of its plan that is left; null when Nabla can't tell. */
  readonly left: number | null;
  readonly metered: boolean;
  /** Whether it takes part unless the person says otherwise. */
  readonly joins: boolean;
  /** Others do this work clearly better, so it takes the easier pieces. */
  readonly easier: boolean;
  /** What the person can have it run on instead. Absent from an older page. */
  readonly models?: ReadonlyArray<SwarmModelOption>;
  /** `model` as `models` has it; null for one that it doesn't have. */
  readonly modelId?: string | null;
}

/** A model for `SwarmChoice`, with the efforts it takes. */
export interface SwarmModelOption {
  readonly id: string;
  readonly name: string;
  readonly efforts: ReadonlyArray<string>;
}

export interface SwarmCrew {
  /** Every agent that can work now. */
  readonly agents: ReadonlyArray<SwarmAgent>;
  readonly away: ReadonlyArray<Pick<SwarmAgent, "id" | "name"> & { readonly reason: string }>;
  /** Accounts that stay out until the person says how they are paid for. Absent from an older page. */
  readonly asks?: ReadonlyArray<Pick<SwarmAgent, "id" | "name">>;
  /** Whoever takes part in what was asked. */
  readonly joined: ReadonlyArray<string>;
  /** Who splits the work and merges the results. */
  readonly lead: string | null;
  /** What the lead does that on. Absent from an older page. */
  readonly leadsOn?: SwarmModel | null;
  /** The experts made for this goal, each on the agent that runs it. */
  readonly specialists: ReadonlyArray<
    SwarmModel & { readonly name: string; readonly agent: string }
  >;
  /** What they compute and check with, by name. Absent from an older page. */
  readonly tools?: ReadonlyArray<string>;
  /** Tools this work wants and this computer doesn't have. */
  readonly missing: ReadonlyArray<{
    /** As in `ExpertTool`. Absent from an older page. */
    readonly id?: string;
    readonly name: string;
    readonly does: string;
    readonly cost: string;
    readonly link: string;
  }>;
  /** About how many agents would work at once if it started now; null when Nabla can't tell. */
  readonly atOnce: number | null;
  /** Why it can't start as asked. */
  readonly problem: string | null;
}

/**
 * The tests the chat's cards start (`nabla_build_test`). One card starts one test. It runs like a
 * swarm, so `NablaSwarmHost` says where it stands, goes on with it and stops it.
 */
export interface NablaTestHost {
  /** What would be compared if it started now. */
  readonly plan: (ask: TestAsk) => BuilderSource<TestPlan>;
  /** Saves the tasks that are new and starts it. Gives what `NablaSwarmHost.start` gives. */
  readonly start: (card: SwarmCardRef, order: TestOrder) => Promise<string | null>;
  /** Gives the agent the setup a test recommends, as its `use` says. */
  readonly apply?: (card: SwarmCardRef, test: string) => Promise<void>;
}

export interface TestAsk extends Omit<NablaBuildTestInput, "question" | "access"> {
  readonly access: SwarmAccess;
}

/** The test as the person starts it, with the `id` of each setup they leave ticked. */
export interface TestOrder extends Omit<TestAsk, "compare"> {
  readonly setups: ReadonlyArray<string>;
}

/** One way the tasks are done. */
export interface TestSetup {
  readonly id: string;
  /** The agent as it is, the same model without its instructions, or something else. */
  readonly kind: "own" | "plain" | "other";
  /** The agent that runs it. */
  readonly agent: string;
  /** What that agent works in, by name, such as Codex. */
  readonly harness: string;
  /** As Nabla names it; null for the agent's own default. */
  readonly model: string | null;
  readonly effort: string | null;
  /** What isn't the agent's own. */
  readonly differs: ReadonlyArray<"harness" | "model" | "effort">;
}

export interface TestTask {
  readonly id: string;
  readonly task: string;
  /** The right answer, or what another model checks. */
  readonly expected: string;
  /** Whether another model checks it. */
  readonly judged: boolean;
  /** Where the expected answer comes from; empty when nobody said. */
  readonly source: string;
}

export interface TestPlan {
  readonly name: string;
  /** The name of the agent that is tested; null when Nabla refused before it knew. */
  readonly agent: string | null;
  readonly tasks: ReadonlyArray<TestTask>;
  readonly setups: ReadonlyArray<
    TestSetup & {
      /** Whether it takes part unless the person says otherwise. */
      readonly picked: boolean;
      /** Why it can't run now. */
      readonly blocked: string | null;
      /** Percent of its plan that is left; null when Nabla can't tell. */
      readonly left: number | null;
      readonly metered: boolean;
      /** Others do this kind of work clearly better in public tests. */
      readonly behind: boolean;
      readonly why: ReadonlyArray<string>;
      /** What the agent has that can't come along. */
      readonly without: ReadonlyArray<string>;
    }
  >;
  /** What checks the answers no code can check, by name; null when there are none. */
  readonly checker: string | null;
  /** How often each task is asked. */
  readonly repeat: number;
  /** How many answers and checks one test may take. */
  readonly most: number;
  /** What the agent wanted compared and Nabla can't, each with the reason. */
  readonly refused: ReadonlyArray<string>;
  /** Why it can't start as asked. */
  readonly problem: string | null;
}

/** The setup a test recommends: the agent is changed to it, or a copy is made on its harness. */
interface TestUse {
  readonly setup: string;
  readonly how: "change" | "copy";
}

export interface TestRun {
  readonly id: string;
  readonly name: string;
  readonly tasks: ReadonlyArray<TestTask>;
  readonly setups: ReadonlyArray<TestSetup & { readonly right: number; readonly graded: number }>;
  /** What to use by Nabla's standard, once the test is over and can tell. */
  readonly pick: {
    readonly setup: string;
    readonly because: "better" | "cheaper" | "unanswered" | "enough" | "chance";
    /** About how many tasks would tell whether a difference is chance. */
    readonly tasks: number | null;
  } | null;
  /** What the numbers alone don't say, as `compare.py` calls it: `all_wrong`, `few`, `lost`… */
  readonly notes: ReadonlyArray<{ readonly kind: string; readonly count: number }>;
  readonly missed: ReadonlyArray<{
    readonly task: string;
    readonly setup: string;
    readonly state: "wrong" | "unsure" | "lost";
    readonly answer: string;
    readonly reason: string;
  }>;
  /** What the person can still have done; null when nothing is recommended or it can't be. */
  readonly use: TestUse | null;
  readonly used:
    | (TestUse & {
        readonly agent: string;
        readonly name: string;
        /** What couldn't come along. */
        readonly without: ReadonlyArray<string>;
      })
    | null;
}

/**
 * The providers the chat's cards connect (`nabla_build_provider`). Installing, signing in and keys
 * stay in Nabla's own window: the card and the agent learn only whether the provider works.
 */
export interface NablaProviderHost {
  /** A provider by the name the agent used, and what is left to do before it works. */
  readonly look: (name: string) => BuilderSource<ProviderLook>;
  /**
   * Opens Nabla's window for what is left to do. An install starts at once only when the card
   * showed its `command`; else the window shows the command and waits for the person. Gives the id
   * of the agent that works now; null when the person closed the window before that. Missing for
   * another computer: only a `signin` step can be taken from here, in its own window.
   */
  readonly run?: (name: string, command?: string | null) => Promise<string | null>;
}

export interface ProviderLook {
  readonly id: string;
  readonly name: string;
  readonly icon: NablaApp["icon"];
  /** `terminal` is a team member that works in a terminal window. */
  readonly worksIn: "chat" | "chat_only" | "teams" | "terminal";
  /** Null until Nabla has an agent for it. */
  readonly agentId: string | null;
  /** Whether it works now everywhere `worksIn` says. */
  readonly connected: boolean;
  /** What the person does next; null when Nabla's window has nothing left to do. */
  readonly step: "install" | "key" | "signin" | "turn-on" | "add" | "connect" | null;
  /** What keeps it from working, where there is no step. */
  readonly why: string | null;
  /** What `install` runs, word for word; null where the maker has no command for this computer. */
  readonly command: string | null;
  /** The maker's own page on installing it. */
  readonly guide: string | null;
  /** What the command needs first, such as Node.js. */
  readonly note: string | null;
}
