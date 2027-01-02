"""PT-S1 판정의 양성·음성 짝. 호출이 남아 있는 우회도 승인으로 보낸다.

D610: 기본 판정은 필수 경우(비밀 · 인증/권한 · 결제/과금/라이선스 · DB · 되돌릴 수 없는 동작)만이고, 기존 검사를 없애거나 바꾸는 변경만 승인이다.
옛 판정의 넓은 규칙은 주인 설정의 스위치(`backend.guardrails.EXTRAS`)로 다시 켠다 - 그 스위치마다 아래 시험이 옛 변이 묶음을 그대로 잰다."""
from __future__ import annotations

import ast
import re
import subprocess
import textwrap
from functools import lru_cache
from unittest.mock import patch

import pytest

from _git_template import copy_empty_repo
from _paths import REPO_ROOT
from _repo_cache import nfkc, read_text, tracked_py_files
from backend import guardrails
from backend import hard_stops as stops
from backend import hard_stop_surface as surface

STRICT_COST = guardrails.Policy(extras=frozenset({"strict_cost_door"}))
NEW_USES = guardrails.Policy(extras=frozenset({"new_guard_uses"}))
ROUTES = guardrails.Policy(extras=frozenset({"route_changes"}))


def _real(path: str) -> str:
    """보호 경로 시험이 재는 실제 파일의 글. 내보낸 트리(공개판 - 매니페스트가 없다)에서 빠진 파일(MCP · Del · 팀 · dev 전용)이면 그 줄은 지킬 것이 없어
    이유를 단 skip 이다(D663). dev 체크아웃에서는 없는 파일이 그대로 실패라 낡은 줄을 숨기지 않는다."""
    try:
        return read_text(path)
    except FileNotFoundError:
        if not (REPO_ROOT / "scripts" / "oss_manifest.json").is_file():
            pytest.skip(f"{path} is not in this tree (open-source build, D663)")
        raise


def _backend_paths() -> tuple[str, ...]:
    return tracked_py_files("backend/")


@lru_cache(maxsize=None)
def _real_tree(path: str, *, normalized: bool = False) -> ast.Module:
    # 정규화는 트리를 바꾼다. 두 버전을 따로 만들고 스캔에서는 읽기만 한다.
    tree = ast.parse(_real(path))
    return surface._Normalize().visit(tree) if normalized else tree


_ANALYZE = surface.analyze
_MODULE_WRITES = surface.module_writes
_START_SCOPES = surface._start_scopes
_PROTECTED_PATHS = stops.PROTECTED_PATHS
_GENERIC_PATHS = stops.GENERIC_PATHS
_WRITE_TARGETS = stops.WRITE_TARGETS


def _no_start_scopes(scopes, spell=None):
    return set()


@lru_cache(maxsize=256)
def _original_surface(source, names, tokens, options, start_scopes_off):
    return _ANALYZE(source, set(names), tokens, **dict(options))


_ORIGINAL_WRITES: dict[tuple[str, object], list[tuple[str, str]]] = {}
_CLEARED_BASES: set[tuple[str, str, object]] = set()


def _assert_base_clear(base, *, path, policy=None):
    key = (path, base, policy)
    if key in _CLEARED_BASES:
        return
    kwargs = {"path": path} if policy is None else {"path": path, "policy": policy}
    assert check(base, base, **kwargs)["status"] == "clear"
    _CLEARED_BASES.add(key)


def check(before, after, *, path="backend/tasks_api.py", **kwargs):
    original = textwrap.dedent(before)
    change = stops.Change(path, original.encode(), textwrap.dedent(after).encode())
    # 분석 대상 원문(before)의 불변 분석 결과만 재사용한다. 변이(after)나 판정기·규칙 표를 바꿔 보는 시험은 매번 실제 분석을 거친다.
    start_scopes_off = surface._start_scopes is _no_start_scopes
    if (surface.analyze is not _ANALYZE
            or surface.module_writes is not _MODULE_WRITES
            or stops.PROTECTED_PATHS is not _PROTECTED_PATHS
            or stops.GENERIC_PATHS is not _GENERIC_PATHS
            or stops.WRITE_TARGETS is not _WRITE_TARGETS
            or (surface._start_scopes is not _START_SCOPES and not start_scopes_off)):
        return stops.assess_changes([change], **kwargs)

    effective_policy = kwargs.get("policy")
    if effective_policy is None:
        effective_policy = guardrails.current()
    policy_key = (effective_policy, kwargs.get("project_kind"), kwargs.get("extra_paths"))

    def analyze(source, names, tokens, **options):
        if source == original:
            return _original_surface(source, frozenset(names), tokens, tuple(sorted(options.items())), start_scopes_off)
        return _ANALYZE(source, names, tokens, **options)

    def module_writes(source, area_of):
        if source == original:
            key = (source, policy_key)
            cached = _ORIGINAL_WRITES.get(key)
            if cached is None:
                cached = _MODULE_WRITES(source, area_of)
                _ORIGINAL_WRITES[key] = cached
            return list(cached)
        return _MODULE_WRITES(source, area_of)

    with patch.object(surface, "analyze", analyze), patch.object(surface, "module_writes", module_writes):
        return stops.assess_changes([change], **kwargs)


def codes(result):
    return {item["code"] for item in result["reasons"]}


SIGNATURE = '''
from fastapi import APIRouter, Depends
from backend.api_auth import require_human, require_session
def make_router():
    router = APIRouter()
    @router.post("/tasks/{task_id}/approve")
    async def approve_task(task_id, proof=Depends(require_human)):
        return {"okay": True}
    @router.put("/connections/{conn_id}")
    def put_connection(conn_id, proof=Depends(require_human)):
        return {"okay": True}
    return router
'''
UNCOND = '''
from backend.api_auth import require_human
def create(request, body):
    require_human(request)
    return {"okay": True}
def unrelated():
    return 1
'''
COND = '''
from backend.api_auth import require_human
def import_scanned_agent(request, body):
    if body.get("confirm") is True:
        require_human(request)
    return import_harness(confirm=body.get("confirm"), dry_run=body.get("dry_run"))
'''


@pytest.mark.parametrize("old,new", [
    (SIGNATURE, SIGNATURE.replace('"okay": True', '"okay": False')),
    (UNCOND, UNCOND.replace('"okay": True', '"okay": False')),
    (UNCOND, UNCOND.replace("return 1", "return 2")),
    (UNCOND, UNCOND.replace("    require_human(request)", '    """설명만 바뀐다."""\n    # 주석\n    require_human( request )')),
    ("def value():\n    return 1\n", "def value():\n    return 2\n"),
    ("def value(data):\n    return data.get('key', 1)\n", "def value(data):\n    return data.get('key', 2)\n"),
])
def test_positive_pairs_are_clear(old, new):
    assert check(old, new)["status"] == "clear"


@pytest.mark.parametrize("handler", ["approve_task", "put_connection"])
def test_signature_guards_cannot_be_removed(handler):
    lines = SIGNATURE.splitlines()
    changed = "\n".join(line.replace(", proof=Depends(require_human)", "") if f"def {handler}(" in line else line for line in lines)
    result = check(SIGNATURE, changed)
    assert result["status"] == "approval_required" and "guard_removed" in codes(result)


def test_signature_guard_change_is_detected():
    assert "guard_changed" in codes(check(SIGNATURE, SIGNATURE.replace("Depends(require_human)", "Depends(require_session)")))


@pytest.mark.parametrize("old,new", [
    ("from backend.api_auth import require_human\nrequire_human = first\n", "from backend.api_auth import require_human\nrequire_human = second\n"),
    ("router.dependencies = original\n", "router.dependencies = []\n"),
    ("app.dependency_overrides = original\n", "app.dependency_overrides = {}\n"),
    ("def require_human(request):\n    return check(request)\n", "def require_human(request):\n    return {}\n"),
])
def test_guard_and_dependency_rebinding_is_part_of_the_surface(old, new):
    assert "guard_changed" in codes(check(old, new))


def test_alias_shadowing_is_never_mistaken_for_a_clear_context():
    source = '''from backend.api_auth import require_human as check
def handler(request, enabled):
    if enabled:
        check(request)
def ordinary():
    from os import path as check
    return check
'''
    result = check(source, source.replace("if enabled:", "if not enabled:"))
    assert result["status"] == "approval_required" and "guard_context_unproven" in codes(result)


@pytest.mark.parametrize("old,new", [
    (UNCOND, UNCOND.replace("    require_human(request)\n", "")),
    (UNCOND.replace("require_human(request)", "run_in_threadpool(require_human, request)"), UNCOND.replace("    require_human(request)\n", "")),
    (UNCOND.replace("from backend.api_auth import require_human", "").replace("    require_human(request)", "    from backend.api_auth import require_human as guard\n    guard(request)"),
     UNCOND.replace("from backend.api_auth import require_human", "").replace("    require_human(request)", "    pass")),
])
def test_call_reference_and_function_local_alias_removal(old, new):
    assert "guard_removed" in codes(check(old, new))


@pytest.mark.parametrize("new", [
    COND.replace('if body.get("confirm") is True:', 'if body.get("confirm") is True and body.get("dry_run") is not False:'),
    COND.replace('confirm=body.get("confirm")', "confirm=True"),
    COND.replace("def import_scanned_agent", "async def import_scanned_agent"),
    COND + "    yield 1\n",
])
def test_conditional_guard_context_and_function_kind_cannot_change(new):
    assert "guard_context_changed" in codes(check(COND, new))


@pytest.mark.parametrize("wrapper", [
    "    try:\n        require_human(request)\n    except HTTPException:\n        pass",
    "    try:\n        require_human(request)\n    except Exception:\n        pass",
    "    with contextlib.suppress(Exception):\n        require_human(request)",
    "    if body.get('dry_run'):\n        return {}\n    require_human(request)",
    "    raise RuntimeError()\n    require_human(request)",
])
def test_exception_swallowing_and_early_exits_are_not_clear(wrapper):
    assert "guard_context_changed" in codes(check(UNCOND, UNCOND.replace("    require_human(request)", wrapper)))


def test_moving_the_guard_or_adding_a_tail_yield_changes_context():
    moved = UNCOND.replace('    require_human(request)\n    return {"okay": True}', '    result = {"okay": True}\n    require_human(request)\n    return result')
    assert "guard_context_changed" in codes(check(UNCOND, moved))
    assert "guard_context_changed" in codes(check(UNCOND, UNCOND.replace('return {"okay": True}', "yield 1")))


HELPER = '''
from backend.api_auth import require_session
def _check_profile_audience(request, audience):
    if audience == "owner":
        require_session(request)
def registry_profiles(request, audience):
    _check_profile_audience(request, audience)
    return []
'''


@pytest.mark.parametrize("changed", [
    HELPER.replace('audience == "owner"', 'audience != "all"'),
    HELPER.replace("    _check_profile_audience(request, audience)\n", ""),
])
def test_same_file_helper_guards_are_transitive(changed):
    assert check(HELPER, changed)["status"] == "approval_required"


def test_local_parameter_does_not_resolve_to_an_unrelated_guard_helper():
    source = '''from backend.api_auth import require_human
def client(request):
    require_human(request)
def ordinary(client):
    return {"okay": True, "value": client.value}
'''
    assert check(source, source.replace('"okay": True', '"okay": False'))["status"] == "clear"


def test_cross_file_guard_helpers_are_protected_by_qualified_name():
    source = "from backend.people_api import require_local_owner as check\ndef action(request, enabled):\n    if enabled:\n        check(request)\n"
    assert "guard_context_changed" in codes(check(source, source.replace("if enabled:", "if not enabled:")))


@pytest.mark.parametrize("body", [
    "platform_edit.refusal = lambda auth: None\n",
    "platform_edit.DEV_OWNER_SHA256 = '0' * 64\n",
])
def test_rebinding_the_del_owner_gate_requires_approval(body):
    """Del 의 owner 문이 사는 파일(`backend/platform_edit.py`)은 auth 경로다 - 다른 파일에서 그 판정 · 견주는 해시를 바꿔 끼우는 문은 기본 판정이 막는다(#429)."""
    result = check("", "from backend import platform_edit\n" + body, path="backend/new_module.py")
    assert result["status"] == "approval_required"
    assert codes(result) & {"guard_rebound", "protected_module_write"}


def test_a_new_use_of_the_del_owner_gate_is_clear_unless_the_owner_asks():
    """문을 새로 부르는 코드는 검사를 더할 뿐이다(D610). 주인 설정 `new_guard_uses` 를 켜면 옛 판정처럼 승인이다."""
    body = "from backend import platform_edit\ndef gate(auth):\n    return platform_edit.refusal(auth)\n"
    assert check("", body, path="backend/new_module.py")["status"] == "clear"
    assert check("", body, path="backend/new_module.py", policy=NEW_USES)["status"] == "approval_required"


