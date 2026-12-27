"""실제 프로세스 없이 파이프 청크 경계와 종료·취소 동작을 검증한다."""
from __future__ import annotations

import asyncio

import pytest

from backend import _winexec
from backend.executor.adapters import cli_common


class ChunkStream:
    def __init__(self, chunks):
        self.chunks = iter(chunks)

    async def read(self, _size):
        await asyncio.sleep(0)
        return next(self.chunks, b"")


class Process:
    def __init__(self, stdout=(), stderr=()):
        self.stdout = ChunkStream(stdout)
        self.stderr = ChunkStream(stderr)
        self.stdin = None
        self.returncode = None
        self.killed = False

    def kill(self):
        self.killed = True
        self.returncode = -9

    async def wait(self):
        if self.returncode is None:
            self.returncode = 0
        return self.returncode


def install(monkeypatch, proc):
    async def create(*_args, **_kwargs):
        return proc
    monkeypatch.setattr(cli_common.asyncio, "create_subprocess_exec", create)
    monkeypatch.setattr(cli_common.hostpath, "resolve_exe", lambda value: value)
    monkeypatch.setattr(_winexec, "resolve", lambda value: value)


async def test_split_utf8_characters_and_unterminated_final_records_are_preserved(monkeypatch, tmp_path):
    stdout = '{"text":"문헌🙂"}\r\n{"event":"done"}'
    stderr = "진단🙂\r\n마지막 경고"
    proc = Process([bytes([value]) for value in stdout.encode()],
                   [bytes([value]) for value in stderr.encode()])
    install(monkeypatch, proc)
    output_lines, error_lines = [], []
    result = await cli_common.run_cli(["fixture"], cwd=tmp_path, env={},
                                      on_line=output_lines.append, on_stderr_line=error_lines.append)
    assert result.stdout == stdout
    assert result.stderr == stderr
    assert output_lines == ['{"text":"문헌🙂"}', '{"event":"done"}']
    assert error_lines == ["진단🙂", "마지막 경고"]
    assert result.returncode == 0


async def test_large_stream_record_and_callback_failure_do_not_break_capture(monkeypatch, tmp_path):
    text = "x" * 100_000
    proc = Process([text[:65000].encode(), text[65000:].encode(), b"\nfinal"])
    install(monkeypatch, proc)
    seen = []
    def emit(line):
        seen.append(line)
        raise RuntimeError("Display unavailable")
    result = await cli_common.run_cli(["fixture"], cwd=tmp_path, env={}, on_line=emit)
    assert seen == [text, "final"]
    assert result.stdout == text + "\nfinal"


async def test_truncated_utf8_at_eof_is_replaced_once(monkeypatch, tmp_path):
    proc = Process([b"before ", b"\xf0\x9f"])
    install(monkeypatch, proc)
    lines = []
    result = await cli_common.run_cli(["fixture"], cwd=tmp_path, env={}, on_line=lines.append)
    assert result.stdout == "before \ufffd"
    assert lines == [result.stdout]


async def test_line_split_is_linear_and_keeps_boundaries(monkeypatch, tmp_path):
    """짧은 줄이 많은 청크, 수 MB 한 줄이 여러 청크에 걸친 경우, 청크 경계의 CRLF·빈 줄 — 모두 종전 규칙 그대로(A-23)."""
    many = "".join(f"line-{i}\n" for i in range(20_000))
    huge = "y" * 3_000_000
    chunks = [many.encode(), b"start-", *[huge[i:i + 65536].encode() for i in range(0, len(huge), 65536)],
              b"\r", b"\n\n\nafter\r\n", b"tail"]
    proc = Process(chunks)
    install(monkeypatch, proc)
    lines = []
    result = await cli_common.run_cli(["fixture"], cwd=tmp_path, env={}, on_line=lines.append)
    assert lines == [f"line-{i}" for i in range(20_000)] + ["start-" + huge, "after", "tail"]
    assert result.stdout == many + "start-" + huge + "\r\n\n\nafter\r\ntail"


async def test_streaming_timeout_reaps_process(monkeypatch, tmp_path):
    proc = Process()
    install(monkeypatch, proc)
    result = await cli_common.run_cli(["fixture"], cwd=tmp_path, env={}, timeout=0, on_line=lambda _: None)
    assert result.timed_out
    assert proc.killed


async def test_streaming_cancel_reaps_process_and_propagates(monkeypatch, tmp_path):
    started = asyncio.Event()
    class WaitingStream:
        async def read(self, _size):
            started.set()
            await asyncio.Event().wait()
    proc = Process()
    proc.stdout = WaitingStream()
    install(monkeypatch, proc)
    task = asyncio.create_task(cli_common.run_cli(["fixture"], cwd=tmp_path, env={}, on_line=lambda _: None))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert proc.killed
