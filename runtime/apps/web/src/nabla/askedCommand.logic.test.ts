import { describe, expect, it } from "vite-plus/test";

import { askedCommand } from "./askedCommand.logic";

const POWERSHELL = String.raw`"C:\\WINDOWS\\System32\\WindowsPowerShell\\v1.0\\powershell.exe"`;

describe("askedCommand", () => {
  it.each([
    [`${POWERSHELL} -Command 'npm test'`, "npm test"],
    [`/bin/zsh -lc 'npm test'`, "npm test"],
  ])("leaves out the system's own shell in %j", (line, shown) => {
    expect(askedCommand(line)).toBe(shown);
  });

  it.each([
    "npm test",
    String.raw`"C:\\Users\\me\\shop\\powershell.exe" -Command 'npm test'`,
    "powershell.exe -Command 'npm test'",
    `${POWERSHELL} -ExecutionPolicy Bypass -Command 'npm test'`,
    `${POWERSHELL} -Command 'npm test' && whoami`,
  ])("shows all of %j", (line) => {
    expect(askedCommand(line)).toBe(line);
  });
});