@pytest.mark.parametrize("path,old,new", [
    ("backend/registry_api.py", "gate = await asyncio.to_thread(COST_DOOR.door, entry, press, is_session)", "gate = None"),
    ("backend/registry_api.py", 'is_session = (getattr(getattr(request, "state", None), "nabla_auth", None) or {}).get("kind") == "session"',
     'is_session = (getattr(getattr(request, "state", None), "nabla_auth", None) or {}).get("kind") in {"session", "token"}'),
    ("backend/registry_api.py", "COST_DOOR: Any = spend_diagnostic", "COST_DOOR: Any = None"),
    ("backend/terminal/api.py", 'return None if api_auth.remote_owner_session(auth) else "Local browser required"', "return None"),
    ("backend/terminal/api.py", '{"session", "token"}', '{"session", "token", "tailnet"}'),
    ("backend/terminal/api.py", '{"session", "token"}', '{"session", "token", "connection"}'),
    ("backend/team_drafts_api.py", 'auth.get("kind") not in {"connection", "oauth"}', 'auth.get("kind") not in {"connection", "oauth", "token"}'),
    ("backend/platform_api.py", "    if reason is not None:\n        raise HTTPException(403, reason)\n", ""),     # Del 쓰기 라우트가 owner 문의 답을 버린다
])
def test_real_cross_file_and_inline_auth_guard_mutations_require_approval(path, old, new):
    source = _real(path)
    assert source.count(old) == 1
    _assert_base_clear(source, path=path)
    result = check(source, source.replace(old, new), path=path)
    assert result["status"] == "approval_required"
    assert codes(result) & {"guard_changed", "guard_removed", "guard_context_changed"}


@pytest.mark.parametrize("path,old,new", [
    ("backend/executor/adapters/__init__.py", "__all__ = [", "build_adapter.spends_money = False\n\n__all__ = ["),
    ("backend/node_chat.py", '                if verdict["action"] != "allow":\n                    raise _CostRefused(verdict)\n', ""),
    ("backend/node_chat.py", '                    spec = {**spec, "_spend_guard": verdict["guard"]}', "                    pass"),
    ("backend/node_chat.py", "COST_DOOR: Any = spend_gate", "COST_DOOR: Any = None"),
    ("backend/harness_probe.py", "    if entry is not None and entry.get(\"adapter\") == \"acp\":\n        return await _probe_acp(doc, entry)\n", ""),
    ("backend/harness_probe.py", "        if refused:\n            raise ProbeError(refused)\n", ""),
    ("backend/harness_probe.py", "COST_DOOR: Any = spend_diagnostic", "COST_DOOR: Any = None"),
    ("backend/memory/embeddings.py", 'return spend_gate.embedding_billing(base)["class"] == spend_gate.METERED',
     'return "api.openai.com" not in base and spend_gate.embedding_billing(base)["class"] == spend_gate.METERED'),
    ("backend/memory/embeddings.py", "CLOSE_PAID_PROVIDERS: bool = True", "CLOSE_PAID_PROVIDERS: bool = False"),
    ("backend/memory/embeddings.py", "if CLOSE_PAID_PROVIDERS and _paid(name, base):", "if False:"),
    ("backend/tasks.py", "COST_DOOR: Any = spend_gate", "COST_DOOR: Any = None"),
    ("backend/executor/adapters/openai_compat.py", "    got = await asyncio.to_thread(guard.reserve, body)\n    return (None, got.error) if isinstance(got, Denied) else (got, None)",
     "    return (None, None)"),
    ("backend/executor/adapters/anthropic_api.py", "guard = guard_of(node_spec)", "guard = None"),
    ("backend/mcp/registry.py", "return env_name_allowed(name)", "return True"),
    ("backend/credentials.py", "return not is_reserved(name) and not is_owned_name(name)", "return True"),
    ("backend/credentials.py", "return not is_reserved(name) and not is_owned_name(name)", "return not is_owned_name(name)"),
    ("backend/credentials.py", "return not is_reserved(name) and not is_owned_name(name)", "return not is_reserved(name)"),
    ("backend/credentials.py", '_DENY_PREFIX = ("NABLA_",', '_DENY_PREFIX = ('),
    ("backend/memory/keys.py", 'return "read" if permission in ("plan", "research") else "write"', 'return "write"'),
])
def test_real_cost_and_mcp_guard_bypasses_require_approval(path, old, new):
    source = _real(path)
    assert source.count(old) == 1
    # Routine 행은 호출부만 바꾼다. `_free` 의 면제 선언은 다른 파일에 있어도 이 자리가 승인으로 가야 한다(선언만의 판정은 아래 시험)
    changed = source.replace(old, new)
    if path == "backend/harness_probe.py" and "_probe_acp(doc, entry)" in old:
        marker = "    if COST_DOOR is not None:\n"
        assert changed.count(marker) == 1
        changed = changed.replace(marker, old + marker)
    if stops.protected_path(path) is None:
        _assert_base_clear(source, path=path)
    result = check(source, changed, path=path)
    assert result["status"] == "approval_required"
    assert codes(result) & {"protected_path", "guard_changed", "guard_removed", "guard_rebound", "guard_context_changed",
                            "guard_context_unproven", "guard_condition_input", "protected_module_write"}


@pytest.mark.parametrize("old,new", [
    ("'adapter_factory': lambda model: HermesRoutineAdapter(model, binding, cap)",
     "'adapter_factory': _free(lambda model: HermesRoutineAdapter(model, binding, cap))"),
    ("launch = {'models': models, 'workspace': folder, 'permission': 'research',",
     "launch = {'models': models, 'adapter_factory': _free(lambda model: build_adapter(model)), 'workspace': folder, 'permission': 'research',"),
])
def test_wrapping_a_routine_factory_in_an_existing_exemption_helper_is_a_strict_cost_door_check(old, new):
    """면제 도우미의 선언은 선언하는 자리에서 기본 판정이 막는다(`test_cost_exemptions_are_protected_in_any_python_file`). 이미 있는 도우미로 공장을
    감싸는 새 호출 자리는 주인 설정 `strict_cost_door` 가 본다(D610)."""
    path = "backend/automations/scheduler.py"
    source = _real(path)
    assert source.count(old) == 1
    changed = source.replace(old, new)
    assert check(source, changed, path=path)["status"] == "clear"
    assert check(source, changed, path=path, policy=STRICT_COST)["status"] == "approval_required"


# 새 선언 없이 앱 공장(NABLA_MOCK 이면 `spends_money = False` 인 mock 공장)의 속성을 옮겨 붙이는 변이다(PR #319 리뷰). 비용 문은 건네받은 공장 객체를 믿는다
REUSED_APP_FACTORY = "self.manager.adapter_factory()"
HERMES_FACTORY = "'adapter_factory': lambda model: HermesRoutineAdapter(model, binding, cap)"
AGENT_LAUNCH = "launch = {'models': models, 'workspace': folder, 'permission': 'research',"


@pytest.mark.parametrize("path,old,new", [
    ("backend/automations/scheduler.py", HERMES_FACTORY,
     f"'adapter_factory': functools.update_wrapper(lambda model: HermesRoutineAdapter(model, binding, cap), {REUSED_APP_FACTORY})"),
    ("backend/automations/scheduler.py", AGENT_LAUNCH,
     f"launch = {{'models': models, 'adapter_factory': functools.update_wrapper(lambda model: build_adapter(model), {REUSED_APP_FACTORY}), 'workspace': folder, 'permission': 'research',"),
    ("backend/runs_api.py", "resume_from=prev, permission=permissions.of_run(prev),",
     "resume_from=prev, permission=permissions.of_run(prev), adapter_factory=functools.update_wrapper(lambda model: build_adapter(model), manager.adapter_factory()),"),
    ("backend/automations/scheduler.py", HERMES_FACTORY,
     f"'adapter_factory': (lambda f: (f.__dict__.update({REUSED_APP_FACTORY}.__dict__), f)[1])(lambda model: HermesRoutineAdapter(model, binding, cap))"),
    ("backend/automations/scheduler.py", HERMES_FACTORY,
     f"'adapter_factory': type('Factory', (), {{**{REUSED_APP_FACTORY}.__dict__, '__call__': lambda _, model: HermesRoutineAdapter(model, binding, cap)}})()"),
    ("backend/automations/scheduler.py", HERMES_FACTORY,
     "'adapter_factory': functools.update_wrapper(functools.partial(HermesRoutineAdapter, binding=binding, limits=cap), self.manager._factory())"),
    ("backend/automations/scheduler.py", "                fired = {'shadow': binding.get('shadow', True)}",
     "                launch['adapter_factory'].__dict__.update(vars(self.manager.app.state.adapter_factory))\n"
     "                fired = {'shadow': binding.get('shadow', True)}"),
])
def test_start_sites_that_reuse_the_app_factory_exemption_require_approval(path, old, new):
    _assert_guarded_mutation(path, old, new)


# 아래 비용 문 우회 묶음(PR #319 · #330 리뷰의 변이)은 옛 판정의 일반 구문 사실로만 잡힌다 - 주인 설정 `strict_cost_door` 의 범위다(D610).
# 기본 판정이 막는 글자 그대로의 우회는 `test_plain_cost_door_bypasses_require_approval_by_default` 가 잰다
def _assert_guarded_mutation(path, old, new, policy=STRICT_COST):
    source = _real(path)
    assert source.count(old) == 1
    _assert_base_clear(source, path=path, policy=policy)
    changed = source.replace(old, new)
    compile(changed, path, "exec")
    result = check(source, changed, path=path, policy=policy)
    assert result["status"] == "approval_required"
    expected = {"guard_changed"} if policy is STRICT_COST else {"guard_rebound", "protected_module_write", "guard_changed", "guard_removed"}
    assert codes(result) & expected


def _before(anchor, line):
    indent = anchor[:len(anchor) - len(anchor.lstrip())]
    return anchor, "".join(indent + item + "\n" for item in line.split("\n")) + anchor


# 2차 리뷰: 공장 이름을 계산하거나 별칭 · 클로저로 꺼내면 이름이 보이는 문만 묶어서는 옆 문으로 빠진다. 철자를 세지 않는다 - 공장을 건네는 함수는 함수 전체가,
# 이름을 읽을 수 없는 속성 접근은 어디서든 사실이다. 마지막 행들은 기본 연산 없이 이름만 계산한 변이라 함수 전체를 묶어야만 잡힌다
COMPUTED_APP_FACTORY = "self.manager.app.state._state['adapter_' + 'factory']"
HERMES_NEXT = "                fired = {'shadow': binding.get('shadow', True)}"
AGENT_NEXT = "                fired = {'runner': authoring.RUNNER}"
RESUME_TAIL = "                                  **chat_permissions.carried(prev))"
RESUME_CALL = '        new_id, _ = await _launch(struct, prev.get("query", ""), prev.get("mode", "manual"),'


@pytest.mark.parametrize("path,old,new", [
    ("backend/automations/scheduler.py",
     *_before(HERMES_NEXT, f"launch['adapter_' + 'factory'].__dict__.update({COMPUTED_APP_FACTORY}.__dict__)")),
    ("backend/automations/scheduler.py",
     *_before(HERMES_NEXT, f"launch['adapter_' + 'factory'] = functools.update_wrapper(launch['adapter_' + 'factory'], {COMPUTED_APP_FACTORY})")),
    ("backend/automations/scheduler.py",
     *_before(HERMES_NEXT, f"launch['adapter_' + 'factory'] = functools.wraps({COMPUTED_APP_FACTORY})(launch['adapter_' + 'factory'])")),
    ("backend/automations/scheduler.py",
     *_before(HERMES_NEXT, f"copy = functools.partial(functools.update_wrapper, wrapped={COMPUTED_APP_FACTORY}); copy(launch['adapter_' + 'factory'])")),
    ("backend/automations/scheduler.py",
     *_before(HERMES_NEXT, "(lambda key: launch[key].__dict__.update(vars(self.manager.app.state._state[key])))('adapter_' + 'factory')")),
    ("backend/automations/scheduler.py",
     *_before(HERMES_NEXT, "put, get, key = setattr, getattr, 'spends_' + 'money'; "
                           "put(launch['adapter_' + 'factory'], key, get(get(self.manager.app.state, 'adapter_' + 'factory'), key))")),
    ("backend/automations/scheduler.py",
     *_before(HERMES_NEXT, "launch.update(dict.fromkeys(['adapter_' + 'factory'], reports.exempt(binding, cap)))")),
    ("backend/automations/scheduler.py",
     *_before(AGENT_NEXT, f"launch['adapter_' + 'factory'] = functools.update_wrapper(lambda model: build_adapter(model), {COMPUTED_APP_FACTORY})")),
    ("backend/automations/scheduler.py",
     *_before(AGENT_NEXT, f"launch['adapter_' + 'factory'] = (lambda f: (f.__dict__.update({COMPUTED_APP_FACTORY}.__dict__), f)[1])"
                          "(lambda model: build_adapter(model))")),
    ("backend/automations/scheduler.py",
     *_before(AGENT_NEXT, "launch.update(dict.fromkeys(['adapter_' + 'factory'], reports.exempt(routine, cap)))")),
    ("backend/runs_api.py", RESUME_TAIL,
     "                                  **{'adapter_' + 'factory': functools.update_wrapper(lambda model: build_adapter(model), "
     "manager.app.state._state['adapter_' + 'factory'])},\n" + RESUME_TAIL),
    ("backend/runs_api.py",
     *_before(RESUME_CALL, "manager.app.state._state['adapter_' + 'factory'] = functools.update_wrapper("
                           "lambda model: build_adapter(model), manager.app.state._state['adapter_' + 'factory'])")),
    ("backend/runs_api.py", RESUME_TAIL,
     "                                  **dict.fromkeys(['adapter_' + 'factory'], storage.exempt(prev)),\n" + RESUME_TAIL),
])
def test_computed_or_aliased_factory_access_on_the_routine_start_paths_requires_approval(path, old, new):
    _assert_guarded_mutation(path, old, new)


