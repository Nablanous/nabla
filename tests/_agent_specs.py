"""Builder Studio 에이전트(명세 v2, D195 · AP1) 시험의 공용 세계.

임시 데이터 뿌리 하나에 모델 행 · 하네스 카탈로그 · 기반 등록(계정)을 깔고, 행렬은 추적 파일 `registry/harness_capabilities.json` 의
사본에 측정 칸을 채워 쓴다 — 시험이 실 CLI 를 띄우지 않도록 지금 판(`current_version`)과 덮개가 있는 하네스(`OVERLAY_HARNESSES`)는
갈아 끼운다. 실 `~/.claude` · `~/.codex` 를 읽지 않는다(AGENTS.md 「테스트」의 봉인).
"""
from __future__ import annotations

import functools
import json
from pathlib import Path
from typing import Any, Iterable, Optional

from backend import atomic_io, roster, storage
from backend import harness_capabilities as caps

from _paths import REPO_ROOT

VERSION = "2.1.300"
MODELS = [
    {"id": "claude-code", "interface": "cli", "adapter": "claude", "command": "claude", "agentic": True,
     "supports_session": True, "cli_model": "claude-sonnet-5-5", "submodels": ["claude-sonnet-5-5", "claude-opus-5-5"],
     "efforts": ["low", "medium", "high"]},
    {"id": "codex", "interface": "cli", "adapter": "codex", "command": "codex", "agentic": True, "cli_model": "gpt-test"},
    {"id": "antigravity", "interface": "cli", "adapter": "agy", "command": "agy", "agentic": True, "cli_model": "gemini-test"},
    {"id": "grok-cli", "interface": "cli", "adapter": "grok", "command": "grok", "agentic": True, "cli_model": "grok-test"},
]
CATALOG = [{"id": hid, "name": name, "detect": cmd, "launch": [cmd], "inject": "argv"}
           for hid, name, cmd in (("claude", "Claude", "claude"), ("codex", "Codex", "codex"),
                                  ("antigravity", "Antigravity", "agy"), ("grok", "Grok", "grok"))]


def base_doc(aid: str, model_id: str, **extra: Any) -> dict[str, Any]:
    """이 PC 의 등록 길이 들인 기반 편 — 카탈로그 스캔의 꼴."""
    doc = {"id": aid, "name": aid.title(), "runtime": "cli", "engine": {"model_id": model_id}, "harness": {},
           "capabilities": {"agentic": True, "permission": "enforced"},
           "provenance": {"source": "harness-catalog", "imported_at": None, "origin": model_id, "checksum": None},
           "source": "user"}
    doc.update(extra)
    return doc


@functools.lru_cache(maxsize=1)
def _real_matrix_text() -> str:
    return (REPO_ROOT / "registry" / caps.FILE).read_text(encoding="utf-8")


def real_matrix() -> dict[str, Any]:
    return json.loads(_real_matrix_text())


@functools.lru_cache(maxsize=1)
def _default_registry_bytes() -> tuple[tuple[str, bytes], ...]:
    """`make_world` 가 기본으로 까는 레지스트리 파일 바이트를 워커마다 한 번만 직렬화한다."""
    import tempfile

    with tempfile.TemporaryDirectory(prefix="nabla-world-tpl-") as td:
        root = Path(td) / "nabla"
        reg = root / "registry"
        orig_root, orig_reg = storage.root, storage.registry_dir
        try:
            storage.root = lambda: root
            storage.registry_dir = lambda: reg
            atomic_io.write_json(reg / "models.json", MODELS)
            atomic_io.write_json(reg / "harnesses.json", {"harnesses": CATALOG})
            atomic_io.write_json(reg / "mcp.json", [{"id": "calendar", "transport": "stdio", "command": "node", "args": ["calendar.js"]}])
            (reg / "souls").mkdir(parents=True, exist_ok=True)
            roster.save_agent(base_doc("claude", "claude-code"))
            # 이미 디스크에 있던 레거시 계정 등록을 재현한다. 이 시험 세계는 CLI 신원을
            # 확인하지 않으므로 새로운 계정 등록을 시도하지 않는다.
            atomic_io.write_json(reg / "roster" / "claude-work.json", base_doc(
                "claude-work",
                "claude-code",
                name="Claude Code · Work",
                engine={"model_id": "claude-code", "env": {"CLAUDE_CONFIG_DIR": str(root / "claude-work-profile")}},
            ))
            roster.save_agent(base_doc("codex", "codex"))
            roster.save_agent(base_doc("agy", "antigravity"))
            atomic_io.write_json(reg / caps.FILE, measured(real_matrix(), "claude"))
        finally:
            storage.root = orig_root
            storage.registry_dir = orig_reg
        return tuple(
            (p.relative_to(reg).as_posix(), p.read_bytes())
            for p in sorted(reg.rglob("*"))
            if p.is_file()
        )


def measured(matrix: dict[str, Any], harness: str, fields: Optional[Iterable[str]] = None, *,
             result: str = caps.APPLIED, version: str = VERSION) -> dict[str, Any]:
    """그 하네스의 칸(기본은 전부)에 측정을 채운 사본."""
    out = json.loads(json.dumps(matrix))
    wanted = set(fields) if fields is not None else None
    for cell in out["cells"]:
        if cell["harness"] == harness and (wanted is None or cell["field"] in wanted):
            cell["measured"] = {"on": "2026-10-16", "cli_version": version, "result": result, "observed": "fixture"}
    return out


def set_status(matrix: dict[str, Any], harness: str, field: str, status: str, *, limit: Optional[str] = None) -> dict[str, Any]:
    out = json.loads(json.dumps(matrix))
    for cell in out["cells"]:
        if cell["harness"] == harness and cell["field"] == field:
            cell["status"] = status
            if limit is not None:
                cell["limit_reason"] = limit
    return out


def write_matrix(matrix: dict[str, Any]) -> None:
    atomic_io.write_json(storage.registry_dir() / caps.FILE, matrix)


def make_world(tmp_path: Path, monkeypatch, *, overlay: Iterable[str] = ("claude",),
               matrix: Optional[dict[str, Any]] = None, version: Optional[str] = VERSION) -> Path:
    """데이터 뿌리 = 레지스트리의 부모. 기반 넷(`claude` · `claude-work` · `codex` · `agy`)과 MCP 서버 하나를 깐다."""
    root = tmp_path / "nabla"
    reg = root / "registry"
    monkeypatch.setenv("NABLA_ROOT", str(root))
    monkeypatch.setattr(storage, "root", lambda: root)
    monkeypatch.setattr(storage, "registry_dir", lambda: reg)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "home"))
    (reg / "souls").mkdir(parents=True, exist_ok=True)
    (reg / "roster").mkdir(parents=True, exist_ok=True)
    for rel, data in _default_registry_bytes():
        if matrix is not None and rel == caps.FILE:
            continue
        target = reg / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    if matrix is not None:
        write_matrix(matrix)
    monkeypatch.setattr(caps, "OVERLAY_HARNESSES", frozenset(overlay))
    monkeypatch.setattr(caps, "current_version", lambda command: version if command else None)
    return root


def body(name: str = "Personal assistant", **extra: Any) -> dict[str, Any]:
    """만들기 본문 — 터미널 Claude Code 의 기본 등록 위에 이름과 페르소나만."""
    out: dict[str, Any] = {"name": name, "engine": {"model_id": "claude-code"}, "harness": {},
                           "persona": "You are a careful assistant.", "base_agent": "claude"}
    out.update(extra)
    return out
