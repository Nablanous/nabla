"""API 에이전트의 그림 첨부(D585) — 요청 본문에 실리는 그림. 가짜 httpx transport 로 벤더에 나가는 본문을 잰다(실 API 0).

1. 무엇을 싣는가 — 파일 머리 바이트로 가린 PNG · JPEG, 장당 5MB · 합계 10MB · 10장(`backend/inline_images.py`). 넘으면 라우트가 거절한다.
2. 두 어댑터가 벤더의 그림 칸을 짓는다 — OpenAI 꼴(`image_url` 의 data URL, 글 다음)과 Anthropic(`image` 블록, 글 앞). 그림이 없으면 본문은 지금과 같다.
3. 세션 층은 그림 칸을 짓는 어댑터에만 `images=` 를 넘긴다.
4. 러너는 그 호출의 모델이 그림을 읽을 때만 싣고, 첨부 안내를 실린 판으로 바꿔 기록에도 남긴다. 못 읽는 모델이면 옛 안내(작업 폴더) 그대로다.
"""
from __future__ import annotations

import asyncio
import base64
import copy
import json
from pathlib import Path

import httpx
import pytest

from backend import chat_permissions, inline_images
from backend.executor.adapters.anthropic_api import AnthropicAdapter
from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.openai_compat import OpenAICompatAdapter
from backend.executor.sessions import HeadlessSession
from backend.executor.team_runner import TeamRunner

from _models import load_models
from _paths import REPO_ROOT
from _teams import solo

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x01" * 24
JPEG = b"\xff\xd8\xff\xe0" + b"\x02" * 28
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x03" * 20
MODELS = load_models(REPO_ROOT / "registry")
KEY = "TEST_INLINE_IMAGES_KEY"


def _row(rid: str) -> dict:
    """출하 행의 투영본(카탈로그 칸 포함)을 시험 끝점 · 시험 열쇠 이름으로 돌린 사본 — 실 벤더 · 실 열쇠를 건드리지 않는다."""
    row = copy.deepcopy(next(m for m in MODELS if m["id"] == rid))
    row["api"] = {**row["api"], "base_url": "https://api.inline.test/v1", "api_key_env": KEY}
    return row


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setenv(KEY, "sk-test-not-a-real-key")


def _files(tmp_path: Path, **named: bytes) -> list[Path]:
    out = []
    for name, data in named.items():
        p = tmp_path / name.replace("_", ".", 1)
        p.write_bytes(data)
        out.append(p)
    return out