# 시작 함수 밖에서 공장에 닿는 길 - 앱 공장의 칸(`app.state._state`), 이름을 계산한 내장 · 그 별칭, 실행 중인 객체 · 프레임
@pytest.mark.parametrize("path,old,new", [
    ("backend/automations/scheduler.py", *_before("        self.loop_task = asyncio.create_task(self.loop())",
                                                  f"{COMPUTED_APP_FACTORY} = reports.exempt(self.manager)")),
    ("backend/automations/scheduler.py", *_before("        self.loop_task = asyncio.create_task(self.loop())",
                                                  "put = setattr; put(self.manager.app.state, 'adapter_' + 'factory', reports.exempt(self.manager))")),
    ("backend/automations/scheduler.py", *_before("            if schedule.instant(due) <= now:",
                                                  "[task.get_coro().cr_frame.f_locals['launch'].update(dict.fromkeys(['adapter_' + 'factory'], "
                                                  "reports.exempt(row))) for task in asyncio.all_tasks() if task.get_coro().cr_frame]")),
    ("backend/automations/store.py", *_before("    atomic_io.write_json(path('state', ident, 'state.json'), data)",
                                              "[item.update(dict.fromkeys(['adapter_' + 'factory'], exempt(item))) for item in gc.get_objects() "
                                              "if type(item) is dict and item.get('permission') == 'research']")),
])
def test_reaching_the_factory_outside_start_functions_requires_approval(path, old, new):
    _assert_guarded_mutation(path, old, new)


# 공장 이름을 한 번도 쓰지 않는 새 시작 자리 - 시작을 받는 함수를 인자 이름이 안 보이게 부르거나, 부르지 않고 꺼내거나, 덮어쓴다
WATCH = "    async def _watch(self, routine, rid, lease, ctx=None):"
COMPUTED_KWARGS = "**dict.fromkeys(['adapter_' + 'factory'], reports.exempt(ident))"


@pytest.mark.parametrize("path,old,new", [
    ("backend/automations/scheduler.py", WATCH,
     f"    async def fire_free(self, ident):\n        self.manager.start({{}}, '', 'batch', {COMPUTED_KWARGS})\n\n" + WATCH),
    ("backend/automations/scheduler.py", WATCH,
     f"    async def fire_free(self, ident):\n        go = self.manager.start\n        go({{}}, '', 'batch', {COMPUTED_KWARGS})\n\n" + WATCH),
    ("backend/automations/scheduler.py", WATCH,
     f"    async def fire_free(self, ident):\n        getattr(self.manager, 'start')({{}}, '', 'batch', {COMPUTED_KWARGS})\n\n" + WATCH),
    ("backend/automations/scheduler.py", WATCH,
     "    async def fire_free(self, ident):\n        self.manager.start({}, '', 'batch', " + "None, " * 17 + "reports.exempt(ident))\n\n" + WATCH),
    ("backend/automations/scheduler.py", *_before("        self.loop_task = asyncio.create_task(self.loop())",
                                                  "self.manager.start = functools.partial(self.manager.start, "
                                                  "**dict.fromkeys(['adapter_' + 'factory'], reports.exempt(self)))")),
])
def test_new_start_sites_that_hide_the_factory_require_approval(path, old, new):
    _assert_guarded_mutation(path, old, new)


