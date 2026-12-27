import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, describe, it } from "@effect/vitest";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import * as ConfigProvider from "effect/ConfigProvider";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import * as Sink from "effect/Sink";
import * as Stream from "effect/Stream";
import { ChildProcess, ChildProcessSpawner } from "effect/process";

import * as ExternalLauncher from "../process/externalLauncher.ts";
import { WindowsVerbatimSpawn } from "../process/windowsVerbatimSpawn.ts";
import { openingOf, opensAsDocument, withoutPosition } from "./openedFiles.ts";

const windowsHost = HostProcess.Platform.defaultValue() === "win32";
const backslashed = (path: string) => path.replaceAll("/", "\\");

const finished = (stdout: string) =>
  ChildProcessSpawner.makeHandle({
    pid: ChildProcessSpawner.ProcessId(1),
    exitCode: Effect.succeed(ChildProcessSpawner.ExitCode(0)),
    isRunning: Effect.succeed(false),
    kill: () => Effect.void,
    unref: Effect.succeed(Effect.void),
    stdin: Sink.drain,
    stdout: Stream.make(new TextEncoder().encode(stdout)),
    stderr: Stream.empty,
    all: Stream.empty,
    getInputFd: () => Sink.drain,
    getOutputFd: () => Stream.empty,
  });

/** What the system is asked for when File Explorer, Finder or Files is the editor; nothing starts. */
const askedFor = Effect.fnUntraced(function* (
  platform: "win32" | "darwin" | "linux",
  targets: ReadonlyArray<string>,
) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const tools = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-engine-open-tools-" });
  const powershell = `${tools}\\System32\\WindowsPowerShell\\v1.0\\powershell.exe`;
  yield* fs.makeDirectory(path.dirname(powershell), { recursive: true });
  for (const tool of [
    powershell,
    ...["explorer.EXE", "open", "xdg-open", "xdg-mime"].map((name) => path.join(tools, name)),
  ]) {
    yield* fs.writeFileString(tool, "", { mode: 0o755 });
  }

  const asked: string[] = [];
  const layerSpawner = Layer.succeed(
    ChildProcessSpawner.ChildProcessSpawner,
    ChildProcessSpawner.make((command) =>
      Effect.sync(() => {
        if (!ChildProcess.isStandardCommand(command)) throw new Error("Expected one command");
        if (command.command.endsWith("reg.exe")) return finished("(Default)  REG_SZ  none\r\n");
        if (command.command === "busctl") return finished("");
        if (command.command === "xdg-mime") return finished("org.gnome.Nautilus.desktop\n");
        asked.push(
          command.command === powershell
            ? Buffer.from(String(command.args.at(-1)), "base64").toString("utf16le")
            : [command.command, ...command.args].join(" "),
        );
        return finished("");
      }),
    ),
  );
  yield* Effect.gen(function* () {
    const launcher = yield* ExternalLauncher.ExternalLauncher;
    for (const cwd of targets) yield* launcher.launchEditor({ editor: "file-manager", cwd });
  }).pipe(
    Effect.provideService(WindowsVerbatimSpawn, (_explorer, args) =>
      Effect.sync(() => {
        asked.push(args.join(" "));
      }),
    ),
    Effect.provide(
      Layer.mergeAll(
        ExternalLauncher.layer.pipe(Layer.provide(Layer.merge(NodeServices.layer, layerSpawner))),
        Layer.succeed(HostProcess.Platform, platform),
        ConfigProvider.layer(
          ConfigProvider.fromEnv({
            env: {
              // The colon of a drive letter would split a macOS or Linux PATH.
              PATH: platform === "win32" ? tools : path.relative("", tools),
              PATHEXT: ".EXE",
              SYSTEMROOT: tools,
              DISPLAY: ":0",
            },
          }),
        ),
      ),
    ),
  );
  return asked;
});

