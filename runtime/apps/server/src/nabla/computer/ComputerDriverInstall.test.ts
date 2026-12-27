import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, it } from "@effect/vitest";
import type { ComputerUseDriver } from "@nabla-engine/contracts";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import * as Digest from "effect/crypto/Digest";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as Hex from "effect/encoding/Hex";
import * as Fiber from "effect/Fiber";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import * as Stream from "effect/Stream";
import * as TestClock from "effect/testing/TestClock";
import { HttpClient, HttpClientResponse } from "effect/http";
import * as NodeZlib from "node:zlib";

import { makeComputerDriverInstall } from "./ComputerDriverInstall.ts";

const ROOT = "cua-driver-fixture/";

/** An archive whose files are stored as they are. */
const makeZip = (files: Readonly<Record<string, string>>) => {
  const records: Array<Buffer> = [];
  const directory: Array<Buffer> = [];
  let offset = 0;
  for (const [file, content] of Object.entries(files)) {
    const name = Buffer.from(file);
    const data = Buffer.from(content);
    /** From the version to the length of the name, which both kinds of header share. */
    const common = Buffer.alloc(24);
    common.writeUInt16LE(20, 0);
    common.writeUInt32LE(NodeZlib.crc32(data), 10);
    common.writeUInt32LE(data.length, 14);
    common.writeUInt32LE(data.length, 18);
    common.writeUInt16LE(name.length, 22);
    const local = Buffer.concat([Buffer.from("PK\x03\x04"), common, Buffer.alloc(2), name, data]);
    const rest = Buffer.alloc(16);
    rest.writeUInt32LE(offset, 12);
    directory.push(Buffer.from("PK\x01\x02\x14\x00"), common, rest, name);
    records.push(local);
    offset += local.length;
  }
  const entries = Buffer.concat(directory);
  const end = Buffer.alloc(22);
  end.write("PK\x05\x06");
  end.writeUInt16LE(records.length, 8);
  end.writeUInt16LE(records.length, 10);
  end.writeUInt32LE(entries.length, 12);
  end.writeUInt32LE(offset, 16);
  return Buffer.concat([...records, entries, end]);
};

const RELEASE_FILES = {
  [`${ROOT}cua-driver.exe`]: "driver",
  [`${ROOT}cua-driver-uia.exe`]: "worker",
  [`${ROOT}LICENSE`]: "MIT",
  [`${ROOT}THIRD_PARTY_NOTICES.md`]: "notices",
  "elsewhere/cua-driver.exe": "another driver",
};
const ARCHIVE = makeZip(RELEASE_FILES);

const harness = Effect.fn("test.computerDriverInstall")(function* (
  options: {
    readonly archive?: Buffer;
    readonly sha256?: string;
    readonly body?: Stream.Stream<Uint8Array>;
    /** Uses the release that belongs to this computer. */
    readonly host?: readonly [NodeJS.Platform, NodeJS.Architecture];
  } = {},
) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const baseDir = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-engine-computer-install-" });
  const archive = options.archive ?? ARCHIVE;
  const digest = yield* Digest.Digest;
  const sha256 = Hex.encode(yield* digest.digest(Digest.sha256, archive).pipe(Effect.orDie));
  const requests: Array<string> = [];
  const [platform, arch] = options.host ?? ["win32", "x64"];
  const install = yield* makeComputerDriverInstall({
    baseDir,
    ...(options.host === undefined
      ? {
          release: {
            version: "1.2.3",
            platform: "fixture",
            url: "https://github.com/trycua/cua/releases/download/fixture.zip",
            root: ROOT,
            bytes: archive.byteLength,
            sha256: options.sha256 ?? sha256,
          },
        }
      : {}),
  }).pipe(
    Effect.provideService(HostProcess.Platform, platform),
    Effect.provideService(HostProcess.Architecture, arch),
    Effect.provideService(
      HttpClient.HttpClient,
      HttpClient.make((request) =>
        Effect.sync(() => {
          requests.push(request.url);
          const response = HttpClientResponse.fromWeb(request, new Response(null));
          return Object.defineProperty(response, "stream", {
            value: options.body ?? Stream.make(archive.subarray(0, 40), archive.subarray(40)),
          });
        }),
      ),
    ),
  );
  const installRoot = path.join(baseDir, "tools", "cua-driver", "fixture");
  return { install, fs, path, installRoot, requests };
});

