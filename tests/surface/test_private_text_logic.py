"""가린 글의 순수 판정 - `frontend/src/lib/privateText.js` 를 node 로 불러 잰다(D703).

`maskLike` 의 가림 글은 값이 아니라 모양(길이 · 구분 글자의 자리)만 남긴다 - 같은 모양의 다른 두 주소가 같은 가림 글이 되는 것이 그 증명이다.
`splitEmails` 는 서버 문장(`Signed in as a@b.com`)을 글 조각과 메일 조각으로 나누고, `hasEmail` 은 바깥 표면이 꼬리표를 싣기 전에 거르는 판정이다.
node 가 없으면 skip 이다(`NABLA_REQUIRE_FRONTEND_TOOLS` 가 있으면 실패).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

PRIVATE_TEXT = REPO_ROOT / "frontend" / "src" / "lib" / "privateText.js"
KEEP = set("@.-_+")

RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, callsPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
process.stdout.write(JSON.stringify(calls.map(([fn, args]) => mod[fn](...args) ?? null)))
"""


def _js(tmp_path, *calls):
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 - 프런트 판정은 node 로 부른다")
    runner = tmp_path / "private-text.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([[fn, args] for fn, args in calls], ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(PRIVATE_TEXT), str(data)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_the_mask_keeps_only_the_shape_of_the_value(tmp_path):
    values = ["ada@example.com", "bob@company.org", "first.last+tag@mail-host.co_uk", "é@x.io", "owner@例子.公司", '"o connor"@example.com']
    masks = _js(tmp_path, *[("maskLike", [v]) for v in values])
    for value, mask in zip(values, masks):
        assert len(mask) == len(value) and mask != value, value
        for ch, got in zip(value, mask):
            assert got == ch if ch in KEEP else (got.isascii() and got.isalpha() and got not in KEEP), (value, ch, got)
    # 같은 모양(3 @ 7 . 3)의 다른 두 주소는 같은 가림 글이다 - 가림 글이 값에서 아무것도 끌어오지 않는다
    assert masks[0] == masks[1]
    # 채움 패턴 자체와 같은 주소여도 숨김 상태에서 원문이 DOM 에 남지 않는다(대소문자 포함)
    colliding = ["kqm@rvnzhp.xsb", "KQM@RVNZHP.XSB", "k@m.rv"]
    alt_masks = _js(tmp_path, *[("maskLike", [v]) for v in colliding])
    for value, mask in zip(colliding, alt_masks):
        assert len(mask) == len(value) and mask.lower() != value.lower(), (value, mask)
    assert _js(tmp_path, ("maskLike", [None]), ("maskLike", [12345]), ("maskLike", [""])) == ["", "kqmtr", ""]


