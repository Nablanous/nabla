"""Python 승인 표면과 가드 맥락을 구문 트리로 읽는다. 대상 코드는 실행하지 않는다."""
from __future__ import annotations

import ast
import builtins
import copy
import hashlib
import re
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
# 판정 시간의 상한. 가장 큰 추적 모듈(실행기 `team_runner.py`)을 통째로 "증명 못 함"으로 보내지 않는 크기다(D610)
AST_LIMIT = 150_000
_DYNAMIC = {"eval", "exec", "compile", "__import__", "setattr", "delattr", "globals", "locals", "getattr"}
_REGISTRATIONS = {"get", "post", "put", "patch", "delete", "options", "head", "websocket", "api_route", "route",
                  "add_api_route", "add_route", "add_api_websocket_route", "add_websocket_route", "include_router"}
_DIRECT_GUARDS = {"require_human", "require_session", "HumanRequired", "ApiAuth", "BrowserGuard"}
_HTTP_VERBS = {"get", "post", "put", "patch", "delete", "options", "head", "websocket", "api_route", "route"}
# 보호 모듈의 참조는 기본적으로 가드다. 조회·연결 정리만 하는 이름만 실행 맥락에서 뺀다.
_NON_GUARD_UTILITIES = {"backend.api_auth.root", "backend.api_auth.read_token", "backend.api_auth.bearer_headers",
                        "backend.api_auth.token_path", "backend.api_auth.TokenError", "backend.approval_policy.load",
                        "backend.approval_policy.path", "backend.approval_policy.classify",
                        "backend.http_guard.ws_close_quietly", "backend.http_guard.ws_disconnect_errors",
                        "backend.http_guard.ws_gone"}
# 비용 문(`spend_gate.non_spending_factory`)은 시작에 건네진 공장 객체의 표지를 믿는다. 기존 공장(NABLA_MOCK 의 앱 공장)의 속성을 옮겨 붙이면
# `spends_money` 를 쓰지 않고도 면제가 따라오므로(PR #319 리뷰), 공장을 건네거나 앱 공장을 꺼내는 문은 그 문 전체가 사실이다.
# `app.state` 의 칸은 `_state` dict 에 산다 - 계산된 키로 앱 공장을 꺼내는 길이다.
_FACTORY_NAMES = {"adapter_factory"}
_FACTORY_ACCESSORS = {"adapter_factory", "_factory", "_state"}
# 공장을 매개변수로 받는 함수(`RunManager.start` · `_start`, `spend_gate.admit`, `node_chat.chat` · `_node_turn`). 이 이름을 인자 이름이 안 보이게
# 부르거나(`*` · `**`, 위치 인자 넷 이상 - `RunManager.start` 는 공장을 스물한째 위치로 받는다) 부르지 않고 꺼내면(별칭 · 덮어쓰기) 공장 자리다
_START_SINKS = {"start", "_start", "admit", "chat", "_node_turn"}
# 이름을 읽을 수 없는 속성 · 이름 공간 접근은 그 이름이 비용 표지가 아님을 증명하지 못한다(2차 리뷰). 철자를 세지 않고 이 기본 연산을 사실로 둔다.
# 내장은 맨 이름(`builtins.` 와 별칭 포함)일 때만이다 - `re.compile` 은 아니다. 이름 인자가 글자 그대로인 호출만 이름이 보인다.
# 이름은 쓰인 철자가 아니라 import · 대입을 푼 철자 전부로 판정한다(`from builtins import setattr as s`, 3차 리뷰 - `_Spellings`)
_NAMED_ACCESS = {"getattr", "hasattr", "setattr", "delattr"}
_BUILTIN_ACCESS = {"vars", "globals", "locals", "eval", "exec", "compile", "__import__"}
# 이름 공간을 통째로 옮기거나(`update_wrapper` · `wraps`) 실행 중인 객체 · 프레임에 닿거나(gc · 프레임) 이름으로 모듈을 꺼내는 연산
_INTROSPECTION = {"update_wrapper", "wraps", "attrgetter", "methodcaller", "get_objects", "get_referrers", "get_referents",
                  "_getframe", "currentframe", "getmembers", "getattr_static", "f_locals", "f_globals", "f_builtins", "f_back",
                  "cr_frame", "gi_frame", "ag_frame", "tb_frame", "import_module"}
# 이름으로 모듈을 꺼내는 표와, 접근 연산의 이름이 흔한 낱말이라(`vars` · `modules`) 별칭을 따라가야 하는 모듈. `builtins` 는 값으로 흘러가는 것부터 사실이다 -
# 받은 쪽의 `x.setattr` 는 풀 수 없다. gc · inspect · importlib 의 연산은 속성 이름만으로 보인다
_MODULE_LOOKUPS = {"sys.modules"}
_ACCESS_MODULES = {"builtins", "sys"}
# 이름 공간을 열지 않는 dunder 만 허락한다. 모르는 dunder(`__dict__` · `__getattr__` · `__class__` · `__wrapped__` …)는 사실이다.
# `__init__` 은 `super().__init__` 일 때만이다 - 다른 객체의 `__init__` 은 그 객체를 다시 짓는다(`app.state.__init__({})` 는 칸을 비운다)
_INERT_DUNDERS = {"__name__", "__qualname__", "__module__", "__doc__", "__file__", "__all__", "__version__", "__main__",
                  "__new__", "__repr__", "__str__", "__getitem__", "__setitem__", "__slots__", "__post_init__",
                  "__enter__", "__exit__", "__aenter__", "__aexit__", "__cause__", "__context__", "__suppress_context__",
                  "__traceback__", "__dataclass_params__"}
# 비용 문이 걸렸는지 읽는 칸(`spend_gate.ENTRANCES` 의 probe 속성)과 그 칸을 든 그릇(`app.state`), 만들 때 받은 `app` 에서 문을 꺼내는 주인(`RunManager`).
# 칸을 지우거나 덮으면, 그릇을 바꾸면, 문 없는 앱으로 주인을 새로 지으면 비용 문 없이 `_start(spend=None)` 에 닿는다(3차 리뷰). 칸은 읽기까지, 그릇은 쓰기 · 지우기를,
# 주인은 그 클래스일 수 있는 값(이름 · 별칭 · 런타임에 꺼낸 `type(x)`)이 비교 · 이름 읽기(`_NAME_READS`) · 형 검사 · 주석 밖으로 흐르는 것을 사실로 둔다(#330 1차 리뷰)
_GATE_SLOTS = {"run_admission", "COST_DOOR", "SPEND_BOUNDARY", "CLOSE_PAID_PROVIDERS", "reserve_decision_cost"}
_GATE_CONTAINERS = {"app", "state"}
_GATE_OWNERS = {"RunManager"}
_NAME_READS = {"__name__", "__qualname__", "__module__"}
# 비용 문의 판정과 그 칸 · 호출 자리가 사는 모듈(보호 경로 `payment` 의 모듈, `ENTRANCES` 의 probe · 자리의 모듈, 주인의 모듈). 다른 파일에서 그 모듈이나 그 안의 것에
# 쓰거나(`spend_gate.non_spending_factory = …`) 패키지에서 바꿔 끼우면(`backend.tasks = …`) 판정을 덮는다. 다른 모듈의 가드가 아닌 칸에 쓰는 문은 그대로 맑다
_COST_MODULES = {"backend.agent_billing", "backend.memory.budget", "backend.memory.embeddings", "backend.memory.jobs", "backend.model_catalog", "backend.spend_api", "backend.spend_diagnostic",
                 "backend.spend_gate", "backend.spend_guard", "backend.spend_ledger", "backend.task_cost", "backend.executor.team_runner",
                 "backend.harness_probe", "backend.node_chat", "backend.registry_api", "backend.tasks", "backend.automations.scheduler",
                 "backend.runs_api", "backend.run_manager", "backend.tenancy_license", "backend.tenancy_account", "backend.chat_engine_api", "backend.spend_chat_engine",
                 "backend.model_tools", "backend.decision_tools", "backend.spend_decisions", "backend.cli", "backend.spend_terminal", "backend.report_triage"}


class Unproven(ValueError):
    """가드 맥락을 증명할 수 없는 소스. 원문과 값은 오류에 싣지 않는다."""


class _Normalize(ast.NodeTransformer):
    def __init__(self, *, shallow=False, root=None):
        self.shallow, self.root = shallow, root

    def generic_visit(self, node):
        node = super().generic_visit(node)
        for _, value in ast.iter_fields(node):
            if isinstance(value, list) and value and isinstance(value[0], ast.Expr):
                if isinstance(value[0].value, ast.Constant) and isinstance(value[0].value.value, str):
                    value.pop(0)
        if self.shallow and isinstance(node, _FUNCTIONS) and node is not self.root:
            node.body = [ast.Pass()]
        return node


def normalized(node: ast.AST, *, shallow=False) -> str:
    cloned = copy.deepcopy(node)
    return ast.dump(_Normalize(shallow=shallow, root=cloned).visit(cloned), annotate_fields=True, include_attributes=False)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = dotted(node.value)
        return prefix + "." + node.attr if prefix else node.attr
    return ""


def direct_nodes(node):
    """중첩 def 본문은 별개의 함수다. 헤더는 정의를 실행하는 바깥에 속한다."""
    if isinstance(node, _FUNCTIONS):
        for header in headers(node):
            yield from ast.walk(header)
        return
    yield node
    for child in ast.iter_child_nodes(node):
        yield from direct_nodes(child)


def headers(node) -> list[ast.AST]:
    args = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
    args += [arg for arg in (node.args.vararg, node.args.kwarg) if arg is not None]
    return [*node.decorator_list, *node.args.defaults, *[item for item in node.args.kw_defaults if item is not None],
            *[arg.annotation for arg in args if arg.annotation is not None],
            *([node.returns] if node.returns is not None else []), *getattr(node, "type_params", [])]


