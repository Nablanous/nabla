import {
  LEGACY_NABLA_TEAM_TOOLS,
  NABLA_LAST_CHAT_ROW,
  NABLA_ORG_NOTICES_ROW,
  NABLA_STUDIO_SAVE_TOOLS,
} from "@nabla-engine/contracts";

import { parseUrl } from "./url.ts";
export type EngineMcpToolLogo = "nabla-engine";

export interface EngineMcpToolPresentation {
  readonly displayName: string;
  readonly logo: EngineMcpToolLogo;
}

export type EngineMcpToolSummaryAction =
  | "tool-search"
  | "capabilities"
  | "delegate"
  | "task-status"
  | "task-cancel"
  | "schedule-run"
  | "schedule-create"
  | "schedule-list"
  | "schedule-update"
  | "schedule-delete"
  | "thread-create"
  | "thread-list"
  | "thread-read"
  | "thread-send"
  | "thread-wait"
  | "thread-interrupt"
  | "workflow-stop"
  | "background-wait"
  | "thread-configuration"
  | "thread-configure"
  | "thread-fork"
  | "thread-merge"
  | "thread-search"
  | "thread-transfers"
  | "thread-organize"
  | "thread-update"
  | "queue-list"
  | "queue-read"
  | "queue-edit"
  | "queue-cancel"
  | "queue-reorder"
  | "queue-steer"
  | "question-list"
  | "question-read"
  | "question-respond"
  | "secret-request"
  | "worktree-handoff"
  | "worktree-list"
  | "worktree-status"
  | "project-list"
  | "project-read"
  | "project-create"
  | "project-update"
  | "project-delete"
  | "project-clone"
  | "environment-read"
  | "environment-links"
  | "environment-link"
  | "environment-unlink"
  | "environment-update"
  | "theme-read"
  | "theme-set"
  | "attachment-prepare"
  | "attachment-discard"
  | "attachment-send"
  | "ci-logs"
  | "ci-rerun"
  | "comment-on-issue"
  | "create-issue"
  | "link-issue"
  | "list-issues"
  | "list-thread-issues"
  | "pull-request-create"
  | "pull-request-list"
  | "pull-request-merge"
  | "pull-request-read"
  | "pull-request-respond"
  | "pull-request-review"
  | "pull-request-update"
  | "read-issue"
  | "set-issue-state"
  | "engine-mcp-server-update"
  | "engine-mcp-servers-read"
  | "unlink-issue"
  | "engine-workflow"
  | "link-pr"
  | "unlink-pr"
  | "list-prs"
  | "watch-pr"
  | "unwatch-pr"
  | "write-pr-guides"
  | "read-pr-guide"
  | "browser"
  | "device"
  | "computer"
  | "html-preview"
  | "html-render"
  | "send-to-user"
  | "nabla-agents"
  | "nabla-memory-core"
  | "nabla-memory-search"
  | "nabla-memory-read"
  | "nabla-memory-write"
  | "nabla-memory-forget"
  | "nabla-last-chat"
  | "nabla-skills"
  | "nabla-skills-save"
  | "nabla-tools"
  | "nabla-tools-save"
  | "nabla-tools-call"
  | "nabla-evals"
  | "nabla-routines"
  | "nabla-routine-read"
  | "nabla-routine-create"
  | "nabla-routine-update"
  | "nabla-routine-proposals"
  | "nabla-tasks"
  | "nabla-spend"
  | "nabla-inbox"
  | "nabla-report-problem"
  | "nabla-reports-list"
  | "nabla-report-read"
  | "nabla-report-update"
  | "nabla-teams"
  | "nabla-team-run"
  | "nabla-runs"
  | "nabla-run-status"
  | "nabla-run-cancel"
  | "nabla-apps"
  | "nabla-agent-kit"
  | "nabla-build"
  | "nabla-network-team"
  | "nabla-network-send"
  | "nabla-network-inbox"
  | "nabla-network-status"
  | "nabla-org-sessions"
  | "nabla-org-message-send"
  | "nabla-org-notices"
  | "nabla-org-claims"
  | "nabla-org-claim"
  | "nabla-org-projects"
  | "nabla-org-project-save"
  | "nabla-org-project-delete"
  | "nabla-org-project-move"
  | "nabla-org-todos"
  | "nabla-org-todo-add"
  | "nabla-org-todo-update"
  | "nabla-org-claim-release";

/** Nabla: the app a `computer_use` call names. A program named by its path goes by its file name. */
export const computerUseAppName = (app: unknown): string => {
  const name = typeof app === "string" ? app.trim() : "";
  return /^[a-z]:[\\/]/iu.test(name) ? name.replace(/^.*[\\/]/u, "").replace(/\.exe$/iu, "") : name;
};

export interface EngineMcpToolDefinition {
  readonly displayName: string;
  readonly labels: readonly [action: string, running: string, completed: string, detail: string];
  readonly icon: "nabla-engine" | "browser" | "device" | "computer" | "pull-request";
  readonly summaryAction: EngineMcpToolSummaryAction;
}