it.layer(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer))("ComputerDriverInstall", (it) => {
  it.effect("keeps the driver and its licences, once", () =>
    Effect.gen(function* () {
      const { install, fs, path, installRoot, requests } = yield* harness();
      const active = path.join(installRoot, ".install-other");
      const abandoned = path.join(installRoot, ".install-abandoned");
      yield* fs.makeDirectory(path.join(installRoot, "1.0.0"), { recursive: true });
      yield* fs.makeDirectory(active);
      yield* fs.makeDirectory(abandoned);
      const now = DateTime.makeUnsafe("2026-01-01T12:00:00Z");
      yield* TestClock.setTime(DateTime.toEpochMillis(now));
      const twoHoursAgo = DateTime.toDate(DateTime.subtract(now, { hours: 2 }));
      yield* fs.utimes(abandoned, twoHoursAgo, twoHoursAgo);
      assert.deepStrictEqual(yield* install.state, { status: "missing" });

      const [executable, same] = yield* Effect.all([install.executable, install.executable], {
        concurrency: "unbounded",
      });

      assert.strictEqual(executable, path.join(installRoot, "1.2.3", "cua-driver.exe"));
      assert.strictEqual(same, executable);
      assert.strictEqual(yield* fs.readFileString(executable), "driver");
      assert.deepStrictEqual((yield* fs.readDirectory(path.dirname(executable))).toSorted(), [
        "LICENSE",
        "THIRD_PARTY_NOTICES.md",
        "cua-driver.exe",
      ]);
      assert.deepStrictEqual((yield* fs.readDirectory(installRoot)).toSorted(), [
        ".install-other",
        "1.2.3",
      ]);
      assert.deepStrictEqual(yield* install.state, { status: "ready", version: "1.2.3" });
      yield* install.executable;
      assert.strictEqual(requests.length, 1);
    }),
  );

  it.effect("goes on with a download that nobody waits for, and tells how far it is", () =>
    Effect.gen(function* () {
      const size = 2_500_000;
      const archive = makeZip({ ...RELEASE_FILES, [`${ROOT}cua-driver.exe`]: "x".repeat(size) });
      const { install } = yield* harness({
        archive,
        body: Stream.make(archive.subarray(0, 1_200_000), archive.subarray(1_200_000)),
      });
      const states: Array<ComputerUseDriver> = [];
      const watching = yield* install.changes.pipe(
        Stream.tap((state) => Effect.sync(() => states.push(state))),
        Stream.takeUntil(({ status }) => status === "ready" || status === "failed"),
        Stream.runDrain,
        Effect.forkChild,
      );
      yield* Effect.yieldNow;
      yield* install.start;
      yield* Fiber.join(watching);
      const totalBytes = archive.byteLength;
      assert.deepInclude(states, { status: "installing", receivedBytes: 1_200_000, totalBytes });
      assert.deepStrictEqual(states.at(-1), { status: "ready", version: "1.2.3" });
    }),
  );

  const changed = "The download is not the release Nabla checked, so nothing was installed.";
  it.effect.each([
    { name: "another file", options: { sha256: "0".repeat(64) }, message: changed },
    {
      name: "a short download",
      options: { body: Stream.make(ARCHIVE.subarray(0, -1)) },
      message: changed,
    },
    {
      name: "a long download",
      options: { body: Stream.make(ARCHIVE, Buffer.from("extra")) },
      message: "The download was larger than the release Nabla checked.",
    },
    {
      name: "an archive without its licence",
      options: { archive: makeZip({ [`${ROOT}cua-driver.exe`]: "driver" }) },
      message: "The archive does not hold the files Nabla expects.",
    },
    {
      name: "an archive that writes elsewhere",
      options: { archive: makeZip({ ...RELEASE_FILES, "../../escape": "escaped" }) },
      message: "The archive could not be read.",
    },
  ])("installs nothing from $name, and tries again when asked", ({ options, message }) =>
    Effect.gen(function* () {
      const { install, fs, installRoot, requests } = yield* harness(options);
      const error = yield* Effect.flip(install.executable);
      assert.strictEqual(error.message, message);
      assert.deepStrictEqual(yield* install.state, { status: "failed", message });
      assert.deepStrictEqual(yield* fs.readDirectory(installRoot), []);
      yield* Effect.flip(install.executable);
      assert.strictEqual(requests.length, 2);
    }),
  );

  it.effect("fetches the release for this computer from the project itself", () =>
    Effect.gen(function* () {
      const urls = yield* Effect.forEach(["x64", "arm64"] as const, (arch) =>
        Effect.gen(function* () {
          const { install, requests } = yield* harness({ host: ["win32", arch] });
          yield* Effect.flip(install.executable);
          return requests[0]!;
        }),
      );
      assert.match(urls[0]!, /^https:\/\/github\.com\/trycua\/cua\/.+-windows-x86_64-cli\.zip$/u);
      assert.match(urls[1]!, /^https:\/\/github\.com\/trycua\/cua\/.+-windows-arm64-cli\.zip$/u);
    }),
  );

  it.effect("says so where it does not work yet", () =>
    Effect.gen(function* () {
      const { install, requests } = yield* harness({ host: ["darwin", "arm64"] });
      assert.deepStrictEqual(yield* install.state, { status: "unsupported" });
      yield* install.start;
      const error = yield* Effect.flip(install.executable);
      assert.strictEqual(error.message, "Computer use works on Windows for now.");
      assert.deepStrictEqual(requests, []);
    }),
  );
});
