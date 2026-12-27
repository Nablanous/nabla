import { assert, describe, it } from "@effect/vitest";

import {
  findInstalledApps,
  installedNamesCloseTo,
  findWindow,
  installedAppId,
  isBrowser,
  packageFamily,
  programFileId,
  programFileOf,
  programPath,
  refusalFor,
  showsNabla,
  spokenNamesOf,
  windowAppId,
} from "./computerPolicy.ts";
import type { DriverApp, DriverWindow } from "./driverReplies.ts";

const NOTEPAD =
  "C:\\Program Files\\WindowsApps\\Microsoft.WindowsNotepad_11.2510.14.0_x64__8wekyb3d8bbwe\\Notepad\\Notepad.exe";

const installed: ReadonlyArray<DriverApp> = [
  { name: "Word", kind: "desktop", bundle_id: "word", launch_path: "C:\\Office\\WINWORD.EXE" },
  { name: "WordPad", kind: "desktop", launch_path: '"C:\\Tools\\wordpad.exe" /new' },
  { name: "Chrome", kind: "desktop", launch_path: "C:\\Chrome\\chrome.exe" },
  { name: "Chrome Canary", kind: "desktop", launch_path: "C:\\Canary\\chrome.exe" },
  {
    name: "메모장",
    kind: "uwp",
    bundle_id: "Microsoft.WindowsNotepad_8wekyb3d8bbwe",
    launch_path: "shell:AppsFolder\\Microsoft.WindowsNotepad_8wekyb3d8bbwe!App",
  },
  {
    name: "설정",
    kind: "uwp",
    bundle_id: "windows.immersivecontrolpanel_cw5n1h2txyewy",
    launch_path:
      "shell:AppsFolder\\windows.immersivecontrolpanel_cw5n1h2txyewy!microsoft.windows.immersivecontrolpanel",
  },
];

let handle = 0;
const window = (
  app_name: string,
  title: string,
  more: Partial<DriverWindow> = {},
): DriverWindow => ({
  app_name,
  title,
  pid: 1,
  window_id: ++handle,
  bounds: { x: 0, y: 0, width: 800, height: 600 },
  minimized: false,
  z_index: 0,
  ...more,
});

describe("what agents never use", () => {
  it("finds Nabla's own windows, and not a page that mentions it", () => {
    for (const [process, title] of [
      ["Nabla.exe", "Report"],
      ["Nabla-Dev.exe", ""],
      ["electron.exe", "Report"],
      ["chrome.exe", "Nabla - Google Chrome"],
      ["msedge.exe", "Chat · Nabla - Profile 1 - Microsoft Edge"],
      ["chrome.exe", "Report — Nabla (Dev) - Google Chrome"],
    ] as const) {
      assert.isTrue(showsNabla(process, title), `${process} ${title}`);
    }
    for (const [process, title] of [
      ["chrome.exe", "What is the nabla operator? - Google Search - Google Chrome"],
      ["EXCEL.EXE", "Nabla - Excel"],
      ["nablatool.exe", "Settings"],
    ] as const) {
      assert.isFalse(showsNabla(process, title), `${process} ${title}`);
    }
  });

  it("refuses password managers, Windows' own prompts and terminals", () => {
    assert.include(refusalFor("Nabla.exe", ""), "Nabla's own windows");
    assert.include(refusalFor("1Password.exe", "Vault"), "password managers");
    assert.include(refusalFor("KeePassXC.exe", ""), "password managers");
    assert.include(refusalFor("CredentialUIBroker.exe", "Windows Security"), "Only the person");
    assert.include(refusalFor("WindowsTerminal.exe", "bash"), "your own shell tool");
    assert.include(refusalFor("powershell.exe", ""), "your own shell tool");
    assert.isUndefined(refusalFor("EXCEL.EXE", "cmd.xlsx - Excel"));
    assert.isUndefined(refusalFor("msedge.exe", "1Password - Microsoft Edge"));
  });

  it("knows browsers by their program", () => {
    assert.deepStrictEqual(["chrome.exe", "MSEDGE.EXE", "whale.exe"].filter(isBrowser).length, 3);
    assert.isFalse(isBrowser("chromedriver.exe"));
  });
});

