import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import {
  GitCommandError,
  ServerPrepareTriageError,
  WS_METHODS,
  WsRpcGroup,
} from "@nabla-engine/contracts";
import { assert, it } from "@effect/vitest";
import * as Cause from "effect/Cause";
import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Queue from "effect/Queue";
import * as Schema from "effect/Schema";
import { ChildProcessSpawner } from "effect/process";
import { Rpc } from "effect/rpc";

import packageJson from "../../package.json" with { type: "json" };
import * as ServerSecretStore from "../auth/ServerSecretStore.ts";
import * as ServerConfig from "../config.ts";
import * as ServerEnvironment from "../environment/ServerEnvironment.ts";
import { NablaTriageOffError } from "../nabla/triage.ts";
import * as GitVcsDriver from "../vcs/GitVcsDriver.ts";
import * as VcsProcess from "../vcs/VcsProcess.ts";
import * as TriageService from "./TriageService.ts";
import { pickSourceRef } from "./TriageService.ts";

const MAIN = "a1dc856ee61278d0199c36d4bcdef5fdea4d21fe\trefs/heads/main";

it("clones the server's release tag, peeling annotated tags to their commit", () => {
  assert.deepEqual(pickSourceRef(`${MAIN}\n7027b1f\trefs/tags/v0.1.1\n`, "0.1.1"), {
    ref: "v0.1.1",
    commit: "7027b1f",
  });
  assert.deepEqual(
    pickSourceRef(`${MAIN}\n1111111\trefs/tags/v0.1.1\n2222222\trefs/tags/v0.1.1^{}\n`, "0.1.1"),
    { ref: "v0.1.1", commit: "2222222" },
  );
});

it("falls back to main when the server's version has no tag", () => {
  assert.deepEqual(pickSourceRef(`${MAIN}\n`, "0.1.2-dev"), {
    ref: "main",
    commit: "a1dc856ee61278d0199c36d4bcdef5fdea4d21fe",
  });
  assert.isUndefined(pickSourceRef("", "0.1.1"));
});

const TestLayer = GitVcsDriver.layer.pipe(
  Layer.provideMerge(
    ServerConfig.layerTest(process.cwd(), { prefix: "nabla-engine-triage-service-" }),
  ),
  Layer.provideMerge(VcsProcess.layer),
  Layer.provideMerge(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)),
);

const RELEASE_COMMIT = "7027b1f";

type TriageCapability = Pick<ServerEnvironment.ServerEnvironmentFixedCapabilities, "triage">;

const capabilitiesWith = (capabilities: TriageCapability) =>
  ServerEnvironment.ServerEnvironmentCapabilities.of({
    fixed: { repositoryIdentity: true, ...capabilities },
  });

const answerRelease = (command: string) =>
  Effect.succeed(
    command === "ls-remote"
      ? `${RELEASE_COMMIT}\trefs/tags/v${packageJson.version}\n`
      : command === "rev-parse"
        ? `${RELEASE_COMMIT}\n`
        : "",
  );

/** The service over a stub git that answers each command with `answer`. */
const makeTriage = (
  answer: (command: string) => Effect.Effect<string, GitCommandError> = answerRelease,
  capabilities: TriageCapability = { triage: true },
) =>
  Effect.gen(function* () {
    const git = yield* GitVcsDriver.GitVcsDriver;
    const commands: string[] = [];
    let gitBuilds = 0;
    const layerGit = Layer.sync(GitVcsDriver.GitVcsDriver, () => {
      gitBuilds += 1;
      return GitVcsDriver.GitVcsDriver.of({
        ...git,
        execute: (input) => {
          const command = input.args[0] ?? "";
          commands.push(command);
          return answer(command).pipe(
            Effect.map((stdout) => ({
              exitCode: ChildProcessSpawner.ExitCode(0),
              stdout,
              stderr: "",
              stdoutTruncated: false,
              stderrTruncated: false,
            })),
          );
        },
      });
    });
    const triage = yield* Layer.build(TriageService.layerWith(layerGit)).pipe(
      Effect.map(Context.get(TriageService.TriageService)),
      Effect.provideService(
        ServerEnvironment.ServerEnvironmentCapabilities,
        capabilitiesWith(capabilities),
      ),
    );
    return { triage, commands, gitBuilds: () => gitBuilds };
  });

