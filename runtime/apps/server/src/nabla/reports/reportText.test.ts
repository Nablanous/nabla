import { describe, expect, it } from "vite-plus/test";
import { maskSecrets } from "./reportSecrets.ts";
import { cleanReport, reportText } from "./reportText.ts";

const names = {
  remotes: ["forge.invalid:PaperCrew/quiet-bay.git"],
  user: ["Mira", "한바다", "바다", "김가람", "가람", "Éloïse", "Dot.Name"],
  computer: ["Frost-Desk", "별하늘"],
  project: ["Cedar Room", "drift-tree", "PaperCrew", "quiet-bay", "chat", "app", "workspace"],
  agent: ["Harbor Fox", "은하", "nabla", "agent", "nabla_inbox_submit"],
};
const clean = reportText(names);
const cases = [
  ["password: 1234\nBearer " + "dummy".repeat(8), "password: <secret> <secret>"],
  ["token: abc\nC:\\Users\\kestrel\\Hidden Plan", "token: <secret> <path>"],
  ["sk-abc\nD:\\kestrel\\ledger", "<secret> <path>"],
  ["password: 1234\nHarbor Fox stopped", "password: <secret> <agent> stopped"],
  ["CedarRoom and cedar-room and cedar_room", "<project> and <project> and <project>"],
  ["Cedar\nRoom and Cedar   Room", "<project> and <project>"],
  ["DriftTree and drift_tree", "<project> and <project>"],
  ["HarborFox와 Harbor-Fox", "<agent>와 <agent>"],
  ["Paper-Crew", "<project>"],
  ["급여대장-가상.hwp 계약서.hwpx plan.odt draft.rtf", "<path> <path> <path> <path>"],
  ["//서버/폴더/계약서", "<path>"],
  ["//nas01/share/private", "<path>"],
  ["$env:APPDATA\\private\\plan", "<path>"],
  ["C:\\Users\\\n  Someone\\private", "<path>"],
  ["C:\\Users\\Some\r\none\\private", "<path>"],
  ["서버10.20.30.40:3000에", "서버<computer>에"],
  ["build.sample.io:8443 에", "<url> 에"],
  ["my_service:8080", "<url>"],
  ["010-9876-5432", "<secret>"],
  ["+82 10 1234 5678", "<secret>"],
  ["주민번호 900101-1234567", "주민번호 <secret>"],
  ["C:\\Users\\" + "a".repeat(40) + "\\private\\notes", "<path>"],
  ["/home/" + "b".repeat(40) + "/private work/notes", "<path>"],
  ["C:₩Users₩Someone₩file", "<path>"],
  ["C:¥Users¥Someone¥file", "<path>"],
  ["src/PrivateFolder", "<path>"],
  ["src\\PrivateFolder", "<path>"],
  ["mysql2://u:short'phrase@remote/db", "<url>"],
  ["o'hara@host.example", "<email>"],
  ["owner@\ncompany.example", "<email>"],
  ['"first last"@company.example', "<email>"],
  ["owner@localhost", "<email>"],
  ["010.020.030.040", "<computer>"],
  ["02-00-5e-10-00-01", "<computer>"],
  ["Mira_backup and Mira2", "<user>_backup and <user>2"],
  ["한 바 다", "<user>"],
  ["drift-trees", "<project>s"],
  ["@visitor wrote", "<user> wrote"],
  ["git user: Some Person", "git user: <user>"],
  ["person [at] server [dot] com", "<email>"],
  ["[person](mailto:person@example.com)", "<email>"],
  ["10.20.30.x", "<computer>"],
  ["ip-10-20-30-40", "<computer>"],
  ["box:PrivateFolder/file", "<path>"],
  ["company/project#12", "<project>"],
  ["org-9f8e7d6c5b4a", "<secret>"],
  ["0x0A141E28", "0x0A141E28"],
  ["10.20.30.40.5", "<computer>"],
  ["C:\\work\\<name>\\private\\file", "<path>"],
  ["[private title](x)", "<url>"],
  ["src/2026/plan", "<path>"],
  ["MY_API_KEY=abcd1234\nefgh5678 done", "MY_API_KEY=<secret> done"],
  ["client_secret=abcd1234\nefgh5678 done", "client_secret=<secret> done"],
  ["my-api-key=abcd1234\nefgh5678 done", "my-api-key=<secret> done"],
  ["Bearer abcd1234\nefgh5678 done", "Bearer <secret> done"],
  ["at 192.0.2.21: refused", "at <computer>: refused"],
  ["tcp:192.0.2.21:443", "tcp:<computer>"],
  ["../ExampleFolder", "<path>"],
  ["./ExampleFolder", "<path>"],
  ["..\\ExampleFolder", "<path>"],
  ["C:\\Vault\\notes.txt", "<path>"],
  ["D:/Private Work/계약 자료/비밀 문서.doc", "<path>"],
  ["C:\\My Documents\\새 폴더\\개발 계획.txt", "<path>"],
  ['{"path":"C:\\\\Vault\\\\draft.md"}', '{"path":"<path>"}'],
  ["\\\\?\\C:\\Archive\\비밀 파일", "<path>"],
  ["\\\\서버\\공유\\미공개\\보고서", "<path>"],
  ["file:///C:/Private%20Room/감사.txt", "<path>"],
  ["/c/Users/tester/Plan A/foo", "<path>"],
  ["/mnt/c/Users/tester/project/작업", "<path>"],
  ["/Users/tester/Desktop/개발 노트", "<path>"],
  ["/home/tester/숨긴 폴더/자료", "<path>"],
  ["/opt/internal/bin", "<path>"],
  ["~/Private Notes/계획", "<path>"],
  ["%USERPROFILE%\\문서\\자료", "<path>"],
  ["$HOME/Personal/tmp", "<path>"],
  ["src/plan/비밀.ts", "<path>"],
  ["src/My Private Folder/비밀 문서.ts", "<path>"],
  ["src/a%20b/c.txt", "<path>"],
  ["draft.md", "<path>"],
  ["forge.invalid:PaperCrew/quiet-bay.git", "<url>"],
  ["%254Dira", "<user>"],
  ["..\\design\\내부.md", "<path>"],
  ["./drafts/test.js", "<path>"],
  ["error for MIRA", "error for <user>"],
  ["한바다가", "<user>가"],
  ["김가람이", "<user>이"],
  ["바다의", "<user>의"],
  ["가람은", "<user>은"],
  ["한바다".normalize("NFD"), "<user>"],
  ["%ED%95%9C%EB%B0%94%EB%8B%A4", "<user>"],
  ["%4dira", "<user>"],
  ["Éloïse".normalize("NFD"), "<user>"],
  ["dot.name", "<user>"],
  ["Frost-desk", "<computer>"],
  ["별하늘에서", "<computer>에서"],
  ["Cedar%20Room", "<project>"],
  ["Drift-Tree", "<project>"],
  ["PaperCrew/quiet-bay", "<project>/<project>"],
  ["harbor FOX", "<agent>"],
  ["은하에게", "<agent>에게"],
  ["demo+work@example.invalid", "<email>"],
  ["https://example.invalid/people/외부?q=j", "<url>"],
  ["http://example.invalid", "<url>"],
  ["ssh://git@example.invalid/owner/repo.git", "<url>"],
  ["git@example.invalid:owner/repo.git", "<url>"],
  ["Bearer madeup1234", "Bearer <secret>"],
  ["password=sample_value", "password=<secret>"],
  ["Mira가 만든", "<user>가 만든"],
  ["Frost-Desk에서만", "<computer>에서만"],
  ["drift-tree은 열려요", "<project>은 열려요"],
  ["Harbor Fox와", "<agent>와"],
  ["Ｍｉｒａ", "<user>"],
  ["192.0.2.49:4172", "<computer>"],
  ["pkg/hidden/leaf", "<path>"],
  ["ghp_dummy\r\n  secondpart next", "<secret> next"],
  ["sk-samplepart\nmoreletters next", "<secret> next"],
  ["api_key=fakepart\notherhalf done", "api_key=<secret> done"],
  ["192.0.2.14에서", "<computer>에서"],
  ["2001:db8::7f", "<computer>"],
  ["2001:db8:0:0:0:0:0:7f", "<computer>"],
  ["02:00:5e:10:00:01", "<computer>"],
  ["build.papercrew.example.com", "<url>"],
  ["서버는nas.local", "<url>"],
  ["nas.local에", "<url>에"],
  ["Mi\u200bra", "<user>"],
  ["M\u202eir\u2066a", "<user>"],
  ["\x1b[31mMi\x1b[0mra", "<user>"],
  ["\x1b]0;hidden\x07ready", "ready"],
  ["first\nsecond\tline", "first second line"],
] as const;

