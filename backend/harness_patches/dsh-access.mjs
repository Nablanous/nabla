// Nabla: holds every conversation of a DeepSeek Harness process to what its chat allows now (D880).
//
// Access: dsh writes the access a conversation began with into that conversation's log, and puts the log
// before DSH_PERMISSION_MODE. A chat that went from full access to Ask, or a conversation begun in a
// terminal, would keep the old one.
// Questions: dsh's sandbox keeps a command from writing, not from reading a secret or sending it away, and
// dsh asks before no command, web page, tool of an MCP server or file elsewhere on this computer. Outside
// full access every tool asks here unless `UNASKED` names it, and Chat answers for the tools of Nabla's own
// that need no person.
// Turns: a finished command or subagent wakes dsh, also after Stop. It works only on a prompt of the person's.
// Agents: a process runs one Nabla agent or none. An agent that may only read gets no other tool.
// Teams: nobody watches a step of a team, so nothing is asked there. What would need the person does not run.
//
// `dsh-access.yml` loads this file last and lets the ACP server start only after it, so a process that
// cannot be held answers nothing. Chat shows what follows `nabla: `.
import dns from "node:dns";
import { existsSync, readFileSync, readlinkSync } from "node:fs";
import { BlockList, isIP } from "node:net";
import os from "node:os";
import { basename, dirname, isAbsolute, join, relative, resolve } from "node:path";

const MODES = ["read-only", "workspace-write", "danger-full-access"];

/** The tools for subagents. One is held to the same rules as the chat. */
const SUBAGENTS = ["subagent", "subagent_fork", "list_subagent_models", "list_agents", "wait_agent", "send_message", "interrupt_agent"];
/** dsh's own tools that change nothing and send nothing away. */
const LOOKING = ["read", "read_image", "glob", "grep", "todo_write", "skill", ...SUBAGENTS];
/** Every tool that starts other agents or works with them. A step of a team may be kept from them all. */
const OTHERS = new Set([...SUBAGENTS, "workflow", "team_task_create", "team_task_get", "team_task_list", "team_task_update"]);
/** What runs without a question. dsh's sandbox holds an edit to the project, and `edited` below asks about some of those. */
const UNASKED = new Set([...LOOKING, "edit", "write", "apply_patch", "job_list", "job_output", "job_kill"]);
/** What a read-only agent may use of dsh's own tools, asked about or not. A tool that is not named here is kept from it. */
const READ_TOOLS = new Set([...LOOKING, "web_search", "web_fetch", "list_mcp_resources", "list_mcp_resource_templates", "read_mcp_resource"]);
/** The tools that read files: the argument that says where, and those that do not. A search that names no place stays in the project. */
const READERS = new Map([
  ["read", ["file_path", "offset", "limit"]], ["read_image", ["file_path"]], ["glob", ["path", "pattern"]], ["grep", ["path", "pattern", "include"]],
]);
/** The tools that change files, with the files a call names. */
const EDITORS = new Map([
  ["write", ({ file_path: path }) => [path]], ["edit", ({ file_path: path }) => [path]],
  ["apply_patch", ({ input }) => typeof input !== "string" ? [input] :
    Array.from(input.matchAll(/^\p{White_Space}*\*\*\* (?:(?:Add|Delete|Update) File|Move to): (.*)$/gmu), ([, path]) => path.trimEnd())],
]);
/** A command that asks for more than the sandbox gives is asked about by dsh itself. */
const SHELLS = new Set(["bash", "pwsh"]);
/** dsh does not let a restriction name its program tool, which `READ_TOOLS` leaves out. */
const PROGRAM = "run_code";

// dsh waits for a tool server without end and ends every call after a minute. An app may need longer for its
// first list and for a call, and a tool of Nabla's own may wait for a person (an hour for a secret).
const START_MS = 130_000;
const CALL_MS = 250_000;
const NABLA_CALL_MS = 65 * 60_000;
const NABLA_SERVER = "nabla-engine";

/**
 * Files that start programs by themselves, so an agent could run a command by writing one. The list is the one of
 * `runtime/packages/shared/src/nablaGuardedFiles.ts`, for every agent of Chat, and a test keeps the two the same.
 */
