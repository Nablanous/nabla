// @effect-diagnostics nodeBuiltinImport:off - starts the real entry file in a prepared folder.
import * as NodeChildProcess from "node:child_process";
import * as NodeFS from "node:fs";
import * as NodeOS from "node:os";
import * as NodePath from "node:path";
import * as NodeURL from "node:url";

import { describe, expect, it } from "vite-plus/test";

import {
  ignoreProgramsInCurrentFolder,
  PROGRAM_LOOKUP_SWITCH,
  SWITCHED_BY_NABLA,
  withoutProgramLookupSwitch,
} from "./programLookup.ts";

describe("programs in the current folder", () => {
  it("are ignored on Windows only, and a switch the person turned on stays theirs", () => {
    const after = (env: NodeJS.ProcessEnv, platform: NodeJS.Platform) => {
      ignoreProgramsInCurrentFolder(env, platform);
      return env;
    };
    expect(after({ PATH: "C:\\bin" }, "win32")).toEqual({
      PATH: "C:\\bin",
      [PROGRAM_LOOKUP_SWITCH]: SWITCHED_BY_NABLA,
    });
    expect(after({ [PROGRAM_LOOKUP_SWITCH]: "1" }, "win32")).toEqual({
      [PROGRAM_LOOKUP_SWITCH]: "1",
    });
    expect(after({ PATH: "/usr/bin" }, "linux")).toEqual({ PATH: "/usr/bin" });
  });

  it("are found again by a person's shell unless the person turned the switch on", () => {
    // Python hands the engine its environment with the names in upper case.
    for (const name of [PROGRAM_LOOKUP_SWITCH, PROGRAM_LOOKUP_SWITCH.toUpperCase()]) {
      expect(withoutProgramLookupSwitch({ PATH: "C:\\bin", [name]: SWITCHED_BY_NABLA })).toEqual({
        PATH: "C:\\bin",
      });
      expect(withoutProgramLookupSwitch({ [name]: "1" })).toEqual({ [name]: "1" });
    }
    expect(withoutProgramLookupSwitch({ OTHER: SWITCHED_BY_NABLA })).toEqual({
      OTHER: SWITCHED_BY_NABLA,
    });
  });

  it.skipIf(process.platform !== "win32")(
    "never stand in for a program the running engine starts by name",
    () => {
      const root = NodeFS.mkdtempSync(NodePath.join(NodeOS.tmpdir(), "nabla-engine-lookup-"));
      try {
        // Harmless stand-ins: Windows' own hostname.exe, and scripts that print one word.
        const theirs = NodePath.join(root, "theirs");
        const tools = NodePath.join(root, "tools");
        NodeFS.mkdirSync(theirs);
        NodeFS.mkdirSync(tools);
        NodeFS.copyFileSync(
          NodePath.join(process.env.SystemRoot!, "System32", "hostname.exe"),
          NodePath.join(theirs, "git.exe"),
        );
        NodeFS.writeFileSync(NodePath.join(theirs, "helper.cmd"), "@echo planted\r\n");
        NodeFS.writeFileSync(NodePath.join(tools, "helper.cmd"), "@echo real\r\n");
        // An agent installed by npm starts through a script like this one.
        const agent = NodePath.join(tools, "agent.cmd");
        NodeFS.writeFileSync(agent, "@helper\r\n");
        const probe = NodePath.join(root, "at-exit.cjs");
        NodeFS.writeFileSync(
          probe,
          `process.on("exit", () => {
            const { spawnSync } = require("node:child_process");
            const at = { cwd: ${JSON.stringify(theirs)}, encoding: "utf8" };
            const git = spawnSync("git", ["--version"], at).stdout;
            const agent = spawnSync(${JSON.stringify(`"${agent}"`)}, { ...at, shell: true }).stdout;
            process.stderr.write("\\n" + JSON.stringify({ git, agent: agent.trim() }));
          });`,
        );
        const env = Object.fromEntries(
          Object.entries(process.env).filter(
            ([name]) => name.toUpperCase() !== PROGRAM_LOOKUP_SWITCH.toUpperCase(),
          ),
        );
        const pathName = Object.keys(env).find((name) => name.toUpperCase() === "PATH")!;
        env[pathName] = `${tools};${env[pathName]}`;

        const entry = NodeURL.fileURLToPath(new URL("../bin.ts", import.meta.url));
        const ran = NodeChildProcess.spawnSync(
          process.execPath,
          ["--require", probe, entry, "acp-mcp-call"],
          { cwd: root, encoding: "utf8", env },
        );
        const found = JSON.parse(ran.stderr.trim().split("\n").at(-1)!) as Record<string, string>;
        expect(found.git).toMatch(/^git version /);
        expect(found.agent).toBe("real");
      } finally {
        NodeFS.rmSync(root, { recursive: true, force: true });
      }
    },
  );
});
