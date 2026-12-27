import { threadAction, toLayer } from "../../McpToolAccess.ts";
import * as PR from "./pullRequests.ts";
import * as Issue from "./issues.ts";
import * as CI from "./ci.ts";
import { config } from "./config.ts";
import { workflow } from "./workflow.ts";
import { ActionToolkit } from "./tools.ts";

export const layer = toLayer(ActionToolkit, {
  ci_logs: threadAction("ci_logs", CI.logs),
  ci_rerun: threadAction("ci_rerun", CI.rerun),
  comment_on_issue: threadAction("comment_on_issue", Issue.comment),
  create_issue: threadAction("create_issue", Issue.create),
  link_issue: threadAction("link_issue", Issue.link),
  list_issues: threadAction("list_issues", Issue.list),
  list_thread_issues: threadAction("list_thread_issues", Issue.linked),
  pull_request_create: threadAction("pull_request_create", PR.create),
  pull_request_list: threadAction("pull_request_list", PR.list),
  pull_request_merge: threadAction("pull_request_merge", PR.merge),
  pull_request_read: threadAction("pull_request_read", PR.read),
  pull_request_respond: threadAction("pull_request_respond", PR.respond),
  pull_request_review: threadAction("pull_request_review", PR.review),
  pull_request_update: threadAction("pull_request_update", PR.update),
  read_issue: threadAction("read_issue", Issue.read),
  set_issue_state: threadAction("set_issue_state", Issue.setState),
  engine_mcp_server_update: threadAction("engine_mcp_server_update", config),
  engine_mcp_servers_read: threadAction("engine_mcp_servers_read", config),
  unlink_issue: threadAction("unlink_issue", Issue.unlink),
  engine_workflow: threadAction("engine_workflow", workflow),
});
