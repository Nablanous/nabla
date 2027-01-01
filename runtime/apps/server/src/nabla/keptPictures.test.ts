import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import { symlinksSupported } from "@nabla-engine/shared/testing/symlinks";
import { describe, expect, it } from "@effect/vitest";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import * as TestClock from "effect/testing/TestClock";

import * as ServerConfig from "../config.ts";
import {
  KEPT_PICTURE_MAX_FILE_BYTES,
  KEPT_PICTURES_DIR,
  KEPT_PICTURES_MAX_MARKDOWN_IMAGES,
  KEPT_PICTURES_MAX_TOTAL_BYTES,
  extractMarkdownPicturePaths,
  make as makeKeptPictures,
  type KeptPicturesOptions,
} from "./keptPictures.ts";

const makeTestEnv = (options?: KeptPicturesOptions) =>
  Effect.gen(function* () {
    const config = yield* ServerConfig.ServerConfig;
    const fs = yield* FileSystem.FileSystem;
    const path = yield* Path.Path;
    const workDir = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-kept-pictures-work-" });
    const service = yield* makeKeptPictures(options);
    return { config, fs, path, workDir, service };
  });

const layerBase = ServerConfig.ServerConfig.layerTest(process.cwd(), {
  prefix: "nabla-kept-pictures-test-",
}).pipe(Layer.provideMerge(Layer.mergeAll(NodeServices.layer, NodeCrypto.layer)));