function tool(
  labels: EngineMcpToolDefinition["labels"],
  summaryAction: EngineMcpToolSummaryAction,
  icon: EngineMcpToolDefinition["icon"] = "nabla-engine",
  displayName = `${labels[0]} ${labels[3]}`,
): EngineMcpToolDefinition {
  return { displayName, labels, icon, summaryAction };
}

// Codex registers "nabla-engine-direct" for Nabla tools kept out of Code Mode.
const NABLAENGINE_MCP_SERVER_ALIASES = new Set([
  "nabla-engine",
  "nabla_engine",
  "nabla-engine",
  "nabla-engine-direct",
  "nabla_engine_direct",
]);

// Nabla: pre-rename stored turn items carry the upstream MCP server names and `t3_` tool prefix (P19).
export const LEGACY_ENGINE_MCP_SERVER_ALIASES: ReadonlyArray<string> = [
  "t3-code",
  "t3_code",
  "t3code",
  "t3-code-direct",
  "t3_code_direct",
];
export const LEGACY_ENGINE_TOOL_PREFIX: string = "t3_";
const ENGINE_TOOL_PREFIX: string = "engine_";
const ALL_ENGINE_MCP_SERVER_ALIASES = new Set([
  ...NABLAENGINE_MCP_SERVER_ALIASES,
  ...LEGACY_ENGINE_MCP_SERVER_ALIASES,
]);
const escapeMcpAlias = (value: string) => value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const ALL_NAMESPACE_SERVERS = Array.from(ALL_ENGINE_MCP_SERVER_ALIASES)
  .sort((a, b) => b.length - a.length)
  .map(escapeMcpAlias)
  .join("|");
const MCP_NAMESPACE_MATCH_RE = new RegExp(
  `^(?:${ALL_NAMESPACE_SERVERS})(?:[.:/]|\\s*·\\s*)(?<tool>.+)$`,
  "i",
);

