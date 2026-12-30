import type { OrchestrationV2ProviderFailure } from "@nabla-engine/contracts";

const safetyMessage = (provider: string) =>
  `${provider} stopped this reply for safety. Another agent can continue.`;

export const SAFETY_STOP_MESSAGES = {
  openai: safetyMessage("OpenAI"),
  anthropic: safetyMessage("Anthropic"),
  google: safetyMessage("Google"),
  unknown: safetyMessage("The provider"),
};

/** Preserve the native code and the failure class understood by older clients. */
export function providerSafetyStop(
  code: string | null | undefined,
  source?: { readonly agent?: string; readonly message?: string | null },
): (OrchestrationV2ProviderFailure & { readonly code: string }) | undefined {
  let message: string;
  switch (code) {
    case "cyberPolicy":
    case "bioPolicy":
    case "misalignmentPolicyViolation":
      message = SAFETY_STOP_MESSAGES.openai;
      break;
    case "model_refusal_no_fallback":
      message = SAFETY_STOP_MESSAGES.anthropic;
      break;
    case "refusal":
      message =
        source?.agent === "antigravity" ||
        source?.agent === "gemini" ||
        source?.message === SAFETY_STOP_MESSAGES.google
          ? SAFETY_STOP_MESSAGES.google
          : SAFETY_STOP_MESSAGES.unknown;
      break;
    default:
      return undefined;
  }
  return { class: "provider_error", code, message, retryable: false };
}
