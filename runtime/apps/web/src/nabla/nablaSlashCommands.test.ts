import * as Cause from "effect/Cause";
import * as Option from "effect/Option";
import { AsyncResult } from "effect/reactivity";
import { describe, expect, it } from "vite-plus/test";

import { ASK_PREFIX, shownText } from "./builder/buildItem";
import {
  NABLA_SLASH_COMMANDS,
  buildNablaSlashCommandItems,
  immediateActionForNablaSlashSelection,
  isDelAvailable,
  isDelAvailableNow,
  isMidPromptNablaSlashCommand,
  isNablaSlashCommand,
  nablaCommandAsTyped,
  nativeSlashCommandNames,
  parseNablaSlashCommand,
  resolveNablaSlashCommand,
  resolveUnavailableAgentPickerAction,
} from "./nablaSlashCommands";

describe("Nabla composer slash commands", () => {
  it("builds Nabla slash menu items reflecting embedded shell and view availability", () => {
    const embeddedItems = buildNablaSlashCommandItems({
      delAvailable: true,
      embedded: true,
      hasNablaViews: true,
    });
    expect(embeddedItems.map((item) => item.command)).toEqual([...NABLA_SLASH_COMMANDS]);
    expect(embeddedItems.find((item) => item.command === "hub")).toBeDefined();

    const standaloneItems = buildNablaSlashCommandItems({
      delAvailable: true,
      embedded: false,
      hasNablaViews: false,
    });
    expect(standaloneItems.find((item) => item.command === "hub")).toBeUndefined();
    expect(standaloneItems.map((item) => item.command)).toEqual(
      NABLA_SLASH_COMMANDS.filter((command) => command !== "hub"),
    );
  });

  it("offers /del only while the engine lists Del unrefused", () => {
    const refused = { code: "disabled", message: "Del is off." } as const;
    expect(isDelAvailable([{ agentId: "del", refusal: null }])).toBe(true);
    expect(isDelAvailable([])).toBe(false);
    expect(isDelAvailable([{ agentId: "del", refusal: refused }])).toBe(false);
    expect(isDelAvailable([{ agentId: "code_reviewer", refusal: null }])).toBe(false);

    const options = { embedded: true, hasNablaViews: true, allowUiAction: true };
    for (const delAvailable of [true, false]) {
      expect(
        buildNablaSlashCommandItems({ ...options, delAvailable }).some(
          (item) => item.command === "del",
        ),
      ).toBe(delAvailable);
      expect(immediateActionForNablaSlashSelection("del", { ...options, delAvailable })).toEqual(
        delAvailable ? { kind: "open-agent", agentId: "del" } : null,
      );
      expect(resolveNablaSlashCommand("/del", { ...options, delAvailable })).toEqual(
        delAvailable ? { kind: "action", action: { kind: "open-agent", agentId: "del" } } : null,
      );
      expect(
        resolveNablaSlashCommand("/nabla-del sketch a team", { ...options, delAvailable })?.kind,
      ).toBe(delAvailable ? "prompt" : undefined);
    }
  });

  it("hides Del once the engine's agent subscription fails, though it still carries its last list", () => {
    const listed = AsyncResult.success(
      { agents: [{ agentId: "del", refusal: null }] },
      { timestamp: 0 },
    );
    expect(isDelAvailableNow(listed)).toBe(true);
    expect(isDelAvailableNow(AsyncResult.initial())).toBe(false);
    expect(
      isDelAvailableNow(
        AsyncResult.failure(Cause.fail("subscription lost"), {
          previousSuccess: Option.some(listed),
        }),
      ),
    ).toBe(false);
    // The engine publishes a long Nabla outage as a refusal (NablaAgentRegistry).
    expect(
      isDelAvailableNow(
        AsyncResult.success(
          {
            agents: [
              {
                agentId: "del",
                refusal: { code: "nabla_unreachable", message: "Nabla is not answering." },
              },
            ],
          },
          { timestamp: 0 },
        ),
      ),
    ).toBe(false);
  });

  it("identifies Nabla slash commands and allows only /agent mid-prompt", () => {
    for (const command of NABLA_SLASH_COMMANDS) {
      expect(isNablaSlashCommand(command)).toBe(true);
      expect(isMidPromptNablaSlashCommand(command)).toBe(command === "agent");
    }
    expect(isNablaSlashCommand("model")).toBe(false);
    expect(isNablaSlashCommand("unknown")).toBe(false);
  });

  it("parses leading Nabla slash commands case-insensitively and ignores other prefixes", () => {
    expect(parseNablaSlashCommand("/delegate   review PR #42 ")).toEqual({
      command: "delegate",
      args: "review PR #42",
    });
    expect(parseNablaSlashCommand("/SPEND")).toEqual({ command: "spend", args: "" });
    expect(parseNablaSlashCommand("/routines\npending")).toEqual({
      command: "routines",
      args: "pending",
    });
    expect(parseNablaSlashCommand("/model")).toBeNull();
    expect(parseNablaSlashCommand("/compact")).toBeNull();
    expect(parseNablaSlashCommand("please /delegate this")).toBeNull();
  });

  it("maps immediate UI-action commands on menu selection", () => {
    expect(
      immediateActionForNablaSlashSelection("agent", { delAvailable: true, embedded: true }),
    ).toEqual({
      kind: "open-agents-picker",
    });
    expect(
      immediateActionForNablaSlashSelection("del", { delAvailable: true, embedded: true }),
    ).toEqual({
      kind: "open-agent",
      agentId: "del",
    });
    expect(
      immediateActionForNablaSlashSelection("hub", { delAvailable: true, embedded: true }),
    ).toEqual({
      kind: "open-shell",
      request: { place: "agents" },
    });
    expect(
      immediateActionForNablaSlashSelection("hub", { delAvailable: true, embedded: false }),
    ).toEqual({
      kind: "open-agents-picker",
    });
    expect(
      immediateActionForNablaSlashSelection("agent", {
        delAvailable: true,
        embedded: true,
        allowUiAction: false,
      }),
    ).toBeNull();
    expect(
      immediateActionForNablaSlashSelection("del", {
        delAvailable: true,
        embedded: true,
        allowUiAction: false,
      }),
    ).toBeNull();
    expect(
      immediateActionForNablaSlashSelection("hub", {
        delAvailable: true,
        embedded: true,
        allowUiAction: false,
      }),
    ).toBeNull();
    expect(
      immediateActionForNablaSlashSelection("delegate", { delAvailable: true, embedded: true }),
    ).toBeNull();
    expect(
      immediateActionForNablaSlashSelection("routines", { delAvailable: true, embedded: true }),
    ).toBeNull();
  });

  it("resolves bare UI commands to shell/view actions when embedded and prompt expansions otherwise", () => {
    expect(
      resolveNablaSlashCommand("/routines", {
        delAvailable: true,
        embedded: true,
        hasNablaViews: true,
        allowUiAction: true,
      }),
    ).toEqual({
      kind: "action",
      action: { kind: "open-shell", request: { place: "routines" } },
    });
    expect(
      resolveNablaSlashCommand("/tasks", {
        delAvailable: true,
        embedded: true,
        hasNablaViews: true,
        allowUiAction: true,
      }),
    ).toEqual({
      kind: "action",
      action: { kind: "open-view", view: "tasks" },
    });
    expect(
      resolveNablaSlashCommand("/inbox", {
        delAvailable: true,
        embedded: true,
        hasNablaViews: true,
        allowUiAction: true,
      }),
    ).toEqual({
      kind: "action",
      action: { kind: "open-view", view: "inbox" },
    });

    // Standalone or with arguments expands into a natural-language prompt using nabla_* MCP tools.
    const standaloneRoutines = resolveNablaSlashCommand("/routines", {
      delAvailable: true,
      embedded: false,
      hasNablaViews: false,
      allowUiAction: true,
    });
    expect(standaloneRoutines).toMatchObject({
      kind: "prompt",
      prompt: expect.stringContaining("nabla_routines_list"),
    });

    const routinesWithArgs = resolveNablaSlashCommand("/routines show pending proposals", {
      delAvailable: true,
      embedded: true,
      hasNablaViews: true,
      allowUiAction: true,
    });
    expect(routinesWithArgs).toMatchObject({
      kind: "prompt",
      prompt: expect.stringContaining("nabla_routine_proposals"),
    });

    const delegated = resolveNablaSlashCommand("/delegate audit auth middleware", {
      delAvailable: true,
      embedded: true,
      hasNablaViews: true,
      allowUiAction: false,
    });
    expect(delegated).toMatchObject({
      kind: "prompt",
      prompt: expect.stringContaining("delegate_task"),
    });
    expect(delegated?.kind === "prompt" && delegated.prompt).toContain("audit auth middleware");

    for (const [input, expectedTool] of [
      ["/team run release check", "nabla_team_run"],
      ["/team", "nabla_runs_list"],
      ["/squad run release check", "nabla_team_run"],
      ["/nabla-squad", "nabla_teams_list"],
      ["/swarm port every module to Python 3", "nabla_build_swarm"],
      ["/swarm", "build_swarm"],
      ["/memory git preferences", "nabla_memory_core"],
      ["/skills code review", "nabla_skills_search"],
      ["/eval security", "nabla_evals_search"],
      ["/eval is Codex better at my integrals?", "nabla_build_test"],
      ["/eval", "build_tests"],
      ["/tasks waiting", "nabla_tasks_list"],
      ["/inbox Release summary", "nabla_inbox_submit"],
      ["/spend", "nabla_spend_status"],
      ["/apps github", "nabla_apps_list"],
    ] as const) {
      const resolved = resolveNablaSlashCommand(input, {
        delAvailable: true,
        embedded: false,
        hasNablaViews: false,
        allowUiAction: true,
      });
      expect(resolved, input).toMatchObject({
        kind: "prompt",
        prompt: expect.stringContaining(expectedTool),
      });
      // Expanded prompts never start with `/` so provider CLIs never treat them as unknown slash commands.
      expect(resolved?.kind === "prompt" && resolved.prompt.startsWith("/"), input).toBe(false);
    }
  });

  it("yields a name the provider owns and offers Nabla's under /nabla-<name>", () => {
    const native = nativeSlashCommandNames([" Memory ", "agents", "skills", ""]);
    const items = buildNablaSlashCommandItems({
      delAvailable: true,
      embedded: true,
      hasNablaViews: true,
      nativeCommands: native,
    });
    const labels = items.map((item) => item.label);
    expect(labels).toContain("/nabla-memory");
    expect(labels).toContain("/nabla-skills");
    expect(labels).toContain("/agent");
    expect(labels).not.toContain("/memory");
    expect(new Set(items.map((item) => item.id)).size).toBe(items.length);

    // The provider's own `/memory` is never taken over, with or without arguments.
    expect(parseNablaSlashCommand("/memory", native)).toBeNull();
    expect(
      resolveNablaSlashCommand("/memory git", {
        delAvailable: true,
        embedded: true,
        hasNablaViews: true,
        allowUiAction: true,
        nativeCommands: native,
      }),
    ).toBeNull();
    expect(parseNablaSlashCommand("/nabla-memory git", native)).toEqual({
      command: "memory",
      args: "git",
    });
    // The prefix always works, even where nothing collides.
    expect(parseNablaSlashCommand("/nabla-tasks")).toEqual({ command: "tasks", args: "" });
    expect(parseNablaSlashCommand("/nabla-model")).toBeNull();
    expect(
      resolveNablaSlashCommand("/nabla-tasks", {
        delAvailable: true,
        embedded: true,
        hasNablaViews: true,
        allowUiAction: true,
        nativeCommands: nativeSlashCommandNames(["tasks"]),
      }),
    ).toEqual({ kind: "action", action: { kind: "open-view", view: "tasks" } });
  });

  it("routes /agent to Agent Hub or provider setup when no provider is available", () => {
    expect(
      resolveUnavailableAgentPickerAction({
        showProviderUnavailable: false,
        insideNabla: true,
        hasProviderSetupInstance: false,
      }),
    ).toBe("open-picker");
    expect(
      resolveUnavailableAgentPickerAction({
        showProviderUnavailable: true,
        insideNabla: true,
        hasProviderSetupInstance: false,
      }),
    ).toBe("open-hub");
    expect(
      resolveUnavailableAgentPickerAction({
        showProviderUnavailable: true,
        insideNabla: false,
        hasProviderSetupInstance: true,
      }),
    ).toBe("open-provider-setup");
    expect(
      resolveUnavailableAgentPickerAction({
        showProviderUnavailable: true,
        insideNabla: false,
        hasProviderSetupInstance: false,
      }),
    ).toBe("notify-unavailable");
  });

  it("shows a command as the person typed it, not the prompt the agent gets", () => {
    const sent = (typed: string) => {
      const resolved = resolveNablaSlashCommand(typed, {
        embedded: true,
        hasNablaViews: true,
        allowUiAction: false,
        delAvailable: true,
      });
      return resolved?.kind === "prompt" ? resolved.prompt : typed;
    };
    for (const command of NABLA_SLASH_COMMANDS) {
      for (const typed of [`/${command}`, `/${command} 맥에서 "this PC" 글 고치기\n\n- 파일마다`]) {
        expect(sent(typed), typed).not.toBe(typed);
        expect(nablaCommandAsTyped(sent(typed)), typed).toBe(typed);
      }
    }
    // What leads the message or was attached to it stays where it is.
    const swarm = sent("/swarm Check the links");
    expect(nablaCommandAsTyped(`[Answer](ctx:1) ${swarm}`)).toBe(
      "[Answer](ctx:1) /swarm Check the links",
    );
    expect(nablaCommandAsTyped(`${sent("/skills tables")} [notes.md](ctx:2)`)).toBe(
      "/skills tables [notes.md](ctx:2)",
    );
    // A person who writes about these tools has written just that.
    const own = "What does `nabla_build_swarm` do?";
    expect(nablaCommandAsTyped(own)).toBe(own);

    expect(shownText({ messageId: "message-1", text: swarm })).toBe("/swarm Check the links");
    expect(shownText({ messageId: `${ASK_PREFIX}1`, text: "Install it\nwith npm" })).toBe(
      "Install it",
    );
  });
});