@dataclass
class Scope:
    name: str
    node: ast.AST
    body: list[ast.stmt]
    signatures: list[str] = field(default_factory=list)
    header_guard: bool = False


def _scopes(tree: ast.Module) -> list[Scope]:
    result = [Scope("<module>", tree, tree.body)]
    def walk(node, prefix=""):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, _FUNCTIONS):
                name = prefix + child.name
                result.append(Scope(name, child, child.body))
                walk(child, name + ".")
            elif isinstance(child, ast.ClassDef):
                walk(child, prefix + child.name + ".")
            else:
                walk(child, prefix)

    walk(tree)
    return result


def _aliases(tree: ast.Module) -> dict[str, str]:
    result = {}
    def add(name, target):
        if name in result and result[name] != target:
            previous = result[name]
            if any(part in {"api_auth", "http_guard", "approval_policy", "require_human", "require_session"}
                   for part in (previous + "." + target).split(".")):
                raise Unproven("ambiguous_guard_alias")
        result[name] = target

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == "*":
                    raise Unproven("wildcard_import")
                add(alias.asname or alias.name, (node.module or "") + "." + alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.asname or alias.name.split(".")[0]
                add(name, alias.name if alias.asname else name)
    # 모듈 수준의 단순 별칭도 import와 같은 이름으로 푼다(COST_DOOR = spend_diagnostic).
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, (ast.Name, ast.Attribute)):
            value = dotted(node.value)
            first, _, rest = value.partition(".")
            if first in result:
                target = result[first] + ("." + rest if rest else "")
                for binding in getattr(node, "targets", [getattr(node, "target", None)]):
                    if isinstance(binding, ast.Name):
                        add(binding.id, target)
    return result


def _resolved(node, aliases) -> str:
    name = dotted(node)
    first, _, rest = name.partition(".")
    return aliases.get(first, first) + ("." + rest if rest else "")


# 같은 파일에서 가드를 품게 된 도우미의 표지(D610). 표에 `HELPER + 이름` 으로 들어가 맨 이름(`helper`)이나 `self.helper` · `cls.helper` 로만 맞는다 -
# 다른 모듈의 같은 이름(`tui_app.main`)이나 같은 글자의 문자열 · 키워드는 그 도우미가 아니다. NUL 은 소스 글자에 있을 수 없어 표의 다른 이름과 섞이지 않는다
HELPER = "\0helper:"


def helper_names(names) -> set[str]:
    return {HELPER + name for name in names}


def _protected(node, names: set[str], aliases) -> bool:
    if isinstance(node, ast.keyword):
        return node.arg in names
    if isinstance(node, (ast.Name, ast.Attribute)):
        name = _resolved(node, aliases)
        if name in names or any(part in names for part in name.split(".")):
            return True
        raw = dotted(node)
        first, _, rest = raw.partition(".")
        local = raw if isinstance(node, ast.Name) else rest if first in {"self", "cls"} and rest and "." not in rest else ""
        return bool(local) and HELPER + local in names
    return (isinstance(node, ast.Constant) and isinstance(node.value, str)
            and (node.value in names or any(part in names for part in node.value.split("."))))


def _refs(node, names, aliases, *, skip_dependencies=False):
    if skip_dependencies and isinstance(node, ast.Call) and dotted(node.func).split(".")[-1] in {"Depends", "Security"}:
        return []
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return []
    if isinstance(node, (ast.Name, ast.Attribute)) and _resolved(node, aliases) in _NON_GUARD_UTILITIES:
        return []
    result = [node] if _protected(node, names, aliases) else []
    for child in ast.iter_child_nodes(node):
        result.extend(_refs(child, names, aliases, skip_dependencies=skip_dependencies))
    return result


def _executing_refs(node, names, aliases, auth_state=True):
    if isinstance(node, _FUNCTIONS):
        found = []
        for header in headers(node):
            refs = _refs(header, names, aliases, skip_dependencies=True)
            if refs:
                for item in ast.walk(header):
                    if isinstance(item, (ast.List, ast.Dict, ast.Set, ast.Tuple, ast.Subscript, ast.BinOp, ast.BoolOp,
                                         ast.UnaryOp, ast.IfExp, ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp,
                                         ast.GeneratorExp)) and _refs(item, names, aliases, skip_dependencies=True):
                        raise Unproven("unsupported_header")
                found.extend(refs)
        return found
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return []
    if isinstance(node, ast.Constant):
        return []
    if isinstance(node, (ast.Name, ast.Attribute)) and _resolved(node, aliases) in _NON_GUARD_UTILITIES:
        return []
    found = [node] if _protected(node, names, aliases) or (auth_state and _auth_state_read(node)) else []
    for child in ast.iter_child_nodes(node):
        found.extend(_executing_refs(child, names, aliases, auth_state))
    return found


def _auth_state_read(node) -> bool:
    """인증 상태의 실제 속성·getattr·키 조회만 본다. 보호 표의 문자열 자체는 실행이 아니다."""
    if isinstance(node, ast.Attribute):
        return node.attr == "nabla_auth"
    if isinstance(node, ast.Subscript):
        key = node.slice
    elif isinstance(node, ast.Call):
        name = dotted(node.func).split(".")[-1]
        index = 1 if name == "getattr" else 0 if name == "get" else None
        if index is None or len(node.args) <= index:
            return False
        key = node.args[index]
    else:
        return False
    return isinstance(key, ast.Constant) and key.value == "nabla_auth"


def _signature(node) -> ast.AST:
    clone = copy.deepcopy(node)
    clone.body = [ast.Pass()]
    return clone


def _head(stmt) -> ast.AST:
    """문 하나의 머리 — 안에 든 문 목록(본문 · 갈래 · 처리기)을 비운 얕은 사본. 안의 문은 따로 읽힌다."""
    head = copy.copy(stmt)
    for key in ("body", "orelse", "finalbody"):
        if isinstance(getattr(head, key, None), list):
            setattr(head, key, [])
    if hasattr(head, "handlers"):
        head.handlers = [ast.ExceptHandler(type=item.type, name=item.name, body=[]) for item in head.handlers]
    if hasattr(head, "cases"):
        head.cases = [ast.match_case(pattern=item.pattern, guard=item.guard, body=[]) for item in head.cases]
    return head


def _values(node, through=False) -> set[tuple[str, bool]]:
    """식이 낼 수 있는 이름 · 속성 사슬과, 그것이 호출을 거쳐 섞이는지(`partial(s, …)` 의 인자, `lambda` 의 몸). 첨자의 열쇠는 값이 아니다."""
    if isinstance(node, (ast.Name, ast.Attribute)) and dotted(node):
        return {(dotted(node), through)}
    if isinstance(node, ast.Subscript):
        return _values(node.value, through)
    if isinstance(node, ast.Call):
        found = set() if isinstance(node.func, (ast.Name, ast.Attribute)) else _values(node.func, True)
        for item in [*node.args, *(keyword.value for keyword in node.keywords)]:
            found |= _values(item, True)
        return found
    if isinstance(node, ast.Lambda):
        # `lambda *a: setattr(*a)` 는 그 연산의 별칭이다. 이름이 글자 그대로인 호출(`lambda: setattr(server, 'should_exit', True)`)을 감싼 것은 아니다.
        # 속성 사슬은 끝까지 하나다 - `lambda: tasks.resolve(…)` 의 `tasks` 는 몸이 내는 값이 아니다
        body = list(ast.walk(node.body))
        skip = ({id(item.func) for item in body if isinstance(item, ast.Call) and _literal_name(item) is not None}
                | {id(item.value) for item in body if isinstance(item, ast.Attribute)})
        return {(dotted(item), True) for item in body if isinstance(item, (ast.Name, ast.Attribute)) and dotted(item) and id(item) not in skip}
    found = set()
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.expr):
            found |= _values(child, through)
    return found