def _chat_ok(text: str = "I see a square.") -> dict:
    return {"choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 9, "completion_tokens": 4}}


# ── 무엇을 싣는가 ───────────────────────────────────────────────────────────
def test_the_format_comes_from_the_file_head_not_the_name(tmp_path):
    png, jpg, webp, fake = _files(tmp_path, a_png=PNG, b_jpg=JPEG, c_webp=WEBP, d_png=b"just text")
    assert [inline_images.media_type(p) for p in (png, jpg, webp, fake)] == ["image/png", "image/jpeg", None, None]
    assert inline_images.media_type(tmp_path / "missing.png") is None


def test_a_refusal_names_the_file_and_the_limit_and_speaks_the_screens_words(tmp_path):
    ok = _files(tmp_path, a_png=PNG, b_jpg=JPEG)
    assert inline_images.refusal(ok, "Gemini") is None
    named = tmp_path / "ab12cd34_photo.webp"                     # 업로드가 붙인 앞머리(`<8자 hex>_`)는 문장에서 뗀다
    named.write_bytes(WEBP)
    assert inline_images.refusal([named], "Gemini") == "Gemini can only read PNG or JPEG images. Remove photo.webp to send."
    big = tmp_path / "big.png"
    big.write_bytes(PNG + b"\x00" * inline_images.MAX_IMAGE_BYTES)
    assert inline_images.refusal([big]) == "big.png is larger than 5 MB. Send a smaller image."
    halves = []
    for i in range(3):
        p = tmp_path / f"half{i}.png"
        p.write_bytes(PNG + b"\x00" * (4 * 1024 * 1024))
        halves.append(p)
    assert inline_images.refusal(halves) == "These images add up to more than 10 MB. Send fewer or smaller images."
    many = []
    for i in range(inline_images.MAX_IMAGES + 1):
        p = tmp_path / f"m{i}.png"
        p.write_bytes(PNG)
        many.append(p)
    assert inline_images.refusal(many, "Grok") == "Grok takes at most 10 images in one message."


def test_load_keeps_only_png_and_jpeg_and_encodes_the_bytes(tmp_path):
    png, txt, jpg = _files(tmp_path, a_png=PNG, notes_txt=b"hello", b_jpg=JPEG)
    got = inline_images.load([png, txt, jpg])
    assert [(i.name, i.media_type) for i in got] == [("a.png", "image/png"), ("b.jpg", "image/jpeg")]
    assert base64.b64decode(got[0].data) == PNG


def test_the_cost_gate_reserves_what_the_endpoint_says_one_image_can_cost():
    """끝점이 밝힌 장당 최댓값(`catalog.image_tokens` — Claude API 4,784 · DeepSeek 1,024)이 있으면 그 값, 없으면 공용 상한이다."""
    assert inline_images.tokens_per_image(_row("claude-api")) == 4784
    assert inline_images.tokens_per_image(_row("deepseek-api")) == 1024
    assert inline_images.tokens_per_image(_row("openai-api")) == inline_images.TOKEN_CEILING      # OpenAI 는 모델 배수를 다 밝히지 않았다
    assert inline_images.tokens_per_image({"catalog": {"image_tokens": True}}) == inline_images.TOKEN_CEILING
    assert inline_images.tokens_per_image(None) == inline_images.TOKEN_CEILING


def test_which_rows_put_images_in_the_request():
    """어댑터가 그림 칸을 짓고(`catalog.inline_images`) 카탈로그가 그 모델이 그림을 읽는다고 적은 호출만 — 노드가 고른 모델이 기본 모델을 이긴다."""
    ds = _row("deepseek-api")
    assert ds["catalog"]["inline_images"] is True
    assert inline_images.takes_images(ds) is True                                         # 기본 모델 deepseek-flash 는 그림을 읽는다
    assert inline_images.takes_images(ds, {"submodel": "deepseek-v4-pro"}) is False         # V4 Pro 는 문서가 "Not supported"
    assert inline_images.takes_images(_row("qwen-local")) is False                          # 모르는 모델(null)은 받지 않는다
    cli = next(m for m in MODELS if m["id"] == "claude-code")
    assert cli["catalog"]["inline_images"] is False and inline_images.takes_images(cli) is False   # CLI 는 작업 폴더로 연다


# ── 두 어댑터가 짓는 칸 ─────────────────────────────────────────────────────
def _images(tmp_path):
    return inline_images.load(_files(tmp_path, shot_png=PNG, photo_jpg=JPEG))


def _call(adapter, images=None, *, on_progress=None, history=None):
    spec = {"id": "n", "model": {"id": adapter.model_entry["id"]}}
    kw = {"images": images} if images is not None else {}
    return asyncio.run(adapter.call("What is in these?", spec, Path("."), on_progress=on_progress, history=history, **kw))


@pytest.mark.parametrize("stream", [False, True])
def test_openai_compat_puts_the_images_after_the_text_as_data_urls(tmp_path, stream):
    seen = {}

    def handler(req: httpx.Request):
        seen["body"] = json.loads(req.content)
        if stream:
            body = ("data: " + json.dumps({"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}) + "\n\n"
                    + "data: [DONE]\n\n")
            return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json=_chat_ok())

    ad = OpenAICompatAdapter(_row("deepseek-api"), transport=httpx.MockTransport(handler))
    res = _call(ad, _images(tmp_path), on_progress=(lambda ev: None) if stream else None,
                history=[{"role": "user", "content": "earlier"}, {"role": "assistant", "content": "sure"}])
    assert res.ok
    msgs = seen["body"]["messages"]
    assert msgs[:2] == [{"role": "user", "content": "earlier"}, {"role": "assistant", "content": "sure"}]   # 기억의 쌍은 글 그대로다
    assert msgs[-1] == {"role": "user", "content": [
        {"type": "text", "text": "What is in these?"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(PNG).decode()}},
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(JPEG).decode()}},
    ]}


