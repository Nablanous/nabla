// @effect-diagnostics nodeBuiltinImport:off - Effect's symlink makes no junctions.
import * as NodeFSP from "node:fs/promises";

import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import {
  EnvironmentId,
  type PreviewAutomationRequest,
  ProviderInstanceId,
  type ProviderInteractionMode,
  type RuntimeMode,
  ThreadId,
} from "@nabla-engine/contracts";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import * as Stream from "effect/Stream";

import * as ServerConfig from "../config.ts";
import * as McpInvocationContext from "../mcp/McpInvocationContext.ts";
import * as McpToolAccess from "../mcp/McpToolAccess.ts";
import { liveThreadShell } from "../mcp/McpToolAccess.testkit.ts";
import * as PreviewAutomationBroker from "../mcp/PreviewAutomationBroker.ts";
import { layerStandard } from "../mcp/toolkits/preview/handlers.ts";
import { PreviewStandardToolkit } from "../mcp/toolkits/preview/tools.ts";
import * as ThreadManagementService from "../orchestration-v2/ThreadManagementService.ts";
import * as ProjectService from "../project/ProjectService.ts";

const threadId = ThreadId.make("thread:uploads");
const scope = {
  environmentId: EnvironmentId.make("environment-1"),
  requestNamespace: "provider-session-1",
  thread: {
    threadId,
    providerSessionId: "provider-session-1",
    providerInstanceId: ProviderInstanceId.make("codex"),
  },
  client: undefined,
  capabilities: new Set(["preview"] as const),
  issuedAt: 1,
};

const layerServer = Layer.mergeAll(
  PreviewAutomationBroker.layer,
  ServerConfig.layerTest(process.cwd(), { prefix: "nabla-uploads-" }),
).pipe(Layer.provideMerge(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)));

