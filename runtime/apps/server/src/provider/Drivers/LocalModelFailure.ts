/**
 * What a chat on a local model says when it can't answer. `WireProjection` sends these
 * as they are; a model server's own words stay in the engine's log.
 */
export const LOCAL_MODEL_REASONS = {
  notRunning: "This model isn't running. Start it, then send the message again.",
  cutOff: "The model stopped before it finished. Send the message again.",
  busy: "Model is busy. Try again.",
  outOfMemory: "There isn't enough memory for this model. Close other apps and try again.",
  chatTooLong: "Conversation is too long. Start a new thread.",
  messageTooLong: "This message is too long for this model. Send a shorter one.",
  connectedApps: "This agent has connected apps, which a local model can't use.",
  toolsUnsupported: "This agent has tools, which its model can't use.",
  toolsNotReady: "This agent's tools aren't ready. Send the message again.",
  setupGone: "This agent's setup is no longer loaded. Send the message again.",
} as const;

const TOO_LONG =
  /\bcontext (?:size|length|window)\b|\bmaximum model length\b|\bprompt (?:is )?too long\b/iu;
const NO_MEMORY =
  /\bout of memory\b|\bmore (?:system )?memory\b|\bnot enough memory\b|\binsufficient (?:system )?(?:memory|resources)\b|\b(?:failed|unable) to allocate\b/iu;

/**
 * Why a model server didn't answer, or undefined when its error doesn't tell. A chat is cut to the
 * model's `contextLength`, so one that is still too long is so by its last message alone.
 */
export function localModelFailureReason(
  error: unknown,
  contextLength: number | undefined,
): string | undefined {
  if (!(error instanceof Error)) return undefined;
  const { message, name } = error;
  // fetch's own words for a server that is not there, and for one that went away while answering.
  if (name === "TypeError" && message === "fetch failed") return LOCAL_MODEL_REASONS.notRunning;
  if (name === "TypeError" && message === "terminated") return LOCAL_MODEL_REASONS.cutOff;
  if (TOO_LONG.test(message)) {
    return contextLength === undefined
      ? LOCAL_MODEL_REASONS.chatTooLong
      : LOCAL_MODEL_REASONS.messageTooLong;
  }
  if (NO_MEMORY.test(message)) return LOCAL_MODEL_REASONS.outOfMemory;
  return message.startsWith("Local model server returned HTTP 429")
    ? LOCAL_MODEL_REASONS.busy
    : undefined;
}
