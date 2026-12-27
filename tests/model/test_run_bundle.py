"""이동 꾸러미의 JSON 왕복과 호스트 전용 입력의 경계를 잰다."""
from __future__ import annotations

import json
from dataclasses import fields

import pytest

from backend.exec_host import RunBundle
from backend.local_exec_host import LocalRunBindings
from _teams import pipeline


def test_bundle_roundtrip_preserves_flattened_snapshot_and_message():
    bundle = RunBundle(pipeline(), "검증할 메시지", "manual", "bundle-contract", permission="plan",
                       origin={"task_id": "task-example", "connection": "example"},
                       chat_session_id="chat-example")
    wire = json.loads(json.dumps(bundle.to_dict(), ensure_ascii=False))
    restored = RunBundle.from_dict(wire)
    assert restored == bundle
    assert restored.structure is not bundle.structure
    assert wire["scope"] is None and wire["skills"] == {} and wire["memory"] == []
    wire["structure"]["meta"]["name"] = "changed copy"
    assert bundle.structure["meta"]["name"] != "changed copy"


def test_host_bindings_and_resume_credentials_are_outside_wire_shape():
    bundle = RunBundle(pipeline(), "q", "manual", "bundle-contract")
    wire = bundle.to_dict()
    local_only = {f.name for f in fields(LocalRunBindings)}
    assert set(wire).isdisjoint(local_only)
    assert "resume_from" not in wire and "session_tokens" not in wire
    # 테스트 표지일 뿐이다. 실제 자격증명이나 환경 파일은 읽지 않는다.
    assert "api_key" not in json.dumps(wire) and "api_token" not in json.dumps(wire)


@pytest.mark.parametrize("field", ["api_key", "API_TOKEN", "env", "session_token", "cwd"])
def test_export_rejects_structural_host_fields_without_echoing_value(field):
    spec = pipeline()
    spec["meta"][field] = "host-only-test-marker"
    with pytest.raises(ValueError, match="host-only fields") as exc:
        RunBundle(spec, "q", "manual", "bundle-contract").to_dict()
    assert "host-only-test-marker" not in str(exc.value)


@pytest.mark.parametrize("path", ["C:/host/project", "C:\\host\\project", "/host/project", "\\\\host\\share\\project"])
def test_wire_rejects_absolute_host_paths_on_both_platforms(path):
    spec = pipeline()
    spec["meta"]["description"] = path
    bundle = RunBundle(spec, "q", "manual", "bundle-contract")
    with pytest.raises(ValueError, match="absolute host path"):
        bundle.to_dict()
    doc = {"structure": spec, "query": "q", "mode": "manual", "run_id": "bundle-contract"}
    with pytest.raises(ValueError, match="absolute host path"):
        RunBundle.from_dict(doc)