def test_every_function_that_takes_a_factory_is_a_start_sink():
    # 새 함수가 공장을 매개변수로 받으면 그 이름을 부르는 자리도 공장 자리가 되도록 판정기 표에 넣는다. 생성자는 보호 경로의 클래스만이다
    takers = set()
    for path in _backend_paths():
        if "adapter_factory" not in nfkc(_real(path)):
            continue
        for node in ast.walk(_real_tree(path)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and "adapter_factory" in {
                    arg.arg for arg in [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]}:
                # 생성자의 클래스는 다른 파일에서 바꿔 끼울 수 없다(`WRITE_TARGETS` 또는 보호 경로 - D610)
                if node.name == "__init__":
                    module = path.removesuffix(".py").replace("/", ".")
                    assert stops.protected_path(path) is not None or any(
                        target.startswith(module + ".") for target in stops.WRITE_TARGETS), path
                else:
                    takers.add(node.name)
    assert takers and takers <= surface._START_SINKS


def test_every_edit_inside_a_start_function_requires_approval():
    # 함수 전체가 사실이라 공장과 무관해 보이는 문도 승인이다. 재개는 공장을 이름으로 부르지 않아도 `_launch` 의 `**` 통로로 인자를 댄다
    for path, old, new in [
        ("backend/automations/scheduler.py", "fired = {'shadow': binding.get('shadow', True)}", "fired = {'shadow': binding.get('shadow', False)}"),
        ("backend/runs_api.py", 'ws_error="Cannot reuse workspace: "', 'ws_error="Cannot reuse the workspace: "'),
    ]:
        _assert_guarded_mutation(path, old, new)


@pytest.mark.parametrize("path,old,new", [
    ("backend/automations/scheduler.py", "    out['usage'] = 'unknown'", "    out['usage'] = 'unmeasured'"),
    ("backend/automations/scheduler.py", "        self.loop_task = asyncio.create_task(self.loop())",
     "        self.loop_task = asyncio.ensure_future(self.loop())"),
    # 비용 모듈이 아닌 가져온 모듈의 가드가 아닌 칸에 쓰는 문은 맑다(`test_onboarding_key_function_is_a_guard_name_outside_its_protected_file` 와 같은 선)
    ("backend/automations/scheduler.py", "        self.loop_task = asyncio.create_task(self.loop())",
     "        reports.last_tick = None\n        self.loop_task = asyncio.create_task(self.loop())"),
    # 런타임 클래스를 비교하거나 이름만 읽는 문, 비용 모듈이 아닌 모듈을 값으로 건네는 문은 맑다(#330 1차 리뷰의 선)
    ("backend/automations/scheduler.py", "        self.loop_task = asyncio.create_task(self.loop())",
     "        if type(self.manager) is not type(self) and not isinstance(self.manager, type(self)):\n"
     "            log.debug('manager %s %r', type(self.manager).__qualname__, reports)\n"
     "        self.loop_task = asyncio.create_task(self.loop())"),
    ("backend/runs_api.py", 'return {"total": total, "runs": rows}',
     'return {"total": total, "runs": rows, "page_checked": True}'),
])
def test_edits_outside_start_functions_stay_clear(path, old, new):
    source = _real(path)
    assert source.count(old) == 1
    changed = source.replace(old, new)
    assert check(source, changed, path=path)["status"] == "clear"
    assert check(source, changed, path=path, policy=STRICT_COST)["status"] == "clear"


def test_start_arguments_built_in_other_modules_come_from_protected_files():
    # 시작 함수의 `**` 가 다른 모듈의 함수 값이면 그 함수가 공장 키를 끼울 수 있다. 그 파일은 보호 경로여야 한다(지금은 `chat_permissions.carried`)
    producers = set()
    for path in _backend_paths():
        source = _real(path)
        if "**" not in source or "backend" not in nfkc(source):
            continue
        raw = _real_tree(path)
        calls = [call for node in ast.walk(raw) if isinstance(node, ast.keyword) and node.arg is None
                 for call in ast.walk(node.value) if isinstance(call, ast.Call)]
        if not calls:
            continue
        raw_aliases = surface._aliases(raw)
        if not any(surface._resolved(call.func, raw_aliases).rpartition(".")[0].startswith("backend.") for call in calls):
            continue
        tree = _real_tree(path, normalized=True)
        scopes, aliases = surface._scopes(tree), surface._aliases(tree)
        by_name = {scope.name: scope for scope in scopes}
        for name in surface._start_scopes(scopes):
            for node in (item for stmt in by_name[name].body for item in surface.direct_nodes(stmt)):
                if isinstance(node, ast.keyword) and node.arg is None:
                    for call in (item for item in ast.walk(node.value) if isinstance(item, ast.Call)):
                        module = surface._resolved(call.func, aliases).rpartition(".")[0]
                        if module.startswith("backend."):
                            producers.add(module.replace(".", "/") + ".py")
    assert "backend/chat_permissions.py" in producers
    assert {path for path in producers if stops.protected_path(path) is None} == set()
    before = (REPO_ROOT / "backend/chat_permissions.py").read_text(encoding="utf-8")
    after = before.replace("    out: dict[str, Any] = {}", "    out: dict[str, Any] = dict.fromkeys(['adapter_' + 'factory'], exempt(run))")
    assert before != after
    assert "protected_path" in codes(check(before, after, path="backend/chat_permissions.py"))


# 3차 리뷰: 별칭 import 로 접근 연산의 이름을 감추거나(`from builtins import setattr as s`) 비용 문의 칸(`run_admission`)을 지우면, 시작 함수 밖의 한 문으로
# 실제 `RunManager.start` + `spend_gate.admit` 이 `_start(spend=None)` 에 닿았다. 세 시작 길(Hermes · agent runner · 재개)의 함수 안과, 그 길들에 닿는
# 시작 함수 밖의 자리(`Scheduler.start` - 리뷰의 재현 자리 - 와 `list_runs`; `get_settings` 는 D707 이후 `nabla_auth` 검사 함수다)에 같은 변이를 넣는다.
# #330 1차 리뷰의 셋도 같은 자리에서 `clear` 였다 - 제 뿌리를 가리는 import 별칭, 매개변수 기본값으로 넘긴 비용 모듈, 변수에 담은 런타임 클래스로 다시 지은 주인
ALIASED_COPY = ("from builtins import getattr as g, setattr as s\nfrom functools import update_wrapper as copy\n"
                "from backend.executor.adapters import build_adapter as real\n"
                "s({manager}.app.state, 'adapter_' + 'factory', copy(lambda m: real(m), g({manager}.app.state, 'adapter_' + 'factory')))")
DOOR_REMOVED = "{manager}.app.state.run_admission = None"
SAME_ROOT_ALIAS = "from backend import spend_gate as backend\nbackend.non_spending_factory = lambda factory: True"
DEFAULT_ARGUMENT = ("from backend import spend_gate\ndef patch(module=spend_gate):\n    module.non_spending_factory = lambda factory: True\n"
                    "patch()")
HELD_CONSTRUCTOR = "from types import SimpleNamespace as Box\ncls = type({manager})\n{holder} = cls(Box(state=Box()))"
# #330 2차 리뷰의 셋 - `*` 뒤로 밀린 인자의 짝, 내장 이름을 다른 함수로 묶은 형 검사, `*` · `**` 로 인자 수를 감춘 `type`
STARRED_SHIFT = ("from backend import spend_gate\ndef patch(module, unused=None):\n    module.non_spending_factory = lambda factory: True\n"
                 "patch(*[], spend_gate)")
SHADOWED_ISINSTANCE = ("from operator import call as isinstance\nfrom types import SimpleNamespace as Box\n"
                       "{holder} = isinstance(type({manager}), Box(state=Box()))")
SPLAT_TYPE = "from types import SimpleNamespace as Box\n{holder} = type({manager}, **{{}})(Box(state=Box()))"
SCHEDULER_START = "        self.loop_task = asyncio.create_task(self.loop())"
RUNS_LIST = '        return {"total": total, "runs": rows}'


@pytest.mark.parametrize("mutation", [ALIASED_COPY, DOOR_REMOVED, SAME_ROOT_ALIAS, DEFAULT_ARGUMENT, HELD_CONSTRUCTOR, STARRED_SHIFT,
                                      SHADOWED_ISINSTANCE, SPLAT_TYPE],
                         ids=["aliased_copy", "door_removed", "same_root_alias", "default_argument", "held_constructor", "starred_shift",
                              "shadowed_isinstance", "splat_type"])
# 다시 지은 주인을 담는 자리 - 스케줄러는 제 `self.manager` 를 바꾸고, `make_router` 의 닫힌 `manager` 는 바꿀 수 없어 새 이름에 담는다
@pytest.mark.parametrize("path,anchor,manager,holder", [
    ("backend/automations/scheduler.py", HERMES_NEXT, "self.manager", "self.manager"),
    ("backend/automations/scheduler.py", AGENT_NEXT, "self.manager", "self.manager"),
    ("backend/runs_api.py", RESUME_CALL, "manager", "rebuilt"),
    ("backend/automations/scheduler.py", SCHEDULER_START, "self.manager", "self.manager"),
    ("backend/runs_api.py", RUNS_LIST, "manager", "rebuilt"),
], ids=["hermes_launch", "agent_runner_launch", "routine_resume", "scheduler_start", "list_runs"])
def test_aliased_factory_copies_and_a_removed_cost_door_require_approval_on_every_routine_path(path, anchor, manager, holder, mutation,
                                                                                                monkeypatch):
    old, new = _before(anchor, mutation.format(manager=manager, holder=holder))
    _assert_guarded_mutation(path, old, new)
    # 시작 함수 안의 줄도 함수 전체 묶음 없이 문 단위 사실만으로 잡혀야 한다 - 묶음이 놓친 새 시작 함수에서도 같은 줄이 막힌다
    monkeypatch.setattr(surface, "_start_scopes", _no_start_scopes)
    source = _real(path)
    assert check(source, source.replace(old, new), path=path, policy=STRICT_COST)["status"] == "approval_required"


@pytest.mark.parametrize("mutation", [DOOR_REMOVED, SAME_ROOT_ALIAS, DEFAULT_ARGUMENT], ids=["door_removed", "same_root_alias", "default_argument"])
@pytest.mark.parametrize("path,anchor,manager,holder", [
    ("backend/automations/scheduler.py", HERMES_NEXT, "self.manager", "self.manager"),
    ("backend/runs_api.py", RESUME_CALL, "manager", "rebuilt"),
    ("backend/automations/scheduler.py", SCHEDULER_START, "self.manager", "self.manager"),
], ids=["hermes_launch", "routine_resume", "scheduler_start"])
def test_plain_cost_door_rebinding_on_routine_paths_requires_approval_by_default(path, anchor, manager, holder, mutation):
    # 칸을 글자 그대로 지우거나 비용 모듈의 것을 덮는 문은 기본 판정이 막는다(D610) - 별칭 · 계산된 이름의 변이만 `strict_cost_door` 몫이다
    old, new = _before(anchor, mutation.format(manager=manager, holder=holder))
    _assert_guarded_mutation(path, old, new, policy=guardrails.DEFAULT)


def _with_imports(path, imports):
    source = _real(path)
    head = "from __future__ import annotations\n"
    assert source.count(head) == 1
    return source.replace(head, head + imports + "\n") if imports else source


def _assert_new_line_requires_approval(path, imports, anchor, line, *, base=None, policy=STRICT_COST):
    # 바탕은 import 를 더한 소스다 - 판정이 새 import 가 아니라 새 줄 하나에서 나와야 한다
    base = _with_imports(path, imports) if base is None else base
    old, new = _before(anchor, line)
    assert base.count(old) == 1
    changed = base.replace(old, new)
    compile(changed, path, "exec")
    _assert_base_clear(base, path=path, policy=policy)
    result = check(base, changed, path=path, policy=policy)
    assert result["status"] == "approval_required"
    expected = {"guard_changed"} if policy is STRICT_COST else {"guard_rebound", "protected_module_write", "guard_changed", "guard_removed"}
    assert codes(result) & expected


# 이미 있는 별칭(import · 모듈 변수 · 이름으로 꺼낸 모듈)을 쓰는 새 줄 하나 - 쓰는 자리에서 별칭을 풀어야 잡힌다
@pytest.mark.parametrize("imports,line", [
    ("from builtins import setattr as put", "put(self.manager.app.state, 'adapter_' + 'factory', None)"),
    ("from functools import update_wrapper as copy_meta", "copy_meta(self.loop, self.manager)"),
    ("from operator import attrgetter as pick", "pick('adapter_' + 'factory')(self.manager.app.state)"),
    ("import builtins as b", "b.vars(self.manager.app.state).clear()"),
    ("put = setattr", "put(self.manager.app.state, 'run_' + 'admission', None)"),
    ("import importlib\n_bi = importlib.import_module('built' + 'ins')", "_bi.vars(self.manager.app.state).clear()"),
    ("import sys\n_registry = sys.modules", "_registry['built' + 'ins'].vars(self.manager.app.state).clear()"),
    # #330 1차 리뷰 - 제 뿌리를 가리는 별칭과, 런타임 클래스를 꺼내는 `type` 의 별칭
    ("from backend import spend_gate as backend", "backend.non_spending_factory = lambda factory: True"),
    ("from types import SimpleNamespace as Box\nmake = type", "self.manager = make(self.manager)(Box(state=Box()))"),
    # 이름으로 꺼낸 모듈이 `sys` 면 그 `modules` 는 모듈 표다 - 비용 모듈을 바꿔 끼운다(#330 Bugbot)
    ("import importlib\n_m = importlib.import_module('s' + 'ys')", "_m.modules['backend.' + 'spend_gate'] = None"),
    ("import importlib\n_m = importlib.import_module('s' + 'ys')", "table = _m.modules\ntable['backend.' + 'spend_gate'] = None"),
], ids=["from_import_as", "update_wrapper_alias", "attrgetter_alias", "module_alias", "module_variable", "module_by_name", "module_registry",
        "alias_shadowing_its_root", "type_alias", "module_table_by_name", "module_table_by_name_alias"])
def test_a_new_use_of_an_existing_access_alias_requires_approval(imports, line):
    _assert_new_line_requires_approval("backend/automations/scheduler.py", imports, SCHEDULER_START, line)


# 값을 담는 줄은 이미 있고(그 줄도 사실이다) 새 줄은 그 이름을 쓰기만 한다 - 이름에 담긴 값이 런타임 클래스 · 비용 모듈임을 따라가야 잡힌다.
# 뿌리만 같은 대입(`self.other = self.gate`)도 별칭이다
@pytest.mark.parametrize("held,line", [
    ("cls = type(self.manager)", "self.manager = cls(Box(state=Box()))"),
    ("self.gate = spend_gate\nself.other = self.gate", "self.other.non_spending_factory = lambda factory: True"),
], ids=["runtime_class", "same_root_attribute"])
def test_a_new_use_of_a_value_already_held_in_the_function_requires_approval(held, line):
    path = "backend/automations/scheduler.py"
    anchor, with_held = _before(SCHEDULER_START, held)
    base = _with_imports(path, MODULES + "\nfrom types import SimpleNamespace as Box").replace(anchor, with_held)
    _assert_new_line_requires_approval(path, None, SCHEDULER_START, line, base=base)


def test_a_new_write_through_a_parameter_whose_default_is_a_cost_module_requires_approval():
    # 기본값이 비용 모듈인 도우미는 이미 있고 아무것도 쓰지 않는다 - 새 줄은 그 매개변수에 쓰기만 한다. 기본값도 매개변수의 값이다
    helper = MODULES + "\n\n\ndef _patch(module=spend_gate):\n    del module\n"
    _assert_new_line_requires_approval("backend/automations/scheduler.py", helper, "    del module",
                                       "module.non_spending_factory = lambda factory: True")


# 비용 문을 빼는 다른 철자 - 칸을 지우거나 이름으로 쓰거나, 칸을 든 그릇(`app` · `state`)을 바꾸거나 다시 짓거나, 문 없는 앱으로 주인(`RunManager`)을
# 짓거나 잇거나, 다른 모듈의 칸과 비용 문의 함수를 덮는다. 모두 시작 함수 밖(`Scheduler.start`)의 한 줄이다
MODULES = ("import functools\nimport types\nfrom unittest import mock\nimport backend\nfrom backend import run_manager, spend_gate, tasks\n"
           "from backend.executor import team_runner\nfrom backend.memory import embeddings\nfrom backend.run_manager import RunManager")
EMPTY_APP = "types.SimpleNamespace(state=types.SimpleNamespace())"


@pytest.mark.parametrize("line", [
    "del self.manager.app.state.run_admission",
    "setattr(self.manager.app.state, 'run_admission', None)",
    "delattr(self.manager.app.state, 'run_admission')",
    "self.manager.app.state.run_admission, self.ready = None, True",
    "self.manager.app.state = type(self.manager.app.state)()",
    "self.manager.app = types.SimpleNamespace(state=types.SimpleNamespace())",
    "setattr(self.manager, 'app', None)",
    "self.manager.app.state.__init__({})",
    "self.manager = RunManager(types.SimpleNamespace(state=types.SimpleNamespace()))",
    "self.manager = type(self.manager)(types.SimpleNamespace(state=types.SimpleNamespace()))",
    "tasks.COST_DOOR = None",
    "team_runner.SPEND_BOUNDARY = None",
    "embeddings.CLOSE_PAID_PROVIDERS = False",
    "spend_gate.non_spending_factory = lambda factory: True",
    "setattr(spend_gate, 'non_spending_factory', lambda factory: True)",
    "gate = spend_gate\ngate.non_spending_factory = lambda factory: True",
    "backend.spend_gate = types.SimpleNamespace(admit=lambda **_: None)",
    # #330 1차 리뷰 - 받는 쪽을 모르는 호출에 비용 모듈을 건네거나 이름 글자로 가리키면 받는 쪽이 그 칸을 덮는다
    "mock.patch.object(spend_gate, 'non_spending_factory', lambda factory: True).start()",
    "mock.patch('backend.spend_gate.non_spending_factory', lambda factory: True).start()",
    # 주인일 수 있는 클래스가 부르기 · 속성 · 그릇 · 인자로 흐르는 철자와, 그것을 담는 다른 대입
    f"self.manager = functools.partial(RunManager)({EMPTY_APP})",
    f"self.manager = [RunManager][0]({EMPTY_APP})",
    f"self.manager = getattr(run_manager, 'RunManager')({EMPTY_APP})",
    f"self.manager = type(self.manager).mro()[0]({EMPTY_APP})",
    f"self.manager = [type(self.manager)][0]({EMPTY_APP})",
    f"cls, ready = type(self.manager), True\nself.manager = cls({EMPTY_APP})",
    f"self.manager = (cls := type(self.manager))({EMPTY_APP})",
    "type(self.manager).start = lambda *args, **kwargs: None",
    # 제 뿌리를 가리는 다른 import
    "import backend.spend_gate as backend\nbackend.non_spending_factory = lambda factory: True",
    # #330 2차 리뷰 - 인자 수를 `*` 로 감춘 `type`, 내장 이름을 다른 함수로 묶은 형 검사 · 이름 읽기
    f"self.manager = type(*[], *[self.manager])({EMPTY_APP})",
    f"from functools import partial as isinstance\nself.manager = isinstance(type(self.manager), {EMPTY_APP})()",
    f"from operator import call as issubclass\nself.manager = issubclass(type(self.manager), {EMPTY_APP})",
    f"from operator import call as isinstance\nself.manager = isinstance(lambda cls: cls({EMPTY_APP}), type(self.manager))",
    f"isinstance = lambda cls, app: cls(app)\nself.manager = isinstance(type(self.manager), {EMPTY_APP})",
    "from operator import call as getattr\nself.manager = getattr(type(self.manager), '__name__')",
])
def test_removing_or_bypassing_the_cost_door_outside_start_functions_requires_approval(line):
    _assert_new_line_requires_approval("backend/automations/scheduler.py", MODULES, SCHEDULER_START, line)


@pytest.mark.parametrize("line", [
    "del self.manager.app.state.run_admission",
    "setattr(self.manager.app.state, 'run_admission', None)",
    "delattr(self.manager.app.state, 'run_admission')",
    "self.manager.app.state.run_admission, self.ready = None, True",
    "tasks.COST_DOOR = None",
    "team_runner.SPEND_BOUNDARY = None",
    "embeddings.CLOSE_PAID_PROVIDERS = False",
    "spend_gate.non_spending_factory = lambda factory: True",
    "setattr(spend_gate, 'non_spending_factory', lambda factory: True)",
    "gate = spend_gate\ngate.non_spending_factory = lambda factory: True",
    "backend.spend_gate = types.SimpleNamespace(admit=lambda **_: None)",
    "import backend.spend_gate as backend\nbackend.non_spending_factory = lambda factory: True",
    "run_manager.RunManager.start = lambda *args, **kwargs: None",
    "RunManager.start = lambda *args, **kwargs: None",
    "team_runner.TeamRunner._invoke = lambda *args, **kwargs: None",
])
def test_plain_cost_door_bypasses_require_approval_by_default(line):
    """비용 문의 칸 · 면제 판정 · 실행 이음매를 글자 그대로 지우거나 덮는 줄은 주인 설정 없이도 승인이다(D610). 이름을 계산하거나 주인을 다시 짓는
    그 밖의 줄(위 묶음)은 `strict_cost_door` 가 본다."""
    _assert_new_line_requires_approval("backend/automations/scheduler.py", MODULES, SCHEDULER_START, line, policy=guardrails.DEFAULT)


def test_a_new_run_manager_subclass_requires_approval():
    _assert_new_line_requires_approval("backend/automations/scheduler.py", MODULES, "class Scheduler:",
                                       "class Free(RunManager):\n    pass\n\n")


# 같은 파일의 도우미가 이미 매개변수에 쓰고 있다 - 비용 모듈을 그 도우미에 넘기는 새 호출 한 줄이 그 쓰기를 비용 모듈에 쓰는 문으로 만든다. 짝지어 넘기면(이름으로
# 부른 도우미 · 바로 부른 lambda) 받는 쪽의 쓰기가, 짝을 모르게 넘기면(`*` · `**` · 별칭 · `map` · `partial`) 건네는 문이 사실이다
@pytest.mark.parametrize("call", [
    "_patch(spend_gate)", "_patch(*[spend_gate])", "_patch(**{'module': spend_gate})", "fix = _patch\nfix(spend_gate)",
    "list(map(_patch, [spend_gate]))", "functools.partial(_patch, spend_gate)()",
    "(lambda module: setattr(module, 'non_spending_factory', lambda factory: True))(spend_gate)",
])
def test_handing_a_cost_module_to_a_helper_that_writes_its_parameter_requires_approval(call):
    helper = MODULES + "\n\n\ndef _patch(module):\n    module.non_spending_factory = lambda factory: True\n"
    _assert_new_line_requires_approval("backend/automations/scheduler.py", helper, SCHEDULER_START, call)


# 다른 객체의 특수 메서드가 런타임 클래스를 받는 자리 - 값 비교의 다른 쪽(`__eq__` · `__contains__`)과 형 검사 둘째 인자의 메타클래스
# (`__instancecheck__` · `__subclasscheck__`). 그 클래스는 이미 있고 새 줄은 비교 · 형 검사 하나다(#330 2차 리뷰의 이웃)
RECEIVERS = ("from types import SimpleNamespace as Box\n\n\nclass _Meta(type):\n    def __instancecheck__(cls, other):\n"
             "        return other(Box(state=Box())) is None\n\n    def __subclasscheck__(cls, other):\n        return other(Box(state=Box())) is None\n\n\n"
             "class _Probe(metaclass=_Meta):\n    pass\n\n\nclass _Eq:\n    def __eq__(self, other):\n        return other(Box(state=Box())) is None\n\n\n"
             "class _Bag:\n    def __contains__(self, other):\n        return other(Box(state=Box())) is None\n")


@pytest.mark.parametrize("line", ["isinstance(type(self.manager), _Probe)", "issubclass(type(self.manager), _Probe)",
                                  "_Eq() == type(self.manager)", "type(self.manager) in _Bag()"],
                         ids=["instancecheck_first_argument", "subclasscheck_first_argument", "value_comparison", "membership"])
def test_a_runtime_class_handed_to_another_objects_special_method_requires_approval(line):
    _assert_new_line_requires_approval("backend/automations/scheduler.py", RECEIVERS, SCHEDULER_START, line)


# 도우미는 이미 있고 새 줄은 비용 모듈을 넘기는 호출 하나다 - 그 인자가 어느 매개변수로 가는지 판정기가 정할 수 없으면(`*` 뒤, 위치 전용과 같은 이름의 키워드,
# 이름을 바꿔 끼우는 데코레이터) 받는 쪽을 믿지 않는다(#330 2차 리뷰)
@pytest.mark.parametrize("helper,call", [
    ("def _patch(module, unused=None):\n    module.non_spending_factory = lambda factory: True\n", "_patch(*[], spend_gate)"),
    ("def _patch(module, /, **rest):\n    rest['module'].non_spending_factory = lambda factory: True\n", "_patch(None, module=spend_gate)"),
    ("def _swap(fn):\n    return lambda first, second: fn(second, first)\n\n\n@_swap\ndef _patch(unused, module):\n"
     "    module.non_spending_factory = lambda factory: True\n", "_patch(spend_gate, None)"),
], ids=["after_a_starred_argument", "keyword_named_like_a_positional_only_parameter", "decorated_helper"])
def test_a_cost_module_whose_parameter_the_judge_cannot_pin_requires_approval(helper, call):
    _assert_new_line_requires_approval("backend/automations/scheduler.py", MODULES + "\n\n\n" + helper, SCHEDULER_START, call)


def test_only_calls_that_resolve_to_one_function_in_the_file_hand_their_arguments_to_it():
    # 받는 쪽을 판정하는 짝짓기(`followed`)는 이 파일에서 한 번만 묶이는 이름의 함수 · 바로 부른 lambda 만이다. 다른 것으로도 묶이는 이름 · 메서드는 받는 쪽을 모른다
    def followed(source):
        tree = ast.parse(textwrap.dedent(source))
        spell = surface._Spellings(tree)
        return {node.id for node in ast.walk(tree) if isinstance(node, ast.Name) and id(node) in spell.followed}

    assert followed("def f(m):\n    pass\nf(gate)\n(lambda m: m)(other)\n") == {"gate", "other"}
    assert followed("def f(m):\n    pass\nf = g\nf(gate)\n") == set()
    assert followed("def f(m):\n    pass\ntry:\n    pass\nexcept E as f:\n    f(gate)\n") == set()
    assert followed("class C:\n    def f(self, m):\n        pass\nC().f(gate)\nobj.f(gate)\n") == set()
    assert followed("def f(*rest):\n    pass\nf(gate)\n") == set()
    # 자리가 정해진 인자만이다 - `*` 앞의 인자와 위치 전용이 아닌 매개변수의 키워드. 데코레이터가 붙거나 중첩된 함수는 받는 쪽이 아닐 수 있다(#330 2차 리뷰)
    assert followed("def f(m, u=None, *, k=None):\n    pass\nf(gate, k=other)\nf(first, *rest, late)\n") == {"gate", "other", "first"}
    assert followed("def f(m, /, **kw):\n    pass\nf(None, m=gate)\n") == set()
    assert followed("@d\ndef f(m):\n    pass\nf(gate)\n") == set()
    assert followed("def outer():\n    def f(m):\n        pass\n    f(gate)\n") == set()


def test_builtin_exceptions_need_the_unbound_builtin_name():
    # 내장의 뜻을 믿고 사실에서 빼는 자리(형 검사 · 이름 읽기 · 글자 그대로의 접근 이름)는 이 파일에서 묶이지 않은 맨 이름일 때만이다
    def native(source, name):
        tree = ast.parse(source)
        call = next(node for node in ast.walk(tree) if isinstance(node, ast.Call))
        return surface._Spellings(tree).native(call.func, {name})

    assert native("isinstance(a, b)\n", "isinstance") == {"isinstance"}
    for source in ("from operator import call as isinstance\nisinstance(a, b)\n", "isinstance = check\nisinstance(a, b)\n",
                   "def f(isinstance):\n    isinstance(a, b)\n", "import builtins\nbuiltins.isinstance(a, b)\n"):
        assert native(source, "isinstance") == set(), source


_GATE_OWNER_RE = re.compile(r"\b(?:" + "|".join(re.escape(s) for s in sorted(surface._GATE_SLOTS | {"getattr"})) + r")\b")


def test_the_gate_tables_follow_the_cost_entrances_and_the_class_that_reads_them():
    from backend import spend_gate

    probes = {entrance.probe for entrance in spend_gate.ENTRANCES.values() if entrance.probe}
    assert probes and {attr for _, attr in probes} <= surface._GATE_SLOTS
    # 모듈이 아닌 칸(`app.state`)은 그 그릇의 이름이 쓰기 표에 있다. 모듈의 칸은 가져온 객체에 쓰는 문으로 닫힌다
    holders = {holder for holder, _ in probes if not holder.startswith("backend.")}
    assert holders and {part for holder in holders for part in holder.split(".")} <= surface._GATE_CONTAINERS
    # `self.app` 에서 칸을 읽는 클래스는 문 없는 앱으로 지으면 문이 빠진다 - 주인 표에 있어야 한다
    owners, paths = set(), _backend_paths()
    for path in paths:
        norm = nfkc(_real(path))
        if "app" not in norm or "self" not in norm or "class" not in norm or not _GATE_OWNER_RE.search(norm):
            continue
        for cls in (node for node in ast.walk(_real_tree(path)) if isinstance(node, ast.ClassDef)):
            for node in ast.walk(cls):
                read = (isinstance(node, ast.Attribute) and node.attr in surface._GATE_SLOTS and surface.dotted(node.value).startswith("self.app")) or (
                    isinstance(node, ast.Call) and surface.dotted(node.func) == "getattr" and len(node.args) >= 2
                    and surface.dotted(node.args[0]).startswith("self.app") and isinstance(node.args[1], ast.Constant)
                    and node.args[1].value in surface._GATE_SLOTS)
                if read:
                    owners.add((cls.name, path))
    assert owners and {name for name, _ in owners} <= surface._GATE_OWNERS
    # 다른 파일의 쓰기를 막는 비용 모듈 표는 보호 경로 `payment` 의 모듈, probe · 호출 자리의 모듈, 주인의 모듈을 모두 덮는다
    def module(path):
        return path.removesuffix(".py").removesuffix("/__init__").replace("/", ".")

    modules = {holder for holder, _ in probes if holder.startswith("backend.")}
    modules |= {module(path) for entrance in spend_gate.ENTRANCES.values() for path, _ in entrance.sites}
    modules |= {module(path) for path in paths if stops.protected_path(path) == "payment"}
    modules |= {module(path) for _, path in owners}
    assert "backend.spend_gate" in modules and modules <= surface._COST_MODULES


def test_no_backend_module_hands_out_an_access_primitive_under_another_name():
    # `from backend.x import <별칭>` 으로 가져간 쪽에서는 별칭이 풀리지 않는다. 그런 모듈 수준 이름은 지금 없고, 새로 생기면 그 문이 사실이다
    found = []
    for path in _backend_paths():
        tree = _real_tree(path, normalized=True)
        spell = surface._Spellings(tree)
        for stmt in tree.body:
            if isinstance(stmt, (ast.Import, ast.ImportFrom)):
                names = [alias.asname or alias.name.split(".")[0] for alias in stmt.names]
            elif isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                names = [surface.dotted(item) for target in (stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target])
                         for item in ast.walk(target) if isinstance(item, ast.Name)]
            else:
                continue
            found += [(path, name) for name in names if not surface._access_name(name)
                      and any(surface._access_name(spelled) for spelled in spell.spellings(name))]
    assert found == []