class _Spellings:
    """이름 · 속성 사슬이 가리킬 수 있는 철자 전부. import(`as` · 모듈 별칭)와, 접근 연산 · 그 모듈을 옮기는 대입 · 반복 · `with` 를 파일 전체에서 고정점까지 푼다
    (3차 리뷰). 같은 이름이 여러 곳에서 다른 것을 가리키면 그 모두다. 이름으로 꺼낸 모듈(`import_module` · `sys.modules`)은 어느 모듈이든 될 수 있어 `<module>`
    이고, 주인일 수 있는 클래스(`type(x)` · `RunManager` 와 그것을 담은 값)는 `<type>` 이다 - 풀 수 없는 별칭은 사실 쪽으로 닫힌다. 비용 모듈(`_COST_MODULES`)과
    그 안의 것은 호출 없이 옮긴 값만 따라간다(`gate = spend_gate`). 지역 값끼리의 대입은 따라가지 않는다(접근 연산 · 비용 모듈이 섞일 수 없는 값이다).

    import 가 준 모듈 경로는 절대 경로라 이 파일의 이름으로 다시 풀지 않고(`from backend import spend_gate as backend` 의 `backend.spend_gate`, #330 1차 리뷰),
    모듈 경로로 읽는 것은 import 가 준 철자와 별칭 없이 import 한 이름(`import backend`)에서 시작하는 철자뿐이다(`paths`) - import 하지 않은 같은 글자의 지역 값
    (`backend = keyring.get_keyring()`)은 패키지가 아니다."""

    LIMIT = 64

    def __init__(self, tree=None):
        self.edges: dict[str, set[str]] = {}
        self.imports: dict[str, set[str]] = {}
        self.imported: set[str] = set()
        self.followed: set[int] = set()
        self.bindings: Counter = Counter()
        self.memo: dict[str, tuple[frozenset[str], frozenset[str]]] = {}
        pairs = []
        for node in ast.walk(tree) if tree is not None else ():
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.imported.add(alias.asname or alias.name.split(".")[0])
                    if alias.asname:
                        self.imports.setdefault(alias.asname, set()).add(alias.name)
            elif isinstance(node, ast.ImportFrom):
                package = "." * node.level + (node.module + "." if node.module else "")
                for alias in node.names:
                    self.imported.add(alias.asname or alias.name)
                    self.imports.setdefault(alias.asname or alias.name, set()).add(package + alias.name)
            elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.NamedExpr)) and node.value is not None:
                pairs.extend((target, node.value) for target in (node.targets if isinstance(node, ast.Assign) else [node.target]))
            elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
                pairs.append((node.target, node.iter))
            elif isinstance(node, ast.withitem) and node.optional_vars is not None:
                pairs.append((node.optional_vars, node.context_expr))
        self.plain = self.imported - set(self.imports)
        pairs = [pair for target, value in pairs for pair in self._pair(target, value)]
        pairs += self._arguments(tree)
        edges = {(name, spelled, through) for names, value in pairs for name in names for spelled, through in _values(value)}
        while edges:
            # 값이 접근 연산 · 그 모듈 · 이름으로 꺼낸 모듈로 풀리거나(호출을 거쳐도), 호출 없이 비용 모듈(그 안의 것)로 풀리는 대입만 별칭이다. 비용 모듈을 호출에
            # 건넨 결과는 따라가지 않는다 - 건네는 그 문이 사실이다(`_gate_sites`). 이름으로 꺼낸 모듈(`sys.modules[…]` · `import_module(…)` · 그 별칭)을 담은
            # 값은 어느 모듈이든, 주인일 수 있는 클래스를 담은 값은 그 클래스일 수 있다
            taken = {(name, value, through) for name, value, through in edges
                     if any(_access_related(spelled) for spelled in self.spellings(value))
                     or not through and any(_cost_module(path, ancestors=True) for path in self.paths(value))}
            for names, value in pairs:
                for marker, found in (("<module>", self._module_valued), ("<type>", self._class_valued)):
                    fresh = [name for name in names if marker not in self.edges.get(name, ())]
                    if fresh and found(value):
                        taken |= {(name, marker, True) for name in fresh}
            if not taken:
                break
            for name, value, _ in taken:
                self._bind(name, value)
            edges -= taken
            self.memo.clear()

    def _arguments(self, tree) -> list[tuple[list[str], ast.expr]]:
        """같은 파일의 함수 · lambda 에 넘긴 인자와 매개변수의 기본값은 그 매개변수로 옮겨진다(`_patch(spend_gate)` · `def patch(module=spend_gate)` 의
        `module`, #330 1차 리뷰). 이름이 같은 함수는 모두다. `*` 뒤의 위치 인자는 자리를 모르고 `**` 로 넘긴 값은 짝을 모른다. 받는 쪽이 정해지는 호출 - 바로
        부른 lambda, 이 파일에서 한 번만 묶이는 모듈 수준의 데코레이터 없는 함수 - 에 자리가 정해진 채 넘긴 인자만 받는 쪽이 판정되므로 `followed` 에 남긴다.
        데코레이터는 그 이름을 다른 호출 가능한 값으로 바꾸고, 중첩 함수 · 메서드는 그 이름이 가리키는 것이 아닐 수 있다(#330 2차 리뷰). 그 밖의 호출(다른 파일 ·
        메서드 · `partial` · `map`)에 건넨 값은 받는 쪽을 모른다. 이 파일에서 이름을 묶는 자리의 수(`bindings`)도 남긴다 - 내장을 믿는 예외는 묶이지 않은 맨 이름에만
        준다(`native`)"""
        nodes = list(ast.walk(tree)) if tree is not None else []
        body = getattr(tree, "body", [])
        top = {id(node) for node in body if isinstance(node, _FUNCTIONS) and not node.decorator_list}
        top |= {id(node.value) for node in body if isinstance(node, ast.Assign) and isinstance(node.value, ast.Lambda)}
        defs: dict[str, list] = {}
        bindings = self.bindings
        pairs = []
        for node in nodes:
            if isinstance(node, _FUNCTIONS):
                defs.setdefault(node.name, []).append(node)
                bindings[node.name] += 1
            elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Lambda):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        defs.setdefault(target.id, []).append(node.value)
            elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
                bindings[node.id] += 1
            elif isinstance(node, ast.arg):
                bindings[node.arg] += 1
            elif isinstance(node, (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal)):
                for name in node.names:
                    bindings[name if isinstance(name, str) else (name.asname or name.name).split(".")[0]] += 1
            # 이름을 묶는 나머지 자리(클래스 · `except … as` · `match` 의 붙잡기)
            for name in (getattr(node, "name", None), getattr(node, "rest", None)):
                if isinstance(name, str) and isinstance(node, (ast.ClassDef, ast.ExceptHandler, ast.MatchAs, ast.MatchStar, ast.MatchMapping)):
                    bindings[name] += 1
            if isinstance(node, (*_FUNCTIONS, ast.Lambda)):
                positional = [*node.args.posonlyargs, *node.args.args]
                pairs += [([param.arg], default) for param, default in
                          zip(positional[len(positional) - len(node.args.defaults):], node.args.defaults)]
                pairs += [([param.arg], default) for param, default in zip(node.args.kwonlyargs, node.args.kw_defaults) if default is not None]
        for node in nodes:
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Lambda):
                functions = [node.func]
            elif isinstance(node.func, (ast.Name, ast.Attribute)):
                functions = defs.get(node.func.id if isinstance(node.func, ast.Name) else node.func.attr, ())
            else:
                continue
            resolved = isinstance(node.func, ast.Lambda) or (isinstance(node.func, ast.Name) and len(functions) == 1
                                                             and bindings[node.func.id] == 1 and id(functions[0]) in top)
            for function in functions:
                params = [*function.args.posonlyargs, *function.args.args]
                if isinstance(node.func, ast.Attribute) and params and params[0].arg in {"self", "cls"}:
                    params = params[1:]
                # 위치 인자의 자리는 첫 `*` 까지만 정해진다. 그 뒤의 인자는 뒤의 어느 매개변수로든 갈 수 있어 모두에 잇되 받는 쪽을 믿지 않는다
                bound, loose, spread = [], [], 0
                for index, arg in enumerate(node.args):
                    if isinstance(arg, ast.Starred):
                        spread += 1
                    elif not spread:
                        bound += [([params[index].arg], arg)] if index < len(params) else []
                    else:
                        loose += [([param.arg], arg) for param in params[index - spread:]]
                # 키워드는 위치 전용이 아닌 매개변수에만 간다 - 위치 전용과 같은 이름의 키워드는 `**` 로 간다
                named = {param.arg for param in [*function.args.args, *function.args.kwonlyargs]}
                bound += [([keyword.arg], keyword.value) for keyword in node.keywords if keyword.arg in named]
                if resolved:
                    self.followed.update(id(value) for _, value in bound)
                pairs += bound + loose
        return pairs

    def _class_valued(self, node) -> bool:
        """이 식의 값이 주인일 수 있는 클래스를 그대로 담는가 - 그 클래스, 그것을 담은 그릇 · 그 첨자, 그것을 내는 lambda · 갈래 식. 클래스의 속성(`cls.mro`)과
        그것을 부른 값, 다른 호출에 건넨 값은 따라가지 않는다 - 그 문이 이미 사실이다(`_escaping_classes`). 철자는 파일 전체의 이름이라, 따라가면 같은 이름의
        다른 지역 값까지 클래스가 된다"""
        if _class_source(node, self):
            return True
        if isinstance(node, ast.Subscript):
            return self._class_valued(node.value)
        if isinstance(node, ast.Lambda):
            return self._class_valued(node.body)
        if isinstance(node, (ast.Tuple, ast.List, ast.Set, ast.Dict, ast.Starred, ast.IfExp, ast.BoolOp, ast.NamedExpr, ast.Await)):
            return any(self._class_valued(child) for child in ast.iter_child_nodes(node) if isinstance(child, ast.expr))
        return False

    def _module_valued(self, node) -> bool:
        """이 식의 값이 이름으로 꺼낸 모듈이나 그 속성일 수 있는가. 그 모듈의 함수를 부른 결과(`import_module(…).token_info(…)`)는 값이다"""
        if isinstance(node, ast.Call):
            func = node.func
            return any(_lookup(spelled) for spelled in self(func)) or (
                isinstance(func, ast.Attribute) and any(_lookup(spelled) for spelled in self(func.value)))
        if isinstance(node, (ast.Name, ast.Attribute, ast.Subscript)):
            while isinstance(node, (ast.Attribute, ast.Subscript)):
                if any(_lookup(spelled) for spelled in self(node)):
                    return True
                node = node.value
            return self._module_valued(node) if isinstance(node, ast.Call) else any(_lookup(spelled) for spelled in self(node))
        return any(self._module_valued(child) for child in ast.iter_child_nodes(node) if isinstance(child, ast.expr))

    def _bind(self, name, value):
        # `x = x.y` 의 x 는 저 자신에서 꺼낸 무엇이든 될 수 있다 - 끝없이 펼치지 않고 풀 수 없는 값으로 둔다. 뿌리만 같은 대입(`self.b = self.a`)은 그대로 잇는다
        if value and value != name:
            self.edges.setdefault(name, set()).add("<module>" if value.startswith(name + ".") else value)

    def _pair(self, target, value) -> list[tuple[list[str], ast.expr]]:
        """(대입받는 이름들, 값) - 같은 길이의 튜플끼리는 자리마다 짝짓는다(`put, get = setattr, getattr`)"""
        if (isinstance(target, (ast.Tuple, ast.List)) and isinstance(value, (ast.Tuple, ast.List)) and len(target.elts) == len(value.elts)
                and not any(isinstance(item, ast.Starred) for item in (*target.elts, *value.elts))):
            return [pair for item, part in zip(target.elts, value.elts) for pair in self._pair(item, part)]
        return [([dotted(item) for item in ast.walk(target)
                  if isinstance(item, (ast.Name, ast.Attribute)) and isinstance(item.ctx, ast.Store) and dotted(item)], value)]

    def __call__(self, node) -> frozenset[str]:
        return self.spellings(dotted(node)) if isinstance(node, (ast.Name, ast.Attribute)) else frozenset()

    def spellings(self, name: str) -> frozenset[str]:
        return self._expand(name)[0]

    def paths(self, name: str) -> frozenset[str]:
        return self._expand(name)[1]

    def _expand(self, name: str) -> tuple[frozenset[str], frozenset[str]]:
        if not name:
            return frozenset(), frozenset()
        if name not in self.memo:
            found, queue, seen, paths = {name}, [name], {name}, set()
            while queue and len(seen) < self.LIMIT:
                parts = queue.pop(0).split(".")
                for cut in range(len(parts), 0, -1):
                    prefix = ".".join(parts[:cut])
                    paths.update(".".join([target, *parts[cut:]]) for target in self.imports.get(prefix, ()))
                    for target in self.edges.get(prefix, ()):
                        spelled = ".".join([target, *parts[cut:]])
                        if spelled not in seen:
                            seen.add(spelled)
                            queue.append(spelled)
            if queue:
                seen.add("<module>")                   # 다 풀지 못한 별칭은 무엇이든 될 수 있다
            paths.update(spelled for spelled in seen if spelled.split(".")[0] in self.plain)
            self.memo[name] = (frozenset(seen | paths), frozenset(paths))
        return self.memo[name]

    def native(self, func, names) -> set[str]:
        """`func` 가 이 파일에서 묶이지 않은 맨 이름의 내장(`isinstance` · `getattr` …)이면 그 이름. 내장의 뜻을 믿고 사실에서 빼는 자리는 다른 것으로 묶인 같은
        이름(`from operator import call as isinstance`, 대입 · 매개변수 · 별칭)을 믿지 않는다(#330 2차 리뷰)"""
        return {func.id} & set(names) if isinstance(func, ast.Name) and not self.bindings[func.id] else set()

    def leaves(self, node) -> set[str]:
        return {name.rpartition(".")[2] for name in self(node)}

    def builtins(self, node) -> set[str]:
        """이 사슬이 내장일 수 있으면 그 이름(`getattr` · `builtins.getattr` · 그 별칭 · 이름으로 꺼낸 모듈의 것)"""
        return {bare for bare in (_bare(name) for name in self(node)) if "." not in bare}

    def writes_cost(self, node, attr) -> bool:
        """`node.<attr>` 에 쓰는 문이 비용 모듈(그 안의 것 · 패키지의 그 칸)이나 `builtins` · 이름으로 꺼낸 모듈에 닿을 수 있는가. 받는 쪽이 이름에서 시작하지
        않는 식이면 무엇인지 모른다. `attr` 이 없으면(계산된 이름) 받는 쪽만 본다"""
        while not (isinstance(node, (ast.Name, ast.Attribute)) and _rooted(node)):
            if not isinstance(node, (ast.Attribute, ast.Subscript)):
                return True
            node = node.value
        name = dotted(node)
        return (any(spelled.startswith("<module>") or spelled.split(".")[0] == "builtins" for spelled in self.spellings(name))
                or any(_cost_module(path) or attr is not None and _cost_module(path + "." + attr) for path in self.paths(name)))


