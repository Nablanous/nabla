import type { ComputerUseApp } from "@nabla-engine/contracts";

import { closeTo } from "../nameFit.ts";
import type { DriverApp, DriverWindow } from "./driverReplies.ts";
import { listedName } from "./spokenApps.ts";

/** Program names without `.exe`, in lower case. */
const BROWSERS: ReadonlySet<string> = new Set([
  "arc",
  "brave",
  "chrome",
  "chromium",
  "comet",
  "dia",
  "firefox",
  "floorp",
  "iexplore",
  "librewolf",
  "msedge",
  "opera",
  "thorium",
  "vivaldi",
  "waterfox",
  "whale",
  "zen",
]);
const PASSWORD_MANAGERS =
  /^(?:1password|alpass|bitwarden|dashlane|enpass|keepass|keeper|lastpass|nordpass|proton ?pass|roboform|stpass)/u;
/** Windows asks the person here: for a password, or whether a program may change the computer. */
const WINDOWS_PROMPTS: ReadonlySet<string> = new Set([
  "consent",
  "credentialuibroker",
  "lockapp",
  "logonui",
  "sechealthui",
  "securityhealthsystray",
  "useraccountcontrolsettings",
]);
/** A command typed here would go around the approval that the agent's own shell asks for. */
const SHELLS: ReadonlySet<string> = new Set([
  "alacritty",
  "bash",
  "cmd",
  "conemu",
  "conemu64",
  "conhost",
  "ghostty",
  "git-bash",
  "hyper",
  "kitty",
  "mintty",
  "mobaxterm",
  "openconsole",
  "powershell",
  "powershell_ise",
  "putty",
  "pwsh",
  "rio",
  "tabby",
  "termius",
  "warp",
  "wezterm",
  "wezterm-gui",
  "windowsterminal",
  "wsl",
  "wslhost",
  "wt",
  "xshell",
]);
/** `Nabla`, `Chat · Nabla` or `Nabla (Dev) - Google Chrome`, and not a page that mentions it. */
const NABLA_TITLE = /(?:^|\s[-–—·|]\s)nabla(?:\s+dev|\s*\([^)]*\))?\s*(?:$|\s[-–—·|]\s)/iu;

const FRAME_HOST = "applicationframehost.exe";

const programOf = (process: string) => process.toLowerCase().replace(/\.exe$/u, "");

/** `chrome_proxy.exe` starts the pages that a person installed as apps. */
export const isBrowser = (process: string) =>
  BROWSERS.has(programOf(process).replace(/_proxy$/u, ""));

/** A window in which an agent could answer Nabla's own questions, such as who may use an app. */
export const showsNabla = (process: string, title: string) => {
  const program = programOf(process);
  // Nabla's desktop app runs as `electron` in development, with only the thread in its title.
  return (
    /^nabla\b/u.test(program) ||
    program === "electron" ||
    (BROWSERS.has(program) && NABLA_TITLE.test(title))
  );
};

/** Why agents never use this program, whatever the person answers. */
export const refusalFor = (process: string, title: string): string | undefined => {
  const program = programOf(process);
  if (showsNabla(process, title)) return "Agents cannot use Nabla's own windows.";
  if (PASSWORD_MANAGERS.test(program)) return "Agents cannot use password managers.";
  if (WINDOWS_PROMPTS.has(program)) {
    return "Only the person answers Windows' own security questions. Ask them to.";
  }
  if (SHELLS.has(program))
    return "Run commands with your own shell tool, not in a terminal window.";
  return undefined;
};