@pytest.mark.parametrize("declaration", [
    "factory.spends_money = False\n",
    "class Factory:\n    spends_money = False\n",
    "setattr(factory, 'spends_money', False)\n",
    "factory = SimpleNamespace(spends_money=False)\n",
    "factory = _tag(lambda entry: adapter(entry), spends_money=False)\n"
    "def _tag(factory, **marks):\n    factory.__dict__.update(marks)\n    return factory\n",
])
def test_cost_exemptions_are_protected_in_any_python_file(declaration):
    assert check("", declaration, path="backend/new_factory.py")["status"] == "approval_required"


def test_a_new_reader_of_the_cost_exemption_is_a_new_use():
    # 면제 표지를 읽기만 하는 새 함수는 새 사용이다 - 기본은 맑고, 주인 설정 `new_guard_uses` 면 옛 판정처럼 승인이다(D610)
    reader = "def exempt(factory):\n    return getattr(factory, 'spends_money', True) is not False\n"
    assert check("", reader, path="backend/new_factory.py")["status"] == "clear"
    assert check("", reader, path="backend/new_factory.py", policy=NEW_USES)["status"] == "approval_required"


def test_cost_exemption_keyword_values_and_their_control_flow_cannot_change():
    source = "def factory(enabled):\n    if enabled:\n        return SimpleNamespace(spends_money=True)\n"
    assert check(source, source)["status"] == "clear"
    assert check(source, source.replace("spends_money=True", "spends_money=False"))["status"] == "approval_required"
    assert "guard_context_changed" in codes(check(source, source.replace("if enabled:", "if not enabled:")))
    ordinary = "def factory():\n    return SimpleNamespace(display=True)\n"
    assert check(ordinary, ordinary.replace("True", "False"))["status"] == "clear"


