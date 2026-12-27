/**
 * Windows looks for a program named without a path in the current folder before PATH, so a folder
 * somebody else made can hold a `git.exe` that runs in place of the real one (D821). One variable
 * turns that off for this process and its worker threads, for cmd.exe, and for every child that
 * inherits it: an agent installed by npm starts through a `.cmd` that calls `node` by name.
 * Windows only asks whether the variable has a value.
 *
 * Nabla's Python side sets the same name and value (`backend/_program_lookup.py`).
 */
export const PROGRAM_LOOKUP_SWITCH = "NoDefaultCurrentDirectoryInExePath";

/** Marks the switch as Nabla's. One the person turned on has another value and stays theirs. */
export const SWITCHED_BY_NABLA = "nabla";

export function ignoreProgramsInCurrentFolder(
  env: NodeJS.ProcessEnv,
  platform: NodeJS.Platform,
): void {
  if (platform === "win32" && !env[PROGRAM_LOOKUP_SWITCH]) {
    env[PROGRAM_LOOKUP_SWITCH] = SWITCHED_BY_NABLA;
  }
}

/** A person's shell and editor find programs the way they always did, so they do without it. */
export function withoutProgramLookupSwitch(env: NodeJS.ProcessEnv): NodeJS.ProcessEnv {
  const name = PROGRAM_LOOKUP_SWITCH.toUpperCase();
  return Object.fromEntries(
    Object.entries(env).filter(
      ([key, value]) => value !== SWITCHED_BY_NABLA || key.toUpperCase() !== name,
    ),
  );
}
