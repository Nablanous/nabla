import { CloudSpeechError, type CloudSpeechProvider } from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";

import * as CloudSpeech from "../speech/CloudSpeech.ts";

/**
 * Cloud transcription is metered API use, which Nabla's cost door refuses, so the fork never
 * uploads audio, lists cloud models or stores keys. Local transcription is unaffected.
 */
export const layer = Layer.succeed(
  CloudSpeech.CloudSpeech,
  CloudSpeech.CloudSpeech.of({
    configured: Effect.succeed({ openai: false, xai: false, openrouter: false }),
    models: Effect.fail(new CloudSpeechError({ provider: "openrouter", reason: "unavailable" })),
    setKey: Effect.fn("DisabledCloudSpeech.setKey")(function* () {}),
    transcribe: Effect.fn("DisabledCloudSpeech.transcribe")(function* (
      provider: CloudSpeechProvider,
    ) {
      return yield* new CloudSpeechError({ provider, reason: "unavailable" });
    }),
  }),
);