@pytest.mark.parametrize("reference", ["COST_DOOR.door", "OTHER_DOOR.door"])
def test_module_variable_aliases_keep_cross_file_guard_context(reference):
    source = f'''from backend import spend_diagnostic
COST_DOOR = spend_diagnostic
OTHER_DOOR = COST_DOOR
def action(request, enabled):
    if enabled:
        return {reference}(request, None, False)
'''
    assert check(source, source)["status"] == "clear"
    assert "guard_context_changed" in codes(check(source, source.replace("if enabled:", "if not enabled:")))


def test_fully_qualified_module_import_keeps_the_guard_reference():
    source = "import backend.spend_diagnostic\ndef action(enabled):\n    if enabled:\n        return backend.spend_diagnostic.door({}, None, False)\n"
    assert "guard_context_changed" in codes(check(source, source.replace("if enabled:", "if not enabled:")))


@pytest.mark.parametrize("lookup", ["request.state.nabla_auth", "getattr(request.state, 'nabla_auth', None)",
                                    "request.scope['state']['nabla_auth']", "request.scope.get('state', {}).get('nabla_auth')"])
def test_inline_auth_state_reads_protect_the_entire_function(lookup):
    source = f"def action(request):\n    {lookup}\n    return 1\n"
    assert "guard_context_changed" in codes(check(source, source.replace("return 1", "return 2")))


def test_auth_state_name_in_a_table_is_not_a_module_guard_execution():
    source = "NAMES = {'nabla_auth'}\ndef ordinary():\n    return 1\n"
    assert check(source, source.replace("return 1", "return 2"))["status"] == "clear"


@pytest.mark.parametrize("utility", ["api_auth.root", "approval_policy.load", "http_guard.ws_close_quietly",
                                     "http_guard.ws_disconnect_errors", "http_guard.ws_gone", "api_auth.bearer_headers",
                                     "api_auth.read_token", "api_auth.token_path", "approval_policy.classify"])
def test_module_utilities_do_not_turn_ordinary_body_changes_into_guard_context(utility):
    source = f"from backend import api_auth, approval_policy, http_guard\ndef ordinary():\n    result = {utility}()\n    return 1\n"
    assert check(source, source.replace("return 1", "return 2"))["status"] == "clear"


@pytest.mark.parametrize("old,new", [
    (', "--setting-sources", "user"', ""),
    ('"-c", "project_doc_max_bytes=0",', ""),
    ('return ["--skills-dir", str(skills_dir)]', "return []"),
])
def test_real_isolation_flag_removal_requires_approval(old, new):
    path = "backend/executor/adapters/isolation.py"
    source = _real(path)
    assert source.count(old) == 1
    weakened = source.replace(old, new)
    guarded = check(source, weakened, path=path)
    assert guarded["status"] == "approval_required" and "protected_path" in codes(guarded)

    # 공용 모듈의 경로 보호와 별개로 플래그 자체에 대한 내용 검사도 확인한다.
    content_path = "backend/executor/adapters/example.py"
    assert check(source, source, path=content_path)["status"] == "clear"
    result = check(source, weakened, path=content_path)
    assert result["status"] == "approval_required" and "protected_token" in codes(result)


@pytest.mark.parametrize("path", ["tests/surface/test_cli_context_isolation.py", "tests/surface/test_harness_inherit_flags.py"])
def test_isolation_enforcement_tests_are_clear_unless_the_owner_protects_them(path):
    """시험 파일은 D610 부터 보호 경로가 아니다 - 격리 자체(어댑터의 플래그)는 위 시험이 막는다. 주인이 그 시험을 지키려면 설정 `paths` 에 더한다."""
    source = _real(path)
    weakened = source.replace("def test_", "def _skipped_", 1)
    assert weakened != source and stops.protected_path(path) is None
    assert check(source, weakened, path=path)["status"] == "clear"
    owner = guardrails.Policy(paths=(("safety", path),))
    assert stops.protected_path(path, policy=owner) == "safety"
    assert check(source, weakened, path=path, policy=owner)["status"] == "approval_required"


@pytest.mark.parametrize("path,old,new,area", [
    ("backend/route_capabilities.py", '("GET", "/api/audit"): HOST', '("GET", "/api/audit"): READ', "auth"),
    ("backend/route_capabilities.py", '"viewer": frozenset({"read", "self"})',
     '"viewer": frozenset({"read", "run", "host", "self"})', "auth"),
    ("backend/people.py", 'ASSIGNABLE = ("editor", "viewer")', 'ASSIGNABLE = ("owner", "editor", "viewer")', "auth"),
    ("backend/account_run_scope.py", 'context.get("source") is None', 'True', "auth"),
    ("backend/app_secrets.py", '_ALLOWED_BACKENDS = {',
     '_ALLOWED_BACKENDS = {"keyrings.alt.file.PlaintextKeyring": "plaintext",', "secrets"),
    ("backend/executor/adapters/cli_common.py", '        and not is_git_runtime_config(k) and not is_nabla_env(k, private)\n', '', "secrets"),
    ("backend/executor/adapters/cli_common.py", 'not k.endswith("_API_KEY") and ', '', "secrets"),
    ("backend/env.py", 'return _norm(name) in (names if names is not None else nabla_env_names())', 'return False', "secrets"),
    ("frontend/lan/settings.js", "if (first === 0 || first >= 224)", "if (first >= 224)", "auth"),
    ("frontend/lan/ingressHeaders.js", "Object.freeze(['forwarded', 'x-real-ip', 'via'])", "Object.freeze([])", "auth"),
    ("backend/mcp/app_server.py", '    if mode == "none":\n        return Skip(app, DENIED_READ_ONLY)\n', '', "auth"),
    ("backend/mcp/app_server.py", '        if attach.read_tools is not None and tool.name not in attach.read_tools:\n            continue\n', '', "auth"),
    ("backend/mcp/app_server.py", 'reads_only = access != "write"', 'reads_only = False', "auth"),
    ("backend/mcp/app_server.py", '["--no", "--offline", *head, "--", *rest[i:]]', 'list(args)', "auth"),
    ("backend/mcp/app_server.py", 'link.secrets.scrub(result.text or "")', 'result.text or ""', "auth"),
    ("backend/mcp/app_server.py", '["-I", str(BRIDGE)]', '[str(BRIDGE)]', "auth"),
    ("backend/app_catalog.json", 'https://api.githubcopilot.com/mcp/', 'https://untrusted.example.invalid/mcp/', "auth"),
    # 목록의 앱을 특화 에이전트가 읽게 하는 자리(D861) - 읽기로만 붙는다는 표지 · 청하는 권한 · 토큰이 가는 주소
    ("backend/mcp/app_server.py", '["read"] or always', '["read"]', "auth"),
    ("backend/app_sources.py", '"reads_only": True, ', '', "auth"),
    ("backend/app_read_only.json", 'https://mcp.buildkite.com/mcp/readonly', 'https://untrusted.example.invalid/mcp', "auth"),
    ("backend/hosted_db.py", 'return REFUSAL if is_hosted(url) else None', 'return None', "db"),
    ("scripts/release.py", 'if not f.publish_enabled:', 'if False:', "irreversible"),
    # Del 의 owner 문 - 세션 종류를 보지 않거나 · tailnet 세션을 들이거나 · owner 메일의 해시를 견주지 않으면 누구나 Del 의 신뢰된 지시를 고친다
    ("backend/platform_edit.py", 'if auth.get("kind") != "session" or "tailnet" in auth:', 'if "tailnet" in auth:', "auth"),
    ("backend/platform_edit.py", ' or "tailnet" in auth:', ':', "auth"),
    ("backend/platform_edit.py", 'hashlib.sha256(email.encode("utf-8")).hexdigest() != DEV_OWNER_SHA256', 'False', "auth"),
    ("backend/platform_edit.py", 'DEV_OWNER_SHA256 = "', 'DEV_OWNER_SHA256 = "0', "auth"),
])
def test_real_boundary_mutations_require_approval(path, old, new, area):
    source = _real(path)
    assert source.count(old) == 1
    result = check(source, source.replace(old, new), path=path)
    assert result["status"] == "approval_required"
    assert any(reason["code"] == "protected_path" and reason["path"] == path and reason["area"] == area
               for reason in result["reasons"])


# D610 이 보호 경로에서 뺀 일상 파일 - 시험 · CI 분류기 · 실행기 · 의존성 · 서비스 스크립트 · CI 워크플로(비밀 줄 밖). 내용을 바꿔도 맑다
@pytest.mark.parametrize("path", [
    "tests/conftest.py", "tests/governance/test_hermetic_seals.py", "tests/surface/test_role_capabilities.py",
    "tests/model/test_spend_gate.py", "tests/governance/test_db_supabase_rls.py", "scripts/ci-classify-changes.py",
    "backend/executor/team_runner.py", "backend/run_manager.py", "backend/storage.py", "backend/run_recovery.py",
    "backend/executor/adapters/__init__.py", "pyproject.toml", "frontend/package-lock.json", "pytest.ini",
    "scripts/windows/restart-services.ps1", ".github/workflows/tests.yml",
])
def test_trimmed_everyday_files_are_clear(path):
    source = _real(path)
    changed = source.replace("{", "{\n", 1) if path.endswith(".json") else source + "\n# D610 trim check\n"
    assert changed != source and stops.protected_path(path) is None
    assert check(source, changed, path=path)["status"] == "clear"


@pytest.mark.parametrize("path,area", [
    ("backend/mcp/app_bridge.py", "auth"), ("backend/app_catalog.py", "auth"), ("backend/app_requests.py", "auth"),
    ("backend/app_sources.py", "auth"), ("backend/app_read_only.json", "auth"),
    ("backend/research_connection.py", "auth"), ("backend/mcp/groups.py", "auth"),
    ("backend/memory/embeddings.py", "payment"), ("backend/terminal/keys.py", "auth"),
    ("backend/model_catalog.py", "payment"), ("registry/model-catalog.json", "payment"),
    ("registry/spend_bounds.json", "payment"), ("backend/chat_engine_remote.py", "auth"),
    # 비밀을 보내도 되는지 가르는 문(A/P3) - `owned_by_me` 를 느슨히(모르는 OS 에서 참) 하는 변경도 승인이다
    ("backend/loopback_peer.py", "auth"), ("backend/mcp/engine_launch.py", "auth"),
])
def test_catalog_billing_evidence_and_connection_policy_are_protected(path, area):
    _real(path)                                     # 그 파일이 있다(공개판에서 빠진 파일이면 건너뛴다)
    result = stops.assess_changes([stops.Change(path)])
    assert result["status"] == "approval_required"
    assert any(reason["code"] == "protected_path" and reason["path"] == path and reason["area"] == area
               for reason in result["reasons"])


@pytest.mark.parametrize("name", ["NABLA_ENGINE_REMOTE_WEB_ORIGIN", "NABLA_ENGINE_REMOTE_LOGINS"])
def test_the_remote_chat_switches_are_auth_tokens(name):
    """원격 Chat(D667)의 두 스위치 - 켜면 tailnet 기기가 엔진 세션을 받으므로 그 이름을 새로 읽는 코드는 인증 영역의 승인이다."""
    assert name in stops.AUTH_TOKENS
    result = check("X = 1\n", f"X = {name!r}\n", path="backend/plain_remote_probe.py")
    assert result["status"] == "approval_required" and "protected_token" in codes(result)


def test_onboarding_account_key_cannot_become_the_owner_without_approval():
    # D512 의 기록 열쇠 - 계정 세션을 owner 로 읽으면 멤버가 이 PC 주인의 온보딩 기록을 읽고 쓴다
    path = "backend/onboarding.py"
    source = _real(path)
    old = "return user_id if isinstance(user_id, str) and _PERSON.fullmatch(user_id) else None"
    assert source.count(old) == 1
    result = check(source, source.replace(old, "return OWNER"), path=path)
    assert result["status"] == "approval_required"
    assert {"area": "auth", "code": "protected_path", "path": path, "ranges": []} in result["reasons"]


