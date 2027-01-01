import { expect, it } from "@effect/vitest";
import {
  EnvironmentId,
  type NablaConnectable,
  type NablaEngineAgent,
  type NablaEvalDetail,
  type NablaInstalledAgent,
  NablaInstanceId,
  type NablaTool,
  ProviderDriverKind,
  ProviderInstanceId,
  type ServerProvider,
  ThreadId,
} from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import type * as Schema from "effect/Schema";
import * as Stream from "effect/Stream";
import { vi } from "vite-plus/test";

import * as NablaAgentDirectory from "../../../nabla/NablaAgentDirectory.ts";
import * as NablaControlPlane from "../../../nabla/NablaControlPlane.ts";
import * as NablaOrgDirectory from "../../../nabla/NablaOrgDirectory.ts";
import * as NablaToolFiles from "../../../nabla/NablaToolFiles.ts";
import * as ProviderRegistry from "../../../provider/ProviderRegistry.ts";
import * as McpInvocationContext from "../../McpInvocationContext.ts";
import * as McpToolAccess from "../../McpToolAccess.ts";
import { liveThreadsLayer } from "../../McpToolAccess.testkit.ts";
import { NO_READER_MESSAGE } from "./buildTools.ts";
import * as NablaHandlers from "./handlers.ts";
import { projectStartLayer } from "./orgProjectStart.testkit.ts";
import { NablaToolkit } from "./tools.ts";

const threadId = ThreadId.make("thread:build");

const reviewer: NablaEngineAgent = {
  agentId: "code_reviewer",
  instanceId: NablaInstanceId.make("nabla-code_reviewer"),
  name: "Code reviewer",
  description: "Reviews diffs for correctness",
  accentColor: "#7c5cff",
  baseDriver: "claudeAgent",
  homePath: null,
  model: "claude-sonnet-5-5",
  allowedModels: ["claude-sonnet-5-5"],
  effort: "high",
  runtimeModeCeiling: "auto-accept-edits",
  delegatable: true,
  enabled: true,
  builtIn: false,
  revision: 3,
  refusal: null,
};
const specialized = (agentId: string, row: Partial<NablaEngineAgent>): NablaEngineAgent => ({
  ...reviewer,
  agentId,
  instanceId: NablaInstanceId.make(`nabla-${agentId}`),
  ...row,
});

const claude: NablaInstalledAgent = {
  agentId: "claude",
  name: "Claude Code",
  instanceId: ProviderInstanceId.make("claudeAgent"),
  driver: ProviderDriverKind.make("claudeAgent"),
  refusal: null,
};

const agents = [
  reviewer,
  specialized("loner", { delegatable: false }),
  specialized("unopened", {
    delegatable: false,
    enabled: false,
    refusal: { code: "disabled", message: "Turn on Use in chat for this agent." },
  }),
  specialized("switched_off", { refusal: { code: "disabled", message: "It is turned off." } }),
  specialized("isolated", {
    refusal: { code: "isolated_harness", message: "Build one that inherits its harness." },
  }),
  // On an API key: Chat has no engine for it.
  specialized("api_writer", {
    baseDriver: null,
    delegatable: false,
    enabled: false,
    refusal: { code: "isolated_harness", message: "Build one that inherits its harness." },
  }),
  specialized("del", { delegatable: false, builtIn: true }),
  specialized("on_deepseek", { baseDriver: "acpRegistry", harness: "dsh", delegatable: false }),
];
const installed = [
  claude,
  {
    ...claude,
    agentId: "grok",
    instanceId: null,
    driver: null,
    refusal: { code: "unsupported_base", message: "It works in teams and routines." },
  },
  { ...claude, agentId: "codex", refusal: { code: "signed_out", message: "Sign in to it." } },
  { ...claude, agentId: "opencode", instanceId: ProviderInstanceId.make("opencode") },
  { ...claude, agentId: "hermes", instanceId: ProviderInstanceId.make("hub-hermes") },
  {
    ...claude,
    agentId: "deepseek",
    instanceId: ProviderInstanceId.make("hub-deepseek"),
    driver: ProviderDriverKind.make("acpRegistry"),
  },
];

const deepseek: NablaConnectable = {
  id: "dsh",
  name: "DeepSeek",
  also: ["DeepSeek Harness"],
  worksIn: "chat",
  personOnly: true,
  agentId: null,
  connected: false,
};
const connectable: ReadonlyArray<NablaConnectable> = [
  { ...deepseek, id: "claude", name: "Claude Code", also: [], agentId: "claude", connected: true },
  { ...deepseek, id: "codex", name: "Codex", also: ["ChatGPT"], worksIn: "chat" },
  deepseek,
  { ...deepseek, id: "goose", name: "Goose", also: [], worksIn: "teams", connected: true },
  { ...deepseek, id: "newer", name: "Newer", also: [], worksIn: null, connected: true },
  // Nothing is left to set up for these, but one did not start and Chat still tries the other.
  {
    ...deepseek,
    id: "opencode",
    name: "OpenCode",
    worksIn: "chat",
    agentId: "opencode",
    connected: true,
  },
  { ...deepseek, id: "hermes", name: "Hermes", agentId: "hermes", connected: true },
];
const provider = (
  instanceId: string,
  status: ServerProvider["status"],
  message?: string,
): ServerProvider => ({
  instanceId: ProviderInstanceId.make(instanceId),
  driver: ProviderDriverKind.make("claudeAgent"),
  enabled: true,
  installed: true,
  version: null,
  status,
  auth: { status: "unknown" },
  checkedAt: "2026-12-28T00:00:00.000Z",
  models: [],
  slashCommands: [],
  skills: [],
  ...(message === undefined ? {} : { message }),
});