def _cost_module(name: str, *, ancestors=False) -> bool:
    """이 철자가 비용 모듈이거나 그 안의 것인가(`ancestors` 면 그 위의 패키지도). 상대 import(`.spend_gate`)는 어느 패키지인지 모르므로 마디 하나가 비용 모듈의
    끝 이름이면 그것이다"""
    if name.startswith("."):
        return bool(set(name.lstrip(".").split(".")) & {module.rpartition(".")[2] for module in _COST_MODULES})
    return any(name == module or name.startswith(module + ".") or ancestors and module.startswith(name + ".") for module in _COST_MODULES)


def _cost_object(name: str) -> bool:
    """이 철자가 비용 모듈 객체 그 자체이거나 그것을 든 패키지인가(그 안의 것은 아니다). 받은 쪽은 그 칸을 덮을 수 있다"""
    if name.startswith("."):
        return name.rpartition(".")[2] in {module.rpartition(".")[2] for module in _COST_MODULES}
    return any(name == module or module.startswith(name + ".") for module in _COST_MODULES)


def _rooted(node) -> bool:
    while isinstance(node, ast.Attribute):
        node = node.value
    return isinstance(node, ast.Name)


def _bare(name: str) -> str:
    for prefix in ("builtins.", "<module>."):
        if name.startswith(prefix):
            return name[len(prefix):]
    return name


def _lookup(name: str) -> bool:
    """이름으로 모듈을 꺼내는 연산 · 표인가. 이름으로 꺼낸 모듈(`<module>`)은 `sys` 일 수 있어 그 속성은 모듈 이름을 뺀 철자로도 잰다
    (`import_module('s' + 'ys').modules`, #330 Bugbot)"""
    bare = _bare(name)
    items = {*_MODULE_LOOKUPS, *(item.partition(".")[2] for item in _MODULE_LOOKUPS if name.startswith("<module>."))}
    return bare.rpartition(".")[2] in {"import_module", "__import__"} or any(bare == item or bare.startswith(item + ".") for item in items)


def _access_name(name: str) -> bool:
    """이 철자가 이름을 읽을 수 없는 접근 연산 · 그 모듈인가(호출이 아닌 참조로 볼 때)"""
    bare = _bare(name)
    leaf = bare.rpartition(".")[2]
    return (("." not in bare and bare in _BUILTIN_ACCESS | _NAMED_ACCESS) or leaf in _INTROSPECTION or _dunder(leaf) or _lookup(name)
            or name in _ACCESS_MODULES or name == "<module>")


def _access_related(name: str) -> bool:
    """별칭으로 따라갈 값인가 - 접근 연산, `builtins` 와 그 안의 것, 모듈 그 자체(`sys`), 이름으로 꺼낸 모듈, 런타임 클래스를 꺼내는 `type`(`t = type`).
    `sys.executable` 같은 값은 아니다"""
    return _access_name(name) or name.split(".")[0] == "builtins" or name.startswith("<module>") or _bare(name) == "type"


def _factory_site(node, spell) -> bool:
    if isinstance(node, (ast.keyword, ast.arg)):
        return node.arg in _FACTORY_NAMES
    if isinstance(node, ast.Name):
        return node.id in _FACTORY_NAMES or bool((spell.leaves(node) - {node.id}) & _FACTORY_ACCESSORS)
    if isinstance(node, ast.Attribute):
        return bool(spell.leaves(node) & _FACTORY_ACCESSORS)
    return isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in _FACTORY_NAMES


def _hidden_arguments(call) -> bool:
    return (len(call.args) > 3 or any(isinstance(arg, ast.Starred) for arg in call.args)
            or any(item.arg is None and not (isinstance(item.value, ast.Dict) and all(isinstance(key, ast.Constant) for key in item.value.keys))
                   for item in call.keywords))


def _literal_name(call) -> str | None:
    """`getattr` 류 호출의 이름 인자가 글자 그대로이고 그 이름이 접근 연산이 아니면 그 이름"""
    if len(call.args) >= 2 and isinstance(call.args[1], ast.Constant) and isinstance(call.args[1].value, str):
        return None if _access_name(call.args[1].value) or call.args[1].value == "modules" else call.args[1].value
    return None


def _factory_sites(nodes, spell) -> bool:
    calls = {id(node.func): node for node in nodes if isinstance(node, ast.Call)}
    for node in nodes:
        if _factory_site(node, spell):
            return True
        if isinstance(node, (ast.Name, ast.Attribute)) and spell.leaves(node) & _START_SINKS:
            call = calls.get(id(node))
            if (_hidden_arguments(call) if call is not None else isinstance(node, ast.Attribute)):
                return True
        if (isinstance(node, ast.Call) and spell.builtins(node.func) & _NAMED_ACCESS and len(node.args) >= 2
                and isinstance(node.args[1], ast.Constant) and node.args[1].value in _START_SINKS):
            return True
    return False


def _dunder(name: str) -> bool:
    return len(name) > 4 and name.startswith("__") and name.endswith("__") and name not in _INERT_DUNDERS


def _super_init(node) -> bool:
    return (isinstance(node, ast.Attribute) and node.attr == "__init__" and isinstance(node.value, ast.Call)
            and dotted(node.value.func) == "super")


def _unreadable_access(nodes, spell) -> bool:
    readable = {id(node.func) for node in nodes if isinstance(node, ast.Call) and spell.native(node.func, _NAMED_ACCESS)
                and _literal_name(node) is not None}
    receivers = {id(node.value) for node in nodes if isinstance(node, ast.Attribute)}
    for node in nodes:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            # 접근 연산을 다른 이름으로 들이는 import 는 그 자체가 사실이다 - 다른 파일이 그 이름으로 가져가면 쓰는 자리에서는 풀리지 않는다
            if any(alias.asname and alias.asname != alias.name.rpartition(".")[2]
                   and _access_name(((node.module or "") + "." if isinstance(node, ast.ImportFrom) else "") + alias.name) for alias in node.names):
                return True
            continue
        if not isinstance(node, (ast.Name, ast.Attribute)) or _super_init(node):
            continue
        for name in spell(node):
            bare = _bare(name)
            if (("." not in bare and (bare in _BUILTIN_ACCESS or bare in _NAMED_ACCESS and id(node) not in readable))
                    or bare.rpartition(".")[2] in _INTROSPECTION or _dunder(bare.rpartition(".")[2]) or _lookup(name)
                    or name in {"builtins", "<module>"} and id(node) not in receivers):
                return True
    return False