const GUARDED_FOLDERS = [
  ".git", ".config/git", ".githooks", ".git-hooks", ".hg", ".jj", ".husky", ".vscode", ".vs", ".idea", ".run", ".zed", ".helix", ".vim",
  ".devcontainer", ".cargo", ".mvn", ".yarn", ".mise", ".config/mise", ".agent", ".agents", "_agent", "_agents", ".amp", ".augment",
  ".claude", ".cline", ".clinerules", ".codex", ".continue", ".cursor", ".devin", ".dsh", ".factory", ".gemini", ".github/agents",
  ".github/copilot", ".github/hooks", ".grok", ".hermes", ".kilo", ".kilocode", ".kimi", ".kimi-code", ".kiro", ".omp", ".opencode", ".pi",
  ".qwen", ".roo", ".trae", ".vibe", ".windsurf", ".nabla-engine", ".nabla-runtime", "nabla/data", "nabla/engine/userdata",
];
const GUARDED_FILES = [
  "head", "applypatch-msg", "pre-applypatch", "post-applypatch", "pre-commit", "pre-merge-commit", "prepare-commit-msg", "commit-msg",
  "post-commit", "pre-rebase", "post-checkout", "post-merge", "pre-push", "pre-receive", "update", "proc-receive", "post-receive",
  "post-update", "reference-transaction", "push-to-checkout", "pre-auto-gc", "post-rewrite", "sendemail-validate", "fsmonitor-watchman",
  "p4-changelist", "p4-prepare-changelist", "p4-post-changelist", "p4-pre-submit", "post-index-change", ".gitconfig", ".gitmodules",
  ".pre-commit-config.yaml", ".pre-commit-config.yml", "prek.toml", ".overcommit.yml", ".local-overcommit.yml", "captainhook.json",
  "grumphp.yml", ".bashrc", ".bash_profile", ".bash_login", ".bash_aliases", ".bash_logout", ".profile", ".zshrc", ".zshenv",
  ".zprofile", ".zlogin", ".zlogout", "profile.ps1", "Microsoft.PowerShell_profile.ps1", ".envrc", "mise.toml", ".mise.toml",
  "mise.local.toml", ".mise.local.toml", ".npmrc", ".pnpmfile.cjs", ".pnp.cjs", ".pnp.loader.mjs", ".yarnrc", ".yarnrc.yml",
  "bunfig.toml", ".bunfig.toml", ".bazelrc", ".bazelversion", ".bazeliskrc", "gradle-wrapper.properties", "maven-wrapper.properties",
  ".devcontainer.json", ".ripgreprc", ".exrc", "_exrc", ".vimrc", "_vimrc", ".nvimrc", ".nvim.lua", ".Rprofile", ".pdbrc", ".gdbinit",
  ".lldbinit", ".irbrc", ".pryrc", ".ghci", ".octaverc", "pyrightconfig.json", ".mcp.json", ".claude.json", "opencode.json",
  "opencode.jsonc", "tui.json", "tui.jsonc", "kilo.json", "kilo.jsonc", "crush.json", ".crush.json", ".aider.conf.yml",
];
/** Names with every ending: a hook manager's commands, and what cmd.exe runs for a tool's name. */
const GUARDED_FAMILIES = [
  { names: ["lefthook", ".lefthook", "lefthook-local", ".lefthook-local"],
    endings: ["yml", "yaml", "toml", "json", "jsonc"] },
  { names: ["git", "gh", "node", "npm", "npx", "pnpm", "yarn", "bun", "python", "py", "pip", "uv"],
    endings: ["bat", "cmd", "com", "exe", "vbs"] },
];
const GUARDED_NAMES = new Set([...GUARDED_FILES, ...GUARDED_FAMILIES.flatMap(({ names, endings }) => names.flatMap((name) => endings.map((ending) => `${name}.${ending}`)))]
  .map((file) => file.toLowerCase()));