/** The program an app starts: `C:\Tools\app.exe` out of `"C:\Tools\app.exe" --flag`. */
export const programPath = (launchPath: string) =>
  /^\s*"?([^"]*?\.exe)(?=["\s]|$)/iu.exec(launchPath)?.[1];

export const baseName = (path: string) => path.split(/[\\/]/u).at(-1) ?? path;

/** `microsoft.paint_8wekyb3d8bbwe` out of `…\WindowsApps\Microsoft.Paint_11.2_x64__8wekyb3d8bbwe\…`. */
export const packageFamily = (path: string) => {
  const match = /\\WindowsApps\\([^\\_]+)_[^\\_]+_[^\\_]+_[^\\_]*_([a-z0-9]+)\\/iu.exec(path);
  return match === null ? undefined : `${match[1]}_${match[2]}`.toLowerCase();
};

/** The app's name as most windows end their title with: `report.txt - Notepad`. */
const titleEnd = (title: string) => {
  const parts = title.split(/\s[-–—]\s/u);
  return parts.length < 2 ? undefined : parts.at(-1)?.trim() || undefined;
};

const clip = (text: string, limit: number) => text.trim().slice(0, limit).trim();

/** The file an installed app starts, or nothing for a Store app that names none. */
export const installedProgram = (app: DriverApp) =>
  baseName(programPath(app.launch_path ?? "") ?? "");

/** An installed app by the same name the person's permission is kept under. */
export const installedAppId = (app: DriverApp): ComputerUseApp => {
  const program = app.kind === "uwp" ? undefined : programPath(app.launch_path ?? "");
  const id =
    program === undefined
      ? (app.bundle_id ?? "") || app.name
      : (packageFamily(program) ?? baseName(program));
  // A program that runs without being installed is listed by its file name.
  return { id: clip(id.toLowerCase(), 200), name: clip(app.name.replace(/\.exe$/iu, ""), 120) };
};

/** `C:/Work/app.exe` as Windows writes it, or undefined for all but the full path of a program. */
export const programFileOf = (text: string) => {
  const file = text.trim().replaceAll("/", "\\");
  return /^[a-z]:\\(?!(?:.*\\)?\.{1,2}\\)[^:*?"<>|]+\.exe$/iu.test(file) ? file : undefined;
};

/** A program by where it is: another one can have the same file name. */
export const programFileId = (file: string): ComputerUseApp => {
  const id = file.toLowerCase();
  return {
    id: id.length <= 200 ? id : `…${id.slice(-199)}`,
    name: clip(baseName(file).replace(/\.exe$/iu, ""), 120) || "App",
  };
};

/** A Store app's window belongs to a program all of them share, so its title says which it is. */
export const isSharedFrame = (process: string) => process.toLowerCase() === FRAME_HOST;

/**
 * The app a window belongs to. Id and name come from the program and the list of installed apps,
 * never from what the window calls itself, except for a Store app that Windows does not list: the
 * person decides by them.
 */
export const windowAppId = (
  window: Pick<DriverWindow, "app_name" | "title">,
  programFile: string | undefined,
  installed: ReadonlyArray<DriverApp>,
): ComputerUseApp => {
  if (isSharedFrame(window.app_name)) {
    const name = titleEnd(window.title) ?? window.title;
    const app = installed.find(
      (candidate) =>
        candidate.kind === "uwp" && candidate.name.toLowerCase() === name.toLowerCase(),
    );
    return app === undefined
      ? { id: clip(`store:${name.toLowerCase()}`, 200), name: clip(name, 120) || "Store app" }
      : installedAppId(app);
  }
  const id = (packageFamily(programFile ?? "") ?? baseName(programFile ?? window.app_name))
    .toLowerCase()
    .trim();
  const app = installed.find((candidate) => installedAppId(candidate).id === id);
  const program = window.app_name.replace(/\.exe$/iu, "");
  return {
    id: clip(id, 200) || "unknown",
    name: (app === undefined ? "" : installedAppId(app).name) || clip(program, 120) || "App",
  };
};

const comparable = (text: string) => text.toLowerCase().replace(/\s+/gu, " ").trim();
/** People space Korean as they like, and what writes down their speech has its own way too. */
const joined = (text: string) => text.toLowerCase().replace(/\s+/gu, "");
const wordsOf = (text: string) =>
  ` ${
    text
      .toLowerCase()
      .match(/[\p{L}\p{N}]+/gu)
      ?.join(" ") ?? ""
  } `;
/** People say what it is after its name, `Orders app`, or its name in Korean: `엑셀`. */
const namesIn = (query: string): ReadonlyArray<string> => {
  const name = query.trim();
  const plain = name
    .replace(/^the\s+/iu, "")
    .replace(/(?:\s+(?:app|application|program|window)|\s*(?:앱|어플|프로그램|창))$/iu, "");
  const listed = listedName(plain);
  return [
    query,
    ...(plain === "" || plain === name ? [] : [plain]),
    ...(listed === undefined ? [] : [listed]),
  ];
};

/** What agents call these in English, whatever language Windows shows them in. */
const PACKAGE_WORDS: Readonly<Record<string, string>> = {
  "alarms & clock": "windowsalarms",
  clock: "windowsalarms",
  "file explorer": "microsoft.windows.explorer",
  explorer: "microsoft.windows.explorer",
  settings: "immersivecontrolpanel",
  "snipping tool": "screensketch",
  "sticky notes": "microsoftstickynotes",
};

/** The installed apps a name may mean: the best kind of match only, so `Word` is not `WordPad`. */
export const findInstalledApps = (
  installed: ReadonlyArray<DriverApp>,
  query: string,
): ReadonlyArray<DriverApp> => {
  for (const name of namesIn(query)) {
    const found = appsCalled(installed, name);
    if (found.length > 0) return found;
  }
  return [];
};

const MAX_CLOSE = 4;
/** What else a name may mean, for an agent to choose from. Nothing is opened by it. */
export const installedNamesCloseTo = (
  installed: ReadonlyArray<DriverApp>,
  query: string,
): ReadonlyArray<string> => {
  const close = namesIn(query).flatMap((name) => closeTo(installed, name, (app) => [app.name]));
  return [...new Set(close.map(({ name }) => name))].slice(0, MAX_CLOSE);
};

const appsCalled = (
  installed: ReadonlyArray<DriverApp>,
  query: string,
): ReadonlyArray<DriverApp> => {
  const name = joined(query);
  const word = PACKAGE_WORDS[comparable(query)] ?? name.replace(/\.exe$/u, "");
  if (name === "" || word === "") return [];
  const programs = new Map(installed.map((app) => [app, programOf(installedProgram(app))]));
  const tests: ReadonlyArray<(app: DriverApp) => boolean> = [
    (app) => joined(app.name) === name || installedAppId(app).id === comparable(query),
    (app) => programs.get(app) === word,
    (app) => joined(app.name).startsWith(name),
    // Part of a word is another word: `관리` does not mean `앱 설치 관리자`.
    (app) => wordsOf(app.name).includes(wordsOf(query)),
    (app) => joined(`${app.bundle_id ?? ""} ${app.launch_path ?? ""}`).includes(word),
  ];
  for (const test of tests) {
    const found = installed.filter(test);
    if (found.length > 0) {
      const seen = new Set<string>();
      return found.filter((app) => {
        const target = `${app.launch_path ?? app.bundle_id ?? app.name}`.toLowerCase();
        return seen.has(target) ? false : (seen.add(target), true);
      });
    }
  }
  return [];
};

/** What a person may call the app of an open window. */
export const spokenNamesOf = ({ app_name: process, title }: DriverWindow) => [
  programOf(process),
  // The title of a folder's window is the name of the folder.
  ...(programOf(process) === "explorer" ? [] : [titleEnd(title) ?? title]),
];

interface FoundWindow<Window> {
  readonly window: Window;
  /** False when only part of a title fits, which an app that is not open may fit better. */
  readonly sure: boolean;
}

/** The open window an agent means by an app's or a window's name. */
export const findWindow = <Window extends DriverWindow>(
  windows: ReadonlyArray<Window>,
  query: string,
): FoundWindow<Window> | undefined => {
  const found = namesIn(query).flatMap((name) => windowCalled(windows, name) ?? []);
  return found.find(({ sure }) => sure) ?? found[0];
};

const windowCalled = <Window extends DriverWindow>(
  windows: ReadonlyArray<Window>,
  query: string,
): FoundWindow<Window> | undefined => {
  const name = joined(query);
  if (name === "") return undefined;
  const program = joined(baseName(query)).replace(/\.exe$/u, "");
  const score = (window: Window) => {
    const title = joined(window.title);
    if (title === name) return 5;
    if (joined(programOf(window.app_name)) === program) return 4;
    if (joined(titleEnd(window.title) ?? "") === name) return 3;
    return name.length >= 2 && title.includes(name) ? 1 : 0;
  };
  let best: { window: Window; score: number } | undefined;
  for (const window of windows) {
    const value = score(window) * 2 + (window.minimized === true ? 0 : 1);
    if (value < 2) continue;
    if (
      best === undefined ||
      value > best.score ||
      (value === best.score && (window.z_index ?? 0) > (best.window.z_index ?? 0))
    ) {
      best = { window, score: value };
    }
  }
  return best === undefined ? undefined : { window: best.window, sure: best.score >= 6 };
};