describe("keptPictures", () => {
  it.effect("keeps a picture after deletion, replaces on re-keep, and isolates threads", () =>
    Effect.gen(function* () {
      const { fs, path, workDir, service } = yield* makeTestEnv();
      const imagePath = path.join(workDir, "shot.png");
      const firstBytes = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 1, 2, 3]);
      const newerBytes = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 9, 8, 7, 6]);

      yield* fs.writeFile(imagePath, firstBytes);
      yield* service.keep({ threadId: "thread-1", path: imagePath });

      // Keeping the same path again replaces the copy with the latest bytes.
      yield* fs.writeFile(imagePath, newerBytes);
      yield* service.keep({ threadId: "thread-1", path: imagePath });

      // Delete the original file; thread-1 still finds the newest copy, thread-2 does not.
      yield* fs.remove(imagePath);

      const found = yield* service.find({ threadId: "thread-1", path: imagePath });
      expect(found).not.toBeNull();
      expect(new Uint8Array(yield* fs.readFile(found!))).toEqual(newerBytes);
      expect(yield* service.find({ threadId: "thread-2", path: imagePath })).toBeNull();

      if ((yield* HostProcess.Platform) === "win32") {
        const altPath = imagePath.replaceAll("\\", "/").toUpperCase();
        expect(yield* service.find({ threadId: "thread-1", path: altPath })).toBe(found);
      }
    }).pipe(Effect.provide(layerBase)),
  );

  it.effect(
    "refuses network, internal, excluded, folder, text, relative, and oversized paths without reading network paths",
    () =>
      Effect.gen(function* () {
        const config = yield* ServerConfig.ServerConfig;
        const baseFs = yield* FileSystem.FileSystem;
        const path = yield* Path.Path;
        const workDir = yield* baseFs.makeTempDirectoryScoped({
          prefix: "nabla-kept-pictures-guards-",
        });
        const touchedPaths: Array<string> = [];
        const recordingFs = FileSystem.FileSystem.of({
          ...baseFs,
          realPath: (target) => {
            touchedPaths.push(target);
            return baseFs.realPath(target);
          },
          stat: (target) => {
            touchedPaths.push(target);
            return baseFs.stat(target);
          },
          open: (target, options) => {
            touchedPaths.push(target);
            return baseFs.open(target, options);
          },
        });

        const service = yield* makeKeptPictures().pipe(
          Effect.provideService(FileSystem.FileSystem, recordingFs),
        );

        // Network paths must never touch the filesystem.
        for (const networkPath of [
          "//attacker.test/share/shot.png",
          "\\\\attacker.test\\share\\shot.png",
        ]) {
          yield* service.keep({ threadId: "thread-1", path: networkPath });
          expect(yield* service.find({ threadId: "thread-1", path: networkPath })).toBeNull();
        }
        expect(touchedPaths.filter((p) => p.includes("attacker.test"))).toEqual([]);

        // Server-internal paths (secrets and database).
        const secretPng = path.join(config.secretsDir, "token.png");
        yield* baseFs.makeDirectory(config.secretsDir, { recursive: true });
        yield* baseFs.writeFileString(secretPng, "secret");
        yield* service.keep({ threadId: "thread-1", path: secretPng });
        expect(yield* service.find({ threadId: "thread-1", path: secretPng })).toBeNull();

        if (symlinksSupported) {
          const secretLink = path.join(workDir, "secret-link.png");
          yield* baseFs.symlink(secretPng, secretLink);
          yield* service.keep({ threadId: "thread-1", path: secretLink });
          expect(yield* service.find({ threadId: "thread-1", path: secretLink })).toBeNull();
        }

        // Paths already inside kept-pictures or attachmentsDir are skipped.
        const attachmentPng = path.join(config.attachmentsDir, "attached.png");
        yield* baseFs.writeFileString(attachmentPng, "attached");
        yield* service.keep({ threadId: "thread-1", path: attachmentPng });
        expect(yield* service.find({ threadId: "thread-1", path: attachmentPng })).toBeNull();

        const alreadyKept = path.join(config.stateDir, KEPT_PICTURES_DIR, "other", "a.png");
        yield* baseFs.makeDirectory(path.dirname(alreadyKept), { recursive: true });
        yield* baseFs.writeFileString(alreadyKept, "kept");
        yield* service.keep({ threadId: "thread-1", path: alreadyKept });
        expect(yield* service.find({ threadId: "thread-1", path: alreadyKept })).toBeNull();

        // Folder, text file, relative path, and > 10 MB file are refused.
        const folderPng = path.join(workDir, "folder.png");
        yield* baseFs.makeDirectory(folderPng);
        yield* service.keep({ threadId: "thread-1", path: folderPng });
        expect(yield* service.find({ threadId: "thread-1", path: folderPng })).toBeNull();

        const textFile = path.join(workDir, "notes.txt");
        yield* baseFs.writeFileString(textFile, "plain text");
        yield* service.keep({ threadId: "thread-1", path: textFile });
        expect(yield* service.find({ threadId: "thread-1", path: textFile })).toBeNull();

        yield* service.keep({ threadId: "thread-1", path: "relative/shot.png" });
        expect(yield* service.find({ threadId: "thread-1", path: "relative/shot.png" })).toBeNull();

        const oversizedPng = path.join(workDir, "huge.png");
        yield* baseFs.writeFile(oversizedPng, new Uint8Array(KEPT_PICTURE_MAX_FILE_BYTES + 1));
        yield* service.keep({ threadId: "thread-1", path: oversizedPng });
        expect(yield* service.find({ threadId: "thread-1", path: oversizedPng })).toBeNull();
      }).pipe(Effect.provide(layerBase)),
  );

  it.effect("evicts oldest copies when over the total limit without rescanning every write", () =>
    Effect.gen(function* () {
      const config = yield* ServerConfig.ServerConfig;
      const baseFs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const workDir = yield* baseFs.makeTempDirectoryScoped({
        prefix: "nabla-kept-pictures-evict-",
      });
      const keptRoot = path.resolve(path.join(config.stateDir, KEPT_PICTURES_DIR));
      let rootScans = 0;
      const countingFs = FileSystem.FileSystem.of({
        ...baseFs,
        readDirectory: (target, options) => {
          if (path.resolve(target) === keptRoot) rootScans += 1;
          return baseFs.readDirectory(target, options);
        },
      });

      expect(KEPT_PICTURES_MAX_TOTAL_BYTES).toBe(300 * 1024 * 1024);
      const service = yield* makeKeptPictures({ maxTotalBytes: 250 }).pipe(
        Effect.provideService(FileSystem.FileSystem, countingFs),
      );

      const first = path.join(workDir, "first.png");
      const second = path.join(workDir, "second.png");
      const third = path.join(workDir, "third.png");
      yield* baseFs.writeFile(first, new Uint8Array(100).fill(1));
      yield* baseFs.writeFile(second, new Uint8Array(100).fill(2));
      yield* baseFs.writeFile(third, new Uint8Array(100).fill(3));

      yield* TestClock.adjust("1 second");
      yield* service.keep({ threadId: "thread-a", path: first });
      yield* TestClock.adjust("1 second");
      yield* service.keep({ threadId: "thread-b", path: second });
      yield* TestClock.adjust("1 second");
      // Total becomes 300 > 250, so the oldest copy (first) is evicted.
      yield* service.keep({ threadId: "thread-a", path: third });

      expect(yield* service.find({ threadId: "thread-a", path: first })).toBeNull();
      expect(yield* service.find({ threadId: "thread-b", path: second })).not.toBeNull();
      expect(yield* service.find({ threadId: "thread-a", path: third })).not.toBeNull();
      expect(rootScans).toBe(1);
    }).pipe(Effect.provide(layerBase)),
  );

  it.effect("forget removes only the deleted chat's kept pictures", () =>
    Effect.gen(function* () {
      const { fs, path, workDir, service } = yield* makeTestEnv();
      const shotA = path.join(workDir, "a.png");
      const shotB = path.join(workDir, "b.png");
      yield* fs.writeFileString(shotA, "image-a");
      yield* fs.writeFileString(shotB, "image-b");

      yield* service.keep({ threadId: "thread-a", path: shotA });
      yield* service.keep({ threadId: "thread-b", path: shotB });
      yield* service.forget("thread-a");

      expect(yield* service.find({ threadId: "thread-a", path: shotA })).toBeNull();
      expect(yield* service.find({ threadId: "thread-b", path: shotB })).not.toBeNull();
    }).pipe(Effect.provide(layerBase)),
  );

  it("extracts absolute and file:// Markdown picture paths, skipping unsafe forms and capping at 20", () => {
    const markdown = [
      "![unix](/tmp/one.png)",
      "![win-forward](C:/Users/me/two.jpg)",
      "![win-back](C:\\Users\\me\\three.webp)",
      "![win-spaces](<C:\\Users\\me\\my shots\\four 4.png>)",
      "![unix-spaces](</tmp/my shots/five 5.gif>)",
      "![file-win](file:///C:/Users/me/my%20shots/six.png)",
      "![file-unix](file:///tmp/seven.svg)",
      "![dup](C:\\Users\\me\\two.jpg)",
      "![web](https://example.com/nope.png)",
      "![relative](./nope.png)",
      "![unc](//attacker.test/share/nope.png)",
      "![file-unc](file://attacker.test/share/nope.png)",
      "![not-image](/tmp/notes.txt)",
      "```md",
      "![in-code](/tmp/code-block.png)",
      "```",
    ].join("\n\n");

    expect(extractMarkdownPicturePaths(markdown)).toEqual([
      "/tmp/one.png",
      "C:/Users/me/two.jpg",
      "C:\\Users\\me\\three.webp",
      "C:\\Users\\me\\my shots\\four 4.png",
      "/tmp/my shots/five 5.gif",
      "C:/Users/me/my shots/six.png",
      "/tmp/seven.svg",
    ]);

    const many = Array.from({ length: 25 }, (_, i) => `![p${i}](/tmp/pic-${i}.png)`).join("\n");
    const extracted = extractMarkdownPicturePaths(many);
    expect(extracted).toHaveLength(KEPT_PICTURES_MAX_MARKDOWN_IMAGES);
    expect(extracted[0]).toBe("/tmp/pic-0.png");
    expect(extracted[19]).toBe("/tmp/pic-19.png");
  });
});
