import {
  ServerNpmReleaseError,
  ServerNpmReleaseInput,
  type ServerNpmRelease,
} from "@nabla-engine/contracts";
import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";

export class NpmRelease extends Context.Service<
  NpmRelease,
  {
    readonly get: (
      input: ServerNpmReleaseInput,
    ) => Effect.Effect<ServerNpmRelease | null, ServerNpmReleaseError>;
  }
>()("@nabla-engine/server/cloud/npmRelease") {}

const NPM_RELEASE_DISABLED_REASON =
  "npm release lookups are off in the Nabla chat engine. Update the chat engine through the Nabla app.";

export const make = () =>
  Effect.succeed(
    NpmRelease.of({
      get: Effect.fn("NpmRelease.get")(() =>
        Effect.fail(new ServerNpmReleaseError({ reason: NPM_RELEASE_DISABLED_REASON })),
      ),
    }),
  );

export const layer = Layer.effect(NpmRelease, make());
