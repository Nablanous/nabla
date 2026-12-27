import { OrchestratorToolkit } from "./toolkits/orchestrator/tools.ts";
import { ThreadToolkit } from "./toolkits/thread/tools.ts";
import { ToolSearchToolkit } from "./toolkits/toolSearch/tools.ts";
import { ProjectToolkit } from "./toolkits/project/tools.ts";
import { WorktreeToolkit } from "./toolkits/worktree/tools.ts";
import { AttachmentToolkit } from "./toolkits/attachment/tools.ts";
import { PullRequestsToolkit } from "./toolkits/pullRequests/tools.ts";
import { EnvironmentToolkit } from "./toolkits/environment/tools.ts";
import { ThemeToolkit } from "./toolkits/theme/tools.ts";
import { MessageToolkit } from "./toolkits/message/tools.ts";
import { PreviewStandardToolkit, PreviewSnapshotToolkit } from "./toolkits/preview/tools.ts";
import { PreviewControlsToolkit } from "./toolkits/previewControls/tools.ts";
import { HtmlPreviewToolkit, HtmlRenderToolkit } from "./toolkits/html/tools.ts";
import { DeviceStandardToolkit, DeviceScreenshotToolkit } from "./toolkits/device/tools.ts";
import { BrowserToolkit } from "./toolkits/nabla/browserTools.ts";
import { ComputerToolkit } from "./toolkits/nabla/computerTools.ts";
import { NablaToolkit } from "./toolkits/nabla/tools.ts";

// 과거 타임라인 표시용 이름을 승인하지 않는다. 별도 권한을 요구하는 ActionToolkit은 제외한다.
export const claudeAllowedTools = [
  OrchestratorToolkit,
  ThreadToolkit,
  ToolSearchToolkit,
  ProjectToolkit,
  WorktreeToolkit,
  AttachmentToolkit,
  PullRequestsToolkit,
  EnvironmentToolkit,
  ThemeToolkit,
  MessageToolkit,
  PreviewStandardToolkit,
  PreviewSnapshotToolkit,
  PreviewControlsToolkit,
  HtmlPreviewToolkit,
  HtmlRenderToolkit,
  DeviceStandardToolkit,
  DeviceScreenshotToolkit,
  BrowserToolkit,
  ComputerToolkit,
  NablaToolkit,
].flatMap((toolkit) => Object.keys(toolkit.tools).map((name) => "mcp__nabla-engine__" + name));