const savedTools = new Map<string, Pick<NablaTool, "operation" | "inputs">>([
  [
    "mesh_check",
    {
      operation: "script",
      inputs: [
        { name: "ratio", kind: "number", required: true, about: "The ratio to reach" },
        { name: "teeth", kind: "array", required: true, about: "Teeth of each gear" },
        { name: "slack", kind: "number", required: false, about: "How far off it may be" },
      ],
    },
  ],
  ["title_case", { operation: "template" }],
]);

const savedEvals = new Map<string, Pick<NablaEvalDetail, "kind" | "version">>([
  ["gear_tasks", { kind: "tasks", version: 3 }],
  ["code_quality", { kind: "rubric", version: 1 }],
]);

const layer = McpToolAccess.HandlersLayer.layer(NablaHandlers.layer).pipe(
  Layer.provideMerge(
    Layer.mergeAll(
      projectStartLayer,
      NablaAgentDirectory.layer,
      NablaOrgDirectory.layerStatic([]),
      liveThreadsLayer,
      Layer.mock(NablaToolFiles.NablaToolFiles)({}),
      Layer.mock(ProviderRegistry.ProviderRegistry)({
        getProviders: Effect.succeed([
          provider("claudeAgent", "ready"),
          provider("opencode", "warning", "OpenCode did not start."),
          provider(
            "hub-hermes",
            "ready",
            "Checking ACP authentication, models, and commands in the background...",
          ),
        ]),
      }),
      Layer.mock(NablaControlPlane.NablaControlPlane)({
        toolsCheck: ({ expression }) =>
          expression === "away"
            ? Effect.fail(
                new NablaControlPlane.NablaControlPlaneHttpError({
                  operation: "toolsCheck",
                  status: 503,
                  code: "unavailable",
                  message: "Nabla is away",
                }),
              )
            : Effect.succeed({
                problems: expression?.includes("import os") ? ["Line 1: `os` is not here."] : [],
              }),
        toolsRead: ({ id }) =>
          savedTools.has(id)
            ? Effect.succeed({
                id,
                name: id,
                description: "",
                icon: "wrench",
                ...savedTools.get(id)!,
                parameters: [],
                version: "c".repeat(64),
                published: false,
                expression: "",
                serverId: null,
                toolName: null,
              })
            : Effect.fail(
                new NablaControlPlane.NablaControlPlaneHttpError({
                  operation: "toolsRead",
                  status: id === "away" ? 503 : 404,
                  code: id === "away" ? "unavailable" : "not_found",
                  message: "Nabla could not read it",
                }),
              ),
        evalsRead: ({ evalId }) => {
          const saved = savedEvals.get(evalId);
          return saved
            ? Effect.succeed({
                ...saved,
                id: evalId,
                name: evalId,
                description: "",
                tags: [],
                criteria: [],
                checks: [],
                reference: null,
              })
            : Effect.fail(
                new NablaControlPlane.NablaControlPlaneHttpError({
                  operation: "evalsRead",
                  status: evalId === "away" ? 503 : 404,
                  code: evalId === "away" ? "unavailable" : "not_found",
                  message: "Nabla could not read it",
                }),
              );
        },
        listAgents: () => Effect.succeed({ revision: "r1", agents, installed, connectable }),
        agentKit: ({ work: [work] }) =>
          work === "Nabla is away"
            ? Effect.fail(
                new NablaControlPlane.NablaControlPlaneHttpError({
                  operation: "agentKit",
                  status: 503,
                  code: "unavailable",
                  message: "Nabla is away",
                }),
              )
            : Effect.succeed({
                steps: [],
                items: [],
                ...(work === "Nabla is older"
                  ? {}
                  : { attachable: { apps: ["notion"], servers: ["mesh"] } }),
              }),
        agentsCheck: ({ agents: planned }) => {
          const [{ instructions, skills }] = planned as [(typeof planned)[number]];
          return instructions === "Nabla is away"
            ? Effect.fail(
                new NablaControlPlane.NablaControlPlaneHttpError({
                  operation: "agentsCheck",
                  status: 503,
                  code: "unavailable",
                  message: "Nabla is away",
                }),
              )
            : Effect.succeed({
                problems: [instructions, ...skills.map(({ text }) => text)].flatMap((text) =>
                  text.includes("@") ? ["CAD Designer: Instructions has an email address"] : [],
                ),
              });
        },
        appsList: () =>
          Effect.succeed({
            apps: [
              {
                id: "notion",
                name: "Notion",
                category: "Productivity",
                description: "",
                available: true,
                readOnlySupported: false,
                connected: false,
                enabled: false,
                state: null,
              },
            ],
          }),
        skillsSearch: () =>
          Effect.succeed({
            skills: [{ name: "cad_modeling", title: "CAD modeling", description: "" }],
          }),
        skillsRead: ({ name }) =>
          name === "cad_modeling"
            ? Effect.succeed({ name, title: "CAD modeling", body: "Model the part." })
            : Effect.fail(
                new NablaControlPlane.NablaControlPlaneHttpError({
                  operation: "skillsRead",
                  status: 404,
                  code: "not_found",
                  message: "Nabla has no finished skill with that name",
                }),
              ),
      }),
    ),
  ),
);

const call = (
  tool: keyof typeof NablaToolkit.tools,
  params: Schema.Json,
  {
    capabilities = ["orchestration", "nabla"],
    subagent,
  }: {
    readonly capabilities?: ReadonlyArray<McpInvocationContext.McpCapability>;
    readonly subagent?: boolean;
  } = {},
) =>
  Effect.gen(function* () {
    const toolkit = yield* NablaToolkit;
    const parts = yield* toolkit.handle(tool, params).pipe(Stream.unwrap, Stream.runCollect);
    return parts.at(-1)?.result;
  }).pipe(
    Effect.provideService(McpInvocationContext.McpInvocationContext, {
      environmentId: EnvironmentId.make("environment:build"),
      requestNamespace: "provider:build",
      thread: {
        threadId,
        providerSessionId: "provider:build",
        providerInstanceId: ProviderInstanceId.make("codex"),
        ...(subagent === undefined ? {} : { subagent }),
      },
      client: undefined,
      capabilities: new Set(capabilities),
      issuedAt: 0,
    }),
  );