def test_split_emails_cuts_a_server_sentence_into_text_and_email_parts(tmp_path):
    cases = [
        ("Signed in as a@example.com", [{"text": "Signed in as "}, {"email": "a@example.com"}]),
        ("a@x.io and b@y.org", [{"email": "a@x.io"}, {"text": " and "}, {"email": "b@y.org"}]),
        ("No email here", [{"text": "No email here"}]),
        ("Signed in as a@example.com.", [{"text": "Signed in as "}, {"email": "a@example.com"}, {"text": "."}]),
        ("Signed in as a@host.123.", [{"text": "Signed in as "}, {"email": "a@host.123"}, {"text": "."}]),
        ("Signed in as a@host.xn--p1ai", [{"text": "Signed in as "}, {"email": "a@host.xn--p1ai"}]),
        ("Ada <ada@mail.example.com>, ok", [{"text": "Ada <"}, {"email": "ada@mail.example.com"}, {"text": ">, ok"}]),
        ("user@localhost", [{"text": "user@localhost"}]),                     # 최상위 도메인이 없으면 주소로 보지 않는다
        # 국제화 도메인 - 유니코드 글자의 끝자리 · 로컬 부분, 결합 문자가 든 끝자리(भारत), 그 표기의 마침표(。)
        ("Signed in as owner@例子.公司", [{"text": "Signed in as "}, {"email": "owner@例子.公司"}]),
        ("用户@例子.广告。", [{"email": "用户@例子.广告"}, {"text": "。"}]),
        ("a@bücher.de and x@नमस्ते.भारत", [{"email": "a@bücher.de"}, {"text": " and "}, {"email": "x@नमस्ते.भारत"}]),
        ("owner@例子。公司 ok", [{"email": "owner@例子。公司"}, {"text": " ok"}]),
        ("@例子 · 例子.公司 · pkg@1.2.3", [{"text": "@例子 · 例子.公司 · pkg@1.2.3"}]),       # 앞이 없는 @ · @ 없는 도메인 · 판 번호는 주소가 아니다
        # 판 번호 - 도메인 자리 전체가 숫자 라벨뿐이면 주소가 아니다(앞의 몇 라벨만 떼어 `.0` 을 남기지 않는다)
        ("codex@0.120.0 · node@18.20.4 · v@1.2", [{"text": "codex@0.120.0 · node@18.20.4 · v@1.2"}]),
        # 프리릴리스 · 빌드 꼬리가 붙은 SemVer 도 낱말 전체로 읽는다(끝의 문장 부호는 빼고) - 글자가 든 `0.120.0-beta` 라도 주소가 아니다
        ("codex@0.120.0-beta.1 and pkg@1.2.3-rc.1+build.4.", [{"text": "codex@0.120.0-beta.1 and pkg@1.2.3-rc.1+build.4."}]),
        # RFC 5321 의 대괄호 주소(IPv4 · IPv6) - 숫자뿐이어도 대괄호로 감쌌으면 주소다
        ("Signed in as owner@[192.0.2.1].", [{"text": "Signed in as "}, {"email": "owner@[192.0.2.1]"}, {"text": "."}]),
        ("x owner@[IPv6:2001:db8::1] y", [{"text": "x "}, {"email": "owner@[IPv6:2001:db8::1]"}, {"text": " y"}]),
        ("x owner@[ipv6:2001:db8::1] y", [{"text": "x "}, {"email": "owner@[ipv6:2001:db8::1]"}, {"text": " y"}]),   # IPv6 표지는 대소문자를 가리지 않는다
        # 프리릴리스 뒤에는 숫자 마디만 판 번호다 - 글자 라벨이 이어지는 도메인은 주소다
        ("owner@1.2.3-mail.example.com or owner@1.2.3-beta.example.com",
         [{"email": "owner@1.2.3-mail.example.com"}, {"text": " or "}, {"email": "owner@1.2.3-beta.example.com"}]),
        # 판 번호를 감싼 괄호 · 대괄호는 낱말에 들지 않는다 - 낱말은 도메인 · 판 번호에 드는 글자까지다
        ("Codex [codex@0.120.0] (codex@0.120.0-beta.1) codex@0.120.0-beta", [{"text": "Codex [codex@0.120.0] (codex@0.120.0-beta.1) codex@0.120.0-beta"}]),
        ("{codex@0.120.0} codex@0.120.0/linux codex@0.120.0_x", [{"text": "{codex@0.120.0} codex@0.120.0/linux codex@0.120.0_x"}]),
        ("owner@example.com/path", [{"email": "owner@example.com"}, {"text": "/path"}]),
        # 빌드 꼬리(`+…`)가 있는 SemVer 2.0 은 프리릴리스 마디가 무엇이든 판 번호다 - `+` 는 DNS 이름에 없다
        ("codex@0.120.0-beta.preview+build.4 codex@0.120.0+build.1 codex@0.120.0-rc.1",
         [{"text": "codex@0.120.0-beta.preview+build.4 codex@0.120.0+build.1 codex@0.120.0-rc.1"}]),
        ("owner@1.2.3-alpha.example.org", [{"email": "owner@1.2.3-alpha.example.org"}]),   # 빌드 꼬리가 없으면 글자 라벨이 이어지는 도메인은 주소다
        # 로컬 부분 - 안쪽 아포스트로피와 흔한 atext 는 주소에 들고, 감싼 따옴표 · 경로 · 대입 · 강조 글자는 들지 않는다
        ("o'connor@example.com", [{"email": "o'connor@example.com"}]),
        ("'owner@example.com'", [{"text": "'"}, {"email": "owner@example.com"}, {"text": "'"}]),
        ("\"o'connor\"@example.com", [{"email": "\"o'connor\"@example.com"}]),
        ("owner@example.com's Organization", [{"email": "owner@example.com"}, {"text": "'s Organization"}]),
        ("CLAUDE_CONFIG_DIR=C:\\Profiles\\work@example.test", [{"text": "CLAUDE_CONFIG_DIR=C:\\Profiles\\"}, {"email": "work@example.test"}]),
        # RFC 5322 atext 는 전부 로컬 부분에 든다 - 빠진 글자가 있으면 그 앞이 가림 밖에 남는다(`support=`). 앞에 붙은 atext(`**`)는 주소째 가린다
        ("=@example.test", [{"email": "=@example.test"}]),
        ("support=eu@example.test", [{"email": "support=eu@example.test"}]),
        ("a!#$%&'*+-/=?^_`{|}~b@example.test", [{"email": "a!#$%&'*+-/=?^_`{|}~b@example.test"}]),
        ("**owner@example.com**", [{"email": "**owner@example.com"}, {"text": "**"}]),
        ("...owner@example.com · mailto:owner@example.com", [{"text": "..."}, {"email": "owner@example.com"}, {"text": " · mailto:"}, {"email": "owner@example.com"}]),
        # 도메인은 DNS 이름의 글자(글자 · 숫자 · 하이픈과 라벨을 나누는 마침표)까지다 - 경로 · 질의 · 조각 · 포트 · 역슬래시를 삼키지 않는다
        ("Signed in as owner@example.com/path.with.dots", [{"text": "Signed in as "}, {"email": "owner@example.com"}, {"text": "/path.with.dots"}]),
        ("C:\\Profiles\\work@example.test\\subdir", [{"text": "C:\\Profiles\\"}, {"email": "work@example.test"}, {"text": "\\subdir"}]),
        ("owner@example.com?a=b.c", [{"email": "owner@example.com"}, {"text": "?a=b.c"}]),
        ("owner@example.com#sec.1", [{"email": "owner@example.com"}, {"text": "#sec.1"}]),
        ("owner@example.com?a=b.cd#sec.12", [{"email": "owner@example.com"}, {"text": "?a=b.cd#sec.12"}]),
        ("owner@example.com:8080/x.yz", [{"email": "owner@example.com"}, {"text": ":8080/x.yz"}]),
        # 경로 속 주소 - 로컬 부분이 `/` 로 시작하거나 `/` 가 둘 이상이면 경로라 마지막 `/` 뒤만 주소다(`a/b@…` 는 그대로 주소째)
        ("/Users/demo/profiles/workspace.owner@example.test/work",
         [{"text": "/Users/demo/profiles/"}, {"email": "workspace.owner@example.test"}, {"text": "/work"}]),
        ("~/profiles/x@example.test · https://user@example.com/path",
         [{"text": "~/profiles/"}, {"email": "x@example.test"}, {"text": " · https://"}, {"email": "user@example.com"}, {"text": "/path"}]),
        ("a/b@example.com", [{"email": "a/b@example.com"}]),
        ("/x/@example.test", [{"email": "/x/@example.test"}]),                 # 마지막 `/` 뒤가 비면 자르지 않는다(통째로 가린다)
        # 주소를 감싼 백틱 한 쌍은 코드 표시라 주소 밖이다 - 짝이 없는 머리 백틱은 atext 라 주소째다
        ("Read `owner@example.test` (user scope)", [{"text": "Read `"}, {"email": "owner@example.test"}, {"text": "` (user scope)"}]),
        ("`owner@example.test", [{"email": "`owner@example.test"}]),
        ("[owner@example.com]", [{"text": "["}, {"email": "owner@example.com"}, {"text": "]"}]),
        # 따옴표로 감싼 로컬 부분(RFC 5321) - 따옴표째 주소다. 뒤에 @ 가 없는 따옴표 말은 글이다
        ('Signed in as "o connor"@example.com.', [{"text": "Signed in as "}, {"email": '"o connor"@example.com'}, {"text": "."}]),
        ('Ada "the first" <ada@example.com>', [{"text": 'Ada "the first" <'}, {"email": "ada@example.com"}, {"text": ">"}]),
        ('"a@b"@example.com', [{"email": '"a@b"@example.com'}]),
        ("", []),
        (None, []),
    ]
    # atext 하나하나가 첫 글자여도 주소째다 - 아포스트로피는 감싼 따옴표로, 앞의 `/` 는 경로 구분자로 보고 밖에 둔다
    cases += [(f"{ch}x@example.test", [{"email": f"{ch}x@example.test"}]) for ch in "!#$%&*+-=?^_`{|}~"]
    cases += [("'x@example.test", [{"text": "'"}, {"email": "x@example.test"}]),
              ("/x@example.test", [{"text": "/"}, {"email": "x@example.test"}])]
    # 따옴표 로컬 부분의 이스케이프(`\"` · `\\`)는 주소 안이다. 역슬래시를 겹쳐 쓴 글(Python `!r` - `\\"`)은 정규식이 뒤쪽 따옴표 글만 맞히므로
    # 이스케이프된 여는 따옴표에서 같은 줄의 앞 따옴표까지 넓힌다 - 앞머리(`review-owner`)가 글 조각에 남지 않는다
    bs = chr(92)
    rfc, doubled = f'"review-owner{bs}"workspace! test"@example.test', f'"review-owner{bs}{bs}"workspace! test"@example.test'
    cases += [(rfc, [{"email": rfc}]),
              (f'"a{bs}{bs}b"@example.test', [{"email": f'"a{bs}{bs}b"@example.test'}]),
              (f'answered without the token: "{rfc}"', [{"text": 'answered without the token: "'}, {"email": rfc}, {"text": '"'}]),
              (f"answered without the token: '{doubled}'", [{"text": "answered without the token: '"}, {"email": doubled}, {"text": "'"}]),
              (f'x "a{bs}{bs}"b{bs}{bs}"c"@example.test', [{"text": "x "}, {"email": f'"a{bs}{bs}"b{bs}{bs}"c"@example.test'}]),
              (f'say "hi" then "x{bs}{bs}"y"@example.test',
               [{"text": 'say "hi" then '}, {"email": f'"x{bs}{bs}"y"@example.test'}])]
    # 바깥 따옴표 주소가 안쪽 주소(`hint@inside.test`)를 품으면 바깥 주소 하나다 - 겹친 이스케이프에서 정규식이 안쪽 주소를 먼저 맞혀도 넓힌 바깥 주소가
    # 그것을 품어 합친다. 앞서 끝난 다른 주소는 그대로 따로 선다
    for escape in (f'{bs}"', f'{bs}{bs}"'):
        outer = f'"hint@inside.test review-owner{escape}workspace! test"@example.test'
        cases += [(outer, [{"email": outer}]),
                  (f"answered without the token: '{outer}'", [{"text": "answered without the token: '"}, {"email": outer}, {"text": "'"}]),
                  (f'answered without the token: "{outer}"', [{"text": 'answered without the token: "'}, {"email": outer}, {"text": '"'}]),
                  (f"a@x.test {outer} b@y.test", [{"email": "a@x.test"}, {"text": " "}, {"email": outer}, {"text": " "}, {"email": "b@y.test"}])]
    out = _js(tmp_path, *[("splitEmails", [text]) for text, _ in cases])
    for (text, want), got in zip(cases, out):
        assert got == want, text
        assert "".join(part.get("text", part.get("email", "")) for part in got) == (text or "")   # 조각을 이으면 원문이다