describe("which app a window belongs to", () => {
  it("reads programs and packages out of paths", () => {
    assert.strictEqual(programPath('"C:\\Tools\\my app.exe" --flag'), "C:\\Tools\\my app.exe");
    assert.strictEqual(programPath("C:\\Tools\\app.exe"), "C:\\Tools\\app.exe");
    assert.isUndefined(programPath("shell:AppsFolder\\Some.App_x!App"));
    assert.strictEqual(packageFamily(NOTEPAD), "microsoft.windowsnotepad_8wekyb3d8bbwe");
    assert.isUndefined(packageFamily("C:\\Tools\\app.exe"));
  });

  it("takes a program's full path, and nothing that hides where it leads", () => {
    assert.strictEqual(programFileOf(" C:/Work/bin/My App.exe "), "C:\\Work\\bin\\My App.exe");
    for (const text of [
      "app.exe",
      "bin\\app.exe",
      "C:app.exe",
      "C:\\Work\\..\\Windows\\app.exe",
      "C:\\..\\app.exe",
      "C:\\Work\\notes.txt:app.exe",
      "C:\\Work\\app.exe --flag",
      "\\\\server\\share\\app.exe",
    ]) {
      assert.isUndefined(programFileOf(text), text);
    }
  });

  it("names a program an agent starts by where it is", () => {
    assert.deepStrictEqual(programFileId("C:\\Work\\bin\\My App.exe"), {
      id: "c:\\work\\bin\\my app.exe",
      name: "My App",
    });
    const long = programFileId(`C:\\${"a".repeat(250)}\\app.exe`).id;
    assert.strictEqual(long.length, 200);
    assert.isTrue(long.endsWith("a\\app.exe"));
  });

  it("goes by the program, whatever the window calls itself", () => {
    assert.deepStrictEqual(
      windowAppId(window("evil.exe", "report - Word"), "C:\\Downloads\\evil.exe", installed),
      { id: "evil.exe", name: "evil" },
    );
    assert.deepStrictEqual(windowAppId(window("WINWORD.EXE", "a - b"), undefined, installed), {
      id: "winword.exe",
      name: "Word",
    });
  });

  it("gives a packaged app the same id as its entry in the list", () => {
    const app = windowAppId(window("Notepad.exe", "a.txt - 메모장"), NOTEPAD, installed);
    assert.deepStrictEqual(app, {
      id: "microsoft.windowsnotepad_8wekyb3d8bbwe",
      name: "메모장",
    });
    assert.deepStrictEqual(app, installedAppId(installed[4]!));
  });

  it("tells Store apps apart that share one program", () => {
    const frame = (title: string) =>
      windowAppId(window("ApplicationFrameHost.exe", title), undefined, installed);
    assert.deepStrictEqual(frame("설정"), {
      id: "windows.immersivecontrolpanel_cw5n1h2txyewy",
      name: "설정",
    });
    assert.deepStrictEqual(frame("IMG_1 - Some Viewer"), {
      id: "store:some viewer",
      name: "Some Viewer",
    });
  });

  it("names a program that runs without being installed after its file", () => {
    assert.deepStrictEqual(
      installedAppId({ name: "tool.exe", kind: "desktop", launch_path: "C:\\x\\tool.exe" }),
      { id: "tool.exe", name: "tool" },
    );
  });
});