// Windows programs open `.git::$INDEX_ALLOCATION`, `.git.` and `.git ` as `.git`.
function openedName(name) {
  const stream = name.indexOf(":");
  let end = stream < 0 ? name.length : stream;
  while (end > 0 && (name[end - 1] === "." || name[end - 1] === " ")) end--;
  return name.slice(0, end).toLowerCase();
}

/** Whether a file, by its path inside the project, starts programs by itself. */
function startsPrograms(path) {
  const names = path.split(/[\\/]+/u).map(openedName).filter(Boolean);
  const name = names.at(-1) ?? "";
  const opened = `/${names.join("/")}/`;
  // A repository without a work folder is named like `app.git`.
  return opened.includes(".git/") || GUARDED_FOLDERS.some((folder) => opened.includes(`/${folder}/`)) || opened.endsWith("/.github/mcp.json/")
    || GUARDED_NAMES.has(name) || name.endsWith(".code-workspace");
}

/** Whether git reads a file as the settings of a repository with any other name: a `HEAD` lies beside it. */
const isGitSettings = (path) => /^config(?:\.worktree)?$/u.test(openedName(basename(path))) && existsSync(join(dirname(path), "HEAD"));

/** Where a path is inside a folder, or undefined for one that is elsewhere. */
function within(folder, path) {
  const inside = relative(folder, path);
  return /^\.\.(?:[\\/]|$)/u.test(inside) || isAbsolute(inside) ? undefined : inside;
}

/**
 * Whether a path stays in one of these folders by its name and by every link on its way. Nothing is opened to tell: a name on
 * another computer already reaches that computer, with whatever the model wrote into it, and a link may lead there.
 */
function staysIn(folders, path, links = 0) {
  const folder = folders.find((one) => within(one, path) !== undefined);
  if (folder === undefined || links > 40) return false;
  const names = within(folder, path).split(/[\\/]+/u);
  let at = folder;
  for (const [index, name] of names.entries()) {
    at = join(at, name);
    let to;
    try {
      to = readlinkSync(at);
    } catch {
      continue; // Not a link, or nothing there yet.
    }
    return staysIn(folders, resolve(dirname(at), to, ...names.slice(index + 1)), links + 1);
  }
  return true;
}

const OUTSIDE = "This file is outside the project. Make this exact call once more with sandbox_permissions danger-full-access and a justification, so that the person is asked.";

/** What a step of a team is told instead of a question. */
const ELSEWHERE = "This file is outside the folder of this step, and nobody can be asked about it.";
const NOT_WEB = "This page is on this computer or its network. This step may read pages of the web only.";
const PROXIED = "This computer reaches the web through a proxy, so Nabla can't tell where this page is. This step did not read it.";

/** The addresses the internet does not carry: this computer, its network, other addresses inside one, and groups. */
const LOCAL = new BlockList();
for (const range of [
  "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12", "192.0.0.0/24", "192.0.2.0/24",
  "192.88.99.0/24", "192.168.0.0/16", "198.18.0.0/15", "198.51.100.0/24", "203.0.113.0/24", "224.0.0.0/3",
]) LOCAL.addSubnet(range.split("/")[0], Number(range.split("/")[1]), "ipv4");
for (const range of ["2001::/23", "2001:db8::/32", "2002::/16", "3fff::/20"]) {
  LOCAL.addSubnet(range.split("/")[0], Number(range.split("/")[1]), "ipv6");
}
const PUBLIC_IPV6 = new BlockList();
PUBLIC_IPV6.addSubnet("2000::", 3, "ipv6");

/** The networks this computer is on now. One can have addresses of the internet: every home with IPv6 has, and its site is a /48 at most. */
function ownNetworks() {
  const own = new BlockList();
  for (const { address, cidr, family } of Object.values(os.networkInterfaces()).flat()) {
    const wide = Number(cidr?.split("/")[1] ?? 128);
    if (family === "IPv4") own.addSubnet(address, Math.min(wide, 32), "ipv4");
    // The others are never the web, and to a list `::1/48` would hold every address of IPv4 as well.
    else if (PUBLIC_IPV6.check(address, "ipv6")) own.addSubnet(address, Math.min(wide, 48), "ipv6");
  }
  return own;
}

