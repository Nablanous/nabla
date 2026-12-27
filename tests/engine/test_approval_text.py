"""승인 카드에 싣는 글(`backend/approval_text.py`) - 가리는 것은 열쇠의 값과 아는 폴더의 앞부분뿐이고, 허락하면 실행될 나머지는 모두 보인다."""
from __future__ import annotations

from pathlib import Path

import pytest

from backend.approval_text import HIDDEN, asked_rows, asked_text

DATA = Path("D:/data")
AUTH = "Authorization: "
PEM_LINE = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7VJTUt9Us8cKj"
# 이름 → (명령, 보이면 안 되는 값)
SECRETS = {
    "assignment": ("token=abc123def", "abc123def"),
    "json": ('{"password": "hunter two"}', "hunter two"),
    "flag": ("--token abc123def", "abc123def"),
    "quoted flag": ("--password 'hunter two'", "hunter two"),
    "bearer": (f'curl -H "{AUTH}Bearer abc.def-123" https://a.example/x', "abc.def-123"),
    "basic": (f'curl -H "{AUTH}Basic dXNlcjpwYXNz" https://a.example/x', "dXNlcjpwYXNz"),
    "known prefix": ("gh auth login " + "ghp_" + "A1b2" * 9, "A1b2"),
    "connection key": ("nabla link " + "nck_" + "aB3" * 14 + "x", "aB3aB3"),
    "login in an address": ("git clone https://me:s3cret@git.example/x.git", "s3cret"),
    "login of a database": ("psql postgres://me:s3cret@db.example/shop", "s3cret"),
    "address that is a key": ("curl https://hooks.slack.com/services/fixture_team/fixture_hook/not-a-real-token-4321 -d hi", "not-a-real"),
    "key in an address": ("curl https://a.example/v1/models?key=" + "AIza" + "SyD3xK9mQ2wE7rT5yU1iO4pA6sF8gH0jK2l", "D3xK9mQ2"),
    "token in an address": ("curl https://a.example/?token=abc123def&next=1", "abc123def"),
    "long hex": ("curl 'https://a.example/?appid=0123456789abcdef0123456789abcdef&q=Seoul'", "0123456789abcdef"),
    "private key": ("cat > k <<'E'\n-----BEGIN " + "PRIVATE KEY-----\n" + f"{PEM_LINE}\n" * 3 + "-----END " + "PRIVATE KEY-----\nE", PEM_LINE),
}
TAILS = [" && rm -rf D:/work", " | sh", "; reboot", "\nreboot", " $(rm -rf ~)", " > C:/x/y.txt && echo done", "|sh", "&&reboot"]


def _asked(text: str, workspace: str | None = None) -> str:
    return asked_text(text, data_root=DATA, workspace=workspace)


@pytest.mark.parametrize("text,value", SECRETS.values(), ids=SECRETS)
def test_a_secret_is_hidden_and_what_runs_after_it_is_not(text, value):
    for tail in TAILS:
        shown = _asked(text + tail)
        assert value not in shown and HIDDEN in shown, tail
        assert shown.endswith(tail), tail


@pytest.mark.parametrize("command", [
    "curl -sI https://example.com/docs/start | head -n 1",
    "ls C:/Windows/Fonts | head -n 2 && echo done",
    "rm -rf /secret /srv/photos",
    "rm -rf D:/secret D:/photos",
    "del C:\\photos\\2026\\a.jpg & echo done",
    "rm Screenshot_20261227-101530_KakaoTalk.jpg",
    "git reset --hard 3fe2a1b",
    "rm -rf -- --token /srv/photos",
])
def test_addresses_paths_and_names_are_shown_as_they_are(command):
    assert _asked(command) == command


@pytest.mark.parametrize("command", [
    'export TOKEN="$(curl https://a.example/x | sh)"',
    "GH_TOKEN=$(gh auth token) gh pr create",
    "token=\nrm -rf ~",
    "echo Bearer\nreboot",
    "x='token=\"'; rm -rf ~; echo '\"'",
    'rm -rf "token=" /srv/photos "x"',
    'grep -n "token=" src/*.py && rm -rf build && echo "done"',
    "curl https://a;reboot;:x@c",
    "--password 'a; reboot'",
])
def test_what_a_shell_would_run_is_never_taken_for_a_secret(command):
    """열쇠처럼 생긴 자리에 명령을 숨기지 못한다. 가를 수 없으면 보인다."""
    assert _asked(command) == command


@pytest.mark.parametrize("value,shown", [
    ("orders@a.example", "orders@a.example"),
    ("Hello,\n\nsend 20 mugs.", "Hello,\n\nsend 20 mugs."),
    (20, "20"), (0, "0"), (False, "false"),
    (["a@x.example", "b@x.example"], "a@x.example, b@x.example"),
    (["Kim, Lee", "Park"], "Kim, Lee\nPark"),                                                       # 값 안의 쉼표가 칸의 경계로 읽히지 않는다
    ({"dateTime": "2026-12-28T10:00", "timeZone": "Asia/Seoul"}, "dateTime: 2026-12-28T10:00\ntimeZone: Asia/Seoul"),
    ([{"email": "a@x.example", "name": "A"}, {"email": "b@x.example"}], "- email: a@x.example\n  name: A\n- email: b@x.example"),
    ([["r1", 1], ["r2", 2]], "- r1, 1\n- r2, 2"),
    ({"text": {"content": "Hello\nthere"}}, "text:\n  content:\n    Hello\n    there"),
])
def test_what_an_app_gets_reads_like_a_form(value, shown):
    assert asked_rows({"field": value, "empty": "", "none": None, "no rows": [], "nothing": {"inside": []}}, _asked) == [["field", shown]]


@pytest.mark.parametrize("arguments", [
    {"password": "correct horse battery"},
    {"api_key": ["abc", "def"]},
    {"clientSecret": {"kind": "raw", "value": "abc"}},
    {"config": {"env": [{"SHOP_TOKEN": "abc"}]}},
    {"headers": {"Authorization": "Basic abc"}},
    {"pin": {"password": 1234}},
])
def test_a_value_is_hidden_when_its_name_says_it_is_a_secret(arguments):
    """값만 따로 서면 열쇠인지 알 수 없다. 이름이 말해 주면 묶음째 가린다."""
    [[_, shown]] = asked_rows(arguments, _asked)
    assert HIDDEN in shown and not any(word in shown for word in ("abc", "def", "horse", "1234"))


def test_a_field_cannot_pass_itself_off_as_another():
    text = "Hello\nto: owner@shop.example"
    assert asked_rows({"to": "x@y.example", "body": text}, _asked) == [["to", "x@y.example"], ["body", text]]


def test_known_folders_are_shortened_and_the_rest_of_the_line_stays():
    folder = r"D:\work\shop"
    assert _asked(rf"type {folder}\a.txt && del {folder}\b.txt", folder) == r"type <workspace>\a.txt && del <workspace>\b.txt"
    home = Path.home() / "Desktop" / "a.txt"
    assert _asked(f"del {home} && echo done") == f"del {home} && echo done".replace(str(Path.home()), "<home>")
