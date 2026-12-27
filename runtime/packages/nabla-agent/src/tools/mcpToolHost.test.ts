// @effect-diagnostics nodeBuiltinImport:off processEnvInEffect:off - the test plants a variable in this process's environment.
import * as NodeProcess from "node:process";

import * as Cause from "effect/Cause";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as Fiber from "effect/Fiber";
import * as FileSystem from "effect/FileSystem";
import * as Option from "effect/Option";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, describe, it } from "@effect/vitest";

import { fakeMcpServer } from "../testing/fakeMcpServer.ts";
import { childEnvironment, connectStdioTools, inheritedEnvironment } from "./mcpToolHost.ts";
import type { SendBoundary } from "./ToolHost.ts";

const SECRET = "NABLA_AGENT_TEST_SECRET";

/** Sets a variable in this test process's environment for the test's scope. */
const plantSecret = Effect.acquireRelease(
  Effect.sync(() => {
    NodeProcess.env[SECRET] = "do-not-pass";
  }),
  () =>
    Effect.sync(() => {
      delete NodeProcess.env[SECRET];
    }),
);

/** What a child may inherit, written out rather than taken from the code under test. */
const EXPECTED_INHERITED = {
  win32: [
    "SYSTEMROOT",
    "WINDIR",
    "PATH",
    "PATHEXT",
    "TEMP",
    "TMP",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "COMSPEC",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
    "HOMEDRIVE",
    "HOMEPATH",
    "LOGONSERVER",
    "SYSTEMDRIVE",
    "USERDOMAIN",
    "USERNAME",
  ],
  posix: ["PATH", "HOME", "LANG", "TMPDIR"],
};

/** A boundary that lets every call go out. */
const OPEN: SendBoundary = { cross: Effect.succeed(true) };

const textOf = (content: ReadonlyArray<unknown>) => (content[0] as { readonly text: string }).text;

