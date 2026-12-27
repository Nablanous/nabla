#!/usr/bin/env node
// @effect-diagnostics nodeBuiltinImport:off - the CLI owns argv, env, stderr and the exit code.
import * as NodeProcess from "node:process";

import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import { FetchHttpClient } from "effect/http";
import * as FileSystem from "effect/FileSystem";
import * as Result from "effect/Result";
import * as Stdio from "effect/Stdio";
import * as ChildProcessSpawner from "effect/process/ChildProcessSpawner";
import * as NodeRuntime from "@effect/platform-node/NodeRuntime";
import * as NodeServices from "@effect/platform-node/NodeServices";

import { ConfigError, decodeDevMcpConfig, parseArgs, USAGE } from "./config.ts";
import { makeDevLoopbackChannel } from "./model/devLoopbackChannel.ts";
import { connectStdioTools, inheritedEnvironment } from "./tools/mcpToolHost.ts";
import { runAgent } from "./server.ts";

const readConfigFile = (file: string) =>
  Effect.flatMap(FileSystem.FileSystem, (fileSystem) => fileSystem.readFileString(file)).pipe(
    Effect.mapError(() => new ConfigError({ reason: `Cannot read ${file}.` })),
  );

const loadConfig = Effect.gen(function* () {
  const parsed = parseArgs(NodeProcess.argv.slice(2), NodeProcess.env);
  if (Result.isFailure(parsed)) return yield* parsed.failure;
  const args = parsed.success;
  const devInstructions =
    args.devInstructionsFile === undefined
      ? undefined
      : yield* readConfigFile(args.devInstructionsFile);
  const devMcpServers =
    args.devMcpConfigFile === undefined
      ? []
      : yield* readConfigFile(args.devMcpConfigFile).pipe(
          Effect.flatMap((text) => {
            const decoded = decodeDevMcpConfig(text);
            return Result.isSuccess(decoded)
              ? Effect.succeed(decoded.success.servers)
              : Effect.fail(
                  new ConfigError({
                    reason: `${args.devMcpConfigFile} is not a valid MCP config.`,
                  }),
                );
          }),
        );
  return { args, devInstructions, devMcpServers };
});

/** Reads stdin for ACP only once the configuration is known good, so a usage error exits at once. */
const program = Effect.gen(function* () {
  const { args, devInstructions, devMcpServers } = yield* loadConfig;
  const spawner = yield* ChildProcessSpawner.ChildProcessSpawner;
  const inheritedEnv = inheritedEnvironment(NodeProcess.env, NodeProcess.platform);
  const devChannel =
    args.devModel === undefined
      ? undefined
      : yield* makeDevLoopbackChannel({
          ...args.devModel,
          responseTimeout:
            args.modelFirstDataTimeoutSeconds === undefined
              ? undefined
              : Duration.seconds(args.modelFirstDataTimeoutSeconds),
          errorBodyTimeout:
            args.modelStartTimeoutSeconds === undefined
              ? undefined
              : Duration.seconds(args.modelStartTimeoutSeconds),
        }).pipe(Effect.provide(FetchHttpClient.layer));

  return yield* runAgent(
    yield* Stdio.Stdio,
    {
      devModel:
        args.devModel === undefined
          ? undefined
          : { url: args.devModel.baseUrl, model: args.devModel.model },
      devInstructions,
      devMcpServers: devMcpServers.map((server) => ({
        name: server.name,
        command: server.command,
        args: server.args ?? [],
        env: server.env ?? {},
        allowTools: server.allowTools,
      })),
      devContextSize: args.devContextSize,
      devMaxOutputTokens: args.devMaxOutputTokens,
      devMaxToolResultChars: args.devMaxToolResultChars,
      maxToolRounds: args.maxToolRounds,
      modelStartTimeout:
        args.modelStartTimeoutSeconds === undefined
          ? undefined
          : Duration.seconds(args.modelStartTimeoutSeconds),
      modelFirstDataTimeout:
        args.modelFirstDataTimeoutSeconds === undefined
          ? undefined
          : Duration.seconds(args.modelFirstDataTimeoutSeconds),
      modelStallTimeout:
        args.modelStallTimeoutSeconds === undefined
          ? undefined
          : Duration.seconds(args.modelStallTimeoutSeconds),
      saveTimeout:
        args.saveTimeoutSeconds === undefined
          ? undefined
          : Duration.seconds(args.saveTimeoutSeconds),
      openTimeout:
        args.openTimeoutSeconds === undefined
          ? undefined
          : Duration.seconds(args.openTimeoutSeconds),
      exposeEngineTools: args.exposeEngineTools,
      dedupeHostInstructions: args.dedupeHostInstructions,
      stateDir: args.stateDir,
    },
    {
      devChannel,
      connectTools: (servers, options) =>
        connectStdioTools(servers, {
          ...options,
          inheritedEnv,
          platform: NodeProcess.platform,
        }).pipe(Effect.provideService(ChildProcessSpawner.ChildProcessSpawner, spawner)),
    },
  );
}).pipe(
  // stdout carries ACP frames, so usage errors go to stderr only.
  Effect.catchTags({
    ConfigError: (error) =>
      Effect.promise(
        () =>
          new Promise<void>((resolve) => {
            NodeProcess.stderr.write(`nabla-agent: ${error.message}\n\n${USAGE}`, () => resolve());
          }),
      ).pipe(Effect.andThen(Effect.sync(() => NodeProcess.exit(2)))),
  }),
  Effect.provide(NodeServices.layer),
);

NodeRuntime.runMain(program);
