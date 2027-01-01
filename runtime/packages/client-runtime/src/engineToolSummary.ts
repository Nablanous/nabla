import {
  computerUseAppName,
  type EngineMcpToolSummaryAction,
} from "@nabla-engine/shared/engineMcpToolPresentation";

export interface EngineToolSummaryCall {
  readonly input: unknown;
  readonly output: unknown;
  readonly outcome: "completed" | "failed" | "unfinished";
}

function asRecord(value: unknown): Record<string, unknown> | undefined {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : undefined;
}

function id(value: unknown): string | undefined {
  return typeof value === "string" && value.trim() !== "" ? value : undefined;
}

interface ToolResult {
  readonly data?: Record<string, unknown>;
  readonly failed: boolean;
}

function readResult(value: unknown, depth = 0): ToolResult {
  if (depth > 4) return { failed: false };
  if (typeof value === "string") {
    try {
      return readResult(JSON.parse(value), depth + 1);
    } catch {
      return { failed: false };
    }
  }
  if (Array.isArray(value)) {
    let data: ToolResult["data"];
    let failed = false;
    for (const block of value) {
      const record = asRecord(block);
      const text = record?.text ?? asRecord(record?.content)?.text;
      const result = readResult(asRecord(text)?.text ?? text, depth + 1);
      data ??= result.data;
      failed ||= result.failed;
    }
    return { ...(data ? { data } : {}), failed };
  }
  const record = asRecord(value);
  if (!record) return { failed: false };
  const failed =
    record.isError === true ||
    record.is_error === true ||
    (typeof record._tag === "string" && /(?:Error|Failure)$/.test(record._tag)) ||
    record.error != null;
  const content = record.structuredContent ?? record.content;
  if (content !== undefined) {
    const result = readResult(content, depth + 1);
    return { ...(result.data ? { data: result.data } : {}), failed: failed || result.failed };
  }
  return { data: record, failed };
}

function readInput(value: unknown): Record<string, unknown> | undefined {
  const input = readResult(value).data;
  // Historical Cursor items retain the MCP args envelope.
  return input && typeof input.toolName === "string" ? asRecord(input.args) : input;
}

/** MCP errors can be returned as data even when the provider completed the tool call. */
export function engineToolResultIndicatesFailure(output: unknown): boolean {
  return readResult(output).failed;
}

/** The Studio tool a `nabla_tools_call` ran: Nabla's answer names it, and so does a local model's call. */
export function studioToolName(
  call: Pick<EngineToolSummaryCall, "input" | "output">,
): string | undefined {
  return id(readResult(call.output).data?.studioTool) ?? id(readInput(call.input)?.studioTool);
}

function countEntities(ids: ReadonlyArray<string | undefined>): number {
  return (
    new Set(ids.filter((value) => value !== undefined)).size +
    ids.filter((value) => value === undefined).length
  );
}

function quantity(count: number, noun: string, plural = `${noun}s`): string {
  return `${count} ${count === 1 ? noun : plural}`;
}

/** One PR per single call; a batch counts what its result reports. */
function pullRequestQuantity(
  calls: ReadonlyArray<{
    readonly input: Record<string, unknown> | undefined;
    readonly output: Record<string, unknown> | undefined;
  }>,
  countKey: "linkedCount" | "unlinkedCount",
): string {
  let count = 0;
  for (const call of calls) {
    const reported = call.output?.[countKey];
    if (typeof reported === "number") count += reported;
    else if (call.input?.url !== undefined || call.input?.number !== undefined) count += 1;
    // A batch result too large to compact loses its count, so the label drops the number.
    else return "pull requests";
  }
  return quantity(count, "pull request");
}