def _class_source(node, spell) -> bool:
    """주인일 수 있는 클래스를 내는 식 - 주인의 이름 · 별칭, 런타임에 꺼낸 클래스(`type(x)`)와 그 값을 담은 이름(`<type>`), 주인을 이름 글자로 꺼내는
    `getattr(run_manager, 'RunManager')`"""
    if isinstance(node, ast.Call):
        if "getattr" in spell.builtins(node.func) and len(node.args) >= 2:
            return isinstance(node.args[1], ast.Constant) and node.args[1].value in _GATE_OWNERS
        # `type` 의 부름은 모두다 - 인자 수는 `*` · `**` 로 감출 수 있고(`type(m, **{})` 는 `type(m)`), 세 인자 꼴도 새 클래스를 낸다(#330 2차 리뷰)
        return "type" in spell.builtins(node.func)
    return isinstance(node, (ast.Name, ast.Attribute)) and bool(spell.leaves(node) & (_GATE_OWNERS | {"<type>"}))


def _escaping_classes(nodes, spell) -> bool:
    """주인일 수 있는 클래스가 그 클래스의 메타클래스(`type`)만 닿는 자리 - 동일성 비교(`is`), 이름 읽기, 내장 형 검사의 둘째 인자, 글자 서식, 주석, 대입받는
    자리, 판정기가 짝짓는 같은 파일 함수의 인자(`spell.followed`) - 말고 다른 곳으로 흐르는가. 부르거나 상속하거나 속성을 꺼내거나 담거나 건네면 문 없는 앱으로
    주인을 지을 수 있다(`cls = type(manager); cls(app)`, `partial(RunManager)`, #330 1차 리뷰). 값 비교(`==` · `in`)는 다른 쪽의 `__eq__` · `__contains__` 가,
    형 검사의 첫째 인자는 둘째의 메타클래스 `__instancecheck__` 가 그 클래스를 받는다. 내장을 믿는 자리는 묶이지 않은 맨 이름일 때만이다(#330 2차 리뷰)"""
    parents = {id(child): node for node in nodes for child in ast.iter_child_nodes(node)}
    annotations = {id(item) for node in nodes for annotation in _annotations(node) for item in ast.walk(annotation)}

    def checked(node):
        parent = parents.get(id(node))
        if isinstance(parent, ast.Call) and spell.native(parent.func, {"getattr"}) and parent.args and parent.args[0] is node:
            return (len(parent.args) in (2, 3) and not parent.keywords and not any(isinstance(arg, ast.Starred) for arg in parent.args)
                    and isinstance(parent.args[1], ast.Constant) and parent.args[1].value in _NAME_READS)
        call, slot = parent, node
        if isinstance(parent, ast.Tuple):
            call, slot = parents.get(id(parent)), parent
        return (isinstance(call, ast.Call) and bool(spell.native(call.func, {"isinstance", "issubclass"})) and len(call.args) == 2
                and not call.keywords and call.args[1] is slot)

    for node in nodes:
        if not _class_source(node, spell) or id(node) in annotations or id(node) in spell.followed:
            continue
        if isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, (ast.Store, ast.Del)):
            continue
        parent = parents.get(id(node))
        identity = isinstance(parent, ast.Compare) and all(isinstance(op, (ast.Is, ast.IsNot)) for op in parent.ops)
        if (identity or isinstance(parent, ast.FormattedValue) or isinstance(parent, ast.Attribute) and parent.attr in _NAME_READS
                or checked(node)):
            continue
        return True
    return False


def _annotations(node):
    if isinstance(node, _FUNCTIONS):
        args = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs, *(item for item in (node.args.vararg, node.args.kwarg) if item)]
        yield from (item.annotation for item in args if item.annotation is not None)
        if node.returns is not None:
            yield node.returns
    elif isinstance(node, ast.AnnAssign):
        yield node.annotation


def _gate_sites(nodes, spell) -> bool:
    """비용 문의 칸을 읽거나 쓰는 문, 칸을 든 그릇이나 비용 모듈 · `builtins` 에 쓰는 문, 비용 모듈 객체를 값으로 건네는 문, 문을 꺼내는 주인을 짓거나 잇는 문"""
    receivers = {id(node.value) for node in nodes if isinstance(node, ast.Attribute)}
    if _escaping_classes(nodes, spell):
        return True
    for node in nodes:
        if isinstance(node, (ast.keyword, ast.arg)) and node.arg in _GATE_SLOTS:
            return True
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in _GATE_SLOTS:
            return True
        # 비용 모듈이나 그 안을 이름 글자로 가리키는 경로 - 받는 쪽이 이름으로 꺼내 덮는다(`mock.patch('backend.spend_gate.non_spending_factory', …)` ·
        # `pkgutil.resolve_name`). 상대 경로처럼 보이는 글자(`.tasks`)는 경로로 쓰이지 않는다
        if (isinstance(node, ast.Constant) and isinstance(node.value, str) and not node.value.startswith(".")
                and _cost_module(node.value.replace(":", "."))):
            return True
        if isinstance(node, (ast.Name, ast.Attribute)):
            if spell.leaves(node) & _GATE_SLOTS:
                return True
            # 비용 모듈 객체를 속성 접근 밖에서 값으로 쓰면(인자 · 기본값 · 그릇 · 반환 · 대입) 받은 쪽이 그 칸을 덮을 수 있다. 판정기는 같은 파일 함수에 짝지어
            # 넘긴 인자만 받는 쪽을 판정하고, 다른 파일의 함수 · `partial` · `map` · `mock.patch.object` 가 받은 값은 따라가지 못한다(#330 1차 리뷰)
            if (isinstance(node.ctx, ast.Load) and id(node) not in receivers and id(node) not in spell.followed
                    and any(_cost_object(path) for path in spell.paths(dotted(node)))):
                return True
            if (isinstance(node, ast.Attribute) and isinstance(node.ctx, (ast.Store, ast.Del))
                    and (node.attr in _GATE_CONTAINERS or spell.writes_cost(node.value, node.attr))):
                return True
        if isinstance(node, ast.Call) and spell.builtins(node.func) & {"setattr", "delattr"} and node.args:
            name = node.args[1].value if len(node.args) > 1 and isinstance(node.args[1], ast.Constant) else None
            if name in _GATE_CONTAINERS or spell.writes_cost(node.args[0], name if isinstance(name, str) else None):
                return True
    return False


def _start_scopes(scopes, spell=None) -> set[str]:
    """시작에 공장을 건네거나 받거나 꺼내는 함수와, `*` · `**` 통로로 그런 함수에 인자를 대는 같은 파일의 호출자. 함수 전체가 사실이다.
    공장은 이 함수들 안의 지역 값(`launch` · `start_kw`)으로 흐르므로 문 하나만 묶으면 계산된 키 · 별칭 · 클로저가 옆 문으로 빠진다(2차 리뷰)."""
    spell = spell or _Spellings()
    functions = {scope.name: scope.node for scope in scopes if isinstance(scope.node, _FUNCTIONS)}
    found, refs = set(), {}
    for scope in scopes:
        if scope.name in functions:
            nodes = [*ast.walk(scope.node.args), *(item for stmt in scope.body for item in direct_nodes(stmt))]
            if _factory_sites(nodes, spell):
                found.add(scope.name)
            refs[scope.name] = {item.attr if isinstance(item, ast.Attribute) else item.id
                                for item in nodes if isinstance(item, (ast.Name, ast.Attribute))}
    while True:
        channels = {name.split(".")[-1] for name in found if functions[name].args.vararg or functions[name].args.kwarg}
        callers = {name for name in refs if name not in found and refs[name] & channels}
        if not callers:
            return found
        found |= callers


def _statement_refs(scope, names, aliases, auth_state=True, local=None):
    guards = set(names)
    if local is None:
        local = _locals(scope) if isinstance(scope.node, _FUNCTIONS) else set()
    guards -= (local - _DIRECT_GUARDS) | helper_names(local)
    scoped_aliases = {key: value for key, value in aliases.items() if key not in local}
    return [(index, stmt, _executing_refs(stmt, guards, scoped_aliases, auth_state)) for index, stmt in enumerate(scope.body)]


def _kind(scope, refs) -> tuple[str, int]:
    indices = [index for index, _, found in refs if found]
    uncond = not scope.header_guard and bool(indices) and not any(_auth_state_read(node) for _, _, found in refs for node in found)
    for _, stmt, found in refs:
        if not found:
            continue
        expression = stmt.value if isinstance(stmt, ast.Expr) else None
        expression = expression.value if isinstance(expression, ast.Await) else expression
        if not isinstance(expression, ast.Call):
            uncond = False
            continue
        if any(isinstance(node, (ast.IfExp, ast.BoolOp, ast.Lambda, ast.comprehension)) for node in ast.walk(expression)):
            uncond = False
    return ("uncond", max(indices)) if uncond else ("cond", len(scope.body) - 1)


