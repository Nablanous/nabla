import { OrchestratorMcpFailure, type OrchestrationV2ThreadShell } from "@nabla-engine/contracts";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import * as Effect from "effect/Effect";
import * as Option from "effect/Option";
import * as S from "effect/Schema";
import { ProjectService } from "../../../project/ProjectService.ts";
import { ProcessRunner } from "../../../processRunner.ts";
import type { readCaller } from "../../threadAccess.ts";

export type Check = Effect.Effect<
  void,
  OrchestratorMcpFailure,
  Effect.Services<ReturnType<typeof readCaller>>
>;
export type Thread = OrchestrationV2ThreadShell;
export const invalid = (message: string) =>
  new OrchestratorMcpFailure({ code: "invalid_request", message });
export const denied = (message: string) =>
  new OrchestratorMcpFailure({ code: "capability_denied", message });
export const unavailable = () =>
  new OrchestratorMcpFailure({
    code: "orchestration_error",
    message: "The project host could not complete this operation. Check access and the target.",
  });
export const host = "github.com";

export function repositoryOf(remote: string) {
  const match =
    /^(?:https:\/\/github\.com\/|git@github\.com:|ssh:\/\/git@github\.com\/)([A-Za-z0-9][A-Za-z0-9-]{0,38}\/[A-Za-z0-9_.-]{1,100}?)(?:\.git)?\/?$/iu.exec(
      remote,
    );
  const repo = match?.[1];
  return repo && !/\/\.{1,2}$/u.test(repo) ? repo : undefined;
}

export const checkout = Effect.fn("EngineActions.checkout")(function* (
  thread: Thread,
  input: {
    readonly repository?: string | undefined;
    readonly scope?: string | undefined;
    readonly projectId?: string | undefined;
    readonly threadId?: string | undefined;
  },
) {
  if (
    (input.projectId !== undefined && input.projectId !== thread.projectId) ||
    (input.threadId !== undefined && input.threadId !== thread.id)
  )
    return yield* denied("Use the calling thread and its project.");
  const projects = yield* ProjectService;
  const project = yield* projects
    .getShell(thread.projectId)
    .pipe(Effect.mapError(unavailable), Effect.map(Option.getOrUndefined));
  const identity = project?.repositoryIdentity;
  const repository = identity && repositoryOf(identity.locator.remoteUrl);
  if (!repository || !project || project.archivedAt)
    return yield* invalid("This thread needs an active GitHub.com project.");
  if (
    [input.repository, input.scope].some(
      (value) => value !== undefined && value.toLowerCase() !== repository.toLowerCase(),
    )
  )
    return yield* denied("Use this project's repository.");
  return {
    repository,
    projectId: thread.projectId,
    cwd: thread.worktreePath ?? project.workspaceRoot,
  };
});

// 거부 목록은 새 공급자의 환경 키를 놓친다. 실행에 필요한 경로만 자식에 넘긴다.
export function cliEnvironment(parent: NodeJS.ProcessEnv): NodeJS.ProcessEnv {
  const env: NodeJS.ProcessEnv = {
    GH_PROMPT_DISABLED: "1",
    GIT_TERMINAL_PROMPT: "0",
    GIT_ALLOW_PROTOCOL: "https",
    GH_HOST: host,
  };
  for (const key of [
    "PATH",
    "SystemRoot",
    "HOME",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "TEMP",
    "TMP",
    "ProgramFiles",
    "LANG",
    "XDG_CONFIG_HOME",
    "XDG_RUNTIME_DIR",
    "DBUS_SESSION_BUS_ADDRESS",
  ]) {
    const value = parent[key];
    if (value !== undefined) env[key] = value;
  }
  return env;
}
export const cli = Effect.fn("EngineActions.cli")(function* (
  command: "gh" | "git",
  args: ReadonlyArray<string>,
  cwd?: string | undefined,
  stdin?: string | undefined,
) {
  const runner = yield* ProcessRunner;
  const result = yield* runner
    .run({
      command: (yield* HostProcess.Platform) === "win32" ? command + ".exe" : command,
      env: cliEnvironment(yield* HostProcess.Environment),
      extendEnv: false,
      args,
      cwd,
      stdin,
      timeout: "45 seconds",
      maxOutputBytes: 4 * 1024 * 1024,
    })
    .pipe(Effect.mapError(unavailable));
  if (result.code !== 0 || result.timedOut || result.stdoutTruncated) return yield* unavailable();
  return result.stdout;
});

// 호스트와 API 경로는 서버가 정한다. 사용자의 자유 형식 문자열은 JSON 본문으로만 넘긴다.
export const encode = (data: unknown) =>
  S.encodeEffect(S.fromJsonString(S.Unknown))(data).pipe(
    Effect.mapError(() => invalid("Expected JSON data.")),
  );
export const api = Effect.fn("EngineActions.api")(function* <A>(
  path: string,
  schema: S.Codec<A, unknown>,
  method: "GET" | "POST" | "PATCH" = "GET",
  data?: unknown,
) {
  const result = yield* cli(
    "gh",
    [
      "api",
      "--hostname",
      host,
      "--method",
      method,
      path,
      ...(data === undefined ? [] : ["--input", "-"]),
    ],
    undefined,
    data === undefined ? undefined : yield* encode(data),
  );
  return yield* S.decodeEffect(S.fromJsonString(schema))(result).pipe(Effect.mapError(unavailable));
});

export const branchName = (value: string) =>
  /^[a-z0-9_][a-z0-9_./-]{0,199}$/iu.test(value) &&
  !/(?:\.\.|\/\.|\/\/|\.lock$|[./]$)/iu.test(value);
export const branchPR = Effect.fn("EngineActions.branchPR")(function* (
  repository: string,
  branch: string | null,
) {
  if (!branch || !branchName(branch))
    return yield* invalid("A named branch or PR number is required.");
  const head = repository.split("/")[0] + ":" + branch;
  const entries = yield* api(
    "repos/" + repository + "/pulls?state=open&head=" + encodeURIComponent(head),
    S.Array(
      S.Struct({
        number: S.Int,
        head: S.Struct({ ref: S.String, repo: S.NullOr(S.Struct({ full_name: S.String })) }),
      }),
    ),
  );
  return entries.find(
    ({ head }) =>
      head.ref === branch && head.repo?.full_name.toLowerCase() === repository.toLowerCase(),
  )?.number;
});
export function identity(repository: string, number: number) {
  return { host, repository, number, url: "https://github.com/" + repository + "/pull/" + number };
}

export const resolvePR = Effect.fn("EngineActions.resolvePR")(function* (
  thread: Thread,
  input: { readonly repository?: string | undefined; readonly number?: number | undefined },
) {
  const { repository, projectId } = yield* checkout(thread, input);
  const number = input.number ?? (yield* branchPR(repository, thread.branch));
  if (!number || !Number.isSafeInteger(number) || number < 1)
    return yield* invalid("No matching pull request. Pass its number.");
  return { ref: { repository, projectId, host, number }, result: identity(repository, number) };
});
