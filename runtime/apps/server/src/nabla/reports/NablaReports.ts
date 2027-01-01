import {
  NablaMcpFailure,
  type NablaMcpReportProblemInput,
  type NablaMcpReportProblemResult,
  type OrchestrationV2ThreadShell,
  type OrchestrationV2TurnItem,
  type NablaReportRequest,
} from "@nabla-engine/contracts";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import { fileBasename } from "@nabla-engine/shared/path";
import * as KeyedLock from "@nabla-engine/shared/KeyedLock";
import * as Cause from "effect/Cause";
import * as Clock from "effect/Clock";
import * as Context from "effect/Context";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Schedule from "effect/Schedule";

import * as ThreadManagement from "../../orchestration-v2/ThreadManagementService.ts";
import * as ProjectService from "../../project/ProjectService.ts";
import * as RepositoryIdentityResolver from "../../project/RepositoryIdentityResolver.ts";
import * as ProviderRegistry from "../../provider/ProviderRegistry.ts";
import * as NablaAgentDirectory from "../NablaAgentDirectory.ts";
import * as NablaConfig from "../NablaConfig.ts";
import * as NablaControlPlane from "../NablaControlPlane.ts";
import * as NablaTaskThreads from "../NablaTaskThreads.ts";
import { messageSources, REPORT_MESSAGE_LIMIT, reportExcerpt } from "./reportExcerpt.ts";
import { cleanReport, fieldSources, reportText } from "./reportText.ts";

type Result = typeof NablaMcpReportProblemResult.Type;
type Report = Result["report"];
type History = { run: string; count: number; seen: Map<string, Report> };
const unavailable = new NablaMcpFailure({
  code: "nabla_unavailable",
  message: "Problem reporting is unavailable.",
});
const off = new NablaMcpFailure({ code: "forbidden", message: "Problem reporting is off." });
const full = new NablaMcpFailure({
  code: "forbidden",
  message: "Too many reports are waiting for the person. Do not report again; continue your work.",
});

function answer(report: Report, duplicate = false): Result {
  const status = {
    waiting: "The person decides on the card.",
    queued: "Nabla will send this report.",
    sent: "Nabla sent this report.",
    not_sent: "Nabla did not send this report.",
  };
  return {
    report,
    next:
      (duplicate ? "Already reported in this chat. " : "") +
      status[report.status] +
      " Continue your work without waiting.",
  };
}

/** Under the engine state folder, one marker file per chat that has read a problem report. */
export const READER_DIRECTORY = "nabla-report-readers";

/** Nabla makes these ask before they act. What another one does in the same mode is up to it. */
const ASKS_FIRST: ReadonlySet<string> = new Set(["antigravity", "claudeAgent", "codex"]);

type Chat = Pick<OrchestrationV2ThreadShell, "id" | "lineage">;

/** Whether a tool call brought a report's text. Every provider writes the tool's name its own way. */
export const isReportRead = (item: OrchestrationV2TurnItem): boolean =>
  item.type === "dynamic_tool" &&
  JSON.stringify([item.toolName, item.input]).includes("nabla_report_read");

export class NablaReports extends Context.Service<
  NablaReports,
  {
    readonly enabled: () => boolean;
    readonly reviewEnabled: () => boolean;
    readonly listingGrant: (group: "report" | "review") => symbol | undefined;
    /**
     * Marks a chat before a report's text goes into it, which may hold an attack. From then on
     * Nabla's tools only read in it (`McpToolAccess`), also after a restart or a change of mode.
     */
    readonly startReading: (
      thread: OrchestrationV2ThreadShell,
    ) => Effect.Effect<void, NablaMcpFailure>;
    /** True for a marked chat, for a fork of one, and when that cannot be told. */
    readonly hasRead: (thread: Chat) => Effect.Effect<boolean>;
    readonly sync: Effect.Effect<void>;
    readonly submit: (
      thread: OrchestrationV2ThreadShell,
      input: NablaMcpReportProblemInput,
    ) => Effect.Effect<Result, NablaMcpFailure>;
  }
>()("@nabla-engine/server/nabla/reports/NablaReports") {}

function problemKey({ area, tool, code, title }: NablaMcpReportProblemInput) {
  return JSON.stringify([area, tool, code, tool || code ? null : title.toLowerCase()]);
}