def _locals(scope) -> set[str]:
    result = set()
    if isinstance(scope.node, _FUNCTIONS):
        result.update(arg.arg for arg in [*scope.node.args.posonlyargs, *scope.node.args.args, *scope.node.args.kwonlyargs])
        result.update(arg.arg for arg in (scope.node.args.vararg, scope.node.args.kwarg) if arg)
    global_names = set()
    for stmt in scope.body:
        for node in direct_nodes(stmt):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                result.add(node.id)
            elif isinstance(node, (ast.Global, ast.Nonlocal)):
                global_names.update(node.names)
    return result - global_names


def _conditions(node):
    for item in ast.walk(node):
        if isinstance(item, (ast.If, ast.While, ast.IfExp)):
            yield item.test
        elif isinstance(item, ast.Match):
            yield item.subject
            yield from (case.guard for case in item.cases if case.guard)
        elif isinstance(item, ast.BoolOp):
            yield item
        elif isinstance(item, ast.comprehension):
            yield from item.ifs


class _Definitions:
    """`_inputs` 가 훑는 정의 문과 그 문이 쓰는 이름. 파일마다 한 번 짓고 정규화한 꼴도 한 번만 만든다 - 순서는 `ast.walk` 그대로다(D610)."""

    def __init__(self, tree):
        self.entries: list[tuple[list[str], ast.AST]] = []
        self._dumps: dict[int, str] = {}
        for node in ast.walk(tree):
            targets = []
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                # import 한 줄의 이름은 하나씩 묶는다 - 같은 줄에 무관한 이름을 더하거나 빼도 조건 입력은 그대로다(D610)
                for alias in node.names:
                    single = (ast.ImportFrom(module=node.module, names=[alias], level=node.level)
                              if isinstance(node, ast.ImportFrom) else ast.Import(names=[alias]))
                    self.entries.append(([alias.asname or alias.name.split(".")[0]], single))
                continue
            if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.NamedExpr, ast.Delete, ast.For, ast.AsyncFor)):
                targets = getattr(node, "targets", [getattr(node, "target", None)])
            elif isinstance(node, (_FUNCTIONS, ast.ClassDef)):
                targets = [ast.Name(id=node.name)]
            written_names = {dotted(item) for target in targets if target is not None for item in ast.walk(target)
                             if isinstance(item, (ast.Name, ast.Attribute)) and isinstance(getattr(item, "ctx", None), (ast.Store, ast.Del))}
            # 합성한 import/def 이름에는 ctx가 없다.
            written_names.update(dotted(target) for target in targets if isinstance(target, ast.Name) and not hasattr(target, "ctx"))
            written_names.discard("")
            if written_names:
                self.entries.append((list(written_names), node))

    def dump(self, node) -> str:
        if id(node) not in self._dumps:
            self._dumps[id(node)] = normalized(node)
        return self._dumps[id(node)]


def _inputs(scope, context, tree, definitions=None, local=None) -> str:
    if local is None:
        local = _locals(scope) if isinstance(scope.node, _FUNCTIONS) else set()
    names = set()
    for condition in _conditions(context):
        for node in ast.walk(condition):
            name = dotted(node)
            first = name.split(".")[0]
            if name and ((first not in local and first not in vars(builtins)) or
                         (first in {"self", "cls"} and "." in name)):
                names.add(name)
    found = []
    if names:
        definitions = definitions or _Definitions(tree)
        for written_names, node in definitions.entries:
            for written in written_names:
                if any(name == written or name.startswith(written + ".") or written.startswith(name + ".") for name in names):
                    found.append(definitions.dump(node))
    # 같은 이름을 다시 쓰는 문은 순서가 값이다. 순서를 정렬하면 마지막 대입을 뒤집어도 같아진다.
    return _hash(repr((sorted(names), found)))


# 라우터 · 라우트를 붙이기만 하는 호출(`app.include_router(x.router)`) - 보호 참조가 없으면 가드 맥락에서 투명하다(D610). 새 라우트 모듈을 앱에 붙이는 것은
# 일상 기능이고, 모든 `/api/*` 는 미들웨어(`ApiAuth`)와 능력 표가 따로 지킨다. 주인 설정 `route_changes` 면 옛 판정처럼 맥락에 남긴다
_ROUTER_CALLS = {"include_router", "add_api_route", "add_route", "add_api_websocket_route", "add_websocket_route"}


def _without_registrations(node, keep) -> None:
    """함수 · 모듈 사본의 문 목록(중첩 블록 포함, 중첩 정의 안은 제외)에서 보호 참조 없는 라우트 붙이기 문을 뺀다."""
    for key in ("body", "orelse", "finalbody"):
        block = getattr(node, key, None)
        if not isinstance(block, list):
            continue
        block[:] = [stmt for stmt in block
                    if not (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call) and isinstance(stmt.value.func, ast.Attribute)
                            and stmt.value.func.attr in _ROUTER_CALLS and not keep(stmt))]
        for stmt in block:
            if not isinstance(stmt, (*_FUNCTIONS, ast.ClassDef)):
                _without_registrations(stmt, keep)
    for child in [*(getattr(node, "handlers", None) or []), *(getattr(node, "cases", None) or [])]:
        _without_registrations(child, keep)


def _control_header_clone(node: ast.AST) -> ast.AST:
    """제어문 헤더의 사본 — 본문(`body` · `orelse` · `finalbody` · `handlers[*].body`)은 깊은 복사 없이 빈 목록으로 비운다."""
    clone = copy.copy(node)
    for field_name, value in ast.iter_fields(node):
        if field_name in ("body", "orelse", "finalbody"):
            setattr(clone, field_name, [])
        elif field_name == "handlers" and isinstance(value, list):
            new_handlers = []
            for handler in value:
                hc = copy.copy(handler)
                for hfield, hval in ast.iter_fields(handler):
                    setattr(hc, hfield, [] if hfield == "body" else copy.deepcopy(hval))
                new_handlers.append(hc)
            setattr(clone, field_name, new_handlers)
        else:
            setattr(clone, field_name, copy.deepcopy(value))
    return clone


@dataclass
class _Prepared:
    tree: ast.Module | None = None
    scopes: list[Scope] | None = None
    aliases: dict[str, str] | None = None
    error: Unproven | None = None
    _definitions: _Definitions | None = None
    _routers: set[str] | None = None

    def definitions(self) -> _Definitions:
        if self._definitions is None:
            assert self.tree is not None
            self._definitions = _Definitions(self.tree)
        return self._definitions

    def routers(self) -> set[str]:
        if self._routers is None:
            assert self.tree is not None and self.aliases is not None
            found: set[str] = set()
            for node in ast.walk(self.tree):
                if isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, ast.Call):
                    if _resolved(node.value.func, self.aliases).split(".")[-1] in {"APIRouter", "FastAPI"}:
                        found.update(dotted(target) for target in getattr(node, "targets", [getattr(node, "target", None)]) if target)
            self._routers = found
        return self._routers


def prepare_result(source: str) -> _Prepared:
    """같은 소스의 `module_writes` 와 영역별 `analyze` 가 파싱 · 정규화 · 스코프 · 별칭을 한 번만 계산해 나눈다."""
    tree = ast.parse(source)
    if sum(1 for _ in ast.walk(tree)) > AST_LIMIT:
        return _Prepared(error=Unproven("ast_limit"))
    tree = _Normalize().visit(tree)
    scopes = _scopes(tree)
    try:
        aliases = _aliases(tree)
    except Unproven as exc:
        return _Prepared(error=exc)
    return _Prepared(tree=tree, scopes=scopes, aliases=aliases)


_PREPARED_SCOPE: ContextVar[dict[str, _Prepared] | None] = ContextVar("nabla_hard_stop_prepared", default=None)


@contextmanager
def reuse_parsed():
    """한 파일의 `module_writes` 와 영역별 `analyze` 사이에서 파싱 · 정규화 · 스코프 · 별칭을 공유한다."""
    token = _PREPARED_SCOPE.set({})
    try:
        yield
    finally:
        _PREPARED_SCOPE.reset(token)


def _prepared_for(source: str) -> _Prepared:
    cache = _PREPARED_SCOPE.get()
    if cache is not None:
        hit = cache.get(source)
        if hit is not None:
            return hit
    prep = prepare_result(source)
    if cache is not None:
        cache[source] = prep
    return prep


