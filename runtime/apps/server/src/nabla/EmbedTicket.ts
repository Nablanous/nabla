import { EMBED_SUBJECT } from "../auth/CiRerunApprovals.ts";
import {
  AuthStandardClientScopes,
  type NablaEmbedTicketRequest,
  type NablaEmbedTicketResponse,
} from "@nabla-engine/contracts";
import { setPairingTokenOnUrl } from "@nabla-engine/shared/remote";
import * as Context from "effect/Context";
import * as Digest from "effect/crypto/Digest";
import * as Mac from "effect/crypto/Mac";
import * as DateTime from "effect/DateTime";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Redacted from "effect/Redacted";
import * as Schema from "effect/Schema";

import * as EnvironmentAuth from "../auth/EnvironmentAuth.ts";
import * as ServerEnvironment from "../environment/ServerEnvironment.ts";
import * as NablaConfig from "./NablaConfig.ts";
import * as NablaRemoteAccess from "./NablaRemoteAccess.ts";

// Long enough for a cold dev web to load and spend it; a leaked URL goes stale quickly.
const EMBED_TICKET_TTL = Duration.minutes(2);
const EMBED_TICKET_LABEL = "Nabla Chat tab";

export class NablaEmbedUnavailableError extends Schema.TaggedError<NablaEmbedUnavailableError>()(
  "NablaEmbedUnavailableError",
  {
    reason: Schema.Literals(["secret_file_unset", "secret_file_unreadable", "secret_file_empty"]),
    cause: Schema.optional(Schema.Defect()),
  },
) {
  override get message(): string {
    switch (this.reason) {
      case "secret_file_unset":
        return "NABLA_EMBED_SECRET_FILE is not set.";
      case "secret_file_unreadable":
        return "The Nabla embed secret file could not be read.";
      case "secret_file_empty":
        return "The Nabla embed secret file is empty.";
    }
  }
}

export class NablaEmbedSecretRejectedError extends Schema.TaggedError<NablaEmbedSecretRejectedError>()(
  "NablaEmbedSecretRejectedError",
  { reason: Schema.Literals(["missing", "mismatch"]) },
) {
  override get message(): string {
    return "The embed secret is missing or does not match.";
  }
}

export class NablaEmbedTicketIssueError extends Schema.TaggedError<NablaEmbedTicketIssueError>()(
  "NablaEmbedTicketIssueError",
  { cause: Schema.Defect() },
) {
  override get message(): string {
    return "The engine could not issue a pairing credential for the Chat tab.";
  }
}

/**
 * Hands Nabla's Chat tab a one-time sign-in to the engine web (interface section 6). It is the
 * grant `nabla-engine pair` mints: standard scopes, never the administrative startup subject. The same
 * secret authenticates the Nabla thread API (interface 6a), which checks it with `verifySecret`.
 */
export class EmbedTicket extends Context.Service<
  EmbedTicket,
  {
    readonly verifySecret: (
      secret: Redacted.Redacted<string> | undefined,
    ) => Effect.Effect<void, NablaEmbedUnavailableError | NablaEmbedSecretRejectedError>;
    readonly issue: (
      secret: Redacted.Redacted<string> | undefined,
      request?: NablaEmbedTicketRequest,
    ) => Effect.Effect<
      NablaEmbedTicketResponse,
      NablaEmbedUnavailableError | NablaEmbedSecretRejectedError | NablaEmbedTicketIssueError
    >;
  }
>()("@nabla-engine/server/nabla/EmbedTicket") {}

// The web's auth gate takes a hash token on any path but `/pair`, strips it and signs in with it.
// A thread opens at `/<environmentId>/<threadId>`, each segment encoded as the web's router does;
// a framed settings page at `/nabla/settings/<page>`, a closed name that needs no encoding; an
// engine's setup page at `/nabla/engines/<instanceId>` or `/nabla/engines/add` (interface 6c).
const embedPath = (credential: string, pathname?: string) => {
  const url = setPairingTokenOnUrl(new URL("http://127.0.0.1/"), credential);
  return `${pathname ?? url.pathname}${url.hash}`;
};

const make = Effect.gen(function* () {
  const config = yield* NablaConfig.NablaConfig;
  const fileSystem = yield* FileSystem.FileSystem;
  const digest = yield* Digest.Digest;
  const environmentAuth = yield* EnvironmentAuth.EnvironmentAuth;
  const environment = yield* ServerEnvironment.ServerEnvironmentIdentity;
  // The server always provides it; a test that builds this service alone has no remote access.
  const remote = yield* Effect.serviceOption(NablaRemoteAccess.NablaRemoteAccess);
  const sha256 = (value: string) => digest.digest(Digest.sha256, new TextEncoder().encode(value));

  const verifySecret: EmbedTicket["Service"]["verifySecret"] = Effect.fn(
    "EmbedTicket.verifySecret",
  )(function* (secret) {
    if (config.embedSecretFile === undefined) {
      return yield* new NablaEmbedUnavailableError({ reason: "secret_file_unset" });
    }
    // Read per request, as Nabla does, so a rotated secret applies at once.
    const expected = (yield* fileSystem
      .readFileString(config.embedSecretFile)
      .pipe(
        Effect.mapError(
          (cause) => new NablaEmbedUnavailableError({ reason: "secret_file_unreadable", cause }),
        ),
      )).trim();
    if (expected.length === 0) {
      return yield* new NablaEmbedUnavailableError({ reason: "secret_file_empty" });
    }
    const presented = secret === undefined ? "" : Redacted.value(secret).trim();
    if (presented.length === 0) {
      return yield* new NablaEmbedSecretRejectedError({ reason: "missing" });
    }
    // Hashing first makes the comparison independent of either length.
    if (!Mac.timingSafeEqual(yield* sha256(presented), yield* sha256(expected))) {
      return yield* new NablaEmbedSecretRejectedError({ reason: "mismatch" });
    }
  });

  const issue: EmbedTicket["Service"]["issue"] = Effect.fn("EmbedTicket.issue")(function* (
    secret,
    request = {},
  ) {
    yield* verifySecret(secret);
    const pathname =
      "page" in request
        ? `/nabla/settings/${request.page}`
        : "engine" in request
          ? `/nabla/engines/${encodeURIComponent(request.engine)}`
          : request.threadId === undefined
            ? undefined
            : `/${encodeURIComponent(yield* environment.getEnvironmentId)}/${encodeURIComponent(request.threadId)}`;
    const issued = yield* environmentAuth
      .createPairingLink({
        scopes: AuthStandardClientScopes,
        ttl: EMBED_TICKET_TTL,
        label: EMBED_TICKET_LABEL,
        subject: EMBED_SUBJECT,
      })
      .pipe(Effect.mapError((cause) => new NablaEmbedTicketIssueError({ cause })));
    // A remote browser may sign in only with this credential (interface 6b).
    if (Option.isSome(remote)) yield* remote.value.remember(issued.credential, issued.expiresAt);
    return {
      path: embedPath(issued.credential, pathname),
      expiresAt: DateTime.formatIso(issued.expiresAt),
    } satisfies NablaEmbedTicketResponse;
  });

  return EmbedTicket.of({ verifySecret, issue });
});

export const layer = Layer.effect(EmbedTicket, make);