const NABLAENGINE_MCP_TOOLS: Readonly<Record<string, EngineMcpToolDefinition>> = {
  ci_logs: tool(["Read", "Reading", "Read", "CI logs"], "ci-logs", "pull-request"),
  ci_rerun: tool(
    ["Rerun", "Rerunning", "Requested a rerun of", "CI checks"],
    "ci-rerun",
    "pull-request",
  ),
  comment_on_issue: tool(["Comment", "Commenting", "Commented", "on an issue"], "comment-on-issue"),
  create_issue: tool(["Create", "Creating", "Created", "an issue"], "create-issue"),
  link_issue: tool(["Link", "Linking", "Linked", "an issue"], "link-issue"),
  list_issues: tool(["List", "Listing", "Listed", "issues"], "list-issues"),
  list_thread_issues: tool(["List", "Listing", "Listed", "linked issues"], "list-thread-issues"),
  pull_request_create: tool(
    ["Create", "Creating", "Opened", "a pull request"],
    "pull-request-create",
    "pull-request",
  ),
  pull_request_list: tool(
    ["List", "Listing", "Listed", "pull requests"],
    "pull-request-list",
    "pull-request",
  ),
  pull_request_merge: tool(
    ["Check", "Checking", "Checked", "merge eligibility"],
    "pull-request-merge",
    "pull-request",
  ),
  pull_request_read: tool(
    ["Read", "Reading", "Read", "a pull request"],
    "pull-request-read",
    "pull-request",
  ),
  pull_request_respond: tool(
    ["Respond", "Responding", "Responded", "to a pull request"],
    "pull-request-respond",
    "pull-request",
  ),
  pull_request_review: tool(
    ["Review", "Reviewing", "Reviewed", "a pull request"],
    "pull-request-review",
    "pull-request",
  ),
  pull_request_update: tool(
    ["Update", "Updating", "Updated", "a pull request"],
    "pull-request-update",
    "pull-request",
  ),
  read_issue: tool(["Read", "Reading", "Read", "an issue"], "read-issue"),
  set_issue_state: tool(["Change", "Changing", "Changed", "issue state"], "set-issue-state"),
  engine_mcp_server_update: tool(
    ["Update", "Updating", "Updated", "MCP server access"],
    "engine-mcp-server-update",
  ),
  engine_mcp_servers_read: tool(
    ["List", "Listing", "Listed", "MCP servers"],
    "engine-mcp-servers-read",
  ),
  unlink_issue: tool(["Unlink", "Unlinking", "Unlinked", "an issue"], "unlink-issue"),
  engine_workflow: tool(
    ["Manage", "Managing", "Managed", "agent team workflows"],
    "engine-workflow",
  ),
  link_pull_request: tool(
    ["Link", "Linking", "Linked", "a pull request"],
    "link-pr",
    "pull-request",
  ),
  link_pull_requests: tool(
    ["Link", "Linking", "Linked", "pull requests"],
    "link-pr",
    "pull-request",
  ),
  unlink_pull_request: tool(
    ["Unlink", "Unlinking", "Unlinked", "a pull request"],
    "unlink-pr",
    "pull-request",
  ),
  unlink_pull_requests: tool(
    ["Unlink", "Unlinking", "Unlinked", "pull requests by state"],
    "unlink-pr",
    "pull-request",
  ),
  list_thread_pull_requests: tool(
    ["Check", "Checking", "Checked", "linked pull requests"],
    "list-prs",
    "pull-request",
  ),
  watch_pull_request: tool(
    ["Watch", "Watching", "Watching", "a pull request"],
    "watch-pr",
    "pull-request",
  ),
  unwatch_pull_request: tool(
    ["Stop watching", "Unwatching", "Stopped watching", "a pull request"],
    "unwatch-pr",
    "pull-request",
  ),
  write_pull_request_guides: tool(
    ["Write", "Writing", "Started writing", "review guides"],
    "write-pr-guides",
    "pull-request",
  ),
  read_pull_request_guide: tool(
    ["Read", "Reading", "Read", "a review guide"],
    "read-pr-guide",
    "pull-request",
  ),
  tool_search: tool(["Search", "Searching", "Searched", "for tools"], "tool-search"),
  orchestrator_capabilities: tool(
    ["Get", "Getting", "Got", "orchestration capabilities"],
    "capabilities",
  ),
  delegate_task: tool(["Delegate", "Delegating", "Delegated", "a child task"], "delegate"),
  task_status: tool(["Get", "Getting", "Got", "delegated task status"], "task-status"),
  task_cancel: tool(
    ["Cancel", "Canceling", "Requested cancellation of", "a delegated task"],
    "task-cancel",
  ),
  schedule_task: tool(["Schedule", "Scheduling", "Scheduled", "a task"], "schedule-create"),
  list_scheduled_tasks: tool(["List", "Listing", "Listed", "scheduled tasks"], "schedule-list"),
  update_scheduled_task: tool(
    ["Update", "Updating", "Updated", "a scheduled task"],
    "schedule-update",
  ),
  delete_scheduled_task: tool(
    ["Delete", "Deleting", "Requested deletion of", "a scheduled task"],
    "schedule-delete",
  ),
  request_secret: tool(["Ask for", "Asking for", "Asked for", "a secret"], "secret-request"),
  create_threads: tool(["Create", "Creating", "Created", "threads"], "thread-create"),
  engine_thread_start: tool(["Start", "Starting", "Started", "a thread"], "thread-create"),
  engine_thread_list: tool(["List", "Listing", "Listed", "threads"], "thread-list"),
  engine_thread_read: tool(["Read", "Reading", "Read", "a thread"], "thread-read"),
  engine_thread_send: tool(["Send", "Sending", "Sent", "to a thread"], "thread-send"),
  engine_thread_wait: tool(["Wait", "Waiting", "Waited", "for a thread"], "thread-wait"),
  engine_workflow_stop: tool(
    ["Stop", "Stopping", "Requested a stop for", "a workflow"],
    "workflow-stop",
  ),
  engine_background_wait: tool(
    ["Update", "Updating", "Updated", "background waits"],
    "background-wait",
  ),
  engine_thread_interrupt: tool(
    ["Interrupt", "Interrupting", "Requested an interrupt of", "a thread"],
    "thread-interrupt",
  ),
  engine_worktree_handoff: tool(
    ["Hand off", "Handing off", "Handed off", "thread to a git worktree"],
    "worktree-handoff",
  ),
  engine_worktree_status: tool(
    ["Get", "Getting", "Got", "thread worktree status"],
    "worktree-status",
  ),
  browser_use: tool(["Use", "Using", "Used", "the browser"], "browser", "browser"),
  preview_status: tool(["Get", "Getting", "Got", "preview browser status"], "browser", "browser"),
  preview_open: tool(
    ["Open", "Opening", "Opened", "a page in the preview browser"],
    "browser",
    "browser",
  ),
  preview_navigate: tool(
    ["Navigate", "Navigating", "Navigated", "the preview browser"],
    "browser",
    "browser",
  ),
  preview_dialog: tool(
    ["Respond", "Responding", "Responded", "to a preview browser dialog"],
    "browser",
    "browser",
  ),
  preview_snapshot: tool(
    ["Take a snapshot of", "Taking a snapshot of", "Took a snapshot of", "the preview page"],
    "browser",
    "browser",
    "Snapshot the preview page",
  ),
  preview_act: tool(["Use", "Using", "Used", "the preview browser"], "browser", "browser"),
  preview_click: tool(
    ["Click", "Clicking", "Clicked", "in the preview browser"],
    "browser",
    "browser",
  ),
  preview_press: tool(
    ["Press", "Pressing", "Pressed", "a key in the preview browser"],
    "browser",
    "browser",
  ),
  preview_type: tool(["Type", "Typing", "Typed", "in the preview browser"], "browser", "browser"),
  preview_hover: tool(
    ["Hover", "Hovering", "Hovered", "in the preview browser"],
    "browser",
    "browser",
  ),
  preview_select: tool(
    ["Choose", "Choosing", "Chose", "an option in the preview browser"],
    "browser",
    "browser",
  ),
  preview_drag: tool(
    ["Drag", "Dragging", "Dragged", "in the preview browser"],
    "browser",
    "browser",
  ),
  preview_upload: tool(
    ["Upload", "Uploading", "Uploaded", "files to the preview browser"],
    "browser",
    "browser",
  ),
  preview_scroll: tool(
    ["Scroll", "Scrolling", "Scrolled", "the preview browser"],
    "browser",
    "browser",
  ),
  preview_resize: tool(
    ["Resize", "Resizing", "Resized", "the preview browser"],
    "browser",
    "browser",
  ),
  preview_evaluate: tool(
    ["Evaluate", "Evaluating", "Evaluated", "script in the preview browser"],
    "browser",
    "browser",
  ),
  preview_wait_for: tool(
    ["Wait", "Waiting", "Waited", "for the preview page"],
    "browser",
    "browser",
  ),
  preview_set_appearance: tool(
    ["Set", "Setting", "Set", "preview browser appearance"],
    "browser",
    "browser",
  ),
  preview_recording_start: tool(
    ["Start", "Starting", "Started", "recording the preview browser"],
    "browser",
    "browser",
  ),
  preview_recording_stop: tool(
    ["Stop", "Stopping", "Stopped", "recording the preview browser"],
    "browser",
    "browser",
  ),
  device_list: tool(["List", "Listing", "Listed", "simulators and emulators"], "device", "device"),
  device_open: tool(
    ["Open", "Opening", "Opened", "a device in the Device panel"],
    "device",
    "device",
  ),
  device_screenshot: tool(
    ["Take a screenshot of", "Taking a screenshot of", "Took a screenshot of", "the device"],
    "device",
    "device",
  ),
  device_close: tool(["Close", "Closing", "Closed", "a device"], "device", "device"),
  computer_use: tool(["Use", "Using", "Used", "an app"], "computer", "computer"),
  run_scheduled_task_now: tool(
    ["Run", "Running", "Requested a run of", "a scheduled task"],
    "schedule-run",
  ),
  engine_queue: tool(["Manage", "Managing", "Managed", "queued messages"], "queue-edit"),
  engine_pending_request: tool(
    ["Handle", "Handling", "Handled", "pending questions"],
    "question-respond",
  ),
  engine_queue_list: tool(["List", "Listing", "Listed", "queued messages"], "queue-list"),
  engine_queue_read: tool(["Read", "Reading", "Read", "a queued message"], "queue-read"),
  engine_queue_edit: tool(["Edit", "Editing", "Edited", "a queued message"], "queue-edit"),
  engine_queue_cancel: tool(
    ["Cancel", "Canceling", "Requested cancellation of", "a queued run"],
    "queue-cancel",
  ),
  engine_queue_reorder: tool(
    ["Reorder", "Reordering", "Reordered", "a queued run"],
    "queue-reorder",
  ),
  engine_queue_promote_to_steer: tool(
    ["Steer with", "Steering with", "Requested steering with", "a queued message"],
    "queue-steer",
  ),
  engine_pending_request_list: tool(
    ["List", "Listing", "Listed", "pending questions"],
    "question-list",
  ),
  engine_pending_request_read: tool(
    ["Read", "Reading", "Read", "pending questions"],
    "question-read",
  ),
  engine_pending_request_respond: tool(
    ["Answer", "Answering", "Answered", "pending questions"],
    "question-respond",
  ),
  engine_thread_configuration: tool(
    ["Read", "Reading", "Read", "thread configuration"],
    "thread-configuration",
  ),
  engine_thread_configure: tool(
    ["Use", "Using", "Used", "thread model settings"],
    "thread-configure",
  ),
  engine_thread_transfer: tool(["Use", "Using", "Used", "thread transfers"], "thread-fork"),
  engine_thread_fork: tool(
    ["Fork", "Forking", "Requested a fork of", "this thread"],
    "thread-fork",
  ),
  engine_thread_merge_back: tool(
    ["Merge", "Merging", "Requested a merge of", "thread context"],
    "thread-merge",
  ),
  engine_thread_search: tool(
    ["Search", "Searching", "Searched", "thread content"],
    "thread-search",
  ),
  engine_thread_transfers: tool(
    ["Read", "Reading", "Read", "thread transfers"],
    "thread-transfers",
  ),
  engine_thread_organize: tool(
    ["Organize", "Organizing", "Organized", "a thread"],
    "thread-organize",
  ),
  engine_thread_update: tool(["Update", "Updating", "Updated", "thread metadata"], "thread-update"),
  engine_worktree_list: tool(["List", "Listing", "Listed", "workspace branches"], "worktree-list"),
  engine_preview_list: tool(["List", "Listing", "Listed", "preview tabs"], "browser", "browser"),
  engine_preview_close: tool(["Close", "Closing", "Closed", "a preview tab"], "browser", "browser"),
  engine_environment_read: tool(
    ["Read", "Reading", "Read", "environment preferences"],
    "environment-read",
  ),
  engine_environment_links: tool(
    ["List", "Listing", "Listed", "linked environments"],
    "environment-links",
  ),
  engine_environment_link: tool(
    ["Ask to link", "Asking to link", "Asked to link", "an environment"],
    "environment-link",
  ),
  engine_environment_unlink: tool(
    ["Forget", "Forgetting", "Forgot", "a linked environment"],
    "environment-unlink",
  ),
  engine_environment_preferences_update: tool(
    ["Update", "Updating", "Updated", "environment preferences"],
    "environment-update",
  ),
  engine_theme_read: tool(["Read", "Reading", "Read", "themes"], "theme-read"),
  engine_theme_set: tool(["Set", "Setting", "Set", "the theme"], "theme-set"),
  engine_thread_launch: tool(
    ["Launch", "Launching", "Launched", "a project thread"],
    "thread-create",
  ),
  engine_project_list: tool(["List", "Listing", "Listed", "projects"], "project-list"),
  engine_project_read: tool(["Read", "Reading", "Read", "a project"], "project-read"),
  engine_project_create: tool(
    ["Register", "Registering", "Registered", "a project"],
    "project-create",
  ),
  engine_project_update: tool(["Update", "Updating", "Updated", "a project"], "project-update"),
  engine_project_delete: tool(["Delete", "Deleting", "Deleted", "a project"], "project-delete"),
  engine_project_clone: tool(["Clone", "Cloning", "Cloned", "a repository"], "project-clone"),
  engine_attachment_prepare_upload: tool(
    ["Prepare", "Preparing", "Prepared", "an attachment upload"],
    "attachment-prepare",
  ),
  engine_attachment_discard: tool(
    ["Discard", "Discarding", "Discarded", "a pending attachment"],
    "attachment-discard",
  ),
  engine_thread_send_attachments: tool(
    ["Send", "Sending", "Sent", "attachments"],
    "attachment-send",
  ),
  html_preview: tool(["Preview", "Previewing", "Previewed", "an HTML page"], "html-preview"),
  html_render: tool(["Render", "Rendering", "Rendered", "an HTML page"], "html-render"),
  send_to_user: tool(["Send", "Sending", "Sent", "a message"], "send-to-user"),
  nabla_agents_list: tool(["List", "Listing", "Listed", "Nabla agents"], "nabla-agents"),
  nabla_memory_core: tool(["Read", "Reading", "Read", "Nabla core memory"], "nabla-memory-core"),
  nabla_memory_search: tool(
    ["Search", "Searching", "Searched", "Nabla memory"],
    "nabla-memory-search",
  ),
  nabla_memory_read: tool(["Read", "Reading", "Read", "a Nabla memory"], "nabla-memory-read"),
  nabla_memory_write: tool(["Save", "Saving", "Saved", "a Nabla memory"], "nabla-memory-write"),
  nabla_memory_forget: tool(
    ["Forget", "Forgetting", "Forgot", "a Nabla memory"],
    "nabla-memory-forget",
  ),
  // Not a tool an agent calls: the row of a chat that carries on from the agent's last one.
  [NABLA_LAST_CHAT_ROW]: tool(
    ["Continue", "Continuing", "Continued", "the last chat"],
    "nabla-last-chat",
  ),
  nabla_skills_search: tool(["Search", "Searching", "Searched", "Nabla skills"], "nabla-skills"),
  nabla_skills_read: tool(["Read", "Reading", "Read", "a Nabla skill"], "nabla-skills"),
  [NABLA_STUDIO_SAVE_TOOLS.skill]: tool(
    ["Save", "Saving", "Saved", "a Nabla skill"],
    "nabla-skills-save",
  ),
  nabla_tools_search: tool(["Search", "Searching", "Searched", "Studio tools"], "nabla-tools"),
  nabla_tools_read: tool(["Read", "Reading", "Read", "a Studio tool"], "nabla-tools"),
  [NABLA_STUDIO_SAVE_TOOLS.tool]: tool(
    ["Save", "Saving", "Saved", "a Studio tool"],
    "nabla-tools-save",
  ),
  nabla_tools_call: tool(["Run", "Running", "Ran", "a Studio tool"], "nabla-tools-call"),
  nabla_evals_search: tool(["Search", "Searching", "Searched", "Nabla evals"], "nabla-evals"),
  nabla_evals_read: tool(["Read", "Reading", "Read", "a Nabla eval"], "nabla-evals"),
  nabla_routines_list: tool(["List", "Listing", "Listed", "Nabla routines"], "nabla-routines"),
  nabla_routine_read: tool(["Read", "Reading", "Read", "a Nabla routine"], "nabla-routine-read"),
  nabla_routine_create: tool(
    ["Create", "Creating", "Created", "a Nabla routine"],
    "nabla-routine-create",
  ),
  nabla_routine_update: tool(
    ["Update", "Updating", "Updated", "a Nabla routine"],
    "nabla-routine-update",
  ),
  nabla_routine_proposals: tool(
    ["List", "Listing", "Listed", "Nabla routine proposals"],
    "nabla-routine-proposals",
  ),
  nabla_tasks_list: tool(["List", "Listing", "Listed", "Nabla tasks"], "nabla-tasks"),
  nabla_spend_status: tool(["Check", "Checking", "Checked", "Nabla spend status"], "nabla-spend"),
  nabla_report_problem: tool(
    ["Report", "Reporting", "Reported", "a Nabla problem"],
    "nabla-report-problem",
  ),
  nabla_reports_list: tool(["List", "Listing", "Listed", "problem reports"], "nabla-reports-list"),
  nabla_report_read: tool(["Read", "Reading", "Read", "a problem report"], "nabla-report-read"),
  nabla_report_update: tool(
    ["Update", "Updating", "Updated", "a problem report"],
    "nabla-report-update",
  ),
  nabla_inbox_submit: tool(
    ["Send", "Sending", "Sent", "a report to the Nabla Inbox"],
    "nabla-inbox",
  ),
  nabla_teams_list: tool(["List", "Listing", "Listed", "Nabla teams"], "nabla-teams"),
  nabla_team_run: tool(
    ["Request", "Requesting", "Requested", "a Nabla team run"],
    "nabla-team-run",
  ),
  nabla_runs_list: tool(["List", "Listing", "Listed", "Nabla team runs"], "nabla-runs"),
  nabla_run_status: tool(["Check", "Checking", "Checked", "a Nabla run"], "nabla-run-status"),
  nabla_run_cancel: tool(
    ["Cancel", "Canceling", "Requested cancellation of", "a Nabla run"],
    "nabla-run-cancel",
  ),
  nabla_apps_list: tool(["List", "Listing", "Listed", "Nabla apps"], "nabla-apps"),
  nabla_agent_kit: tool(["Choose", "Choosing", "Chose", "an agent's kit"], "nabla-agent-kit"),
  nabla_build_ask: tool(["Ask", "Asking", "Asked", "what to build"], "nabla-build"),
  nabla_change_agents: tool(["Plan", "Planning", "Planned", "agent changes"], "nabla-build"),
  nabla_build_agent: tool(["Plan", "Planning", "Planned", "Nabla agents"], "nabla-build"),
  nabla_build_team: tool(["Plan", "Planning", "Planned", "a Nabla team"], "nabla-build"),
  nabla_build_workflow: tool(["Plan", "Planning", "Planned", "a Nabla workflow"], "nabla-build"),
  nabla_build_tools: tool(["Plan", "Planning", "Planned", "small tools"], "nabla-build"),
  nabla_build_evals: tool(["Plan", "Planning", "Planned", "Nabla evals"], "nabla-build"),
  nabla_build_summary: tool(["Show", "Showing", "Showed", "a Nabla team"], "nabla-build"),
  nabla_build_swarm: tool(["Plan", "Planning", "Planned", "a Nabla swarm"], "nabla-build"),
  nabla_build_test: tool(["Plan", "Planning", "Planned", "a Nabla test"], "nabla-build"),
  nabla_build_provider: tool(
    ["Offer", "Offering", "Offered", "to connect a provider"],
    "nabla-build",
  ),
  nabla_network_team: tool(
    ["List", "Listing", "Listed", "agents to message"],
    "nabla-network-team",
  ),
  nabla_network_send: tool(
    ["Send", "Sending", "Sent", "a message to another agent"],
    "nabla-network-send",
  ),
  nabla_network_inbox: tool(
    ["Check", "Checking", "Checked", "messages from other agents"],
    "nabla-network-inbox",
  ),
  nabla_network_status: tool(
    ["Check", "Checking", "Checked", "a sent message"],
    "nabla-network-status",
  ),
  nabla_org_sessions: tool(
    ["List", "Listing", "Listed", "organization sessions"],
    "nabla-org-sessions",
  ),
  nabla_org_message_send: tool(
    ["Send", "Sending", "Sent", "an organization message"],
    "nabla-org-message-send",
  ),
  // Not a tool an agent calls: the row of notices prepended to a turn in an organization chat.
  [NABLA_ORG_NOTICES_ROW]: tool(["Read", "Reading", "Read", "notices"], "nabla-org-notices"),
  nabla_org_claims: tool(["List", "Listing", "Listed", "organization claims"], "nabla-org-claims"),
  nabla_org_claim: tool(["Claim", "Claiming", "Claimed", "organization work"], "nabla-org-claim"),
  nabla_org_claim_release: tool(
    ["Release", "Releasing", "Released", "an organization claim"],
    "nabla-org-claim-release",
  ),
  nabla_org_projects: tool(["List", "Listing", "Listed", "projects"], "nabla-org-projects"),
  nabla_org_project_save: tool(["Save", "Saving", "Saved", "a project"], "nabla-org-project-save"),
  nabla_org_project_delete: tool(
    ["Delete", "Deleting", "Deleted", "a project"],
    "nabla-org-project-delete",
  ),
  nabla_org_project_move: tool(
    ["Move", "Moving", "Moved", "a chat to a project"],
    "nabla-org-project-move",
  ),
  nabla_org_project_start: tool(
    ["Start", "Starting", "Started", "a project chat"],
    "thread-create",
  ),
  nabla_org_todos: tool(["List", "Listing", "Listed", "to-dos"], "nabla-org-todos"),
  nabla_org_todo_add: tool(["Add", "Adding", "Added", "a to-do"], "nabla-org-todo-add"),
  nabla_org_todo_update: tool(
    ["Update", "Updating", "Updated", "a to-do"],
    "nabla-org-todo-update",
  ),
};