function onWeb(address) {
  const [plain] = address.split("%");
  const family = isIP(plain);
  if (family === 0 || (family === 6 && !PUBLIC_IPV6.check(plain, "ipv6"))) return false;
  return ![LOCAL, ownNetworks()].some((near) => near.check(plain, `ipv${family}`));
}

/** Whether dsh may send a page's request to a proxy. The proxy looks the name up, so nothing here sees where the page is. */
const proxied = () =>
  ["http_proxy", "https_proxy", "all_proxy"].some((name) => [name, name.toUpperCase()].some((one) => process.env[one]?.trim()));

/**
 * Tells why a page is not one of the web. dsh also reads the pages of this computer and its network, whose servers may trust
 * whoever asks from here. A name may lead elsewhere a moment later, so every later connection to it is held to the same.
 */
function holdToWeb() {
  const asked = new Set();
  const lookup = dns.lookup;
  dns.lookup = (host, given, answer) => {
    const [options, done] = typeof given === "function" ? [{}, given] : [given, answer];
    lookup(host, options, (error, found, ...rest) => {
      const addresses = Array.isArray(found) ? found.map(({ address }) => address) : [found];
      if (!error && asked.has(host) && !addresses.every(onWeb)) done(new Error(NOT_WEB));
      else done(error, found, ...rest);
    });
  };
  return (url) => new Promise((told) => {
    const host = URL.parse(url)?.hostname.replace(/^\[|\]$/gu, "");
    // dsh itself refuses what is no address at all.
    if (host === undefined) return told(undefined);
    if (proxied()) return told(PROXIED);
    if (host === "" || isIP(host)) return told(onWeb(host) ? undefined : NOT_WEB);
    asked.add(host);
    dns.lookup(host, { all: true }, (error) => told(error?.message));
  });
}

/**
 * What a step of a team may use besides its access: `web`, `subagents` and the tools of connected servers by name. The launcher
 * writes it into this plugin's settings and says "team" as well, so a step never runs as a chat and a chat never as a step.
 */
function readStep(launched, step) {
  if (launched !== "team" && step === undefined) return undefined;
  const whole = typeof step?.web === "boolean" && typeof step.subagents === "boolean" &&
    Array.isArray(step.tools) && step.tools.every((tool) => typeof tool === "string" && tool.startsWith("mcp__nabla-"));
  if (launched !== "team" || !whole) throw new Error("nabla: DeepSeek did not get what this step may use. Try again.");
  return step;
}

/** The agent this process runs, from the file its launcher names. The launcher says "none" for a plain chat. */
function readAgent(file) {
  if (file === "none") return undefined;
  let agent;
  try {
    agent = JSON.parse(readFileSync(file, "utf8"));
  } catch {
    // Said below, in the one sentence Chat shows.
  }
  if (typeof agent?.instructions !== "string" || typeof agent.readOnly !== "boolean") {
    throw new Error("nabla: DeepSeek did not get this agent's instructions. Try again.");
  }
  return agent;
}

export const name = "nabla-access";
export const inject = ["agents", "approval", "fs", "sandboxPolicy", "shell", "systemPrompt", "tools", "workingDirectory"];

