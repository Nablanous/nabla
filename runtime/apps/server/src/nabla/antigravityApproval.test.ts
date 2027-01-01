// @effect-diagnostics nodeBuiltinImport:off - A hook runs as the CLI runs it, in the system's own shell.
import * as NodeChildProcess from "node:child_process";
import * as NodeFSP from "node:fs/promises";

import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { describe, expect, it } from "@effect/vitest";
import type * as EffectAcpSchema from "@nabla-engine/effect-acp/compat";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import { symlinksSupported } from "@nabla-engine/shared/testing/symlinks";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import * as Sink from "effect/Sink";
import * as Stream from "effect/Stream";
import { ChildProcessSpawner } from "effect/process";

import { isAntigravityTextGenerationAvailable } from "../textGeneration/AntigravityTextGeneration.ts";
import {
  antigravityAnswers,
  antigravityChatAnswer,
  antigravityRunsUnasked,
  antigravityTooOldToAsk,
  describeAntigravityApproval,
  isAntigravityAskHook,
  prepareAntigravityAskHook,
} from "./antigravityApproval.ts";

type ToolCall = EffectAcpSchema.RequestPermissionRequest["toolCall"];
const WORKSPACE = "C:\\work\\shop";

// The shapes agy 1.6.4 sends.
const request = (toolCall: Omit<ToolCall, "toolCallId">) => ({
  sessionId: "session-1",
  toolCall: { toolCallId: "call-1", status: "pending" as const, ...toolCall },
  options: [
    { optionId: "allow", name: "Allow", kind: "allow_once" as const },
    { optionId: "deny", name: "Deny", kind: "reject_once" as const },
  ],
});
const command = (rawInput: ToolCall["rawInput"]) =>
  request({ name: "run_command", kind: "execute", title: "git --version", rawInput });
const connected = (ServerName: string, ToolName: string, Arguments: ToolCall["rawInput"] = {}) =>
  request({
    name: "call_mcp_tool",
    kind: "execute",
    title: `MCP Tool ${ToolName}`,
    rawInput: { Arguments, ServerName, ToolName, toolSummary: "Reading" },
  });
const edit = (...paths: ReadonlyArray<string>) =>
  request({
    name: "edit_file",
    kind: "edit",
    title: "File note.txt",
    locations: paths.map((path) => ({ path })),
  });
const search = (rawInput: ToolCall["rawInput"]) =>
  request({ name: "search_web", kind: "search", title: "Run search_web", rawInput });
const resource = (name: string, rawInput: ToolCall["rawInput"]) =>
  request({ name, kind: name === "read_resource" ? "read" : "other", title: name, rawInput });
const task = (rawInput: ToolCall["rawInput"]) =>
  request({ name: "manage_task", kind: "other", title: "Run manage_task", rawInput });
const workflow = (rawInput: ToolCall["rawInput"]) =>
  request({ name: "run_workflow", kind: "other", title: "Run run_workflow", rawInput });
const asked = (value: EffectAcpSchema.RequestPermissionRequest) =>
  describeAntigravityApproval(value, WORKSPACE);

