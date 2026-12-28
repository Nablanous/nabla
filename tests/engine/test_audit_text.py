"""감사 거름망(`backend.redact.audit_text`)이 무엇을 남기고 무엇을 가리는지 못 박는다.

활동 기록, 자동 기억, 에이전트끼리의 메일, 넘김 묶음이 모두 이것을 지난다. 남길 것을 지우면 기록이 무엇을 읽고 고쳤는지 말하지 못하고,
가릴 것을 남기면 열쇠와 이 PC 의 폴더가 나간다. 그래서 두 쪽을 나란히 잰다."""

import json
import random
import string
import time
from pathlib import Path

import pytest

from backend import adapter_trace, redact

ROOT = Path("C:/lab/data")
WORK = r"C:\lab\shop"
B = "\\"


def told(text: str, workspace: str | None = WORK) -> str:
    out = redact.audit_text(text, data_root=ROOT, workspace=workspace)
    assert redact.audit_text(out, data_root=ROOT, workspace=workspace) == out      # 두 번 지나는 글이 있다(기억 → 활동 기록)
    return out


# ── 남는 것 ────────────────────────────────────────────────────────────
@pytest.mark.parametrize("text", [
    "see https://example.com/docs/x, then go on",
    "see [the docs](https://example.com/docs) now",
    "curl http://127.0.0.1:18900/health && echo ok",
    "https://github.com/rust-lang/rust/pull/123?tab=files#diff-abc merged",
    "https://gitlab.com/o/r/-/merge_requests/12 done",
    "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42s 를 본다",
    "https://ko.wikipedia.org/wiki/서울 과 https://ko.wikipedia.org/wiki/%EC%84%9C%EC%9A%B8 은 같다",
    "https://en.wikipedia.org/wiki/Python_(programming_language) is long",
    "https://finance.naver.com/item/main.naver?code=005930 의 값",
    "https://example.com/gpt-5-6-sol-vs-claude-opus-5-6 / https://example.com/s41586-023-06221-2",
    "http://localhost:5173/@vite/client loads, https://unpkg.com/react@18.2.0/index.js too",
    "https://medium.com/@kim/a-story, https://stackoverflow.com/users/22656/jon-skeet",
    "https://example.com/login?next=/users/sign_in and https://app.example.com/#/home/overview",
    "http://[::1]:8000/a?b=c d",
    "<https://example.com/a> | https://example.com/b | 'https://example.com/c'",
    'startswith("https") and {"url": "https://example.com/docs"} more',
    "[그 대화](nabla-engine-thread://v2/env-one/thread-two) 에서 이어 간다",
])
def test_a_plain_link_and_the_rest_of_its_line_stay(text):
    assert told(text) == text


@pytest.mark.parametrize(("text", "shown"), [
    (r"read C:\lab\shop\src\a.ts and go on", r"read <workspace>\src\a.ts and go on"),
    ("read C:/lab/shop/src/a.ts and go on", "read <workspace>/src/a.ts and go on"),
    (json.dumps({"file_path": r"C:\lab\shop\src\app\a.ts"}), r'{"file_path": "<workspace>\\src\\app\\a.ts"}'),
    ("C:/lab/data/runs/today/run.json rest", "<data>/runs/today/run.json rest"),
    ("[a.ts](file:///C:/lab/shop/src/a.ts#L4) is fixed", "[a.ts](file:///<workspace>/src/a.ts#L4) is fixed"),
    ("http://localhost:5173/@fs/C:/lab/shop/src/a.ts?t=1 loads", "http://localhost:5173/@fs/<workspace>/src/a.ts?t=1 loads"),
])
def test_the_file_name_after_a_known_folder_stays(text, shown):
    assert told(text) == shown


@pytest.mark.parametrize("tail", ["/Documents/notes/a.txt", r"\Documents\notes\a.txt", r"\\Documents\\notes\\a.txt"])
def test_the_file_name_after_the_home_folder_stays(tail):
    home = str(Path.home())
    if tail.startswith(B * 2):
        home = home.replace(B, B * 2)
    elif tail.startswith("/"):
        home = home.replace(B, "/")
    assert told(f"open {home}{tail} next") == f"open <home>{tail} next"


@pytest.mark.parametrize("text", [
    "cat ./src/app/page.tsx && echo ok",
    "../lib/util/x.ts and src/app/x.ts",
    'import x from "@/components/ui/button"',
    json.dumps({"command": r"type src\components\Cart.jsx"}),
    "git fetch 2>/dev/null | tail -3; ls >/dev/null",
    json.dumps({"task": "Hand back, in plain English:\n\nthe worst first\tand why:\nthe line"}),
])
def test_relative_paths_and_plain_words_stay(text):
    assert told(text) == text