describe("report text", () => {
  it("keeps a line break before scrubbed continuations without leaking markers", () => {
    expect(clean("token: abc\nC:\\vault\\Hidden Plan")).toBe("token: <secret>\n<path>");
    expect(clean("password: 1234\nHarbor Fox stopped")).toBe("password: <secret>\n<agent> stopped");
    expect(clean("sk-abc\n\0\u00adsecondpart done")).not.toMatch(/[\0\u00ad]|secondpart/u);
  });
  it.each(cases)("removes %s", (source, expected) => {
    const result = clean(source, "title");
    expect(result).toBe(expected);
    expect(clean(result, "title")).toBe(result);
  });
  it.each([
    "Chat 이 답을 두 번 보여 줬어요. 다시 열면 하나만 보입니다.",
    "The board did not refresh after I moved a card.",
    "0.7.9",
    "Claude Opus 5.6",
    "gpt-6.3-astra",
    "nabla_routine_update",
    "The task-list view is blank.",
    "HTTP 403",
    "ECONNREFUSED",
    "암호를 바꾸는 화면이 안 열려요",
    "비밀번호 입력칸이 안 보여요",
    "24/7 돌아가야 하고 yes/no 를 물어보면 안 돼요.",
    "TCP/IP and CI/CD both fail",
    "입력/출력 이 바뀌고 저장/불러오기 가 안 돼요",
    "2026/12/30 에 시작했어요",
    "12/30/2026",
    "Nabla Chat app agent workspace nabla_inbox_submit",
    "nabla_routine_create failed with bad_limit",
    "v0.7.10 on Windows 11",
    "Windows 10.0.26300 at 12:30:45, step 1.2.3",
    "std::vector and Foo::bar",
    "ㅠㅠ 1시간이 지나도 ①번이 안 돼요",
    "Open and/or close the tab in v0.7.10.",
    "Choose yes/no to continue.",
    "GET /api/share/reports is slow.",
    "GET /api/share and/or POST /api/share/reports",
    "The miracle was a mirage.",
    "새 대화에서 버튼을 누르면 창이 닫혀요.",
    "<path> <user> <computer> <project> <agent> <url> <email> <secret>",
  ])("preserves %s", (text) => expect(clean(text, "title")).toBe(text));
  it.each([
    "The password field is empty after I restart the app.",
    "Access token expired message appears every hour.",
    "The Bearer header is missing in the request log.",
    "I get 401 and the token is not refreshed.",
    "The token meter stays at 0 after a long reply.",
    "my password was wrong. The app closed.",
    "비밀번호는 wrong 이라고 떠요.",
    "암호가 틀렸을 때 2번 물어봐요.",
    "API key screen fails when I press Save.",
    "My hotkey is Ctrl+K.",
    "Pin: 2 items are missing.",
    "Password reset email never arrives and the page shows error 500.",
    "The app asks for my password every time I open it.",
    "password was asked twice",
    "API key screen shows a blank page.",
    "I pasted the API key and the Save button stayed gray.",
    "Hotkey: Ctrl+K does nothing in Chat.",
    "Pin: the sidebar does not stay pinned.",
    "Press the key: nothing happens.",
    "Error 0x80070005 when I install the update.",
    "Exit code 0xC0000005 right after start.",
    "The window says 0x80004005 and closes.",
    "It fails with HRESULT 0x8007000E.",
    "It asks for the key:\n1. I open Settings\n2. I click Save\n3. The app freezes",
    "The secret key page is blank.",
    "Passphrase dialog opens behind the main window.",
    "Bypass: the setting turns itself off.",
    "비밀번호는 맞게 넣었는데 틀렸다고 나와요.",
    "토큰 1200개를 썼다고 나와요.",
    "토큰은 안 줄었는데 답이 끊겨요.",
    "API 키는 저장되는데 모델 목록이 비어요.",
    "암호는 저장되지 않아요.",
    "암호 2번 물어봐요.",
    "오류 0x80070005 가 떠요.",
    "localhost:47217 does not answer.",
    "my password is empty.",
    "my password was wrong",
    "my password is blank",
    "my password is missing",
    "my password is required",
    "my password is invalid",
    "my password is hidden",
    "My password was Invalid!",
    "My password is wrong!",
    "password field was empty after login",
    "토큰 1200개가 표시됩니다.",
    "Pass: the test completed",
    "PAT: not configured",
    "OTP: the dialog does not close",
    "JWT: expired",
    "Auth: sign-in loops forever after Google returns.",
    "auth: sign in fails after the update",
    "The password field is empty.\nv0.7.9\n12:30:45\n2560x1440\n0x80070005\nlocalhost:3000",
    "The token count for claude-opus-5-6 is wrong.",
    "gpt-6.3-astra stops after 200k tokens.",
    "The 5-hour limit shows 0 tokens left.",
    "Token usage is empty when I pick gemini-3.6-pro.",
    "토큰 사용량이 gpt-6.3-astra 에서 0으로 나와요.",
    "The Ctrl+Shift+F12 key does nothing.",
    "Press the Alt+F4 key and the window stays.",
    "The API key page shows error E1023.",
    "The API key page shows HTTP 401 on Windows 11 build 26300.",
    "API 키를 넣고 저장하면 ERR_CONNECTION_REFUSED 가 나와요.",
    "Esc 키를 누르면 답이 멈추지 않아요. 0.7.9 입니다.",
    "The token chart ends at 2026-12-30 04:15.",
    "Tokens per minute shows 12.5k but the plan page shows 1,048,576.",
    "I saved the key.\nThen I opened Studio and ran team-3.\nIt stopped at step 2 of 5.\nThe model was claude-sonnet-5-6.",
    "The password screen flickers on my 2560x1440 monitor at 125%.",
    "Sign in fails: token refresh returned 0x80070005.",
    "The key icon is blurry on macOS 26.2 (arm64).",
    "SHA256 of the installer does not match the key on the site.",
    "Token limit banner says 5h, but the 7-day window is full.",
    "After the update to v0.7.9-beta2 the API key field is empty.",
    "Token refresh failed at 2026-12-30T05:03:11Z and never retried.",
    "The token bar uses gpt-4o-mini-2024-07-18 prices for every model.",
    "Password field is hidden behind the keyboard on iPhone16.",
    "The API key test calls port 47217 and times out after 30000ms.",
    "Password sign-in fails with HTTP 401 on 0.7.9.",
    "The password-protected archive opens, passwordless sign-in does not.",
    "The password dialog opens at 800x600 and cannot be resized.",
    "The password is: required, but the label is missing.",
    "Set the password to optional in settings and nothing changes.",
    "After changing the password to a new one, chat says offline.",
    "The password rule asks for 12 characters but accepts 8.",
    "I need the password to unlock the vault on Windows 11 24H2.",
    "pass: 12, fail: 0, skipped: 3",
    "All 366 tests pass on Windows but 2 fail on macOS.",
    "Password managers cannot fill the field.\nChrome\n4096MB\n2026-12-30T05:03:11Z\nE1023",
    "비밀번호 화면이 0.7.9 로 올린 뒤부터 하얘요.",
    "비밀번호는 required 라고만 나와요.",
    "비밀번호를 reset 했는데 Windows 11 에서만 메일이 안 와요.",
    "암호화 키가 8자 이상이어야 한다고 나와요.",
    "비밀번호 해시는 argon2 로 바꾸고 기존 bcrypt 해시도 검증되게 해 주세요.",
    "Rate limit the password endpoint to 5 tries per minute.",
    "The credentials page and the passport upload both stay blank.",
    "비밀번호를 100000번 해시하느라 로그인이 느려요.",
    "The password dialog is blank on Windows11, Chrome131 and iPhone16.",
    "The password check takes 1200 ms with argon2id and 100ms with bcrypt.",
    "The password dialog in step-2 shows PR-1777 and a 5-hour limit.",
    "Error 28P01 is shown when the password is wrong, and error AUTH-4031 in the log.",
    "In commit 7f3c2a9 the password dialog lost its title.",
    "The password can be 1024 characters long, the box shows 64.",
    "The password finally works!!",
    "The 'Show password' eye toggles both fields.",
    "비밀번호 관리자 1Password 팝업이 입력창을 가려요.",
    "SyntaxError: Unexpected token u in JSON at position 0",
    "The bearer header is missing in the request log.",
    "Password & username are both empty after 26.12.30.",
    "My login is gone after the update to Windows 11 24H2.",
    "Sign in using Microsoft fails with AADSTS50011.",
    "When I type Korean in the password field, the letters are split.",
    "Chrome131로 로그인하면 비밀번호 창이 닫혀요.",
    "비밀번호를 8자 이상으로 하라는 말이 14번 떠요.",
    "토큰 사용량이 1200000 으로 나와요.",
    "La contraseña no funciona desde ayer.",
    "Das Passwort wird nicht gespeichert.",
  ])("keeps a diagnostic sentence in both fields: %s", (source) => {
    expect(clean(source, "happened")).toBe(source);
    expect(clean(source, "title")).toBe(source.replace(/\s+/gu, " "));
  });

  // Kept apart from its label: written out after "auth:", the secret scan of each commit takes it for a real key.
  const opaque = "Kq7vT2mXpL9z";
  it.each([
    [`auth: ${opaque}`, "auth: <secret>"],
    [`auth: "${opaque}"`, "auth: <secret>"],
    ["auth: { user: 'admin', pass: 'Kq7vT2mX' }", 'auth: "<secret>"'],
    ["auth: ['admin', 'Kq7vT2mX']", "auth: <secret>"],
    ["Token KQVTMXPLZQW failed", "Token <secret> failed"],
    ["Token lowercasewordlong failed", "Token <secret> failed"],
    ["shopuser:Kq7vT2mX@db.sample.io:5432/shop", "<url>"],
    ["shopuser:Kq7vT2mXpL9z@git.sample.io:team/repo.git", "<url>"],
    ["proxy shopuser:Kq7vT2mX@proxy.sample.io:8080/x", "proxy <url>"],
    ["The password is: Kq7vT2mX", "The password is: <secret>"],
    ["Password for staging: Kq7vT2mX", "Password for staging: <secret>"],
    ["Password (staging): Kq7vT2mX", "Password <secret>: <secret>"],
    ["Password - Kq7vT2mX", "Password <secret> <secret>"],
    ["changed my password to Kq7vT2mX", "changed my password to <secret>"],
    ["id: admin\npass: Kq7vT2mX", "id: admin\npass: <secret>"],
    ["dbPass: 'Kq7vT2mX'", "dbPass: '<secret>'"],
    ["비밀번호는 48291637입니다", "비밀번호는 <secret>입니다"],
    ["비밀번호를 Kq7vT2mX로 바꿨는데 안 돼요", "비밀번호를 <secret> 바꿨는데 안 돼요"],
    ["비밀번호(운영): Kq7vT2mX", "비밀번호(운영): <secret>"],
    ["password는 Kq7vT2mX입니다", "password는 <secret>"],
    ["setx DB_PASSWORD Kq7vT2mX", "setx DB_PASSWORD <secret>"],
    ["ENV DB_PASSWORD Kq7vT2mX", "ENV DB_PASSWORD <secret>"],
    ["tool --pass Kq7vT2mX run", "tool --pass <secret> run"],
    ["password\u00a0Kq7vT2mX", "password\u00a0<secret>"],
    [
      "| user | password |\n| --- | --- |\n| admin | Kq7vT2mX |",
      "| user | password |\n| --- | --- |\n| admin | <secret> |",
    ],
    ["user,password\nadmin,Kq7vT2mX", "user,password\nadmin,<secret>"],
    ["API key:\n(production)\nKq7vT2mXpL9z", "API key:<secret>\n\n<secret>"],
    ["password:\n  - Kq7vT2mX\n  - Zx9cR4nB", "password:<secret>\n\n  - <secret>"],
    ['password = """\nKq7vT2mX', "password = <secret>\n<secret>"],
    ["- name: DB_PASSWORD\n  value: Kq7vT2mX", "- name: DB_PASSWORD\n  value: <secret>"],
    [
      "The api key is Kq7vT2mXpL\nZx9cR4nBQw is refused",
      "The api key is <secret>\n<secret> is refused",
    ],
    ['"secret": {"a": {"x": 1},\n"b": "Kq7vT2mX"}', '"secret": <secret>\n'],
    ['"token": [["a"],\n["maplecandle"]]\nThen it stops.', '"token": <secret>\n\nThen it stops.'],
    [
      "password: {\n\nvalue: maplecandle\n}\nThen it stops.",
      "password: <secret>\n\n\n\nThen it stops.",
    ],
    [
      "secrets:\n  db: maplecandle\n  mail: riverstone\nmode: dark",
      "secrets:<secret>\n\n\nmode: dark",
    ],
    ["password: {\n\nvalue: Kq7vT2mX", "password: <secret>\n\nvalue: <secret>"],
    ["Password:\nConfirm password:\nKq7vT2mX", "Password:<secret>\nConfirm password:<secret>\n"],
    ["The password is: Summer24!", "The password is: <secret>"],
    ["Password for staging: maplecandle", "Password for staging: <secret>"],
    [
      "I changed my password to maplecandle and it fails",
      "I changed my password to <secret> and it fails",
    ],
    [
      "It rejects the password, maplecandle, every time",
      "It rejects the password, <secret>, every time",
    ],
    ["maplecandle is my password", "<secret> is my password"],
    ["admin/hunter2 (password)", "<secret> (password)"],
    ["my passphrase is maple river candles", "my passphrase is <secret> <secret> <secret>"],
    ["비밀번호를 hunter2로 바꿨어요", "비밀번호를 <secret> 바꿨어요"],
    ["비밀번호가 maplecandle인데 안 돼요", "비밀번호가 <secret>인데 안 돼요"],
    ["maplecandle가 비밀번호예요", "<secret>가 비밀번호예요"],
    ["pass: TEMP1234", "pass: <secret>"],
    ["DB_PASS TEMP1234", "DB_PASS <secret>"],
    ["hunter2\nPassword is above", "<secret>\nPassword is above"],
    [
      "The password failed.\n- maplecandle\n- value: riverstone",
      "The password failed.\n- <secret>\n- value: <secret>",
    ],
    ["recovery codes:\n8213-4471\n9920-1183", "recovery codes:<secret>\n\n<secret>"],
    ["auth: maplecandle was refused", "auth: <secret> was refused"],
    ["I sent token Bearer maplecandle", "I sent token Bearer <secret>"],
    ["key: KqvTmXpLzQwRt", "key: <secret>"],
    ["creds: admin/hunter2", "creds: <secret>"],
    ["Here are the creds:\nadmin\nhunter2", "Here are the creds:\n<secret>\n<secret>"],
    ["passwrod: hunter2", "passwrod: <secret>"],
    ["my pasword is maplecandle", "my pasword is <secret>"],
    ["Das Passwort ist hunter2", "Das Passwort ist <secret>"],
    ["Kennwort: maplecandle", "Kennwort: <secret>"],
    ["La contraseña es hunter2", "La contraseña es <secret>"],
    ["Le mot de passe est hunter2", "Le mot de passe est <secret>"],
    ["I typed 48291637 into the password box", "I typed <secret> into the password box"],
    ["48291637 라고 비밀번호를 쳤는데 틀렸대요", "<secret> 라고 비밀번호를 쳤는데 틀렸대요"],
    // The app would cut these at the `@` and leave the first half.
    ["비밀번호를 tkfkdgo!@577로 바꿨어요", "비밀번호를 <secret> 바꿨어요"],
    ["The password is: winter#99@summer", "The password is: <secret>"],
    ["I typed seoul39!@ and it fails", "I typed <secret> and it fails"],
    ["sqlplus admin/Summer24!@orcl", "sqlplus <secret>"],
    ["Mail (mira.k@sample.io), not @visitor", "Mail (<email>), not <user>"],
    ["key\none\ntwo\n\nthree\nfour\nKq7vT2mX", "key\none\ntwo\n\nthree\nfour\n<secret>"],
    ["my password is Hunter2!", "my password is <secret>"],
    ["my password is correcthorse", "my password is <secret>"],
    ["my password was correcthorse.", "my password was <secret>"],
    ["API key fakeValue and Save failed", "API key <secret> and Save failed"],
    ["API key 'two words' then retry", "API key <secret> then retry"],
    ["password `two words` then retry", "password <secret> then retry"],
    ["비밀번호 hunter2", "비밀번호 <secret>"],
    ["비번은 abcd1234 이야", "비번은 <secret> 이야"],
    ["암호 abc!def 입력 후 멈춰요", "암호 <secret> 입력 후 멈춰요"],
    ["password: correct horse battery staple", "password: <secret>"],
    ["my_key: short text", "my_key: <secret>"],
    ["PRIVATE_KEY=short text", "PRIVATE_KEY=<secret>"],
    ["signing key: short text", "signing key: <secret>"],
    ["encryption key: short text", "encryption key: <secret>"],
    ["DB_AUTH=short text", "DB_AUTH=<secret>"],
    ["PASS=short text", "PASS=<secret>"],
    ["PIN: 483920", "PIN: <secret>"],
    ["API key AbcDef and Save failed", "API key <secret> and Save failed"],
    ["my password is Violet", "my password is <secret>"],
    ["Secret key Hunter2 then retry", "Secret key <secret> then retry"],
    ["my password is Hunter2!\nThe app failed.", "my password is <secret>\nThe app failed."],
    [
      "password: correct horse battery staple\nThe app failed.",
      "password: <secret>\nThe app failed.",
    ],
  ])("redacts a credential without losing the next words: %s", (source, expected) => {
    expect(clean(source, "happened")).toBe(expected);
    expect(clean(source, "title")).toBe(expected.replace(/\s+/gu, " "));
  });

  it("redacts values next to a password label", () => {
    for (const value of ["AB4321", "test-724", "mysql839", "Windows11!", "0731ks"]) {
      for (const source of [
        `My password is ${value} but it fails.`,
        `비밀번호를 ${value}로 바꿨어요`,
        `Password\n${value}`,
        `user,password\nadmin,${value}`,
      ]) {
        expect(clean(source), source).not.toContain(value.replace("!", ""));
      }
    }
    for (const unit of ["일", "번", "시", "분", "월"]) {
      expect(clean(`비밀번호가 4738${unit} 때`)).toBe(`비밀번호가 <secret>${unit} 때`);
    }
  });

  it("redacts values in a sentence with a password label", () => {
    for (const mark of ["@", "#", "$", "%", "^", "&", "*", "!", "!!"]) {
      const value = mark === "!!" ? "cedar!!" : `cedar${mark}leaf`;
      expect(maskSecrets(`I typed ${value} into the password box.`, undefined)).toBe(
        "I typed <secret> into the password box.",
      );
    }
    expect(clean("Password? It's cedar#.")).toBe("Password? It's <secret>.");
    expect(clean("Change password\n1. Type cedar!!")).toBe("Change password\n1. Type <secret>");
    expect(clean("$env:DB_PASSWORD was maplecandle")).toBe("$env:DB_PASSWORD was <secret>");
  });

  it("redacts known words that only a symbol makes a password", () => {
    for (const value of ["hello!!", "maple#", "Blue$", "home#work"]) {
      for (const source of [
        `My password is ${value} but the page keeps loading.`,
        `I typed ${value} into the password box.`,
        `${value} is the password.`,
        `비번 ${value} 치면 화면이 하얘져요`,
        `암호를 ${value}로 바꿨어요`,
      ]) {
        expect(clean(source), source).toContain("<secret>");
        expect(clean(source), source).not.toContain(value.slice(0, 4));
      }
    }
    for (const source of [
      "The password dialog is broken!!",
      "My password was rejected!!",
      "The Save&Close button in the password dialog does nothing.",
    ]) {
      expect(clean(source)).toBe(source);
    }
  });

  it("redacts a value whatever word comes after it", () => {
    for (const source of [
      "비번으로 482913 자꾸 넣어도 안 돼요.",
      "암호로 482913 자주 써요.",
      "비밀번호를 482913 초기 설정 그대로 뒀어요.",
      "핀번호를 482913 자꾸 눌러도 안 돼요.",
      "PIN 482913 times out.",
      "비밀번호를 482913번 포트 서버에 썼어요.",
      "비밀번호 KS1234 에러 나요.",
      "비번에 KS1234 오류 메시지가 떠요.",
      "I get password KS1234 error on login.",
      "비밀번호를 4829 에러 날 때까지 쳤어요.",
      "비밀번호 칸에 KS1234 에러 나요.",
      "비밀번호(운영) KS1234 에러 나요.",
      "The password for staging KS1234 error on login.",
    ])
      expect(clean(source), source).not.toMatch(/4829|KS1234/u);
    // Every word that counts something behind another number.
    const counting =
      "줄 줄도 자 자도 개 개나 회 초 행이 명 글자 자리 토큰 바이트 번째 user tokens characters times rows ms";
    for (const word of counting.split(" "))
      for (const source of [
        `비밀번호가 482913 ${word} 알았는데 틀렸대요.`,
        `비번으로 4829 ${word} 그래요.`,
        `I set the password to 482913 ${word} is admin.`,
        `PIN 4829 ${word}`,
      ])
        expect(clean(source), source).not.toMatch(/4829/u);
    // The same words without the space.
    const glued =
      "줄 줄알았는데 자 자로 자꾸 자동 개 개인 회사 초 초기 원래 명의 년생이라 행정실 토큰은 ms px KB";
    for (const word of glued.split(" "))
      for (const value of ["482913", "19870412", "4829"])
        for (const source of [
          `비밀번호가 ${value}${word} 알았는데 틀렸대요.`,
          `비번 ${value}${word} 그래요.`,
          `비밀번호 칸에 ${value}${word} 그래요.`,
          `비밀번호 값은 ${value}${word} 그래요.`,
          `The password is ${value}${word} and it fails.`,
        ])
          expect(clean(source), source).not.toContain(value);
    for (const source of [
      "비밀번호가 분명 482913 줄 알았는데 틀렸대요.",
      "비밀번호가 분명 482913줄 알았는데 틀렸대요.",
      "My pin is 482913 and it fails.",
      "I changed the pin to 482913.",
      "The otp was 482913 but it says expired.",
      "패스코드가 482913 줄 알았어요.",
      "페어링 코드 482913 을 넣었는데 안 돼요.",
      "The pairing code 482913 does not work.",
    ])
      expect(clean(source), source).not.toContain("482913");
    // Another label on the way does not end the search for the answer, nor hide a token beside it.
    const chat = "창은 떴어요\n".repeat(5);
    for (const [answer, value] of [
      ["확인 코드는 안 왔어요", "tiger77"],
      ["The pairing code never came", "maplecandle"],
      ["비밀번호 창이 안 떠요", "4829"],
    ])
      expect(maskSecrets(`${answer}\n${chat}${value}`, "value"), answer).not.toContain(value);
    expect(clean("토큰 값은ghx_82hTq0PzLw 이고 페어링 코드는 안 떠요.")).not.toContain(
      "82hTq0PzLw",
    );
    for (const answer of ["482913 user is admin", "482913 줄 알았는데", "482913줄 알았는데"])
      expect(maskSecrets(answer, "value"), answer).not.toContain("482913");
    for (const source of [
      "Password for the postgres16 container is asked twice.",
      "비밀번호를 2023년에 만들었어요.",
      "비밀번호를 1000회까지 바꿀 수 있어요.",
      "비밀번호는 86400초마다 다시 물어요.",
      "비밀번호가 2048자를 넘으면 창이 닫혀요.",
      "The pin is gone after I pin 1200 chats.",
      "비밀번호 창에 NX1002 오류가 떠요.",
      "The password page has 4829 users.",
      "비밀번호가 64 자까지만 들어가요.",
      "비밀번호 칸이 30 초마다 비워져요.",
      "비밀번호를 5 회 이상 틀리면 창이 닫혀요.",
      "The password page shows error 401 twice.",
      "비밀번호 확인이 100000번 반복이라 느려요.",
    ])
      expect(clean(source)).toBe(source);
  });

  it("reads tables whose cells hold only a bracket or a comma", () => {
    for (const source of [
      "| Key | Action |\n|---|---|\n| [ | Previous tab |\n| ] | Next tab |",
      "| Key | Action |\n|---|---|\n| , | Open Settings |",
      "| user | tokens |\n|---|---|\n| admin | [] |",
      "| model | tokens |\n|:--|--:|\n| opus | 1200 |",
      "| name | auth |\n|---|---|\n| local | {} |",
      "key\taction\n[\tback",
      "Action      Key\nBack        [\nForward     ]",
    ])
      expect(clean(source)).toBe(source);
  });

  it("redacts a value that a cell too many has pushed aside", () => {
    expect(clean("| user | password |\n|---|---|\n| admin | note | 482913 |")).toBe(
      "| user | password |\n|---|---|\n| admin | note | <secret> |",
    );
    expect(clean("user\tpassword\nadmin\tnote\ttiger77")).not.toContain("tiger77");
  });

  it("finds the values of a log that repeats its labels", () => {
    const rows = Array.from({ length: 200 }, (_, i) => `password: maple${i}candle`);
    for (const mark of [" ", "\n", ", "])
      expect(maskSecrets(rows.join(mark), undefined)).not.toMatch(/maple|candle/u);
    // What follows such a log is read as closely as anything else.
    const keys = Array.from({ length: 200 }, (_, i) => `"key": ${i % 10}`).join(", ");
    for (const said of [
      "The password for the staging box was set to maplecandle",
      "maplecandle is my password",
    ])
      expect(maskSecrets(`${keys}\n${said}`, undefined)).not.toContain("maplecandle");
  });

  it("redacts a column whose header stands behind another label", () => {
    const rows = "|---|---|---|\n| admin | ab12 | maplecandle |";
    expect(clean(`| user | api key | password |\n${rows}`)).toBe(
      "| user | api key | password |\n|---|---|---|\n| admin | <secret> | <secret> |",
    );
    expect(clean("| name | password |\n|---|---|\n| admin | maplecandle |")).toBe(
      "| name | password |\n|---|---|\n| admin | <secret> |",
    );
    expect(clean("api key | maplecandle | note")).not.toContain("maplecandle");
    expect(clean("Password for the staging box:\nit should be maplecandle")).not.toContain(
      "maplecandle",
    );
    expect(clean("My password\n(for staging)\nWindows11")).not.toContain("Windows11");
  });

  it("keeps the whole value covered after a label", () => {
    const grouped = "3abc(maplecandle";
    for (const source of [
      "Token:\n  maplecandle and token",
      "secret:\n10.0.0.4 access_token:\nmaplecandle again",
      "secret:\nuser=admin;csrf_token:\nmaplecandle#613a9\\n",
      `Auth:${grouped};`,
      "password:\nBasic\nmaplecandle on db",
      "secret:\ncurl Basic\nmaplecandle again",
      "secret:\n{ API key header maplecandle/mzFE and token\nRetry failed",
      "-password=\nviolet:maplecandle in the header",
      "secret:\n> Digest\nmaplecandle",
    ]) {
      expect(clean(source), source).not.toContain("maplecandle");
    }
  });

  it("keeps ordinary words and measurements near a password label", () => {
    for (const word of ["sha256", "1024px", "12:30", "v1.2.3"]) {
      const source = `Password\n${word}`;
      expect(clean(source)).toBe(source);
    }
    // People pick a product as a password, so one that stands alone under the label goes.
    for (const word of ["Windows11", "iPhone15", "Chrome131"]) {
      expect(clean(`Password\n${word}`)).toBe("Password\n<secret>");
      expect(clean(`The password dialog is cut off on ${word}.`)).toContain(word);
    }
    for (const source of [
      "The password field is cut off on Windows11!",
      "Password reset works again on iPhone15!",
      "I changed my password on 12/30 and now sync fails.",
      "비밀번호를 12/30에 바꿨어요",
      "Saving the new password returns HTTP500 every time.",
      "The password field on port 8080 is blank.",
      "비밀번호 입력 화면이 8080번 포트에서 멈춰요",
      "비밀번호 오류가 이슈 1777번이랑 같아요",
      "비번 입력창이 Windows11! 에서 깨져요",
      "Pressing the key fires onKeyDown(13) twice.",
      "The token list: items[0] is empty.",
      "The password field is empty.\nEnvironment:\nLenovo Thinkpad",
    ]) {
      expect(clean(source)).toBe(source);
    }
    expect(clean("I typed Windows11! into the password box.")).toBe(
      "I typed <secret> into the password box.",
    );
    expect(clean("The password finally works!!")).toBe("The password finally works!!");
    expect(clean("비밀번호를 120일 후에 바꿔요")).toBe("비밀번호를 120일 후에 바꿔요");
  });

  it("locates password columns across a wide report header", () => {
    const header = " |".repeat(32768) + "pw |".repeat(16384);
    const row = "ok|" + "|".repeat(32767) + "AB4321|" + "|".repeat(16382) + "maplecandle|";
    expect(
      maskSecrets(header + "\n" + row, undefined)
        .split("\n")
        .at(-1),
    ).toBe("ok|" + "|".repeat(32767) + "<secret>|" + "|".repeat(16382) + "<secret>|");
    const keys = "key |".repeat(26000);
    const prefix = "ok" + "|".repeat(25999);
    expect(maskSecrets(`${keys}\n${prefix}473829|`, undefined)).toBe(`${keys}\n${prefix}<secret>|`);
  });

  it("leaves no password a person picks where one can stand", () => {
    const picked = [
      "hunter2",
      "Summer24!",
      "TEMP1234",
      "48291637",
      "maple-river-42",
      "maplecandle",
    ];
    for (const value of picked) {
      for (const source of [
        `Password (staging): ${value}`,
        `The password should be ${value}`,
        `Password - ${value}`,
        `setPassword("${value}") throws`,
        `user,password\nadmin,${value}`,
        "| user | password |\n|---|---|\n" + "| a | b |\n".repeat(7) + `| admin | ${value} |`,
        `my password is ${value} but login fails`,
        `비밀번호(운영): ${value}`,
        `비밀 번호 ${value}`,
        `pw는 ${value}이에요`,
        `{"user": "admin", "pass": "${value}"}`,
        `user/pass: admin/${value}`,
        `ALTER USER app WITH PASSWORD '${value}';`,
        `{"name": "DB_PASSWORD", "value": "${value}"}`,
      ]) {
        expect(clean(source), source).not.toContain(value.replace("!", ""));
      }
    }
  });

  // Made up. People also pick what looks like a product, a year, a code, a birthday or a step.
  const shaped = [
    "postgres123",
    "mysql123!",
    "IT2024!",
    "KS1234",
    "1225hs",
    "test-123",
    "482916",
    "tkfkdgo!!",
    "dragon#",
    "moon&sun",
  ];
  const leaves = (source: string, value: string) =>
    expect(clean(source), source).not.toContain(value.replace(/[!#]+$/u, ""));

  it("takes a password built like a product or a code for one, wherever its label points", () => {
    for (const value of shaped) {
      for (const source of [
        `Password for staging: ${value}`,
        `I changed the password to ${value} and it fails.`,
        `My password is ${value} but the app says no.`,
        `I typed ${value} into the password box and it froze.`,
        `I opened the password dialog. Then I typed ${value}.`,
        `The username and password are admin and ${value}.`,
        `The password dialog wants my old one.\n"${value}" is refused.`,
        `Password? It's ${value}.`,
        `My password (${value}) gets cut after 5 characters.`,
        `Passwords with a symbol, e.g. ${value}, are refused.`,
        `It asks for my password, which is ${value}, twice.`,
        `I typed ${value} and pressed Enter.\nIt says the password is wrong.`,
        `비밀번호를 ${value}로 바꿨는데 안 돼요`,
        `비밀번호는 ${value} 인데 로그인이 안 돼요`,
        `비밀번호가 ${value}일 때만 로그인이 안 돼요`,
        `비밀번호가 맞는데(${value}) 틀리대요`,
        `DB 비번 ${value} 넣으면 튕겨요`,
        `비밀번호 창을 열었어요. ${value} 를 넣었더니 멈췄어요.`,
        `${value} 이게 비번이야`,
        `아이디/비번: admin/${value}`,
      ])
        leaves(source, value);
    }
  });

  it("finds a password in settings, tables and commands", () => {
    for (const value of shaped) {
      for (const source of [
        `- name: DB_PASSWORD\n  value: ${value}`,
        `- value: ${value}\n  name: DB_PASSWORD`,
        `user, password\nadmin, ${value}`,
        `user      password\nadmin     ${value}`,
        `user      password\n--------  --------\nadmin     ${value}`,
        `\u2502 user \u2502 password \u2502\n\u2502 admin \u2502 ${value} \u2502`,
        `CREATE USER 'admin'@'%' IDENTIFIED BY '${value}';`,
        `requirepass ${value}`,
        `htpasswd -b users admin ${value}`,
      ])
        leaves(source, value);
    }
  });

  it("knows more names for a password, and signing in with one", () => {
    for (const value of ["hunter2", "KS1234", "482916", "tkfkdgo!!"]) {
      for (const source of [
        `The verification code is ${value}`,
        `2FA code ${value}`,
        `The PIN is ${value}`,
        `p/w ${value}`,
        `Here is my login: mira / ${value}`,
        `Login details: mira, ${value}`,
        `I can't log in with ${value}.`,
        `핀번호 ${value} 입력하면 앱이 꺼져요`,
        `인증번호 ${value} 을 넣어도 안 돼요`,
        `비빌번호는 ${value} 예요`,
        `계정 정보 mira ${value} 입니다`,
        `admin/${value} 로 로그인하면 안 돼요`,
        `La parola d'accesso: ${value}`,
      ])
        leaves(source, value);
    }
  });

  it("reads a long header with many labels once", () => {
    // Cells times labels, or labels times rows, would take minutes here.
    const pipes = " |".repeat(120_000) + "pw |".repeat(60_000) + "\n| hunter2 | y |\n";
    const dashes = `${"password ".repeat(20_000)}\n${"-------- ".repeat(20_000)}\n${"a1b2\n".repeat(40_000)}`;
    const commas = `${"pw,".repeat(500)}x\n${"a1b2,".repeat(60_000)}`;
    for (const text of [pipes, dashes, commas])
      expect(reportText(names, [{ text }])("The window opens.")).toBe("The window opens.");
  });

  it("finds a value whose label stands in another field", () => {
    const base = { kind: "bug", area: "chat", severity: "minor", title: "It closes" } as const;
    const label = "The password dialog closes when I press Enter.";
    for (const value of ["hunter2", "Summer24!", "KS1234"]) {
      for (const input of [
        {
          ...base,
          title: "Password dialog rejects my input",
          happened: `Typed ${value} and Enter.`,
        },
        { ...base, title: `Typing ${value} closes it`, happened: "It is the right password." },
        { ...base, happened: label, expected: `${value} is accepted.` },
        { ...base, happened: label, workaround: `Typing ${value} by hand works.` },
        { ...base, happened: label, steps: ["Open it", `Type ${value}`, "Press Enter"] },
      ])
        expect(JSON.stringify(cleanReport(input, names))).not.toContain(value.replace("!", ""));
    }
  });

  it("removes a value from every field once one of them labels it", () => {
    const value = "maple-river-42";
    const report = cleanReport(
      {
        kind: "bug",
        area: "chat",
        severity: "minor",
        title: `Sign-in with ${value} fails`,
        happened: `My password is ${value}, which was candle before the update.`,
        expected: `${value} works, and so does the candle icon`,
        workaround: `I typed (${value}).`,
        steps: ["Open the password dialog", "Type maplecandle", "Press Enter", `See ${value}로`],
      },
      names,
    );
    expect(report).toMatchObject({
      title: "Sign-in with <secret> fails",
      expected: "<secret> works, and so does the candle icon",
      workaround: "I typed (<secret>).",
      steps: ["Open the password dialog", "Type <secret>", "Press Enter", "See <secret>"],
    });
  });

  it("resumes after one indented value or a paragraph of structured text", () => {
    for (const source of [
      "password:\n\n  violet value\n    deeper\n  Retry failed",
      "DB_PASS:\r\nviolet\r\n  deeper\r\nRetry failed",
      "API key: {\nviolet\ndeeper\n\nRetry failed",
      'password: "violet\ndeeper\n\nRetry failed',
      "my_key: (violet\ndeeper\n\nRetry failed",
      'my password is "violet phrase\ndeeper\n\nRetry failed',
      "API key (violet phrase\ndeeper\n\nRetry failed",
      'password:\n"violet\ndeeper\n\nRetry failed',
    ]) {
      expect(clean(source), source).not.toMatch(/violet|deeper/u);
      expect(clean(source), source).toContain("Retry failed");
    }
  });

  it("redacts even short values in assignments, prose, markup and command arguments", () => {
    // Kept apart from its command: written out after "curl -u", the secret scan of each commit takes it for a real login.
    const login = "admin:violet";
    for (const source of [
      ...[
        "DB_PASS",
        "SMTP_PASS",
        "DB_PWD",
        "ENCRYPTION_KEY",
        "STRIPE_KEY",
        "OPENAI_KEY",
        "GH_PAT",
        "SERVICE_ROLE_KEY",
        "ADMIN_PIN",
      ].map((key) => key + "=violet"),
      "Server=dbhost;Uid=sa;Pwd=violet;",
      "**Password:** violet",
      "**password**: violet",
      "| password | violet |",
      "<password>violet</password>",
      "API Key: violet",
      "Secret Key: violet",
      "AWS Secret Access Key [None]: violet",
      "my password is violet",
      "비번은 violet 이야",
      "암호 violet",
      "토큰: violet",
      "비밀번호: violet",
      "password=abc,violet",
      "DB_PASS='hello violet'",
      `curl -u ${login} https://example.invalid/`,
      "mysql -u root -pviolet",
      "docker login -u me -p violet",
    ]) {
      expect(clean(source), source).not.toContain("violet");
    }
  });
  it("withholds opaque words with and without a label in all report fields", () => {
    for (const padding of ["", "=", "=="]) {
      expect(clean("q".repeat(32 - padding.length) + padding)).toBe("<secret>");
    }
    const mixed = "aB3d".repeat(4);
    const hex = "ab29".repeat(8);
    const base64 = "abcd+xy/".repeat(5);
    const upper = "TEST".repeat(4);
    for (const source of [
      mixed,
      hex,
      base64,
      "dop_v1_" + hex,
      "sbp_" + hex,
      "shpat_" + hex,
      "dapi" + hex,
      "AGE-SECRET-KEY-1" + upper,
      "_AKIA" + upper + "_",
      "key\\nAKIA" + upper,
      "key\\nglpat-" + mixed,
      "Access key ID,Secret access key\nAKIA" + upper + "," + base64,
    ]) {
      expect(clean(source), source).not.toMatch(/aB3d|ab29|abcd|TEST/u);
    }
    const value = "DB_PASS=" + mixed;
    const result = cleanReport(
      {
        kind: "bug",
        area: "chat",
        severity: "minor",
        title: value,
        happened: value,
        expected: value,
        steps: [value],
        workaround: value,
      },
      names,
    );
    expect([
      result.title,
      result.happened,
      result.expected,
      ...result.steps!,
      result.workaround,
    ]).toEqual(Array(5).fill("DB_PASS=<secret>"));
  });
  it("removes encoded keys, bot identifiers and multiline credentials", () => {
    const key = "AKIA" + "TEST".repeat(4);
    for (const source of [
      key.replace("AKIA", "AKIA<wbr>"),
      [...key].map((c) => "&#" + c.charCodeAt(0) + ";").join(""),
      [...key].map((c) => String.fromCodePoint(0x1d400 + c.charCodeAt(0) - 65)).join(""),
      "1234567890:" + "ab3D".repeat(9),
      'password: {\n  "field": "violet value"\n}',
      'DB_PASS="first\nsecond violet"',
      "private_key: |\n  violet value",
      "DB_PASS:\n  hello violet",
      'API_KEY: \n  "violet"',
      "DB_PASS=\n  violet words",
      "C:\\Users\\" + "a".repeat(130) + " violet",
      "Access key ID,Secret access key\nname,violet\nsecond,violet",
      "postgresql+psycopg2://user:violet@host.invalid/db",
    ]) {
      expect(clean(source), source).not.toMatch(/TEST|&#|𝐓|1234567890|violet/u);
    }
  });
  it("follows wrapped keys through short final fragments", () => {
    for (const separator of ["\n", "\r", "\r\n  ", "\n> ", "\n│ ", " \\\n", "\u2028"]) {
      const source = ["sk-ant-api03-" + "ab3D".repeat(6), "middlepart", "lastbit"].join(separator);
      expect(clean(source), separator).not.toMatch(/ab3D|middlepart|lastbit/u);
    }
  });
  it("withholds long tokens in every field before clipping", () => {
    for (const field of ["title", "happened", "expected", "step", "workaround"] as const) {
      expect(clean("before " + ".".repeat(600) + " after", field)).toBe("before <secret> after");
    }
  });
  it("clips by code point after removing names, including beyond diagnostic character 500", () => {
    const directions = "🧭 🧭".repeat(198);
    const words = "a b".repeat(170);
    expect(clean(directions + " Mira!", "happened")).toBe(directions);
    expect(clean(words + " Mira", "happened")).toBe(words + " <user>");
    expect(clean("🧭".repeat(121), "title")).toBe("🧭".repeat(120));
    expect(clean("a bb".repeat(1550), "happened")).toBe("a bb".repeat(150));
  });
  it("accepts only known tool names and error identifiers, and omits empty fields but expected", () => {
    const input = {
      kind: "bug",
      area: "chat",
      severity: "minor",
      title: "Close",
      happened: "It hung",
    } as const;
    expect(
      cleanReport({ ...input, code: "demo_name" }, { ...names, project: ["demo_name"] }),
    ).toEqual({
      ...input,
      expected: "",
    });
    expect(
      cleanReport(
        {
          ...input,
          tool: "mcp__other__nabla_inbox_submit",
          code: "private.info",
          expected: " ",
          steps: ["\u200b"],
          workaround: "",
        },
        names,
      ),
    ).toEqual({ ...input, expected: "" });
    expect(
      cleanReport(
        { ...input, tool: "mcp__nabla-engine__nabla_inbox_submit", code: "bad_limit" },
        names,
      ),
    ).toEqual({ ...input, expected: "", tool: "nabla_inbox_submit", code: "bad_limit" });
  });
});
