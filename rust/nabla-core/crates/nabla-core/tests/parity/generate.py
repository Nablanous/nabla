"""Rust 비용 엔진(`nabla_core::usage_ledger`)의 동등 골든을 파이썬 정본으로 다시 짓는다.

레포 뿌리에서 레포의 가상 환경으로 돌린다(백엔드를 이 레포에서 읽는다):

    .venv/Scripts/python.exe rust/nabla-core/crates/nabla-core/tests/parity/generate.py

`usage/` 는 데이터 뿌리 하나다. 레지스트리(`models.json` · `model-catalog.json` · `harnesses.json`)는 이 스크립트를 돌린 때의 레포 사본을
얼려 둔 것이라 레포의 카탈로그가 바뀌어도 골든이 흔들리지 않는다 — 카탈로그를 새로 고친 뒤 동등을 다시 재려면 이 스크립트를 다시 돌린다.
run 기록은 이 스크립트가 카탈로그에서 고른 모델로 짓는다(모델 이름을 코드에 박지 않는다, D487). 기대값은 `usage_api_cost.snapshot`
(파일 모드, 시간대 UTC, 오늘 2026-11-27)과 `storage.read_model_rows` 의 투영이다. 실제 데이터 뿌리 · 키 · 비밀은 읽지 않는다.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from datetime import date, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[5]
ROOT = HERE / "usage"
TODAY = date(2026, 11, 27)
PERIODS = {"all": ("all", None, None), "7d": ("7d", None, None), "custom": ("7d", "2026-11-01", "2026-11-22")}


def write(path: Path, doc) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


def freeze_registry() -> None:
    assert ROOT.parent == HERE and ROOT.name == "usage"     # 지우는 것은 이 스크립트가 짓는 픽스처 폴더 하나다
    if ROOT.exists():
        shutil.rmtree(ROOT)
    (ROOT / "registry").mkdir(parents=True)
    for name in ("model-catalog.json", "harnesses.json"):
        shutil.copyfile(REPO / "registry" / name, ROOT / "registry" / name)
    rows = json.loads((REPO / "registry" / "models.json").read_text(encoding="utf-8"))
    rows.append({"id": "parity-api", "provider": "parity", "name": "Parity API", "interface": "api",
                 "api": {"model": "parity-base"}, "submodels": ["parity-base", "parity-pro"],
                 "pricing": {"currency": "USD", "input_per_mtok": 1.25, "cached_input_per_mtok": 0.125, "output_per_mtok": 10.0,
                             "tiers": [{"prompt_tokens_over": 200000, "input_per_mtok": 2.5, "output_per_mtok": 15.0}],
                             "steps": [{"from": "2026-11-25", "input_per_mtok": 2.0, "output_per_mtok": 12.0,
                                        "tiers": [{"prompt_tokens_at_least": 100000, "input_per_mtok": 4.0, "output_per_mtok": 20.0}]}],
                             "peak": {"multiplier": 1.5, "utc_windows": [["01:00", "04:00"]], "weekdays": [0, 1, 2, 3, 4]},
                             "submodels": {"parity-pro": {"input_per_mtok": 3.0, "output_per_mtok": 30.0}}}})
    rows.append({"id": "parity-free", "provider": "parity", "name": "Parity Free", "interface": "api", "api": {"model": "free-1"},
                 "pricing": {"input_per_mtok": 0, "output_per_mtok": 0.0}})
    write(ROOT / "registry" / "models.json", rows)


def pick_models(storage, model_catalog):
    rows = storage.read_model_rows()
    def first(pred):
        return next((r for r in rows if pred(r)), None)
    metered = first(lambda r: model_catalog.billing_class(r) == "metered" and isinstance(r.get("pricing"), dict)
                    and r["pricing"].get("catalog") and r["pricing"].get("input_per_mtok") is not None)
    peak = first(lambda r: model_catalog.billing_class(r) == "metered" and isinstance(r.get("pricing"), dict) and r["pricing"].get("peak"))
    sub = first(lambda r: isinstance(r.get("pricing"), dict) and r["pricing"].get("catalog") and r["pricing"].get("submodels"))
    subscription = first(lambda r: model_catalog.billing_class(r) == "subscription")
    local = first(lambda r: model_catalog.billing_class(r) == "local")
    found = {"metered": metered, "peak": peak, "sub": sub, "subscription": subscription, "local": local}
    missing = [k for k, v in found.items() if v is None]
    if missing:
        raise SystemExit(f"the frozen catalog has no row for: {', '.join(missing)}")
    return found


def run(day: str, rid: str, doc: dict) -> None:
    write(ROOT / "runs" / day / f"run_{rid}" / "run.json", doc)


def build_runs(m: dict) -> None:
    metered, peak, sub = m["metered"]["id"], m["peak"]["id"], m["sub"]["id"]
    sub_name = next(iter(m["sub"]["pricing"]["submodels"]))
    subscription, local = m["subscription"]["id"], m["local"]["id"]
    tok = lambda i, o, **extra: {"input": i, "output": o, **extra}  # noqa: E731
    run("2026-11-26", "metered", {"timestamp": "2026-11-26T09:15:00", "call_executions": [
        {"agent_id": "alpha", "model": metered, "tokens": tok(120000, 3400, cached=20000)},
        {"agent_id": "alpha", "model": metered, "tokens": tok(5, 0)},
        {"model": metered, "tokens": tok(1000, 1000)},
        {"agent_id": "alpha", "model": metered, "tokens": tok(None, 10, total=50)},
        {"agent_id": "alpha", "model": metered, "tokens": {"total": 77}},
        {"agent_id": "alpha", "model": metered, "prompt_composed": "가" * 41, "output_raw": "answer text"},
        {"agent_id": "alpha", "model": metered, "visible_text_tokens": {"input": 8, "output": 2, "total": 10}},
        {"model": "human", "tokens": tok(999, 999)}]})
    run("2026-11-25", "peak", {"timestamp": "2026-11-25T02:30:00+00:00", "platform_agent": "nabla", "call_executions": [
        {"agent_id": "beta", "model": peak, "tokens": tok(40000, 2000)},
        {"model": peak, "submodel": "not-a-listed-model", "tokens": tok(10, 10)}]})
    run("2026-11-24", "peak_night", {"timestamp": "2026-11-24T23:30:00", "platform_agent": "del", "call_executions": [
        {"model": peak, "tokens": tok(40000, 2000)}]})
    run("2026-11-20", "dateonly", {"timestamp": "2026-11-20", "call_executions": [
        {"agent_id": "beta", "model": peak, "tokens": tok(100, 100)}]})
    run("2026-11-21", "submodel", {"timestamp": "2026-11-21T12:00:00", "call_executions": [
        {"agent_id": "gamma", "model": sub, "submodel": sub_name, "tokens": tok(300000, 1000)},
        {"agent_id": "gamma", "model": sub, "tokens": tok(1000, 1000)}]})
    run("2026-11-27", "parity", {"timestamp": "2026-11-27T02:00:00", "call_executions": [
        {"agent_id": "alpha", "model": "parity-api", "tokens": tok(250000, 1000, cached=50000)},
        {"agent_id": "alpha", "model": "parity-api", "submodel": "parity-pro", "tokens": tok(1000, 1000)},
        {"agent_id": "alpha", "model": "parity-api", "tokens": tok(150000, 10, cached=0, requests=2)},
        {"agent_id": "alpha", "model": "parity-api", "tokens": tok(150000, 10, cached=0, requests=2,
                                                                     per_request=[tok(100000, 5), tok(50000, 5)])},
        {"agent_id": "alpha", "model": "parity-api", "tokens": tok(150000, 10, cached=0, requests=3,
                                                                     per_request=[tok(100000, 5), tok(50000, 5)])},
        {"agent_id": "alpha", "model": "parity-free", "tokens": tok(10, 10)}]})
    run("2026-11-23", "parity_before_step", {"timestamp": "2026-11-23T10:00:00+09:00", "call_executions": [
        {"agent_id": "gamma", "model": "parity-api", "tokens": tok(210000, 500)}]})
    run("2026-11-22", "free", {"timestamp": "2026-11-22T08:00:00", "node_executions": [
        {"agent_id": "beta", "model": subscription, "tokens": tok(5000, 300)},
        {"model": subscription, "tokens": {"total": 12}},
        {"model": local, "tokens": tok(64, 32)},
        {"model": "cli-bot", "tokens": tok(1, 1)},
        {"model": "unknown-model-xyz", "tokens": tok(9, 9)}]})
    run("2026-11-19", "mock", {"timestamp": "2026-11-19T08:00:00", "mock_run": True, "call_executions": [
        {"agent_id": "alpha", "model": metered, "tokens": tok(1, 1)}]})
    run("2026-11-18", "old", {"timestamp": "2026-11-18T08:00:00", "node_executions": [
        {"model": local, "tokens": tok(7, 7)}]})
    (ROOT / "runs" / "2026-11-18" / "run_broken").mkdir(parents=True, exist_ok=True)
    (ROOT / "runs" / "2026-11-18" / "run_broken" / "run.json").write_text('{"timestamp": "2026-11-18T08:00:00", "call_executions": [',
                                                                         encoding="utf-8", newline="\n")
    (ROOT / "runs" / "2026-11-18" / "run_nan").mkdir(parents=True, exist_ok=True)
    (ROOT / "runs" / "2026-11-18" / "run_nan" / "run.json").write_text(
        '{"timestamp": "2026-11-18T09:00:00", "call_executions": [{"agent_id": "alpha", "model": "parity-api", '
        '"tokens": {"input": NaN, "output": 5, "total": Infinity}}]}\n', encoding="utf-8", newline="\n")


def build_agents(m: dict) -> None:
    roster = ROOT / "registry" / "roster"
    write(roster / "alpha.json", {"id": "alpha", "name": "Alpha", "runtime": "cli", "engine": {"model_id": m["metered"]["id"]}})
    write(roster / "beta.json", {"id": "beta", "name": "Beta", "engine": {"model_id": m["subscription"]["id"]}})
    write(roster / "gamma.json", {"id": "gamma", "name": "", "engine": {"model_id": m["metered"]["id"]}})
    write(roster / "solo.json", {"id": "solo", "name": "Solo", "engine": {"model_id": m["peak"]["id"]}})
    write(roster / "cli-bot.json", {"id": "cli-bot", "name": "CLI Bot", "runtime": "cli",
                                    "engine": {"command": "botcli", "args": ["--ask", "{prompt}"]}})
    write(ROOT / "config" / "agent-accounts" / "delta.json", {"id": "delta", "name": "Delta", "account": {"kind": "test"},
                                                               "engine": {"model_id": m["local"]["id"]}})


def main() -> None:
    sys.path.insert(0, str(REPO))
    freeze_registry()
    os.environ["NABLA_ROOT"] = str(ROOT)
    os.environ.pop("NABLA_USAGE_HISTORY_ROOT", None)
    from backend import db, model_catalog, storage, usage_api_cost

    model_catalog.BUILTIN_PATH = ROOT / "registry" / "model-catalog.json"
    model_catalog.clear_cache()
    db.available = lambda: False
    chosen = pick_models(storage, model_catalog)
    build_agents(chosen)
    build_runs(chosen)

    projected = []
    for row in storage.read_model_rows():
        cat = row.get("catalog") if isinstance(row.get("catalog"), dict) else None
        projected.append({"id": row.get("id"), "submodels": row.get("submodels"), "pricing": row.get("pricing"),
                          "billing_class": model_catalog.billing_class(row), "pays_per_token": model_catalog.pays_per_token(row),
                          "catalog": None if cat is None else {k: cat.get(k) for k in ("metered", "auth_type", "endpoint_unverified")}})
    write(HERE / "expected_models.json", projected)

    expected = {}
    for name, (period, start, end) in PERIODS.items():
        snap = usage_api_cost.snapshot(period, start, end, today=TODAY, local_tz=timezone.utc)
        snap.pop("as_of")
        expected[name] = {"query": {"period": period, "start": start, "end": end}, "snapshot": snap}
    write(HERE / "expected_usage.json", expected)
    print(f"wrote {len(projected)} projected rows and {len(expected)} snapshots from {model_catalog.BUILTIN_PATH}")


if __name__ == "__main__":
    main()
