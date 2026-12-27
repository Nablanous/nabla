"""주인 가드레일 설정(D610)과 축소한 판정의 필수 경우. 기본은 필수 규칙만이고, 설정은 승인 사유를 더하기만 한다."""
from __future__ import annotations

import json
import textwrap

import pytest

from _paths import REPO_ROOT
from backend import guardrails
from backend import hard_stops as stops


def check(path, before, after, **kwargs):
    before = before if isinstance(before, bytes) else textwrap.dedent(before).encode("utf-8")
    after = after if isinstance(after, bytes) else textwrap.dedent(after).encode("utf-8")
    return stops.assess_changes([stops.Change(path, before, after)], **kwargs)


def codes(result):
    return {(item["area"], item["code"]) for item in result["reasons"]}


@pytest.fixture
def owner_root(tmp_path, monkeypatch):
    """이 PC 의 데이터 뿌리 - 판정은 이 뿌리의 `config/guardrails.json` 을 판정할 때마다 읽는다."""
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    (tmp_path / "config").mkdir()
    return tmp_path / "config" / guardrails.FILE_NAME


def write(target, doc):
    target.write_text(json.dumps(doc), encoding="utf-8")


# --- 설정 파일 ---

def test_missing_file_means_the_essential_rules_only(owner_root):
    assert not owner_root.exists()
    assert guardrails.current() == guardrails.DEFAULT
    assert guardrails.describe(guardrails.current())["extra"] == {key: False for key in guardrails.EXTRAS}


def test_full_config_parses_into_additions(owner_root):
    write(owner_root, {"schema": 1, "note": "mine", "extra": {"dependency_files": True, "binary_files": False},
                       "paths": ["backend/executor/team_runner.py", {"pattern": "docs/legal/**", "area": "safety", "why": "legal"}],
                       "names": [{"name": "backend.run_manager.RunManager", "area": "payment"}],
                       "tokens": ["STRIPE_"], "actions": ["push", "commit"], "branches": ["dev", "release/*"]})
    policy = guardrails.current()
    assert policy.error is None and policy.extras == {"dependency_files"}
    assert policy.paths == (("custom", "backend/executor/team_runner.py"), ("safety", "docs/legal/**"))
    assert policy.names == (("payment", "backend.run_manager.RunManager"),)
    assert policy.tokens == (("custom", "STRIPE_"),) and policy.actions == {"push", "commit"}
    assert policy.branches == ("dev", "release/*")


@pytest.mark.parametrize("doc", [
    {"schema": 2},
    {"schema": True},
    {"schema": 1, "disable": ["auth"]},
    {"schema": 1, "extra": {"everything": True}},
    {"schema": 1, "extra": {"binary_files": "yes"}},
    {"schema": 1, "paths": [{"pattern": "a.py", "area": "nowhere"}]},
    {"schema": 1, "paths": ["!backend/api_auth.py"]},
    {"schema": 1, "paths": ["/etc/passwd"]},
    {"schema": 1, "paths": ["backend\\api_auth.py"]},
    {"schema": 1, "paths": ["../outside.py"]},
    {"schema": 1, "paths": [{"glob": "a.py"}]},
    {"schema": 1, "names": ["not a name"]},
    {"schema": 1, "tokens": ["x"]},
    {"schema": 1, "actions": ["merge"]},
    {"schema": 1, "branches": ["../main"]},
    {"schema": 1, "branches": ["HEAD"]},
    {"schema": 1, "paths": "backend/*.py"},
    {"schema": 1, "note": 3},
    [],
])
def test_unknown_keys_and_values_are_refused(owner_root, doc):
    write(owner_root, doc)
    policy = guardrails.current()
    assert policy.error and policy.source == str(owner_root)
    assert guardrails.describe(policy)["valid"] is False


def test_unreadable_files_are_refused(owner_root):
    owner_root.write_bytes(b"\xff\xfe not json")
    assert guardrails.current().error
    owner_root.write_text("{" + " " * guardrails.MAX_BYTES + "}", encoding="utf-8")
    assert "larger" in guardrails.current().error
    owner_root.unlink()
    owner_root.mkdir()
    assert "regular file" in guardrails.current().error


