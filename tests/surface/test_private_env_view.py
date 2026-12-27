"""Nabla 가 이 프로세스 환경에 올린 값은 CLI 자식 환경(`cli_common.clean_env`)과 저장된 PATH 펴기(`hostpath.read_persisted_path`)에 실리지 않는다 —
두 쪽이 환경과 Nabla 의 이름 기록을 한 잠금(`env.PRIVATE_LOCK`) 안에서 함께 읽기 때문이다(`env.private_view`, #295 리뷰 P1). 이름 목록을 먼저
따로 읽던 판에서는 그 사이에 처음 올라온 사용자 정의 키(`_API_KEY` 로 끝나지 않는 이름, 예: `MY_GATEWAY_KEY`)가 목록에는 없고 환경에는 있어
키링의 값이 자식 환경에 실렸다. 값은 합성 문자열이고 실제 키링 · 레지스트리 · CLI 는 부르지 않는다.
"""
from __future__ import annotations

import os
import threading

import pytest

from backend import env, hostpath, provider_keys
from backend.executor.adapters import cli_common

NAME = "MY_GATEWAY_KEY"
SYNTH = "synthetic-gateway-key-not-real-7b19"
# conftest 의 `_hermetic_path_refresh` 가 시험마다 이 리더를 던지는 함수로 막기 전에 진짜 함수를 잡아 둔다 — 그 밑의 레지스트리 읽기
# (`_read_environment_keys`)는 시험이 가짜로 준다
REAL_READ_PERSISTED_PATH = hostpath.read_persisted_path


@pytest.fixture
def private(monkeypatch):
    """이름 기록 · 키링 출처는 시험마다 새로 — 시험이 올린 이름은 끝나면 치운다."""
    monkeypatch.setattr(env, "_NABLA_NAMES", set(env._NABLA_NAMES))
    monkeypatch.setattr(provider_keys, "_SUPPLIED", set())
    monkeypatch.setenv(NAME, "unset-after-the-test")      # 끝나면 원래대로(없음) 돌아가게 먼저 적어 둔다
    monkeypatch.delenv(NAME)


def test_a_key_nabla_put_in_the_environment_never_reaches_a_cli_child(private, monkeypatch):
    """대조 — 키링이 올린 사용자 정의 키는 자식 환경에서 빠지고, 셸이 정한 같은 꼴의 변수는 그 사람의 환경이라 남는다."""
    provider_keys.publish(NAME, SYNTH)
    monkeypatch.setenv("MY_SHELL_SETTING", "kept-shell-value")
    child = cli_common.clean_env()
    assert NAME not in child and SYNTH not in child.values()
    assert child.get("MY_SHELL_SETTING") == "kept-shell-value"


def test_a_first_publish_that_overlaps_clean_env_waits_and_never_reaches_the_child(private, monkeypatch):
    """`clean_env` 가 환경을 훑는 그 순간을 멈추고 키링의 첫 올리기(`provider_keys.publish`)를 겹친다(실제 스레드). 올리기는 거르기가 끝나기를
    기다리고, 거른 환경에는 그 키가 없다. 이름 목록을 먼저 따로 읽던 판에서는 올리기가 기다리지 않고 그 값이 자식 환경에 실렸다."""
    entered, release = threading.Event(), threading.Event()

    class Paused(dict):
        """`dict(...)` 가 빠른 길 대신 `keys()` 를 부르도록 `__iter__` 를 바꾼다. 처음 훑는 그 순간을 멈춘다."""

        def _pause(self):
            if not entered.is_set():
                entered.set()
                assert release.wait(10)

        def __iter__(self):
            return super().__iter__()

        def keys(self):
            self._pause()
            return super().keys()

        def items(self):
            self._pause()
            return super().items()

    environ = Paused(os.environ)
    monkeypatch.setattr(os, "environ", environ)
    results, errors = {}, []

    def run(key, fn):
        try:
            results[key] = fn()                # 스레드마다 제 칸에 적는다
        except BaseException as exc:  # noqa: BLE001 — 스레드의 실패를 시험으로 옮긴다
            errors.append(exc)

    reader = threading.Thread(target=run, args=("child", cli_common.clean_env))
    reader.start()
    assert entered.wait(10)
    publisher = threading.Thread(target=run, args=("publish", lambda: provider_keys.publish(NAME, SYNTH)))
    publisher.start()
    publisher.join(0.3)
    assert publisher.is_alive()                # 거르기가 끝나기를 기다린다
    release.set()
    reader.join(10)
    publisher.join(10)
    assert not reader.is_alive() and not publisher.is_alive() and errors == []
    assert NAME not in results["child"] and SYNTH not in results["child"].values()
    assert environ.get(NAME) == SYNTH and NAME not in cli_common.clean_env()     # 올라온 뒤의 거르기도 그 키를 뺀다


def test_the_saved_path_is_expanded_without_values_nabla_put_in_the_environment(private, monkeypatch):
    """저장된 PATH 를 펴는 바탕에서도 Nabla 가 올린 값은 빠진다 — `%MY_GATEWAY_KEY%` 가 그 키의 값으로 펴져 모든 자식의 PATH 에 실리지 않는다.
    같은 짝 읽기(`env.private_view`)를 쓰는지도 잰다. 레지스트리는 가짜다."""
    leak_like = r"C:\synthetic-not-real"
    provider_keys.publish(NAME, leak_like)
    machine = {"Path": (r"C:\Windows;%MY_GATEWAY_KEY%\bin", hostpath.REG_EXPAND_SZ)}
    monkeypatch.setattr(hostpath, "IS_WINDOWS", True)
    monkeypatch.setattr(hostpath, "_read_environment_keys", lambda: (machine, None))
    seen = []
    real_view = env.private_view
    monkeypatch.setattr(env, "private_view", lambda *a, **kw: seen.append(True) or real_view(*a, **kw))
    got = REAL_READ_PERSISTED_PATH()
    assert seen == [True]
    assert got is not None and r"C:\Windows" in got[0]
    assert all("synthetic-not-real" not in entry for entry in [*got[0], *got[1]])