def test_a_quote_at_the_very_start_and_a_long_text_are_read_in_a_moment(tmp_path):
    """주소는 `@` 에서 거꾸로 찾는다. 짝이 없는 따옴표에서 멈추고, `@` 가 없는 긴 낱말을 글자마다 다시 읽지 않는다 - 고치기 전에는 아래 긴 글 하나에
    1분이 넘게 걸려 화면이 멈췄다(`_js` 는 60초를 기다린다)."""
    size = 400_000
    bs = chr(92)
    cases = [
        ('"@example.test', [{"text": '"@example.test'}]),
        ('""@example.test', [{"text": '""@example.test'}]),
        ('"a\n b"@example.test', [{"text": '"a\n b"@example.test'}]),          # 따옴표 글은 줄을 넘지 않는다
        (f'"a b{bs}"@example.test', [{"text": f'"a b{bs}"@example.test'}]),     # 닫는 따옴표가 이스케이프되면 닫히지 않는다
        ('x@a.test"b c"@example.test', [{"email": "x@a.test"}, {"email": '"b c"@example.test'}]),
        ("a@b.test@example.test", [{"email": "a@b.test"}, {"text": "@example.test"}]),
        ("a" * size, [{"text": "a" * size}]),
        ("QUJDRA+/" * (size // 8) + " a@example.test", [{"text": "QUJDRA+/" * (size // 8) + " "}, {"email": "a@example.test"}]),
        ('"@example.test' + "a" * size, [{"text": '"@example.test' + "a" * size}]),
        ("a@example.test" + "." * size + "b", [{"email": "a@example.test"}, {"text": "." * size + "b"}]),
    ]
    out = _js(tmp_path, *[("splitEmails", [text]) for text, _ in cases])
    for (text, want), got in zip(cases, out):
        assert got == want, text[:60]


def test_split_emails_keeps_addresses_in_config_paths_whole(tmp_path):
    """설정 폴더 경로가 든 글(MCP & plugins 의 대상 · 오류 · 툴팁, Instructions 의 경로) - 경로 속 주소는 한 메일 조각에 통째로 들고, 백틱이 낀 주소
    (`work`@…`)도 가림 밖으로 새지 않는다. 사용자 영역 글자(U+E000)가 든 경로는 그대로 글이다. 옛 방법 줄(`labelRuns`)이 재던 경계를 그 줄 없이 잰다."""
    pua = chr(0xE000)
    cases = [
        (f"Read C:\\Users\\demo\\.kimi{pua}\\config.toml (user scope)", None),
        ("Read `owner@example.test` (user scope)", "owner@example.test"),
        ("Read C:\\Profiles\\work`@example.test\\config.toml", "work`@example.test"),
        ("Read `C:\\Profiles\\work@example.test\\.claude.json`", "work@example.test"),
        ("C:\\Profiles\\work@example.test\\.claude.json", "work@example.test"),
    ]
    out = _js(tmp_path, *[("splitEmails", [text]) for text, _ in cases])
    for (text, address), got in zip(cases, out):
        assert "".join(part.get("text", part.get("email", "")) for part in got) == text   # 조각을 이으면 원문이다
        emails = [part["email"] for part in got if "email" in part]
        if address is None:
            assert emails == [], text
        else:
            assert any(address in email for email in emails), (text, got)               # 주소가 한 조각 안에 통째로 있다
            assert all(address not in part.get("text", "") and "@" not in part.get("text", "") for part in got), (text, got)


def test_clip_never_cuts_an_address_in_the_middle(tmp_path):
    """잘린 주소(`work@example.t`)는 메일 판정을 빠져나가 가림 밖에 남는다 - 자를 자리가 주소 안이면 주소를 통째로 남긴다."""
    cases = [
        (("Signed in as work@example.test today", 20), "Signed in as work@example.test"),
        (("a@example.test and more text", 3), "a@example.test"),
        (("x" * 70, 60), "x" * 60),
        (("short", 60), "short"),
        (("", 60), ""),
    ]
    out = _js(tmp_path, *[("clipOutsideEmails", list(args)) for args, _ in cases])
    assert out == [want for _, want in cases]


def test_has_email_is_true_only_for_text_that_carries_an_address(tmp_path):
    cases = [("x a@b.co", True), ("x a@b.123", True), ("owner@例子.公司", True), ('"o connor"@example.com', True), ("ChatGPT Plus", False),
             ("@handle", False), ("例子.公司", False), ("codex@0.120.0", False), ("codex@0.120.0-beta.1", False), ("owner@[192.0.2.1]", True),
             ("owner@[ipv6:2001:db8::1]", True), ("owner@1.2.3-mail.example.com", True), ("Codex [codex@0.120.0]", False),
             ("o'connor@example.com", True), ("'owner@example.com'", True), ("C:\\Profiles\\work@example.test\\subdir", True),
             ("codex@0.120.0-beta.preview+build.4", False), ("codex@0.120.0+build.1", False), ("owner@1.2.3-alpha.example.org", True),
             ("=@example.test", True), ("support=eu@example.test", True), ("C:\\Profiles\\=@example.test", True),
             ("Claude Max", False), (None, False), (123, False)]
    assert _js(tmp_path, *[("hasEmail", [value]) for value, _ in cases]) == [want for _, want in cases]


def test_outer_label_strips_email_account_labels_from_outer_surfaces(tmp_path):
    cases = [
        (("Claude Code · ada@example.com", "claude-2"), "Claude Code"),
        (("Claude Code · a@b.123", "claude-2"), "Claude Code"),
        (("Claude Code · work", "claude-2"), "Claude Code · work"),
        (("ada@example.com", "claude-2"), "claude-2"),
        (("Codex (ada@example.com)", "codex-2"), "Codex"),
        (("ada@example.com", "bob@example.com"), ""),
        (("owner@例子.公司", "codex_seat"), "codex_seat"),
        (("Codex · owner@例子.公司", "codex-2"), "Codex"),
        (("Codex · \"o connor\"@example.com", "codex-2"), "Codex"),
        (("codex@0.120.0", "codex_seat"), "codex@0.120.0"),                   # 판 번호가 붙은 이름은 그대로 선다
        (("codex@0.120.0-beta.1", "codex_seat"), "codex@0.120.0-beta.1"),
        (("Codex [codex@0.120.0]", "codex_seat"), "Codex [codex@0.120.0]"),
        (("owner@1.2.3-mail.example.com", "codex_seat"), "codex_seat"),
        (("codex@0.120.0-beta.preview+build.4", "codex_seat"), "codex@0.120.0-beta.preview+build.4"),
        (("Claude Code · o'connor@example.com", "claude-2"), "Claude Code"),
        (("=@example.test", "codex_seat"), "codex_seat"),
        (("Codex · support=eu@example.test", "codex-2"), "Codex"),
        (("Codex · owner@[IPv6:2001:db8::1]", "codex-2"), "Codex"),
        (("Codex `owner@example.test`", "codex-2"), "Codex"),                 # 주소를 감싼 백틱 한 쌍도 빈 껍데기로 남지 않는다
        (("", "claude-2"), "claude-2"),
        # 따옴표 로컬 부분 안의 구분 글자 · 문장 부호는 주소의 일부다 - `·` 로 가르거나 다듬으면 주소가 조각나 주소 아닌 글로 툴팁에 실린다
        (('"review-owner·workspace"@example.test', "files"), "files"),
        (('Failed to connect · Signed in as "review-owner·workspace"@example.test', "files"), "Failed to connect"),
        (('Claude · "o·connor"@example.com · work', "claude-2"), "Claude · work"),
        (('Codex ("review-owner · workspace"@example.test)', "codex-2"), "Codex"),
        (('Codex · "a, b; c: d (e) [f] <g> | h"@example.test', "codex-2"), "Codex"),
        (('Codex · "a`b`c"@example.test', "codex-2"), "Codex"),
        # 안쪽 주소를 품은 바깥 따옴표 주소(겹친 이스케이프)도 통째로 빠진다
        ((f'Failed to connect · "hint@inside.test review-owner{chr(92)}{chr(92)}"workspace! test"@example.test', "files"), "Failed to connect"),
    ]
    got = _js(tmp_path, *[("outerLabel", list(args)) for args, _ in cases])
    assert got == [want for _, want in cases]
    # 어느 결과에도 따옴표 로컬 부분의 조각이 남지 않는다
    assert not [g for g in got if "review-owner" in g or "workspace\"" in g or "connor" in g]


def test_a_relay_error_sentence_splits_out_its_address_for_the_masked_line(tmp_path):
    """계정 메뉴 · 로그인 덮개는 relay 의 오류 문장을 `PrivateInline` 으로 그린다(D703) - 문장 속 메일은 가린 조각으로 갈리고 나머지 글은 그대로 선다."""
    text = "Sign-in failed for owner@example.com: the code expired"
    parts, has = _js(tmp_path, ("splitEmails", [text]), ("hasEmail", [text]))
    assert [p["email"] for p in parts if p.get("email")] == ["owner@example.com"]
    assert "".join(p.get("text", "") for p in parts if not p.get("email")) == "Sign-in failed for : the code expired"
    assert has is True