export const NABLAENGINE_MCP_TOOL_NAMES: ReadonlySet<string> = new Set(
  Object.keys(NABLAENGINE_MCP_TOOLS),
);

/** Only the first separator after a non-empty server belongs to the prefix. */
export function parseQualifiedMcpToolName(label: string) {
  if (!/^mcp__/i.test(label) || /[\r\n\u2028\u2029]/.test(label)) return null;
  const separator = label.indexOf("__", 6);
  if (separator < 0 || separator + 2 === label.length) return null;
  return { server: label.slice(5, separator), tool: label.slice(separator + 2) };
}

function normalizeEngineMcpToolLabel(value: string): string {
  return value
    .trimEnd()
    .replace(/\scompleted?$/i, "")
    .trim();
}

// Timelines resolve every work row's tool name on each update; names repeat across updates.
// ACP titles can carry whole commands, so long labels are parsed but not kept.
const toolNameCache = new Map<string, string | null>();
const TOOL_NAME_CACHE_LIMIT = 10_000;
const TOOL_NAME_CACHE_MAX_KEY_LENGTH = 256;

function resolveEngineMcpToolName(value: string): string | null {
  if (value.length > TOOL_NAME_CACHE_MAX_KEY_LENGTH) return parseEngineMcpToolName(value);
  const cached = toolNameCache.get(value);
  if (cached !== undefined) return cached;
  const name = parseEngineMcpToolName(value);
  if (toolNameCache.size >= TOOL_NAME_CACHE_LIMIT) toolNameCache.clear();
  toolNameCache.set(value, name);
  return name;
}

