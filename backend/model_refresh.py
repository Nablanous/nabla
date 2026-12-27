"""모델 목록 새로 고침 — 벤더 CLI 의 **목록 명령**(모델 호출이 아니다)으로 `registry/models.json` 의 `submodels` 를 다시 쓴다 (S10).

## 원천은 셋이다

- `command` — 엔트리의 `models_command: {"command": [...], "format": "lines" | "tsv:<n>", "id_column": <n>}` 선언(`auth_probe` 와 같은
  꼴, 측정된 벤더만 싣는다 — D106). 서브프로세스 한 번. 이 기계에서 잰 것: `agy models` 는 머리줄 없이 `<ID>\\t<지금 이름>` 이다.
  이름은 Google 이 바꾸고 ID 는 그대로라 줄을 ID 로 알아본다(D814): 아는 ID 는 저장된 이름 그대로이고 이름이 바뀌었으면 화면의 이름만
  따라간다. 모르는 ID 는 새 모델이라 CLI 의 이름으로 들이고 그 ID 를 같이 적는다.
- `cache` — `model_discovery` 가 읽기 시점에 병합하는 벤더(codex·grok 의 캐시 파일, claude 의 `/v1/models`, D31). 캐시를 비우고
  다시 읽을 뿐 파일에는 안 쓴다.
- 없음 — hermes(`model` 은 대화형 픽커)·kimi(목록 명령 없음)·dsh 제작 에이전트. 버튼이 비활성이고 이유를 말한다.

## 기본 모델이 목록에 없으면 쓰지 않는다

`test_registry_invariants` 의 "기본은 `submodels` 안" 을 지킨다 — `storage.set_submodels` 가 불변식 셋을 재검사해 어긋나면
파일에 손대지 않고 `ValueError` 를 내고, 여기서는 그것을 `written: false` + 사유로 돌려준다. `listed` 는 언제나 돌려준다 —
사용자는 CLI 가 무엇을 말했는지 본다.
"""
from __future__ import annotations

import subprocess
import time
from typing import Any, Callable, Optional

from backend import local_models, model_discovery, roster, storage

SOURCE_COMMAND = "command"
SOURCE_CACHE = "cache"
SOURCE_LOCAL_API = "local_api"
#: `model_discovery.apply_discovery` 가 명령 이름으로 병합하는 벤더 — 그 엔트리는 캐시 원천이다.
CACHE_BACKED_COMMANDS = ("codex", "claude", "grok")
LIST_TIMEOUT = 15.0


def _run_list_command(cmd: list[str], *, timeout: float = LIST_TIMEOUT) -> subprocess.CompletedProcess:
    """이음매 — 실 서브프로세스. `tests/conftest.py` 가 autouse 로 봉인한다(S7 의 `_run_auth_probe` 와 같은 꼴).

    환경은 인증 프로브와 같다 — Nabla 의 `.env` 키·DB URL 을 벤더 CLI 에 넘기지 않는다(D117). agy 면 자기 업데이트도 끈다(S19).
    실행은 `cli_common.run_sync` 한 벌(UTF-8·shim 펴기·타임아웃이면 트리째 종료).
    """
    from backend import command_admission, opencode_cli
    from backend.availability import _probe_env
    from backend.executor.adapters.cli_common import run_sync

    command_admission.admit(cmd, "models_command")    # 서버를 띄우는 쪽이 거는 문 - 없으면(공개 앱 기본) 아무 일도 안 한다
    argv, env = opencode_cli.launch(cmd, _probe_env(cmd))
    return run_sync(argv, timeout=timeout, env=env)


def list_decl(entry: dict[str, Any]) -> Optional[tuple[list[str], str]]:
    """온전한 `models_command` 선언만 (command, format) 으로. 없거나 망가졌으면 None — 카탈로그 오타가 멀쩡한 모델을 죽이면 안 된다."""
    decl = entry.get("models_command")
    if not isinstance(decl, dict):
        return None
    cmd = decl.get("command")
    fmt = str(decl.get("format") or "lines")
    if not (isinstance(cmd, list) and cmd and all(isinstance(c, str) and c for c in cmd)):
        return None
    if fmt != "lines" and not (fmt.startswith("tsv:") and fmt[4:].isdigit() and int(fmt[4:]) >= 1):
        return None
    # 첫 토큰은 그 엔트리의 `command`(같은 바이너리)여야 한다 — `POST /registry/models` 폼이 미지 키를 그대로 통과시키므로
    # (`storage._model_defaults` 는 `dict(entry)`) 사용자 등록 엔트리가 임의 argv 를 싣고 `Refresh models` 한 번에 실행시키는
    # 길을 막는다(code-analyzer S10). API 엔트리(`command` 없음)는 목록 명령이 없다.
    if cmd[0] != entry.get("command"):
        return None
    return list(cmd), fmt


