// 상류 고지 — T3 Code (https://github.com/pingdotgg/t3code), MIT License, Copyright (c) 2026 T3 Tools Inc.
// Follows the driver installer of upstream's open pull request #54979 (c9dd21d0), changed here.
// See NOTICE and THIRD_PARTY_LICENSES.md at the repository root.
// @effect-diagnostics nodeBuiltinImport:off - Effect has no incremental digest.
import * as EffectNodeStream from "@effect/platform-node/NodeStream";
import type { ComputerUseDriver } from "@nabla-engine/contracts";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import * as Cause from "effect/Cause";
import * as Clock from "effect/Clock";
import * as Context from "effect/Context";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as FileSystem from "effect/FileSystem";
import * as Option from "effect/Option";
import * as Path from "effect/Path";
import * as Schema from "effect/Schema";
import * as Semaphore from "effect/Semaphore";
import * as Stream from "effect/Stream";
import * as SubscriptionRef from "effect/SubscriptionRef";
import { HttpClient, HttpClientRequest, HttpClientResponse } from "effect/http";
import * as NodeCrypto from "node:crypto";

import { openZipArchive } from "../../zipArchive.ts";

// Cua Driver (MIT, https://github.com/trycua/cua) reads and moves other apps' windows. The sizes and
// hashes are those of the release's own SHA256SUMS file, whose signature was checked by hand; do the
// same before moving the version. Never fetch it through the project's install script: that adds an
// updater and changes PATH.
const VERSION = "0.84.1";
const ARCHIVES = {
  x64: {
    platform: "windows-x86_64",
    bytes: 23_081_584,
    sha256: "31780f43beae61b25a8f20d0af99fb7e19c0fcfd016c5ff9d08211d3a161f4a7",
  },
  arm64: {
    platform: "windows-arm64",
    bytes: 21_492_135,
    sha256: "531d42cdb8c15f530598540f5782c7b2c96e12b9173772270a2d4e9f3a131587",
  },
} as const;

const EXECUTABLE = "cua-driver.exe";
/** The archive also holds a cursor theme editor and a worker only a signed install can start. */
const KEPT_FILES: ReadonlySet<string> = new Set([EXECUTABLE, "LICENSE", "THIRD_PARTY_NOTICES.md"]);

export interface ComputerDriverRelease {
  readonly version: string;
  readonly platform: string;
  readonly url: string;
  /** The folder every file of the archive sits in. */
  readonly root: string;
  readonly bytes: number;
  readonly sha256: string;
}

const computerDriverRelease = (
  platform: NodeJS.Platform,
  arch: NodeJS.Architecture,
): ComputerDriverRelease | null => {
  if (platform !== "win32" || (arch !== "x64" && arch !== "arm64")) return null;
  const archive = ARCHIVES[arch];
  const name = `cua-driver-rs-${VERSION}-${archive.platform}-cli`;
  return {
    version: VERSION,
    platform: archive.platform,
    url: `https://github.com/trycua/cua/releases/download/cua-driver-rs-v${VERSION}/${name}.zip`,
    root: `${name}/`,
    bytes: archive.bytes,
    sha256: archive.sha256,
  };
};

export class ComputerDriverInstallError extends Schema.TaggedError<ComputerDriverInstallError>()(
  "ComputerDriverInstallError",
  { detail: Schema.String, cause: Schema.optional(Schema.Defect()) },
) {
  override get message(): string {
    return this.detail;
  }
}
const isInstallError = Schema.is(ComputerDriverInstallError);

export class ComputerDriverUnsupportedError extends Schema.TaggedError<ComputerDriverUnsupportedError>()(
  "ComputerDriverUnsupportedError",
  {},
) {
  override get message(): string {
    return "Computer use works on Windows for now.";
  }
}

export class ComputerDriverInstall extends Context.Service<
  ComputerDriverInstall,
  {
    /** The driver's program. Fetches it when it is missing, and joins a download under way. */
    readonly executable: Effect.Effect<
      string,
      ComputerDriverInstallError | ComputerDriverUnsupportedError
    >;
    /** Fetches a missing driver without waiting for it. */
    readonly start: Effect.Effect<void>;
    readonly state: Effect.Effect<ComputerUseDriver>;
    readonly changes: Stream.Stream<ComputerUseDriver>;
  }
