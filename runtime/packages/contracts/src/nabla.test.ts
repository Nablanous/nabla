import {
  NablaMcpAgentKitInput,
  NablaMcpMemoryWriteInput,
  NablaMcpOrgMessageSendInput,
  NablaMcpReportProblemInput,
  NablaMcpRoutineCreateInput,
  NablaMcpRoutineUpdateInput,
  teamToolArguments,
} from "./nablaMcp.ts";
import * as Schema from "effect/Schema";
import { describe, expect, it } from "vite-plus/test";

import {
  agentInstructions,
  checkMatchesItem,
  NablaBuildAgentInput,
  NablaBuildStep,
} from "./nablaBuild.ts";
import {
  isNablaInstanceId,
  isNablaTeam,
  findNablaAgent,
  canonicalTeamAgent,
  NablaTeamMode,
  isValidNablaOrgClaimPath,
  NABLA_ORG_THREADS_MAX,
  NablaAdmissionDecision,
  NablaAdmissionRequest,
  NablaAgentKitResponse,
  NablaAgentsResponse,
  NablaAgentsSnapshot,
  NablaEmbedTicketRequest,
  NablaMemoryAskRequest,
  NablaMemoryEntry,
  NablaMemoryEntryRef,
  NablaMemorySearchRequest,
  NablaMemoryWriteRequest,
  NablaOrgClaimReleaseRef,
  NablaOrgClaimReleaseResponse,
  NablaOrgClaimRequest,
  NablaOrgClaimResponse,
  NablaOrgClaimsResponse,
  NablaOrgMessageSendRequest,
  NablaOrgMessageSendResponse,
  NablaOrgNoticesAckRequest,
  NablaOrgNoticesAckResponse,
  NablaOrgNoticesResponse,
  NablaOrgSessionsResponse,
  NablaOrgThreadsResponse,
  NablaOverlay,
  NablaRunCancelResponse,
  NablaRunRef,
  NablaRunRequestRef,
  NablaRunRequestState,
  NablaRunState,
  NablaSkillRef,
  NablaStudioSkill,
  NablaStudioSkillCreate,
  NablaStudioSkillUpdate,
  NablaStudioToolCreate,
  NablaToolRef,
  NablaTeamRunRequest,
  NablaTeamRunRequestReceipt,
  NablaTeamsResponse,
  nablaThreadTitle,
  savedTeamAgentId,
} from "./nabla.ts";

const decodeAgents = Schema.decodeUnknownSync(NablaAgentsResponse);
// What the WebSocket RPC sends for `nabla.subscribeAgents`: the snapshot as JSON.
const encodeSnapshotJson = Schema.encodeUnknownSync(Schema.toCodecJson(NablaAgentsSnapshot));
const decodeOverlay = Schema.decodeUnknownSync(NablaOverlay);
const decodeAdmission = Schema.decodeUnknownSync(NablaAdmissionDecision);
const isMemorySearch = Schema.is(NablaMemorySearchRequest);
const isMemoryEntryRef = Schema.is(NablaMemoryEntryRef);
const isMemoryAsk = Schema.is(NablaMemoryAskRequest);
const isSkillRef = Schema.is(NablaSkillRef);
const isStudioCreate = Schema.is(NablaStudioSkillCreate);
const isStudioUpdate = Schema.is(NablaStudioSkillUpdate);
const decodeStudioSkill = Schema.decodeUnknownSync(NablaStudioSkill);
const isStudioTool = Schema.is(NablaStudioToolCreate);
const isToolRef = Schema.is(NablaToolRef);
const decodeKit = Schema.decodeUnknownSync(NablaAgentKitResponse);
const isKitInput = Schema.is(NablaMcpAgentKitInput);
const isBuildAgent = Schema.is(NablaBuildAgentInput);
const decodeBuildAgent = Schema.decodeUnknownSync(NablaBuildAgentInput);
const isBuildStep = Schema.is(NablaBuildStep);

it("keeps a capability card's MCP server id when Studio saves and reads its tool", () => {
  const id = "clean-rows";
  const entry = {
    id,
    name: "Clean rows",
    description: "Deduplicate",
    operation: "mcp",
    serverId: id,
    toolName: id,
  };
  expect(isStudioTool(entry)).toBe(true);
  expect(isToolRef({ id })).toBe(true);
  expect(isToolRef({ id: "../clean-rows" })).toBe(false);
});

it("keeps the Studio title separate from the slug and requires a revision to edit", () => {
  const fields = {
    name: "Review a patch",
    description: "Read changes",
    instructions: "# Review\n",
    icon: "git-branch",
  };
  const author = { kind: "agent", source: "chat", agentId: "basic:codex", agentName: "codex" };
  const create = { id: "review_patch", ...fields };
  const version = "a".repeat(64);
  expect(isStudioCreate(create)).toBe(true);
  expect(isStudioCreate({ ...create, id: "../a" })).toBe(false);
  expect(isStudioUpdate(fields)).toBe(false);
  expect(isStudioUpdate({ ...fields, baseVersion: version })).toBe(true);
  const card = {
    ...create,
    version,
    visibility: "private",
    published: false,
    shareUrl: null,
    attachedAgentIds: [],
    draft: false,
    editable: true,
    provenance: { createdAt: null, createdBy: author, updatedAt: null, updatedBy: author },
  };
  expect(decodeStudioSkill(card)).toEqual(card);
});

