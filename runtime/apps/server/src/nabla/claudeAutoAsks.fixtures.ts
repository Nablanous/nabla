import type { CanUseTool } from "@anthropic-ai/claude-agent-sdk";

// Claude supplies these optional fields even when it has no value for them.
const absent = (...keys: string[]) => Object.fromEntries(keys.map((key) => [key, undefined]));

const base = {
  displayName: "Bash",
  description: "git push --dry-run",
  toolUseID: "toolu_measure_1",
  ...absent("blockedPath", "title", "defaultToNo", "agentID"),
};

const rule = (requestId: string) => ({
  ...base,
  decisionReasonType: "rule",
  serverPolicyAskOnly: false,
  ...absent("suggestions", "decisionReason", "suppressAlwaysAllowRule"),
  requestId,
});

const classifier = (count: number, requestId: string) => ({
  ...base,
  toolUseID: `toolu_measure_${count}`,
  decisionReasonType: "classifier",
  decisionReason: `${count} consecutive actions were blocked. Please review the transcript before continuing.\n\nLatest blocked action: [User Boundary] Local fixture block.`,
  suggestions: [
    {
      type: "addRules" as const,
      rules: [{ toolName: "Bash", ruleContent: "git push *" }],
      behavior: "allow" as const,
      destination: "localSettings" as const,
    },
  ],
  ...absent("suppressAlwaysAllowRule"),
  requestId,
});

export const claudeAutoAsks = [
  rule("dd58a059-9602-43fb-83df-4ab7b2ee5080"),
  rule("5835be2e-9ec8-4861-855d-bfc57fdbd715"),
  {
    ...base,
    description: "(( echo a ) )",
    suggestions: [],
    decisionReason:
      "Claude Code can't be sure it read this command the way the shell will, so it can't rule out a dangerous removal. Read the command, and don't go ahead if you can't tell what it does.",
    decisionReasonType: "safetyCheck",
    suppressAlwaysAllowRule: true,
    requestId: "270be2c4-2b3c-453a-b4d5-c75d8dc10aaa",
  },
  rule("0ee240a1-c8f2-4e9c-ae83-c71c605ece43"),
  classifier(3, "d0cf18a0-cbb0-486a-8169-0bcbb8c49826"),
  classifier(4, "bdd36524-d8da-4874-b837-215a359b2b2b"),
  classifier(5, "b7bb1b2d-8d67-4e73-9f73-845324cb1abb"),
].map((options, index) => ({
  name: `${options.decisionReasonType} ${index + 1}`,
  tool: "Bash",
  input: { command: options.description },
  options: (signal: AbortSignal): Parameters<CanUseTool>[2] => ({
    ...structuredClone(options),
    signal,
  }),
}));