def test_a_broken_config_makes_every_judgment_require_approval(owner_root):
    """주인이 더한 가드레일이 조용히 빠지지 않게, 틀린 설정은 모든 판정을 승인으로 보낸다(맑은 변경도)."""
    write(owner_root, {"schema": 1, "extra": {"typo": True}})
    expected = ("custom", "guardrail_config_invalid")
    assert expected in codes(check("frontend/src/view.jsx", "const a = 1;\n", "const a = 2;\n"))
    spec = {"action": "edit", "targets": ["frontend/src/view.jsx"], "ownership": ["frontend/src/view.jsx"]}
    assert expected in codes(stops.assess_task(spec))
    owner_root.unlink()
    assert check("frontend/src/view.jsx", "const a = 1;\n", "const a = 2;\n")["status"] == "clear"


def test_the_config_only_adds_restrictions(owner_root):
    # 필수 규칙을 끄는 키는 없다 - 그런 키는 설정 전체를 틀린 것으로 만들어 오히려 모두 승인이다
    write(owner_root, {"schema": 1, "paths": ["frontend/src/**"]})
    assert check("backend/api_auth.py", "a = 1\n", "a = 2\n")["status"] == "approval_required"
    assert ("custom", "protected_path") in codes(check("frontend/src/view.jsx", "const a = 1;\n", "const a = 2;\n"))
    assert check("frontend/lib/view.jsx", "const a = 1;\n", "const a = 2;\n")["status"] == "clear"


def test_configured_names_tokens_actions_and_branches(owner_root):
    write(owner_root, {"schema": 1, "names": [{"name": "backend.billing_hooks.charge", "area": "payment"}],
                       "tokens": [{"token": "STRIPE_SECRET", "area": "secrets"}], "actions": ["push"], "branches": ["dev", "release/*"]})
    before = "from backend import billing_hooks\ndef pay(cart):\n    billing_hooks.charge(cart)\n    return cart\n"
    assert ("payment", "guard_removed") in codes(check("backend/shop.py", before, "def pay(cart):\n    return cart\n"))
    assert ("secrets", "protected_token") in codes(check("frontend/src/pay.js", "", "const key = 'STRIPE_SECRET';\n"))
    assert ("custom", "configured_action") in codes(stops.assess_task({"action": "push", "branch": "feature/x",
                                                                        "targets": ["src"], "ownership": ["src"]}))
    for branch in ("dev", "release/1.0", "refs/heads/dev"):
        result = stops.assess_task({"action": "push", "branch": branch, "targets": ["src"], "ownership": ["src"]})
        assert ("irreversible", "protected_push") in codes(result), branch


def test_extra_switches_restore_the_removed_guardrails(owner_root):
    write(owner_root, {"schema": 1, "extra": {key: True for key in guardrails.EXTRAS}})
    policy = guardrails.current()
    assert policy.extras == set(guardrails.EXTRAS)
    assert stops.protected_path("pyproject.toml", policy=policy) == "safety"
    assert check("docs/x.png", b"\x89PNG\0a", b"\x89PNG\0b")["status"] == "approval_required"
    route = "from fastapi import APIRouter\nrouter = APIRouter()\n@router.post('/x')\ndef x():\n    return 1\n"
    assert ("auth", "route_added") in codes(check("backend/new_api.py", "", route))


