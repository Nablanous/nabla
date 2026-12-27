import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, it } from "@effect/vitest";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as FileSystem from "effect/FileSystem";
import * as Path from "effect/Path";
import * as Schema from "effect/Schema";

import { makeComputerDriver, makeToolProcess } from "./ComputerDriver.ts";
import { loadHand } from "./windowHandProgram.ts";

/** Node runs this as `node mcp --direct …`: the file in the driver's home named like its command. */
const FAKE_DRIVER = `
const fs = require("node:fs");
fs.appendFileSync("starts.txt", JSON.stringify({ pid: process.pid, args: process.argv.slice(2), env: process.env }) + "\\n");
const send = (message) => process.stdout.write(JSON.stringify({ jsonrpc: "2.0", ...message }) + "\\n");
require("node:readline").createInterface({ input: process.stdin }).on("line", (line) => {
  const { id, method, params } = JSON.parse(line);
  if (method === "initialize") return send({ id, result: {} });
  if (method !== "tools/call") return;
  const args = params.arguments;
  switch (params.name) {
    case "echo":
      return send({ id, result: { content: [{ type: "text", text: args.text }], structuredContent: args } });
    case "picture":
      return send({ id, result: { content: [
        { type: "text", text: "a" }, { type: "image", mimeType: "image/png", data: "AAAA" }, { type: "text", text: "b" },
      ] } });
    case "failing":
      return send({ id, result: { isError: true, content: [{ type: "text", text: "It failed." }] } });
    case "unknown":
      return send({ id, error: { code: -32601, message: "No such tool" } });
    case "crash":
      return process.exit(3);
    case "open": {
      // Away from the home folder, which could not be removed under it.
      const cwd = require("node:os").tmpdir();
      const app = require("node:child_process").spawn(process.execPath, ["-e", "setTimeout(() => {}, 60000)"], { detached: true, stdio: "ignore", cwd });
      app.unref();
      return send({ id, result: { structuredContent: { pid: app.pid } } });
    }
  }
});
`;

const Start = Schema.fromJsonString(
  Schema.Struct({
    pid: Schema.Number,
    args: Schema.Array(Schema.String),
    env: Schema.Record(Schema.String, Schema.String),
  }),
);

const decodeStart = Schema.decodeEffect(Start);
const decodeOpened = Schema.decodeUnknownEffect(Schema.Struct({ pid: Schema.Number }));

const harness = Effect.fn("test.computerDriver")(function* (environment: NodeJS.ProcessEnv = {}) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const home = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-engine-computer-driver-" });
  yield* fs.writeFileString(path.join(home, "mcp"), FAKE_DRIVER);
  const driver = yield* makeComputerDriver({
    executable: Effect.succeed(process.execPath),
    home,
  }).pipe(
    Effect.provideService(HostProcess.Environment, {
      ...HostProcess.Environment.defaultValue(),
      ...environment,
    }),
  );
  const starts = fs.readFileString(path.join(home, "starts.txt")).pipe(
    Effect.map((lines) => lines.trim().split("\n")),
    Effect.flatMap(Effect.forEach((line) => decodeStart(line))),
  );
  return { driver, starts };
});

const isAlive = (pid: number) => {
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
};

