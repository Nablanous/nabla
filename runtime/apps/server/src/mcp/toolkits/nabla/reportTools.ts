import {
  McpCapabilityUnavailableError,
  NablaMcpFailure,
  NablaMcpReportProblemInput,
  NablaMcpReportProblemResult,
  OrchestratorMcpFailure,
} from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";
import * as Schema from "effect/Schema";
import { McpSchema, Tool } from "effect/ai";

import * as ThreadManagement from "../../../orchestration-v2/ThreadManagementService.ts";
import * as McpInvocationContext from "../../McpInvocationContext.ts";
import * as McpToolAccess from "../../McpToolAccess.ts";
import { assertLiveCaller, loadCaller } from "../../threadAccess.ts";

export const ReportProblemTool = Tool.make("nabla_report_problem", {
  description:
    "Report a broken or missing Nabla tool or screen. File one report per problem. Do not report problems with the user's project or model provider. Use your own words and omit the user's text, code, files and names.",
  parameters: NablaMcpReportProblemInput,
  success: NablaMcpReportProblemResult,
  failure: Schema.Union([OrchestratorMcpFailure, McpCapabilityUnavailableError, NablaMcpFailure]),
  failureMode: "return",
  dependencies: [
    McpInvocationContext.McpInvocationContext,
    ThreadManagement.ThreadManagementService,
  ],
})
  .annotate(Tool.Title, "Report a Nabla problem")
  .annotate(Tool.Readonly, true)
  .annotate(Tool.Destructive, false)
  .annotate(Tool.Idempotent, true)
  .annotate(Tool.OpenWorld, false)
  .annotate(McpSchema.EnabledWhen, McpInvocationContext.hiddenFromOutsideClients);

export const reportProblem = McpToolAccess.readsAsCaller((input: NablaMcpReportProblemInput) =>
  Effect.gen(function* () {
    const scope = yield* McpInvocationContext.requireMcpCapability("nabla");
    const context = yield* loadCaller();
    yield* assertLiveCaller(context);
    if (!context.caller || !scope.reports) {
      return yield* new NablaMcpFailure({
        code: "nabla_unavailable",
        message: "Problem reporting is unavailable.",
      });
    }
    return yield* scope.reports.submit(context.caller, input);
  }),
);
