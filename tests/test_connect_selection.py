"""중계가 모델 표를 내주는 자리(D774) - 계산하는 쪽은 가짜 프로세스다. 네트워크를 쓰지 않는다."""
from __future__ import annotations

import asyncio
import gzip
import json
import sys
import time

import pytest
from fastapi.testclient import TestClient

from backend.connect_relay import selection
from backend.connect_relay.app import create_relay_app
from backend.connect_relay.config import RelayConfig

pytestmark = pytest.mark.no_api_auth
URL = "/v1/selection/1"


def _relay(folder, on: bool = True) -> TestClient:
    return TestClient(create_relay_app(RelayConfig(data_dir=folder, selection=on)))


def _write(folder, rev: str) -> bytes:
    plain = json.dumps({"schema": 1, "rev": rev, "names": {"m": "모델"}}).encode()
    (folder / "selection").mkdir(exist_ok=True)
    (folder / "selection" / "table.json").write_bytes(plain)
    return plain


def _runs(monkeypatch, code: str) -> None:
    monkeypatch.setattr(selection, "_command", lambda folder: [sys.executable, "-c", code, str(folder)])


def test_only_a_server_that_was_told_to_answers(tmp_path):
    _write(tmp_path, "r1")
    with _relay(tmp_path, on=False) as client:
        assert client.get(URL).status_code == 404
    assert RelayConfig.from_env({}).selection is False and RelayConfig.from_env({"NABLA_CONNECT_SELECTION": "1"}).selection is True


def test_the_table_is_served_as_it_was_written(tmp_path):
    with _relay(tmp_path) as client:
        early = client.get(URL)
        assert (early.status_code, early.json(), early.headers["retry-after"]) == (503, {"detail": "not_ready"}, "300")
        first = _write(tmp_path, "r1")
        plain, packed = client.get(URL, headers={"Accept-Encoding": "identity"}), client.get(URL)
        assert plain.content == first == packed.content and "content-encoding" not in plain.headers
        assert packed.headers["content-encoding"] == "gzip" and packed.headers["cache-control"] == "public, max-age=3600"
        _write(tmp_path, "a later one")
        assert client.get(URL).json()["rev"] == "a later one"
        (tmp_path / "selection" / "evidence.json").write_text("{}", encoding="utf-8")
        assert client.get("/v1/selection/evidence.json").status_code == 404           # 받은 원래 줄은 내주지 않는다


def test_one_address_cannot_keep_asking(tmp_path):
    _write(tmp_path, "r1")
    with _relay(tmp_path) as client:
        assert [client.get(URL).status_code for _ in range(selection.ASKS_PER_MIN + 1)] == [200] * selection.ASKS_PER_MIN + [429]


async def test_the_calculation_gets_none_of_the_relays_settings(monkeypatch, tmp_path):
    monkeypatch.setenv("NABLA_CONNECT_SHARED_SECRET", "not for the calculation")
    _runs(monkeypatch, "import os, pathlib, sys; pathlib.Path(sys.argv[1], 'names').write_text(' '.join(os.environ))")
    assert await selection.build(tmp_path) is True
    names = (tmp_path / "names").read_text().upper().split()
    assert "PATH" in names and not [name for name in names if name.startswith("NABLA")]


async def test_a_calculation_that_fails_or_hangs_is_over(monkeypatch, tmp_path):
    _runs(monkeypatch, "raise SystemExit(3)")
    assert await selection.build(tmp_path) is False
    monkeypatch.setattr(selection, "LIMIT_S", 0.5)
    _runs(monkeypatch, "import time; time.sleep(60)")
    began = time.monotonic()
    assert await selection.build(tmp_path) is False and time.monotonic() - began < 20


async def test_it_starts_a_minute_later_runs_daily_and_sooner_after_a_failure(monkeypatch, tmp_path):
    waits, answers = [], [False, OSError("no process"), True]

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        if len(waits) == 4:
            raise asyncio.CancelledError

    async def build(folder) -> bool:
        if isinstance(answer := answers.pop(0), Exception):
            raise answer
        return answer

    monkeypatch.setattr(selection, "build", build)
    monkeypatch.setattr(selection.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await selection._keep(tmp_path)
    assert waits == [60, 3600, 3600, 86_400]


def test_stopping_the_server_stops_the_calculation(monkeypatch, tmp_path):
    monkeypatch.setattr(selection, "FIRST_S", 0.0)
    _runs(monkeypatch, "import pathlib, sys, time\nbeat = pathlib.Path(sys.argv[1]).parent.joinpath('beat').open('a')\nwhile True:\n    print('.', file=beat, flush=True); time.sleep(0.05)")
    beat = tmp_path / "beat"
    with _relay(tmp_path) as client:
        for _ in range(400):
            if beat.exists() and beat.stat().st_size:
                break
            time.sleep(0.05)
        assert beat.stat().st_size and client.get("/healthz").json()["ok"]            # 계산하는 동안에도 중계는 답한다
    size = beat.stat().st_size
    time.sleep(0.4)
    assert beat.stat().st_size == size


def test_the_packed_bytes_are_the_same_table(tmp_path):
    held = selection._Held()
    assert held.load(tmp_path / "selection" / "table.json") is False
    plain = _write(tmp_path, "r1")
    assert held.load(tmp_path / "selection" / "table.json") and gzip.decompress(held.packed) == held.plain == plain
