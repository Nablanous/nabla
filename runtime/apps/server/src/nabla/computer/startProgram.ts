import * as HostProcess from "@nabla-engine/shared/HostProcess";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Path from "effect/Path";

import { WindowsVerbatimSpawn } from "../../process/windowsVerbatimSpawn.ts";
import { programPath } from "./computerPolicy.ts";
import { ComputerUseError } from "./ComputerUseError.ts";
import type { DriverApp } from "./driverReplies.ts";

/** Whether an app starts with arguments, as in `"C:\Discord\Update.exe" --processStart Discord.exe`. */
const hasArguments = (launchPath: string, program: string) =>
  launchPath.replaceAll('"', "").trim().length > program.trim().length;

/**
 * Starts a desktop app through Explorer. What the driver or the engine started itself would belong
 * to Nabla, and would end with it: with the work a person has not saved.
 */
export const makeStartProgram = Effect.gen(function* () {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const environment = yield* HostProcess.Environment;
  const spawn = yield* WindowsVerbatimSpawn;
  const explorer = `${environment.SYSTEMROOT ?? environment.windir ?? "C:\\Windows"}\\explorer.exe`;
  const startMenus = [environment.APPDATA, environment.ProgramData]
    .filter((folder) => folder !== undefined && folder !== "")
    .map((folder) => path.join(folder!, "Microsoft", "Windows", "Start Menu", "Programs"));

  /** Apps are listed by the names of their shortcuts, and only those hold the arguments. */
  const shortcutOf = Effect.fn("startProgram.shortcutOf")(function* (name: string) {
    const wanted = `${name}.lnk`.toLowerCase();
    for (const folder of startMenus) {
      const files = yield* fs
        .readDirectory(folder, { recursive: true })
        .pipe(Effect.orElseSucceed((): ReadonlyArray<string> => []));
      const found = files.find((file) => path.basename(file).toLowerCase() === wanted);
      if (found !== undefined) return path.join(folder, found);
    }
    return undefined;
  });

  return Effect.fn("startProgram")(function* (app: DriverApp) {
    const launchPath = app.launch_path ?? "";
    const program = programPath(launchPath);
    if (program === undefined) {
      return yield* new ComputerUseError({
        detail: `Nabla cannot start ${app.name}. The person can open it.`,
      });
    }
    const target = hasArguments(launchPath, program)
      ? ((yield* shortcutOf(app.name)) ?? program)
      : program;
    yield* spawn(explorer, [`"${target}"`]).pipe(
      Effect.mapError(
        ({ message }) => new ComputerUseError({ detail: `Could not open ${app.name}. ${message}` }),
      ),
    );
  });
});
