import { EnvironmentAuth } from "../../../auth/EnvironmentAuth.ts";
import { SecureRandom } from "effect/crypto/SecureRandom";
import {
  EngineActions,
  EngineActionResults,
  OrchestratorMcpFailure,
} from "@nabla-engine/contracts";
import { McpSchema, Tool, Toolkit } from "effect/ai";
import { McpInvocationContext, actionVisible } from "../../McpInvocationContext.ts";
import { ThreadManagementService } from "../../../orchestration-v2/ThreadManagementService.ts";
import { ProjectService } from "../../../project/ProjectService.ts";
import { PullRequestService } from "../../../pullRequest/PullRequestService.ts";
import { OrchestratorV2 } from "../../../orchestration-v2/Orchestrator.ts";
import { ProcessRunner } from "../../../processRunner.ts";
import { NablaAgentDirectory } from "../../../nabla/NablaAgentDirectory.ts";
import { NablaControlPlane } from "../../../nabla/NablaControlPlane.ts";
import { NablaAgentOverlayResolver } from "../../../nabla/NablaAgentOverlayResolver.ts";
import { ActionStore } from "./store.ts";

const shared = {
  failure: OrchestratorMcpFailure,
  failureMode: "return" as const,
  dependencies: [
    McpInvocationContext,
    ThreadManagementService,
    ProjectService,
    PullRequestService,
    OrchestratorV2,
    ProcessRunner,
    SecureRandom,
    NablaAgentDirectory,
    NablaControlPlane,
    NablaAgentOverlayResolver,
    ActionStore,
  ],
};