it.layer(layerServer, { excludeTestServices: true })("an agent's upload", (it) => {
  /** A thread's folder beside a file that is not in it, and a tab that notes what reaches it. */
  const make = Effect.fn(function* (
    runtimeMode: RuntimeMode,
    interactionMode: ProviderInteractionMode = "default",
  ) {
    const fs = yield* FileSystem.FileSystem;
    const path = yield* Path.Path;
    const beside = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-uploads-" });
    const root = path.join(beside, "project");
    const write = Effect.fn(function* (...parts: ReadonlyArray<string>) {
      const file = path.join(...(parts as [string]));
      yield* fs.makeDirectory(path.dirname(file), { recursive: true });
      yield* fs.writeFileString(file, "fixture");
      return file;
    });
    yield* write(root, "report.pdf");

    const broker = yield* PreviewAutomationBroker.PreviewAutomationBroker;
    const reached: Array<PreviewAutomationRequest> = [];
    const connected = yield* Deferred.make<void>();
    const clientId = "client-1";
    const events = yield* broker.connect({
      clientId,
      environmentId: scope.environmentId,
      supportedOperations: ["upload"],
    });
    yield* Stream.runForEach(events, (event) => {
      if (event.type === "connected") return Deferred.succeed(connected, undefined);
      if (event.request.operation === "upload") reached.push(event.request);
      return broker.respond({
        clientId,
        connectionId: event.connectionId,
        requestId: event.request.requestId,
        ok: true,
        result: {},
      });
    }).pipe(Effect.forkScoped);
    yield* Deferred.await(connected);

    const layerThread = Layer.mergeAll(
      Layer.mock(ThreadManagementService.ThreadManagementService)({
        getThreadShell: (id) =>
          Effect.succeed({
            ...liveThreadShell(id, { runtimeMode, interactionMode }),
            worktreePath: root,
          }),
      }),
      Layer.mock(ProjectService.ProjectService)({ getById: () => Effect.succeedNone }),
      Layer.succeed(McpInvocationContext.McpInvocationContext, scope),
    );
    const toolkit = yield* PreviewStandardToolkit.pipe(
      Effect.provide(
        McpToolAccess.HandlersLayer.layer(layerStandard).pipe(Layer.provideMerge(layerThread)),
      ),
    );
    /** The refusal, or undefined when the tab got exactly these files. */
    const upload = Effect.fn(function* (...paths: ReadonlyArray<string>) {
      reached.length = 0;
      const refusal = yield* toolkit
        .handle("preview_act", { action: "upload", paths, locator: "#file" })
        .pipe(
          Stream.unwrap,
          Stream.runDrain,
          Effect.as(undefined),
          Effect.catch((error) => Effect.succeed(error.message)),
          Effect.provide(layerThread),
        );
      expect(reached.map(({ input }) => (input as { paths: unknown }).paths)).toEqual(
        refusal === undefined ? [paths] : [],
      );
      return refusal;
    });
    return { fs, path, beside, root, write, upload };
  });

  it.effect.each([
    { runtimeMode: "approval-required", interactionMode: "default" },
    { runtimeMode: "auto-accept-edits", interactionMode: "default" },
    { runtimeMode: "auto", interactionMode: "default" },
    { runtimeMode: "full-access", interactionMode: "plan" },
  ] as const)(
    "reads nothing outside the thread's folder in $runtimeMode/$interactionMode",
    (modes) =>
      Effect.gen(function* () {
        const { path, beside, root, write, upload } = yield* make(
          modes.runtimeMode,
          modes.interactionMode,
        );
        const report = path.join(root, "report.pdf");
        const other = yield* write(beside, "other.txt");
        expect(yield* upload(report)).toBeUndefined();
        for (const file of [other, `${root}${path.sep}..${path.sep}other.txt`]) {
          expect(yield* upload(file)).toContain("is outside this thread's folder");
          expect(yield* upload(report, file)).toContain("is outside this thread's folder");
        }
        expect(yield* upload(path.join(root, "none.txt"))).toContain("can't be read");
      }).pipe(Effect.scoped),
  );

  it.effect("reads no key, no folder and nothing on another computer", () =>
    Effect.gen(function* () {
      const { root, write, upload } = yield* make("approval-required");
      for (const parts of [[".env"], [".ssh", "config"], ["deploy.pem"]]) {
        expect(yield* upload(yield* write(root, ...parts))).toContain("may hold keys");
      }
      expect(yield* upload(root)).toContain("is a folder");
      for (const file of ["\\\\nabla.invalid\\share\\a.txt", "//nabla.invalid/share/a.txt"]) {
        expect(yield* upload(file)).toContain("is on another computer");
      }
    }).pipe(Effect.scoped),
  );

  it.effect("follows no link out of the folder or to a key", () =>
    Effect.gen(function* () {
      const { path, beside, root, write, upload } = yield* make("approval-required");
      yield* write(beside, "private", "notes.txt");
      yield* write(root, ".ssh", "config");
      const windows = (yield* HostProcess.Platform) === "win32";
      const link = (target: string, name: string) =>
        // Unlike a symbolic link, a junction needs no permission.
        Effect.promise(() =>
          NodeFSP.symlink(target, path.join(root, name), windows ? "junction" : "dir"),
        );
      yield* link(path.join(beside, "private"), "docs");
      yield* link(path.join(root, ".ssh"), "settings");
      expect(yield* upload(path.join(root, "docs", "notes.txt"))).toContain(
        "is outside this thread's folder",
      );
      expect(yield* upload(path.join(root, "settings", "config"))).toContain("may hold keys");
    }).pipe(Effect.scoped),
  );

  it.effect("takes what the user attached and what the browser itself saved", () =>
    Effect.gen(function* () {
      const { write, upload } = yield* make("approval-required");
      const config = yield* ServerConfig.ServerConfig;
      for (const file of [
        yield* write(config.attachmentsDir, "thread-1.pem"),
        yield* write(config.browserArtifactsDir, "browser-screenshot-1.png"),
        yield* write(config.stateDir, "server-browser", "downloads", "tab", "1"),
      ]) {
        expect(yield* upload(file)).toBeUndefined();
      }
      for (const file of [
        yield* write(config.secretsDir, "session"),
        yield* write(config.stateDir, "server-browser", "profiles", "one", "Cookies"),
      ]) {
        expect(yield* upload(file)).toContain("is outside this thread's folder");
      }
      expect(yield* upload()).toBeUndefined();
    }).pipe(Effect.scoped),
  );

  it.effect("keeps to no folder in a thread with full access", () =>
    Effect.gen(function* () {
      const { beside, root, write, upload } = yield* make("full-access");
      for (const file of [yield* write(beside, "other.txt"), yield* write(root, ".env"), root]) {
        expect(yield* upload(file)).toBeUndefined();
      }
    }).pipe(Effect.scoped),
  );
});
