"""Labs descriptor 의 경계와 판정(D720) - 순수 함수만 잰다. 네트워크 · 파일 · 앱은 없다.

판정의 사례는 엔진의 짝(`labsEndpointJudge.ts`)과 함께 쓰는 표 `labsEndpointCases.ndjson` 에 있다. 이 파일은 그 표를 Python 판정으로 돌리고, 표에 담을 수
없는 것(UTF-8 이 아닌 바이트)과 표 자신이 빠짐없는지를 잰다.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from backend import labs_descriptor as ld
from backend import local_models

CASES_PATH = Path(__file__).resolve().parents[2] / "runtime" / "apps" / "server" / "src" / "nabla" / "labsEndpointCases.ndjson"
# 줄은 "\n" 으로만 가른다 - `splitlines` 는 사례 글 안의 U+2028 에서도 가른다
_LINES = [json.loads(line) for line in CASES_PATH.read_text(encoding="utf-8").split("\n") if line]
META = next(line for line in _LINES if line["kind"] == "meta")
DESCRIPTORS = [line for line in _LINES if line["kind"] == "descriptor"]
BODIES = [line for line in _LINES if line["kind"] == "body"]
PORT = META["labs_port"]


def contract_digest(value) -> str:
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_the_reason_table_is_the_closed_set_in_its_order():
    assert list(ld.REASONS) == ["schema_invalid", "digest_mismatch", "not_ready", "metered", "locality_mismatch", "billing_mismatch",
                                "auth_not_none", "evidence_missing", "store_not_dedicated", "weights_unverified", "weights_mismatch",
                                "front_mismatch", "path_mismatch"]
    assert all(isinstance(text, str) and text and "–" not in text for text in ld.REASONS.values())


def test_the_shared_table_exercises_every_reason_alone_and_a_sound_descriptor():
    alone = {case["reasons"][0] for case in DESCRIPTORS if len(case["reasons"]) == 1}
    assert alone == set(ld.REASONS)
    assert any(case["reasons"] == [] for case in DESCRIPTORS)
    assert len({case["name"] for case in DESCRIPTORS + BODIES}) == len(DESCRIPTORS) + len(BODIES)


@pytest.mark.parametrize("case", DESCRIPTORS, ids=[case["name"] for case in DESCRIPTORS])
def test_each_shared_descriptor_case_gets_its_reasons_in_table_order(case):
    origin = case.get("labs_origin")
    kwargs = {"labs_origin": origin} if origin is not None else {"labs_port": PORT}
    verdict = ld.judge(ld.descriptor_or_none(case["doc"]), **kwargs)
    assert list(verdict.reasons) == case["reasons"]
    assert verdict.acceptable is (case["reasons"] == [])


@pytest.mark.parametrize("case", BODIES, ids=[case["name"] for case in BODIES])
def test_each_shared_body_case_is_readable_or_not(case):
    rows = local_models.parse_labs_endpoints_payload(case["text"].encode("utf-8"), origin=f"http://127.0.0.1:{PORT}")
    assert (rows is not None) is case["readable"]


def test_core_recomputes_the_contract_digest_of_a_sound_descriptor():
    doc = next(case["doc"] for case in DESCRIPTORS if case["name"] == "sound")
    parsed = ld.parse_descriptor(doc)
    assert parsed.content_digest == doc["descriptor_digest"] == contract_digest({k: v for k, v in doc.items() if k not in ("status", "descriptor_digest")})
    assert ld.judge(parsed, labs_port=PORT).to_json() == {"acceptable": True, "reasons": []}


def test_a_verdict_names_each_reason_with_its_sentence():
    assert ld.judge(None, labs_port=PORT).to_json() == {"acceptable": False, "reasons": [{"code": "schema_invalid", "detail": ld.REASONS["schema_invalid"]}]}


def test_the_port_core_reached_is_the_one_the_address_must_name():
    doc = next(case["doc"] for case in DESCRIPTORS if case["name"] == "sound")
    assert ld.judge(ld.parse_descriptor(doc), labs_port=PORT + 1).reasons == ("front_mismatch", "path_mismatch")
    assert ld.judge(ld.parse_descriptor(doc), labs_origin=f"http://127.0.0.2:{PORT}").reasons == ("front_mismatch", "path_mismatch")
    assert ld.judge(ld.parse_descriptor(doc), labs_origin=f"http://[::1]:{PORT}").reasons == ("front_mismatch", "path_mismatch")
    assert ld.judge(ld.parse_descriptor(doc), labs_origin=f"http://localhost:{PORT}").reasons == ("front_mismatch", "path_mismatch")


@pytest.mark.parametrize("raw", [b"\xff\xfe[]", b"[\"\xed\xa0\x80\"]", "\ufeff[]".encode("utf-8")], ids=["not-utf8", "encoded-surrogate", "bom"])
def test_bytes_that_are_not_utf8_json_are_refused_at_the_boundary(raw):
    with pytest.raises(ld.SchemaInvalid):
        ld.loads(raw)
    assert local_models.parse_labs_endpoints_payload(raw) is None