it.layer(NodeServices.layer, { excludeTestServices: true })("ComputerDriver", (it) => {
  it.effect("starts with the first call and answers from one process", () =>
    Effect.gen(function* () {
      const { driver, starts } = yield* harness();
      const replies = yield* Effect.forEach(
        ["하나", "two"],
        (text) => driver.call("echo", { text }),
        { concurrency: "unbounded" },
      );
      assert.deepStrictEqual(
        replies.map(({ text, isError, structured, run }) => ({ text, isError, structured, run })),
        [
          { text: "하나", isError: false, structured: { text: "하나" }, run: 1 },
          { text: "two", isError: false, structured: { text: "two" }, run: 1 },
        ],
      );
      const picture = yield* driver.call("picture", {});
      assert.strictEqual(picture.pid, replies[0]?.pid);
      assert.deepStrictEqual(picture.image, { mimeType: "image/png", data: "AAAA" });
      assert.strictEqual(picture.text, "a\nb");
      const [start, ...others] = yield* starts;
      assert.deepStrictEqual(others, []);
      assert.deepStrictEqual(start?.args, ["--direct", "--embedded", "--legacy-mcp"]);
    }),
  );

  it.effect("keeps statistics and updates off, and Nabla's own variables out", () =>
    Effect.gen(function* () {
      const { driver, starts } = yield* harness({
        NABLA_API_TOKEN: "secret",
        ELECTRON_RUN_AS_NODE: "1",
        CUA_DRIVER_RS_TELEMETRY_ENABLED: "true",
      });
      yield* driver.call("echo", { text: "" });
      const [start] = yield* starts;
      const names = Object.keys(start!.env);
      assert.deepStrictEqual(
        names.filter((name) => /^(?:NABLA|ELECTRON)_/u.test(name)),
        [],
      );
      assert.strictEqual(start!.env.CUA_DRIVER_RS_TELEMETRY_ENABLED, "false");
      assert.strictEqual(start!.env.CUA_TELEMETRY_ENABLED, "false");
      assert.strictEqual(start!.env.CUA_DRIVER_RS_UPDATE_CHECK, "false");
    }),
  );

  it.effect("tells a tool that failed from a request that was refused", () =>
    Effect.gen(function* () {
      const { driver } = yield* harness();
      const failing = yield* driver.call("failing", {});
      assert.isTrue(failing.isError);
      assert.strictEqual(failing.text, "It failed.");
      const refused = yield* Effect.flip(driver.call("unknown", {}));
      assert.strictEqual(refused.message, "No such tool");
    }),
  );

  it.effect("starts again after the driver ended by itself", () =>
    Effect.gen(function* () {
      const { driver } = yield* harness();
      const crashed = yield* Effect.flip(driver.call("crash", {}));
      assert.strictEqual(crashed.message, "The computer use driver stopped.");
      assert.strictEqual((yield* driver.call("echo", { text: "back" })).run, 2);
    }),
  );

  it.effect("ends the driver when a call takes too long or is given up", () =>
    Effect.gen(function* () {
      const { driver, starts } = yield* harness();
      const late = yield* Effect.flip(driver.call("silent", {}, "300 millis"));
      assert.strictEqual(late.message, "The app took too long to answer.");
      assert.strictEqual((yield* driver.call("echo", { text: "" })).run, 2);
      const given = yield* driver
        .call("silent", {})
        .pipe(Effect.forkChild({ startImmediately: true }));
      yield* Fiber.interrupt(given);
      for (const { pid } of yield* starts) assert.isFalse(isAlive(pid));
      assert.strictEqual((yield* driver.call("echo", { text: "" })).run, 3);
      yield* driver.stop;
      for (const { pid } of yield* starts) assert.isFalse(isAlive(pid));
    }),
  );

  it.effect("hands over a program that is too long to start Windows' way", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const options = {
        title: "The helper",
        executable: Effect.succeed(process.execPath),
        home: yield* fs.makeTempDirectoryScoped({ prefix: "nabla-engine-computer-helper-" }),
        args: ["-e", `(${loadHand})()`],
        environment: {},
      };
      const helper = yield* makeToolProcess({
        ...options,
        code: () => `${FAKE_DRIVER}// ${"한 줄로 ".repeat(8_000)}`,
      });
      assert.strictEqual((yield* helper.call("echo", { text: "하나" })).text, "하나");
      const incomplete = yield* makeToolProcess({
        ...options,
        code: () => {
          throw new Error("Its module is missing.");
        },
      });
      const failure = yield* Effect.flip(incomplete.start);
      assert.strictEqual(failure.message, "The helper did not start.");
    }),
  );

  it.effect("ends without what was started from it", () =>
    Effect.gen(function* () {
      const { driver, starts } = yield* harness();
      const { structured } = yield* driver.call("open", {});
      const app = yield* decodeOpened(structured);
      yield* Effect.addFinalizer(() => Effect.sync(() => process.kill(app.pid)));
      yield* driver.stop;
      assert.deepStrictEqual(
        (yield* starts).map(({ pid }) => isAlive(pid)),
        [false],
      );
      assert.isTrue(isAlive(app.pid));
    }),
  );
});