const readContext = Effect.gen(function* () {
  const fs = yield* FileSystem.FileSystem;
  const config = yield* ServerConfig.ServerConfig;
  const sessions = `${config.stateDir}/triage`;
  const [session] = yield* fs.readDirectory(sessions);
  return yield* fs.readFileString(`${sessions}/${session}/context.md`);
});

it.effect("sessions started during a clone share it, and a release tag is looked up once", () =>
  Effect.gen(function* () {
    const fetches = yield* Queue.unbounded<void>();
    const { triage, commands } = yield* makeTriage((command) =>
      command === "fetch"
        ? Queue.offer(fetches, undefined).pipe(Effect.andThen(Effect.never))
        : Effect.succeed(
            command === "ls-remote" ? `${RELEASE_COMMIT}\trefs/tags/v${packageJson.version}\n` : "",
          ),
    );

    yield* triage.prepare({ client: {} });
    yield* triage.prepare({ client: {} });
    yield* Queue.take(fetches);

    assert.deepEqual(
      commands.filter((command) => command === "ls-remote" || command === "init"),
      ["ls-remote", "init"],
    );
  }).pipe(Effect.provide(TestLayer)),
);

it.effect("reuses a finished clone without fetching", () =>
  Effect.gen(function* () {
    const fs = yield* FileSystem.FileSystem;
    const config = yield* ServerConfig.ServerConfig;
    yield* fs.makeDirectory(`${config.baseDir}/source/${RELEASE_COMMIT}/.git`, {
      recursive: true,
    });
    const { triage, commands } = yield* makeTriage();

    yield* triage.prepare({ client: {} });

    assert.deepEqual(commands, ["ls-remote", "rev-parse"]);
    assert.include(yield* readContext, "The server cloned the source for its own version");
  }).pipe(Effect.provide(TestLayer)),
);

it.effect("still starts triage when the source lookup fails", () =>
  Effect.gen(function* () {
    const { triage } = yield* makeTriage(() =>
      Effect.fail(
        new GitCommandError({
          operation: "TriageService.resolveSourceRef",
          command: "git ls-remote",
          cwd: "/",
          detail: "Could not resolve host: github.com",
        }),
      ),
    );

    const { prompt } = yield* triage.prepare({ client: {} });

    assert.include(prompt, "triage-playbook.md");
    assert.include(yield* readContext, "Could not resolve host: github.com");
  }).pipe(Effect.provide(TestLayer)),
);

it.effect("does not trust a folder without its own .git, even inside a repo at that commit", () =>
  Effect.gen(function* () {
    const fs = yield* FileSystem.FileSystem;
    const config = yield* ServerConfig.ServerConfig;
    yield* fs.makeDirectory(`${config.baseDir}/source/${RELEASE_COMMIT}`, { recursive: true });
    // The stub answers rev-parse with the commit, as a parent repository could.
    const { triage, commands } = yield* makeTriage();

    yield* triage.prepare({ client: {} });

    assert.notInclude(commands, "rev-parse");
    assert.include(yield* readContext, "is not a complete checkout");
  }).pipe(Effect.provide(TestLayer)),
);