it("reads a kit answer from a newer Nabla, and takes at most eight short steps of work", () => {
  const kit = {
    steps: [{ n: 1, step: "Sort new issues in Linear.", status: "not_yet_known", by: ["linear"] }],
    items: [
      {
        id: "linear",
        kind: "not_yet_known",
        mode: "not_yet_known",
        title: "Linear",
        description: "Issues",
        icon: "linear",
        selected: true,
        requires: ["not_yet_known"],
        steps: [1],
        why: "Step 1 names Linear.",
        reason: "You mentioned it",
      },
    ],
    programs: [
      {
        about: "circuits and boards",
        steps: [1],
        asked: true,
        now: [
          {
            id: "kicad",
            name: "KiCad",
            does: "Designs circuits and boards",
            cost: "Free",
            link: "https://docs.kicad.org",
            run: "kicad-cli",
            use: "kicad-cli pcb drc board.kicad_pcb",
            check: "The rule check finds nothing.",
          },
          {
            id: "higgsfield",
            name: "Higgsfield",
            does: "Makes video",
            cost: "Spends credits",
            link: "https://higgsfield.ai/mcp",
            attach_app: "higgsfield",
            check: "Look at a few frames.",
          },
        ],
        more: [
          {
            id: "not_yet_known",
            name: "Another program",
            does: "Draws",
            cost: "Paid",
            link: "https://example.com",
            sign_in: "In the browser",
            connect_app: "heygen",
            get: "Buy it",
          },
        ],
        helps: ["ngspice (`ngspice`): Simulates circuits"],
        by_hand: ["A program with a window"],
      },
    ],
    ways: [
      {
        shape: "not_yet_known",
        about: "work with no fixed end",
        steps: [1],
        tip: "Decide by how often something changes.",
        use: [
          {
            way: "codex.persistent",
            name: "Persistent mode",
            on: "Codex",
            does: "One session keeps working for hours",
            how: "Set the effort `persistent` on `gpt-6.3-astra`",
            avoid: "Looks that mostly find nothing",
            cost: "More tokens. None while it rests",
            stop: "Say when to stop",
            ask_first: true,
            card: { provider: "codex", model: "gpt-6.3-astra", effort: "persistent" },
            seen: "Tried in Nabla on 2026-12-31",
            link: "https://example.com",
          },
          {
            way: "nabla.routine",
            name: "Routine",
            on: "Nabla",
            does: "Runs at set times",
            how: "Call `nabla_routine_create`",
            avoid: "Every few minutes",
            cost: "One run each time",
            needs: "A person who approves it",
            note: "It saves a report",
          },
        ],
      },
    ],
    setup: {
      role: "not_yet_known",
      stakes: "not_yet_known",
      fields: ["not_yet_known"],
      fields_from: "steps",
      trust: "not_yet_known",
      as_of: "2026-12-21",
      picks: [
        {
          provider: "codex",
          model: "gpt-6.3-astra",
          effort: "xhigh",
          good_enough: true,
          why: ["Good enough"],
        },
      ],
      stronger_if_connected: { model: "GPT-Ada", points: 7.1 },
    },
  };
  expect(decodeKit({ ...kit, not_yet_known: true })).toEqual(kit);
  const swarm = {
    agents: [
      {
        id: "codex",
        name: "Codex",
        does: "Writes code",
        joins: true,
        usage: "Codex · 80% left",
        model: "gpt-6.3-astra",
        effort: "medium",
        easier_pieces_only: true,
        skills: ["lean_proofs"],
      },
    ],
    not_now: [{ id: "kimi", why: "Sign in to it." }],
    leads: "codex",
    can_start: 12,
    most: { pieces: 500, specialists: 8, done_when: 8 },
    programs: ["Lean 4"],
    missing: [{ name: "Blender", get: "blender.org" }],
  };
  expect(decodeKit({ ...kit, swarm }).swarm).toEqual(swarm);
  const check = {
    by: "tool",
    id: "check_quotes",
    title: "Check quotes",
    how: "Run check_quotes on the draft.",
    steps: [1],
  };
  const left_out = {
    note: "Starts without personal skills.",
    skills: [{ name: "pdf-notes", on: "Claude Code", steps: [1] }],
  };
  expect(decodeKit({ ...kit, check, left_out })).toMatchObject({ check, left_out });

  const step = "x".repeat(300);
  expect(isKitInput({ work: Array(8).fill(step), access: "edits" })).toBe(true);
  expect(isKitInput({ work: ["x"], role: "lead", stakes: "economy", fields: ["math"] })).toBe(true);
  expect(isKitInput({ work: ["x"], swarm: true })).toBe(true);
  for (const refused of [
    { work: [] },
    { work: Array(9).fill("x") },
    { work: [`${step}x`] },
    { work: ["x"], access: "all" },
    { work: ["x"], role: "boss" },
    { work: ["x"], fields: ["a", "b", "c", "d"] },
  ]) {
    expect(isKitInput(refused), JSON.stringify(refused)).toBe(false);
  }
});

it("takes the step and the short reason of an agent's part, and an older call without them", () => {
  const part = {
    id: "linear",
    kind: "app",
    mode: "attach",
    title: "Linear",
    description: "Reads the open issues.",
    icon: "linear",
  };
  const plan = (words: { readonly step?: string; readonly reason?: string }) => ({
    agents: [
      {
        id: "triage",
        name: "Triage",
        description: "Sorts new issues.",
        instructions: "Sort them.",
        items: [{ ...part, ...words }],
      },
    ],
  });
  for (const words of [
    {},
    { step: "Read the issues", reason: "You mentioned it" },
    { step: "x".repeat(40), reason: "x".repeat(48) },
  ]) {
    expect(isBuildAgent(plan(words)), JSON.stringify(words)).toBe(true);
  }
  for (const words of [{ step: "x".repeat(41) }, { reason: "x".repeat(49) }, { reason: "" }]) {
    expect(isBuildAgent(plan(words)), JSON.stringify(words)).toBe(false);
  }
});

it("appends non-person check instructions once and matches check ids to card items", () => {
  const base = {
    id: "researcher",
    name: "Researcher",
    description: "Finds sources.",
    instructions: "Read the files first.\n",
  };
  const toolCheck = {
    by: "tool" as const,
    id: "check_quotes",
    title: "Quotes check",
    how: "Run check_quotes on the draft before handing it over.",
  };
  const once = agentInstructions({ ...base, check: toolCheck });
  expect(once).toBe(
    "Read the files first.\n\n## Before you hand it over\nRun check_quotes on the draft before handing it over.",
  );
  expect(agentInstructions({ instructions: once, check: toolCheck })).toBe(once);
  expect(
    agentInstructions({
      ...base,
      check: { by: "person", title: "Only a person can judge tone", how: "Read it yourself." },
    }),
  ).toBe(base.instructions);
  expect(agentInstructions({ ...base })).toBe(base.instructions);

  expect(checkMatchesItem(toolCheck, { id: "studio_tool_check_quotes", kind: "tool" })).toBe(true);
  expect(checkMatchesItem(toolCheck, { id: "check_quotes", kind: "tool" })).toBe(true);
  expect(checkMatchesItem(toolCheck, { id: "check_quotes", kind: "skill" })).toBe(false);
  expect(
    checkMatchesItem(
      { by: "skill", id: "review_checklist", title: "Checklist", how: "Run it." },
      { id: "review_checklist", kind: "skill" },
    ),
  ).toBe(true);
  expect(
    checkMatchesItem(
      { by: "program", id: "kicad-cli", title: "KiCad DRC", how: "Run DRC." },
      { id: "use_kicad_cli", kind: "skill" },
    ),
  ).toBe(true);
  expect(
    checkMatchesItem(
      { by: "person", title: "Only a person can judge", how: "Review it." },
      { id: "anything", kind: "tool" },
    ),
  ).toBe(false);
});