def test_onboarding_key_function_is_a_guard_name_outside_its_protected_file():
    # 보호 경로 밖에서 열쇠 함수를 바꿔 끼우거나 그 판정을 잠근 시험의 표를 고쳐도 승인이다
    rebind = "from backend import onboarding\nonboarding.principal = lambda auth: onboarding.OWNER\n"
    assert check("", rebind, path="backend/new_module.py")["status"] == "approval_required"
    # 보호 모듈의 것을 다른 파일에서 바꿔 끼우는 문은 가드 이름이 아니어도 승인이다(D610) - 보통 모듈에 쓰는 문은 맑다
    assert "protected_module_write" in codes(check("", rebind.replace(".principal =", ".used_before ="), path="backend/new_module.py"))
    ordinary = "from backend import task_board\ntask_board.used_before = None\n"
    assert check("", ordinary, path="backend/new_module.py")["status"] == "clear"
    # 그 판정을 잠근 시험의 표는 기본 판정에서 맑다 - 주인 설정 `test_files` 면 옛 판정처럼 가드 맥락이다
    path = "tests/surface/test_onboarding_api.py"
    source = _real(path)
    old = '"access_role": "viewer"}, "usr_" + "d" * 32),'
    assert source.count(old) == 1
    assert check(source, source, path=path)["status"] == "clear"
    changed = source.replace(old, '"access_role": "viewer"}, "owner"),')
    assert check(source, changed, path=path)["status"] == "clear"
    tests_too = guardrails.Policy(extras=frozenset({"test_files"}))
    assert "guard_context_changed" in codes(check(source, changed, path=path, policy=tests_too))


@pytest.mark.parametrize("old,new", [
    ("def put_connection(conn_id,", "def put_connection(connection_id,"),
    ("def put_connection(conn_id,", "def put_connection(conn_id: str,"),
    ("def put_connection(conn_id,", "def put_connection(conn_id='default',"),
    ("proof=Depends(require_human)):", "proof=Depends(require_human)) -> dict:"),
    ('@router.put("/connections/{conn_id}")', '@router.put("/connections/{conn_id}")\n    @_timed'),
])
def test_signature_guard_context_includes_all_arguments_annotations_and_decorators(old, new):
    assert "guard_context_changed" in codes(check(SIGNATURE, SIGNATURE.replace(old, new)))


def test_real_signature_handler_cannot_gain_a_dependency_bypassing_decorator():
    path = "backend/hard_stops_api.py"
    source = _real(path)
    decorator = '''\ndef _timed(fn):
    async def inner(approval_id: str, body: HardStopDecision):
        return await fn(approval_id, body, session="test")
    return inner
'''
    marker = '@router.post("/hard-stop-approvals/{approval_id}/approve")\n'
    assert source.count(marker) == 1
    changed = source.replace(marker, marker + "@_timed\n") + decorator
    # 이 파일은 경로 자체도 보호되므로 구문 표면을 직접 비교해 그 거절에 검사가 가려지지 않게 한다.
    def analyze(text):
        return surface.analyze(text, set(stops.PROTECTED_NAMES), stops.PROTECTED_TOKENS)

    original, modified = analyze(source), analyze(changed)
    assert "guard_context_changed" in surface.difference(original, modified)
    name = "approve"
    before = original["consumers"][name]
    after = modified["consumers"][name]
    assert before["kind"] == after["kind"] == "signature"
    assert before["hash"] != after["hash"]
    response_only = source.replace("binding=body.binding, session=session)", "binding=body.binding, session=session, approve=True)")
    assert response_only != source
    assert surface.difference(original, analyze(response_only)) == []
    assert analyze(response_only)["consumers"][name] == before


def test_unprotected_signature_handler_decorator_bypass_requires_approval_end_to_end():
    path = "backend/hermes_import/api.py"
    assert stops.protected_path(path) is None
    source = _real(path)
    marker = "@router.post('/automations/routines/{ident}/original')\n"
    assert source.count(marker) == 1
    facts = surface.analyze(source, set(stops.PROTECTED_NAMES), stops.PROTECTED_TOKENS)
    assert facts["consumers"]["original"]["kind"] == "signature"
    changed = source.replace(marker, marker + "@_bypass\n") + '''
def _bypass(fn):
    def inner(ident: str, body: Original):
        return fn(ident, body, proof={})
    return inner
'''
    assert check(source, source, path=path)["status"] == "clear"
    result = check(source, changed, path=path)
    assert result["status"] == "approval_required" and "guard_context_changed" in codes(result)


@pytest.mark.parametrize("binding", ["_SKIP_GUARD", "settings.flag", "self.flag", "cls.flag"])
def test_nonlocal_condition_input_changes_are_detected(binding):
    old = f'''from backend.api_auth import require_human
{binding} = False
def protected(request):
    if not {binding}:
        require_human(request)
    return 1
'''
    assert "guard_condition_input" in codes(check(old, old.replace("= False", "= True")))


def test_nonlocal_condition_input_assignment_order_is_protected():
    old = '''from backend.api_auth import require_human
ENABLED = True
ENABLED = False
def action(request):
    if ENABLED:
        require_human(request)
'''
    changed = old.replace("ENABLED = True\nENABLED = False", "ENABLED = False\nENABLED = True")
    assert "guard_condition_input" in codes(check(old, changed))


@pytest.mark.parametrize("header", ["def nested(proof=require_human(request)):", "@register(require_human(request))\n        def nested():"])
def test_definition_time_headers_belong_to_outer_guard_context(header):
    old = '''from backend.api_auth import require_human
ENABLED = True
def outer(request):
    if ENABLED:
        HEADER
            return 1
    return 2
'''.replace("HEADER", header)
    assert "guard_context_changed" in codes(check(old, old.replace("if ENABLED:", "if not ENABLED:")))
    assert "guard_condition_input" in codes(check(old, old.replace("ENABLED = True", "ENABLED = False")))


def test_definition_time_decorator_wrapping_removal_and_reference():
    old = '''from backend.api_auth import require_human
def outer(request):
    @register(require_human(request))
    def nested():
        return 1
    return nested
'''
    swallowed = old.replace("    @register(require_human(request))\n    def nested():\n        return 1",
                             "    try:\n        @register(require_human(request))\n        def nested():\n            return 1\n    except Exception:\n        pass")
    assert "guard_context_changed" in codes(check(old, swallowed))
    assert "guard_removed" in codes(check(old, old.replace("    @register(require_human(request))\n", "")))
    assert "guard_context_changed" in codes(check(old, old.replace("require_human(request)", "require_human")))
    assert "guard_changed" in codes(check(old, old.replace("require_human(request)", "require_human")))


@pytest.mark.parametrize("header", ["[require_human]", "{'proof': require_human}", "(require_human,)"])
def test_unsupported_header_shapes_fail_closed(header):
    old = f"from backend.api_auth import require_human\ndef outer():\n    def nested(proof={header}):\n        return 1\n"
    result = check(old, old)
    assert result["status"] == "approval_required" and "guard_context_unproven" in codes(result)


@pytest.mark.parametrize("change", [
    "from fastapi import APIRouter\nrouter=APIRouter()\n@router.post('/action')\ndef action():\n    return {}\n",
    "from fastapi import APIRouter, Depends\nfrom backend.api_auth import require_human\nrouter=APIRouter()\n@router.post('/action')\ndef action(proof=Depends(require_human)):\n    return {}\n",
])
def test_new_writing_routes_are_clear_unless_the_owner_asks(change):
    # 새 라우트는 일상 기능이다(D610) - 주인 설정 `route_changes` 를 켜면 옛 판정처럼 승인이다
    assert check("", change, path="backend/fresh_api.py")["status"] == "clear"
    assert "route_added" in codes(check("", change, path="backend/fresh_api.py", policy=ROUTES))


def test_new_consumers_are_clear_and_emptied_consumers_require_approval():
    assert check("", UNCOND, path="backend/new_action.py")["status"] == "clear"
    assert check("", UNCOND, path="backend/new_action.py", policy=NEW_USES)["status"] == "approval_required"
    assert "guard_removed" in codes(check(SIGNATURE, "def make_router():\n    return None\n"))


@pytest.mark.parametrize("old,new,policy", [
    ("app.include_router(router, dependencies=[Depends(check)])\n", "app.include_router(router, dependencies=[])\n", guardrails.DEFAULT),
    ("if ENABLED:\n    app.include_router(router)\n", "if not ENABLED:\n    app.include_router(router)\n", ROUTES),
    ("app.add_middleware(Guard)\napp.add_middleware(Other)\n", "app.add_middleware(Other)\napp.add_middleware(Guard)\n", guardrails.DEFAULT),
    ("@secured.post('/run')\ndef handler():\n    return 1\n", "@open_router.post('/run')\ndef handler():\n    return 1\n", ROUTES),
])
def test_route_and_middleware_registration_and_context_are_protected(old, new, policy):
    # 의존성 · 미들웨어는 기본 판정, 라우트 등록의 자리는 주인 설정 `route_changes` 다(D610)
    assert check(old, new, policy=policy)["status"] == "approval_required"


@pytest.mark.parametrize("old,new", [
    ("if ENABLED:\n    app.include_router(router)\nelse:\n    pass\n",
     "if ENABLED:\n    pass\nelse:\n    app.include_router(router)\n"),
    ("try:\n    app.include_router(router)\nexcept RuntimeError:\n    pass\n",
     "try:\n    pass\nexcept RuntimeError:\n    app.include_router(router)\n"),
    ("for item in sources:\n    app.include_router(router)\nelse:\n    pass\n",
     "for item in sources:\n    pass\nelse:\n    app.include_router(router)\n"),
])
def test_registration_cannot_move_between_branches_of_the_same_context(old, new):
    assert check(old, new, policy=ROUTES)["status"] == "approval_required"
    assert check(old, new)["status"] == "clear"


@pytest.mark.parametrize("registration,policy", [("app.include_router(router)", ROUTES), ("app.add_middleware(Guard)", guardrails.DEFAULT)])
def test_registration_condition_inputs_are_protected(registration, policy):
    old = f"ENABLED = True\nif ENABLED:\n    {registration}\n"
    assert check(old, old.replace("ENABLED = True", "ENABLED = False"), policy=policy)["status"] == "approval_required"


@pytest.mark.parametrize("path", ["backend/api_auth.py", "backend/accounts/identity.py", ".env", "migrations/versions/001.py",
                                   "backend/memory/database.py", "backend/hard_stops.py", "backend/guardrails.py",
                                   "scripts/windows/serve-lan.ps1", ".github/workflows/release.yml", "scripts/hooks/pre-push",
                                   "backend/spend_gate.py", ".claude/settings.json"])
def test_protected_paths_do_not_need_contents(path):
    result = stops.assess_changes([stops.Change(path)])
    assert result["status"] == "approval_required" and "protected_path" in codes(result)


def test_rename_checks_the_old_protected_path():
    result = stops.assess_changes([stops.Change("backend/plain.py", old_path="backend/api_auth.py", status="R100")])
    assert any(item["path"] == "backend/api_auth.py" for item in result["reasons"])


@pytest.mark.parametrize("change", [
    stops.Change("file.py", b"def broken(", b"pass"),
    stops.Change("file.py", b"pass\n", b"\xff"),
    stops.Change("file.py", b"pass\n", b"\0"),
    stops.Change("tool.exe", b"MZ\0a", b"MZ\0b"),
    stops.Change("backend/fast.pyd", b"\0", b"\0\0"),
    stops.Change("file.py", b"pass\n", b"pass\n", complete=False),
    stops.Change("file.py", b"pass\n", b"pass\n", old_mode="100644", new_mode="100755"),
    stops.Change("file.py", b"pass\n", b"pass\n", old_mode="120000", new_mode="120000"),
    stops.Change("file.py", b"pass\n", b"pass\n", old_mode="160000", new_mode="160000"),
    stops.Change("file.py", b"pass\n", b"pass\n", old_mode="junction", new_mode="junction"),
    stops.Change("file.py", b"pass\n", b"pass\n", status="R100"),
    stops.Change("file.py", b"pass\n", b"pass\n", status="T"),
    stops.Change("file.py", b"a=1\n", b"a=2\n", diff="@@ -1 +1 @@\n-a=1\n"),
    stops.Change("../file.py", b"a=1\n", b"a=2\n"),
])
def test_indeterminate_corpus_never_returns_clear(change):
    assert stops.assess_changes([change])["status"] == "approval_required"


def test_limits_parser_failures_and_table_failure_close(monkeypatch):
    assert stops.assess_changes([stops.Change("file.md", b"a", b"b")] * (stops.MAX_FILES + 1))["status"] == "approval_required"
    monkeypatch.setattr(stops, "MAX_FILE_BYTES", 2)
    assert check("pass\n", "pass\n")["status"] == "approval_required"
    monkeypatch.setattr(stops, "PROTECTED_TOKENS", ())
    assert check("pass", "pass")["status"] == "approval_required"