# ── 가려지는 것 ────────────────────────────────────────────────────────
@pytest.mark.parametrize("text", [
    r"open D:\clients\Acme Corp\plan b.txt next", "open D:/clients/Acme Corp/plan b.txt next", r"\\acme-nas\share\plan b.txt next",
    json.dumps({"path": r"D:\clients\Acme Corp\plan b.txt"}), json.dumps({"path": r"\\acme-nas\share\plan b.txt"}), "/home/acme/plan b.txt next",
    json.dumps({"text": "Look:\n/home/acme/plan b.txt"}), json.dumps({"text": "Look:\nD:\\clients\\Acme Corp\\plan b.txt"}),
    r"cl -IC:\tools\acme\include plan b.txt", r"cl /IC:\tools\acme\include plan b.txt", r"fileC:\temp\acme\plan b.txt", "file:///D:/clients/Acme/plan b.txt",
    "postgres://acme:pw@db.example/plan b.txt", "ssh://git@acme.example/plan b.txt",
])
def test_a_path_outside_the_known_folders_is_hidden_to_the_end_of_its_line(text):
    out = told(text)
    assert "<path>" in out and "acme" not in out.lower() and "plan b" not in out


@pytest.mark.parametrize(("text", "shown"), [
    (r"https://example.com/doc,C:\Users\alice\notes.txt", "https://example.com/doc,<path>"),
    ("https://example.com/doc;/Users/alice/notes.txt", "https://example.com/doc;<path>"),
    ("(https://example.com)/Users/alice/notes.txt", "(https://example.com)<path>"),
    ("'https://example.com'/Users/alice/notes.txt", "'https://example.com'<path>"),
    ("[https://example.com]/Users/alice/notes.txt", "[https://example.com]<path>"),
    (r"|https://example.com/a|C:\Users\alice\notes.md|", "|https://example.com/a|<path>"),
    ("https://example.com/a\u2192/etc/alice/sshd_config", "https://example.com/a\u2192<path>"),
    (r"see D:\alice\a.txt https://example.com/a and on", "see <path>https://example.com/a and on"),
])
def test_a_path_beside_a_link_is_hidden_and_the_link_stays(text, shown):
    assert told(text) == shown


@pytest.mark.parametrize("text", [
    r"https://example.com/docC:\Users\alice\notes.txt", r"https://example.com/docc:\users\alice\notes.txt", "https://example.com/docC:/Users/alice/x",
    "https://example.com/open?file=/Users/alice/.ssh/id_rsa", "https://example.com/x?path=/workspace/alice/.env", "https://example.com/x?p=/proj/alice/creds.json",
    "https://example.com/x#/data/alice/notes.txt", "https://example.com/a#/etc/alice/nginx.conf", "https://example.com/x?file=/Users/홍길동/alice.txt",
    "https://example.com/x?file=%2Fhome%2Falice%2F.ssh%2Fid_rsa", "https://example.com/x?file=%252Fhome%252Falice%252F.ssh%252Fid_rsa",
    "https://example.com/x?file=%2Fdata%2FMy%20Folder%2Falice.pem", "http://localhost:5173/@fs/D:/alice/My Project/a.ts", "http://localhost:5173/@fs/home/alice/a.ts",
    "https://example.com/" + "alice/" * 400,
])
def test_a_link_that_carries_a_path_of_this_pc_is_hidden_whole(text):
    out = told(f"open {text} next")
    assert "alice" not in out and out.endswith("<path>")


@pytest.mark.parametrize("link", [
    "hooks.slack.com/services/T000/B000/", "eu.hooks.slack.com/triggers/T000/12345/", "hooks.slack.com./services/T000/B000/", "hooks.slack-gov.com/workflows/T000/",
    "discord.com/api/webhooks/123456/", "ptb.discord.com/api/v10/webhooks/123456/", "contoso.webhook.office.com/webhookb2/1111-2222/",
    "outlook.office365.com/webhook/abc-123/IncomingWebhook/def/", "hooks.zapier.com/hooks/catch/123456/", "webhook.site/", "hook.eu1.make.com/",
    "prod-12.westus.logic.azure.com:443/workflows/abc/triggers/manual/paths/invoke?api-version=1&sig=",
    "default123.environment.api.powerplatform.com/powerautomate/workflows/abc?api-version=1&sig=",
])
def test_a_webhook_is_a_key_and_never_shows_its_end(link):
    for end in ("x" * 24, "abc-def", "q7Zr8Ys7Wq1"):
        assert end not in told(f"post to https://{link}{end} now")