it("keeps a new agent whose id has hyphens or spaces, and refuses one that is no name", () => {
  const plan = (id: string) => ({
    agents: [{ id, name: "Level builder", description: "Builds levels.", instructions: "Build." }],
  });
  for (const id of ["crate_level_builder", "crate-level-builder", "Crate Level  Builder"]) {
    expect(decodeBuildAgent(plan(id)).agents[0]?.id, id).toBe("crate_level_builder");
  }
  for (const id of ["", "3d_builder", "../agent", "레벨", "x".repeat(33)]) {
    expect(() => decodeBuildAgent(plan(id)), id).toThrow();
  }
});

it("lets a workflow step send work back one to three times", () => {
  const step = { id: "check", name: "Check", agent: "claude", task: "Check it." };
  expect(isBuildStep(step)).toBe(true);
  for (const [rounds, taken] of [
    [undefined, true],
    [1, true],
    [3, true],
    [0, false],
    [1.5, false],
    [4, false],
  ] as const) {
    expect(isBuildStep({ ...step, sendBack: { to: "draw", rounds } }), String(rounds)).toBe(taken);
  }
});

const decodeTeamMode = Schema.decodeSync(NablaTeamMode);
const encodeTeamMode = Schema.encodeSync(NablaTeamMode);
const decodeTeams = Schema.decodeUnknownSync(NablaTeamsResponse);
const decodeReceipt = Schema.decodeUnknownSync(NablaTeamRunRequestReceipt);
const decodeRequestState = Schema.decodeUnknownSync(NablaRunRequestState);
const decodeRunState = Schema.decodeUnknownSync(NablaRunState);
const decodeCancel = Schema.decodeUnknownSync(NablaRunCancelResponse);
const isTeamRunRequest = Schema.is(NablaTeamRunRequest);
const isRunRequestRef = Schema.is(NablaRunRequestRef);
const isRunRef = Schema.is(NablaRunRef);
const decodeOrgNotices = Schema.decodeSync(NablaOrgNoticesResponse);
const decodeOrgNoticesAck = Schema.decodeSync(NablaOrgNoticesAckResponse);
const isOrgNoticesAckRequest = Schema.is(NablaOrgNoticesAckRequest);
const isMcpOrgSend = Schema.is(NablaMcpOrgMessageSendInput);

// The examples in docs/nabla/interface.md, which Nabla implements against.
const agent = {
  agentId: "code_reviewer",
  instanceId: "nabla-code_reviewer",
  name: "Code reviewer",
  description: "Reviews diffs for correctness",
  accentColor: "#7c5cff",
  baseDriver: "claudeAgent",
  homePath: null,
  model: "claude-sonnet-5-5",
  allowedModels: ["claude-sonnet-5-5"],
  effort: "high",
  runtimeModeCeiling: "auto-accept-edits",
  delegatable: false,
  enabled: true,
  builtIn: false,
  revision: 3,
  refusal: null,
};