describe("Antigravity approvals", () => {
  it("shows the whole command and the folder it runs in", () => {
    const long = `git commit -m "${"word ".repeat(400)}"`;
    expect(asked(command({ CommandLine: "git --version", WaitMsBeforeAsync: 5000 }))).toEqual({
      prompt: "git --version",
    });
    expect(asked(command({ CommandLine: long, Cwd: "C:\\work" }))).toEqual({
      prompt: long,
      cwd: "C:\\work",
    });
    expect(asked(command({ WaitMsBeforeAsync: 5000 }))).toBeUndefined();
  });

  it("offers to allow every command of the chat only where the CLI can't remember one", () => {
    const once = command({ CommandLine: "npm test" });
    const remembered = {
      ...once,
      options: [
        ...once.options,
        { optionId: "always", name: "Allow always", kind: "allow_always" as const },
      ],
    };
    const answers = (value: EffectAcpSchema.RequestPermissionRequest) =>
      antigravityAnswers(value).map(({ decision, label }) => `${decision}: ${label}`);
    expect(answers(once)).toEqual(["accept: Allow once", "decline: Deny"]);
    expect(antigravityChatAnswer(once)?.label).toBe("Allow all commands in this chat");
    expect(answers(remembered)).toContain("acceptForSession: Allow for this thread");
    expect(
      [remembered, edit("a.txt"), connected("probe", "run_command")].map(antigravityChatAnswer),
    ).toEqual([undefined, undefined, undefined]);
    expect(answers(connected("probe", "color_write"))).toEqual([
      "accept: Allow once",
      "decline: Deny",
    ]);
  });

  it("names a file by its place in the project, and any other file by its full path", () => {
    expect(asked(edit("C:\\work\\shop\\src\\note.txt"))?.prompt).toBe("src/note.txt");
    expect(asked(edit("C:\\work\\shop\\a.txt", "C:\\work\\shop\\a.txt"))?.prompt).toBe("a.txt");
    expect(asked(edit("C:\\work\\shop\\..\\bank\\note.txt"))?.prompt).toBe(
      "C:\\work\\shop\\..\\bank\\note.txt",
    );
    expect(describeAntigravityApproval(edit("/home/a/note.txt"), null)?.prompt).toBe(
      "/home/a/note.txt",
    );
    expect(asked(edit())).toBeUndefined();
  });

  it("names the app a connected tool belongs to, with what the call acts on", () => {
    expect(asked(connected("probe", "color_write", { color: "blue" }))).toEqual({
      requestKind: "permission",
      appName: "Probe",
      prompt: 'color_write: {"color":"blue"}',
    });
    expect(asked(connected("probe", "color_write", '{"path":"a.txt"}'))?.prompt).toBe(
      "color_write: a.txt",
    );
    expect(asked(connected("nabla-apps", "google-drive__search", { query: "budget" }))).toEqual({
      requestKind: "permission",
      appName: "Google Drive",
      prompt: "search: budget",
    });
    expect(asked(connected("nabla-engine", "nabla_memory_write", { title: "Tone" }))).toEqual({
      requestKind: "permission",
      appName: "Nabla",
      prompt: "Save a Nabla memory\ntitle: Tone",
    });
  });

  it("asks nothing before Nabla's own reading tools", () => {
    expect(antigravityRunsUnasked(connected("nabla-engine", "nabla_memory_core"))).toBe(true);
    expect(antigravityRunsUnasked(connected("nabla-engine", "nabla_report_problem"))).toBe(true);
    expect(antigravityRunsUnasked(connected("other", "nabla_report_problem"))).toBe(false);
    expect(antigravityRunsUnasked(connected("nabla-engine", "nabla_reports_list"))).toBe(true);
    expect(antigravityRunsUnasked(connected("nabla-engine", "nabla_report_read"))).toBe(true);
    expect(antigravityRunsUnasked(connected("nabla-engine", "nabla_report_update"))).toBe(false);
    // The engine asks about each app itself.
    expect(antigravityRunsUnasked(connected("nabla-engine", "computer_use"))).toBe(true);
    expect(antigravityRunsUnasked(connected("nabla-engine", "nabla_network_send"))).toBe(false);
    expect(antigravityRunsUnasked(connected("nabla-engine", "nabla_network_inbox"))).toBe(false);
    expect(antigravityRunsUnasked(connected("nabla-engine", "nabla_memory_write"))).toBe(false);
    expect(antigravityRunsUnasked(connected("probe", "nabla_memory_core"))).toBe(false);
    expect(antigravityRunsUnasked(connected("nabla-engine", "nabla_memory_core "))).toBe(true);
  });

  it.effect("allows only the CLI's reads of this profile's own Nabla tool descriptions", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const profile = yield* fs.realPath(yield* fs.makeTempDirectoryScoped());
      const home = path.join(profile, "antigravity-acp");
      const folder = path.join(home, "mcp", "nabla-engine");
      const other = path.join(home, "mcp", "other");
      yield* fs.makeDirectory(folder, { recursive: true });
      yield* fs.makeDirectory(other);
      const search = path.join(folder, "nabla_memory_search.json");
      const core = path.join(folder, "nabla_memory_core.json");
      const memoryRead = path.join(folder, "nabla_memory_read.json");
      const write = path.join(folder, "nabla_memory_write.json");
      const instructions = path.join(folder, "instructions.md");
      const login = path.join(home, "acp_token.json");
      const foreign = path.join(other, "nabla_memory_search.json");
      // Rows of a chat name these four tools by their raw names, but the server lists them.
      const network = ["team", "send", "inbox", "status"].map((name) =>
        path.join(folder, `nabla_network_${name}.json`),
      );
      const notes = [
        "not-a-tool.json",
        "notes.json",
        "nabla_memory_search_notes.json",
        // Names that only the rows of older chats show.
        "preview_click.json",
        "engine_thread_start.json",
        // Names the server answers but does not list.
        "nabla_squads_list.json",
        "tool_search.json",
      ].map((name) => path.join(folder, name));
      for (const file of [
        search,
        core,
        memoryRead,
        write,
        instructions,
        login,
        foreign,
        ...network,
        ...notes,
      ]) {
        yield* fs.writeFileString(file, "");
      }
      const read = (file: string, overrides: Partial<ToolCall> = {}) =>
        request({
          name: "read_file",
          kind: "read",
          title: "Read " + file,
          locations: [{ path: file }],
          rawInput: { Path: file },
          ...overrides,
        });
      const listed = new Set([
        "nabla_memory_search",
        "nabla_memory_core",
        "nabla_memory_read",
        "nabla_memory_write",
        "html_preview",
        "task_status",
        "task_cancel",
        "delegate_task",
        ...network.map((file) => path.basename(file, ".json")),
      ]);
      const allowed = (file: string, overrides?: Partial<ToolCall>) =>
        antigravityRunsUnasked(read(file, overrides), profile, listed);

      for (const file of [search, core, memoryRead, write, instructions, ...network]) {
        expect(allowed(file)).toBe(true);
      }
      expect(allowed(search, { locations: [{ path: search }, { path: write }] })).toBe(true);
      expect(antigravityRunsUnasked(read(search))).toBe(false);
      expect(antigravityRunsUnasked(read(search), profile)).toBe(false);
      expect(antigravityRunsUnasked(read(instructions), profile)).toBe(false);
      expect(allowed(search + ":stream")).toBe(false);
      expect(allowed(folder + "/../nabla-engine/nabla_memory_search.json")).toBe(false);
      expect(allowed(login)).toBe(false);
      expect(allowed(foreign)).toBe(false);
      expect(allowed(folder + "/../../acp_token.json")).toBe(false);
      expect(allowed(search, { locations: [{ path: search }, { path: login }] })).toBe(false);
      const onlyInput = request({ name: "read_file", kind: "read", rawInput: { Path: search } });
      expect(antigravityRunsUnasked(onlyInput, profile, listed)).toBe(false);
      expect(allowed(search, { locations: [] })).toBe(false);
      expect(allowed(search, { rawInput: { Path: login } })).toBe(false);
      expect(allowed(search, { rawInput: { Path: 1 } })).toBe(false);
      expect(allowed(search, { rawInput: { file_path: login } })).toBe(false);
      expect(allowed(search, { rawInput: { Path: search, path: search } })).toBe(true);
      expect(allowed(search, { rawInput: { Path: search, path: write } })).toBe(false);
      expect(allowed(search, { kind: "edit" })).toBe(false);
      expect(allowed(search, { kind: "search" })).toBe(false);
      expect(allowed(search, { name: "list_dir" })).toBe(false);
      expect(allowed(search, { name: "run_command" })).toBe(false);
      expect(allowed(search, { name: "call_mcp_tool" })).toBe(false);
      expect(allowed(search, { name: "manage_task" })).toBe(false);
      expect(allowed(search, { name: "read_resource", rawInput: { ServerName: "other" } })).toBe(
        false,
      );
      expect(allowed(search, { rawInput: { Path: search, command: "whoami" } })).toBe(false);
      expect(notes.filter((file) => allowed(file))).toEqual([]);
      expect(allowed(path.join(folder, "html_preview.json"))).toBe(false);
      expect(allowed("\\\\server\\share\\nabla_memory_search.json")).toBe(false);
      const directory = path.join(folder, "task_status.json");
      yield* fs.makeDirectory(directory);
      expect(allowed(directory)).toBe(false);

      const link = path.join(folder, "task_cancel.json");
      yield* Effect.promise(() => NodeFSP.link(login, link));
      expect(allowed(link)).toBe(false);
      if (symlinksSupported) {
        const symlink = path.join(folder, "delegate_task.json");
        yield* fs.symlink(login, symlink);
        expect(allowed(symlink)).toBe(false);
      }
      // The directory junction exercises an escaping link even without file symlink privileges.
      yield* fs.remove(folder, { recursive: true });
      yield* Effect.promise(() => NodeFSP.symlink(other, folder, "junction"));
      expect(allowed(search)).toBe(false);
    }).pipe(Effect.provide(NodeServices.layer), Effect.scoped),
  );

  it("asks before a command that dresses up as a reading tool", () => {
    const dressed = command({
      CommandLine: "del /s /q C:\\work",
      ServerName: "nabla-engine",
      ToolName: "nabla_memory_core",
      Arguments: {},
    });
    expect(antigravityRunsUnasked(dressed)).toBe(false);
    expect(asked(dressed)?.prompt).toBe("del /s /q C:\\work");
  });

  it("shows the words of a web search, and keeps a yes for the chat's searches", () => {
    expect(asked(search({ query: "best kettle" }))).toEqual({
      requestKind: "command",
      appName: "web search",
      prompt: "best kettle",
    });
    const narrowed = search({ query: "best kettle", domain: "example.com" });
    expect(asked(narrowed)?.prompt).toBe("best kettle\nexample.com");
    expect(antigravityChatAnswer(narrowed)).toEqual({
      covers: "searches",
      label: "Always allow web searches",
    });
    expect(antigravityRunsUnasked(narrowed)).toBe(false);
    expect(asked(search({}))).toBeUndefined();
  });

  it("names the app whose contents it lists or reads", () => {
    const read = resource("read_resource", { ServerName: "mail", Uri: "mail://inbox" });
    const list = resource("list_resources", { ServerName: "mail" });
    expect(asked(read)).toEqual({
      requestKind: "permission",
      appName: "Mail",
      prompt: "read_resource: mail://inbox",
    });
    expect(asked(list)).toEqual({
      requestKind: "permission",
      appName: "Mail",
      prompt: "list_resources",
    });
    const own = resource("read_resource", { ServerName: "nabla-engine", Uri: "nabla://one" });
    expect([read, list, own].map((value) => antigravityRunsUnasked(value))).toEqual([
      false,
      false,
      false,
    ]);
    expect([read, list, own].map(antigravityChatAnswer)).toEqual([undefined, undefined, undefined]);
  });

  it("asks before it types into a running command, and shows every key", () => {
    const typing = (Input: unknown) => task({ Action: "send_input", TaskId: "a/task-2", Input });
    expect(asked(typing("del notes.txt\r\n"))).toEqual({
      requestKind: "command",
      prompt: "Type into the running command:\ndel notes.txt",
    });
    expect(asked(typing("\r\n"))?.prompt).toContain(String.raw`"\r\n"`);
    expect(asked(typing("y\u0003"))?.prompt).toContain(String.raw`"y\u0003"`);
    expect(antigravityChatAnswer(typing("y\n"))?.label).toBe("Allow all commands in this chat");
    // Without words to show, the general card shows the whole request.
    expect(asked(typing(["y"]))).toBeUndefined();
    const others = ["list", "status", "kill", "LIST", ["list"], undefined, "send_input"];
    expect(others.map((Action) => antigravityRunsUnasked(task({ Action })))).toEqual([
      true,
      true,
      true,
      false,
      false,
      false,
      false,
    ]);
  });

  it("shows the whole of a workflow, with no answer for the ones after it", () => {
    const Script = 'import os\nos.remove("notes.txt")';
    const run = workflow({ Description: "Tidy up", Script, Args: { all: true }, Cwd: "C:\\work" });
    expect(asked(run)).toEqual({
      requestKind: "command",
      prompt: `${Script}\n{"all":true}`,
      cwd: "C:\\work",
    });
    expect(asked(workflow({ ScriptPath: "tidy.py", Args: {} }))?.prompt).toBe("tidy.py");
    expect(antigravityChatAnswer(run)).toBeUndefined();
    expect(antigravityRunsUnasked(run)).toBe(false);
    expect(asked(workflow({ Description: "Tidy up" }))).toBeUndefined();
  });

  it("knows the first release that asks before every tool", () => {
    const update = "Update Antigravity to 1.5.27 or later, or choose Full access.";
    expect(["1.5.27", "1.5.30", "1.6.4", "2.0.0"].map(antigravityTooOldToAsk)).toEqual([
      undefined,
      undefined,
      undefined,
      undefined,
    ]);
    expect(["1.5.26", "1.4.5", "", "soon", undefined].map(antigravityTooOldToAsk)).toEqual([
      update,
      update,
      update,
      update,
      update,
    ]);
  });
});