// Nabla: the environment advertises triage off, so the RPC must refuse before it reaches git.
it.effect.each([
  { name: "triage: false", capabilities: { triage: false } },
  { name: "no triage capability", capabilities: {} },
])("refuses before any git command with $name", ({ capabilities }) =>
  Effect.gen(function* () {
    const fs = yield* FileSystem.FileSystem;
    const config = yield* ServerConfig.ServerConfig;
    const { triage, commands, gitBuilds } = yield* makeTriage(answerRelease, capabilities);

    const error = yield* triage.prepare({ client: {} }).pipe(Effect.flip);

    assert.instanceOf(error.cause, NablaTriageOffError);
    assert.deepEqual(commands, []);
    assert.strictEqual(gitBuilds(), 0);
    assert.isFalse(yield* fs.exists(`${config.stateDir}/triage`));
    assert.isFalse(yield* fs.exists(`${config.baseDir}/source`));
  }).pipe(Effect.provide(TestLayer)),
);

// Nabla: the web shows the decoded error's message, and the cause's tag is lost on the wire, so
// the refusal must say why on its own after the RPC's exit schema encodes and decodes it.
it.effect("keeps why triage was refused across the RPC wire", () =>
  Effect.gen(function* () {
    const rpc = WsRpcGroup.requests.get(WS_METHODS.serverPrepareTriage);
    if (rpc === undefined) throw new Error("server.prepareTriage is not registered");
    // The codec RpcServer and RpcClient build for an exit by default.
    const wire = Schema.toCodecJson(Rpc.exitSchema(rpc));
    const overTheWire = (error: ServerPrepareTriageError) => {
      const encoded = JSON.parse(JSON.stringify(Schema.encodeUnknownSync(wire)(Exit.fail(error))));
      const decoded = Schema.decodeUnknownSync(wire)(encoded);
      if (!Exit.isFailure(decoded)) throw new Error("the refusal decoded as a success");
      return Option.getOrThrow(Cause.findErrorOption(decoded.cause));
    };
    const { triage } = yield* makeTriage(answerRelease, { triage: false });
    const refused = yield* triage.prepare({ client: {} }).pipe(Effect.flip);

    const decodedRefusal = overTheWire(refused);
    const decodedWriteFailure = overTheWire(
      new ServerPrepareTriageError({ cause: new Error("EACCES: permission denied") }),
    );

    assert.instanceOf(decodedRefusal, ServerPrepareTriageError);
    assert.propertyVal(decodedRefusal, "reason", "triage-off");
    assert.strictEqual(
      decodedRefusal.message,
      "Triage is not available in this installation of the Nabla engine.",
    );
    assert.notProperty(decodedWriteFailure, "reason");
    assert.strictEqual(decodedWriteFailure.message, "Could not write the triage session files.");
  }).pipe(Effect.provide(TestLayer)),
);

it.effect("builds its git driver once triage is on", () =>
  Effect.gen(function* () {
    const { gitBuilds } = yield* makeTriage();

    assert.strictEqual(gitBuilds(), 1);
  }).pipe(Effect.provide(TestLayer)),
);

// Nabla: the server wires the real environment, whose descriptor reads the publishing opt-in,
// relay URL and environment credential on every call. Gating triage must not run those reads.
it.effect("reads no settings or credentials to decide that triage is off", () =>
  Effect.gen(function* () {
    const secretReads: string[] = [];
    const layerCountingSecrets = Layer.succeed(
      ServerSecretStore.ServerSecretStore,
      ServerSecretStore.ServerSecretStore.of({
        get: (name) => Effect.sync(() => secretReads.push(name)).pipe(Effect.as(Option.none())),
        set: () => Effect.void,
        create: () => Effect.void,
        getOrCreateRandom: () => Effect.succeed(new Uint8Array()),
        remove: () => Effect.void,
      }),
    );
    const triage = yield* Layer.build(
      TriageService.layer.pipe(
        Layer.provide(ServerEnvironment.layer.pipe(Layer.provide(layerCountingSecrets))),
      ),
    ).pipe(Effect.map(Context.get(TriageService.TriageService)));

    const error = yield* triage.prepare({ client: {} }).pipe(Effect.flip);

    assert.instanceOf(error.cause, NablaTriageOffError);
    assert.deepEqual(secretReads, []);
  }).pipe(Effect.provide(TestLayer)),
);
