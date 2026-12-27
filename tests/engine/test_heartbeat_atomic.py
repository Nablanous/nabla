"""러너의 하트비트(`live.json`)는 원자적으로 쓴다 — 쓰다 만 파일이 이전 하트비트를 대신하지 않는다(2026-09-29).

예전엔 `Path.write_text` 로 자리에서 잘라 썼다. 실행 시작 직후에는 `node_output` 이 아닌 이벤트마다 하트비트가 몇 번씩 연달아
써지는데, 그 사이에 프로세스가 강제로 끝나면(또는 읽는 쪽이 들어오면) 빈·잘린 파일이 남았다. 복구는 그런 run 을 죽은 소유자의
것으로 못 가려 건너뛰었고, main CI 의 `test_a_killed_server_run_is_recovered_and_resumable` 가 가끔 run.json 을 못 찾았다.
읽는 쪽의 몫(`_disk_live_runs` 가 내용 없이도 소유자를 가린다)은 `tests/surface/test_run_recovery.py` 가 잰다.
"""
from __future__ import annotations

import asyncio
import json
import os

from backend.executor import team_runner

from _m2_helpers import make_runner, node, team


def _runner(tmp_path):
    return make_runner(team([node("solo")], [], "solo"), tmp_path)


def _beat(r) -> dict:
    return json.loads((r.run_dir / "live.json").read_text(encoding="utf-8"))


def test_a_failed_heartbeat_write_keeps_the_previous_beat_whole(tmp_path, monkeypatch):
    r = _runner(tmp_path)
    r._write_heartbeat()
    first = _beat(r)
    assert first["pid"] == os.getpid() and first["calls"] == 0 and first["run_id"] == r.run_id

    real_replace = os.replace

    def refuse(src, dst, *a, **k):
        if str(dst).endswith("live.json"):
            raise OSError(18, "simulated rename failure")        # 재시도하지 않는 실패(공유 위반은 헬퍼가 다시 시도한다)
        return real_replace(src, dst, *a, **k)

    monkeypatch.setattr(os, "replace", refuse)
    r.call_count += 5
    r._hb_progress = "second beat"
    r._write_heartbeat()                                          # 예외를 올리지 않는다 — 표시가 실행을 죽이면 안 된다
    assert _beat(r) == first, "실패한 쓰기가 이전 하트비트를 잘라 놓았다"
    assert not list(r.run_dir.glob("*.tmp")), list(r.run_dir.iterdir())

    monkeypatch.setattr(os, "replace", real_replace)
    r._write_heartbeat()                                          # 다음 하트비트는 정상으로 돌아온다
    beat = _beat(r)
    assert beat["calls"] == 5 and beat["progress"] == "second beat"


def test_the_heartbeat_is_written_through_atomic_io_with_lf(tmp_path, monkeypatch):
    from backend import atomic_io

    r = _runner(tmp_path)
    seen: list = []
    real = atomic_io.write_text
    monkeypatch.setattr(atomic_io, "write_text", lambda path, text, **kw: seen.append(os.fspath(path)) or real(path, text, **kw))
    r._write_heartbeat()
    assert seen == [os.fspath(r.run_dir / "live.json")]
    raw = (r.run_dir / "live.json").read_bytes()
    assert b"\r" not in raw and json.loads(raw)["structure_id"] == "t-m2"


def test_a_closed_heartbeat_is_not_written_again(tmp_path):
    r = _runner(tmp_path)
    r._write_heartbeat()
    (r.run_dir / "live.json").unlink()
    r._hb_closed = True                                           # 종료 뒤 늦은 이벤트가 하트비트를 되살리면 끝난 run 이 도는 것으로 보인다
    r._write_heartbeat()
    assert not (r.run_dir / "live.json").exists()


async def test_a_run_of_many_nodes_gathers_its_beats(tmp_path, monkeypatch):
    """일꾼 수백이 쉬지 않고 끝나는 run 은 일마다 적지 않는다 — 모아서 이벤트 루프 밖에서 적고, 마지막 모습은 빠뜨리지 않으며, 닫힌 뒤에는 되살리지 않는다(D851)."""
    monkeypatch.setattr(team_runner, "HB_SLOWEST", 0.05)
    r, wrote = _runner(tmp_path), []
    save = r._save_heartbeat
    monkeypatch.setattr(r, "_save_heartbeat", lambda text: wrote.append(json.loads(text)["progress"]) or save(text))

    async def written(count):
        for _ in range(400):
            if len(wrote) >= count and r._hb_task.done():
                return
            await asyncio.sleep(0.01)
        raise AssertionError(wrote)

    r.many = True
    for n in range(50):
        r._hb_progress = f"step {n}"
        r._beat()
    assert not wrote
    await written(1)
    assert wrote == ["step 49"] and _beat(r)["progress"] == "step 49"
    r._hb_progress = "later"
    r._beat()
    await written(2)
    assert wrote == ["step 49", "later"] and _beat(r)["progress"] == "later"
    r._beat()
    r._close_heartbeat()
    save("{}")                                                    # 닫기 전에 맡긴 쓰기가 이제야 제 차례를 얻었다
    await asyncio.sleep(0.15)
    r._beat()
    await asyncio.sleep(0.15)
    assert len(wrote) == 2 and not (r.run_dir / "live.json").exists()
