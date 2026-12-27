import { assert, describe, it } from "@effect/vitest";

import { appsSpokenOf, listedName, maySpeakOfWindow, spokenAppsNote } from "./spokenApps.ts";

const NAMES = {
  installed: [
    "Excel",
    "Adobe Photoshop 2026",
    "KakaoTalk",
    "Notepad",
    "Settings",
    "사진",
    "한글 2024",
    "Word",
    "Zoom Workplace",
    "계산기",
    "Python 3.14",
    "Claude",
  ],
  open: ["주문 관리", "code", "Orders"],
};

describe("appsSpokenOf", () => {
  it("finds the apps a message means as programs, in its own words", () => {
    const named = {
      "주문 관리 앱에 주문 두 건을 넣어 줘": ["주문 관리"],
      "엑셀에서 A열 합계를 구해 줘": ["엑셀"],
      "메모장 켜서 안녕이라고 적어 줘": ["메모장"],
      "포토샵을 열어 줘": ["포토샵"],
      "카톡 창 띄워 줘": ["카톡"],
      "한글 프로그램으로 공문을 써 줘": ["한글"],
      "줌 켜 줘": ["줌"],
      "Open Excel and add up column A": ["Excel"],
      "Work out 12 * 7 in Calculator": ["Calculator"],
      "Type hello in Notepad, please": ["Notepad"],
      "Turn on night light in the Settings app": ["Settings"],
      "Copy the total from the Excel window to 메모장에다 적어 줘": ["Excel", "메모장"],
      '"주문 관리" 창에 있는 걸 "엑셀"에 적어 줘': ["주문 관리", "엑셀"],
      "Add two rows in the Orders app": ["Orders"],
      "주문관리 앱에 두 건 넣어 줘": ["주문관리"],
      "메모 장 켜 줘": ["메모 장"],
    };
    for (const [message, expected] of Object.entries(named)) {
      assert.deepStrictEqual(appsSpokenOf(message, NAMES), expected, message);
    }
  });

  it("leaves words alone that only happen to be the name of an app", () => {
    for (const message of [
      "한글로 답해 줘",
      "설정에서 다크 모드를 고를 수 있게 해 줘",
      "사진 업로드 기능을 만들어 줘",
      "엑셀로 정리해 줘",
      "Add a settings page",
      "In other words, fix the test",
      "Zoom in on the chart",
      "The export is broken for excellent reasons",
      "새주문 관리에 넣어 줘",
      "주문 관리에 필요한 표를 만들어 줘",
      "Write it in Python and use Claude for the texts",
      "Fix the window that opens in code",
      "설정 창에서 글자가 잘려",
      "계산 기능 앱을 만들어 줘",
      "중요한 글 프로그램",
      `${"로그 ".repeat(400)}메모장에 적어 줘`,
    ]) {
      assert.deepStrictEqual(appsSpokenOf(message, NAMES), [], message);
    }
  });

  it("knows when the open windows are worth a look", () => {
    assert.isTrue(maySpeakOfWindow("주문 관리 앱에 넣어 줘"));
    assert.isTrue(maySpeakOfWindow("장부 창 좀 봐 줘"));
    assert.isTrue(maySpeakOfWindow("Write it down in the ledger app"));
    assert.isFalse(maySpeakOfWindow("창고 재고 표를 고쳐 줘"));
    assert.isFalse(maySpeakOfWindow("Open a PR and start the server"));
  });
});

it("knows what an app is listed by that a person says in Korean", () => {
  assert.strictEqual(listedName("엑셀"), "excel");
  assert.strictEqual(listedName("파일 탐색기"), "file explorer");
  assert.isUndefined(listedName("주문 관리"));
});

it("tells an agent of the programs it may take for files", () => {
  assert.strictEqual(spokenAppsNote([]), "");
  assert.include(spokenAppsNote(["엑셀"]), '"엑셀" is a program on this computer.');
  assert.include(spokenAppsNote(["엑셀"]), '`app: "엑셀"`');
  assert.include(spokenAppsNote(["엑셀", "카톡"]), '"엑셀", "카톡" are programs');
});
