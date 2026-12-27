import * as SecureRandom from "effect/crypto/SecureRandom";
import { EnvironmentAuth } from "../../../auth/EnvironmentAuth.ts";
import {
  type EngineActionInput,
  OrchestratorMcpFailure,
  PositiveInt,
} from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";
import * as S from "effect/Schema";
import { api, cli, denied, invalid, resolvePR, type Thread, type Check } from "./github.ts";

const Job = S.Struct({
  id: PositiveInt,
  name: S.String,
  html_url: S.String,
  head_sha: S.String,
  conclusion: S.NullOr(S.String),
});
const jobs = Effect.fn("EngineActions.jobs")(function* (
  input: EngineActionInput<"ci_rerun">,
  thread: Thread,
) {
  const { result } = yield* resolvePR(thread, input);
  const path = "repos/" + result.repository;
  const { head } = yield* api(
    path + "/pulls/" + result.number,
    S.Struct({ head: S.Struct({ sha: S.String.check(S.isPattern(/^[0-9a-f]{40}$/u)) }) }),
  );
  const { check_runs } = yield* api(
    path + "/commits/" + head.sha + "/check-runs?per_page=100",
    S.Struct({
      check_runs: S.Array(
        S.Struct({ name: S.String, html_url: S.NullOr(S.String), conclusion: S.NullOr(S.String) }),
      ),
    }),
  );
  const selected = check_runs.filter((c) =>
    input.check
      ? c.name === input.check
      : ["failure", "cancelled", "timed_out", "action_required"].includes(c.conclusion ?? ""),
  );
  if (input.check && !selected.length) return yield* invalid("No such check on this head.");
  if (selected.length > 10)
    return yield* invalid("More than ten checks. Specify one check by name.");
  const checks = yield* Effect.forEach(selected, (c) =>
    Effect.gen(function* () {
      const match =
        /^https:\/\/github\.com\/([^/]+\/[^/]+)\/actions\/runs\/[1-9]\d*\/job\/([1-9]\d*)$/iu.exec(
          c.html_url ?? "",
        );
      const base = { name: c.name, url: c.html_url };
      if (!match || match[1]?.toLowerCase() !== result.repository.toLowerCase())
        return { ...base, id: null };
      const job = yield* api(path + "/actions/jobs/" + match[2], Job);
      return {
        ...base,
        id:
          job.head_sha === head.sha &&
          String(job.id) === match[2] &&
          job.name === c.name &&
          job.html_url === c.html_url
            ? job.id
            : null,
      };
    }),
  );
  return { result, checks, headSha: head.sha };
});
export const logs = Effect.fn("EngineActions.logs")(function* (
  input: EngineActionInput<"ci_logs">,
  thread: Thread,
) {
  const { result, checks } = yield* jobs(input, thread);
  const tail = input.tailLines ?? 200;
  return {
    ...result,
    checks: yield* Effect.forEach(checks, ({ name, url, id }) =>
      Effect.gen(function* () {
        if (!id)
          return {
            name,
            url,
            detail: "No verified GitHub Actions job.",
            log: null,
            truncated: false,
          };
        const raw = yield* cli("gh", [
          "run",
          "view",
          "--repo",
          "github.com/" + result.repository,
          "--job",
          String(id),
          "--log",
        ]).pipe(Effect.orElseSucceed(() => null));
        if (raw === null)
          return {
            name,
            url,
            log: null,
            truncated: false,
            detail: "Log unavailable or too large.",
          };
        const lines = raw.trimEnd().split(/\r?\n/u);
        const log = lines.slice(-tail).join("\n");
        return {
          name,
          url,
          detail: null,
          log: log.slice(-32000),
          truncated: lines.length > tail || log.length > 32000,
        };
      }),
    ),
  };
});

export const rerun = Effect.fn("EngineActions.rerun")(function* (
  input: EngineActionInput<"ci_rerun">,
  thread: Thread,
  check: Check,
) {
  const { result, checks, headSha } = yield* jobs(input, thread);
  const verified = checks.flatMap(({ id, name }) => (id === null ? [] : [{ id, name }]));
  if (verified.length > 0) {
    if (new Set(verified.map((job) => job.id)).size !== verified.length)
      return yield* denied("The host returned duplicate job IDs.");
    yield* check;
    const auth = yield* EnvironmentAuth;
    const random = yield* SecureRandom.SecureRandom;
    // 공급자 권한 모드와 별개로 한 번의 호출에 대해 이 PC 소유자가 승인한 작업만 보낸다.
    const decision = yield* (yield* auth.ciRerunApprovals()).request({
      id: yield* random.uuidV4().pipe(Effect.orDie),
      repository: result.repository,
      number: result.number,
      headSha,
      jobs: verified,
    });
    if (decision === "full" || decision === "duplicate")
      return yield* new OrchestratorMcpFailure({
        code: "orchestration_error",
        message:
          decision === "full"
            ? "The CI rerun approval queue is full. Try again later."
            : "A rerun request with this ID is already pending.",
      });
    if (decision === "expired") return yield* denied("The CI rerun approval request expired.");
    if (decision !== "approved") return yield* denied("The owner declined this CI rerun.");
    yield* check;
    const current = yield* jobs(input, thread);
    if (
      current.result.repository !== result.repository ||
      current.result.number !== result.number ||
      current.headSha !== headSha ||
      !verified.every((job) => current.checks.some((c) => c.id === job.id && c.name === job.name))
    )
      return yield* denied(
        "The pull request or jobs changed during approval. Request a new rerun.",
      );
  }
  return {
    ...result,
    checks: yield* Effect.forEach(checks, ({ name, url, id }) =>
      Effect.gen(function* () {
        if (!id) return { name, url, rerun: false, detail: "No verified GitHub Actions job." };
        yield* check;
        const rerun = yield* cli("gh", [
          "api",
          "--hostname",
          "github.com",
          "--method",
          "POST",
          "repos/" + result.repository + "/actions/jobs/" + id + "/rerun",
        ]).pipe(
          Effect.as(true),
          Effect.orElseSucceed(() => false),
        );
        return { name, url, rerun, detail: rerun ? null : "The host refused the rerun." };
      }),
    ),
  };
});