>()("@nabla-engine/server/nabla/computer/ComputerDriverInstall") {}

export interface ComputerDriverInstallOptions {
  readonly baseDir: string;
  readonly release?: ComputerDriverRelease | null;
}

const DOWNLOAD_TIMEOUT = "15 minutes";
const STAGING_STALE_AFTER_MS = 60 * 60_000;
/** How much more must arrive before the settings page hears about it. */
const PROGRESS_STEP_BYTES = 1_000_000;

const wrapFailure = (detail: string) => (cause: unknown) =>
  isInstallError(cause) ? cause : new ComputerDriverInstallError({ detail, cause });

export const makeComputerDriverInstall = Effect.fn("ComputerDriverInstall.make")(function* (
  options: ComputerDriverInstallOptions,
) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const http = yield* HttpClient.HttpClient;
  // The download belongs to the service, so it finishes when the call that needed it is gone.
  const serviceScope = yield* Effect.scope;
  const release =
    options.release === undefined
      ? computerDriverRelease(yield* HostProcess.Platform, yield* HostProcess.Architecture)
      : options.release;

  if (release === null) {
    const unsupported: ComputerUseDriver = { status: "unsupported" };
    return ComputerDriverInstall.of({
      executable: Effect.fail(new ComputerDriverUnsupportedError()),
      start: Effect.void,
      state: Effect.succeed(unsupported),
      changes: Stream.make(unsupported),
    });
  }

  const installRoot = path.join(options.baseDir, "tools", "cua-driver", release.platform);
  const installedPath = path.join(installRoot, release.version, EXECUTABLE);
  const ready: ComputerUseDriver = { status: "ready", version: release.version };

  const isInstalled = fs.stat(installedPath).pipe(
    Effect.map((info) => info.type === "File"),
    Effect.orElseSucceed(() => false),
  );

  const state = yield* SubscriptionRef.make<ComputerUseDriver>(
    (yield* isInstalled) ? ready : { status: "missing" },
  );

  const download = Effect.fn("ComputerDriverInstall.download")(
    function* (archivePath: string) {
      const response = yield* http
        .execute(HttpClientRequest.get(release.url))
        .pipe(Effect.flatMap(HttpClientResponse.filterStatusOk));
      const hash = NodeCrypto.createHash("sha256");
      let receivedBytes = 0;
      let reportedBytes = 0;
      yield* response.stream.pipe(
        Stream.tap((chunk) =>
          Effect.suspend(() => {
            receivedBytes += chunk.byteLength;
            if (receivedBytes > release.bytes) {
              return Effect.fail(
                new ComputerDriverInstallError({
                  detail: "The download was larger than the release Nabla checked.",
                }),
              );
            }
            hash.update(chunk);
            if (receivedBytes - reportedBytes < PROGRESS_STEP_BYTES) return Effect.void;
            reportedBytes = receivedBytes;
            return SubscriptionRef.set(state, {
              status: "installing",
              receivedBytes,
              totalBytes: release.bytes,
            });
          }),
        ),
        Stream.run(fs.sink(archivePath, { flag: "wx", mode: 0o600 })),
      );
      if (receivedBytes !== release.bytes || hash.digest("hex") !== release.sha256) {
        return yield* new ComputerDriverInstallError({
          detail: "The download is not the release Nabla checked, so nothing was installed.",
        });
      }
    },
    Effect.timeout(DOWNLOAD_TIMEOUT),
    Effect.mapError(wrapFailure("The download from github.com failed. Check the network.")),
  );

  const extract = Effect.fn("ComputerDriverInstall.extract")(
    function* (archivePath: string, destination: string) {
      const archive = yield* openZipArchive(
        archivePath,
        (detail, cause) => new ComputerDriverInstallError({ detail, cause }),
      );
      yield* fs.makeDirectory(destination);
      const kept = new Set<string>();
      for (;;) {
        const entry = yield* archive.next;
        if (!entry) break;
        const name = entry.fileName.startsWith(release.root)
          ? entry.fileName.slice(release.root.length)
          : null;
        // Only the known names leave the archive, so none of its paths reach the disk.
        if (name === null || !KEPT_FILES.has(name) || kept.has(name)) continue;
        if (
          (entry.generalPurposeBitFlag & 1) !== 0 ||
          (entry.compressionMethod !== 0 && entry.compressionMethod !== 8)
        ) {
          return yield* new ComputerDriverInstallError({
            detail: "The archive is packed in a way Nabla cannot read.",
          });
        }
        kept.add(name);
        yield* Effect.gen(function* () {
          const readable = yield* archive.streamEntry(entry);
          yield* EffectNodeStream.fromReadable<Uint8Array, ComputerDriverInstallError>({
            evaluate: () => readable,
            onError: wrapFailure("Could not unpack the download."),
          }).pipe(Stream.run(fs.sink(path.join(destination, name), { flag: "wx" })));
        }).pipe(Effect.scoped);
      }
      // The licence travels with the program.
      if (kept.size !== KEPT_FILES.size) {
        return yield* new ComputerDriverInstallError({
          detail: "The archive does not hold the files Nabla expects.",
        });
      }
    },
    Effect.scoped,
    Effect.mapError(wrapFailure("Could not unpack the download. Check the free disk space.")),
  );

  const install = Effect.gen(function* () {
    yield* Effect.gen(function* () {
      yield* fs.makeDirectory(installRoot, { recursive: true });
      // Staging shares the install root's disk, so publishing is one rename.
      const staging = yield* fs.makeTempDirectoryScoped({
        directory: installRoot,
        prefix: ".install-",
      });
      const archivePath = path.join(staging, "download.zip");
      const unpacked = path.join(staging, "driver");
      yield* download(archivePath);
      yield* extract(archivePath, unpacked);
      const destination = path.join(installRoot, release.version);
      yield* fs.remove(destination, { recursive: true, force: true });
      yield* fs.rename(unpacked, destination);
    }).pipe(Effect.scoped);
    // Another engine that shares this home may be downloading, or running an older version.
    const now = yield* Clock.currentTimeMillis;
    for (const name of yield* fs.readDirectory(installRoot)) {
      if (name === release.version) continue;
      const target = path.join(installRoot, name);
      yield* Effect.gen(function* () {
        if (name.startsWith(".install-")) {
          const modifiedAt = Option.match((yield* fs.stat(target)).mtime, {
            onNone: () => now,
            onSome: (date) => date.getTime(),
          });
          if (now - modifiedAt < STAGING_STALE_AFTER_MS) return;
        }
        yield* fs.remove(target, { recursive: true, force: true });
      }).pipe(
        Effect.catch((cause) =>
          Effect.logWarning("Could not remove an old computer use driver.", { name, cause }),
        ),
      );
    }
    return installedPath;
  }).pipe(
    Effect.mapError(wrapFailure("Could not save the driver in Nabla's folder.")),
    Effect.withSpan("ComputerDriverInstall.install"),
  );

  const gate = yield* Semaphore.make(1);
  let underWay: Deferred.Deferred<string, ComputerDriverInstallError> | null = null;

  const begin = gate.withPermit(
    Effect.gen(function* () {
      if (underWay !== null) return underWay;
      const done = yield* Deferred.make<string, ComputerDriverInstallError>();
      if (yield* isInstalled) {
        yield* SubscriptionRef.set(state, ready);
        yield* Deferred.succeed(done, installedPath);
        return done;
      }
      underWay = done;
      yield* SubscriptionRef.set(state, {
        status: "installing",
        receivedBytes: 0,
        totalBytes: release.bytes,
      });
      yield* install.pipe(
        Effect.onExit((exit) =>
          gate
            .withPermit(
              Effect.suspend(() => {
                underWay = null;
                return SubscriptionRef.set(
                  state,
                  Exit.isSuccess(exit)
                    ? ready
                    : {
                        status: "failed",
                        message: Option.match(Cause.findErrorOption(exit.cause), {
                          onNone: () => "The download stopped.",
                          onSome: (error) => error.message,
                        }),
                      },
                );
              }),
            )
            .pipe(Effect.andThen(Deferred.done(done, exit))),
        ),
        Effect.tapCause((cause) =>
          Effect.logWarning("Could not install the computer use driver.", { cause }),
        ),
        Effect.ignoreCause,
        Effect.interruptible,
        Effect.forkIn(serviceScope),
      );
      return done;
    }),
  );

  return ComputerDriverInstall.of({
    executable: Effect.flatMap(begin, Deferred.await),
    start: Effect.asVoid(begin),
    state: SubscriptionRef.get(state),
    changes: SubscriptionRef.changes(state),
  });
});