describe("Nabla contract", () => {
  it("decodes the documented agent list and refuses instances outside nabla-*", () => {
    const refused = {
      ...agent,
      agentId: "isolated",
      instanceId: "nabla-isolated",
      accentColor: null,
      refusal: { code: "isolated_harness", message: "Runs in an isolated harness." },
    };
    // Nabla's row for an agent whose CLI Chat cannot run.
    const unplaced = {
      ...agent,
      agentId: "kimi_helper",
      instanceId: "nabla-kimi_helper",
      baseDriver: null,
      model: null,
      allowedModels: [],
      effort: null,
      runtimeModeCeiling: null,
      refusal: {
        code: "unsupported_base",
        message:
          "Chat runs agents built on Claude Code, Codex, Antigravity or a local model. This agent runs on Kimi.",
      },
    };
    const listed = decodeAgents({ revision: "r7", agents: [agent, refused, unplaced] }).agents;
    expect(listed.map((row) => row.baseDriver)).toEqual(["claudeAgent", "claudeAgent", null]);

    for (const instanceId of ["claudeAgent", "nabla-", "nabla-a.b", `nabla-${"x".repeat(60)}`]) {
      expect(
        () => decodeAgents({ revision: "r7", agents: [{ ...agent, instanceId }] }),
        instanceId,
      ).toThrow();
    }
    expect(isNablaInstanceId("nabla-del")).toBe(true);
    expect(isNablaInstanceId("claudeAgent")).toBe(false);
  });

  it("keeps an agent's optional modelLabel, and the row without a label it cannot show", () => {
    const decodeOne = (row: unknown) => decodeAgents({ revision: "r7", agents: [row] }).agents[0];
    // A Nabla that does not send it: as before.
    expect(decodeOne(agent)).not.toHaveProperty("modelLabel");
    expect(decodeOne({ ...agent, modelLabel: "Luna (OpenRouter)" })?.modelLabel).toBe(
      "Luna (OpenRouter)",
    );
    expect(decodeOne({ ...agent, modelLabel: "x".repeat(60) })?.modelLabel).toBe("x".repeat(60));
    // 60 is counted in characters (code points), not UTF-16 units.
    expect(decodeOne({ ...agent, modelLabel: "😀".repeat(60) })?.modelLabel).toBe("😀".repeat(60));
    // Too long, empty, untrimmed, a control or bidirectional mark, or another type: read as null,
    // and the agent still registers.
    const unshowable: ReadonlyArray<unknown> = [
      "",
      "   ",
      " Sonnet",
      "x".repeat(61),
      "😀".repeat(61),
      "Son\nnet",
      "Son‮net",
      7,
      null,
      {},
    ];
    for (const modelLabel of unshowable) {
      const row = decodeOne({ ...agent, modelLabel });
      expect(row?.agentId, JSON.stringify(modelLabel)).toBe("code_reviewer");
      expect(row?.modelLabel, JSON.stringify(modelLabel)).toBeNull();
    }
  });

  it("keeps a local model agent's server, and the row of one whose server it cannot read", () => {
    const decodeOne = (row: unknown) => decodeAgents({ revision: "r7", agents: [row] }).agents[0];
    expect(decodeOne(agent)).not.toHaveProperty("serverUrl");
    const local = { ...agent, baseDriver: "localModel", model: "ep_0123456789abcdef" };
    const serverUrl = "http://127.0.0.1:47600/published/v1/endpoints";
    expect(decodeOne({ ...local, serverUrl })).toMatchObject({
      baseDriver: "localModel",
      serverUrl,
    });
    for (const unreadable of ["", 7, null]) {
      expect(decodeOne({ ...local, serverUrl: unreadable })?.serverUrl).toBeNull();
    }
  });

  it("keeps how an agent's coding agent starts, and the row of one it cannot read", () => {
    const decodeOne = (row: unknown) => decodeAgents({ revision: "r7", agents: [row] }).agents[0];
    expect(decodeOne(agent)).not.toHaveProperty("harness");
    expect(decodeOne(agent)).not.toHaveProperty("launch");
    const onDeepSeek = {
      ...agent,
      baseDriver: "acpRegistry",
      harness: "dsh",
      launch: { command: "C:/nabla/python.exe", args: ["-I", "launch.py", "dsh"] },
    };
    expect(decodeOne(onDeepSeek)).toMatchObject({
      harness: "dsh",
      launch: onDeepSeek.launch,
    });
    for (const harness of ["", "Not An Id", 7, null]) {
      expect(decodeOne({ ...onDeepSeek, harness })?.harness).toBeNull();
    }
    for (const launch of ["dsh", { command: "" }, { command: "dsh", args: "-I" }, null]) {
      expect(decodeOne({ ...onDeepSeek, launch })?.launch).toBeNull();
    }
  });

  it("accepts approval requests on both routine tools and refuses full access", () => {
    const create = Schema.decodeUnknownSync(NablaMcpRoutineCreateInput);
    const update = Schema.decodeUnknownSync(NablaMcpRoutineUpdateInput);
    const routine = { name: "Brief", task: "Summarize.", everyMinutes: 60, runsIn: "chat" };
    for (const write of [
      (fields: object) => create({ ...routine, ...fields }),
      (fields: object) => update({ routineId: "brief", ...fields }),
    ]) {
      for (const turnOn of [true, false]) {
        const fields = { permission: "auto", turnOn, limits: { runtimeSeconds: 14_400 } };
        expect(write(fields)).toMatchObject(fields);
      }
      expect(() => write({ permission: "full" })).toThrow();
      expect(() => write({ turnOn: "false" })).toThrow();
    }
  });

  it("accepts 10 seconds through one day per run and tells the caller both bounds", () => {
    const create = Schema.decodeUnknownSync(NablaMcpRoutineCreateInput);
    const update = Schema.decodeUnknownSync(NablaMcpRoutineUpdateInput);
    for (const write of [
      (runtimeSeconds: number) =>
        create({ name: "Brief", task: "Summarize.", everyMinutes: 60, limits: { runtimeSeconds } }),
      (runtimeSeconds: number) => update({ routineId: "brief", limits: { runtimeSeconds } }),
    ]) {
      for (const seconds of [9, 86_401]) {
        expect(() => write(seconds)).toThrow(/10.*86400/);
      }
      for (const seconds of [10, 86_400]) {
        expect(write(seconds).limits?.runtimeSeconds).toBe(seconds);
      }
    }
  });

  it("only upgrades the named fields of old MCP calls and gives new fields precedence", () => {
    expect(
      teamToolArguments("nabla_routine_create", {
        squadId: "old",
        teamId: "new",
        task: "squad:keep",
      }),
    ).toEqual({
      teamId: "new",
      task: "squad:keep",
    });
    expect(
      teamToolArguments("nabla_tasks_list", { kind: "squad", executor: "squad:review" }),
    ).toEqual({
      kind: "team",
      executor: "team:review",
    });
    expect(
      teamToolArguments("nabla_build_team", { mode: "team", workflow: { mode: "fixed" } }),
    ).toEqual({
      mode: "dynamic",
      workflow: { mode: "workflow" },
    });
    expect(
      teamToolArguments("nabla_memory_read", { id: "mem_123", reason: "Need pricing." }),
    ).toEqual({
      entryId: "mem_123",
      reason: "Need pricing.",
    });
    expect(teamToolArguments("nabla_memory_read", { id: "old", entryId: "new" })).toEqual({
      entryId: "new",
    });
    expect(teamToolArguments("nabla_memory_forget", { id: "mem_123" })).toEqual({
      entryId: "mem_123",
    });
    expect(teamToolArguments("unrelated", { squad: "keep", id: "keep" })).toEqual({
      squad: "keep",
      id: "keep",
    });
  });

  it("reads a team's optional row fields, and the row whose fields it cannot read", () => {
    const decodeOne = (row: unknown) => decodeAgents({ revision: "r7", agents: [row] }).agents[0];
    const team = {
      ...agent,
      agentId: "team--review-team",
      instanceId: "nabla-team--review-team",
      kind: "team",
      teamId: "review-team",
      memberCount: 3,
      leadName: "Reviewer",
      faces: [
        { agentId: "codex", harness: "codex" },
        { agentId: "reviewer", profile_icon: "review" },
      ],
    };
    const read = decodeOne(team);
    expect(read?.faces).toEqual(team.faces);
    expect(decodeOne({ ...team, faces: [{ agentId: "" }] })?.faces).toBeNull();
    expect([read?.kind, read?.teamId, read?.memberCount, read?.leadName]).toEqual([
      "team",
      "review-team",
      3,
      "Reviewer",
    ]);
    expect(read !== undefined && isNablaTeam(read)).toBe(true);
    expect(isNablaTeam(decodeOne(agent)!)).toBe(false);
    expect(decodeOne(agent)).not.toHaveProperty("kind");
    // A kind or count from a newer Nabla reads as null, and the row stays.
    const legacy = decodeOne({
      ...agent,
      agentId: "squad--review-team",
      instanceId: "nabla-squad--review-team",
      squadId: "review-team",
      kind: "squad",
      mode: "team",
    })!;
    expect(legacy).toMatchObject({ kind: "team", teamId: "review-team", mode: "dynamic" });
    expect(canonicalTeamAgent(legacy)).toMatchObject({
      agentId: team.agentId,
      instanceId: team.instanceId,
    });
    expect(findNablaAgent([legacy], "instanceId", team.instanceId)).toBe(legacy);
    expect(findNablaAgent([legacy], "agentId", savedTeamAgentId("review-team"))).toBe(legacy);
    expect(findNablaAgent([read!], "agentId", legacy.agentId)).toBe(read);
    const regular = { ...legacy, kind: "agent" as const };
    expect(findNablaAgent([regular], "instanceId", team.instanceId)).toBeUndefined();
    expect(findNablaAgent([read!, regular], "instanceId", legacy.instanceId)).toBe(regular);
    expect(
      findNablaAgent([{ ...legacy, agentId: "squad--alias" }], "instanceId", team.instanceId),
    ).toBeUndefined();
    expect(decodeTeamMode("fixed")).toBe("workflow");
    expect(encodeTeamMode("dynamic")).toBe("dynamic");
    const odd = decodeOne({ ...team, kind: "future", memberCount: -1, leadName: "", teamId: 7 });
    expect([odd?.agentId, odd?.kind, odd?.memberCount, odd?.leadName, odd?.teamId]).toEqual([
      "team--review-team",
      null,
      null,
      null,
      null,
    ]);
  });

  it("streams an agent list whose label did not read, as the WebSocket RPC encodes it", () => {
    // A label the engine cannot show must not break the whole `nabla.subscribeAgents` stream.
    const listed = decodeAgents({
      revision: "r7",
      agents: [
        { ...agent, modelLabel: "Son‮net" },
        { ...agent, agentId: "writer", instanceId: "nabla-writer", modelLabel: "Writer (work)" },
        { ...agent, agentId: "plain", instanceId: "nabla-plain" },
      ],
    });
    const wire = JSON.parse(JSON.stringify(encodeSnapshotJson(listed)));
    expect(wire.agents.map((row: { modelLabel?: unknown }) => row.modelLabel)).toEqual([
      null,
      "Writer (work)",
      undefined,
    ]);
    expect(wire.agents[2]).not.toHaveProperty("modelLabel");
  });

  it("reads Agent Hub's installed agents beside the specialized ones, and none from an older Nabla", () => {
    // The installed rows interface 4.1 shows: one Chat runs, and one it cannot.
    const installed = [
      { agentId: "codex", name: "Codex", instanceId: "codex", driver: "codex", refusal: null },
      {
        agentId: "kimi",
        name: "Kimi",
        instanceId: null,
        driver: null,
        refusal: {
          code: "unsupported_base",
          message: "Chat has no engine for this agent's CLI, so it works in teams and routines.",
        },
      },
    ];
    const listed = decodeAgents({ revision: "r7", agents: [agent], installed });
    expect(listed.installed).toEqual(installed);
    expect(decodeAgents({ revision: "r7", agents: [agent] }).installed).toEqual([]);
    // The snapshot streams them as JSON.
    expect(JSON.parse(JSON.stringify(encodeSnapshotJson(listed))).installed).toEqual(installed);
    // A row on a specialized agent's instance would pick that agent without its settings.
    expect(() =>
      decodeAgents({
        revision: "r7",
        agents: [],
        installed: [{ ...installed[0], instanceId: "nabla-codex" }],
      }),
    ).toThrow();
  });

  it("decodes the documented overlay", () => {
    // Nabla's Apps relay as interface 4.2 shows it; the engine's filters keep it too
    // (NablaAgentOverlayResolver.test.ts and codexAgentOverlay.test.ts in apps/server).
    const appsRelay = {
      type: "stdio",
      command: "C:/nabla/python.exe",
      args: [
        "-I",
        "C:/nabla/backend/mcp/engine_launch.py",
        "--server",
        "apps",
        "--thread",
        "uuid",
        "--agent",
        "code_reviewer",
        "--control-plane",
        "http://127.0.0.1:8100",
        "--connection-id",
        "chat-engine",
        "--key-file",
        "C:/nabla-data/engine.key",
      ],
      env: { NABLA_ROOT: "C:/nabla-data", PYTHONUTF8: "1", PYTHONIOENCODING: "utf-8" },
    };
    const overlay = decodeOverlay({
      agentId: "code_reviewer",
      revision: 3,
      instructions: "markdown: soul, then skills (Nabla budget rules)",
      mcpServers: {
        "nabla-design": {
          type: "stdio",
          command: "C:/nabla/python.exe",
          args: ["-I", "C:/nabla/backend/mcp/engine_launch.py", "--server", "design"],
          env: { NABLA_ROOT: "C:/nabla-data" },
        },
        "nabla-apps": appsRelay,
      },
      allowedTools: ["mcp__nabla-design__*"],
      disallowedTools: [],
      additionalDirectories: [],
      model: "claude-sonnet-5-5",
      effort: "high",
      runtimeModeCeiling: "auto-accept-edits",
      refusal: null,
    });
    expect(Object.keys(overlay.mcpServers)).toEqual(["nabla-design", "nabla-apps"]);
    expect(overlay.mcpServers["nabla-apps"]).toEqual(appsRelay);
    expect(overlay).not.toHaveProperty("tools");
  });

  it("decodes the tools a local model agent calls as functions", () => {
    const tools = [
      {
        id: "sorter",
        description: "Sorter: Sorts a message.",
        parameters: {
          type: "object",
          properties: { input: { type: "string", description: "The text to give the model." } },
          required: ["input"],
          additionalProperties: false,
        },
      },
    ];
    const overlay = {
      agentId: "tickets",
      revision: 1,
      instructions: "Answer in one line.",
      mcpServers: {},
      allowedTools: [],
      disallowedTools: ["write_file", "edit_file", "run_command"],
      additionalDirectories: [],
      model: "ep_0123456789abcdef",
      effort: null,
      runtimeModeCeiling: "approval-required",
      refusal: null,
    };
    expect(decodeOverlay({ ...overlay, tools }).tools).toEqual(tools);
    expect(() => decodeOverlay({ ...overlay, tools: [{ ...tools[0], id: "" }] })).toThrow();
  });

  it("sends the message an admission is for, and null where the entrance has none", () => {
    const decodeRequest = Schema.decodeUnknownSync(NablaAdmissionRequest);
    const documented = {
      phase: "turn.start",
      threadId: "645a16f7-8041-4811-a71a-737bc359317d",
      runId: "run:thread:645a16f7-8041-4811-a71a-737bc359317d:ordinal:1",
      attemptId:
        "run-attempt:run:run%3Athread%3A645a16f7-8041-4811-a71a-737bc359317d%3Aordinal%3A1:attempt:1",
      instanceId: "claudeAgent",
      driver: "claudeAgent",
      agentId: null,
      model: "claude-sonnet-5-5",
      homePath: null,
      envNames: ["ANTHROPIC_BASE_URL"],
      transport: "cli",
      endpoint: null,
      runtimeMode: "full-access",
      threadCreatedBy: "user",
      threadCreationSource: "web",
      messageId: "a2b9c0d4-5e6f-4a1b-8c2d-3e4f5a6b7c8d",
      messageCreatedBy: "user",
      messageCreationSource: "web",
      subagent: false,
      parentThreadId: null,
      lineage: {
        rootThreadId: "645a16f7-8041-4811-a71a-737bc359317d",
        ancestors: [],
        truncated: false,
        launchedByThreadId: null,
      },
      delegatedFromThreadId: null,
      interactionMode: "default",
      effort: "high",
    };
    expect(decodeRequest(documented).messageId).toBe("a2b9c0d4-5e6f-4a1b-8c2d-3e4f5a6b7c8d");
    // A text generation outside a thread has no lineage, mode or effort.
    expect(
      decodeRequest({
        ...documented,
        phase: "text.generate",
        threadId: null,
        lineage: null,
        interactionMode: null,
        effort: null,
      }).lineage,
    ).toBeNull();
    expect(() =>
      decodeRequest({ ...documented, lineage: { ...documented.lineage, truncated: "no" } }),
    ).toThrow();
    expect(
      decodeRequest({ ...documented, phase: "model.switch", messageId: null }).messageId,
    ).toBeNull();
    const { messageId: _omitted, ...withoutMessageId } = documented;
    expect(() => decodeRequest(withoutMessageId)).toThrow();
    // A Local Models call names the loopback server it reaches (D706).
    expect(
      decodeRequest({
        ...documented,
        driver: "localModel",
        transport: "local",
        endpoint: "http://127.0.0.1:1234/v1",
      }),
    ).toMatchObject({ transport: "local", endpoint: "http://127.0.0.1:1234/v1" });
    expect(() => decodeRequest({ ...documented, transport: "gateway" })).toThrow();
  });

  it("opens the engine web's start page or one thread from an embed ticket", () => {
    const decodeTicketRequest = Schema.decodeUnknownSync(NablaEmbedTicketRequest);
    expect(decodeTicketRequest({})).toEqual({});
    expect(decodeTicketRequest({ threadId: " thread:project:a:b " })).toEqual({
      threadId: "thread:project:a:b",
    });
    for (const threadId of ["", "   ", "x".repeat(513), 7]) {
      expect(() => decodeTicketRequest({ threadId }), String(threadId)).toThrow();
    }
  });

  it("decodes both admission decisions and nothing in between", () => {
    expect(
      decodeAdmission({
        decision: "allow",
        ticket: "opaque",
        billingClass: "subscription",
        reason: null,
      }),
    ).toMatchObject({ decision: "allow", ticket: "opaque" });
    expect(
      decodeAdmission({
        decision: "refuse",
        ticket: null,
        billingClass: "metered",
        reason: { code: "metered_api_unbounded", message: "Not bounded.", hint: null },
      }),
    ).toMatchObject({ decision: "refuse", reason: { code: "metered_api_unbounded" } });

    expect(() =>
      decodeAdmission({ decision: "allow", ticket: null, billingClass: "x", reason: null }),
    ).toThrow();
    expect(() =>
      decodeAdmission({
        decision: "refuse",
        ticket: "opaque",
        billingClass: "x",
        reason: { code: "disabled", message: "Disabled." },
      }),
    ).toThrow();
  });

  it("keeps memory search within Nabla's limit and ids that stay one path segment", () => {
    const search = { threadId: "t", agentId: "basic:claudeAgent", query: "q" };
    expect(isMemorySearch({ ...search, limit: 20 })).toBe(true);
    expect(isMemorySearch({ ...search, category: "decision", limit: 10 })).toBe(true);
    expect(isMemorySearch({ ...search, category: "opinion", limit: 10 })).toBe(false);
    expect(isMemorySearch({ ...search, limit: 21 })).toBe(false);
    expect(isMemorySearch({ ...search, limit: 0 })).toBe(false);

    const decodeEntry = Schema.decodeUnknownSync(NablaMemoryEntry);
    const baseEntry = {
      id: "mem_1",
      title: "Title",
      body: "Body",
      kind: "personal",
      tags: ["ops"],
      createdAt: "2026-12-31T00:00:00.000Z",
      updatedAt: "2026-12-31T00:00:00.000Z",
      source: "engine:t",
    };
    expect(decodeEntry(baseEntry)).not.toHaveProperty("category");
    expect(decodeEntry({ ...baseEntry, category: "procedure" }).category).toBe("procedure");
    // Open string on read so a newer Nabla server's category still decodes.
    expect(decodeEntry({ ...baseEntry, category: "future_kind" }).category).toBe("future_kind");

    const isWireWrite = Schema.is(NablaMemoryWriteRequest);
    const baseWrite = {
      threadId: "t",
      agentId: "basic:claudeAgent",
      title: "Title",
      body: "Body",
      tags: [],
    };
    expect(isWireWrite(baseWrite)).toBe(true);
    expect(isWireWrite({ ...baseWrite, category: "fact", replaces: "mem_old" })).toBe(true);
    expect(isWireWrite({ ...baseWrite, category: "opinion" })).toBe(false);

    const isToolWrite = Schema.is(NablaMcpMemoryWriteInput);
    expect(isToolWrite({ title: "Title", body: "Body" })).toBe(false);
    expect(isToolWrite({ title: "Title", body: "Body", category: "opinion" })).toBe(false);
    expect(
      isToolWrite({ title: "Title", body: "Body", category: "decision", replaces: "mem_old" }),
    ).toBe(true);

    const caller = { threadId: "t", agentId: "code_reviewer" };
    expect(isMemoryEntryRef({ ...caller, entryId: "notes/2026" })).toBe(true);
    for (const id of [".", "..", ""]) {
      expect(isMemoryEntryRef({ ...caller, entryId: id }), id).toBe(false);
      expect(isSkillRef({ name: id }), id).toBe(false);
    }

    // A person reads the reason, so an empty one is no request.
    const ask = { ...caller, entryId: "notes/2026", reason: "The launch plan needs it." };
    expect(isMemoryAsk(ask)).toBe(true);
    expect(isMemoryAsk({ ...ask, reason: "  " })).toBe(false);
    expect(isMemoryAsk({ ...caller, entryId: "notes/2026" })).toBe(false);
  });

  it("decodes the documented team answers and refuses a status outside Nabla's words", () => {
    expect(decodeTeams({ squads: [] })).toEqual({ teams: [] });
    expect(decodeTeams({ teams: [], squads: ["invalid"] })).toEqual({ teams: [] });
    expect(
      decodeTeams({
        teams: [
          {
            id: "release_review",
            name: "Release review",
            description: "Reviews a release branch",
            agents: ["code_reviewer", "tester"],
            nodes: [
              {
                id: "review",
                kind: "agent",
                role: "Reviewer",
                agents: ["code_reviewer"],
                permission: null,
              },
              { id: "test", kind: "agent", role: null, agents: ["tester"], permission: "edits" },
            ],
          },
        ],
      }).teams[0]?.nodes.map((node) => node.id),
    ).toEqual(["review", "test"]);
    expect(
      decodeReceipt({ requestId: "rr-1", status: "pending_approval", approveIn: "Nabla Inbox" }),
    ).toMatchObject({ status: "pending_approval" });
    // A request is never created already approved: that would be a run nobody approved.
    expect(() =>
      decodeReceipt({ requestId: "rr-1", status: "approved", approveIn: "Nabla Inbox" }),
    ).toThrow();

    const request = { requestId: "rr-1", teamId: "release_review" };
    expect(decodeRequestState({ ...request, status: "pending_approval" })).toEqual({
      ...request,
      status: "pending_approval",
    });
    expect(
      decodeRequestState({ ...request, status: "approved", runId: "run-7", reason: null }),
    ).toMatchObject({ runId: "run-7" });
    expect(() => decodeRequestState({ ...request, status: "withdrawn" })).toThrow();

    const run = {
      runId: "run-7",
      teamId: "release_review",
      status: "ok",
      startedAt: "2026-11-16T10:00:00Z",
      finishedAt: "2026-11-16T10:04:00Z",
      nodes: [{ id: "review", status: "ok" }],
      output: "No blocking findings.",
      problems: [],
    };
    expect(decodeRunState(run).nodes).toEqual([{ id: "review", status: "ok" }]);
    expect(
      decodeRunState({ ...run, status: "running", finishedAt: null, output: null }).status,
    ).toBe("running");
    expect(() => decodeRunState({ ...run, status: "done" })).toThrow();
    expect(decodeRunState(run)).not.toHaveProperty("swarms");
    const swarm = {
      node: "coordinator",
      phase: "working",
      round: 1,
      paused: false,
      counts: { done: 41, failed: 1, running: 6, total: 60 },
      pieces: [
        { id: "p7", title: "Login page", state: "failed", worker: "Codex", reason: "Timed out" },
        { id: "p8", title: "Sign up page", state: "running", worker: null },
      ],
      piecesNotShown: 58,
    };
    expect(decodeRunState({ ...run, swarms: [swarm] }).swarms).toEqual([swarm]);
    const { pieces: _pieces, piecesNotShown: _more, ...counted } = swarm;
    expect(decodeRunState({ ...run, swarms: [counted] }).swarms).toEqual([counted]);
    const aimed = {
      ...counted,
      phase: "judging",
      goalMet: 1,
      goalTotal: 2,
      goal: [
        { text: "Every page renders", state: "met" },
        { text: "The tests pass", state: "unmet", why: "Two of 40 fail." },
      ],
    };
    expect(decodeRunState({ ...run, swarms: [aimed] }).swarms).toEqual([aimed]);
    // A newer Nabla may change the summary: the rest of the status still reads.
    expect(decodeRunState({ ...run, swarms: [{ ...swarm, counts: "41 of 60" }] })).toMatchObject({
      status: "ok",
      swarms: null,
    });
    expect(decodeCancel({ ok: true, status: "stopped" })).toEqual({ ok: true, status: "stopped" });
  });

  it("keeps team, request and run ids one path segment and permissions Nabla's own", () => {
    const caller = { threadId: "t", agentId: "basic:claudeAgent" };
    const runRequest = {
      ...caller,
      teamId: "release_review",
      query: "Review the release branch.",
      workspace: null,
      permission: "plan",
      threadTitle: null,
    };
    expect(isTeamRunRequest(runRequest)).toBe(true);
    expect(isTeamRunRequest({ ...runRequest, permission: "full-access" })).toBe(false);
    // The title Nabla's Inbox shows: trimmed, at most 200 characters (code points).
    const title = `${"r".repeat(199)}🚀`;
    expect(isTeamRunRequest({ ...runRequest, threadTitle: title })).toBe(true);
    expect(isTeamRunRequest({ ...runRequest, threadTitle: `${title}s` })).toBe(false);
    expect(isTeamRunRequest({ ...runRequest, threadTitle: "  " })).toBe(false);
    expect(nablaThreadTitle(`  ${title}  and more`)).toBe(title);
    expect(nablaThreadTitle(`${"r".repeat(199)} tail`)).toBe("r".repeat(199));
    expect(nablaThreadTitle("   ")).toBeNull();
    for (const id of [".", "..", ""]) {
      expect(isTeamRunRequest({ ...runRequest, teamId: id }), id).toBe(false);
      expect(isRunRequestRef({ ...caller, requestId: id }), id).toBe(false);
      expect(isRunRef({ ...caller, runId: id }), id).toBe(false);
    }
  });

  it("decodes the documented organization tool routes and enforces bounds", () => {
    const decodeOrgThreads = Schema.decodeUnknownSync(NablaOrgThreadsResponse);
    const decodeOrgSessions = Schema.decodeUnknownSync(NablaOrgSessionsResponse);
    const decodeOrgSend = Schema.decodeUnknownSync(NablaOrgMessageSendResponse);
    const decodeOrgClaims = Schema.decodeUnknownSync(NablaOrgClaimsResponse);
    const decodeOrgClaim = Schema.decodeUnknownSync(NablaOrgClaimResponse);
    const decodeOrgRelease = Schema.decodeUnknownSync(NablaOrgClaimReleaseResponse);
    const isOrgSendRequest = Schema.is(NablaOrgMessageSendRequest);
    const isOrgClaimRequest = Schema.is(NablaOrgClaimRequest);
    const isOrgClaimReleaseRef = Schema.is(NablaOrgClaimReleaseRef);

    expect(decodeOrgThreads({ threads: ["thread-1", "thread-2"] }).threads).toHaveLength(2);
    expect(() =>
      decodeOrgThreads({
        threads: Array.from({ length: NABLA_ORG_THREADS_MAX + 1 }, (_, i) => `t-${i}`),
      }),
    ).toThrow();

    const sessions = decodeOrgSessions({
      project: "web-app",
      sessions: [
        {
          project: { id: "release", name: "Release" },
          address: "shared:sess-1",
          title: "Login page",
          agent: "Claude Code",
          personLabel: "Paul Kim",
          mine: false,
          state: "running",
          claim: { id: "cl_01", summary: "src/auth/**" },
          updatedAt: "2026-11-20T10:00:00Z",
        },
        {
          address: "thread:t-2",
          title: "",
          agent: null,
          personLabel: "You",
          mine: true,
          state: "idle",
          claim: null,
          updatedAt: null,
        },
      ],
      sent: [{ id: "om_01", to: "shared:sess-1", state: "held", at: "2026-11-20T10:01:00Z" }],
    });
    expect(sessions.project).toBe("web-app");
    expect(sessions.sessions[0]?.project).toEqual({ id: "release", name: "Release" });
    expect(sessions.sessions[1]).not.toHaveProperty("project");
    expect(sessions.sessions).toHaveLength(2);
    expect(sessions.sent[0]?.state).toBe("held");

    expect(
      decodeOrgSend({
        id: "om_01",
        to: "shared:sess-1",
        state: "held",
        note: "Held until the receiving session's owner allows it.",
      }),
    ).toMatchObject({ state: "held" });
    expect(
      decodeOrgSend({
        id: "om_02",
        to: "thread:t-2",
        state: "waiting",
        note: "That session reads it at the start of its next turn. It wakes nobody.",
      }),
    ).toMatchObject({ state: "waiting" });
    expect(
      decodeOrgSend({
        id: "om_03",
        to: "thread:t-2",
        state: "delivered",
        deadlineAt: "2026-12-31T05:20:00Z",
        note: "You are woken once, when all your answers are in or at 05:20 UTC.",
      }),
    ).toMatchObject({ state: "delivered", deadlineAt: "2026-12-31T05:20:00Z" });
    expect(
      decodeOrgNotices({
        text: "## Notices from other sessions\n...",
        ids: ["om_02"],
        notices: [
          {
            id: "om_02",
            kind: "tell",
            from: { address: "thread:t-1", agent: "Nabla App" },
            sentAt: "2026-12-31T04:00:00Z",
            text: "Rebased dev.",
          },
        ],
      }).notices,
    ).toHaveLength(1);
    expect(
      isOrgNoticesAckRequest({
        threadId: "t-2",
        agentId: "basic:claudeAgent",
        runId: "run-1",
        ids: ["om_02"],
      }),
    ).toBe(true);
    expect(decodeOrgNoticesAck({ told: 1 })).toEqual({ told: 1 });
    expect(
      isMcpOrgSend({
        kind: "tell",
        to: "thread:t-2",
        text: "Rebased dev.",
        about: "rebase",
        requestId: "req_1",
      }),
    ).toBe(true);
    expect(
      isMcpOrgSend({
        to: "thread:t-2",
        text: "Missing kind.",
        requestId: "req_2",
      }),
    ).toBe(false);
    expect(
      decodeOrgSend({
        state: "refused",
        code: "paused",
        note: "Agent messages are paused.",
      }),
    ).toMatchObject({ state: "refused", code: "paused" });
    expect(() => decodeOrgSend({ state: "held" })).toThrow();

    const claim = {
      id: "cl_01",
      holder: {
        address: "shared:sess-1",
        agent: "Codex",
        personLabel: "Mina Lee",
        mine: false,
      },
      taskRef: "task_abc",
      paths: ["src/auth/**"],
      note: "Changing token refresh",
      since: "2026-11-20T10:00:00Z",
      ends: "idle",
    };
    expect(decodeOrgClaims({ claims: [claim] }).claims).toHaveLength(1);
    expect(decodeOrgClaim({ state: "claimed", claim })).toMatchObject({ state: "claimed" });
    expect(
      decodeOrgClaim({
        state: "claimed_by_other",
        heldBy: [claim],
        note: "Another session already claims this (see heldBy).",
      }),
    ).toMatchObject({ state: "claimed_by_other" });
    expect(decodeOrgRelease({ state: "released" })).toEqual({ state: "released" });

    const caller = { threadId: "t-1", agentId: "basic:claudeAgent" };
    expect(
      isOrgSendRequest({
        ...caller,
        to: "shared:sess-1",
        text: "Hold off on auth.",
        replyTo: null,
        requestId: "req_1-a",
      }),
    ).toBe(true);
    expect(
      isOrgSendRequest({
        ...caller,
        to: "shared:sess-1",
        text: "Hold off on auth.",
        replyTo: null,
        requestId: "bad id!",
      }),
    ).toBe(false);
    expect(
      isOrgClaimRequest({
        ...caller,
        taskRef: null,
        paths: ["src/auth/**"],
        note: "Auth work",
        requestId: "req-1",
      }),
    ).toBe(true);
    expect(
      isOrgClaimRequest({
        ...caller,
        taskRef: null,
        paths: Array.from({ length: 21 }, (_, i) => `src/f${i}.ts`),
        note: "Too many",
        requestId: "req-1",
      }),
    ).toBe(false);

    for (const validPath of ["src/auth/**", "src/auth/session.ts", "a..b.ts", "*.md"]) {
      expect(isValidNablaOrgClaimPath(validPath), validPath).toBe(true);
    }
    for (const badPath of [
      "",
      " src/a.ts",
      "/etc/passwd",
      "../secret.ts",
      "src/../secret.ts",
      "..",
      "C:/work/file.ts",
      "src\\auth.ts",
      "src/a\nb.ts",
      "a".repeat(201),
    ]) {
      expect(isValidNablaOrgClaimPath(badPath), badPath).toBe(false);
    }

    for (const id of [".", "..", ""]) {
      expect(isOrgClaimReleaseRef({ ...caller, claimId: id }), id).toBe(false);
    }
    expect(isOrgClaimReleaseRef({ ...caller, claimId: "cl_01" })).toBe(true);
  });
});

it("bounds problem reports in Unicode code points and limits steps to six", () => {
  const valid = Schema.is(NablaMcpReportProblemInput);
  const report = {
    kind: "missing",
    area: "computer_use",
    severity: "slows",
    title: "🧭".repeat(120),
    happened: "🧭".repeat(600),
    expected: "🧭".repeat(300),
    workaround: "🧭".repeat(300),
    steps: Array.from({ length: 6 }, () => "🧭".repeat(160)),
  };
  expect(valid(report)).toBe(true);
  for (const field of ["title", "happened", "expected", "workaround"] as const) {
    expect(valid({ ...report, [field]: report[field] + "!" })).toBe(false);
  }
  expect(valid({ ...report, steps: [...report.steps, "more"] })).toBe(false);
  expect(valid({ ...report, steps: ["🧭".repeat(161)] })).toBe(false);
  expect(valid({ ...report, area: "custom" })).toBe(false);
});
