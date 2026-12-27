import * as Schema from "effect/Schema";

/** Turn failure codes. The engine flavor classifies failures on these strings, so they are wire values. */
export const NablaErrorCode = {
  modelChannelUnavailable: "nabla.model_channel_unavailable",
  devChannelConflict: "nabla.dev_channel_conflict",
  endpointUnreachable: "nabla.endpoint_unreachable",
  modelNotFound: "nabla.model_not_found",
  contextOverflow: "nabla.context_overflow",
  modelStreamMalformed: "nabla.model_stream_malformed",
  modelStreamIncomplete: "nabla.model_stream_incomplete",
  toolArgsInvalid: "nabla.tool_args_invalid",
  toolRoundLimit: "nabla.tool_round_limit",
  mcpServerFailed: "nabla.mcp_server_failed",
  outputLimit: "nabla.output_limit",
  unexpectedFinish: "nabla.unexpected_finish",
  emptyResponse: "nabla.empty_response",
  modelStreamStalled: "nabla.model_stream_stalled",
  toolRepetition: "nabla.tool_repetition",
} as const;

const NablaErrorCodeSchema = Schema.Literals(Object.values(NablaErrorCode));
export type NablaErrorCode = typeof NablaErrorCodeSchema.Type;

export const isNablaErrorCode = Schema.is(NablaErrorCodeSchema);

const DEFAULT_MESSAGES: Record<NablaErrorCode, string> = {
  "nabla.model_channel_unavailable":
    "No model channel is available: the host did not offer one and no dev model is configured.",
  "nabla.dev_channel_conflict":
    "The host offers a model channel, but the agent was started with dev model flags. Remove them so model calls go through the host.",
  "nabla.endpoint_unreachable": "The model endpoint could not be reached.",
  "nabla.model_not_found": "The model endpoint does not serve the requested model.",
  "nabla.context_overflow": "The conversation no longer fits the model's context window.",
  "nabla.model_stream_malformed": "The model stream contained a chunk the agent could not read.",
  "nabla.model_stream_incomplete":
    "The model stream ended before the server marked the reply complete, so nothing in it ran.",
  "nabla.tool_args_invalid": "The model sent invalid tool arguments twice in a row.",
  "nabla.tool_round_limit": "The turn reached its tool round limit.",
  "nabla.mcp_server_failed": "An MCP tool server failed while running a tool.",
  "nabla.output_limit":
    "The model reached its output token limit before its reply was complete, so no tool call in it ran.",
  "nabla.unexpected_finish":
    "The model's reply ended for a reason the agent does not accept, so no tool call in it ran.",
  "nabla.empty_response": "The model ended its reply without any text or tool call.",
  "nabla.model_stream_stalled": "The model stream stopped sending data before the reply ended.",
  "nabla.tool_repetition": "The model repeated the same failing tool call three times in a row.",
};

const MAX_HOST_MESSAGE_LENGTH = 500;

/** Caps text the user reads (an error, a notice, a tool failure) at 500 characters, ellipsis included. */
export const boundMessage = (text: string, limit: number = MAX_HOST_MESSAGE_LENGTH): string =>
  text.length <= limit ? text : limit <= 0 ? "" : `${text.slice(0, limit - 1)}…`;

/** Ends a turn with `stopReason: "error"`. Attributes stay bounded; raw payloads live only in `cause`. */
export class TurnFailure extends Schema.TaggedError<TurnFailure>()("TurnFailure", {
  code: NablaErrorCodeSchema,
  retryable: Schema.Boolean,
  status: Schema.optionalKey(Schema.Number),
  tool: Schema.optionalKey(Schema.String),
  hostMessage: Schema.optionalKey(Schema.String),
  cause: Schema.optionalKey(Schema.Defect()),
}) {
  override get message(): string {
    const base = this.hostMessage ?? DEFAULT_MESSAGES[this.code];
    const details = [
      ...(this.status === undefined ? [] : [`HTTP ${this.status}`]),
      ...(this.tool === undefined ? [] : [`tool ${this.tool}`]),
    ];
    // The cap holds for the whole text; the base gives way first, so the details stay readable.
    const tail = details.length === 0 ? "" : ` (${details.join(", ")})`;
    return boundMessage(`${boundMessage(base, MAX_HOST_MESSAGE_LENGTH - tail.length)}${tail}`);
  }

  /** Text from the host or an endpoint, capped at 500 characters before it reaches the UI. */
  static boundHostMessage(message: string | undefined): string | undefined {
    const trimmed = message?.trim();
    if (trimmed === undefined || trimmed.length === 0) return undefined;
    return trimmed.length > MAX_HOST_MESSAGE_LENGTH
      ? `${trimmed.slice(0, MAX_HOST_MESSAGE_LENGTH - 1)}…`
      : trimmed;
  }
}

export const isTurnFailure = Schema.is(TurnFailure);

/** The model call ended because the session's turn was cancelled, by the user or by the host. */
export class TurnCancelled extends Schema.TaggedError<TurnCancelled>()("TurnCancelled", {}) {
  override get message(): string {
    return "The turn was cancelled.";
  }
}

export const isTurnCancelled = Schema.is(TurnCancelled);