def source_for(entry: dict[str, Any]) -> Optional[str]:
    """이 엔트리의 목록 원천 — `command` > `cache` > `local_api` > None."""
    if list_decl(entry) is not None:
        return SOURCE_COMMAND
    from backend import model_catalog

    if model_catalog.endpoint_of(entry) is not None:
        return None                                       # 다른 벤더의 끝점으로 향한 행 - 구독 CLI 의 발견 캐시가 이 행의 목록이 아니다
    if entry.get("interface") == "cli" and entry.get("command") in CACHE_BACKED_COMMANDS:
        return SOURCE_CACHE
    if entry.get("interface") == "api":
        api = entry.get("api") or {}
        # 가중치까지 적힌 Labs 모델은 부를 때마다 지금의 판을 찾는다(`local_models.find_model`) - 다시 읽을 목록이 없다
        if not api.get("api_key_env") and not api.get("weights_digest") and local_models.is_loopback_url(str(api.get("base_url") or "")):
            return SOURCE_LOCAL_API
    return None


def parse_lines(text: str, fmt: str = "lines") -> list[str]:
    """stdout → 모델 이름 목록. 빈 줄 제거 · strip · 중복 제거(순서 유지). `tsv:<n>` 은 탭으로 나눈 n 번째 열."""
    col = int(fmt[4:]) - 1 if fmt.startswith("tsv:") else None
    out: list[str] = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if col is not None:
            cells = [c.strip() for c in raw.split("\t")]
            if len(cells) <= col or not cells[col]:
                continue
            line = cells[col]
        if line not in out:
            out.append(line)
    return out


def parse_rows(text: str, fmt: str, id_column: Any = None) -> list[tuple[str, str]]:
    """stdout → `(이름, ID)` 줄들. ID 열(`models_command.id_column`, 1부터 센다)을 적지 않은 선언이나 그 칸이 빈 줄의 ID 는 `""` 다."""
    at = id_column - 1 if fmt.startswith("tsv:") and isinstance(id_column, int) and id_column >= 1 else None
    rows: list[tuple[str, str]] = []
    for raw in (text or "").splitlines():
        cells = raw.split("\t")
        rows += [(name, cells[at].strip() if at is not None and at < len(cells) else "") for name in parse_lines(raw, fmt)]
    return rows


def stored_names(entry: dict[str, Any], rows: list[tuple[str, str]]) -> dict[str, tuple[str, str]]:
    """CLI 의 줄들 → `{Nabla 가 쥔 이름: (CLI 의 지금 이름, ID)}`, CLI 의 차례대로. 아는 ID 는 저장된 이름이고 모르는 ID 는 CLI 의 이름으로 들인다. 그 이름이 이미
    다른 모델의 것이면 제 ID 로 들인다 - 그 이름을 적어 둔 팀이 말없이 다른 모델로 돌면 안 된다."""
    taken = entry.get("submodel_ids") or {}
    known = {ident: name for name, ident in taken.items()}
    out: dict[str, tuple[str, str]] = {}
    for shown, ident in rows:
        out.setdefault(known.get(ident) or (ident if ident and (shown in taken or shown in out) else shown), (shown, ident))
    return out


