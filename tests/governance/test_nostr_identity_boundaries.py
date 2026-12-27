"""에이전트 Nostr 신원의 경계(D589)를 소스로 잠근다 — 동작 시험(`test_nostr_identity.py` · `test_nostr_identity_api.py`)이 못 보는 "다른 길".

1. 키링의 예약 앱 칸 `_identity` 에 닿는 모듈은 `backend/nostr_identity.py` 하나다(정의한 `app_secrets` 말고).
2. 그 모듈에서 키링의 값을 읽는 함수는 `_load_secret`(비공개)과 `relink`(옛 뿌리의 값을 지금 뿌리에 옮겨 쓸 뿐)뿐이고, `nsec_encode` 의 값은
   곧바로 `app_secrets.put` 에 들어간다 — nsec 를 돌려주는 공개 함수가 생길 자리가 없다.
3. 라우트 · CLI · 프로필 · 다리 · 봇 대화는 신원 모듈의 정해진 함수만 부르고 `nostr_codec` 으로 비밀을 직접 다루지 않는다. CLI 는 읽기만이다.
4. 프런트엔드는 Nostr 암호를 하지 않는다(owner 결정 Q7) — 그 라이브러리도, nsec 글도 없다.
"""
from __future__ import annotations

import ast
import json
import re
import subprocess

from _paths import REPO_ROOT
from _optional import withheld

MODULE = REPO_ROOT / "backend" / "nostr_identity.py"
# 열쇠 꼴의 글 — bech32 글자 스물 이상이 붙은 nsec1 · ncryptsec1(대소문자 무시)
SECRET_KEY_TEXT = re.compile(r"(?i)(?:nsec|ncryptsec)1[02-9ac-hj-np-z]{20,}")


def _tree(path):
    return ast.parse(path.read_text(encoding="utf-8"), str(path))


def _tracked(*patterns: str) -> list[str]:
    out = subprocess.run(["git", "-C", str(REPO_ROOT), "ls-files", "-z", "--", *patterns], capture_output=True, check=True).stdout
    return [name for name in out.decode("utf-8").split("\0") if name]


def _dotted(node) -> str:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def _calls_by_function(tree) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            found[fn.name] = {_dotted(node.func) for node in ast.walk(fn) if isinstance(node, ast.Call)}
    return found


def _module_calls(path, module: str) -> set[str]:
    """`module.<이름>` 꼴로 부르거나 읽는 이름들."""
    names = set()
    for node in ast.walk(_tree(path)):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == module:
            names.add(node.attr)
    return names


def test_only_the_identity_module_touches_the_reserved_identity_slot():
    holders = []
    for name in _tracked("backend/*.py", "backend/**/*.py"):
        text = (REPO_ROOT / name).read_text(encoding="utf-8")
        if "APP_IDENTITY" in text or '"_identity"' in text or "'_identity'" in text:
            holders.append(name)
    assert sorted(holders) == ["backend/app_secrets.py", "backend/nostr_identity.py"]


def test_keyring_values_are_read_in_two_named_places_and_secret_text_goes_straight_into_the_keyring():
    tree = _tree(MODULE)
    calls = _calls_by_function(tree)
    readers = {fn for fn, names in calls.items() if names & {"app_secrets.get", "app_secrets.get_at_root_id"}}
    assert readers == {"_load_secret", "relink"}
    assert {fn for fn, names in calls.items() if "_load_secret" in names} == {"_live_state", "export_backup"}
    for node in ast.walk(tree):                                   # nsec 글은 만들어지자마자 키링으로 — 변수 · 반환 · 기록으로 가지 않는다
        if isinstance(node, ast.Call) and _dotted(node.func) == "app_secrets.put":
            continue
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.Call) and _dotted(child.func) == "nostr_codec.nsec_encode":
                raise AssertionError(f"nsec_encode outside app_secrets.put at line {child.lineno}")
    public_returns = [node for fn in tree.body if isinstance(fn, ast.FunctionDef) and not fn.name.startswith("_")
                      for node in ast.walk(fn) if isinstance(node, ast.Return) and node.value is not None
                      and any(isinstance(n, ast.Call) and _dotted(n.func) in {"_load_secret", "app_secrets.get", "nostr_codec.nsec_decode"}
                              for n in ast.walk(node.value))]
    assert public_returns == []