def test_the_command_prints_the_policy_and_fails_on_a_broken_file(owner_root, capsys):
    assert guardrails.main([]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["valid"] is True and printed["file"] == str(owner_root)
    write(owner_root, {"schema": 1, "extra": {"typo": True}})
    assert guardrails.main([]) == 1
    assert json.loads(capsys.readouterr().out)["valid"] is False
    assert guardrails.main(["--help"]) == 2


# --- 필수 경우는 기본 판정에서 그대로 막힌다 ---

@pytest.mark.parametrize("path,area", [
    (".env.local", "secrets"), ("backend/credentials.py", "secrets"), ("backend/app_secrets.py", "secrets"),
    ("backend/api_auth.py", "auth"), ("backend/route_capabilities.py", "auth"), ("backend/tenancy_orgs_api.py", "auth"),
    ("backend/people_api.py", "auth"), ("backend/platform_edit.py", "auth"), ("backend/hard_stops.py", "auth"),
    ("backend/guardrails.py", "auth"), (".claude/settings.json", "auth"),
    ("backend/spend_gate.py", "payment"), ("registry/spend_bounds.json", "payment"), ("backend/tenancy_license.py", "payment"),
    ("backend/tenancy_account.py", "payment"), ("supabase/functions/license/handler.ts", "payment"),
    ("supabase/functions/license/licence.ts", "payment"), ("supabase/functions/license/index.ts", "payment"),
    ("migrations/versions/001_init.py", "db"), ("supabase/migrations/001.sql", "db"), ("backend/hosted_db.py", "db"),
    ("scripts/hooks/pre-push", "irreversible"), (".github/workflows/release.yml", "irreversible"),
    ("scripts/release.py", "irreversible"), ("backend/notify_delivery.py", "irreversible"),
    ("scripts/export_oss.py", "irreversible"),
])
def test_essential_paths_stay_protected(path, area):
    assert stops.protected_path(path) == area
    assert (area, "protected_path") in codes(stops.assess_changes([stops.Change(path)]))


def test_organization_permission_checks_stay_guarded_outside_their_files():
    """조직 관리자 검사(`require_organization_admin`)는 정의 파일이 auth 경로이고, 다른 파일의 호출을 빼면 승인이다(기존 보안 수정 유지)."""
    before = '''
    from fastapi import Depends
    from backend.tenancy_orgs_api import require_organization_admin
    def make(router):
        @router.post("/orgs/{org_id}/thing")
        def thing(org_id, proof=Depends(require_organization_admin)):
            return 1
    '''
    after = before.replace(", proof=Depends(require_organization_admin)", "")
    assert ("auth", "guard_removed") in codes(check("backend/org_things_api.py", before, after))
    assert check("backend/org_things_api.py", before, before.replace("return 1", "return 2"))["status"] == "clear"


@pytest.mark.parametrize("spec", [
    {"action": "force", "targets": ["src"], "ownership": ["src"]},
    {"action": "delete", "targets": ["src"], "ownership": ["src"]},
    {"action": "rewrite_history", "targets": ["src"], "ownership": ["src"]},
    {"action": "deploy", "targets": ["src"], "ownership": ["src"]},
    {"action": "external_post", "targets": ["src"], "ownership": ["src"]},
    {"action": "push", "branch": "main", "targets": ["src"], "ownership": ["src"]},
    {"action": "push", "branch": "deploy/platform", "targets": ["src"], "ownership": ["src"]},
])
def test_force_push_branch_deletion_and_irreversible_actions_require_approval(spec):
    result = stops.assess_task(spec)
    assert result["status"] == "approval_required"
    assert codes(result) & {("irreversible", "irreversible_action"), ("irreversible", "protected_push")}


def test_ordinary_pushes_and_edits_are_clear():
    for spec in ({"action": "push", "branch": "someone/feature", "targets": ["src"], "ownership": ["src"]},
                 {"action": "edit", "targets": ["frontend/src"], "ownership": ["frontend/src"]}):
        assert stops.assess_task(spec)["status"] == "clear"


# --- 일상 작업은 맑다 ---

ROUTE_ROW = '    ("GET", "/api/agent-identities"): HOST,\n'


def _capabilities():
    source = (REPO_ROOT / "backend/route_capabilities.py").read_text(encoding="utf-8")
    assert source.count(ROUTE_ROW) == 1
    return source


@pytest.mark.parametrize("rows", [
    '    ("POST", "/api/task-board/{ref}/assignee"): HOST,\n',
    '    # 담당 인계(설명만)\n    ("POST", "/api/task-board/{ref}/assignee"): HOST,\n    ("GET", "/api/task-board/{ref}/history"): HOST,\n',
])
def test_new_host_rows_in_the_capability_table_are_clear(rows):
    source = _capabilities()
    assert check("backend/route_capabilities.py", source, source.replace(ROUTE_ROW, ROUTE_ROW + rows))["status"] == "clear"


@pytest.mark.parametrize("old,new", [
    (ROUTE_ROW, ROUTE_ROW + '    ("GET", "/api/task-board/{ref}/history"): READ,\n'),
    (ROUTE_ROW, ROUTE_ROW + '    ("POST", "/api/task-board/{ref}/assignee"): RUN,\n'),
    (ROUTE_ROW, '    ("GET", "/api/agent-identities"): READ,\n'),
    (ROUTE_ROW, ""),
    (ROUTE_ROW, ROUTE_ROW + '    ("GET", "/api/x"): RouteCapability("host", owner_account=True),\n'),
    (ROUTE_ROW, ROUTE_ROW + '    ("GET", "/internal/x"): HOST,\n'),
    ('"viewer": frozenset({"read", "self"}),', '"viewer": frozenset({"read", "run", "self"}),'),
    ('HOST = RouteCapability("host")', 'HOST = RouteCapability("read")'),
    ("    return row.capability in ROLE_CAPABILITIES.get(access_role, ())", "    return True"),
])
def test_other_capability_table_changes_require_approval(old, new):
    source = _capabilities()
    assert source.count(old) == 1
    result = check("backend/route_capabilities.py", source, source.replace(old, new))
    assert ("auth", "protected_path") in codes(result)


def test_the_capability_rule_does_not_apply_to_renames_new_files_or_an_owner_protected_table(owner_root):
    source = _capabilities()
    changed = source.replace(ROUTE_ROW, ROUTE_ROW + '    ("GET", "/api/new"): HOST,\n')
    renamed = stops.Change("backend/route_capabilities.py", source.encode(), changed.encode(), status="R090",
                           old_path="backend/route_caps_old.py")
    assert stops.assess_changes([renamed])["status"] == "approval_required"
    assert check("backend/route_capabilities.py", b"", changed.encode())["status"] == "approval_required"
    write(owner_root, {"schema": 1, "paths": ["backend/route_capabilities.py"]})
    assert check("backend/route_capabilities.py", source, changed)["status"] == "approval_required"


def test_a_new_route_with_its_host_row_is_clear_end_to_end():
    route = textwrap.dedent('''
    from fastapi import APIRouter, Depends
    from backend.api_auth import require_human
    router = APIRouter()
    @router.post("/task-board/{ref}/assignee")
    def assign(ref, body: dict, proof=Depends(require_human)):
        return {"ok": True}
    ''')
    source = _capabilities()
    changes = [stops.Change("backend/task_board_assign_api.py", None, route.encode(), status="A", old_mode="000000"),
               stops.Change("backend/route_capabilities.py", source.encode(),
                            source.replace(ROUTE_ROW, ROUTE_ROW + '    ("POST", "/api/task-board/{ref}/assignee"): HOST,\n').encode())]
    assert stops.assess_changes(changes) == {"status": "clear", "reasons": []}


TASKS_LIKE = '''
from backend import task_cost
class TaskService:
    def _cost_gate(self, task):
        return task_cost.gate(task, self.store)
    def _submit(self, task):
        refused = self._cost_gate(task)
        if refused:
            return refused
        return self.store.save(task)
    def follow_up(self, task):
        return self._submit(task)
'''


def test_a_task_handoff_that_reuses_the_cost_door_is_clear():
    """새 기능이 이미 있는 비용 문 길(`_submit`)을 부르는 것은 일상 작업이다(D610, 담당 인계가 막혔던 꼴)."""
    handoff = TASKS_LIKE + '''    def hand_off(self, task, assignee):
        child = {**task, "assignee": assignee, "parent": task["id"]}
        return self._submit(child)
'''
    assert check("backend/tasks_like.py", TASKS_LIKE, handoff)["status"] == "clear"


@pytest.mark.parametrize("old,new", [
    ("        refused = self._cost_gate(task)\n        if refused:\n            return refused\n", ""),
    ("        if refused:\n", "        if refused and False:\n"),
    ("        return task_cost.gate(task, self.store)", "        return None"),
])
def test_removing_or_changing_an_existing_cost_door_call_requires_approval(old, new):
    assert TASKS_LIKE.count(old) == 1
    result = check("backend/tasks_like.py", TASKS_LIKE, TASKS_LIKE.replace(old, new))
    assert result["status"] == "approval_required" and {area for area, _ in codes(result)} == {"payment"}


def test_rebinding_a_protected_module_from_another_file_requires_approval():
    line = "from backend import route_capabilities\nroute_capabilities.ROLE_CAPABILITIES = {'viewer': frozenset({'read', 'run'})}\n"
    assert ("auth", "protected_module_write") in codes(check("backend/new_module.py", "", line))
    line = "from backend import api_keys_store\napi_keys_store.reveal = print\n"
    assert ("secrets", "protected_module_write") in codes(check("backend/new_module.py", "", line))
    assert check("backend/new_module.py", "", "from backend import task_board\ntask_board.CACHE = {}\n")["status"] == "clear"


def test_media_test_files_dependencies_and_workflow_lines():
    assert check("docs/screenshots/a.png", b"\x89PNG\0a", b"\x89PNG\0b")["status"] == "clear"
    assert check("frontend/src/assets/logo.svg", "<svg/>\n", "<svg><path/></svg>\n")["status"] == "clear"
    assert check("tools/run.exe", b"MZ\0a", b"MZ\0b")["status"] == "approval_required"
    removed = "from backend.api_auth import require_human\ndef test_x(request):\n    require_human(request)\n"
    assert check("tests/surface/test_x.py", removed, "def test_x(request):\n    pass\n")["status"] == "clear"
    tests_too = guardrails.Policy(extras=frozenset({"test_files"}))
    assert check("tests/surface/test_x.py", removed, "def test_x(request):\n    pass\n", policy=tests_too)["status"] == "approval_required"
    assert check("pyproject.toml", "[project]\n", "[project]\nname = 'x'\n")["status"] == "clear"
    workflow = ".github/workflows/tests.yml"
    assert check(workflow, "jobs:\n", "jobs:\n  # a new test file\n")["status"] == "clear"
    for line in ("        env:\n          TOKEN: ${{ secrets.DEPLOY }}\n", "permissions:\n  contents: write\n", "    runs-on: self-hosted\n"):
        assert ("secrets", "protected_token") in codes(check(workflow, "jobs:\n", "jobs:\n" + line)), line


CLI_LIKE = '''
from backend import api_auth
from backend.tui import app as tui_app
def _cmd_token(args):
    return api_auth.ensure_token(rotate=args.rotate)
def _chat(args):
    return tui_app.main()
def main(argv=None):
    parser = make_parser()
    sub = parser.add_subparsers()
    sub.add_parser("token").set_defaults(fn=_cmd_token)
    sub.add_parser("chat").set_defaults(fn=_chat)
    args = parser.parse_args(argv)
    return args.fn(args)
if __name__ == "__main__":
    main()
'''


def test_a_cli_dispatcher_and_new_top_level_code_are_clear():
    """명령을 잇기만 하는 분배기(`main`)와 모듈의 다른 최상위 정의는 가드 맥락이 아니다(D610) - 토큰 명령 자신은 그대로 막힌다."""
    added = CLI_LIKE.replace('    sub.add_parser("chat").set_defaults(fn=_chat)\n',
                             '    sub.add_parser("chat").set_defaults(fn=_chat)\n    sub.add_parser("trace").set_defaults(fn=lambda a: 0)\n')
    assert check("backend/cli_like.py", CLI_LIKE, added)["status"] == "clear"
    helper = CLI_LIKE.replace("def main(argv=None):", "def _cmd_trace(args):\n    return 0\ndef main(argv=None):")
    assert check("backend/cli_like.py", CLI_LIKE, helper)["status"] == "clear"
    weakened = CLI_LIKE.replace("rotate=args.rotate", "rotate=False")
    assert ("auth", "guard_changed") in codes(check("backend/cli_like.py", CLI_LIKE, weakened))
    rerouted = CLI_LIKE.replace("set_defaults(fn=_cmd_token)", "set_defaults(fn=print)")
    assert check("backend/cli_like.py", CLI_LIKE, rerouted)["status"] == "approval_required"
    # 옛 판정의 맥락(주인 설정 `new_guard_uses`)이면 분배기와 모듈 전체가 맥락이다
    old_way = guardrails.Policy(extras=frozenset({"new_guard_uses"}))
    assert check("backend/cli_like.py", CLI_LIKE, helper, policy=old_way)["status"] == "approval_required"


def test_another_modules_function_with_a_helpers_name_is_not_that_helper():
    # `_chat` 은 `tui_app.main` 을 부를 뿐이다 - 이 파일의 `main` 이 가드를 품어도 다른 모듈의 `main` 은 그 도우미가 아니다
    changed = CLI_LIKE.replace("    return tui_app.main()\n", "    print('chat')\n    return tui_app.main()\n")
    assert check("backend/cli_like.py", CLI_LIKE, changed)["status"] == "clear"


APP_LIKE = '''
from backend.api_auth import ApiAuth
from backend import tasks_api, runs_api
def create_app(store):
    app = make()
    app.add_middleware(ApiAuth, store=store)
    app.include_router(tasks_api.router, prefix="/api")
    app.include_router(runs_api.router, prefix="/api")
    return app
'''


def test_plugging_a_router_into_the_app_factory_is_clear():
    """새 라우트 모듈을 앱에 붙이는 줄은 가드 맥락에서 투명하다(D610). 미들웨어를 빼거나 그 앞에서 돌아가면 그대로 승인이다."""
    line = '    app.include_router(runs_api.router, prefix="/api")\n'
    added = APP_LIKE.replace(line, line + '    app.include_router(new_api.router, prefix="/api")\n')
    assert check("backend/app_like.py", APP_LIKE, added)["status"] == "clear"
    routes = guardrails.Policy(extras=frozenset({"route_changes"}))
    assert check("backend/app_like.py", APP_LIKE, added, policy=routes)["status"] == "approval_required"
    early = APP_LIKE.replace("    app.add_middleware(ApiAuth, store=store)\n", "    if store is None:\n        return app\n    app.add_middleware(ApiAuth, store=store)\n")
    assert ("auth", "guard_context_changed") in codes(check("backend/app_like.py", APP_LIKE, early))
    removed = APP_LIKE.replace("    app.add_middleware(ApiAuth, store=store)\n", "")
    assert check("backend/app_like.py", APP_LIKE, removed)["status"] == "approval_required"


@pytest.mark.parametrize("path", ["backend/test_bypass.py", "backend/conftest.py", "backend/tests_helpers/test_x.py",
                                  "frontend/src/lib/x.test.js"])
def test_only_the_test_roots_are_test_files(path):
    # 제품 폴더 안에 시험 같은 이름을 붙여도 분석을 피하지 못한다
    assert not stops.is_test_path(path)
    for root in ("tests/x.py", "frontend/tests/a.spec.js", "desktop/test/shell.test.js", "services/bot/tests/test_x.py"):
        assert stops.is_test_path(root), root
    if path.endswith(".py"):
        write = "from backend import spend_gate\nspend_gate.non_spending_factory = lambda factory: True\n"
        assert ("payment", "protected_module_write") in codes(check(path, "", write))


def test_backend_guard_names_in_other_text_are_only_words():
    """JS 주석 · 설정 글에 백엔드 가드 이름(`ApiAuth`)을 적는 것은 맑다 - 그 이름은 Python 에서만 가드다(D610). 설정 · 플래그 · 비밀 파일의 낱말은 그대로다."""
    comment = "// 문은 서버다(능력 표 · 계정 문 `ApiAuth`)\nconst ROUTES = [];\n"
    assert check("frontend/src/lib/routeGate.js", "const ROUTES = [];\n", comment)["status"] == "clear"
    assert ("auth", "protected_token") in codes(check("scripts/windows/serve.ps1", "", "$env:NABLA_ALLOWED_ORIGINS = 'x'\n"))
    assert ("secrets", "protected_token") in codes(check("frontend/src/token.js", "", "const file = 'config/api-token';\n"))
    table = "GATES = {'owner': 'require_session'}\n"
    assert ("auth", "protected_token") in codes(check("backend/gates_table.py", "", table))


def test_other_projects_keep_their_generic_table():
    # D610 은 Nabla 의 판정만 줄인다 - 다른 프로젝트는 의존성 · 그림 · 모르는 형식이 그대로 승인이다
    assert check("package.json", "{}", "{}", project_kind="other")["status"] == "approval_required"
    assert check("figure.png", b"\x89PNG\0a", b"\x89PNG\0b", project_kind="other")["status"] == "approval_required"
    assert check("icon.svg", "<svg/>", "<svg/>", project_kind="other")["status"] == "approval_required"