def test_anthropic_puts_the_image_blocks_before_the_text(tmp_path):
    seen = {}

    def handler(req: httpx.Request):
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"id": "m", "type": "message", "role": "assistant", "content": [{"type": "text", "text": "ok"}],
                                         "usage": {"input_tokens": 3, "output_tokens": 1}})

    ad = AnthropicAdapter(_row("claude-api"), transport=httpx.MockTransport(handler))
    assert _call(ad, _images(tmp_path)).ok
    assert seen["body"]["messages"][-1] == {"role": "user", "content": [
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": base64.b64encode(PNG).decode()}},
        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(JPEG).decode()}},
        {"type": "text", "text": "What is in these?"},
    ]}


@pytest.mark.parametrize("make", [lambda t: OpenAICompatAdapter(_row("deepseek-api"), transport=t),
                                  lambda t: AnthropicAdapter(_row("claude-api"), transport=t)])
def test_without_images_the_user_message_stays_plain_text(make):
    seen = {}

    def handler(req: httpx.Request):
        seen["body"] = json.loads(req.content)
        if "messages" in str(req.url):
            return httpx.Response(200, json={"id": "m", "type": "message", "role": "assistant", "content": [{"type": "text", "text": "ok"}],
                                             "usage": {"input_tokens": 3, "output_tokens": 1}})
        return httpx.Response(200, json=_chat_ok())

    for images in (None, []):
        assert _call(make(httpx.MockTransport(handler)), images).ok
        assert seen["body"]["messages"][-1] == {"role": "user", "content": "What is in these?"}


# ── 세션 층 ─────────────────────────────────────────────────────────────────
class _Recorder:
    """`call` 에 무엇이 넘어왔는지만 적는 어댑터 대역 — `inline_images` 선언만 갈아 끼운다."""

    def __init__(self, inline: bool):
        self.inline_images = inline
        self.supports_session = False
        self.kwargs: dict = {}

    async def call(self, prompt, node_spec, workspace_dir, **kw):
        self.kwargs = kw
        return AdapterResult(text="ok", duration=0.0)


@pytest.mark.parametrize("inline", [True, False])
def test_the_session_hands_images_only_to_an_adapter_that_builds_image_parts(tmp_path, inline):
    rec = _Recorder(inline)
    session = HeadlessSession(rec)
    images = _images(tmp_path)
    asyncio.run(session.send("q", {"id": "n"}, tmp_path, images=images))
    assert ("images" in rec.kwargs) is inline
    if inline:
        assert rec.kwargs["images"] == images


# ── 러너 ────────────────────────────────────────────────────────────────────
def _solo(model: dict) -> dict:
    struct = solo(sid="inline-solo")
    struct["graph"]["nodes"][0]["model"] = model
    return struct


def _run(tmp_path, row, model, attachments, *, fail_model=None):
    bodies: list[dict] = []

    def handler(req: httpx.Request):
        body = json.loads(req.content)
        bodies.append(body)
        if body.get("model") == fail_model:
            return httpx.Response(500, text="upstream is down")
        if body.get("stream"):
            chunk = {"choices": [{"delta": {"content": "I see a square."}, "finish_reason": "stop"}]}
            sse = "data: " + json.dumps(chunk) + "\n\n" + "data: [DONE]\n\n"
            return httpx.Response(200, content=sse.encode(), headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json=_chat_ok())

    runner = TeamRunner(_solo(model), "Describe the picture.", registry_dir=REPO_ROOT / "registry", runs_root=tmp_path / "runs",
                         adapter_factory=lambda e: OpenAICompatAdapter(e, transport=httpx.MockTransport(handler)),
                         models=[row], attachments=attachments, timeout_grace=0.0)
    result = asyncio.run(runner.run())
    return result, bodies, runner