@pytest.mark.parametrize(("link", "shown"), [
    ("https://x.example/a?sig=abc%2Bd&x=1", "https://x.example/a?sig=<redacted>&x=1"),
    ("https://x.example/a?x=1&X-Amz-Signature=abc&y=2", "https://x.example/a?x=1&X-Amz-Signature=<redacted>&y=2"),
    ("https://x.example/a?access_token=abc", "https://x.example/a?access_token=<redacted>"),
    ("https://x.example/#invite=abc", "https://x.example/#invite=<redacted>"),
    ("https://x.example/r?u=https%3A%2F%2Fy.example%2F%3Ftoken%3Dabc", "https://x.example/r?u=https%3A%2F%2Fy.example%2F%3Ftoken%3D<redacted>"),
    ("https://user:pw@x.example/a", "https://<redacted>@x.example/a"),
    ("https://user:p/w@x.example/a", "https://<redacted>@x.example/a"),
    ("https://ab12cd34@x.example/a", "https://<redacted>@x.example/a"),
    ("https://x.example/reset/a8Kd93jfLq2Zx7", "https://x.example/reset/<redacted>"),
    ("https://x.example/d/3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b/edit", "https://x.example/d/<redacted>/edit"),
])
def test_a_key_inside_a_link_is_hidden_and_the_rest_stays(link, shown):
    assert told(f"open {link} next") == f"open {shown} next"


def test_made_values_in_a_link_are_found_by_their_look():
    """이름 없는 자리의 열쇠(공유 · 초대 링크)는 글자의 종류가 자주 바뀌는 것으로 알아본다. 씨앗을 못 박아 늘 같은 값이다."""
    rng = random.Random(20261227)
    for letters, size in ((string.ascii_letters + string.digits, 16), (string.ascii_letters + string.digits, 22), ("0123456789abcdef", 24)):
        values = ["".join(rng.choices(letters, k=size)) for _ in range(300)]
        seen = [value for value in values if value in told(f"https://share.example/v/{value}")]
        assert len(seen) <= 6, (size, seen[:5])


@pytest.mark.parametrize(("text", "shown"), [
    ("Authorization: Basic dXNlcjpwYXNz", "Authorization: <redacted>"),
    ("authorization: token 0a1b2c3d", "authorization: <redacted>"),
    ("AWS_SECRET_ACCESS_KEY=abcd/1234+x next", "AWS_SECRET_ACCESS_KEY=<redacted> next"),
    ("secretKey: hunter2 next", "secretKey: <redacted> next"),
    ("private-key=hunter2 next", "private-key=<redacted> next"),
])
def test_a_named_key_never_shows_its_value(text, shown):
    assert told(text) == shown


def test_the_basic_value_of_a_header_in_a_command_or_in_json_is_hidden():
    header = "Authorization: Basic " + "dXNlcjpwYXNz"
    for text in (f'http get x.example "{header}" -v', json.dumps({"headers": {"Authorization": "Basic " + "dXNlcjpwYXNz"}})):
        assert "dXNlcjpwYXNz" not in told(text)


# ── 읽는 쪽 ────────────────────────────────────────────────────────────
def test_a_name_column_takes_names_and_no_links():
    """실행의 이름 칸(모델 · 도구)은 거름망이 손대지 않는 글만 받는다. 남기는 링크도 이름은 아니다."""
    assert adapter_trace._name("openai/gpt-5") == "openai/gpt-5"
    assert adapter_trace._name("https://x.example/a") is None


@pytest.mark.parametrize("part", [B, "a.", "https://a.b/c ", "https://user:", "https://a.b/" + "a." * 450 + " ", "<home>/a"])
def test_a_long_text_does_not_hold_the_run(part):
    """기록마다 지나는 자리다. 백슬래시만 이어진 글에서 제곱으로 느려지던 적이 있다(16,000자에 2초)."""
    text = "https://a.b/" + part * (100_000 // len(part))
    begun = time.process_time()
    told(text)
    assert time.process_time() - begun < 5


def test_url_credentials_are_bounded_by_the_last_at_in_each_word():
    plain = "https://localhost:5173/@vite " + "!" * 20000
    assert not redact.carries_url_cred(plain)
    text = plain + "\thttps://name:a/b@host.example/x\nhttps://key@host.example/"
    assert redact.carries_url_cred(text)
    assert redact.hide_url_cred(text) == plain + "\thttps://<redacted>@host.example/x\nhttps://<redacted>@host.example/"


def test_webhook_label_is_checked_only_in_the_host():
    assert redact._shown_link("https://sub.WeBHooks.example:8000/private") == "https://sub.WeBHooks.example:8000/<redacted>"
    for link in ("https://example.org/hooks.example/docs", "https://myhooks.example/docs", "http://" + "hook." * 5000):
        assert redact._shown_link(link) == link
