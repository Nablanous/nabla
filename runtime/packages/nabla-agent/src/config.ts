import * as Result from "effect/Result";
import * as Schema from "effect/Schema";

import { DEFAULT_MAX_TOOL_ROUNDS } from "./loop.ts";

export class ConfigError extends Schema.TaggedError<ConfigError>()("ConfigError", {
  reason: Schema.String,
}) {
  override get message(): string {
    return this.reason;
  }
}

export const USAGE = `Usage: nabla-agent acp [options]

Speaks ACP v2 on stdio. Model calls go through the host's model channel unless both dev model flags are set.

Options:
  --state-dir <dir>                  Keep session history on disk and offer session resume (env NABLA_AGENT_STATE_DIR)
  --max-tool-rounds <n>              Tool round trips allowed per turn (default ${DEFAULT_MAX_TOOL_ROUNDS})
  --model-start-timeout <seconds>    Time the host may take to answer a model call (default 30)
  --model-first-data-timeout <seconds>  Time an accepted model call may take to send its first data (default 300)
  --model-stall-timeout <seconds>    Time a model call may send nothing between two pieces of data (default 120)
  --save-timeout <seconds>           Time a turn waits for its save before it ends anyway (default 10)
  --open-timeout <seconds>           Time a session may take to open: its saved file and its MCP servers (default 60)
  --expose-engine-tools             Offer the nabla-engine MCP server's tools to the model
  --dedupe-host-instructions        Keep only the newest copy of the engine's instruction block in the history
  --dev-model-url <url>              Development: OpenAI-compatible base URL on loopback, such as http://127.0.0.1:11434/v1
  --dev-model <name>                 Development: model name sent to that server
  --dev-instructions-file <file>     Development: system instructions when the host sends none
  --dev-mcp-config <file>            Development: {"servers":[{"name","command","args","env","allowTools"}]}
  --dev-context-size <n>             Development: context window size, for usage reports
  --dev-max-output-tokens <n>        Development: max_tokens per model call (default 8192)
  --dev-max-tool-result-chars <n>    Development: tool result characters the model reads back (default 12000)
`;

/** Flags as given. Files are read by the caller. */
export interface ParsedArgs {
  readonly devModel: { readonly baseUrl: string; readonly model: string } | undefined;
  readonly devInstructionsFile: string | undefined;
  readonly devMcpConfigFile: string | undefined;
  readonly devContextSize: number | undefined;
  readonly devMaxOutputTokens: number | undefined;
  readonly devMaxToolResultChars: number | undefined;
  readonly maxToolRounds: number;
  readonly modelStartTimeoutSeconds: number | undefined;
  readonly modelFirstDataTimeoutSeconds: number | undefined;
  readonly modelStallTimeoutSeconds: number | undefined;
  readonly saveTimeoutSeconds: number | undefined;
  readonly openTimeoutSeconds: number | undefined;
  readonly exposeEngineTools: boolean;
  readonly dedupeHostInstructions: boolean;
  readonly stateDir: string | undefined;
}

const VALUE_FLAGS = new Set([
  "--state-dir",
  "--max-tool-rounds",
  "--model-start-timeout",
  "--model-first-data-timeout",
  "--model-stall-timeout",
  "--save-timeout",
  "--open-timeout",
  "--dev-model-url",
  "--dev-model",
  "--dev-instructions-file",
  "--dev-mcp-config",
  "--dev-context-size",
  "--dev-max-output-tokens",
  "--dev-max-tool-result-chars",
]);
const BOOLEAN_FLAGS = new Set(["--expose-engine-tools", "--dedupe-host-instructions"]);
const LOOPBACK_HOSTS = new Set(["127.0.0.1", "localhost", "[::1]"]);

/** The dev channel talks to this machine only, so no credential or remote GPU can sit behind it. */
export const loopbackBaseUrl = (value: string): Result.Result<string, ConfigError> => {
  const url = URL.parse(value);
  if (url === null || (url.protocol !== "http:" && url.protocol !== "https:")) {
    return Result.fail(new ConfigError({ reason: "--dev-model-url must be an http(s) URL." }));
  }
  if (url.username !== "" || url.password !== "" || url.search !== "" || url.hash !== "") {
    return Result.fail(
      new ConfigError({
        reason: "--dev-model-url must not carry credentials, a query, or a hash.",
      }),
    );
  }
  if (!LOOPBACK_HOSTS.has(url.hostname)) {
    return Result.fail(
      new ConfigError({
        reason: "--dev-model-url must point at 127.0.0.1, localhost, or ::1.",
      }),
    );
  }
  return Result.succeed(url.href.replace(/\/+$/, ""));
};

const positiveInteger = (flag: string, value: string | undefined) => {
  if (value === undefined) return Result.succeed(undefined);
  const parsed = Number(value);
  return Number.isInteger(parsed) && parsed > 0
    ? Result.succeed(parsed)
    : Result.fail(new ConfigError({ reason: `${flag} must be a positive integer.` }));
};

