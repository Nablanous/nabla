"""대화 ID가 없는 최근 세션 토큰은 실 CLI로 보내지 않는다."""
import pytest

from backend.executor.adapters import antigravity_cli, external_cli
from backend.executor.adapters.isolation import AMBIGUOUS_RESUME_ERROR
from backend.executor.sessions import HeadlessSession, LAST_SESSION


@pytest.mark.parametrize("module,adapter_type", [
    (antigravity_cli, antigravity_cli.AntigravityCLIAdapter),
    (external_cli, external_cli.ExternalCLIAdapter),
])
async def test_adapter_rejects_last_session_before_starting_a_process(tmp_path, monkeypatch, module, adapter_type):
    async def forbidden(*_args, **_kwargs):
        pytest.fail("An ambiguous legacy token must not start a CLI")
    monkeypatch.setattr(module, "run_cli", forbidden)
    adapter = adapter_type({"id": "fixture", "command": "fixture", "cli": {"args": ["-p", "{prompt}"]}})
    spec = {"memory": "session", "_engine": {"resume": {"args": ["-c"], "token_path": "last"}}}
    result = await adapter.call("hello", spec, tmp_path, resume_token=LAST_SESSION)
    assert not result.ok and result.error == AMBIGUOUS_RESUME_ERROR


async def test_seeded_legacy_token_does_not_reach_any_adapter(tmp_path):
    class Forbidden:
        supports_session = True
        async def call(self, *_args, **_kwargs):
            pytest.fail("Ambiguous resume reached the adapter")
    session = HeadlessSession(Forbidden())
    session.token = LAST_SESSION
    result = await session.send("hello", {}, tmp_path, use_session=True)
    assert not result.ok and result.error == AMBIGUOUS_RESUME_ERROR
    assert session.calls == 0