export const ActionToolkit = Toolkit.make(
  Tool.make("ci_logs", {
    ...shared,
    description: "Read failing GitHub check logs or one named check. Default tail is 200 lines.",
    parameters: EngineActions.ci_logs,
    success: EngineActionResults.ci_logs,
  })
    .annotate(McpSchema.EnabledWhen, actionVisible)
    .annotate(Tool.Readonly, true)
    .annotate(Tool.Destructive, false)
    .annotate(Tool.OpenWorld, true),
  Tool.make("ci_rerun", {
    ...shared,
    dependencies: [...shared.dependencies, EnvironmentAuth],
    description:
      "Ask the owner on the host PC to rerun failed GitHub jobs or a named job. Denial or a two-minute timeout cancels the request.",
    parameters: EngineActions.ci_rerun,
    success: EngineActionResults.ci_rerun,
  })
    .annotate(McpSchema.EnabledWhen, actionVisible)
    .annotate(Tool.Readonly, false)
    .annotate(Tool.Destructive, true)
    .annotate(Tool.OpenWorld, true),
  Tool.make("comment_on_issue", {
    ...shared,
    description: "Add a public GitHub issue comment. Internal notes are unavailable.",
    parameters: EngineActions.comment_on_issue,
    success: EngineActionResults.comment_on_issue,
  })
    .annotate(McpSchema.EnabledWhen, actionVisible)
    .annotate(Tool.Readonly, false)
    .annotate(Tool.Destructive, true)
    .annotate(Tool.OpenWorld, true),
  Tool.make("create_issue", {
    ...shared,
    description: "Create a GitHub issue in this project.",
    parameters: EngineActions.create_issue,
    success: EngineActionResults.create_issue,
  })
    .annotate(McpSchema.EnabledWhen, actionVisible)
    .annotate(Tool.Readonly, false)
    .annotate(Tool.Destructive, true)
    .annotate(Tool.OpenWorld, true),
  Tool.make("link_issue", {
    ...shared,
    description: "Link a GitHub issue to this thread by key or URL.",
    parameters: EngineActions.link_issue,
    success: EngineActionResults.link_issue,
  })
    .annotate(McpSchema.EnabledWhen, actionVisible)
    .annotate(Tool.Readonly, false)
    .annotate(Tool.Destructive, true)
    .annotate(Tool.OpenWorld, true),
  Tool.make("list_issues", {
    ...shared,
    description:
      "List this project's GitHub issues by update time. Use nextCursors for the next page.",
    parameters: EngineActions.list_issues,
    success: EngineActionResults.list_issues,
  })
    .annotate(McpSchema.EnabledWhen, actionVisible)
    .annotate(Tool.Readonly, true)
    .annotate(Tool.Destructive, false)
    .annotate(Tool.OpenWorld, true),
  Tool.make("list_thread_issues", {
    ...shared,
    description: "List GitHub issues linked to this thread.",
    parameters: EngineActions.list_thread_issues,
    success: EngineActionResults.list_thread_issues,
  })
    .annotate(McpSchema.EnabledWhen, actionVisible)
    .annotate(Tool.Readonly, true)
    .annotate(Tool.Destructive, false)
    .annotate(Tool.OpenWorld, true),
  Tool.make("pull_request_create", {
    ...shared,
    description:
      "Push an unprotected feature branch and link its PR. Targets dev when present, otherwise the default branch.",
    parameters: EngineActions.pull_request_create,
    success: EngineActionResults.pull_request_create,
  })
    .annotate(McpSchema.EnabledWhen, actionVisible)
    .annotate(Tool.Readonly, false)
    .annotate(Tool.Destructive, true)
    .annotate(Tool.OpenWorld, true),
  Tool.make("pull_request_list", {
    ...shared,
    description: "List recently updated pull requests in this project.",
    parameters: EngineActions.pull_request_list,
    success: EngineActionResults.pull_request_list,
  })
    .annotate(McpSchema.EnabledWhen, actionVisible)
    .annotate(Tool.Readonly, true)
    .annotate(Tool.Destructive, false)
    .annotate(Tool.OpenWorld, true),
  Tool.make("pull_request_merge", {
    ...shared,
    description:
      "Check a merge request against the expected head. Only the designated human merge operator may merge.",
    parameters: EngineActions.pull_request_merge,
    success: EngineActionResults.pull_request_merge,
  })
    .annotate(McpSchema.EnabledWhen, actionVisible)
    .annotate(Tool.Readonly, false)
    .annotate(Tool.Destructive, true)
    .annotate(Tool.OpenWorld, true),
  Tool.make("pull_request_read", {
    ...shared,
    description:
      "Read this branch's PR or a numbered PR. Include checks, body, threads, comments or diff.",
    parameters: EngineActions.pull_request_read,
    success: EngineActionResults.pull_request_read,
  })
    .annotate(McpSchema.EnabledWhen, actionVisible)
    .annotate(Tool.Readonly, true)
    .annotate(Tool.Destructive, false)
    .annotate(Tool.OpenWorld, true),
  Tool.make("pull_request_respond", {
    ...shared,
    description: "Comment on a PR or reply to, resolve or reopen one of its review threads.",
    parameters: EngineActions.pull_request_respond,
    success: EngineActionResults.pull_request_respond,
  })
    .annotate(McpSchema.EnabledWhen, actionVisible)
    .annotate(Tool.Readonly, false)
    .annotate(Tool.Destructive, true)
    .annotate(Tool.OpenWorld, true),
  Tool.make("pull_request_review", {
    ...shared,
    description:
      "Submit a comment or request changes, optionally on lines. Approvals require independent review outside MCP.",
    parameters: EngineActions.pull_request_review,
    success: EngineActionResults.pull_request_review,
  })
    .annotate(McpSchema.EnabledWhen, actionVisible)
    .annotate(Tool.Readonly, false)
    .annotate(Tool.Destructive, true)
    .annotate(Tool.OpenWorld, true),
  Tool.make("pull_request_update", {
    ...shared,
    description: "Edit title, body, labels or reviewers, close, reopen or change draft status.",
    parameters: EngineActions.pull_request_update,
    success: EngineActionResults.pull_request_update,
  })
    .annotate(McpSchema.EnabledWhen, actionVisible)
    .annotate(Tool.Readonly, false)
    .annotate(Tool.Destructive, true)
    .annotate(Tool.OpenWorld, true),
  Tool.make("read_issue", {
    ...shared,
    description:
      "Read a GitHub issue by key or URL, with recent comments, states and linked pull requests.",
    parameters: EngineActions.read_issue,
    success: EngineActionResults.read_issue,
  })
    .annotate(McpSchema.EnabledWhen, actionVisible)
    .annotate(Tool.Readonly, true)
    .annotate(Tool.Destructive, false)
    .annotate(Tool.OpenWorld, true),
  Tool.make("set_issue_state", {
    ...shared,
    description: "Open or close an issue using a state from read_issue.",
    parameters: EngineActions.set_issue_state,
    success: EngineActionResults.set_issue_state,
  })
    .annotate(McpSchema.EnabledWhen, actionVisible)
    .annotate(Tool.Readonly, false)
    .annotate(Tool.Destructive, true)
    .annotate(Tool.OpenWorld, true),
  Tool.make("engine_mcp_server_update", {
    ...shared,
    description:
      "Disable or restore a trusted MCP server for this thread on subsequent turns. Pass {enabled} or null to disable. No command or endpoint changes.",
    parameters: EngineActions.engine_mcp_server_update,
    success: EngineActionResults.engine_mcp_server_update,
  })
    .annotate(McpSchema.EnabledWhen, actionVisible)
    .annotate(Tool.Readonly, false)
    .annotate(Tool.Destructive, true)
    .annotate(Tool.OpenWorld, false),
  Tool.make("engine_mcp_servers_read", {
    ...shared,
    description: "List this agent's trusted MCP server names and enabled state. Values are hidden.",
    parameters: EngineActions.engine_mcp_servers_read,
    success: EngineActionResults.engine_mcp_servers_read,
  })
    .annotate(McpSchema.EnabledWhen, actionVisible)
    .annotate(Tool.Readonly, true)
    .annotate(Tool.Destructive, false)
    .annotate(Tool.OpenWorld, false),
  Tool.make("unlink_issue", {
    ...shared,
    description: "Remove a thread link without changing the issue.",
    parameters: EngineActions.unlink_issue,
    success: EngineActionResults.unlink_issue,
  })
    .annotate(McpSchema.EnabledWhen, actionVisible)
    .annotate(Tool.Readonly, false)
    .annotate(Tool.Destructive, true)
    .annotate(Tool.OpenWorld, true),
  Tool.make("engine_workflow", {
    ...shared,
    description:
      "Manage this thread's agent team workflows. Start with workflow (team ID), input and idempotencyKey. Read, list, cancel, inspect questions or hooks, and manage store keys. Only people answer Inbox requests.",
    parameters: EngineActions.engine_workflow,
    success: EngineActionResults.engine_workflow,
  })
    .annotate(McpSchema.EnabledWhen, actionVisible)
    .annotate(Tool.Readonly, false)
    .annotate(Tool.Destructive, true)
    .annotate(Tool.OpenWorld, false),
);