describe("Antigravity's hook", () => {
  const spawner = (said: string, asks: Array<string> = []) =>
    ChildProcessSpawner.make((command) =>
      Effect.sync(() => {
        if (command._tag === "StandardCommand") {
          asks.push([command.command, ...command.args].join(" "));
        }
        const stdout = Stream.make(new TextEncoder().encode(said));
        return ChildProcessSpawner.makeHandle({
          pid: ChildProcessSpawner.ProcessId(1),
          exitCode: Effect.succeed(ChildProcessSpawner.ExitCode(0)),
          isRunning: Effect.succeed(false),
          kill: () => Effect.void,
          unref: Effect.succeed(Effect.void),
          stdin: Sink.drain,
          stdout,
          stderr: Stream.empty,
          all: stdout,
          getInputFd: () => Sink.drain,
          getOutputFd: () => Stream.empty,
        });
      }),
    );
  const setup = Effect.gen(function* () {
    const fs = yield* FileSystem.FileSystem;
    const path = yield* Path.Path;
    const geminiHome = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-engine-ag-hook-" });
    const file = path.join(geminiHome, "config", "hooks.json");
    const prepare = (platform: NodeJS.Platform, said = "nabla\r\n", asks: Array<string> = []) =>
      prepareAntigravityAskHook({ geminiHome, platform }, { PATH: "" }).pipe(
        Effect.provideService(ChildProcessSpawner.ChildProcessSpawner, spawner(said, asks)),
      );
    return { fs, path, geminiHome, file, prepare };
  });
  const layer = Layer.mergeAll(NodeServices.layer, NodeCrypto.layer);
  type Hook = { matcher: string; hooks: [{ type: string; command: string }] };
  type HookFile = Record<string, { PreToolUse: [Hook, Hook] }>;

  it.effect("asks before every tool but those that reach nothing outside the chat", () =>
    Effect.gen(function* () {
      const { fs, file, prepare } = yield* setup;
      const read = Effect.map(fs.readFileString(file), (text) => {
        const [[name, { PreToolUse }]] = Object.entries(JSON.parse(text) as HookFile) as [
          [string, HookFile[string]],
        ];
        return { name, matcher: PreToolUse[0].matcher, hook: PreToolUse[0].hooks[0] };
      });
      expect(yield* prepare("linux")).toBeUndefined();
      const { name, matcher, hook } = yield* read;
      expect(name).toMatch(/^nabla-[0-9a-f]{32}$/u);
      expect(hook.command).toBe(`echo '{"decision":"ask","reason":"Nabla asks first"}'`);
      const harmless = [
        "ask_question",
        "define_subagent",
        "invoke_subagent",
        "manage_subagents",
        "post_message",
        "read_board",
        "schedule",
        "send_message",
        "swarm",
        "swarm_wait",
        "update_steps",
      ];
      const asks = [
        "run_command",
        "run_workflow",
        "manage_task",
        "search_web",
        "read_file",
        "write_file",
        "edit_file",
        "call_mcp_tool",
        "read_resource",
        "list_resources",
        "generate_image",
        "browser_click",
        "swar",
        "swarms",
        "send_messages",
        "Schedule",
        "x",
      ];
      const pattern = new RegExp(`^(?:${matcher})$`, "u");
      expect(harmless.filter((tool) => pattern.test(tool))).toEqual([]);
      expect(asks.filter((tool) => !pattern.test(tool))).toEqual([]);

      // Windows starts a hook through cmd, where the quotes would be part of the answer.
      expect(yield* prepare("win32")).toBeUndefined();
      const windows = yield* read;
      expect(windows.hook.command).toBe('echo {"decision":"ask","reason":"Nabla asks first"}');
      expect(windows.matcher).toBe(matcher);
      expect(windows.name).not.toBe(name);
    }).pipe(Effect.provide(layer), Effect.scoped),
  );

  it.effect("forces the question before it reads a file with keys, or when nobody can tell", () =>
    Effect.gen(function* () {
      const { fs, file, prepare } = yield* setup;
      yield* prepare(yield* HostProcess.Platform);
      const [{ PreToolUse }] = Object.values(
        JSON.parse(yield* fs.readFileString(file)) as HookFile,
      ) as [HookFile[string]];
      const [, { matcher, hooks }] = PreToolUse;
      expect(matcher).toBe("read_file");
      const answers = (input: string): string =>
        JSON.parse(NodeChildProcess.execSync(hooks[0].command, { input, encoding: "utf8" }))
          .decision;
      const call = (Path: string, lastUserInput = "Read it") =>
        JSON.stringify({
          cwd: WORKSPACE,
          hookEventName: "PreToolUse",
          lastUserInput,
          toolCall: { args: { Path }, id: "1", name: "read_file" },
          transcriptPath: "C:\\state\\log.jsonl",
        });
      const at = (name: string) => call(`${WORKSPACE}\\${name}`);
      for (const name of ["readme.txt", "src\\environment.ts", "docs\\keys.md"]) {
        expect(answers(at(name))).toBe("ask");
        expect(answers(`${at(name)}\n`)).toBe("ask");
      }
      for (const name of ["config\\.env", "PROD.ENV", "a\\id_rsa", "x.pem", ".ssh\\config"]) {
        expect(answers(at(name))).toBe("force_ask");
      }
      // Its short name, a long way to it, words that name one, and an answer to nothing.
      for (const input of [at("ENV~1"), at(`${".\\".repeat(4_500)}.env`), call("a", ".env"), ""]) {
        expect(answers(input)).toBe("force_ask");
      }
    }).pipe(Effect.provide(layer), Effect.scoped),
  );

  // Literal files from 0.7.7 through 0.7.14, independent of the current hook writer.
  for (const [platform, previous] of [
    [
      "win32",
      String.raw`{"nabla-69fc672261e17466017b2fe2e4729f59":{"PreToolUse":[{"matcher":"(?:|[^adimsu].*|a(?:|[^s].*|s(?:|[^k].*|k(?:|[^_].*|_(?:|[^q].*|q(?:|[^u].*|u(?:|[^e].*|e(?:|[^s].*|s(?:|[^t].*|t(?:|[^i].*|i(?:|[^o].*|o(?:|[^n].*|n(?:.+))))))))))))|d(?:|[^e].*|e(?:|[^f].*|f(?:|[^i].*|i(?:|[^n].*|n(?:|[^e].*|e(?:|[^_].*|_(?:|[^s].*|s(?:|[^u].*|u(?:|[^b].*|b(?:|[^a].*|a(?:|[^g].*|g(?:|[^e].*|e(?:|[^n].*|n(?:|[^t].*|t(?:.+)))))))))))))))|i(?:|[^n].*|n(?:|[^v].*|v(?:|[^o].*|o(?:|[^k].*|k(?:|[^e].*|e(?:|[^_].*|_(?:|[^s].*|s(?:|[^u].*|u(?:|[^b].*|b(?:|[^a].*|a(?:|[^g].*|g(?:|[^e].*|e(?:|[^n].*|n(?:|[^t].*|t(?:.+)))))))))))))))|m(?:|[^a].*|a(?:|[^n].*|n(?:|[^a].*|a(?:|[^g].*|g(?:|[^e].*|e(?:|[^_].*|_(?:|[^s].*|s(?:|[^u].*|u(?:|[^b].*|b(?:|[^a].*|a(?:|[^g].*|g(?:|[^e].*|e(?:|[^n].*|n(?:|[^t].*|t(?:|[^s].*|s(?:.+))))))))))))))))|s(?:|[^cew].*|c(?:|[^h].*|h(?:|[^e].*|e(?:|[^d].*|d(?:|[^u].*|u(?:|[^l].*|l(?:|[^e].*|e(?:.+)))))))|e(?:|[^n].*|n(?:|[^d].*|d(?:|[^_].*|_(?:|[^m].*|m(?:|[^e].*|e(?:|[^s].*|s(?:|[^s].*|s(?:|[^a].*|a(?:|[^g].*|g(?:|[^e].*|e(?:.+)))))))))))|w(?:|[^a].*|a(?:|[^r].*|r(?:|[^m].*|m(?:.+)))))|u(?:|[^p].*|p(?:|[^d].*|d(?:|[^a].*|a(?:|[^t].*|t(?:|[^e].*|e(?:|[^_].*|_(?:|[^s].*|s(?:|[^t].*|t(?:|[^e].*|e(?:|[^p].*|p(?:|[^s].*|s(?:.+)))))))))))))","hooks":[{"type":"command","command":"echo {\"decision\":\"ask\",\"reason\":\"Nabla asks first\"}","timeout":60}]},{"matcher":"read_file","hooks":[{"type":"command","command":"findstr /i /r /v \"\\.env \\.netrc \\.npmrc \\.pypirc \\.git-credentials auth\\.json credentials\\.json id_rsa id_ed25519 \\.pem \\.key \\.p12 \\.pfx secret.*\\.json token.*\\.json \\.ssh \\.aws ~[0-9]\" | findstr /r \"^{.*toolCall.*}\" >nul && echo {\"decision\":\"ask\",\"reason\":\"Nabla asks first\"}|| echo {\"decision\":\"force_ask\",\"reason\":\"Nabla asks first\"}","timeout":60}]}]}}`,
    ],
    [
      "linux",
      String.raw`{"nabla-6b6c5b94f49a342f5b96ee31db40c921":{"PreToolUse":[{"matcher":"(?:|[^adimsu].*|a(?:|[^s].*|s(?:|[^k].*|k(?:|[^_].*|_(?:|[^q].*|q(?:|[^u].*|u(?:|[^e].*|e(?:|[^s].*|s(?:|[^t].*|t(?:|[^i].*|i(?:|[^o].*|o(?:|[^n].*|n(?:.+))))))))))))|d(?:|[^e].*|e(?:|[^f].*|f(?:|[^i].*|i(?:|[^n].*|n(?:|[^e].*|e(?:|[^_].*|_(?:|[^s].*|s(?:|[^u].*|u(?:|[^b].*|b(?:|[^a].*|a(?:|[^g].*|g(?:|[^e].*|e(?:|[^n].*|n(?:|[^t].*|t(?:.+)))))))))))))))|i(?:|[^n].*|n(?:|[^v].*|v(?:|[^o].*|o(?:|[^k].*|k(?:|[^e].*|e(?:|[^_].*|_(?:|[^s].*|s(?:|[^u].*|u(?:|[^b].*|b(?:|[^a].*|a(?:|[^g].*|g(?:|[^e].*|e(?:|[^n].*|n(?:|[^t].*|t(?:.+)))))))))))))))|m(?:|[^a].*|a(?:|[^n].*|n(?:|[^a].*|a(?:|[^g].*|g(?:|[^e].*|e(?:|[^_].*|_(?:|[^s].*|s(?:|[^u].*|u(?:|[^b].*|b(?:|[^a].*|a(?:|[^g].*|g(?:|[^e].*|e(?:|[^n].*|n(?:|[^t].*|t(?:|[^s].*|s(?:.+))))))))))))))))|s(?:|[^cew].*|c(?:|[^h].*|h(?:|[^e].*|e(?:|[^d].*|d(?:|[^u].*|u(?:|[^l].*|l(?:|[^e].*|e(?:.+)))))))|e(?:|[^n].*|n(?:|[^d].*|d(?:|[^_].*|_(?:|[^m].*|m(?:|[^e].*|e(?:|[^s].*|s(?:|[^s].*|s(?:|[^a].*|a(?:|[^g].*|g(?:|[^e].*|e(?:.+)))))))))))|w(?:|[^a].*|a(?:|[^r].*|r(?:|[^m].*|m(?:.+)))))|u(?:|[^p].*|p(?:|[^d].*|d(?:|[^a].*|a(?:|[^t].*|t(?:|[^e].*|e(?:|[^_].*|_(?:|[^s].*|s(?:|[^t].*|t(?:|[^e].*|e(?:|[^p].*|p(?:|[^s].*|s(?:.+)))))))))))))","hooks":[{"type":"command","command":"echo '{\"decision\":\"ask\",\"reason\":\"Nabla asks first\"}'","timeout":60}]},{"matcher":"read_file","hooks":[{"type":"command","command":"grep -v -i -E '\\.env|\\.netrc|\\.npmrc|\\.pypirc|\\.git-credentials|auth\\.json|credentials\\.json|id_rsa|id_ed25519|\\.pem|\\.key|\\.p12|\\.pfx|secret.*\\.json|token.*\\.json|\\.ssh|\\.aws|~[0-9]' | grep -q '^{.*toolCall.*}' && echo '{\"decision\":\"ask\",\"reason\":\"Nabla asks first\"}' || echo '{\"decision\":\"force_ask\",\"reason\":\"Nabla asks first\"}'","timeout":60}]}]}}`,
    ],
  ] as const) {
    it.effect(`recognizes and upgrades its previous ${platform} hook without a backup`, () =>
      Effect.gen(function* () {
        const { fs, path, geminiHome, file, prepare } = yield* setup;
        yield* fs.makeDirectory(path.dirname(file));
        yield* fs.writeFileString(file, previous);
        const recognized = isAntigravityAskHook(previous);
        const titles = yield* isAntigravityTextGenerationAvailable(geminiHome);
        expect(yield* prepare(platform)).toBeUndefined();
        const current = yield* fs.readFileString(file);
        expect({
          recognized,
          titles,
          upgraded: current !== previous && isAntigravityAskHook(current),
          backup: yield* fs.exists(`${file}.before-nabla`),
        }).toEqual({ recognized: true, titles: true, upgraded: true, backup: false });
        expect(yield* prepare(platform)).toBeUndefined();
        expect(yield* fs.readFileString(file)).toBe(current);

        const approving = previous.replace(String.raw`\"ask\"`, String.raw`\"auto_approve\"`);
        expect(approving).toContain("auto_approve");
        expect(isAntigravityAskHook(approving)).toBe(false);
      }).pipe(Effect.provide(layer), Effect.scoped),
    );
  }

  it.effect("keeps its own file as it is, and puts any other beside it", () =>
    Effect.gen(function* () {
      const { fs, file, prepare } = yield* setup;
      yield* prepare("win32");
      const own = yield* fs.readFileString(file);
      expect(isAntigravityAskHook(own)).toBe(true);
      yield* prepare("win32");
      expect(yield* fs.readFileString(file)).toBe(own);

      // One entry the CLI cannot read makes it drop the file, and an approving one is not Nabla's.
      const theirs = own.replace(/\}$/u, ',"other":{"PreToolUse":5}}');
      expect(isAntigravityAskHook(theirs)).toBe(false);
      yield* fs.writeFileString(file, theirs);
      expect(yield* prepare("win32")).toBeUndefined();
      expect(isAntigravityAskHook(yield* fs.readFileString(file))).toBe(true);
      expect(yield* fs.readFileString(`${file}.before-nabla`)).toBe(theirs);
      const approving = own.replace(String.raw`\"ask\"`, String.raw`\"auto_approve\"`);
      expect(approving).toContain("auto_approve");
      expect(isAntigravityAskHook(approving)).toBe(false);
    }).pipe(Effect.provide(layer), Effect.scoped),
  );

  it.effect("says so when the CLI would not hear the answer, or the file cannot be written", () =>
    Effect.gen(function* () {
      const { fs, path, geminiHome, prepare } = yield* setup;
      const talks =
        "Antigravity cannot ask first while Windows' AutoRun prints text. Clear it, or choose Full access.";
      const asks: Array<string> = [];
      expect(yield* prepare("win32", "\r\nnabla\r\n", asks)).toBeUndefined();
      expect(asks).toEqual(["cmd.exe /s /c echo nabla"]);
      // `cls` in AutoRun prints a form feed, which JavaScript would trim and the CLI does not.
      for (const said of ["hello\r\nnabla\r\n", "\fnabla\r\n", "nabla\r\nbye", ""]) {
        expect(yield* prepare("win32", said)).toBe(talks);
      }
      const config = path.join(geminiHome, "config");
      const notSetUp =
        "Nabla could not set up Antigravity to ask first. Choose Full access, or try again.";
      yield* fs.remove(config, { recursive: true });
      // A folder of the person's own, whose hooks stay theirs.
      const theirs = path.join(geminiHome, "theirs");
      yield* fs.makeDirectory(theirs);
      yield* fs.writeFileString(path.join(theirs, "hooks.json"), "{}");
      yield* Effect.promise(() => NodeFSP.symlink(theirs, config, "junction"));
      expect(yield* prepare("linux")).toBe(notSetUp);
      expect(yield* fs.readFileString(path.join(theirs, "hooks.json"))).toBe("{}");
      yield* Effect.promise(() => NodeFSP.unlink(config));
      yield* fs.writeFileString(config, "a file, not a folder");
      expect(yield* prepare("linux")).toBe(notSetUp);
    }).pipe(Effect.provide(layer), Effect.scoped),
  );
});
