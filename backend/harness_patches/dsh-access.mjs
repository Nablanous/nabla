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
//
// `dsh-access.yml` loads this file last and lets the ACP server start only after it, so a process that
// cannot be held answers nothing. Chat shows what follows `nabla: `.
import { readlinkSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, isAbsolute, join, relative, resolve } from "node:path";

const MODES = ["read-only", "workspace-write", "danger-full-access"];

/** What runs without a question. dsh's sandbox holds an edit to the project, and `edited` below asks about some of those. */
const UNASKED = new Set([
  "read", "read_image", "glob", "grep", "todo_write", "skill",
  "subagent", "subagent_fork", "list_subagent_models", "list_agents", "wait_agent", "send_message", "interrupt_agent",
  "edit", "write", "apply_patch", "job_list", "job_output", "job_kill",
]);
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

/**
 * Files that start programs by themselves, so an agent could run a command by writing one. The list is the one of
 * `runtime/packages/shared/src/nablaGuardedFiles.ts`, for every agent of Chat, and a test keeps the two the same.
 */
const GUARDED_FOLDERS = [
  ".git", ".config/git", ".husky", ".vscode", ".idea", ".devcontainer", ".cargo", ".mvn", ".yarn", ".agent", ".agents",
  ".claude", ".codex", ".cursor", ".dsh", ".factory", ".gemini", ".grok", ".hermes", ".kimi", ".kimi-code", ".opencode",
];
const GUARDED_FILES = [
  ".gitconfig", ".gitmodules", ".pre-commit-config.yaml", "lefthook.yml", "lefthook.yaml", ".lefthook.yml", ".lefthook.yaml",
  ".bashrc", ".bash_profile", ".bash_login", ".bash_aliases", ".bash_logout", ".profile", ".zshrc", ".zshenv", ".zprofile",
  ".zlogin", ".zlogout", ".envrc", ".npmrc", ".pnpmfile.cjs", ".pnp.cjs", ".pnp.loader.mjs", ".yarnrc", ".yarnrc.yml",
  "bunfig.toml", ".bunfig.toml", ".bazelrc", ".bazelversion", ".bazeliskrc", "gradle-wrapper.properties",
  "maven-wrapper.properties", ".devcontainer.json", ".ripgreprc", "pyrightconfig.json", ".mcp.json", ".claude.json",
  "opencode.json", "opencode.jsonc",
];

// Windows programs open `.git::$INDEX_ALLOCATION`, `.git.` and `.git ` as `.git`.
const openedName = (part) => part.replace(/:.*$/su, "").replace(/[. ]+$/u, "").toLowerCase();

/** Whether a file, by its path inside the project, starts programs by itself. */
function startsPrograms(path) {
  const names = path.split(/[\\/]+/u).map(openedName).filter(Boolean);
  const opened = `/${names.join("/")}/`;
  return GUARDED_FOLDERS.some((folder) => opened.includes(`/${folder}/`)) || GUARDED_FILES.includes(names.at(-1));
}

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

export const name = "nabla-access";
export const inject = ["agents", "approval", "fs", "sandboxPolicy", "shell", "systemPrompt", "tools", "workingDirectory"];

export function apply(ctx) {
  const mode = process.env.DSH_PERMISSION_MODE;
  if (!MODES.includes(mode)) throw new Error("nabla: DeepSeek was given no access level. Try again.");
  const policy = mode === "danger-full-access" ? "never" : "ask";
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

  /** Why no answer of the person's lets this call run. */
  const refusal = (exec) => {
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
    const named = (path) => resolve(base, path.replace(/^~(?=$|[\\/])/u, () => homedir()));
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
    const needsPerson = async (exec) =>
      UNASKED.has(exec.name) ? READERS.has(exec.name) && (await readsElsewhere(exec)) : !(SHELLS.has(exec.name) && dshAsks(exec));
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
        if (exec.agent !== undefined && chatOf(exec.agent) !== exec.agent) {
          return { kind: "deny", reason: `A subagent can't ask the person, so ${exec.name} did not run. Leave this step to the main conversation.` };
        }
        if (outside) return { kind: "deny", reason: OUTSIDE };
      }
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
      if (dshAsks(exec)) return next();
      const project = await projectOf(exec.agent.session);
      const inside = within(project.targetKey, target.targetKey);
      if (inside === undefined) {
        // dsh leaves the computer's temporary folder open too, and what it refuses says what is there. It asks about the wider
        // access itself, with the model's reason.
        throw new Error(OUTSIDE);
      }
      // At the narrowest access dsh refuses every edit, so there is nothing to ask about.
      if (mode === "workspace-write" && (startsPrograms(inside) || startsPrograms(relative(project.displayPath, target.displayPath)))) {
        const { agent, name: toolName, callId, signal } = exec;
        const reason = "This file can start programs.";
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

  // After every section of dsh's own. An empty text takes back what an earlier turn was told.
  ctx.systemPrompt.section({
    name: "nabla:questions",
    order: 10_200,
    interpolate: false,
    text: mode === "danger-full-access" ? "" :
      "The person is asked before every command, web request and file outside the project. When a command needs more than the current file policy allows, set sandbox_permissions on its first run, so that they are asked once.",
  });

  const take = (worker) => {
    hold(worker.session);
    stopAll(worker);
  };
  // Listeners finish before the conversation takes its first message.
  ctx.on("agent/created", (created) => take(created.agent));
  for (const worker of ctx.agents.list()) take(worker);
  ctx.provide("nablaAccess", { mode });
}