const agent = {
  id: "cad_designer",
  name: "CAD Designer",
  description: "Draws parts in Fusion",
  instructions: "Draw the part.",
  check: {
    by: "person",
    title: "Only a person can judge drawing tolerances",
    how: "List every flagged callout with its place for review.",
  },
};
const toolItem = {
  id: "part_label",
  title: "Part label",
  description: "Format a part number.",
  icon: "tag",
  kind: "tool",
  mode: "create",
  template: "{{code|upper}}-{{version}}",
};
const notion = { apps: [{ id: "notion", name: "Notion" }] };
const studioTool = {
  id: "part-id",
  name: "Part id",
  description: "Extract the part id.",
  operation: "json_pointer",
  expression: "/id",
};
const skill = {
  name: "cad_drawing",
  title: "CAD drawing",
  icon: "ruler",
  description: "Draws a part.",
  whenToUse: "When a part needs a drawing.",
  tools: "Fusion",
  task: "Draw the part.",
  procedure: "1. Sketch.",
  checks: "- It is dimensioned.",
};
const step = { id: "draw", agent: "claude", name: "Draw", task: "Draw the part." };
const classify = {
  ...step,
  decision: { tool: "bug", version: "a".repeat(64), input: "query" },
};
const check = { ...step, id: "check", name: "Check", sendBack: { to: "draw" } };
const ship = { ...step, id: "ship", name: "Ship" };
const workflow = { id: "part_flow", name: "Part flow", description: "Draws a part", steps: [step] };
const draws = { agent: "claude", role: "Draws" };
const reviews = {
  agent: "nabla-code_reviewer",
  role: "Checks",
  task: "Get a drawing. Hand back what is wrong.",
};
const team = {
  id: "part_team",
  name: "Part team",
  goal: "Ship a part",
  lead: "claude",
  members: [draws, reviews],
};
/** The same team with `agent` leading it, or doing the work of its reviewer. */
const ledBy = (agent: string) => ({
  ...team,
  lead: agent,
  members: [{ ...draws, agent }, reviews],
});
const reviewedBy = (agent: string) => ({
  ...team,
  members: [draws, { ...reviews, agent }],
});
const evals = {
  question: "Which evals?",
  target: "agent",
  targetId: "code_reviewer",
  evals: [
    { id: "fits", name: "Fits", icon: "check", description: "It fits", criteria: ["No overlap"] },
  ],
};

const codeTool = {
  id: "gear_ratio",
  name: "Gear ratio",
  description: "Works out the ratio of a gear train",
  code: "def run(driver: int, driven: int) -> float:\n    return driven / driver\n",
  tests: [
    {
      about: "40 teeth over 20 is 2 to 1",
      arguments: { driver: 20, driven: 40 },
      expect: 2,
      tolerance: 0.001,
    },
    {
      about: "No driver, no ratio",
      arguments: { driver: 0, driven: 40 },
      error: "zero",
      // A model may send null for what it leaves out.
      contains: null,
      tolerance: null,
    },
  ],
};
const makeTools = { question: "Shall I make this tool?", tools: [codeTool] };

const specialist = {
  name: "Tolerance engineer",
  does: "Checks fits and clearances",
  instructions: "Work from the drawing and state every assumption.",
};
const swarm = {
  question: "Go ahead with this goal?",
  title: "Gearbox",
  goal: "Design the gearbox in docs/brief.md and hand over a drawing of every part.",
  doneWhen: ["Every part has a drawing", "The gears mesh in the simulation"],
};

const task = {
  id: "two_stage",
  task: "What is the ratio of 20:60 followed by 15:45?",
  number: { equals: 9, within: 0.01 },
  source: "Shigley, table 13-1",
  // A model may send null for what it leaves out.
  answer: null,
  points: null,
};
const testOf = (tasks: ReadonlyArray<Schema.Json>, change: object = {}) => ({
  question: "Shall I test it with these?",
  agent: "code_reviewer",
  name: "Gear tasks",
  evalId: "gear_basics",
  description: "Ratios and centre distances",
  tasks,
  ...change,
});
/** A task whose answer the saved tool `mesh_check` checks. */
const judged = (how: { readonly answerAs: string; readonly given: Schema.JsonObject }) => ({
  id: "teeth",
  task: "Pick teeth for a 9:1 train.",
  tool: { id: "mesh_check", expect: true, ...how },
});
const savedTest = {
  question: "Shall I run them again?",
  agent: "code_reviewer",
  name: "Gear tasks",
  evalId: "gear_tasks",
};