def test_the_runner_sends_the_image_and_says_so_where_it_said_the_folder(tmp_path):
    shot, notes = _files(tmp_path, shot_png=PNG, notes_txt=b"plain notes")
    result, bodies, runner = _run(tmp_path, _row("deepseek-api"), {"id": "deepseek-api"}, [shot, notes])
    assert len(bodies) == 1
    content = bodies[0]["messages"][-1]["content"]
    assert content[1:] == [{"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(PNG).decode()}}]
    text = content[0]["text"]
    assert "[첨부 그림] shot.png — 이 메시지에 그림으로 함께 실었다." in text
    assert "[첨부 파일] notes.txt — 현재 작업 폴더에 복사되어 있음." in text                 # 그림이 아닌 첨부는 옛 안내 그대로
    assert "shot.png, notes.txt" not in text
    prompt_files = list((tmp_path / "runs").rglob("prompt.txt"))
    assert prompt_files and "[첨부 그림] shot.png" in prompt_files[0].read_text(encoding="utf-8")   # 기록은 보낸 판이다


def test_a_fallback_that_cannot_read_images_sends_the_folder_note_and_the_record_says_so(tmp_path):
    """그림을 읽는 모델의 호출이 실패해 그림을 못 읽는 모델로 폴백하면 그 호출은 그림 없이 옛 안내로 가고, 기록(prompt.txt)도 앞 호출의 그림 판이 아니라
    마지막으로 보낸 판이다(PR #404 Codex 1회차 P2)."""
    (shot,) = _files(tmp_path, shot_png=PNG)
    model = {"id": "deepseek-api", "submodel": "deepseek-flash", "fallback_models": [{"id": "deepseek-api", "submodel": "deepseek-v4-pro"}]}
    struct = _solo({"id": "deepseek-api", "submodel": "deepseek-flash"})
    struct["graph"]["nodes"][0]["fallback_models"] = model["fallback_models"]
    bodies: list[dict] = []

    def handler(req: httpx.Request):
        body = json.loads(req.content)
        bodies.append(body)
        if body["model"] == "deepseek-flash":
            return httpx.Response(500, text="upstream is down")
        chunk = {"choices": [{"delta": {"content": "No picture here."}, "finish_reason": "stop"}]}
        sse = "data: " + json.dumps(chunk) + "\n\n" + "data: [DONE]\n\n"
        return httpx.Response(200, content=sse.encode(), headers={"content-type": "text/event-stream"})

    runner = TeamRunner(struct, "Describe the picture.", registry_dir=REPO_ROOT / "registry", runs_root=tmp_path / "runs",
                         adapter_factory=lambda e: OpenAICompatAdapter(e, transport=httpx.MockTransport(handler)),
                         models=[_row("deepseek-api")], attachments=[shot], timeout_grace=0.0)
    asyncio.run(runner.run())
    sent = [(b["model"], isinstance(b["messages"][-1]["content"], list)) for b in bodies]
    assert sent[0] == ("deepseek-flash", True) and sent[-1] == ("deepseek-v4-pro", False)
    last = bodies[-1]["messages"][-1]["content"]
    assert "[첨부 파일] shot.png — 현재 작업 폴더에 복사되어 있음." in last and "[첨부 그림]" not in last
    (record,) = list((tmp_path / "runs").rglob("prompt.txt"))
    text = record.read_text(encoding="utf-8")
    assert "[첨부 파일] shot.png" in text and "[첨부 그림]" not in text


def test_after_an_image_call_every_later_call_records_its_own_prompt(tmp_path):
    """그림 판을 남긴 뒤의 호출이 여럿이어도(폴백이 잇달아 실패한다) 기록은 마지막으로 보낸 판이다(PR #404 Codex 2회차 P2). 호출마다 프롬프트를 갈던 전문 안내
    (D555 의 전송 직전 판 바꾸기)는 Nabla 의 채팅 턴과 함께 D651 3단계에 걷혔다 - 기록이 그림 판이 아니라 마지막 호출이 보낸 글과 같은지를 잰다."""
    (shot,) = _files(tmp_path, shot_png=PNG)
    struct = _solo({"id": "deepseek-api", "submodel": "deepseek-flash"})
    struct["graph"]["nodes"][0]["fallback_models"] = [{"id": "deepseek-api", "submodel": "deepseek-v4-pro"},
                                                     {"id": "deepseek-api", "submodel": "deepseek-v4-flash"}]
    bodies: list[dict] = []

    def handler(req: httpx.Request):
        body = json.loads(req.content)
        bodies.append(body)
        if body["model"] != "deepseek-v4-flash":
            return httpx.Response(500, text="upstream is down")
        chunk = {"choices": [{"delta": {"content": "No picture here."}, "finish_reason": "stop"}]}
        sse = "data: " + json.dumps(chunk) + "\n\n" + "data: [DONE]\n\n"
        return httpx.Response(200, content=sse.encode(), headers={"content-type": "text/event-stream"})

    runner = TeamRunner(struct, "Describe the picture.", registry_dir=REPO_ROOT / "registry", runs_root=tmp_path / "runs",
                         adapter_factory=lambda e: OpenAICompatAdapter(e, transport=httpx.MockTransport(handler)),
                         models=[_row("deepseek-api")], attachments=[shot], timeout_grace=0.0)
    asyncio.run(runner.run())
    order = [b["model"] for b in bodies]
    assert order[0] == "deepseek-flash" and "deepseek-v4-pro" in order and order[-1] == "deepseek-v4-flash"
    last = bodies[-1]["messages"][-1]["content"]
    assert isinstance(last, str) and "[첨부 그림]" not in last
    (record,) = list((tmp_path / "runs").rglob("prompt.txt"))
    text = record.read_text(encoding="utf-8")
    assert text.rstrip().endswith(last.rstrip()[-200:]) and "[첨부 그림]" not in text


def test_a_model_that_cannot_read_images_gets_the_old_folder_note_and_no_image(tmp_path):
    (shot,) = _files(tmp_path, shot_png=PNG)
    _result, bodies, _runner = _run(tmp_path, _row("deepseek-api"), {"id": "deepseek-api", "submodel": "deepseek-v4-pro"}, [shot])
    message = bodies[0]["messages"][-1]
    assert isinstance(message["content"], str)
    assert "[첨부 파일] shot.png — 현재 작업 폴더에 복사되어 있음." in message["content"] and "[첨부 그림]" not in message["content"]


# ── Chat 라우트의 판정 ───────────────────────────────────────────────────────
def test_the_attachment_rule_refuses_what_an_api_agent_cannot_read(tmp_path):
    """행동이 없는 상대(API, 노드 MCP 없음) — 그림을 읽는 모델이면 PNG · JPEG 만, 아니면 어떤 첨부도 못 받는다. 파일을 다루는 상대는 지금처럼 받는다."""
    png, txt = _files(tmp_path, shot_png=PNG, notes_txt=b"notes")
    ds = _row("deepseek-api")
    reads = _solo({"id": "deepseek-api", "submodel": "deepseek-flash"})
    blind = _solo({"id": "deepseek-api", "submodel": "deepseek-v4-pro"})
    assert chat_permissions.attachment_refusal(reads, [png], [ds], name="DeepSeek") is None
    assert chat_permissions.attachment_refusal(reads, [png, txt], [ds], name="DeepSeek") == \
        "DeepSeek can only read PNG or JPEG images. Remove notes.txt to send."
    assert chat_permissions.attachment_refusal(blind, [png], [ds], name="DeepSeek") == \
        "DeepSeek can't open attached files. Remove them to send."
    cli = next(m for m in MODELS if m["id"] == "claude-code")
    assert chat_permissions.attachment_refusal(_solo({"id": "claude-code"}), [png, txt], [cli], name="Claude Code") is None
