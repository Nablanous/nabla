import type {
  ModelSelection,
  ProjectId,
  ProviderInstanceId,
  ServerProvider,
  ServerSettings,
  ServerSettingsError,
  TextGenerationError,
} from "@nabla-engine/contracts";
import {
  isProviderAvailable,
  isProviderTextGenerationCapable,
  resolveProjectProviderInstanceEnabled,
} from "@nabla-engine/contracts";
import { fallbackTextGenerationModelSelection } from "@nabla-engine/shared/serverSettings";
import { exhaustedUsageWindow } from "@nabla-engine/shared/usageLimits";
import * as Cause from "effect/Cause";
import * as Effect from "effect/Effect";
import * as Result from "effect/Result";

import { ownOpenCodeModel } from "./localWords.ts";

const MAX_FALLBACK_ATTEMPTS = 2;

export interface TextGenerationFallbackInput<A> {
  readonly operation: string;
  readonly selection: ModelSelection;
  readonly local: boolean;
  readonly snapshots: ReadonlyArray<ServerProvider>;
  readonly now: number;
  readonly projectId: ProjectId | null | undefined;
  readonly chatModelSelection: ModelSelection | undefined;
  readonly getSettings: Effect.Effect<ServerSettings, ServerSettingsError>;
  readonly admit: (selection: ModelSelection) => Effect.Effect<void, TextGenerationError>;
  readonly run: (selection: ModelSelection) => Effect.Effect<A, TextGenerationError>;
}

// For a wrapper that writes a provider's error anew: a timeout keeps its mark, so that a provider that
// kept us waiting is not taken for one that refused. Any other cause stays out.
export const timeoutCause = (error: { readonly cause?: unknown }) =>
  Cause.isTimeoutError(error.cause) ? { cause: error.cause } : {};

// Retries a failed provider call along the existing fallback order so a refused account does not
// block titles or git copy while other providers are ready.
export const withTextGenerationFallback = Effect.fn("TextGeneration.withFallback")(function* <A>(
  input: TextGenerationFallbackInput<A>,
) {
  const initial = yield* Effect.result(input.run(input.selection));
  if (Result.isSuccess(initial)) {
    return initial.success;
  }

  const firstError = initial.failure;
  if (
    input.local ||
    input.operation === "generateReviewGuide" ||
    Cause.isTimeoutError(firstError.cause)
  ) {
    return yield* firstError;
  }

  const settingsResult = yield* Effect.result(input.getSettings);
  if (Result.isFailure(settingsResult)) {
    return yield* firstError;
  }
  const settings = settingsResult.success;

  const tried = new Set<ProviderInstanceId>([input.selection.instanceId]);
  let failedInstanceId = input.selection.instanceId;
  let fallbackAttempts = 0;

  while (fallbackAttempts < MAX_FALLBACK_ATTEMPTS) {
    const picked = fallbackTextGenerationModelSelection(
      settings.providerInstances,
      (instanceId, _driver, model) => {
        const provider = input.snapshots.find((candidate) => candidate.instanceId === instanceId);
        return (
          !tried.has(instanceId) &&
          provider?.enabled === true &&
          resolveProjectProviderInstanceEnabled(settings, input.projectId ?? null, instanceId) &&
          provider.installed &&
          provider.auth.status !== "unauthenticated" &&
          provider.status !== "error" &&
          isProviderAvailable(provider) &&
          isProviderTextGenerationCapable(provider) &&
          !exhaustedUsageWindow(provider, input.now, model)
        );
      },
      { defaultModelSelection: settings.defaultModelSelection },
    );
    if (picked === null) {
      return yield* firstError;
    }
    tried.add(picked.instanceId);

    const candidate = ownOpenCodeModel(
      picked,
      input.snapshots.find((provider) => provider.instanceId === picked.instanceId)?.driver,
      input.chatModelSelection,
    );
    const admitted = yield* Effect.result(input.admit(candidate));
    if (Result.isFailure(admitted)) {
      continue;
    }

    yield* Effect.logWarning("Text generation failed; trying next provider", {
      operation: input.operation,
      failedInstanceId,
      nextInstanceId: candidate.instanceId,
    });

    fallbackAttempts += 1;
    const attempt = yield* Effect.result(input.run(candidate));
    if (Result.isSuccess(attempt)) {
      return attempt.success;
    }
    if (Cause.isTimeoutError(attempt.failure.cause)) {
      return yield* firstError;
    }
    failedInstanceId = candidate.instanceId;
  }

  return yield* firstError;
});