def test_callers_use_only_the_named_identity_functions_and_never_the_codec_for_secrets():
    allowed = {
        "backend/nostr_identity_api.py": {"Subject", "subject", "list_all", "create_missing", "export_all", "restore", "ensure", "create", "rotate",
                                          "export_backup", "relink", "adopt", "delete", "known", "NOT_FOUND"},
        "backend/nostr_identity_cli.py": {"list_all", "subject", "ensure", "IdentityError", "UNAVAILABLE", "KEY_MISSING", "KEY_MISMATCH"},
        "backend/agent_profiles.py": {"profile_view"},
        "backend/roster.py": {"orphan"},
        "backend/chat_operate.py": {"ensure", "subject", "IdentityError"},
    }
    for name, names in allowed.items():
        used = _module_calls(REPO_ROOT / name, "nostr_identity")
        assert used and used <= names, (name, sorted(used - names))
        assert "nostr_codec" not in (REPO_ROOT / name).read_text(encoding="utf-8"), name
    users = {name for name in _tracked("backend/*.py", "backend/**/*.py") if "nostr_identity" in (REPO_ROOT / name).read_text(encoding="utf-8")}
    # 이름만 적는 곳 — 라우터 붙이기 · CLI 파서 · 키링 모듈의 설명
    assert users - {"backend/nostr_identity.py"} <= set(allowed) | {"backend/main.py", "backend/cli.py", "backend/app_secrets.py"}
    codec_users = {name for name in _tracked("backend/*.py", "backend/**/*.py") if "nostr_codec" in (REPO_ROOT / name).read_text(encoding="utf-8")}
    assert codec_users - {"backend/nostr_codec.py"} == {"backend/nostr_identity.py"}


def test_the_cli_and_the_bridge_only_read():
    """같은 PC 의 에이전트가 `nabla` CLI 와 MCP 다리를 부를 수 있다 — 거기에 쓰기가 없어야 프롬프트 주입을 받은 에이전트가 자기 신원을 바꾸거나 꺼내지 못한다."""
    cli_calls = _module_calls(REPO_ROOT / "backend" / "nostr_identity_cli.py", "nostr_identity")
    assert not cli_calls & {"create", "create_missing", "rotate", "export_backup", "export_all", "restore", "relink", "adopt", "delete", "orphan"}
    if withheld("backend/task_delegation.py"):          # MCP 다리는 공개판에 없다(D663) - 남는 몫은 CLI 하나다
        return
    bridge = (REPO_ROOT / "backend" / "task_delegation.py").read_text(encoding="utf-8")
    assert bridge.count("/api/agent-identities") == 1 and '"GET", f"/api/agent-identities/roster/' in bridge


def test_the_frontend_does_no_nostr_cryptography_and_holds_no_secret_key_text():
    package = json.loads((REPO_ROOT / "frontend" / "package.json").read_text(encoding="utf-8"))
    deps = {**package.get("dependencies", {}), **package.get("devDependencies", {})}
    assert not {name for name in deps if name in {"nostr-tools", "@noble/secp256k1", "@noble/curves", "@scure/bech32", "@nostr-dev-kit/ndk"}}
    for name in _tracked("frontend/src/*.js", "frontend/src/**/*.js", "frontend/src/**/*.jsx", "frontend/src/**/*.ts", "frontend/src/**/*.tsx"):
        text = (REPO_ROOT / name).read_text(encoding="utf-8")
        assert "nostr-tools" not in text and "@noble/" not in text and "@scure/" not in text, name
        assert SECRET_KEY_TEXT.search(text) is None, name           # 접두(`nsec1` 을 막는 검사)는 되고, 열쇠 꼴의 값은 안 된다