describe("stdio MCP tools", () => {
  it.live("gives an MCP server the platform's basic variables and its declared ones only", () =>
    Effect.gen(function* () {
      yield* plantSecret;
      const cwd = yield* (yield* FileSystem.FileSystem).makeTempDirectoryScoped();
      const windows = NodeProcess.platform === "win32";
      const declared = {
        CAD_LICENSE_FILE: "license.dat",
        path: "declared-path",
        Foo: "1",
        FOO: "2",
      };
      const { host, failures } = yield* connectStdioTools(
        [{ ...fakeMcpServer("cad"), env: declared }],
        {
          cwd,
          policy: {},
          inheritedEnv: inheritedEnvironment(NodeProcess.env, NodeProcess.platform),
          platform: NodeProcess.platform,
        },
      );
      assert.deepStrictEqual(failures, []);
      const environment = host.tools.find((tool) => tool.tool === "environment")!;
      // The variables as the child process read them.
      const seen = JSON.parse(textOf((yield* host.call(environment, {}, OPEN)).content)) as Record<
        string,
        string
      >;
      const named = (name: string) =>
        Object.entries(seen).filter(([key]) =>
          windows ? key.toUpperCase() === name : key === name,
        );

      assert.notProperty(seen, SECRET);
      assert.strictEqual(seen["CAD_LICENSE_FILE"], "license.dat");
      const allowed = new Set([
        ...(windows ? EXPECTED_INHERITED.win32 : EXPECTED_INHERITED.posix),
        ...Object.keys(declared).map((name) => (windows ? name.toUpperCase() : name)),
      ]);
      assert.deepStrictEqual(
        Object.keys(seen).filter((name) => !allowed.has(windows ? name.toUpperCase() : name)),
        [],
      );
      if (windows) {
        // One variable per name whatever its case: the declared `path` is the child's PATH.
        assert.deepStrictEqual(named("PATH"), [["path", "declared-path"]]);
        assert.deepStrictEqual(named("FOO"), [["FOO", "2"]]);
        assert.strictEqual(named("SYSTEMROOT").length, 1);
      } else {
        // `path` and `PATH` are two variables: the inherited PATH survives the declared `path`.
        assert.deepStrictEqual(named("PATH"), [["PATH", NodeProcess.env["PATH"]]]);
        assert.deepStrictEqual(named("path"), [["path", "declared-path"]]);
        assert.deepStrictEqual([seen["Foo"], seen["FOO"]], ["1", "2"]);
      }
    }).pipe(Effect.scoped, Effect.provide(NodeServices.layer)),
  );

  it.live("runs only the exact pair the catalog offers, whatever characters a name holds", () =>
    Effect.gen(function* () {
      const cwd = yield* (yield* FileSystem.FileSystem).makeTempDirectoryScoped();
      // Joined with a NUL, ("cad", "x NUL y") and ("cad NUL x", "y") were once one key.
      const nul = String.fromCharCode(0);
      const split = `x${nul}y`;
      const other = `cad${nul}x`;
      const { host, hidden } = yield* connectStdioTools(
        [fakeMcpServer("cad", { tools: [split, "y"] }), fakeMcpServer(other, { tools: ["y"] })],
        {
          cwd,
          policy: { deny: [{ server: "cad", tool: "y" }] },
          inheritedEnv: inheritedEnvironment(NodeProcess.env, NodeProcess.platform),
          platform: NodeProcess.platform,
        },
      );
      // A tool name with a control character is hidden and reported; the denied tool is absent.
      assert.deepStrictEqual(
        host.tools.map((tool) => [tool.server, tool.tool]),
        [[other, "y"]],
      );
      assert.deepStrictEqual(hidden, [{ server: "cad", tool: split }]);
      // A call names its pair exactly: nothing can reach `cad`'s denied `y` through another name.
      const forged = { ...host.tools[0]!, server: "cad", tool: split };
      const result = yield* Effect.exit(host.call(forged, {}, OPEN));
      assert.isTrue(Exit.isFailure(result));
      const ran = yield* host.call(host.tools[0]!, {}, OPEN);
      assert.strictEqual(textOf(ran.content), `${other} ran y`);
    }).pipe(Effect.scoped, Effect.provide(NodeServices.layer)),
  );

  it.live(
    "hands a call's frame to the server only if its boundary allows it as it is written",
    () =>
      Effect.gen(function* () {
        const cwd = yield* (yield* FileSystem.FileSystem).makeTempDirectoryScoped();
        const { host } = yield* connectStdioTools(
          [fakeMcpServer("cad", { tools: ["extrude", "received"] })],
          {
            cwd,
            policy: {},
            inheritedEnv: inheritedEnvironment(NodeProcess.env, NodeProcess.platform),
            platform: NodeProcess.platform,
          },
        );
        const tool = (name: string) => host.tools.find((candidate) => candidate.tool === name)!;
        /** The `tools/call` requests the server read, by tool name. */
        const received = host
          .call(tool("received"), {}, OPEN)
          .pipe(
            Effect.map((result) => JSON.parse(textOf(result.content)) as ReadonlyArray<string>),
          );
        /** A boundary that holds the frame at the write until released, then asks `allowed`. */
        const holding = Effect.fnUntraced(function* (allowed: () => boolean) {
          const reached = yield* Deferred.make<void>();
          const release = yield* Deferred.make<void>();
          const boundary: SendBoundary = {
            cross: Deferred.succeed(reached, undefined).pipe(
              Effect.andThen(Deferred.await(release)),
              Effect.map(allowed),
            ),
          };
          return {
            boundary,
            reached: Deferred.await(reached),
            release: Deferred.succeed(release, undefined),
          };
        });

        // The frame waits at the write; a Stop is read meanwhile; the boundary then refuses it.
        const stop = { read: false };
        const stopped = yield* holding(() => !stop.read);
        const refused = yield* host
          .call(tool("extrude"), {}, stopped.boundary)
          .pipe(Effect.exit, Effect.forkChild);
        yield* stopped.reached;
        stop.read = true;
        yield* stopped.release;
        const refusal = yield* Fiber.join(refused);
        assert.isTrue(Exit.isFailure(refusal));
        if (Exit.isFailure(refusal)) {
          const failure = Cause.findErrorOption(refusal.cause).pipe(Option.getOrUndefined);
          assert.strictEqual(failure?._tag, "ToolCallNotSent");
        }
        assert.deepStrictEqual(yield* received, []);

        // The same hold without a Stop: the frame goes out and the server answers it.
        const allowed = yield* holding(() => true);
        const running = yield* host
          .call(tool("extrude"), {}, allowed.boundary)
          .pipe(Effect.forkChild);
        yield* allowed.reached;
        yield* allowed.release;
        assert.strictEqual(textOf((yield* Fiber.join(running)).content), "cad ran extrude");
        assert.deepStrictEqual(yield* received, ["extrude"]);
      }).pipe(Effect.scoped, Effect.provide(NodeServices.layer)),
  );

  it("folds variable names by case on Windows only", () => {
    const inherited = { PATH: "inherited", HOME: "/home/u" };
    const declared = { path: "declared", Foo: "1", FOO: "2" };
    // The POSIX rule, which a child on this machine cannot show when it runs Windows.
    assert.deepStrictEqual(childEnvironment(inherited, declared, "linux"), {
      PATH: "inherited",
      HOME: "/home/u",
      path: "declared",
      Foo: "1",
      FOO: "2",
    });
    assert.deepStrictEqual(childEnvironment(inherited, declared, "win32"), {
      HOME: "/home/u",
      path: "declared",
      FOO: "2",
    });
  });
});