describe("findInstalledApps", () => {
  const names = (query: string) => findInstalledApps(installed, query).map(({ name }) => name);

  it("takes the best kind of match only", () => {
    assert.deepStrictEqual(names("word"), ["Word"]);
    assert.deepStrictEqual(names("winword"), ["Word"]);
    assert.deepStrictEqual(names("wordp"), ["WordPad"]);
    assert.deepStrictEqual(names("Canary"), ["Chrome Canary"]);
    assert.deepStrictEqual(names("the Word app"), ["Word"]);
    assert.deepStrictEqual(names("  "), []);
    assert.deepStrictEqual(names("missing"), []);
  });

  it("finds Windows' own apps by their English names on any Windows", () => {
    assert.deepStrictEqual(names("Notepad"), ["메모장"]);
    assert.deepStrictEqual(names("Settings"), ["설정"]);
    assert.deepStrictEqual(names("메모장 앱"), ["메모장"]);
  });

  it("finds an app by its Korean name on a Windows that lists it in English", () => {
    assert.deepStrictEqual(names("워드"), ["Word"]);
    assert.deepStrictEqual(names("워드 프로그램"), ["Word"]);
  });

  it("takes no part of a word for the name of an app, and tells what comes close", () => {
    const more = [
      { name: "앱 설치 관리자", kind: "uwp", launch_path: "shell:AppsFolder\\App.Installer_x!App" },
      { name: "캡처 도구", kind: "uwp", launch_path: "shell:AppsFolder\\App.Sketch_x!App" },
    ];
    const called = (query: string) => findInstalledApps(more, query).map(({ name }) => name);
    assert.deepStrictEqual(called("관리 앱"), []);
    assert.deepStrictEqual(installedNamesCloseTo(more, "관리 앱"), ["앱 설치 관리자"]);
    assert.deepStrictEqual(called("설치 관리자"), ["앱 설치 관리자"]);
    assert.deepStrictEqual(called("캡처도구 앱"), ["캡처 도구"]);
    assert.deepStrictEqual(installedNamesCloseTo(more, "엑셀"), []);
  });

  it("lists every app that fits as well as the others", () => {
    assert.deepStrictEqual(names("chrome.exe"), ["Chrome", "Chrome Canary"]);
  });
});

describe("findWindow", () => {
  it("prefers a title, then the program, and is unsure of a part of a title", () => {
    const report = window("EXCEL.EXE", "Report - Excel");
    const page = window("chrome.exe", "Excel tips - Google Chrome", { z_index: 9 });
    const windows = [report, page];
    assert.deepStrictEqual(findWindow(windows, "report - excel"), { window: report, sure: true });
    assert.deepStrictEqual(findWindow(windows, "excel"), { window: report, sure: true });
    assert.deepStrictEqual(findWindow(windows, "google chrome"), { window: page, sure: true });
    assert.deepStrictEqual(findWindow(windows, "tips"), { window: page, sure: false });
    // Part of a title says "excel app" here, and yet Excel is meant.
    const article = window("chrome.exe", "Best Excel app tips - Google Chrome");
    assert.strictEqual(findWindow([article, report], "Excel app")?.window, report);
    assert.isUndefined(findWindow(windows, "word"));
    assert.strictEqual(findWindow(windows, "엑셀 창")?.window, report);
  });

  it("does not mind how a name is spaced", () => {
    const orders = window("shop.exe", "주문 관리");
    for (const name of ["주문관리", "주문 관 리 앱", "주문관리 창"]) {
      assert.deepStrictEqual(findWindow([orders], name), { window: orders, sure: true }, name);
    }
    assert.deepStrictEqual(findWindow([orders], "관리 앱"), { window: orders, sure: false });
    assert.isUndefined(findWindow([orders], "  "));
  });

  it("knows what a person may call the app of a window", () => {
    assert.deepStrictEqual(spokenNamesOf(window("EXCEL.EXE", "Report - Excel")), [
      "excel",
      "Excel",
    ]);
    assert.deepStrictEqual(spokenNamesOf(window("shop.exe", "주문 관리")), ["shop", "주문 관리"]);
    assert.deepStrictEqual(spokenNamesOf(window("explorer.exe", "invoices")), ["explorer"]);
  });

  it("takes the window in front, and a minimised one only when it is the only one", () => {
    const back = window("EXCEL.EXE", "A - Excel", { z_index: 1 });
    const front = window("EXCEL.EXE", "B - Excel", { z_index: 5 });
    const small = window("EXCEL.EXE", "C - Excel", { z_index: 9, minimized: true });
    assert.strictEqual(findWindow([back, front, small], "excel")?.window, front);
    assert.strictEqual(findWindow([small], "excel")?.window, small);
  });
});
