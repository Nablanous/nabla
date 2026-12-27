import { commandDisplayText } from "@nabla-engine/client-runtime/work-log/command-label";

/** The system's own shell, started for one command and nothing else. */
const SYSTEM_SHELL =
  /^(?:"?[a-z]:\\{1,2}windows\\{1,2}system32\\{1,2}windowspowershell\\{1,2}v1\.0\\{1,2}powershell\.exe"? -command|\/bin\/(?:ba|z)?sh -l?c) /iu;

/**
 * The command a person is asked to allow. Codex hands each one to the system's own shell and asks
 * with the whole line. Any other program, place or option stays in sight, as it is part of what the
 * person allows.
 */
export const askedCommand = (line: string): string =>
  SYSTEM_SHELL.test(line) ? commandDisplayText(line) : line;