function canonicalizeEngineMcpToolName(tool: string): string {
  const alias = LEGACY_NABLA_TEAM_TOOLS.get(tool);
  if (alias !== undefined) return alias;
  if (Object.hasOwn(NABLAENGINE_MCP_TOOLS, tool)) return tool;
  if (
    ENGINE_TOOL_PREFIX !== LEGACY_ENGINE_TOOL_PREFIX &&
    tool.startsWith(LEGACY_ENGINE_TOOL_PREFIX)
  ) {
    const mapped = `${ENGINE_TOOL_PREFIX}${tool.slice(LEGACY_ENGINE_TOOL_PREFIX.length)}`;
    if (Object.hasOwn(NABLAENGINE_MCP_TOOLS, mapped)) return mapped;
  }
  return tool;
}

// ACP tool prefixes vary; match loosely but require a known display-name entry.
function parseEngineMcpToolName(value: string): string | null {
  const label = normalizeEngineMcpToolLabel(value);
  const mcpMatch = parseQualifiedMcpToolName(label);
  if (mcpMatch) {
    const { server, tool } = mcpMatch;
    return ALL_ENGINE_MCP_SERVER_ALIASES.has(server.toLowerCase())
      ? canonicalizeEngineMcpToolName(tool)
      : null;
  }

  const namespaceMatch = MCP_NAMESPACE_MATCH_RE.exec(label);
  if (namespaceMatch?.groups?.tool !== undefined) {
    return canonicalizeEngineMcpToolName(namespaceMatch.groups.tool);
  }

  // the product's display label is its own alternative: the rebrand turns it into one word (P27).
  // It goes first: renamed, `Nabla engine_thread_start` would otherwise read as server `Nabla engine`
  const prefixed =
    /^(?:Nabla |(?:mcp[-_]{1,2})?nabla[-_ ]?engine(?:__|[-_.:/ ]))(?<tool>.+)$/i.exec(label);
  const candidate = canonicalizeEngineMcpToolName(prefixed?.groups?.tool ?? label);
  if (Object.hasOwn(NABLAENGINE_MCP_TOOLS, candidate)) return candidate;
  // OpenCode 2 thread prefixes can contain underscores; choose the longest known tool-name suffix.
  const lowerLabel = label.toLowerCase();
  const hasServerPrefix =
    /^nabla-engine-/i.test(label) ||
    LEGACY_ENGINE_MCP_SERVER_ALIASES.some((alias) => lowerLabel.startsWith(`${alias}-`));
  if (!hasServerPrefix) return null;
  let longest: string | null = null;
  for (const tool of Object.keys(NABLAENGINE_MCP_TOOLS)) {
    if (label.endsWith(`_${tool}`) && tool.length > (longest?.length ?? 0)) longest = tool;
    if (ENGINE_TOOL_PREFIX !== LEGACY_ENGINE_TOOL_PREFIX && tool.startsWith(ENGINE_TOOL_PREFIX)) {
      const legacyTool = `${LEGACY_ENGINE_TOOL_PREFIX}${tool.slice(ENGINE_TOOL_PREFIX.length)}`;
      if (label.endsWith(`_${legacyTool}`) && tool.length > (longest?.length ?? 0)) {
        longest = tool;
      }
    }
  }
  for (const [oldName, canonical] of LEGACY_NABLA_TEAM_TOOLS) {
    if (label.endsWith(`_${oldName}`) && oldName.length > (longest?.length ?? 0))
      longest = canonical;
  }
  return longest;
}