const make = Effect.gen(function* () {
  const env = yield* HostProcess.Environment;
  const host = {
    user: [
      (yield* HostProcess.Username) ?? "",
      fileBasename(yield* HostProcess.HomeDirectory),
      env.USERNAME ?? "",
    ],
    computer: [yield* HostProcess.Hostname, env.COMPUTERNAME ?? ""],
  };
  const control = yield* NablaControlPlane.NablaControlPlane;
  const agents = yield* NablaAgentDirectory.NablaAgentDirectory;
  const threads = yield* ThreadManagement.ThreadManagementService;
  const projects = yield* ProjectService.ProjectService;
  const repositories = yield* RepositoryIdentityResolver.RepositoryIdentityResolver;
  const providers = yield* ProviderRegistry.ProviderRegistry;
  const clock = yield* Clock.Clock;
  const locks = yield* KeyedLock.make<string>();
  const readers = yield* NablaTaskThreads.makeThreadMarks(READER_DIRECTORY);
  const recent = new Map<string, History>();
  let validUntil = 0;
  let reviewValidUntil = 0;
  let reportingGrant = Symbol();
  let reviewGrant = Symbol();
  const enabled = () => clock.currentTimeMillisUnsafe() < validUntil;
  const reviewEnabled = () => clock.currentTimeMillisUnsafe() < reviewValidUntil;
  const sync = Effect.fn("NablaReports.sync")(function* () {
    const result = yield* control.reportSettings().pipe(Effect.result);
    if (result._tag === "Failure") {
      const error = result.failure;
      if (
        error._tag === "NablaControlPlaneUnreachableError" ||
        (error._tag === "NablaControlPlaneHttpError" && error.status >= 500)
      )
        return;
      validUntil = 0;
      reviewValidUntil = 0;
      return;
    }
    if (!enabled()) reportingGrant = Symbol();
    if (!reviewEnabled()) reviewGrant = Symbol();
    const until = clock.currentTimeMillisUnsafe() + 5 * 60_000;
    validUntil = result.success.reports === "off" ? 0 : until;
    reviewValidUntil = result.success.review === true ? until : 0;
  });

  const startReading = Effect.fn("NablaReports.startReading")(function* (
    thread: OrchestrationV2ThreadShell,
  ) {
    const provider = (yield* providers.getProviders).find(
      (row) => row.instanceId === thread.providerInstanceId,
    );
    if (provider === undefined || !ASKS_FIRST.has(provider.driver))
      return yield* new NablaMcpFailure({
        code: "forbidden",
        message:
          "This agent app may act without asking, so its chats cannot read report text. Delegate only the report id to an approval-required Claude, Codex or Antigravity chat.",
      });
    yield* readers.mark(thread.id).pipe(
      Effect.tapError((error) =>
        Effect.logWarning("Could not mark a chat that is about to read a problem report", {
          threadId: thread.id,
          error: error.message,
        }),
      ),
      Effect.mapError(
        () =>
          new NablaMcpFailure({
            code: "nabla_unavailable",
            message: "The report could not be opened safely. Try again later.",
          }),
      ),
    );
  });

  // A fork carries along what its source has read.
  const hasRead = ({ id, lineage }: Chat): Effect.Effect<boolean> =>
    readers.isMarked(id).pipe(
      Effect.flatMap((marked) => {
        const source = lineage.relationshipToParent === "fork" ? lineage.parentThreadId : null;
        if (marked || source === null) return Effect.succeed(marked);
        return threads.getThreadShell(source).pipe(
          Effect.flatMap((shell) => (shell ? hasRead(shell) : readers.isMarked(source))),
          Effect.orElseSucceed(() => true),
        );
      }),
    );

  const prepare = Effect.fn("NablaReports.prepare")(function* (
    thread: OrchestrationV2ThreadShell,
    input: NablaMcpReportProblemInput,
  ) {
    const project = yield* projects
      .getById(thread.projectId)
      .pipe(Effect.mapError(() => unavailable));
    const directory = yield* agents.snapshot;
    const provider = (yield* providers.getProviders).find(
      (row) => row.instanceId === thread.providerInstanceId,
    );
    if (Option.isNone(project) || !NablaAgentDirectory.hasListed(directory) || !provider)
      return yield* unavailable;
    const { workspaceRoot, title } = project.value;
    const identity =
      (yield* repositories.resolve(workspaceRoot)) ?? project.value.repositoryIdentity;
    const names = {
      ...host,
      remotes: [identity?.locator.remoteUrl ?? "", identity?.origin?.remoteUrl ?? ""],
      project: [
        title,
        fileBasename(workspaceRoot),
        fileBasename(thread.worktreePath ?? ""),
        identity?.owner ?? "",
        identity?.name ?? "",
        ...(identity?.displayName ?? "").split("/"),
        ...(identity?.origin?.displayName ?? "").split("/"),
      ],
      agent: [...directory.agents, ...directory.installed].flatMap((agent) => [
        agent.name,
        agent.agentId,
        agent.instanceId ?? "",
      ]),
    };
    const fields = cleanReport(input, names);
    if (!fields.title || !fields.happened)
      return yield* new NablaMcpFailure({
        code: "invalid_request",
        message: "Describe the problem in the title and happened fields.",
      });
    const origin = {
      by: "agent",
      thread_id: thread.id,
      agent: { provider: provider.driver, model: thread.modelSelection.model },
    } satisfies Partial<NablaReportRequest>;
    return { fields, origin, names };
  });

  const submit = Effect.fn("NablaReports.submit")(function* (
    thread: OrchestrationV2ThreadShell,
    input: NablaMcpReportProblemInput,
  ) {
    if (!enabled()) return yield* off;
    const run = thread.activeRunId;
    if (run === null) return yield* unavailable;
    const { fields, origin, names } = yield* prepare(thread, input);
    const key = problemKey(fields);
    return yield* locks.withLock(
      thread.id,
      Effect.gen(function* () {
        if (!enabled()) return yield* off;
        const history = recent.get(thread.id) ?? { run, count: 0, seen: new Map<string, Report>() };
        const previous = history.seen.get(key);
        if (previous) {
          recent.delete(thread.id);
          recent.set(thread.id, history);
          return answer(previous, true);
        }
        if (history.run === run && history.count >= 3)
          return yield* new NablaMcpFailure({
            code: "invalid_request",
            message: "You can file at most three new reports per turn.",
          });
        const request: NablaReportRequest = yield* threads
          .getTimelinePage(thread.id, {
            beforePosition: Number.POSITIVE_INFINITY,
            limit: REPORT_MESSAGE_LIMIT,
            view: "messages",
          })
          .pipe(
            Effect.map(({ items }) => {
              const messages = items.map(({ item }) => item);
              // A secret labelled in a message also goes from the title, and the other way round.
              const sources = [...fieldSources(input), ...messageSources(messages)];
              const clean = reportText(names, sources);
              const excerpt = reportExcerpt(messages, clean);
              return {
                ...cleanReport(input, names, clean),
                ...origin,
                ...(excerpt && { excerpt }),
              };
            }),
            Effect.catchCause((cause) =>
              Cause.hasInterrupts(cause)
                ? Effect.interrupt
                : Effect.succeed({ ...fields, ...origin }),
            ),
          );
        if (!enabled()) return yield* off;
        const receipt = yield* control.reportProblem(request).pipe(
          Effect.mapError((error) => {
            if (
              error._tag === "NablaControlPlaneHttpError" &&
              (error.status === 409 || error.status === 404)
            ) {
              validUntil = 0;
              return error.status === 409 ? off : unavailable;
            }
            if (error._tag === "NablaControlPlaneHttpError" && error.status === 429) return full;
            return unavailable;
          }),
        );
        const report = { id: receipt.id, status: receipt.status, title: request.title };
        history.seen.set(key, report);
        history.count = history.run === run ? history.count + 1 : 1;
        history.run = run;
        recent.delete(thread.id);
        recent.set(thread.id, history);
        const oldest = recent.keys().next().value;
        if (recent.size > 200 && oldest !== undefined) recent.delete(oldest);
        return answer(report);
      }),
    );
  });

  return NablaReports.of({
    enabled,
    reviewEnabled,
    listingGrant: (group) => {
      if (group === "review") return reviewEnabled() ? reviewGrant : undefined;
      return enabled() ? reportingGrant : undefined;
    },
    startReading,
    hasRead,
    sync: sync(),
    submit,
  });
});

export const layer = Layer.effect(
  NablaReports,
  Effect.gen(function* () {
    const reports = yield* make;
    if ((yield* NablaConfig.NablaConfig).configured) {
      yield* reports.sync.pipe(
        Effect.repeat(Schedule.spaced(Duration.minutes(1))),
        Effect.forkScoped,
      );
    }
    return reports;
  }),
);