it.layer(layer)("builder tools", (it) => {
  it.effect.each<readonly [keyof typeof NablaToolkit.tools, Schema.Json]>([
    [
      "nabla_build_ask",
      {
        question: "What should it make?",
        choices: [
          { label: "CAD", icon: "ruler" },
          { label: "Code", icon: "code" },
        ],
      },
    ],
    [
      "nabla_build_ask",
      {
        question: "Research tools and best practices before designing?",
        description:
          "Researching first helps find useful tools and apps; skipping lets us design right away.",
        choices: [
          {
            label: "Research first for a stronger setup",
            icon: "search",
            description: "Look up helpful tools, apps, and best practices before designing.",
            badge: "Recommended",
          },
          {
            label: "Build quickly without research",
            icon: "zap",
            description: "Start designing right away with what you already shared.",
          },
        ],
        multiple: false,
      },
    ],
    [
      "nabla_build_ask",
      {
        question: "Which agents should join this team?",
        agentPicker: true,
        multiple: true,
        choices: [{ label: "Create new agents", icon: "plus" }],
      },
    ],
    [
      "nabla_build_ask",
      {
        question: "Pick agents for the team",
        agentPicker: true,
        multiple: true,
      },
    ],
    [
      "nabla_build_agent",
      {
        agents: [
          {
            ...agent,
            items: [
              toolItem,
              {
                id: "mesh",
                kind: "oss_program",
                mode: "attach",
                via: "mcp",
                title: "Mesh",
                description: "Inspect the mesh.",
                icon: "box",
                step: "Check the mesh",
                reason: "Already set up",
              },
            ],
            effort: "high",
            profileIcon: "compass",
            profileColor: "blue",
            profileHead: "helmet",
            ...notion,
            access: "edits",
            newSkills: [skill],
            newTools: [studioTool],
            skills: ["cad_modeling"],
          },
          { ...agent, id: "drafter", skills: ["cad_drawing"] },
          { ...agent, id: "auto_builder", runtimeMode: "auto", ...notion },
          {
            ...agent,
            id: "researcher",
            items: [
              {
                id: "studio_tool_check_quotes",
                kind: "tool",
                mode: "attach",
                title: "Quotes and numbers against the sources",
                description: "Checks quotes and numbers.",
                icon: "quote",
              },
            ],
            check: {
              by: "tool",
              id: "check_quotes",
              title: "Quotes and numbers against the sources",
              how: "Run check_quotes on the finished report and sources.",
            },
            leftOut: ["pdf-notes"],
          },
          {
            ...agent,
            id: "person_long",
            instructions: "a".repeat(7_950),
            check: {
              by: "person",
              title: "Only a person can judge scope",
              how: "b".repeat(200),
            },
          },
        ],
      },
    ],
    ...["Nabla is away", "Nabla is older"].map(
      (description): [keyof typeof NablaToolkit.tools, Schema.Json] => [
        "nabla_build_agent",
        { agents: [{ ...agent, description, instructions: description, tools: ["unknown"] }] },
      ],
    ),
    ["nabla_build_team", { ...team, workflow: { ...workflow, steps: [classify, ship] } }],
    ["nabla_build_workflow", { ...workflow, steps: [classify, { ...ship, when: "no" }] }],
    ["nabla_build_team", { ...team, workflow }],
    // Approving the card lets this member take work.
    ["nabla_build_team", reviewedBy("loner")],
    // Chat's own refusals keep an agent neither from leading nor, without an engine, from joining.
    [
      "nabla_build_team",
      {
        ...ledBy("unopened"),
        members: [
          ...ledBy("unopened").members,
          { ...reviews, agent: "grok", role: "Tests", task: "Test it." },
          { ...reviews, agent: "api_writer", role: "Writes", task: "Write it." },
        ],
      },
    ],
    ["nabla_build_squad", { ...team, workflow }],
    ["nabla_build_workflow", workflow],
    [
      "nabla_build_workflow",
      {
        ...workflow,
        steps: [
          step,
          { ...step, id: "facts", after: [] },
          { ...check, after: ["draw", "facts"], sendBack: { to: "draw", rounds: 3 } },
          { ...check, id: "check_again" },
          { ...ship, approval: "Ship this part?" },
          { ...step, id: "tell", after: ["check_again"] },
          { ...step, id: "close", after: ["ship", "tell"], approval: "Close it?" },
        ],
      },
    ],
    ["nabla_build_tools", makeTools],
    [
      "nabla_build_tools",
      {
        question: "Create this tool?",
        tools: [
          {
            id: "bug",
            name: "Bug report",
            description: "Find bug reports",
            decision: {
              provider: "sample",
              model: "sample-model",
              type: "predicate",
              question: "A bug?",
              threshold: 0.8,
              examples: [{ input: "Crashes", expect: true }],
            },
          },
        ],
      },
    ],
    [
      "nabla_change_agents",
      { changes: [], teams: Array.from({ length: 8 }, (_, i) => ({ ...team, id: `team_${i}` })) },
    ],
    [
      "nabla_change_agents",
      { changes: [{ id: "code_reviewer", action: "edit", name: "Reviewer" }], teams: [team] },
    ],
    [
      "nabla_change_agents",
      {
        changes: [
          { id: "writer", action: "edit", name: "Author" },
          { id: "old", action: "remove" },
        ],
      },
    ],
    ["nabla_build_tools", { ...makeTools, targetId: "code_reviewer" }],
    // An agent on DeepSeek does no work for a plan, and still gets tools and evals of its own.
    ["nabla_build_tools", { ...makeTools, targetId: "on_deepseek" }],
    ["nabla_build_evals", { ...evals, targetId: "on_deepseek" }],
    // Nabla checks the code again at the click, so a check that fails keeps no card away.
    ["nabla_build_tools", { ...makeTools, tools: [{ ...codeTool, code: "away" }] }],
    ["nabla_build_evals", evals],
    ["nabla_build_summary", { team: "part_team" }],
    ["nabla_build_swarm", swarm],
    [
      "nabla_build_swarm",
      {
        ...swarm,
        pieces: ["The housing", "The shafts"],
        specialists: [
          {
            ...specialist,
            skills: ["cad_modeling"],
            agent: "nabla-code_reviewer",
            pieces: ["The bearings"],
          },
          { ...specialist, name: "Gear designer", pieces: ["The pinion", "The ring gear"] },
        ],
        // One that is signed out may still be picked: the card says why it cannot work now.
        agents: ["claude", "codex", "nabla-api_writer"],
        // Whether an agent has the model is Nabla's to say, on the card.
        chosen: [
          { agent: "codex", model: "Luna 99", effort: "extra high" },
          { agent: "codex", only: "lead" },
        ],
        atOnce: 10,
        access: "full",
        checkPieces: true,
      },
    ],
    ["nabla_build_test", savedTest],
    // Nabla looks again when the card is shown, so an eval it can't read now keeps no card away.
    ["nabla_build_test", { ...savedTest, evalId: "away" }],
    [
      "nabla_build_test",
      testOf(
        [
          task,
          { id: "word", task: "Which gear is driven?", answer: ["the pinion", "pinion"] },
          { id: "why", task: "Why does it slip?", points: ["Names the worn key"] },
          {
            id: "train",
            task: "Pick teeth for a 9:1 train.",
            tool: { id: "mesh_check", answerAs: "teeth", given: { ratio: 9 }, expect: true },
          },
        ],
        {
          compare: [{ agent: "codex", effort: "high" }, { agent: "nabla-claude" }, { plain: true }],
          stakes: "critical",
          fields: ["engineering"],
          repeat: 3,
          access: "full",
        },
      ),
    ],
    ["nabla_build_test", testOf([task], { evalId: "gear_tasks", baseVersion: 3 })],
    // Nabla's own server runs these, so they can use an agent that only a person starts in Chat.
    ["nabla_build_workflow", { ...workflow, steps: [{ ...step, agent: "deepseek" }] }],
    ["nabla_build_swarm", { ...swarm, agents: ["claude", "on_deepseek"] }],
    ["nabla_build_test", { ...savedTest, agent: "on_deepseek", compare: [{ agent: "deepseek" }] }],
    // The name on its row, its id, another name for it and any spelling of these.
    // One that Chat could not start, or has not finished trying, is not connected yet either.
    ...["DeepSeek", "dsh", "deepseek-harness", "chatgpt", "OpenCode", "hermes"].map(
      (provider) => ["nabla_build_provider", { provider }] as const,
    ),
  ])("%s shows a card only where a person reads it", ([tool, params]) =>
    Effect.gen(function* () {
      expect(yield* call(tool, params)).toMatchObject({ shown: true });
      const refusal = { code: "forbidden", message: NO_READER_MESSAGE };
      expect(yield* call(tool, params, { subagent: true })).toMatchObject(refusal);
      expect(yield* call(tool, params, { capabilities: ["nabla"] })).toMatchObject(refusal);
    }),
  );

  it.effect.each<readonly [string, keyof typeof NablaToolkit.tools, Schema.Json]>([
    [
      "defined more than once",
      "nabla_build_agent",
      { agents: [{ ...agent, items: [toolItem], newTools: [{ ...studioTool, id: toolItem.id }] }] },
    ],
    [
      "registered server",
      "nabla_build_agent",
      {
        agents: [
          {
            ...agent,
            newTools: [
              {
                ...studioTool,
                operation: "mcp",
                serverId: "missing",
                toolName: "read",
                expression: "",
              },
            ],
          },
        ],
      },
    ],
    [
      "Name the local model",
      "nabla_build_agent",
      { agents: [{ ...agent, newTools: [{ ...studioTool, operation: "model", expression: "" }] }] },
    ],
    [
      "Check the expression",
      "nabla_build_agent",
      { agents: [{ ...agent, newTools: [{ ...studioTool, model: "ollama:qwen3:4b" }] }] },
    ],
    [
      "same target agent",
      "nabla_build_agent",
      { agents: [{ ...agent, items: [{ ...toolItem, target_agent_id: "other" }] }] },
    ],
    [
      "template with named inputs",
      "nabla_build_agent",
      { agents: [{ ...agent, items: [{ ...toolItem, template: "{{code|exec}}" }] }] },
    ],
    [
      "full definition",
      "nabla_build_agent",
      { agents: [{ ...agent, items: [{ ...toolItem, kind: "skill" }] }] },
    ],
    [
      "app or MCP server",
      "nabla_build_agent",
      { agents: [{ ...agent, items: [{ ...toolItem, kind: "plugin", mode: "attach" }] }] },
    ],
    [
      "Notion",
      "nabla_build_agent",
      {
        agents: [
          {
            ...agent,
            items: [
              {
                id: "notion",
                kind: "plugin",
                mode: "attach",
                via: "app",
                title: "Notion",
                icon: "book",
                description: "Read notes.",
              },
            ],
          },
        ],
      },
    ],
    [
      "Two changes",
      "nabla_change_agents",
      {
        changes: [
          { id: "a", action: "remove" },
          { id: "a", action: "edit", name: "A" },
        ],
      },
    ],
    [
      "only for edits",
      "nabla_change_agents",
      { changes: [{ id: "a", action: "remove", name: "A" }] },
    ],
    ["Send at least one", "nabla_change_agents", { changes: [] }],
    [
      "Two teams share the id `part_team`",
      "nabla_change_agents",
      { changes: [], teams: [team, { ...team, id: "Part-Team" }] },
    ],
    [
      "Team `part_team` includes `code_reviewer`, which this card removes. Choose another agent.",
      "nabla_change_agents",
      { changes: [{ id: "code_reviewer", action: "remove" }], teams: [team] },
    ],
    [
      "Team `review`: Nabla has no agent `unknown`",
      "nabla_change_agents",
      { changes: [], teams: [team, { ...reviewedBy("unknown"), id: "review" }] },
    ],
    [
      "Team `part_team`: `lead` must be one of `members`",
      "nabla_change_agents",
      { changes: [], teams: [{ ...team, lead: "cad_designer" }] },
    ],
    [
      "Team `part_team`: `claude` and `code_reviewer` have the same task",
      "nabla_change_agents",
      { changes: [], teams: [{ ...team, members: [{ ...draws, task: reviews.task }, reviews] }] },
    ],
    ["only for edits", "nabla_change_agents", { changes: [{ id: "a", action: "edit" }] }],
    ["exists", "nabla_build_agent", { agents: [{ ...agent, id: "code_reviewer" }] }],
    ["more than 3 skills", "nabla_build_agent", { agents: [{ ...agent, skills: [..."abcd"] }] }],
    ["Two agents", "nabla_build_agent", { agents: [agent, agent] }],
    [
      "skill `cad_modeling` exists",
      "nabla_build_agent",
      { agents: [{ ...agent, newSkills: [skill, { ...skill, name: "cad_modeling" }] }] },
    ],
    [
      "no skill `build_agent`",
      "nabla_build_agent",
      { agents: [{ ...agent, skills: ["build_agent"] }] },
    ],
    [
      "apps share the id",
      "nabla_build_agent",
      { agents: [{ ...agent, apps: [...notion.apps, ...notion.apps] }] },
    ],
    ["Notion", "nabla_build_agent", { agents: [{ ...agent, ...notion }] }],
    [
      "Notion",
      "nabla_build_agent",
      { agents: [{ ...agent, access: "edits", runtimeMode: "approval-required", ...notion }] },
    ],
    [
      "the app `slack`",
      "nabla_build_agent",
      { agents: [{ ...agent, apps: [{ id: "slack", name: "Slack" }] }] },
    ],
    [
      "the MCP server `notion`",
      "nabla_build_agent",
      { agents: [agent, { ...agent, id: "drafter", tools: ["mesh", "notion"] }] },
    ],
    ["`lead`", "nabla_build_team", { ...team, lead: "cad_designer" }],
    [
      "no agent `CAD Designer`",
      "nabla_build_team",
      { ...team, members: [...team.members, { agent: "CAD Designer", role: "Draws" }] },
    ],
    [
      "The id of `claudeAgent` in Nabla is `claude`",
      "nabla_build_team",
      { ...team, members: [...team.members, { agent: "claudeAgent", role: "Draws" }] },
    ],
    [
      "no agent `cad_designer`",
      "nabla_build_workflow",
      { ...workflow, steps: [{ ...step, agent: "cad_designer" }] },
    ],
    [
      "not an earlier step",
      "nabla_build_team",
      { ...team, workflow: { ...workflow, steps: [{ ...step, after: ["check"] }] } },
    ],
    [
      "requires a Decision",
      "nabla_build_workflow",
      { ...workflow, steps: [step, { ...ship, when: "yes" }] },
    ],
    [
      "only the Decision",
      "nabla_build_team",
      {
        ...team,
        workflow: {
          ...workflow,
          steps: [step, { ...classify, id: "gate" }, { ...ship, after: ["draw", "gate"] }],
        },
      },
    ],
    ["Two steps", "nabla_build_workflow", { ...workflow, steps: [step, step] }],
    [
      "waits for `draw`, so its answer is lost",
      "nabla_build_workflow",
      { ...workflow, steps: [step, { ...ship, after: [] }] },
    ],
    [
      "back to `ship`, which is not an earlier step",
      "nabla_build_workflow",
      { ...workflow, steps: [step, { ...check, sendBack: { to: "ship" } }, ship] },
    ],
    [
      "back to `check`, which only checks",
      "nabla_build_workflow",
      { ...workflow, steps: [step, check, { ...check, id: "again", sendBack: { to: "check" } }] },
    ],
    [
      "because it also waits for `draw`",
      "nabla_build_workflow",
      { ...workflow, steps: [step, check, { ...ship, after: ["draw", "check"] }] },
    ],
    [
      "because it also waits for `again`",
      "nabla_build_workflow",
      {
        ...workflow,
        steps: [
          step,
          check,
          { ...check, id: "again", after: ["draw"] },
          { ...ship, after: ["check", "again"] },
        ],
      },
    ],
    [
      "Nothing comes before step `draw`",
      "nabla_build_workflow",
      { ...workflow, steps: [{ ...step, approval: "Draw it?" }] },
    ],
    [
      "`claude` and `code_reviewer` have the same role",
      "nabla_build_team",
      { ...team, members: [{ ...draws, role: "checks" }, reviews] },
    ],
    [
      "have the same task",
      "nabla_build_team",
      {
        ...team,
        members: [{ ...draws, task: `${reviews.task}\n` }, reviews],
      },
    ],
    [
      "Say in `task` what `code_reviewer` gets",
      "nabla_build_team",
      { ...team, members: [draws, { agent: "code_reviewer", role: "Checks" }] },
    ],
    [
      "`unopened` cannot take work from the lead. Turn on Use in chat for this agent.",
      "nabla_build_team",
      reviewedBy("unopened"),
    ],
    [
      "`codex` cannot take work from the lead. Sign in to it.",
      "nabla_build_team",
      reviewedBy("codex"),
    ],
    [
      "`isolated` cannot take work from the lead. Build one that inherits",
      "nabla_build_team",
      reviewedBy("isolated"),
    ],
    ["`del`", "nabla_build_team", reviewedBy("del")],
    ...["deepseek", "on_deepseek"].flatMap(
      (id): ReadonlyArray<[string, keyof typeof NablaToolkit.tools, Schema.Json]> => {
        const inChat = `In Chat only the person gives \`${id}\` work for now`;
        return [
          [inChat, "nabla_build_team", reviewedBy(id)],
          [inChat, "nabla_build_team", ledBy(id)],
        ];
      },
    ),
    ["`codex` cannot lead the team. Sign in to it.", "nabla_build_team", ledBy("codex")],
    ["`switched_off` cannot lead the team", "nabla_build_team", ledBy("switched_off")],
    [
      "No card is shown yet. Fix this and call again:\nCAD Designer: Instructions has an email address",
      "nabla_build_agent",
      { agents: [{ ...agent, instructions: "Mail the part to someone@shop.dev." }] },
    ],
    [
      "CAD Designer: Instructions has an email address",
      "nabla_build_agent",
      { agents: [{ ...agent, newSkills: [{ ...skill, checks: "Ask someone@shop.dev." }] }] },
    ],
    [
      "Add `check`",
      "nabla_build_agent",
      {
        agents: [
          {
            id: "no_check",
            name: "No Check",
            description: "Writes drafts",
            instructions: "Write it.",
          },
        ],
      },
    ],
    [
      "must name an `id` that is in `items` (`check_quotes` is not)",
      "nabla_build_agent",
      {
        agents: [
          {
            ...agent,
            check: {
              by: "tool",
              id: "check_quotes",
              title: "Quotes check",
              how: "Run check_quotes.",
            },
          },
        ],
      },
    ],
    [
      "must name an `id` that is in `items` (`missing_skill` is not)",
      "nabla_build_agent",
      {
        agents: [
          {
            ...agent,
            check: {
              by: "skill",
              id: "missing_skill",
              title: "Skill check",
              how: "Follow missing_skill.",
            },
          },
        ],
      },
    ],
    [
      "keep them within 8000 characters",
      "nabla_build_agent",
      {
        agents: [
          {
            ...agent,
            instructions: "a".repeat(7_950),
            check: {
              by: "project",
              title: "Project tests",
              how: "b".repeat(100),
            },
          },
        ],
      },
    ],
    [
      "CAD Designer: Instructions has an email address",
      "nabla_build_agent",
      {
        agents: [
          {
            ...agent,
            check: {
              by: "project",
              title: "Project tests",
              how: "Report failures to someone@shop.dev.",
            },
          },
        ],
      },
    ],
    [
      "Fix this and call again:\nGear ratio: Line 1: `os` is not here.",
      "nabla_build_tools",
      { ...makeTools, tools: [{ ...codeTool, code: "import os" }] },
    ],
    ["Two tools", "nabla_build_tools", { ...makeTools, tools: [codeTool, codeTool] }],
    ["`claude` is no specialized agent", "nabla_build_tools", { ...makeTools, targetId: "claude" }],
    ["`del` is no specialized agent", "nabla_build_tools", { ...makeTools, targetId: "del" }],
    ["no agent `nobody`", "nabla_build_tools", { ...makeTools, targetId: "nobody" }],
    ["Two evals", "nabla_build_evals", { ...evals, evals: [...evals.evals, ...evals.evals] }],
    [
      "the name `Fits`",
      "nabla_build_evals",
      { ...evals, evals: evals.evals.flatMap((item) => [item, { ...item, id: "still_fits" }]) },
    ],
    [
      "Two choices",
      "nabla_build_ask",
      { question: "What?", choices: ["box", "code"].map((icon) => ({ label: "CAD", icon })) },
    ],
    [
      "at least two choices",
      "nabla_build_ask",
      { question: "Pick one?", choices: [{ label: "Only", icon: "box" }] },
    ],
    ["at least two choices", "nabla_build_ask", { question: "Pick one?" }],
    [
      "Two specialists",
      "nabla_build_swarm",
      { ...swarm, specialists: [specialist, { ...specialist, name: "tolerance Engineer" }] },
    ],
    [
      "the skill `lean_proofs`, which Nabla does not have",
      "nabla_build_swarm",
      { ...swarm, specialists: [{ ...specialist, skills: ["cad_modeling", "lean_proofs"] }] },
    ],
    ["no agent `nobody`", "nabla_build_swarm", { ...swarm, agents: ["claude", "nobody"] }],
    [
      "no agent `someone`",
      "nabla_build_swarm",
      { ...swarm, specialists: [{ ...specialist, agent: "someone" }] },
    ],
    [
      "no agent `someone`",
      "nabla_build_swarm",
      { ...swarm, chosen: [{ agent: "someone", effort: "low" }] },
    ],
    [
      "names no model or effort for `codex`",
      "nabla_build_swarm",
      { ...swarm, chosen: [{ agent: "codex", only: "pieces" }] },
    ],
    [
      "`codex` is in `chosen` but not in `agents`",
      "nabla_build_swarm",
      { ...swarm, agents: ["claude"], chosen: [{ agent: "codex", effort: "low" }] },
    ],
    [
      "Only one agent leads",
      "nabla_build_swarm",
      {
        ...swarm,
        agents: ["claude"],
        chosen: ["claude", "codex"].map((agent) => ({ agent, only: "lead" })),
      },
    ],
    [
      "choices for `codex`",
      "nabla_build_swarm",
      { ...swarm, chosen: ["low", "high"].map((effort) => ({ agent: "codex", effort })) },
    ],
    [
      "Gear designer would get nothing to do",
      "nabla_build_swarm",
      {
        ...swarm,
        specialists: [
          { ...specialist, pieces: ["The bearings"] },
          { ...specialist, name: "Gear designer" },
        ],
      },
    ],
    [
      "lists 201 pieces",
      "nabla_build_swarm",
      {
        ...swarm,
        pieces: Array.from({ length: 200 }, (_, index) => `Part ${index}`),
        specialists: [{ ...specialist, pieces: ["The bearings"] }],
      },
    ],
    [
      "no saved tool `gear_mesh`",
      "nabla_build_swarm",
      { ...swarm, tools: ["mesh_check", "gear_mesh"] },
    ],
    [
      "`title_case` is not a tool made of code",
      "nabla_build_swarm",
      { ...swarm, tools: ["title_case"] },
    ],
    ["no saved eval `gears`", "nabla_build_test", { ...savedTest, evalId: "gears" }],
    ["`code_quality` has no tasks", "nabla_build_test", { ...savedTest, evalId: "code_quality" }],
    ["An eval `gear_tasks` exists", "nabla_build_test", testOf([task], { evalId: "gear_tasks" })],
    [
      "no saved eval `gear_basics` to change",
      "nabla_build_test",
      testOf([task], { baseVersion: 1 }),
    ],
    [
      "at version 3 now",
      "nabla_build_test",
      testOf([task], { evalId: "gear_tasks", baseVersion: 2 }),
    ],
    [
      "what the tasks measure",
      "nabla_build_test",
      { ...savedTest, evalId: "gear_basics", tasks: [task] },
    ],
    ["Two tasks share the id", "nabla_build_test", testOf([task, task])],
    [
      "`two_stage` needs exactly one of",
      "nabla_build_test",
      testOf([{ ...task, points: ["It is nine"] }]),
    ],
    ["`bare` needs exactly one of", "nabla_build_test", testOf([{ id: "bare", task: "Why?" }])],
    [
      "`factor` has a whole number too long",
      "nabla_build_test",
      testOf([{ id: "factor", task: "The largest factor", number: { equals: 2 ** 61 - 1 } }]),
    ],
    [
      "no saved tool `gear_mesh` to check answers with",
      "nabla_build_test",
      testOf([{ id: "teeth", task: "Pick.", tool: { id: "gear_mesh", answerAs: "a", expect: 1 } }]),
    ],
    [
      "`title_case` is not a tool made of code",
      "nabla_build_test",
      testOf([
        { id: "teeth", task: "Pick.", tool: { id: "title_case", answerAs: "a", expect: 1 } },
      ]),
    ],
    [
      "Task `teeth`: `mesh_check` has no input `gears`. It takes `ratio`, `teeth`, `slack`.",
      "nabla_build_test",
      testOf([judged({ answerAs: "gears", given: { ratio: 9 } })]),
    ],
    [
      "Task `teeth`: `mesh_check` has no input `module`.",
      "nabla_build_test",
      testOf([judged({ answerAs: "teeth", given: { ratio: 9, module: 2 } })]),
    ],
    [
      "The answer goes into `teeth`, so leave it out of `given`.",
      "nabla_build_test",
      testOf([judged({ answerAs: "teeth", given: { ratio: 9, teeth: [20, 60] } })]),
    ],
    [
      "`mesh_check` also needs `ratio` in `given`.",
      "nabla_build_test",
      testOf([judged({ answerAs: "teeth", given: { slack: 0.1 } })]),
    ],
    ["each of `compare`", "nabla_build_test", { ...savedTest, compare: [{ plain: false }] }],
    ["no agent `nobody`", "nabla_build_test", { ...savedTest, agent: "nobody" }],
    [
      "no agent `someone`",
      "nabla_build_test",
      { ...savedTest, compare: [{ effort: "high" }, { agent: "someone" }] },
    ],
    [
      "can't connect `Notion`. It can connect Claude Code, Codex, DeepSeek, Goose, Newer, OpenCode, Hermes.",
      "nabla_build_provider",
      { provider: "Notion" },
    ],
    // A name in another script is no name Nabla has.
    ["can't connect `딥시크`", "nabla_build_provider", { provider: "딥시크" }],
    [
      "Claude Code is connected already and works in Chat and teams. The person changes its account or",
      "nabla_build_provider",
      { provider: "claude" },
    ],
    [
      "Goose is connected already and works in teams. The person changes",
      "nabla_build_provider",
      { provider: "Goose" },
    ],
    ["Newer is connected already. The", "nabla_build_provider", { provider: "Newer" }],
  ])("refuses a plan the card could not save: %s", ([words, tool, params]) =>
    Effect.gen(function* () {
      expect(yield* call(tool, params)).toMatchObject({
        code: "invalid_request",
        message: expect.stringContaining(words),
      });
    }),
  );

  it.effect.each<readonly [keyof typeof NablaToolkit.tools, Schema.Json]>([
    ["nabla_build_swarm", swarm],
    ["nabla_build_test", savedTest],
  ])("tells the agent that what %s starts reports back by itself", ([tool, params]) =>
    Effect.gen(function* () {
      expect(yield* call(tool, params)).toMatchObject({
        next: expect.stringMatching(/End your turn now.*comes back to this chat.*never poll/u),
      });
    }),
  );

  it.effect("reads the agent list once for all teams and only when proposing teams", () =>
    Effect.gen(function* () {
      const controlPlane = yield* NablaControlPlane.NablaControlPlane;
      using list = vi.spyOn(controlPlane, "listAgents");
      const changes = [{ id: "old", action: "remove" }];
      expect(yield* call("nabla_change_agents", { changes })).toMatchObject({
        next: expect.not.stringContaining("✓"),
      });
      expect(list).not.toHaveBeenCalled();
      const teams = [team, { ...team, id: "second" }];
      expect(yield* call("nabla_change_agents", { changes, teams })).toMatchObject({
        next: expect.stringContaining("✓"),
      });
      expect(list).toHaveBeenCalledTimes(1);
    }),
  );

  it.effect("reports a missing check alongside other card problems in one refusal", () =>
    Effect.gen(function* () {
      const { check: _omitted, ...withoutCheck } = agent;
      const result = yield* call("nabla_build_agent", {
        agents: [{ ...withoutCheck, skills: [..."abcd"] }],
      });
      expect(result).toMatchObject({
        code: "invalid_request",
        message: expect.stringMatching(/Add `check`[\s\S]*more than 3 skills/u),
      });
    }),
  );

  it.effect("keeps a provider's key and sign-in on the card", () =>
    Effect.gen(function* () {
      expect(yield* call("nabla_build_provider", { provider: "DeepSeek" })).toMatchObject({
        next: expect.stringMatching(/End your turn now.*signs in or gives Nabla its key, so ask/u),
      });
    }),
  );
});