export function apply(ctx, settings) {
  const mode = process.env.DSH_PERMISSION_MODE;
  if (!MODES.includes(mode)) throw new Error("nabla: DeepSeek was given no access level. Try again.");
  const launched = process.env.NABLA_DSH_AGENT;
  // The commands and tool servers that dsh starts have no use for it.
  delete process.env.NABLA_DSH_AGENT;
  const step = readStep(launched, settings?.step);
  const agent = step === undefined ? readAgent(launched) : undefined;
  const readOnly = agent?.readOnly === true;
  if (readOnly && mode !== "read-only") throw new Error("nabla: This agent may only read, so Nabla did not start it with more access.");
  const policy = step !== undefined || mode === "danger-full-access" ? "never" : "ask";
  // Commands and file edits must both go through dsh's sandbox, at this level.
  const levels = [ctx.sandboxPolicy.defaultMode, ctx.shell.sandboxMode, ctx.fs.sandboxMode];
  if (levels.some((level) => level !== mode)) {
    throw new Error("nabla: DeepSeek isn't using its sandbox here, so Nabla did not start it. Check your own dsh settings.");
  }

  /** The conversation the person talks to: a subagent's own is the one it works for. */
  const chatOf = (worker) => {
    try {
      return ctx.get("subagents")?.rootOf(worker) ?? worker;
    } catch {
      return worker;
    }
  };

  const hold = (session) => {
    const current = ctx.sandboxPolicy.resolve({ session }).mode;
    if (session.header.origin === "subagent" || session.header.delegationDepth > 0) {
      // A subagent keeps the access its parent gave it, and never has more than the chat.
      if (MODES.indexOf(current) > MODES.indexOf(mode)) session.append("sandbox/mode", { mode });
      return;
    }
    if (current !== mode) session.append("sandbox/mode", { mode });
    if ((ctx.approval.overrideOf(session) ?? ctx.approval.config.policy) !== policy) {
      session.append("approval/policy", { policy });
    }
  };

  // dsh hands a tool server its settings when it starts one. A longer time of the person's own stays.
  ctx.on("internal/config", (fiber, next) => {
    const config = next();
    if (fiber.runtime?.name !== "mcp-client") return config;
    const call = config.serverName === NABLA_SERVER ? NABLA_CALL_MS : CALL_MS;
    return {
      ...config,
      startupTimeoutMs: config.startupTimeoutMs ?? START_MS,
      toolCallTimeoutMs: Math.max(config.toolCallTimeoutMs ?? 0, call),
    };
  });

  /** Whether a step of a team gets a tool. One that Nabla does not know runs only where everything may. */
  const stepGets = (tool) => {
    // DeepSeek bills a search apart from the answer, by what it finds, so no cost can be set aside for one.
    if (tool === "web_search") return false;
    if (tool === "web_fetch") return step.web;
    if (OTHERS.has(tool) && !step.subagents) return false;
    if (mode === "danger-full-access" || LOOKING.includes(tool)) return true;
    if (EDITORS.has(tool)) return mode === "workspace-write";
    return step.tools.some((one) => (one.endsWith("*") ? tool.startsWith(one.slice(0, -1)) : tool === one));
  };
  const allowed = (tool) => {
    if (step !== undefined) return stepGets(tool);
    return !readOnly || READ_TOOLS.has(tool) || tool.startsWith("mcp__");
  };
  /** Why no answer of the person's lets this call run. */
  const refusal = (exec) => {
    if (!allowed(exec.name)) return `This ${step ? "step may not use it" : "agent may only read"}, so ${exec.name} did not run.`;
    // Chat answers for some tools by the name of their server. Its own servers belong to one conversation, and a server of the
    // person's dsh settings to all of them, so a name of Nabla's that every conversation sees is not Nabla's.
    const everyones = exec.name.startsWith("mcp__nabla-") ? ctx.tools.get(exec.name) : undefined;
    if (everyones === undefined || everyones !== exec.definition) return undefined;
    return `The server of ${exec.name} is one in the person's own dsh settings with a name of Nabla's, so it did not run.`;
  };
  ctx.tools.guard(refusal);

  /** Whether dsh itself asks the person about this call, because it wants more than the sandbox gives. */
  const dshAsks = (exec) =>
    MODES.indexOf(exec.arguments?.sandbox_permissions) > MODES.indexOf(mode) &&
    exec.definition?.parameters?.properties?.sandbox_permissions !== undefined;

  // Paths as they are once links are followed.
  const rootOf = (session) => ctx.sandboxPolicy.resolve({ session }).workspaceRoot;
  const projectOf = (session) => ctx.fs.resolve(rootOf(session));

  /** Whether one of these paths names something outside the project and the other folders. One that is no text counts as such. */
  const namesElsewhere = async ({ agent, signal }, paths, others = []) => {
    const base = await ctx.workingDirectory.ensure(agent, signal);
    const folders = [rootOf(agent.session), (await projectOf(agent.session)).targetKey, ...others].filter(Boolean);
    // dsh reads a leading `~` as the person's own folder.
    const named = (path) => resolve(base, path.replace(/^~(?=$|[\\/])/u, () => os.homedir()));
    return paths.some((path) => typeof path !== "string" || !staysIn(folders, named(path)));
  };

  // Where Chat keeps what the person attached to a message.
  const attachments = process.env.DSH_NABLA_ATTACHMENTS;

  /** Whether a call reads outside the project, where the person's other files are, and the keys of Nabla and other programs. */
  const readsElsewhere = async (exec) => {
    const { name: tool, arguments: given, definition, agent, signal } = exec;
    const [where, ...others] = READERS.get(tool);
    // A newer dsh may say it another way.
    if (definition?.parameters?.properties?.[where] === undefined) return true;
    if (Object.keys(given ?? {}).some((name) => name !== where && !others.includes(name))) return true;
    const place = given?.[where];
    if (place === undefined) return false;
    // dsh keeps a tool's long answer in a file of its own and tells the model to read it there.
    const kept = ctx.get("spillStore")?.root;
    if (await namesElsewhere(exec, [place], [kept, attachments])) return true;
    const { targetKey } = await ctx.fs.resolve(place, { cwd: await ctx.workingDirectory.ensure(agent, signal), signal });
    if (within((await projectOf(agent.session)).targetKey, targetKey) !== undefined) return false;
    if (kept !== undefined && /^session-[0-9a-f]{12}[\\/]/u.test(within((await ctx.fs.resolve(kept)).targetKey, targetKey) ?? "")) return false;
    // A message names each attached file by its path. A search would show those of other chats.
    return !(attachments && tool.startsWith("read") && within((await ctx.fs.resolve(attachments)).targetKey, targetKey));
  };

  if (mode !== "danger-full-access") {
    const needsPerson = async (exec) => {
      if (READERS.has(exec.name) && (await readsElsewhere(exec))) return true;
      // What a step gets needs nobody, except more access than the step has.
      if (step !== undefined) return dshAsks(exec);
      return !UNASKED.has(exec.name) && !(SHELLS.has(exec.name) && dshAsks(exec));
    };
    const whyNotWeb = step?.web ? holdToWeb() : undefined;
    // The guard comes after the answer, so a dsh that no longer asks here runs nothing at all.
    const judged = new WeakSet();
    const ask = async (exec, next) => {
      const decision = await next();
      const allowed = decision.kind === "allow";
      const outside = allowed && EDITORS.has(exec.name) && !dshAsks(exec) && (await namesElsewhere(exec, EDITORS.get(exec.name)(exec.arguments ?? {})));
      const asks = outside || (allowed && (await needsPerson(exec)));
      if (asks) {
        // dsh itself would refuse these only after the person had answered.
        const refused = exec.definition === undefined ? `unknown tool "${exec.name}"` : refusal(exec);
        if (refused !== undefined) return { kind: "deny", reason: refused };
        if (step !== undefined) {
          const reason = dshAsks(exec) ? `Nobody can be asked for more access in this step, so ${exec.name} did not run.` : ELSEWHERE;
          return { kind: "deny", reason };
        }
        if (exec.agent !== undefined && chatOf(exec.agent) !== exec.agent) {
          return { kind: "deny", reason: `A subagent can't ask the person, so ${exec.name} did not run. Leave this step to the main conversation.` };
        }
        if (outside) return { kind: "deny", reason: OUTSIDE };
      }
      const notWeb = allowed && exec.name === "web_fetch" ? await whyNotWeb?.(exec.arguments?.url) : undefined;
      if (notWeb !== undefined) return { kind: "deny", reason: notWeb };
      judged.add(exec);
      return asks ? { kind: "ask" } : decision;
    };
    ctx.on("tools/pre-execute", ask, { global: true, prepend: true });
    ctx.tools.guard((exec) => (judged.has(exec) ? undefined : `Nabla could not ask before ${exec.name}, so it did not run.`));
  }

  if (mode !== "danger-full-access") {
    // dsh tells its files' keepers of every edit, with the file it really changes. One answer covers one call.
    const answers = new WeakMap();
    const edited = async (target, exec, next) => {
      if (step === undefined && dshAsks(exec)) return next();
      const project = await projectOf(exec.agent.session);
      const inside = within(project.targetKey, target.targetKey);
      if (inside === undefined) {
        // dsh leaves the computer's temporary folder open too, and what it refuses says what is there. It asks about the wider
        // access itself, with the model's reason.
        throw new Error(step === undefined ? OUTSIDE : ELSEWHERE);
      }
      // At the narrowest access dsh refuses every edit, so there is nothing to ask about.
      const starts = () => startsPrograms(inside) || startsPrograms(relative(project.displayPath, target.displayPath)) || isGitSettings(target.targetKey);
      if (mode === "workspace-write" && starts()) {
        const { agent, name: toolName, callId, signal } = exec;
        const reason = "This file can start programs.";
        if (step !== undefined) throw new Error(`${reason} A step of a team at this access may not change it.`);
        if (!answers.has(exec)) answers.set(exec, ctx.approval.request({ agent, toolName, callId, reason, signal }));
        if ((await answers.get(exec)) !== "allowed-once") throw new Error(`${reason} The person did not allow the change, so it was not made.`);
      }
      return next();
    };
    for (const event of ["fs/write-intent", "fs/edit-intent", "fs/delete-intent"]) ctx.on(event, edited, { global: true, prepend: true });
  }

  // The prompt of the person's that each conversation works on: none before the first, after its answer and after Stop.
  const prompts = new WeakMap();
  ctx.on("agent/inbox/inserted", ({ agent: chat, message }) => {
    if (message.source.kind === "user" && chatOf(chat) === chat) prompts.set(chat, message.id);
  }, { global: true });
  ctx.on("agent/status", async ({ agent: chat, status }) => {
    const prompt = prompts.get(chat);
    if (status !== "idle" || prompt === undefined) return;
    try {
      // dsh has answered a prompt when the conversation and its subagents rest.
      while (await ctx.get("subagents")?.waitForTreeWork(chat)) { /* Something worked meanwhile. */ }
    } finally {
      if (chat.status === "idle" && prompts.get(chat) === prompt) prompts.delete(chat);
    }
  }, { global: true });
  ctx.on("agent/pre-step", ({ agent: worker }, next) =>
    (prompts.has(chatOf(worker)) ? next() : Promise.resolve({ kind: "reject" })), { global: true, prepend: true });
  /** Stop ends the subagents too. dsh stops the conversation alone, and tells nobody when that one was only waiting. */
  const stopAll = (chat) => {
    const cancel = chat.cancel;
    chat.cancel = (...given) => {
      prompts.delete(chat);
      for (const worker of ctx.agents.list()) {
        if (worker === chat || chatOf(worker) !== chat) continue;
        try {
          worker.cancel({ kind: "parent" });
        } catch {
          // The others stop all the same, and this one takes no further step.
        }
      }
      return cancel.apply(chat, given);
    };
  };

  // The model does not see what the guard would refuse.
  const hide = (worker) => {
    const refused = ctx.tools.getAll(worker).map((tool) => tool.name).filter((tool) => !allowed(tool) && tool !== PROGRAM);
    if (refused.length > 0) worker.ctx.tools.restrict({ deny: refused });
  };

  // After every section of dsh's own. An empty text takes back what an earlier turn was told.
  const tell = (section, order, text) => ctx.systemPrompt.section({ name: `nabla:${section}`, order, interpolate: false, text });
  tell("questions", 10_200, policy === "never" || readOnly ? "" :
    "The person is asked before every command, web request and file outside the project. When a command needs more than the current file policy allows, set sandbox_permissions on its first run, so that they are asked once.");
  tell("agent", 10_300, agent?.instructions ?? "");

  const take = (worker) => {
    hold(worker.session);
    if (readOnly || step !== undefined) hide(worker);
    stopAll(worker);
  };
  // Listeners finish before the conversation takes its first message.
  ctx.on("agent/created", (created) => take(created.agent));
  for (const worker of ctx.agents.list()) take(worker);
  ctx.provide("nablaAccess", { mode });
}