export function summarizeEngineToolCalls(
  action: EngineMcpToolSummaryAction,
  calls: ReadonlyArray<EngineToolSummaryCall>,
): { label: string; failedCount: number } {
  const results = calls.map((call) => {
    const result = readResult(call.output);
    return {
      input: readInput(call.input),
      output: result.data,
      outcome: result.failed ? ("failed" as const) : call.outcome,
    };
  });
  const completed = results.filter((call) => call.outcome === "completed");
  let failedCount = results.filter((call) => call.outcome === "failed").length;
  const selected = completed.length > 0 ? completed : results;
  const times = quantity(selected.length, "time");
  const phrase = (past: string, infinitive: string, object: string) =>
    `${completed.length > 0 ? past : `Tried to ${infinitive}`} ${object}`;
  const entityIds = (key: string) =>
    selected.map((call) => id(call.output?.[key]) ?? id(call.input?.[key]));
  const projectIds = selected.map(
    (call) => id(call.output?.id) ?? id(call.output?.projectId) ?? id(call.input?.projectId),
  );
  const threadIds = selected.map(
    (call) =>
      id(call.output?.threadId) ??
      id(asRecord(call.output?.thread)?.threadId) ??
      id(call.input?.threadId),
  );
  let label: string;
  switch (action) {
    case "thread-send": {
      const messages = countEntities(selected.map((call) => id(call.output?.messageId)));
      const targetsKnown = threadIds.every((value) => value !== undefined);
      const threads = new Set(threadIds).size;
      const object = targetsKnown
        ? messages === threads && messages > 1
          ? `messages to ${quantity(threads, "thread")}`
          : `${quantity(messages, "message")} to ${quantity(threads, "thread")}`
        : quantity(messages, "message");
      label = phrase("Sent", "send", object);
      break;
    }
    case "thread-create": {
      const createdIds: string[] = [];
      const resultsKnown =
        completed.length > 0 &&
        completed.every((call) => {
          const threads = Array.isArray(call.output?.threads) ? call.output.threads : [call.output];
          return threads.every((thread) => {
            const record = asRecord(thread);
            if (record?.status === "rolled_back") return true;
            const threadId = id(record?.threadId);
            if (!threadId) return false;
            createdIds.push(threadId);
            return true;
          });
        });
      label = resultsKnown
        ? `Created ${quantity(new Set(createdIds).size, "thread")}`
        : `Requested thread creation ${times}`;
      break;
    }
    case "delegate":
      label = phrase("Delegated", "delegate", quantity(countEntities(entityIds("taskId")), "task"));
      break;
    case "thread-read":
    case "thread-wait": {
      const targets = threadIds.every((value) => value !== undefined)
        ? quantity(new Set(threadIds).size, "thread")
        : `threads ${times}`;
      label =
        action === "thread-read"
          ? phrase("Read", "read", targets)
          : phrase("Waited on", "wait on", targets);
      break;
    }
    case "thread-list":
      label = phrase("Listed", "list", `threads ${times}`);
      break;
    case "thread-interrupt":
      label = phrase(
        "Requested interrupts for",
        "interrupt",
        quantity(countEntities(threadIds), "thread"),
      );
      break;
    case "workflow-stop":
      label = phrase(
        "Requested stops for",
        "stop",
        quantity(countEntities(entityIds("subagentId")), "workflow"),
      );
      break;
    case "task-status":
      label = phrase("Checked", "check", `task status ${times}`);
      break;
    case "background-wait":
      label = phrase("Updated", "update", `background waits ${times}`);
      break;
    case "task-cancel":
      label = phrase(
        "Requested cancellation of",
        "cancel",
        quantity(countEntities(entityIds("taskId")), "task"),
      );
      break;
    case "schedule-create":
      label = phrase(
        "Scheduled",
        "schedule",
        quantity(countEntities(entityIds("scheduledTaskId")), "task"),
      );
      break;
    case "schedule-list":
      label = phrase("Listed", "list", `scheduled tasks ${times}`);
      break;
    case "schedule-update":
      label = phrase(
        "Updated",
        "update",
        quantity(countEntities(entityIds("scheduledTaskId")), "scheduled task"),
      );
      break;
    case "schedule-delete":
      label = phrase(
        "Requested deletion of",
        "delete",
        quantity(countEntities(entityIds("scheduledTaskId")), "scheduled task"),
      );
      break;
    case "schedule-run":
      label = phrase("Requested", "request", quantity(selected.length, "scheduled task run"));
      break;
    case "thread-configuration":
      label = phrase("Checked", "check", `thread configuration ${times}`);
      break;
    case "thread-configure":
      label = phrase("Set", "set", `thread model ${times}`);
      break;
    case "thread-fork":
      label = phrase("Requested", "request", quantity(selected.length, "thread fork"));
      break;
    case "thread-merge":
      label = phrase("Requested", "request", quantity(selected.length, "context merge"));
      break;
    case "thread-search":
      label = phrase("Searched", "search", `threads ${times}`);
      break;
    case "thread-transfers":
      label = phrase("Checked", "check", `thread transfers ${times}`);
      break;
    case "thread-organize":
      label = phrase("Organized", "organize", `threads ${times}`);
      break;
    case "thread-update":
      label = phrase("Updated", "update", quantity(countEntities(threadIds), "thread"));
      break;
    case "queue-list":
      label = phrase("Listed", "list", `queued messages ${times}`);
      break;
    case "queue-read":
      label = phrase(
        "Read",
        "read",
        quantity(countEntities(entityIds("queuedRunId")), "queued message"),
      );
      break;
    case "queue-edit":
      label = phrase(
        "Edited",
        "edit",
        quantity(countEntities(entityIds("queuedRunId")), "queued message"),
      );
      break;
    case "queue-cancel":
      label = phrase(
        "Requested cancellation of",
        "cancel",
        quantity(countEntities(entityIds("queuedRunId")), "queued run"),
      );
      break;
    case "queue-reorder":
      label = phrase(
        "Reordered",
        "reorder",
        quantity(countEntities(entityIds("queuedRunId")), "queued run"),
      );
      break;
    case "queue-steer":
      label = phrase(
        "Requested steering with",
        "steer with",
        quantity(countEntities(entityIds("queuedRunId")), "queued message"),
      );
      break;
    case "question-list":
      label = phrase("Listed", "list", `pending questions ${times}`);
      break;
    case "question-read":
      label = phrase(
        "Read",
        "read",
        quantity(countEntities(entityIds("requestId")), "pending question request"),
      );
      break;
    case "question-respond":
      label = phrase(
        "Answered",
        "answer",
        quantity(countEntities(entityIds("requestId")), "pending question request"),
      );
      break;
    case "secret-request":
      label = phrase("Asked for", "ask for", quantity(selected.length, "secret"));
      break;
    case "worktree-handoff":
      label = phrase(
        "Handed off to",
        "hand off to",
        quantity(countEntities(entityIds("worktreePath")), "worktree"),
      );
      break;
    case "worktree-list":
      label = phrase("Listed", "list", `workspace branches ${times}`);
      break;
    case "worktree-status":
      label = phrase("Checked", "check", `worktree status ${times}`);
      break;
    case "project-list":
      label = phrase("Listed", "list", `projects ${times}`);
      break;
    case "project-read":
      label = phrase("Read", "read", quantity(countEntities(projectIds), "project"));
      break;
    case "project-create":
      label = phrase("Registered", "register", quantity(countEntities(projectIds), "project"));
      break;
    case "project-update":
      label = phrase("Updated", "update", quantity(countEntities(projectIds), "project"));
      break;
    case "project-delete":
      label = phrase("Deleted", "delete", quantity(countEntities(projectIds), "project"));
      break;
    case "project-clone":
      label = phrase(
        "Cloned",
        "clone",
        quantity(countEntities(entityIds("cwd")), "repository", "repositories"),
      );
      break;
    case "environment-read":
      label = phrase("Checked", "check", `environment preferences ${times}`);
      break;
    case "environment-update":
      label = phrase("Updated", "update", `environment preferences ${times}`);
      break;
    case "theme-read":
      label = phrase("Checked", "check", `themes ${times}`);
      break;
    case "theme-set":
      label = phrase("Set", "set", `the theme ${times}`);
      break;
    case "environment-links":
      label = phrase("Listed", "list", `linked environments ${times}`);
      break;
    case "environment-link":
      label = phrase("Asked to link", "ask to link", quantity(selected.length, "environment"));
      break;
    case "environment-unlink":
      label = phrase(
        "Forgot",
        "forget",
        quantity(countEntities(entityIds("environmentId")), "linked environment"),
      );
      break;
    case "attachment-prepare":
      label = phrase(
        "Prepared",
        "prepare",
        quantity(countEntities(entityIds("attachmentId")), "attachment upload"),
      );
      break;
    case "attachment-discard":
      label = phrase(
        "Discarded",
        "discard",
        quantity(countEntities(entityIds("attachmentId")), "pending attachment"),
      );
      break;
    case "attachment-send": {
      const messages = new Map<string, (typeof selected)[number]>();
      selected.forEach((call, index) =>
        messages.set(id(call.output?.messageId) ?? `call-${index}`, call),
      );
      const attachmentCount = [...messages.values()].reduce(
        (count, call) =>
          count + (Array.isArray(call.input?.attachments) ? call.input.attachments.length : 0),
        0,
      );
      const countsKnown = [...messages.values()].every(
        (call) => Array.isArray(call.input?.attachments) && call.input.attachments.length > 0,
      );
      const targets = threadIds.every((value) => value !== undefined)
        ? ` to ${quantity(new Set(threadIds).size, "thread")}`
        : "";
      label = phrase(
        "Sent",
        "send",
        countsKnown
          ? `${quantity(attachmentCount, "attachment")}${targets}`
          : `attachments${targets} ${times}`,
      );
      break;
    }
    case "ci-logs":
      label = phrase("Read", "read", "CI logs");
      break;
    case "ci-rerun":
      label = phrase("Requested a rerun of", "rerun", "CI checks");
      break;
    case "comment-on-issue":
      label = phrase("Commented", "comment", "on an issue");
      break;
    case "create-issue":
      label = phrase("Created", "create", "an issue");
      break;
    case "link-issue":
      label = phrase("Linked", "link", "an issue");
      break;
    case "list-issues":
      label = phrase("Listed", "list", "issues");
      break;
    case "list-thread-issues":
      label = phrase("Listed", "list", "linked issues");
      break;
    case "pull-request-create":
      label = phrase("Opened", "create", "a pull request");
      break;
    case "pull-request-list":
      label = phrase("Listed", "list", "pull requests");
      break;
    case "pull-request-merge":
      label = phrase("Checked", "check", "merge eligibility");
      break;
    case "pull-request-read":
      label = phrase("Read", "read", "a pull request");
      break;
    case "pull-request-respond":
      label = phrase("Responded", "respond", "to a pull request");
      break;
    case "pull-request-review":
      label = phrase("Reviewed", "review", "a pull request");
      break;
    case "pull-request-update":
      label = phrase("Updated", "update", "a pull request");
      break;
    case "read-issue":
      label = phrase("Read", "read", "an issue");
      break;
    case "set-issue-state":
      label = phrase("Changed", "change", "issue state");
      break;
    case "engine-mcp-server-update":
      label = phrase("Updated", "update", "MCP server access");
      break;
    case "engine-mcp-servers-read":
      label = phrase("Listed", "list", "MCP servers");
      break;
    case "unlink-issue":
      label = phrase("Unlinked", "unlink", "an issue");
      break;
    case "engine-workflow":
      label = phrase("Managed", "manage", "agent team workflows");
      break;
    case "link-pr":
      label = phrase("Linked", "link", pullRequestQuantity(selected, "linkedCount"));
      break;
    case "unlink-pr":
      label = phrase("Unlinked", "unlink", pullRequestQuantity(selected, "unlinkedCount"));
      break;
    case "watch-pr":
      label = phrase("Watching", "watch", quantity(selected.length, "pull request"));
      break;
    case "unwatch-pr":
      label = phrase(
        "Stopped watching",
        "stop watching",
        quantity(selected.length, "pull request"),
      );
      break;
    case "list-prs":
      label = phrase(
        "Checked",
        "check",
        `linked pull requests${selected.length === 1 ? "" : ` ${times}`}`,
      );
      break;
    case "write-pr-guides": {
      // One call writes many guides, and reports a refusal per guide rather than failing.
      const outcomes = selected.flatMap((call) =>
        Array.isArray(call.output?.guides)
          ? call.output.guides.map((guide) => asRecord(guide)?.outcome)
          : [],
      );
      const started = outcomes.filter((outcome) => outcome !== "failed").length;
      const failed = outcomes.length - started;
      failedCount += failed;
      if (outcomes.length === 0) {
        label = phrase(
          "Started writing",
          "start writing",
          `review guides${selected.length === 1 ? "" : ` ${times}`}`,
        );
      } else if (started === 0) {
        label = `Could not start ${quantity(failed, "review guide")}`;
      } else {
        label = phrase(
          "Started",
          "start",
          `${quantity(started, "review guide")}${failed > 0 ? `, ${failed} failed` : ""}`,
        );
      }
      break;
    }
    case "read-pr-guide":
      label = phrase("Read", "read", quantity(selected.length, "review guide"));
      break;
    case "browser":
      label = phrase("Used", "use", `browser ${times}`);
      break;
    case "device":
      label = phrase("Used", "use", `device controls ${times}`);
      break;
    case "computer": {
      const apps = [...new Set(selected.map((call) => computerUseAppName(call.input?.app)))].filter(
        (app) => app !== "",
      );
      label = phrase("Used", "use", apps.length === 1 ? apps[0]! : `apps ${times}`);
      break;
    }
    case "html-preview":
      label = phrase("Previewed", "preview", quantity(selected.length, "HTML page"));
      break;
    case "html-render":
      label = phrase("Rendered", "render", quantity(selected.length, "HTML page"));
      break;
    case "send-to-user":
      label = phrase("Sent", "send", quantity(selected.length, "message"));
      break;
    case "tool-search":
      label = phrase("Searched", "search", `for tools ${times}`);
      break;
    case "capabilities":
      label = phrase("Checked", "check", `orchestration capabilities ${times}`);
      break;
    case "nabla-agents":
      label = phrase("Listed", "list", `Nabla agents ${times}`);
      break;
    case "nabla-memory-core":
      label = phrase("Read", "read", `Nabla core memory ${times}`);
      break;
    case "nabla-memory-search":
      label = phrase("Searched", "search", `Nabla memory ${times}`);
      break;
    case "nabla-memory-read":
      label = phrase(
        "Read",
        "read",
        quantity(countEntities(entityIds("entryId")), "Nabla memory", "Nabla memories"),
      );
      break;
    case "nabla-memory-write":
      label = phrase("Saved", "save", quantity(selected.length, "Nabla memory", "Nabla memories"));
      break;
    case "nabla-memory-forget":
      label = phrase(
        "Forgot",
        "forget",
        quantity(countEntities(entityIds("entryId")), "Nabla memory", "Nabla memories"),
      );
      break;
    case "nabla-last-chat":
      label = phrase("Continued", "continue", "the last chat");
      break;
    case "nabla-tools":
      label = phrase("Checked", "check", `Studio tools ${times}`);
      break;
    case "nabla-tools-save":
      label = phrase(
        "Saved",
        "save",
        quantity(countEntities(entityIds("id")), "Studio tool", "Studio tools"),
      );
      break;
    case "nabla-tools-call": {
      const [name, ...others] = new Set(selected.map(studioToolName));
      const tools = quantity(countEntities(entityIds("id")), "Studio tool");
      label = phrase("Ran", "run", name !== undefined && others.length === 0 ? name : tools);
      break;
    }
    case "nabla-skills":
      label = phrase("Checked", "check", `Nabla skills ${times}`);
      break;
    case "nabla-skills-save":
      label = phrase(
        "Saved",
        "save",
        quantity(countEntities(entityIds("id")), "Nabla skill", "Nabla skills"),
      );
      break;
    case "nabla-evals":
      label = phrase("Checked", "check", `Nabla evals ${times}`);
      break;
    case "nabla-routines":
      label = phrase("Listed", "list", `Nabla routines ${times}`);
      break;
    case "nabla-routine-read":
      label = phrase(
        "Read",
        "read",
        quantity(countEntities(entityIds("routineId")), "Nabla routine"),
      );
      break;
    case "nabla-routine-create":
      label = phrase("Created", "create", quantity(selected.length, "Nabla routine"));
      break;
    case "nabla-routine-update":
      label = phrase(
        "Updated",
        "update",
        quantity(countEntities(entityIds("routineId")), "Nabla routine"),
      );
      break;
    case "nabla-routine-proposals":
      label = phrase("Checked", "check", `Nabla routine proposals ${times}`);
      break;
    case "nabla-tasks":
      label = phrase("Listed", "list", `Nabla tasks ${times}`);
      break;
    case "nabla-spend":
      label = phrase("Checked", "check", `Nabla spend status ${times}`);
      break;
    case "nabla-report-problem":
      label = phrase("Reported", "report", quantity(selected.length, "Nabla problem"));
      break;
    case "nabla-reports-list":
      label = phrase("Listed", "list", `problem reports ${times}`);
      break;
    case "nabla-report-read":
      label = phrase("Read", "read", quantity(selected.length, "problem report"));
      break;
    case "nabla-report-update":
      label = phrase("Updated", "update", quantity(selected.length, "problem report"));
      break;
    case "nabla-inbox":
      label = phrase("Sent", "send", `${quantity(selected.length, "report")} to the Nabla Inbox`);
      break;
    case "nabla-teams":
      label = phrase("Listed", "list", `Nabla teams ${times}`);
      break;
    case "nabla-team-run":
      label = phrase("Requested", "request", quantity(selected.length, "Nabla team run"));
      break;
    case "nabla-runs":
      label = phrase("Listed", "list", `Nabla team runs ${times}`);
      break;
    case "nabla-run-status":
      label = phrase("Checked", "check", `Nabla runs ${times}`);
      break;
    case "nabla-run-cancel":
      label = phrase(
        "Requested cancellation of",
        "cancel",
        quantity(countEntities(entityIds("runId")), "Nabla run"),
      );
      break;
    case "nabla-apps":
      label = phrase("Listed", "list", `Nabla apps ${times}`);
      break;
    case "nabla-agent-kit":
      label = phrase("Chose", "choose", quantity(selected.length, "agent kit"));
      break;
    case "nabla-build":
      label = phrase("Showed", "show", quantity(selected.length, "Nabla builder card"));
      break;
    case "nabla-network-team":
      label = phrase("Listed", "list", `available agents ${times}`);
      break;
    case "nabla-network-send":
      label = phrase("Sent", "send", `${quantity(selected.length, "message")} to other agents`);
      break;
    case "nabla-network-inbox":
      label = phrase("Checked", "check", `messages from other agents ${times}`);
      break;
    case "nabla-network-status":
      label = phrase("Checked", "check", `sent messages ${times}`);
      break;
    case "nabla-org-sessions":
      label = phrase("Listed", "list", `organization sessions ${times}`);
      break;
    case "nabla-org-message-send":
      label = phrase("Sent", "send", quantity(selected.length, "organization message"));
      break;
    case "nabla-org-notices": {
      const count = selected.reduce((sum, call) => {
        if (Array.isArray(call.output?.notices)) return sum + call.output.notices.length;
        const n = call.input?.count;
        return sum + (typeof n === "number" && Number.isInteger(n) && n > 0 ? n : 0);
      }, 0);
      label = phrase("Read", "read", count > 0 ? quantity(count, "notice") : `notices ${times}`);
      break;
    }
    case "nabla-org-claims":
      label = phrase("Checked", "check", `organization claims ${times}`);
      break;
    case "nabla-org-claim":
      label = phrase("Claimed", "claim", `organization work ${times}`);
      break;
    case "nabla-org-projects":
      label = phrase("Listed", "list", `projects ${times}`);
      break;
    case "nabla-org-project-save": {
      const existing = completed.filter((call) => call.output?.existing === true).length;
      const saved = selected.length - existing;
      label = [
        saved && phrase("Saved", "save", quantity(saved, "project")),
        existing && `Found ${quantity(existing, "existing project")}`,
      ]
        .filter(Boolean)
        .join(", ");
      break;
    }
    case "nabla-org-project-delete": {
      const restored = selected.filter((call) => call.input?.restore === true).length;
      const deleted = selected.length - restored;
      label = [
        deleted && phrase("Deleted", "delete", quantity(deleted, "project")),
        restored &&
          phrase(deleted ? "restored" : "Restored", "restore", quantity(restored, "project")),
      ]
        .filter(Boolean)
        .join(", ");
      break;
    }
    case "nabla-org-project-move":
      label = phrase("Moved", "move", `${quantity(countEntities(threadIds), "chat")} to a project`);
      break;
    case "nabla-org-todos":
      label = phrase("Listed", "list", `to-dos ${times}`);
      break;
    case "nabla-org-todo-add":
    case "nabla-org-todo-update": {
      const adding = action === "nabla-org-todo-add";
      const changed = completed.filter(
        (call) => call.output?.state !== "existing" && call.output?.state !== "refused",
      );
      const existing = completed.filter((call) => call.output?.state === "existing");
      const labels = [];
      if (changed.length > 0)
        labels.push(`${adding ? "Added" : "Updated"} ${quantity(changed.length, "to-do")}`);
      if (existing.length > 0) labels.push(`Found ${quantity(existing.length, "existing to-do")}`);
      const attempts = selected.length - changed.length - existing.length;
      if (attempts > 0)
        labels.push(`Tried to ${adding ? "add" : "update"} ${quantity(attempts, "to-do")}`);
      label = labels.join(", ");
      break;
    }
    case "nabla-org-claim-release":
      label = phrase(
        "Released",
        "release",
        quantity(countEntities(entityIds("claimId")), "organization claim"),
      );
      break;
  }
  return { label, failedCount };
}