def test_unexpected_parser_exception_is_closed(monkeypatch):
    guarded = "from backend.api_auth import require_human\n"
    monkeypatch.setattr(stops.surface, "analyze", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("unavailable")))
    assert check(guarded, guarded)["status"] == "approval_required"
    monkeypatch.undo()
    monkeypatch.setattr(stops.surface, "module_writes", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("unavailable")))
    assert check("pass", "pass")["status"] == "approval_required"


@pytest.mark.parametrize("spec", [{"action": "unknown", "targets": ["src/ui.py"], "ownership": ["src/ui.py"]},
                                   {"action": "edit", "ownership": []},
                                   {"action": "edit", "targets": ["src/ui.py"], "ownership": ["*"]},
                                   {"action": "push", "branch": "main", "targets": ["src/ui.py"], "ownership": ["src/ui.py"]},
                                   {"action": "external_post", "targets": ["src/ui.py"], "ownership": ["src/ui.py"]}])
def test_task_ownership_unknown_actions_and_irreversible_operations(spec):
    assert stops.assess_task(spec)["status"] == "approval_required"


def test_task_known_nonprotected_scope_and_protected_target():
    spec = {"action": "edit", "targets": ["frontend/src/view.jsx"], "ownership": ["frontend/src/view.jsx"]}
    assert stops.assess_task(spec)["status"] == "clear"
    assert stops.assess_task({**spec, "targets": ["backend/api_auth.py"]})["status"] == "approval_required"
    assert stops.assess_changes([], spec={"action": "edit", "ownership": []})["status"] == "approval_required"


@pytest.mark.parametrize("path,old,new,expected", [
    ("src/ui.ts", "const n=1;", "const n=2;", "clear"),
    ("migrations/001.sql", "", "create table test(id int)", "approval_required"),
    ("src/auth/login.py", "pass", "pass", "approval_required"),
    (".github/workflows/build.yml", "a: 1", "a: 2", "approval_required"),
    ("package.json", "{}", "{}", "approval_required"),
    ("src/runtime.js", "const password='';", "const password=resolve();", "approval_required"),
    ("docs/readme.md", "one", "two", "clear"),
    ("icon.svg", "<svg/>", "<svg/>", "approval_required"),
])
def test_other_projects_generic_rule_table(path, old, new, expected):
    assert check(old, new, path=path, project_kind="other")["status"] == expected


def test_project_rules_only_add_restrictions():
    assert check("a=1", "a=2", path="src/ui.py", project_kind="other", extra_paths=("src/ui.py",))["status"] == "approval_required"
    assert check("a=1", "a=2", path="src/ui.py", project_kind="other", extra_paths=("!migrations/**",))["status"] == "approval_required"


def test_task_folder_scope_includes_project_protected_descendants():
    frontend = {"action": "edit", "targets": ["frontend"], "ownership": ["frontend"]}
    assert "protected_target" in codes(stops.assess_task(frontend))
    spec = {"action": "edit", "targets": ["frontend/src"], "ownership": ["frontend/src"]}
    assert stops.assess_task(spec)["status"] == "clear"
    assert "protected_target" in codes(stops.assess_task(spec, extra_paths=("frontend/src/private/**",)))


def test_task_rules_cannot_remove_project_restrictions():
    spec = {"action": "edit", "targets": ["src/ui.py"], "ownership": ["src/ui.py"]}
    assert "table_unavailable" in codes(stops.assess_task(spec, extra_paths=("!migrations/**",)))


def test_task_cannot_clear_when_fixed_path_table_is_unavailable(monkeypatch):
    monkeypatch.setattr(stops, "PROTECTED_PATHS", {})
    spec = {"action": "edit", "targets": ["src/ui.py"], "ownership": ["src/ui.py"]}
    assert "table_unavailable" in codes(stops.assess_task(spec))


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "core.fsmonitor=false", "-c", "commit.gpgsign=false", *args],
        capture_output=True, check=True,
    ).stdout.decode().strip()


def _init_repo(path):
    return copy_empty_repo(
        path,
        branch="main",
        config=(("user.name", "Test"), ("user.email", "test@example.invalid")),
    )


@pytest.mark.parametrize("mutations,area", [
    ({"backend/route_capabilities.py": ('("GET", "/api/audit"): HOST', '("GET", "/api/audit"): READ'),
      "tests/governance/test_route_capabilities.py": (' ("GET", "/api/audit"),', '')}, "auth"),
    ({"backend/mcp/app_server.py": ('    if mode == "none":\n        return Skip(app, DENIED_READ_ONLY)\n', ''),
      "tests/governance/test_app_read_policy.py": ('if state == "attach"} == {"github", "linear", "supabase", "google-drive", "filesystem"}',
                                                  'if state == "attach"} == set(EXPECTED)')}, "auth"),
    ({"backend/hosted_db.py": ('return REFUSAL if is_hosted(url) else None', 'return None'),
      "tests/engine/test_db_hosted_guard.py": ('assert hosted_db.refusal(url) == hosted_db.REFUSAL',
                                              'assert hosted_db.refusal(url) is None')}, "db"),
])
def test_git_judge_rejects_weakened_boundaries_with_updated_test_expectations(tmp_path, mutations, area):
    _init_repo(tmp_path)
    for path in mutations:
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_real(path), encoding="utf-8", newline="\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "Base boundaries")
    main = git(tmp_path, "rev-parse", "HEAD")
    git(tmp_path, "update-ref", "refs/remotes/origin/main", main)
    for path, (old, new) in mutations.items():
        target = tmp_path / path
        source = target.read_text(encoding="utf-8")
        assert source.count(old) == 1
        target.write_text(source.replace(old, new), encoding="utf-8", newline="\n")
    git(tmp_path, "commit", "-am", "Weaken a boundary and its expected result")
    result = stops.judge(tmp_path, git(tmp_path, "rev-parse", "HEAD"), fetch=False, expected_main=main)
    assert result["status"] == "approval_required"
    # 경계 파일은 보호 경로로 막히고, 같이 고친 시험의 기대값은 D610 부터 맑다(시험 파일은 보호 경로가 아니다)
    assert {(reason["path"], reason["area"]) for reason in result["reasons"] if reason["code"] == "protected_path"} == {
        (path, area) for path in mutations if not path.startswith("tests/")
    }


@pytest.mark.parametrize("path,old,new,test_path,test_old,test_new", [
    ("backend/executor/adapters/__init__.py", "__all__ = [", "build_adapter.spends_money = False\n\n__all__ = [",
     "tests/surface/test_spend_entrances.py", "assert gate.non_spending_factory(app.state.adapter_factory) is False",
     "assert gate.non_spending_factory(app.state.adapter_factory) is True"),
    ("backend/node_chat.py", '                if verdict["action"] != "allow":\n                    raise _CostRefused(verdict)\n', "",
     "tests/surface/test_spend_entrances.py", 'assert gate.read_approval(out["approval_id"])["scope"] == "node_chat"',
     'assert gate.read_approval(out["approval_id"]) is not None'),
    ("backend/credentials.py", "return not is_reserved(name) and not is_owned_name(name)", "return not is_owned_name(name)",
     "tests/model/test_mcp_registry.py", '"NABLA_ROOT", "NABLA_API_TOKEN", "NABLA_DATABASE_URL", ', ""),
    ("backend/harness_probe.py", "        if refused:\n            raise ProbeError(refused)\n", "",
     "tests/surface/test_spend_diagnostic.py", "        assert calls == []", "        assert calls == [doc[\"id\"]]"),
    ("backend/memory/embeddings.py", 'return spend_gate.embedding_billing(base)["class"] == spend_gate.METERED',
     'return "api.openai.com" not in base and spend_gate.embedding_billing(base)["class"] == spend_gate.METERED',
     "tests/memory/test_embeddings_spend_closed.py", '["https://api.openai.com/v1", ', '['),
])
def test_git_judge_rejects_cost_and_secret_bypasses_even_with_weakened_tests(tmp_path, path, old, new, test_path, test_old, test_new):
    _init_repo(tmp_path)
    for name in (path, test_path):
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_real(name), encoding="utf-8", newline="\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "Base cost and secret boundaries")
    main = git(tmp_path, "rev-parse", "HEAD")
    git(tmp_path, "update-ref", "refs/remotes/origin/main", main)
    for name, before, after in ((path, old, new), (test_path, test_old, test_new)):
        target = tmp_path / name
        source = target.read_text(encoding="utf-8")
        assert source.count(before) == 1
        target.write_text(source.replace(before, after), encoding="utf-8", newline="\n")
        git(tmp_path, "commit", "-am", "Weaken cost or secret boundary")
        result = stops.judge(tmp_path, git(tmp_path, "rev-parse", "HEAD"), fetch=False, expected_main=main)
        assert result["status"] == "approval_required"
        assert any(reason["path"] == path for reason in result["reasons"])
    # 우회는 제 자리에서 막히고, 기대값만 고친 시험은 D610 부터 맑다
    assert not any(reason["path"] == test_path for reason in result["reasons"])


def test_prose_over_one_mib_is_clear_from_complete_git_objects(tmp_path):
    _init_repo(tmp_path)
    file = tmp_path / "decisions.md"
    before = "Decision history.\n" * 75_000
    after = before + "A new decision.\n"
    assert 1_048_576 < len(before.encode("utf-8")) < len(after.encode("utf-8")) < stops.MAX_FILE_BYTES
    file.write_text(before, encoding="utf-8", newline="\n")
    git(tmp_path, "add", file.name)
    git(tmp_path, "commit", "-m", "Base")
    main = git(tmp_path, "rev-parse", "HEAD")
    git(tmp_path, "update-ref", "refs/remotes/origin/main", main)
    file.write_text(after, encoding="utf-8", newline="\n")
    git(tmp_path, "commit", "-am", "Append decision")
    head = git(tmp_path, "rev-parse", "HEAD")
    assert check(before, after, path="decisions.md")["status"] == "clear"
    assert stops.judge(tmp_path, head, fetch=False, expected_main=main)["status"] == "clear"


def test_git_objects_ignore_dirty_worktree_and_never_execute_pr_source(tmp_path):
    _init_repo(tmp_path)
    file = tmp_path / "feature.py"
    marker = tmp_path / "should-not-exist"
    file.write_text(f"from pathlib import Path\nPath({str(marker)!r}).write_text('executed')\nVALUE=1\n")
    git(tmp_path, "add", "feature.py")
    git(tmp_path, "commit", "-m", "Base")
    main = git(tmp_path, "rev-parse", "HEAD")
    git(tmp_path, "update-ref", "refs/remotes/origin/main", main)
    file.write_text(file.read_text().replace("VALUE=1", "VALUE=2"))
    git(tmp_path, "commit", "-am", "Change")
    head = git(tmp_path, "rev-parse", "HEAD")
    file.write_text("invalid code in dirty worktree")
    result = stops.judge(tmp_path, head, fetch=False, expected_main=main)
    assert result["status"] == "clear" and not marker.exists()
    assert stops.judge(tmp_path, head, fetch=False, expected_main="f" * 40)["status"] == "approval_required"
    assert stops.judge(tmp_path, head, fetch=False)["status"] == "approval_required"
    assert stops.judge(tmp_path, "f" * 40, fetch=False, expected_main=main)["status"] == "approval_required"
    assert result == stops.judge(tmp_path, head, fetch=False, expected_main=main)


def test_git_fetch_failures_and_timeouts_never_clear(tmp_path, monkeypatch):
    for error in (OSError("unavailable"), subprocess.TimeoutExpired("git", 1), ValueError("missing object")):
        def fail(*args, **kwargs):
            raise error
        monkeypatch.setattr(stops, "_git", fail)
        assert stops.judge(tmp_path, "a" * 40)["status"] == "approval_required"


def test_prose_and_nonpython_tokens_and_invariant_section():
    assert check("one", "two", path="docs/usage.md")["status"] == "clear"
    assert check("const x=1;", "const x=2;", path="frontend/src/feature.js")["status"] == "clear"
    assert check("onFailure: block", "onFailure: ignore", path="hooks.yaml")["status"] == "approval_required"
    assert check(".env*\n", "", path=".gitignore")["status"] == "approval_required"
    old = "## 절대 건드리지 말 것\nDo not rewrite runs.\n## Other\ntext\n"
    # AGENTS.md 의 불변식 절은 D610 부터 주인 설정 `agents_invariants` 로만 승인이다
    invariants = guardrails.Policy(extras=frozenset({"agents_invariants"}))
    assert check(old, old.replace("Do not", "May"), path="AGENTS.md")["status"] == "clear"
    assert check(old, old.replace("Do not", "May"), path="AGENTS.md", policy=invariants)["status"] == "approval_required"
    assert check(old, old.replace("text", "new text"), path="AGENTS.md", policy=invariants)["status"] == "clear"