def refresh_entry(entry: dict[str, Any], *, run: Optional[Callable[..., subprocess.CompletedProcess]] = None) -> dict[str, Any]:
    """엔트리 하나를 새로 고친다 — 예외 0, 실패는 `reason`. `{ok, source, listed, submodels, written, reason, seconds}`.

    `run` 을 안 주면 **호출 시점의** 모듈 속성 `_run_list_command` 를 쓴다 — 기본 인자로 묶으면 conftest 의 봉인(monkeypatch)이
    안 닿아 테스트가 실 `agy models` 를 띄운다(2026-09-08 실측으로 잡은 구멍).
    """
    run = run or _run_list_command
    started = time.time()
    out: dict[str, Any] = {"ok": False, "model_id": entry.get("id"), "source": source_for(entry), "listed": [],
                           "submodels": list(entry.get("submodels") or []), "written": False, "reason": None, "seconds": 0.0}
    try:
        if out["source"] == SOURCE_COMMAND:
            cmd, fmt = list_decl(entry)                       # type: ignore[misc]
            try:
                res = run(cmd)
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as e:
                out["reason"] = f"list command failed: {e.__class__.__name__}: {e}"
                return out
            if res.returncode != 0:
                out["reason"] = f"list command exited {res.returncode}: {(res.stderr or res.stdout or '').strip()[:200]}"
                return out
            names = stored_names(entry, parse_rows(res.stdout or "", fmt, entry["models_command"].get("id_column")))
            listed = out["listed"] = list(names)
            if not listed:
                out["reason"] = "list command printed nothing"
                return out
            try:
                saved = storage.set_submodels(str(entry["id"]), listed, cli_names={n: row for n, row in names.items() if row[1]})
            except ValueError as e:
                # 기본이 목록에 없다(이 플랜에 없는 모델) — 파일은 그대로, 사용자는 목록을 본다
                out["ok"] = True
                out["reason"] = f"the CLI lists these, but the file was left alone: {e}"
                return out
            out.update(ok=True, submodels=list(saved.get("submodels") or []), written=True)
            return out
        if out["source"] == SOURCE_CACHE:
            if entry.get("command") == "grok":
                # Grok Build 2.x 는 캐시 파일이 없고 `grok models` 의 글이 목록이다(D862) - 로그인 프로브가 그 명령이라 여기서 다시 재면 목록도 새것이 된다
                from backend import availability

                availability.auth_probe_state(entry, fresh=True)
            model_discovery.clear_cache()
            merged = model_discovery.apply_discovery([entry])[0]
            listed = list(merged.get("submodels") or [])
            if not listed:                                    # 명령 원천의 "printed nothing" 과 같은 결말 — 빈 결과는 성공이 아니다
                out["reason"] = "the discovery cache lists nothing"
                return out
            out.update(ok=True, listed=listed, submodels=listed,
                       reason=None if listed != list(entry.get("submodels") or []) else "cache re-read — no change")
            return out
        if out["source"] == SOURCE_LOCAL_API:
            api = entry.get("api") or {}
            base_url = str(api.get("base_url") or "")
            ok, details, err = local_models.list_models_for_endpoint(base_url, timeout=min(LIST_TIMEOUT, 5.0))
            if not ok:
                out["reason"] = err or "local model server unreachable"
                return out
            usable = [d for d in details if local_models.labs_row_connectable(d)]
            if details and not usable:
                verdict = details[0].get("labs_verdict") if isinstance(details[0].get("labs_verdict"), dict) else {}
                reasons = verdict.get("reasons") or [{}]
                out["reason"] = str(reasons[0].get("detail") or "Labs refused this model")
                return out
            agent_details = [d for d in usable if d.get("agent_capable")]
            excluded = [str(d["id"]) for d in usable if not d.get("agent_capable")]
            listed = [str(d["id"]) for d in agent_details]
            out["listed"] = listed
            if excluded:
                out["excluded_non_agent"] = excluded
            if not listed:
                out["reason"] = "no agent-capable models found on the local server"
                return out
            efforts_map = {
                str(d["id"]): list(d["efforts"])
                for d in agent_details
                if isinstance(d.get("efforts"), list) and d["efforts"]
            }
            try:
                saved = storage.set_submodels(
                    str(entry["id"]),
                    listed,
                    submodel_efforts=efforts_map if entry.get("source") == "user" else None,
                )
            except ValueError as e:
                out["ok"] = True
                out["reason"] = f"the local server lists these, but the file was left alone: {e}"
                return out
            from backend.availability import clear_cache

            clear_cache()
            out.update(ok=True, submodels=list(saved.get("submodels") or []), written=True)
            return out
        out["reason"] = "no list command measured for this agent"
        return out
    except Exception as e:  # noqa: BLE001 — 새로 고침이 카탈로그·서버를 죽이면 안 된다
        out["reason"] = f"{e.__class__.__name__}: {e}"
        return out
    finally:
        out["seconds"] = round(time.time() - started, 2)


def refresh_agent(agent_id: str, *, run: Optional[Callable[..., subprocess.CompletedProcess]] = None) -> dict[str, Any]:
    """로스터 에이전트 → `engine.model_id` 의 엔트리 → `refresh_entry`. 에이전트가 없으면 KeyError(라우트가 404)."""
    doc = roster.get_agent(agent_id)
    if doc is None:
        raise KeyError(agent_id)
    # 조인은 `roster.model_entry` 한 곳(`engine.model_id` 만) — 버튼의 활성 조건(`models_source`)과 실제 새로 고침이
    # 다른 엔트리를 잡지 않게 한다.
    mid = (doc.get("engine") or {}).get("model_id")
    entry = roster.model_entry(doc)
    if entry is None:
        return {"ok": False, "agent_id": agent_id, "model_id": mid, "source": None, "listed": [], "submodels": [],
                "written": False, "reason": "no model entry", "seconds": 0.0}
    return {"agent_id": agent_id, **refresh_entry(entry, run=run)}


def prompts_listing() -> list[dict[str, str]]:
    """`registry/prompts/` 의 역할 md 목록 — `README.md` 는 뺀다(그 파일은 역할이 아니다). `{name, title}`, title 은 첫 비어 있지 않은 줄."""
    out = []
    for item in storage.list_registry("prompts"):
        name = str(item.get("name") or "")
        if not name or name.lower() == "readme.md":
            continue
        title = next((ln.strip().lstrip("#").strip() for ln in str(item.get("content") or "").splitlines() if ln.strip()), "")
        out.append({"name": name, "title": title[:80]})
    return out
