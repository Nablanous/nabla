import { X_NABLA_RUNTIME_REMOTE_HEADER } from "@nabla-engine/shared/runtimeBasePath";
import type { NablaRemoteAccessMode } from "@nabla-engine/shared/nablaRemoteAccess";
import {
  AuthAccessWriteScope,
  AuthSourceControlWriteScope,
  type AuthCiRerunRequest,
  type AuthCiRerunDecision,
  type AuthEnvironmentScope,
} from "@nabla-engine/contracts";
import * as DateTime from "effect/DateTime";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";

export const EMBED_SUBJECT = "nabla-embed";

export interface CiRerunOrigin {
  readonly mode: NablaRemoteAccessMode | undefined;
  readonly headers: Readonly<Record<string, string | undefined>>;
}

// 일반 페어링, 외부 앱, CLI, 중계 세션은 전체 권한이 있더라도 승인자가 될 수 없다.
export function canDecideCiRerun(
  session: {
    readonly method: string;
    readonly subject: string;
    readonly scopes: Iterable<AuthEnvironmentScope>;
  },
  origin: CiRerunOrigin | undefined,
) {
  const scopes = new Set(session.scopes);
  return (
    // /api/runtime의 원격 Chat도 엔진에는 루프백으로 도착한다. 프록시가 붙인 원격 표지를 별도로 본다.
    origin?.mode === "direct_local" &&
    origin.headers[X_NABLA_RUNTIME_REMOTE_HEADER] === undefined &&
    session.method === "browser-session-cookie" &&
    (session.subject === "desktop-bootstrap" || session.subject === EMBED_SUBJECT) &&
    scopes.has(AuthAccessWriteScope) &&
    scopes.has(AuthSourceControlWriteScope)
  );
}

// 이 서버의 대기 중 호출에만 연결한다. 승인 여부를 저장하거나 다음 호출에 재사용하지 않는다.
export function makeCiRerunApprovals(notify: Effect.Effect<void>) {
  const pending = new Map<
    string,
    { request: AuthCiRerunRequest; decision: Deferred.Deferred<boolean> }
  >();
  const request = Effect.fn("CiRerunApprovals.request")(function* (
    target: Omit<AuthCiRerunRequest, "expiresAt">,
  ) {
    const decision = yield* Deferred.make<boolean>();
    const now = yield* DateTime.now;
    const entry = {
      request: { ...target, expiresAt: DateTime.add(now, { minutes: 2 }) },
      decision,
    };
    return yield* Effect.acquireUseRelease(
      Effect.sync(() => {
        if (pending.has(target.id)) return "duplicate" as const;
        if (pending.size >= 8) return "full" as const;
        pending.set(target.id, entry);
        return "queued" as const;
      }),
      (status) =>
        status === "queued"
          ? notify.pipe(
              Effect.andThen(Deferred.await(decision)),
              Effect.map((approved) => (approved ? ("approved" as const) : ("declined" as const))),
              Effect.timeoutOrElse({
                duration: "2 minutes",
                orElse: () => Effect.succeed("expired" as const),
              }),
            )
          : Effect.succeed(status),
      () =>
        Effect.suspend(() => {
          if (pending.get(target.id) !== entry) return Effect.void;
          pending.delete(target.id);
          return notify;
        }),
    );
  });
  const decide = Effect.fn("CiRerunApprovals.decide")(function* (input: AuthCiRerunDecision) {
    const now = yield* DateTime.now;
    const entry = pending.get(input.id);
    if (!entry || entry.request.expiresAt.epochMilliseconds <= now.epochMilliseconds) return false;
    return yield* Deferred.succeed(entry.decision, input.approve);
  });
  return {
    request,
    decide,
    list: Effect.sync(() => Array.from(pending.values(), (e) => e.request)),
  };
}