export function resolveEngineMcpToolId(toolName: string | null | undefined): string | null {
  const name = toolName == null ? null : resolveEngineMcpToolName(toolName);
  return name !== null && Object.hasOwn(NABLAENGINE_MCP_TOOLS, name) ? name : null;
}

/**
 * Saving evidence must use a native engine namespace, not the permissive display resolver.
 * A provider may supply its exact configured server name for a per-thread MCP alias.
 */
export function isCanonicalNablaMemoryWriteTool(
  value: string | null | undefined,
  configuredServer?: string,
): boolean {
  if (typeof value !== "string") return false;
  const native = value.trim();
  const mcp = /^mcp__(.+?)__nabla_memory_write$/i.exec(native);
  const qualified = /^([a-z0-9_-]+)[.:/_]nabla_memory_write$/i.exec(native);
  const server = mcp?.[1] ?? qualified?.[1];
  return (
    server !== undefined &&
    (ALL_ENGINE_MCP_SERVER_ALIASES.has(server.toLowerCase()) ||
      (server === configuredServer && /^nabla-engine-[a-z0-9_-]+$/i.test(server)))
  );
}

type SummaryInput = Readonly<Record<string, unknown>>;

const asSummaryInput = (input: unknown): SummaryInput | undefined =>
  typeof input === "object" && input !== null ? (input as SummaryInput) : undefined;

