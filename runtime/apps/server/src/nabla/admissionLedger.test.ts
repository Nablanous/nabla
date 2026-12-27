// @effect-diagnostics nodeBuiltinImport:off - scans the server and provider source trees on disk.
import * as NodeFS from "node:fs";
import * as NodePath from "node:path";

import { describe, expect, it } from "vite-plus/test";

const REPO_ROOT = NodePath.resolve(import.meta.dirname, "../../../..");
const SOURCE_FILE = /\.tsx?$/;
const SKIPPED_FILE = /\.(?:test|testkit|fixture)\.tsx?$|\.d\.ts$/;
const SKIPPED_DIRECTORY = /^(?:node_modules|dist|__fixtures__|fixtures|testkit|testing|test)$/;

/**
 * Every way code reaches a model. A session method sends a prompt (or changes the model of a
 * running one) to a provider; the TextGeneration operations, a provider's own `textGeneration`
 * and a text generator driver's `generate` produce text with a model; a CLI command starts the
 * person's own agent CLI with a prompt it built.
 */
const ENTRANCES = {
  startTurn: /\.startTurn\b/g,
  steerTurn: /\.steerTurn\b/g,
  compactThread: /\.compactThread\b/g,
  resumeTurn: /\.resumeTurn\b/g,
  applyModelSelection: /\.applyModelSelection\b/g,
  textGeneration:
    /\.generate(?:CommitMessage|PrContent|BranchName|ThreadTitle|ReviewGuide|TranscriptionPostProcessing)\b|\.textGeneration\b|\bdriver\s*\.generate\b/g,
  // A person's terminal command that starts their own agent CLI with a prompt it builds.
  personRunCliLaunch: /\bbuild\w*LaunchPrompt\(/g,
} as const;
type Entrance = keyof typeof ENTRANCES;

const TURN_START =
  "the managed session of a run start the cost door admitted (turn.start) before opening it";
const BELOW_BACKSTOP = "a provider's own session, below the session manager's ticket backstop";
const THROUGH_TEXT_GENERATION =
  "the TextGeneration service, which admits the final selection (text.generate)";
const PROVIDER_TEXT_GENERATION =
  "a provider's own text generation, which only TextGeneration.generate reaches, admitted";

/**
 * The admitted call sites, by file. A count that changes means an entrance appeared, moved or
 * went away: check it reaches the cost door (or is not a model call), then update its row.
 */
const LEDGER: ReadonlyArray<{
  readonly file: string;
  readonly entrance: Entrance;
  readonly count: number;
  readonly why: string;
}> = [
  ...(["startTurn", "resumeTurn", "compactThread"] as const).map((entrance) => ({
    file: "apps/server/src/orchestration-v2/ProviderTurnStartService.ts",
    entrance,
    count: entrance === "startTurn" ? 5 : 4,
    why: TURN_START,
  })),
  {
    file: "apps/server/src/nabla/readyForMessage.ts",
    entrance: "startTurn",
    count: 3,
    why: `${TURN_START}, which this wraps to add what the message names (its type and two calls)`,
  },
  ...(["startTurn", "resumeTurn", "compactThread"] as const).map((entrance) => ({
    file: "apps/server/src/orchestration-v2/RunExecutionService.ts",
    entrance,
    count: 1,
    why: `${TURN_START}; only ProviderTurnStartService calls startRootRun`,
  })),
  ...(["startTurn", "steerTurn"] as const).map((entrance) => ({
    file: "apps/server/src/orchestration-v2/ProviderSessionManager.ts",
    entrance,
    count: 1,
    why: "the managed session wrapper itself, inside nablaAdmission.withTicketBackstop",
  })),
  {
    file: "apps/server/src/orchestration-v2/ProviderSessionManager.ts",
    entrance: "resumeTurn",
    count: 2,
    why: "the managed session wrapper itself (optional presence check + call), inside nablaAdmission.withTicketBackstop",
  },
  {
    file: "apps/server/src/orchestration-v2/ProviderTurnControlService.ts",
    entrance: "steerTurn",
    count: 1,
    why: "admitted as turn.steer just before; a refusal declines the steer",
  },
  {
    file: "apps/server/src/orchestration-v2/ProviderTurnControlService.ts",
    entrance: "applyModelSelection",
    count: 2,
    why: "a support check, then the call admitted as model.switch just before",
  },
  {
    file: "apps/server/src/orchestration-v2/EffectWorker.ts",
    entrance: "applyModelSelection",
    count: 1,
    why: "ProviderTurnControlService.applyModelSelection, which admits model.switch",
  },
  {
    file: "apps/server/src/orchestration-v2/Orchestrator.ts",
    entrance: "applyModelSelection",
    count: 1,
    why: "a support check that plans the effect, not a call",
  },
  ...(
    [
      ["apps/server/src/orchestration-v2/Adapters/CodexAdapterV2.ts", "startTurn", 1],
      ["packages/provider-acp/src/server/adapter.ts", "applyModelSelection", 3],
      ["packages/provider-opencode/src/server/adapter.ts", "startTurn", 2],
      ["packages/provider-opencode/src/server/v2/adapter.ts", "startTurn", 2],
    ] as const
  ).map(([file, entrance, count]) => ({ file, entrance, count, why: BELOW_BACKSTOP })),
  {
    file: "apps/server/src/textGeneration/TextGeneration.ts",
    entrance: "textGeneration",
    count: 7,
    why: "the gate: admits the final selection before a provider or text generator runs",
  },
  {
    file: "apps/server/src/textGeneration/TextGenerators.ts",
    entrance: "textGeneration",
    count: 2,
    why: "a direct model API call: the runner TextGeneration admits, and the Settings test admitted in listModels",
  },
  ...(
    [
      ["apps/server/src/git/GitManager.ts", 2],
      ["apps/server/src/orchestration-v2/ThreadLaunchService.ts", 1],
      ["apps/server/src/orchestration-v2/ThreadTitleRegenerationService.ts", 1],
      ["apps/server/src/pullRequest/PullRequestReviewGuideService.ts", 1],
      ["apps/server/src/speech/postProcessing.ts", 1],
    ] as const
  ).map(([file, count]) => ({
    file,
    entrance: "textGeneration" as const,
    count,
    why: THROUGH_TEXT_GENERATION,
  })),
  ...(
    [
      ["apps/server/src/provider/Drivers/CodexManagedProvider.ts", 6],
      ["packages/provider-opencode/src/server/driver.ts", 12],
    ] as const
  ).map(([file, count]) => ({
    file,
    entrance: "textGeneration" as const,
    count,
    why: PROVIDER_TEXT_GENERATION,
  })),
  {
    file: "apps/server/src/cli/triage.ts",
    entrance: "personRunCliLaunch",
    count: 1,
    why: "`nabla-engine triage`, run by a person, would start their own claude or codex outside the door; refused first (refuseNablaTriage)",
  },
];

/** The source with comments and string contents removed, so names in spans and docs don't count. */
const codeOf = (source: string) =>
  source.replaceAll(
    /\/\*[\s\S]*?\*\/|\/\/[^\n]*|"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|`(?:[^`\\]|\\.)*`/g,
    (token) => (token.startsWith("/") ? " " : '""'),
  );

function sourceFiles(directory: string): ReadonlyArray<string> {
  return NodeFS.readdirSync(NodePath.join(REPO_ROOT, directory), { withFileTypes: true }).flatMap(
    (entry) => {
      const path = `${directory}/${entry.name}`;
      if (entry.isDirectory()) return SKIPPED_DIRECTORY.test(entry.name) ? [] : sourceFiles(path);
      return entry.isFile() && SOURCE_FILE.test(entry.name) && !SKIPPED_FILE.test(entry.name)
        ? [path]
        : [];
    },
  );
}

/** The engine server and every package's sources, without tests or dependencies. */
function scannedFiles(): ReadonlyArray<string> {
  const packages = NodeFS.readdirSync(NodePath.join(REPO_ROOT, "packages"), { withFileTypes: true })
    .filter(
      (entry) =>
        entry.isDirectory() &&
        NodeFS.existsSync(NodePath.join(REPO_ROOT, "packages", entry.name, "src")),
    )
    .map((entry) => `packages/${entry.name}/src`);
  return ["apps/server/src", ...packages].flatMap(sourceFiles);
}

const key = (file: string, entrance: Entrance) => `${file} ${entrance}`;

describe("Nabla admission ledger", () => {
  it("lists every model-call entrance in server and provider code", () => {
    const found = new Map<string, number>();
    for (const file of scannedFiles()) {
      const code = codeOf(NodeFS.readFileSync(NodePath.join(REPO_ROOT, file), "utf8"));
      for (const [entrance, pattern] of Object.entries(ENTRANCES) as Array<[Entrance, RegExp]>) {
        const count = code.match(pattern)?.length ?? 0;
        if (count > 0) found.set(key(file, entrance), count);
      }
    }
    const ledger = new Map(LEDGER.map((row) => [key(row.file, row.entrance), row.count]));
    expect(Object.fromEntries([...found].toSorted())).toEqual(
      Object.fromEntries([...ledger].toSorted()),
    );
  });

  it("keeps the cost door in each admitted file", () => {
    const hooks: ReadonlyArray<readonly [string, string, number]> = [
      [
        "apps/server/src/orchestration-v2/ProviderTurnStartService.ts",
        "nablaAdmission.admitTurnStart(",
        1,
      ],
      ["apps/server/src/orchestration-v2/ProviderTurnControlService.ts", ".admitSteer(", 1],
      [
        "apps/server/src/orchestration-v2/ProviderTurnControlService.ts",
        "nablaAdmission.admitModelSwitch(",
        1,
      ],
      [
        "apps/server/src/textGeneration/TextGeneration.ts",
        "nablaAdmission.admitTextGeneration(",
        2,
      ],
      [
        "apps/server/src/textGeneration/TextGenerators.ts",
        "nablaAdmission.admitTextGeneration(",
        1,
      ],
      [
        "apps/server/src/orchestration-v2/ProviderSessionManager.ts",
        "nablaAdmission.withTicketBackstop(",
        1,
      ],
      ["apps/server/src/server.ts", "NablaRuntime.layerAdmission", 1],
      ["apps/server/src/server.ts", "NablaRuntime.layerServices", 1],
      ["apps/server/src/cli/triage.ts", "yield* refuseNablaTriage;", 1],
    ];
    for (const [file, hook, count] of hooks) {
      const code = codeOf(NodeFS.readFileSync(NodePath.join(REPO_ROOT, file), "utf8"));
      expect({ file, hook, count: code.split(hook).length - 1 }).toEqual({ file, hook, count });
    }
  });

  // turnStartGate.test.ts proves this wiring refuses a turn start without Nabla; this keeps the
  // server on it: the door right over the runtime core, its services at the bottom.
  it("gives the server's runtime the cost door over every model-call entrance", () => {
    const code = codeOf(
      NodeFS.readFileSync(NodePath.join(REPO_ROOT, "apps/server/src/server.ts"), "utf8"),
    ).replaceAll(/\s+/g, "");
    expect(code).toContain(
      "constlayerRuntimeDependencies=layerRuntimeCoreDependencies.pipe(Layer.provideMerge(NablaRuntime.layerAdmission.pipe(Layer.provide(layerServerSettings))),",
    );
    const dependencies = code.slice(code.indexOf("constlayerRuntimeDependencies="));
    expect(dependencies.slice(0, dependencies.indexOf(";"))).toContain(
      "Layer.provideMerge(NablaRuntime.layerServices),",
    );
    expect(code).toContain("Layer.provideMerge(layerRuntimeDependencies)");
  });
});