describe("a path a person opens to look at", () => {
  it("opens in its own app only when that app shows it", () => {
    for (const name of [
      ...["notes.txt", "README.md", "server.log", "data.CSV", "keybindings.json", "site.html"],
      ...["photo.PNG", "logo.svg", "clip.mp4", "voice.mp3", "report.pdf", "plan.docx", "v1.2.pdf"],
    ]) {
      assert.isTrue(opensAsDocument(`C:\\repo\\${name}`), name);
      assert.isTrue(opensAsDocument(`/repo/${name}`), name);
    }
    for (const name of [
      // Windows, macOS and Linux start these, or hand them to an interpreter that may be installed.
      ...["index.js", "run.BAT", "run.cmd", "run.vbs", "run.wsf", "page.hta", "run.ps1", "app.exe"],
      ...["notes.txt.lnk", "site.url", "tool.py", "tool.sh", "tool.jsx", "tool.jar", "book.xlsm"],
      ...["run.command", "shell.terminal", "app.desktop", "setup", "Makefile"],
      // Another spelling of a script, or a name that is only an extension.
      ...["index.js.", "index.js::$DATA", "notes.txt:index.js", "notes.txt ", ".js", ".txt"],
      "notes.txt\\index.js",
      "",
    ]) {
      assert.isFalse(opensAsDocument(`C:\\repo\\${name}`), name);
      assert.isFalse(opensAsDocument(`/repo/${name}`), name);
    }
  });

  it.effect("is not a document when it is a link to something else", () =>
    Effect.gen(function* () {
      const linkTo = (real: string) =>
        openingOf("/repo/notes.txt").pipe(
          Effect.provide(
            FileSystem.layerNoop({
              realPath: () => Effect.succeed(real),
              stat: () => Effect.succeed({ type: "File" } as FileSystem.File.Info),
            }),
          ),
        );
      assert.equal(yield* linkTo("/repo/docs/notes.md"), "document");
      assert.equal(yield* linkTo("/repo/run.command"), "selected");
    }),
  );

  it.effect.each(["win32", "darwin", "linux"] as const)("starts no file on %s", (platform) =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const folder = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-engine-open-" });
      const [script, program, shortcut, notes, directory] = [
        "index.js",
        "setup",
        "notes.txt.lnk",
        "notes.txt",
        "next.js",
      ].map((name) => path.join(folder, name)) as [string, string, string, string, string];
      for (const file of [script, program, shortcut, notes]) yield* fs.writeFileString(file, "");
      yield* fs.makeDirectory(directory);

      const shown = (file: string) =>
        platform === "win32"
          ? `/select,"${backslashed(file)}"`
          : platform === "darwin"
            ? `open -R ${file}`
            : `xdg-open ${folder}`;
      const opened = (file: string) =>
        platform === "win32"
          ? `Invoke-Item -LiteralPath '${backslashed(file)}'`
          : `${platform === "darwin" ? "open" : "xdg-open"} ${file}`;
      assert.deepEqual(yield* askedFor(platform, [script, program, shortcut, notes, directory]), [
        shown(script),
        shown(program),
        shown(shortcut),
        opened(notes),
        // Windows opens this spelling only while it is a folder.
        opened(platform === "win32" ? `${directory}\\` : directory),
      ]);
    }).pipe(Effect.scoped, Effect.provide(NodeServices.layer)),
  );

  it.effect.each(["win32", "darwin", "linux"] as const)(
    "opens the file of a link that names a line on %s",
    (platform) =>
      Effect.gen(function* () {
        const fs = yield* FileSystem.FileSystem;
        const path = yield* Path.Path;
        const folder = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-engine-open-" });
        const [notes, script] = ["notes.txt", "index.js"].map((name) =>
          path.join(folder, name),
        ) as [string, string];
        for (const file of [notes, script]) yield* fs.writeFileString(file, "");
        const bare = yield* askedFor(platform, [notes, notes, script]);
        assert.deepEqual(
          yield* askedFor(platform, [`${notes}:12`, `${notes}:12:4`, `${script}:7`]),
          bare,
        );
      }).pipe(Effect.scoped, Effect.provide(NodeServices.layer)),
  );

  it.effect("keeps a name that really ends like a line", () =>
    Effect.gen(function* () {
      const named = (exists: boolean) =>
        withoutPosition("/repo/build:2026").pipe(
          Effect.provide(FileSystem.layerNoop({ exists: () => Effect.succeed(exists) })),
        );
      assert.equal(yield* named(true), "/repo/build:2026");
      assert.equal(yield* named(false), "/repo/build");
    }),
  );

  it.live.skipIf(!windowsHost)("starts no script that takes a folder's place after the check", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const folder = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-engine-open-" });
      const target = path.join(folder, "next.js");
      const ran = path.join(folder, "ran.txt");
      yield* fs.makeDirectory(target);
      const [source] = yield* askedFor("win32", [target]);
      yield* fs.remove(target, { recursive: true });
      yield* fs.writeFileString(
        target,
        `new ActiveXObject("Scripting.FileSystemObject").CreateTextFile(${JSON.stringify(ran)}).Close();`,
      );
      const spawner = yield* ChildProcessSpawner.ChildProcessSpawner;
      const exitCode = yield* spawner.exitCode(
        ChildProcess.make(
          "powershell.exe",
          [
            "-NoProfile",
            "-NonInteractive",
            "-EncodedCommand",
            Buffer.from(source!, "utf16le").toString("base64"),
          ],
          { stdin: "ignore", stdout: "ignore", stderr: "ignore" },
        ),
      );
      assert.equal(exitCode, 1);
      assert.isFalse(yield* fs.exists(ran));
    }).pipe(Effect.scoped, Effect.provide(NodeServices.layer)),
  );
});