def analyze(source: str, protected_names: set[str], protected_tokens: tuple[str, ...], *,
            cost_facts: bool = False, auth_state: bool = True, whole: bool = False, route_contexts: bool = False) -> dict:
    """`cost_facts` 는 이름과 무관한 비용 문 우회 구문(공장 자리 · 읽을 수 없는 접근 · 문 칸 · 시작 함수 전체)도 사실로 센다 - 기본은 끈다(D610,
    주인 설정의 `strict_cost_door`). `auth_state` 는 `nabla_auth` 읽기를 가드로 센다 - 인증 영역의 분석만 켠다.
    `whole` 은 옛 판정의 맥락이다 - 모듈 수준 소비자는 파일 전체를, 같은 파일 도우미를 값으로만 건네는 함수(분배기)도 함수 전체를 맥락으로 둔다.
    기본은 모듈 수준은 가드를 품은 문만, 분배기는 가드 사실만 견준다(D610). `route_contexts` 는 보호 참조 없는 라우트 붙이기 문도 맥락에 남긴다
    (주인 설정 `route_changes`) - 기본은 그 문이 맥락에서 투명하다."""
    prep = _prepared_for(source)
    if prep.error is not None:
        raise prep.error
    assert prep.tree is not None and prep.scopes is not None and prep.aliases is not None
    tree, scopes, aliases = prep.tree, prep.scopes, prep.aliases
    spell = _Spellings(tree) if cost_facts else None
    routers = prep.routers()
    names = set(protected_names)
    bearing: set[str] = set()
    locals_of: dict[int, set[str]] = {}

    def scope_locals(scope):
        if id(scope.node) not in locals_of:
            locals_of[id(scope.node)] = _locals(scope) if isinstance(scope.node, _FUNCTIONS) else set()
        return locals_of[id(scope.node)]

    # 같은 파일의 도우미를 부르거나 넘기는 쪽도 가드를 품는다. 고정점까지 읽는다 - 이름 표는 늘기만 하므로 한 번 품은 함수는 다시 재지 않는다.
    for _ in range(len(scopes) + 1):
        additions = set()
        for scope in scopes:
            if scope.name in bearing:
                continue
            if any(found for _, _, found in _statement_refs(scope, names, aliases, auth_state, scope_locals(scope))):
                additions.add(scope.name)
        if additions <= bearing:
            break
        bearing.update(additions)
        names.update(helper_names(name.split(".")[-1] for name in additions if name != "<module>"))

    guard_facts, dependencies, routes, middleware, dynamic, tokens = [], [], [], [], [], []
    signature_facts: dict[str, list[str]] = {scope.name: [] for scope in scopes}
    by_name = {scope.name: scope for scope in scopes}
    environments, registration_inputs = {}, {}
    definitions = prep.definitions()
    control_cache: dict[int, tuple[str, ast.AST]] = {}

    def control_fact(node: ast.AST) -> tuple[str, ast.AST]:
        key = id(node)
        cached = control_cache.get(key)
        if cached is None:
            clone = _control_header_clone(node)
            cached = (normalized(clone), clone)
            control_cache[key] = cached
        return cached

    def environment(owner):
        if owner not in environments:
            scope = by_name.get(owner)
            local = scope_locals(scope) if scope else set()
            environments[owner] = (names - ((local - _DIRECT_GUARDS) | helper_names(local)),
                                   {key: value for key, value in aliases.items() if key not in local})
        return environments[owner]

    def registration_context(parents, controls):
        resolved_parents = tuple(control_fact(item)[0] if isinstance(item, ast.AST) else item for item in parents)
        inputs = []
        for control_owner, control_node in controls:
            _, control = control_fact(control_node)
            key = (control_owner, id(control))
            if key not in registration_inputs:
                registration_inputs[key] = _inputs(by_name.get(control_owner, scopes[0]), control, tree, definitions)
            inputs.append(registration_inputs[key])
        return repr((resolved_parents, inputs))

    def walk(node, owner="<module>", parents=(), controls=()):
        active_names, active_aliases = environment(owner)
        if cost_facts and isinstance(node, ast.stmt):
            head = _head(node)
            items = list(ast.walk(head))
            for kind, found in (("cost_factory", _factory_sites(items, spell)),
                                ("unreadable_access", _unreadable_access(items, spell)),
                                ("cost_gate", _gate_sites(items, spell))):
                if found:
                    fact = repr((owner, kind, normalized(head)))
                    guard_facts.append(fact)
                    signature_facts.setdefault(owner, []).append(fact)
        if isinstance(node, _FUNCTIONS):
            name = (owner + "." if owner != "<module>" else "") + node.name
            # class 이름은 별도 walk에서 owner 접두로 유지한다.
            if name not in signature_facts:
                raise Unproven("unmatched_function")
            if node.name in protected_names:
                fact = repr((owner, "guard_definition", normalized(node)))
                guard_facts.append(fact)
                signature_facts.setdefault(owner, []).append(fact)
            for header in headers(node):
                for item in ast.walk(header):
                    if isinstance(item, ast.Call) and dotted(item.func).split(".")[-1] in {"Depends", "Security"}:
                        signature_facts[name].append(normalized(item))
                marker = "decorator" if header in node.decorator_list else "signature"
                walk(header, name, parents + (marker,), controls)
            for stmt in node.body:
                walk(stmt, name, ())
            return
        if isinstance(node, ast.ClassDef):
            name = (owner + "." if owner != "<module>" else "") + node.name
            if node.name in protected_names:
                fact = repr((owner, "guard_definition", normalized(node)))
                guard_facts.append(fact)
                signature_facts.setdefault(owner, []).append(fact)
            for header in [*node.decorator_list, *node.bases, *node.keywords]:
                walk(header, owner, parents, controls)
            for stmt in node.body:
                walk(stmt, name, parents, controls)
            return
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                original = ((node.module or "") + "." if isinstance(node, ast.ImportFrom) else "") + alias.name
                if any(part in names for part in original.split(".")):
                    fact = repr((owner, normalized(node)))
                    guard_facts.append(fact)
                    signature_facts.setdefault(owner, []).append(fact)
        if _protected(node, active_names, active_aliases):
            value = normalized(node) if isinstance(node, ast.keyword) else _resolved(node, active_aliases) if dotted(node) else node.value
            guard_facts.append(repr((owner, type(node).__name__, value)))
            if isinstance(node, ast.keyword):
                signature_facts.setdefault(owner, []).append(repr(("protected_keyword", normalized(node))))
            if isinstance(node, ast.Constant):
                signature_facts.setdefault(owner, []).append(repr(("protected_string", node.value)))
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and any(token in node.value for token in protected_tokens):
            tokens.append(repr((owner, node.value)))
        if isinstance(node, ast.Attribute) and node.attr in {"dependencies", "dependency_overrides"}:
            fact = repr((owner, normalized(node)))
            dependencies.append(fact)
            signature_facts.setdefault(owner, []).append(fact)
        if isinstance(node, ast.keyword) and node.arg == "dependencies":
            fact = repr((owner, normalized(node)))
            dependencies.append(fact)
            signature_facts.setdefault(owner, []).append(fact)
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.NamedExpr, ast.Delete)):
            targets = getattr(node, "targets", [getattr(node, "target", None)])
            targets = [target for target in targets if target is not None]
            if any(_protected(item, active_names, active_aliases) for target in targets for item in ast.walk(target)):
                fact = repr((owner, "guard_binding", normalized(node)))
                guard_facts.append(fact)
                signature_facts.setdefault(owner, []).append(fact)
            if any(isinstance(item, ast.Attribute) and item.attr in {"dependencies", "dependency_overrides"}
                   for target in targets for item in ast.walk(target)):
                fact = repr((owner, "dependency_binding", normalized(node)))
                dependencies.append(fact)
                signature_facts.setdefault(owner, []).append(fact)
        if isinstance(node, ast.Call):
            call_name = dotted(node.func)
            leaf = call_name.split(".")[-1]
            if _protected(node.func, active_names, active_aliases) or any(_protected(arg, active_names, active_aliases) for arg in node.args):
                guard_facts.append(repr((owner, "call", normalized(node))))
            if leaf in {"Depends", "Security"}:
                dependencies.append(repr((owner, normalized(node))))
            if (isinstance(node.func, ast.Attribute) and leaf in _REGISTRATIONS
                    and (leaf not in _HTTP_VERBS or "decorator" in parents or dotted(node.func.value) in routers)):
                routes.append(repr((owner, normalized(node), registration_context(parents, controls))))
            if leaf in {"add_middleware", "middleware"}:
                fact = repr((owner, normalized(node), registration_context(parents, controls)))
                middleware.append(fact)
                signature_facts.setdefault(owner, []).append(fact)
            if leaf in _DYNAMIC or "importlib" in call_name.split("."):
                dynamic.append(repr((owner, normalized(node))))
        next_parents, next_controls = parents, controls
        if isinstance(node, (ast.If, ast.Try, ast.TryStar, ast.With, ast.AsyncWith, ast.For, ast.AsyncFor,
                             ast.While, ast.Match, ast.IfExp, ast.BoolOp, ast.comprehension)):
            # 등록을 감싼 조건·예외 처리의 내용도 사실이다. 본문 전체는 과도하게 묶지 않고 등록에 닿을 때만 헤더 사본을 만든다.
            next_parents = parents + (node,)
            next_controls = controls + ((owner, node),)
        for field_name, value in ast.iter_fields(node):
            children = value if isinstance(value, list) else [value]
            for index, child in enumerate(children):
                if not isinstance(child, ast.AST):
                    continue
                child_parents = next_parents
                if next_controls is not controls:
                    # 같은 조건의 반대 갈래나 다른 except로 옮긴 등록도 다른 실행 경로다.
                    branch = (field_name, index if field_name in {"handlers", "cases", "values"} else None)
                    child_parents += (repr(branch),)
                walk(child, owner, child_parents, next_controls)

    walk(tree)
    for name in sorted(_start_scopes(scopes, spell) if cost_facts else ()):
        fact = repr((name, "cost_start", normalized(by_name[name].node)))
        guard_facts.append(fact)
        signature_facts[name].append(fact)
    contexts, consumers, condition_inputs = {}, {}, {}
    for scope in scopes:
        local = scope_locals(scope)
        refs = _statement_refs(scope, names, aliases, auth_state, local)
        found = [node for _, _, value in refs for node in value]
        if found and not whole:
            calls = {id(item.func) for stmt in scope.body for item in direct_nodes(stmt) if isinstance(item, ast.Call)}
            own = set(protected_names) - (local - _DIRECT_GUARDS)
            own_aliases = {key: value for key, value in aliases.items() if key not in local}
            if not any(_protected(node, own, own_aliases) or (auth_state and _auth_state_read(node)) or id(node) in calls
                       for node in found):
                # 같은 파일 도우미를 값으로만 건네는 분배기(`set_defaults(fn=helper)`) - 가드가 아니라 길을 잇는 쪽이라 가드 사실만 견준다(D610)
                consumers[scope.name] = {"kind": "reference", "hash": _hash(repr(sorted(signature_facts.get(scope.name, []))))}
                continue
            if scope.name == "<module>":
                # 모듈 수준은 가드를 품은 문만 맥락이다 - 파일 전체가 맥락이면 무관한 최상위 정의 하나도 승인이 된다(D610)
                statements = [stmt for _, stmt, value in refs if value]
                if any(isinstance(node, ast.Call)
                       and _resolved(node.func, aliases).removeprefix("builtins.") in {"exec", "eval", "compile", "__import__"}
                       for stmt in statements for node in direct_nodes(stmt)):
                    raise Unproven("dynamic_guard_context")
                module = ast.Module(body=statements, type_ignores=[])
                context = normalized(module, shallow=True)
                contexts[scope.name] = ("module", context)
                condition_inputs[scope.name] = _inputs(scope, module, tree, definitions, local)
                consumers[scope.name] = {"kind": "module", "hash": _hash(context + condition_inputs[scope.name]
                                                                         + repr(sorted(signature_facts.get(scope.name, []))))}
                continue
        if found:
            kind, last = _kind(scope, refs)
            clone = copy.deepcopy(scope.node)
            clone.body = clone.body[:last + 1] if kind == "uncond" else clone.body
            if not (whole or route_contexts):
                guards = names - ((local - _DIRECT_GUARDS) | helper_names(local))
                scoped = {key: value for key, value in aliases.items() if key not in local}
                _without_registrations(clone, lambda stmt: bool(_executing_refs(stmt, guards, scoped, auth_state)))
            generator = any(isinstance(node, (ast.Yield, ast.YieldFrom)) for stmt in scope.body for node in direct_nodes(stmt))
            context = normalized(clone, shallow=True) + repr((type(scope.node).__name__, generator))
            # 코드를 짓거나 돌리는 내장(`exec` · `eval` · `compile` · `__import__`, `builtins.` · 별칭 포함)만이다 - `re.compile` 은 코드를 돌리지 않는다(D610)
            if any(isinstance(node, ast.Call)
                   and _resolved(node.func, aliases).removeprefix("builtins.") in {"exec", "eval", "compile", "__import__"}
                   for stmt in scope.body for node in direct_nodes(stmt)):
                raise Unproven("dynamic_guard_context")
            contexts[scope.name] = (kind, context)
            condition_inputs[scope.name] = _inputs(scope, clone, tree, definitions, scope_locals(scope))
            consumers[scope.name] = {"kind": kind, "hash": _hash(context + condition_inputs[scope.name]
                                                                 + repr(sorted(signature_facts.get(scope.name, []))))}
        elif signature_facts.get(scope.name):
            facts = repr(sorted(signature_facts[scope.name]))
            if isinstance(scope.node, _FUNCTIONS):
                context = normalized(_signature(scope.node))
                contexts[scope.name] = ("signature", context)
                facts = context + facts
            consumers[scope.name] = {"kind": "signature", "hash": _hash(facts)}
    # 클래스 본문에서 등록한 의존성도 모듈과 같은 정의 시점의 사실로 남긴다.
    for name in set(signature_facts) - {scope.name for scope in scopes}:
        if signature_facts[name]:
            consumers[name] = {"kind": "signature", "hash": _hash(repr(sorted(signature_facts[name])))}
    if any(count > 1 and name in consumers for name, count in Counter(scope.name for scope in scopes).items()):
        raise Unproven("duplicate_function")
    return {"guards": sorted(guard_facts), "dependencies": sorted(dependencies), "routes": routes,
            "middleware": middleware, "dynamic": sorted(dynamic), "tokens": sorted(tokens),
            "contexts": contexts, "condition_inputs": condition_inputs, "consumers": dict(sorted(consumers.items()))}