/** Action tools present each call as the single-purpose tool its action replaced. */
const ACTION_TOOLS: Readonly<Record<string, (action: string) => string | undefined>> = {
  preview_act: (action) => `preview_${action}`,
  engine_queue: (action) => `engine_queue_${action}`,
  engine_pending_request: (action) => `engine_pending_request_${action}`,
  engine_thread_transfer: (action) =>
    ({
      fork: "engine_thread_fork",
      merge_back: "engine_thread_merge_back",
      status: "engine_thread_transfers",
    })[action],
};

/** Nabla: the site a `browser_use` call opened, that it worked in the page, or only read it. */
const browserUseDefinition = ({ actions, url }: SummaryInput): EngineMcpToolDefinition => {
  const address = typeof url === "string" ? url.trim() : "";
  const site = parseUrl(/^[a-z][a-z\d+.-]*:\/\//iu.test(address) ? address : `https://${address}`);
  if (site?.host) return tool(["Open", "Opening", "Opened", site.host], "browser", "browser");
  return Array.isArray(actions) && actions.length > 0
    ? NABLAENGINE_MCP_TOOLS.browser_use!
    : tool(["Read", "Reading", "Read", "the page"], "browser", "browser");
};

/** Pass the call's input so an action tool resolves to the labels and summary of its action. */
export function resolveEngineMcpToolDefinition(
  toolName: string | null | undefined,
  input?: unknown,
): EngineMcpToolDefinition | null {
  const name = toolName == null ? null : resolveEngineMcpToolName(toolName);
  if (name === null || !Object.hasOwn(NABLAENGINE_MCP_TOOLS, name)) return null;
  if (name === NABLA_ORG_NOTICES_ROW) {
    const count = asSummaryInput(input)?.count;
    if (typeof count === "number" && Number.isInteger(count) && count > 0) {
      const noun = count === 1 ? "notice" : "notices";
      return tool(["Read", "Reading", "Read", `${count} ${noun}`], "nabla-org-notices");
    }
  }
  if (name === "nabla_org_project_delete" && asSummaryInput(input)?.restore === true) {
    return tool(["Restore", "Restoring", "Restored", "a project"], "nabla-org-project-delete");
  }
  if (name === "browser_use") return browserUseDefinition(asSummaryInput(input) ?? {});
  const action = asSummaryInput(input)?.action;
  const actionTool = typeof action === "string" ? ACTION_TOOLS[name]?.(action) : undefined;
  return actionTool !== undefined && Object.hasOwn(NABLAENGINE_MCP_TOOLS, actionTool)
    ? NABLAENGINE_MCP_TOOLS[actionTool]!
    : NABLAENGINE_MCP_TOOLS[name]!;
}

/** Tools whose summary depends on which fields a call sets. */
const ACTION_SUMMARIES: Readonly<
  Record<string, (input: SummaryInput) => EngineMcpToolSummaryAction | undefined>
> = {
  engine_thread_configure: ({ modelSelection }) =>
    modelSelection === undefined ? "thread-configuration" : "thread-configure",
  schedule_task: ({ scheduledTaskId }) =>
    scheduledTaskId === undefined ? "schedule-create" : "schedule-update",
};

export function resolveEngineMcpSummaryAction(
  toolName: string | null | undefined,
  input: unknown,
): EngineMcpToolSummaryAction | null {
  const definition = resolveEngineMcpToolDefinition(toolName, input);
  if (definition === null) return null;
  const summarize = ACTION_SUMMARIES[resolveEngineMcpToolName(toolName!) ?? ""];
  const fields = asSummaryInput(input);
  return (fields && summarize?.(fields)) ?? definition.summaryAction;
}

export function resolveEngineMcpToolPresentation(
  toolName: string | null | undefined,
  input?: unknown,
): EngineMcpToolPresentation | null {
  const definition = resolveEngineMcpToolDefinition(toolName, input);
  return definition === null ? null : { displayName: definition.displayName, logo: "nabla-engine" };
}