export const parseArgs = (
  argv: ReadonlyArray<string>,
  env: Readonly<Record<string, string | undefined>>,
): Result.Result<ParsedArgs, ConfigError> => {
  const [command, ...rest] = argv;
  if (command !== "acp") {
    return Result.fail(new ConfigError({ reason: "The first argument must be `acp`." }));
  }
  const values = new Map<string, string>();
  const booleans = new Set<string>();
  for (let index = 0; index < rest.length; index++) {
    const argument = rest[index]!;
    const [flag, inline] = argument.includes("=")
      ? [argument.slice(0, argument.indexOf("=")), argument.slice(argument.indexOf("=") + 1)]
      : [argument, undefined];
    if (BOOLEAN_FLAGS.has(flag) && inline === undefined) {
      booleans.add(flag);
      continue;
    }
    if (!VALUE_FLAGS.has(flag)) {
      return Result.fail(new ConfigError({ reason: `Unknown option ${flag}.` }));
    }
    const value = inline ?? rest[++index];
    if (value === undefined || value.length === 0) {
      return Result.fail(new ConfigError({ reason: `${flag} needs a value.` }));
    }
    values.set(flag, value);
  }

  const url = values.get("--dev-model-url");
  const model = values.get("--dev-model");
  if ((url === undefined) !== (model === undefined)) {
    return Result.fail(
      new ConfigError({ reason: "--dev-model-url and --dev-model must be given together." }),
    );
  }
  let devModel: ParsedArgs["devModel"];
  if (url !== undefined && model !== undefined) {
    const baseUrl = loopbackBaseUrl(url);
    if (Result.isFailure(baseUrl)) return Result.fail(baseUrl.failure);
    devModel = { baseUrl: baseUrl.success, model };
  }

  const numbers = {
    maxToolRounds: positiveInteger("--max-tool-rounds", values.get("--max-tool-rounds")),
    modelStartTimeoutSeconds: positiveInteger(
      "--model-start-timeout",
      values.get("--model-start-timeout"),
    ),
    modelFirstDataTimeoutSeconds: positiveInteger(
      "--model-first-data-timeout",
      values.get("--model-first-data-timeout"),
    ),
    modelStallTimeoutSeconds: positiveInteger(
      "--model-stall-timeout",
      values.get("--model-stall-timeout"),
    ),
    saveTimeoutSeconds: positiveInteger("--save-timeout", values.get("--save-timeout")),
    openTimeoutSeconds: positiveInteger("--open-timeout", values.get("--open-timeout")),
    devContextSize: positiveInteger("--dev-context-size", values.get("--dev-context-size")),
    devMaxOutputTokens: positiveInteger(
      "--dev-max-output-tokens",
      values.get("--dev-max-output-tokens"),
    ),
    devMaxToolResultChars: positiveInteger(
      "--dev-max-tool-result-chars",
      values.get("--dev-max-tool-result-chars"),
    ),
  };
  for (const parsed of Object.values(numbers)) {
    if (Result.isFailure(parsed)) return Result.fail(parsed.failure);
  }
  const number = (key: keyof typeof numbers) => {
    const parsed = numbers[key];
    return Result.isSuccess(parsed) ? parsed.success : undefined;
  };

  return Result.succeed({
    devModel,
    devInstructionsFile: values.get("--dev-instructions-file"),
    devMcpConfigFile: values.get("--dev-mcp-config"),
    devContextSize: number("devContextSize"),
    devMaxOutputTokens: number("devMaxOutputTokens"),
    devMaxToolResultChars: number("devMaxToolResultChars"),
    maxToolRounds: number("maxToolRounds") ?? DEFAULT_MAX_TOOL_ROUNDS,
    modelStartTimeoutSeconds: number("modelStartTimeoutSeconds"),
    modelFirstDataTimeoutSeconds: number("modelFirstDataTimeoutSeconds"),
    modelStallTimeoutSeconds: number("modelStallTimeoutSeconds"),
    saveTimeoutSeconds: number("saveTimeoutSeconds"),
    openTimeoutSeconds: number("openTimeoutSeconds"),
    exposeEngineTools: booleans.has("--expose-engine-tools"),
    dedupeHostInstructions: booleans.has("--dedupe-host-instructions"),
    stateDir: values.get("--state-dir") ?? (env.NABLA_AGENT_STATE_DIR || undefined),
  });
};

const DevMcpConfig = Schema.Struct({
  servers: Schema.Array(
    Schema.Struct({
      name: Schema.String,
      command: Schema.String,
      args: Schema.optionalKey(Schema.Array(Schema.String)),
      env: Schema.optionalKey(Schema.Record(Schema.String, Schema.String)),
      allowTools: Schema.optionalKey(Schema.Array(Schema.String)),
    }),
  ),
});
export const decodeDevMcpConfig = Schema.decodeUnknownResult(Schema.fromJsonString(DevMcpConfig));
