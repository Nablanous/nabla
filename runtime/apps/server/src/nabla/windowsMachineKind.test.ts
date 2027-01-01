import * as HostProcess from "@nabla-engine/shared/HostProcess";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import { ChildProcessSpawner } from "effect/process";

import { detectServerEnvironmentMachineKind } from "../environment/ServerEnvironmentMachine.ts";
import * as ProcessRunner from "../processRunner.ts";

const bios = (values: Readonly<Record<string, readonly [string, string]>>) =>
  [
    "",
    "HKEY_LOCAL_MACHINE\\HARDWARE\\DESCRIPTION\\System\\BIOS",
    ...Object.entries(values).map(([name, [type, value]]) => `    ${name}    ${type}    ${value}`),
    "",
  ].join("\r\n");

const machine = (enclosure: string | null, product = "Example Book 15", vendor = "Example Inc.") =>
  bios({
    BiosMajorRelease: ["REG_DWORD", "0x5"],
    ...(enclosure === null ? {} : { EnclosureType: ["REG_DWORD", enclosure] as const }),
    SystemManufacturer: ["REG_SZ", vendor],
    SystemProductName: ["REG_SZ", product],
  });

it.effect.each([
  ["a tower", machine("0x3"), 0, "desktop"],
  ["a mini PC", machine("0x23"), 0, "desktop"],
  ["a notebook", machine("0xa"), 0, "laptop"],
  ["a convertible whose case has a lock", machine("0x9f"), 0, "laptop"],
  ["a rack server", machine("0x17"), 0, "server"],
  ["a virtual machine", machine("0x3", "Virtual Machine", "Microsoft Corporation"), 0, "cloud"],
  ["an unknown enclosure", machine("0x2"), 0, null],
  ["no enclosure", machine(null), 0, null],
  ["a refused question", "", 1, null],
] as const)("tells what kind of computer Windows runs on: %s", ([, stdout, code, kind]) =>
  Effect.gen(function* () {
    const asked: Array<string> = [];
    const runner = ProcessRunner.ProcessRunner.of({
      run: (input) => {
        asked.push([input.command, ...input.args].join(" "));
        return Effect.succeed({
          stdout,
          stderr: "",
          code: ChildProcessSpawner.ExitCode(code),
          timedOut: false,
          stdoutTruncated: false,
          stderrTruncated: false,
          stdoutInvalidUtf8: false,
          stderrInvalidUtf8: false,
        });
      },
    });
    const found = yield* detectServerEnvironmentMachineKind().pipe(
      Effect.provide(
        Layer.mergeAll(NodeServices.layer, Layer.succeed(ProcessRunner.ProcessRunner, runner)),
      ),
      Effect.provideService(HostProcess.Platform, "win32"),
    );
    expect(found).toBe(kind);
    expect(asked).toHaveLength(1);
    expect(asked[0]).toMatch(
      /\\System32\\reg\.exe query HKLM\\HARDWARE\\DESCRIPTION\\System\\BIOS$/u,
    );
  }),
);
