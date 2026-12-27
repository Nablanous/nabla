// Nabla: holds every conversation of a DeepSeek Harness process at the access its chat has now (D880).
//
// dsh writes the access a conversation began with into that conversation's log, and puts the log before
// DSH_PERMISSION_MODE. A chat that went from full access to Ask, or a conversation begun in a terminal,
// would keep the old one. `dsh-access.yml` loads this file last and lets the ACP server start only after
// it, so a process that cannot be held at its access answers nothing.

const MODES = ["read-only", "workspace-write", "danger-full-access"];

export const name = "nabla-access";
export const inject = ["agents", "approval", "fs", "sandboxPolicy", "shell"];

export function apply(ctx) {
  const mode = process.env.DSH_PERMISSION_MODE;
  if (!MODES.includes(mode)) throw new Error("nabla: this process was given no access level");
  const policy = mode === "danger-full-access" ? "never" : "ask";
  // Commands and file edits must both go through dsh's sandbox, at this level.
  const levels = [ctx.sandboxPolicy.defaultMode, ctx.shell.sandboxMode, ctx.fs.sandboxMode];
  if (levels.some((level) => level !== mode)) {
    throw new Error("nabla: this dsh does not run commands and file edits in its sandbox");
  }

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

  // Listeners finish before the conversation takes its first message.
  ctx.on("agent/created", ({ agent }) => hold(agent.session));
  for (const agent of ctx.agents.list()) hold(agent.session);
  ctx.provide("nablaAccess", { mode });
}