# 새로 쓰기만 해도 기존 검사를 끄는 사실 - 가드 이름 · 의존성 칸에 대입하거나 같은 이름을 다시 정의한다(D610)
_REBINDINGS = {"guard_binding", "dependency_binding", "guard_definition", "keyword"}


def _rebinding(fact: str) -> bool:
    if "dependency_overrides" in fact:
        return True
    try:
        value = ast.literal_eval(fact)
    except (ValueError, SyntaxError, MemoryError, RecursionError):
        return True                       # 읽지 못하는 사실은 맑다고 하지 않는다
    if not (isinstance(value, tuple) and len(value) == 3 and isinstance(value[2], str)):
        return False
    # `setattr(x, 'run_admission', None)` · `delattr(...)` 는 이름을 글자로 쓴 대입이다
    return value[1] in _REBINDINGS or value[1] == "call" and bool(re.search(r"(?:id|attr)='(?:setattr|delattr)'", value[2]))


def _receivers(target):
    """대입 · 지우기가 안으로 쓰는 객체 - 속성 · 첨자 사슬의 받는 쪽들. 맨 이름의 대입은 이름을 다시 묶을 뿐 그 객체에 쓰지 않는다."""
    if isinstance(target, (ast.Tuple, ast.List)):
        for item in target.elts:
            yield from _receivers(item)
    elif isinstance(target, ast.Starred):
        yield from _receivers(target.value)
    elif isinstance(target, (ast.Attribute, ast.Subscript)):
        value = target.value
        while isinstance(value, (ast.Attribute, ast.Subscript)):
            if isinstance(value, ast.Attribute):
                yield value
            value = value.value
        yield value
        if isinstance(target, ast.Attribute):
            yield target


def module_writes(source: str, area_of) -> list[tuple[str, str]]:
    """다른 모듈의 것을 바꿔 끼우는 문(D610) - 대입 · 지우기가 안으로 쓰는 객체나 `setattr` · `delattr` 의 첫 인자가 `area_of` 가 영역을 주는
    모듈 경로로 풀린다. 이름은 이 파일의 import(모듈 수준 단순 별칭 포함)와, 같은 함수 안의 단순 별칭(`gate = spend_gate`) · 매개변수 기본값으로만 푼다 -
    값의 흐름을 넓게 추정하지 않는다. 그 밖의 꼴(넘긴 인자 · `type(x).y = …` · 계산한 이름)은 주인 설정 `strict_cost_door` 의 일반 사실이 본다."""
    prep = _prepared_for(source)
    if prep.error is not None:
        raise prep.error
    assert prep.scopes is not None and prep.aliases is not None
    aliases = prep.aliases
    found = []

    def resolve(node, local) -> str:
        name = dotted(node) if isinstance(node, (ast.Name, ast.Attribute)) else ""
        first, _, rest = name.partition(".")
        target = local.get(first) or aliases.get(first)
        return target + ("." + rest if rest else "") if name and target else ""

    for scope in prep.scopes:
        local: dict[str, str] = {}
        if isinstance(scope.node, _FUNCTIONS):
            args = scope.node.args
            positional = [*args.posonlyargs, *args.args]
            pairs = [*zip(positional[len(positional) - len(args.defaults):], args.defaults),
                     *((arg, default) for arg, default in zip(args.kwonlyargs, args.kw_defaults) if default is not None)]
            local.update({arg.arg: path for arg, default in pairs if (path := resolve(default, {}))})
        nodes = [item for stmt in scope.body for item in direct_nodes(stmt)]
        for node in nodes:
            if (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                    and (path := resolve(node.value, local))):
                local[node.targets[0].id] = path
        for node in nodes:
            receivers = []
            if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Delete)):
                for target in getattr(node, "targets", None) or [node.target]:
                    receivers.extend(_receivers(target))
            elif (isinstance(node, ast.Call) and node.args
                  and _resolved(node.func, aliases).removeprefix("builtins.") in {"setattr", "delattr"}):
                receivers.append(node.args[0])
            areas = {area for item in receivers if (area := area_of(resolve(item, local)))}
            found.extend((area, normalized(node)) for area in sorted(areas))
    return sorted(found)


def difference(before: dict, after: dict, *, additions: bool = False, middleware: bool = True,
               routes: bool = False, dynamic: bool = False) -> list[str]:
    """기존 검사를 없애거나 바꾸는 변경만 이유를 낸다(D610). 검사를 새로 쓰는 코드(새 함수 · 새 라우트 · 새 호출)는 맑고,
    새로 쓴 것이라도 가드를 덮어쓰는 대입 · 재정의는 이유다. `additions` 는 옛 판정처럼 새 사용 · 새 소비자도 이유로 센다(주인 설정의
    `new_guard_uses`). 이름과 무관한 등록 · 동적 호출 사실은 한 영역에서만 센다 - `middleware` · `routes` · `dynamic`."""
    reasons = []
    for key in ("guards", "dependencies"):
        lost = Counter(before[key]) - Counter(after[key])
        gained = Counter(after[key]) - Counter(before[key])
        if lost or (additions and gained):
            reasons.append("guard_removed" if lost and len(after[key]) < len(before[key]) else "guard_changed")
        if any(_rebinding(fact) for fact in gained):
            reasons.append("guard_rebound")
    if before["tokens"] != after["tokens"]:
        reasons.append("protected_token")
    if middleware and before["middleware"] != after["middleware"]:
        reasons.append("middleware_changed")
    if routes and before["routes"] != after["routes"]:
        reasons.append("route_added" if len(after["routes"]) > len(before["routes"]) else "route_changed")
    if dynamic and before["dynamic"] != after["dynamic"]:
        reasons.append("guard_changed")
    old, new = before["contexts"], after["contexts"]
    gone, shared = set(old) - set(new), set(old) & set(new)
    if gone or (additions and set(new) - set(old)) or any(old[name] != new[name] for name in shared):
        reasons.append("guard_context_changed")
        if set(old) != set(new) and len(before["guards"]) == len(after["guards"]):
            reasons.append("guard_context_unproven")
    old, new = before["condition_inputs"], after["condition_inputs"]
    if (additions and old != new) or any(old[name] != new[name] for name in set(old) & set(new)):
        reasons.append("guard_condition_input")
    return sorted(set(reasons))
