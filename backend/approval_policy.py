"""승인 정책 파일과 순수 행동 분류기. 문자열 추정은 벤더 권한·샌드박스를 대신하지 않는다."""
from __future__ import annotations

import copy
import fnmatch
import json
import re
from pathlib import Path

from backend import api_auth, atomic_io, filelock, safepath

CATEGORIES = ("delete", "external_send", "payment", "credential_use")
WAIT_SEC = 86400            # 사람의 답을 기다리는 시간. 그동안 단계의 시계는 서므로(`executor/step_clock.py`) 늦은 답이 일을 끊지 않게 하루로 둔다. Task 의 시작 승인(D551)과 같다
DEFAULT = {"mode": "none", "categories": dict.fromkeys(CATEGORIES, True), "rules": [], "timeout_sec": WAIT_SEC}
RULE_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")
# 행동의 `tool`(사람 · 기록에 보이는 이름)이 원래 이름이 아닐 때(#219 리뷰 h — 넘긴 MCP 토큰이 든 이름은 가린 이름 · 만든 이름으로 보인다) 정책이 대신 읽는 칸 둘.
# `HIDDEN_NAME` 은 같은 프로세스 안에서만 있는 비공개 칸이고 값은 `HiddenName` 이다. `NAME_VERDICT` 는 그 이름을 프로세스 밖으로 보낼 때(CLI 의 승인 클라이언트 → 서버)
# 이름 대신 싣는 판정 `{"categories": [...], "rules": [...]}` 이다. 둘 다 이름의 글자는 담지 않는다
HIDDEN_NAME = "_policy_name"
NAME_VERDICT = "name_verdict"
_warned: dict[Path, tuple | None] = {}
TOOLS = {
    "delete": "delete remove rm drop destroy purge trash erase unlink wipe".split(),
    "external_send": "send post publish upload share email mail message tweet comment reply push webhook notify invite".split(),
    "payment": "pay payment purchase checkout buy order charge invoice subscribe subscription billing transfer refund wallet".split(),
    "credential_use": "credential credentials secret token password apikey keychain vault login auth".split(),
}


def path() -> Path:
    return api_auth.root() / "config" / "approval.json"


def validate(doc: dict) -> dict:
    if not isinstance(doc, dict) or set(doc) - {*DEFAULT, "updated_at", "updated_by", "warning"}:
        raise ValueError("Invalid approval policy fields")
    if doc.get("mode") not in {"all", "auto", "none"}:
        raise ValueError("Approval mode must be all, auto or none")
    cats = doc.get("categories")
    if not isinstance(cats, dict) or set(cats) != set(CATEGORIES) or any(type(v) is not bool for v in cats.values()):
        raise ValueError("Approval categories must contain four boolean switches")
    timeout = doc.get("timeout_sec")
    if type(timeout) is not int or not 1 <= timeout <= 86400:
        raise ValueError("Approval timeout must be 1 to 86400 seconds")
    rules = doc.get("rules")
    if not isinstance(rules, list) or len(rules) > 100:
        raise ValueError("Approval rules must be a list of at most 100 rules")
    seen = set()
    for rule in rules:
        if not isinstance(rule, dict) or set(rule) != {"id", "label", "enabled", "tools", "commands", "paths"}:
            raise ValueError("Invalid approval rule fields")
        ident = rule["id"]
        if not isinstance(ident, str) or not RULE_ID.fullmatch(ident) or ident in seen:
            raise ValueError("Approval rule IDs must be unique")
        seen.add(ident)
        if not isinstance(rule["label"], str) or len(rule["label"]) > 200 or type(rule["enabled"]) is not bool:
            raise ValueError("Invalid approval rule label or switch")
        for field in ("tools", "commands", "paths"):
            values = rule[field]
            if not isinstance(values, list) or len(values) > 100 or any(not isinstance(v, str) or not v.strip() or len(v) > 1024 for v in values):
                raise ValueError("Rule patterns must be nonempty strings")
    return {k: copy.deepcopy(doc[k]) for k in DEFAULT}


_LOAD_CACHE: dict[str, tuple[bytes, dict]] = {}


def _default_policy(*, warning: str | None = None) -> dict:
    return {"mode": "none", "categories": dict.fromkeys(CATEGORIES, True), "rules": [], "timeout_sec": WAIT_SEC, "warning": warning}


def _clone_policy(doc: dict) -> dict:
    return {
        **doc,
        "categories": dict(doc["categories"]),
        "rules": [
            {
                **r,
                "tools": list(r["tools"]),
                "commands": list(r["commands"]),
                "paths": list(r["paths"]),
            }
            for r in doc["rules"]
        ],
    }


def load() -> dict:
    target = path()
    key = str(target)
    try:
        raw = target.read_bytes()
    except FileNotFoundError:
        _LOAD_CACHE.pop(key, None)
        return _default_policy()
    except OSError:
        raw = None
    if raw is not None:
        cached = _LOAD_CACHE.get(key)
        if cached is not None and cached[0] == raw:
            return _clone_policy(cached[1])
    try:
        text = raw.decode("utf-8") if raw is not None else target.read_text(encoding="utf-8")
        doc = json.loads(text)
        result = validate(doc)
        _warned.pop(target, None)
        full = {**result, "updated_at": doc.get("updated_at"), "updated_by": doc.get("updated_by"), "warning": None}
        if raw is not None:
            if len(_LOAD_CACHE) > 32:
                _LOAD_CACHE.clear()
            _LOAD_CACHE[key] = (raw, _clone_policy(full))
        return full
    except FileNotFoundError:
        _LOAD_CACHE.pop(key, None)
        return _default_policy()
    except (OSError, ValueError, TypeError, RecursionError):
        _LOAD_CACHE.pop(key, None)
        result = _default_policy(warning="Approval policy is unreadable or invalid; approvals are off (track only)")
        try:
            stat = target.stat()
            stamp = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            stamp = None
        if target not in _warned or _warned[target] != stamp:
            from backend import audit

            _warned[target] = stamp
            audit.record("policy_warning", result["warning"], actor={"type": "system", "id": "policy"}, policy=result)
        return result


def save(doc: dict, proof: dict) -> dict:
    result = {**validate(doc), "updated_at": proof["at"], "updated_by": proof.get("session") or proof["by"]}
    target = path()
    with filelock.exclusive(target.parent / "approval.lock"):
        atomic_io.write_json(target, result, mode=0o600)
    _LOAD_CACHE.pop(str(target), None)
    _warned.pop(target, None)
    from backend import audit

    audit.record("policy_saved", "Approval policy saved", actor=audit.actor(proof), policy=result)
    return {**result, "warning": None}


def _tokens(text: str) -> set[str]:
    normalized = re.sub(r"([a-z])([A-Z])", r"\1 \2", text).lower()
    normalized = re.sub(r"\bapi[ _-]+key\b", "apikey", normalized)
    # 원래 단어도 보존한다. PayPal·AuTh 같은 표기가 대소문자 처리 때문에 사라지면 안 된다.
    return set(re.findall(r"[a-z0-9]+", normalized)) | set(re.findall(r"[a-z0-9]+", text.lower()))


def _secret_path(value: str) -> bool:
    """이름이 비밀 파일인가. 적힌 이름과 Windows 가 실제로 여는 이름(`safepath.opened_path` - `.env::$DATA` · `.env.` 는 `.env` 다)을 **둘 다** 본다. 여는 이름만 보면
    `HEAD:server.pem` 이나 macOS · Linux 의 `backup-10:00.key` 처럼 `:` 뒤에 표지가 있는 이름을 놓친다."""
    value = value.replace("\\", "/")
    return any(_secret_name(name) for name in {value, safepath.opened_path(value)})


def _secret_name(value: str) -> bool:
    """`/` 로 이은 경로의 이름이 비밀 파일의 것인가. 8.3 짧은 이름은 원래 이름을 모르므로 파일 이름이면 비밀로 본다 - 한 번 더 묻는 쪽이다. 폴더의 짧은 이름은
    임시 폴더(`C:\\Users\\LONGNA~1\\…`)에 흔해 `.ssh` · `.aws` 의 것만 본다."""
    value = value.lower().rstrip("/")
    value = value[2:] if value[1:2] == ":" else value                    # `C:.env` 는 그 드라이브의 지금 폴더에 있는 `.env` 다
    folders = value.split("/")
    name = folders[-1]
    return (name == ".env" or name.startswith(".env.") or any(fnmatch.fnmatchcase(name, p) for p in
            ("*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*", "id_ed25519*")) or
            ".ssh" in folders or any(f.startswith(("ssh~", "aws~")) for f in folders) or value.endswith(".aws/credentials") or name in
            {".netrc", ".npmrc", ".pypirc", ".git-credentials", "auth.json", "credentials.json", ".credentials.json"} or
            (name.endswith(".json") and ("secret" in name or "token" in name)) or safepath.short_name(name))


def name_categories(tool: str) -> list[str]:
    """도구 이름의 낱말만으로 걸리는 범주(`CATEGORIES` 순서). 정책의 켜짐 · 규칙 · 이름 밖의 칸은 보지 않는다 - `classify` 가 이름에서 읽는 부분 그대로다."""
    tokens = _tokens(tool)
    return [c for c in CATEGORIES if tokens.intersection(TOOLS[c])]


def _tool_matches(tool: str, rule: dict) -> bool:
    """규칙의 `tools` 패턴 하나라도 이 이름에 맞는가(대소문자 무시)."""
    return any(fnmatch.fnmatchcase(tool.lower(), p.lower()) for p in rule.get("tools") or [])


class HiddenName:
    """정책만 읽는 도구 이름 — 보이는 이름(`tool`)이 원래 이름이 아닐 때 행동의 비공개 칸 `HIDDEN_NAME` 에 싣는다(#219 리뷰 h). 넘긴 MCP 토큰이 든 툴 이름은
    사람 · 기록에 가린 이름이나 만든 이름(`mcp_0_0`)으로 보이는데, 예전에는 정책이 그 보이는 이름을 읽어서 가린 꼴이 낱말을 잃거나(만든 이름으로 넘어감) 마지막 가리기가
    표지를 지우면 사용자 규칙 · 위험 범주가 사라져 승인 없이 지나갔다. 그래서 정책은 이 이름이 있으면 보이는 이름을 전혀 읽지 않는다.

    글자는 이 객체 안에만 있다 — repr · str 에 나오지 않고 JSON 으로 바뀌지 않으며(`json.dumps` 는 TypeError), 승인 기록 · 감사는 칸을 골라 옮기므로(`approvals.safe_action`)
    이 칸을 싣지 않는다. 글이 아니라서 가리기(`redact_deep`)도 바꾸지 못한다. 프로세스 밖으로는 `for_server` 가 판정만 옮긴다."""

    __slots__ = ("_name",)

    def __init__(self, name: str) -> None:
        self._name = str(name)

    def __repr__(self) -> str:
        return "HiddenName(<not shown>)"

    __str__ = __repr__

    def categories(self) -> list[str]:
        return name_categories(self._name)

    def matches(self, rule: dict) -> bool:
        return _tool_matches(self._name, rule)

    def verdict(self, policy: dict) -> dict:
        """프로세스 밖으로 보낼 판정 — 이름의 범주와, 이 정책에서 `tools` 패턴이 이름에 맞는 규칙의 id(켜짐은 받는 쪽이 자기 정책으로 본다). 이름의 글자는 없다."""
        return {"categories": self.categories(), "rules": [rule["id"] for rule in policy.get("rules") or [] if self.matches(rule)]}


def for_server(action: dict, policy: dict) -> dict:
    """승인 서버로 보내는 사본(CLI 의 `ApprovalClient`) — 비공개 칸의 이름 대신 이 정책에서의 그 이름의 판정(`NAME_VERDICT`)을 싣는다. 서버는 그 판정을 보이는 이름의
    판정에 더한다(`classify`). 받은 행동은 바꾸지 않는다."""
    hidden = action.get(HIDDEN_NAME)
    sent = {key: value for key, value in action.items() if key != HIDDEN_NAME}
    if isinstance(hidden, HiddenName):
        sent[NAME_VERDICT] = hidden.verdict(policy)
    return sent


def _name_reading(action: dict, tool: str):
    """(이름의 범주, 규칙 하나의 `tools` 패턴이 이름에 맞는가) — 정책이 도구 이름에서 읽는 전부다.

    비공개 칸의 이름(`HiddenName`)이 있으면 그것만 읽고 보이는 이름은 읽지 않는다 — 보이는 이름을 무엇으로 가리든 판정이 원래 이름의 것이다. 서버로 온 판정(`NAME_VERDICT`,
    CLI 의 승인 클라이언트가 보낸 것)은 보이는 이름의 판정에 더하기만 한다 — 요청을 보낸 쪽이 적은 값이라 승인을 덜 묻게 하지는 못한다."""
    hidden = action.get(HIDDEN_NAME)
    if isinstance(hidden, HiddenName):
        return hidden.categories(), hidden.matches
    named = name_categories(tool)
    carried = action.get(NAME_VERDICT)
    if not isinstance(carried, dict):
        return named, lambda rule: _tool_matches(tool, rule)
    extra = {str(c) for c in carried.get("categories") or ()}
    ids = {str(i) for i in carried.get("rules") or ()}
    return [c for c in CATEGORIES if c in named or c in extra], lambda rule: _tool_matches(tool, rule) or rule.get("id") in ids


def classify(action: dict, policy: dict) -> list[str]:
    """켜진 범주와 규칙만 반환한다. 입력을 바꾸거나 I/O 를 하지 않는다. 이름은 `_name_reading` 으로 읽는다(보이는 이름이 원래 이름이 아닐 수 있다)."""
    tool = str(action.get("tool") or "")
    named, tool_rule = _name_reading(action, tool)
    command = str(action.get("command") or "")
    paths = [str(p).replace("\\", "/") for p in action.get("paths") or []]
    hints = action.get("annotations") or {}
    flags = {c: c in named for c in CATEGORIES}
    flags["delete"] |= action.get("kind") == "delete" or hints.get("destructiveHint") is True
    flags["external_send"] |= hints.get("openWorldHint") is True and hints.get("readOnlyHint") is not True
    flags["payment"] |= bool(_tokens(str(action.get("server") or "")).intersection({"stripe", "paypal", "toss", "kakaopay", "paddle"}))
    flags["credential_use"] |= any(_secret_path(p) for p in paths)
    patterns = {
        "delete": r"\b(?:rm|rmdir|del|erase|rd|Remove-Item|ri|shred|format)\b|\bgit\s+(?:clean\b|reset\s+[^\n;]*--hard\b|push\s+[^\n;]*(?:--force(?:-with-lease)?\b|-f\b|--delete\b))|\b(?:DROP|TRUNCATE)\b|\bDELETE\s+FROM\b",
        "external_send": r"\bgit\s+push\b|\b(?:scp|sftp|ssh|nc|Send-MailMessage|sendmail)\b|\brsync\b(?:[^\n;]*[^\S\n])?\S[^\s:]*:\S|\bgh\s+(?:(?:pr|issue)\s+create\b|\S+\s+comment\b|release\s+upload\b)|\b(?:npm\s+publish|twine\s+upload|docker\s+push)\b|\bvercel(?:\s+deploy)?(?:\s|$)|\bwget\b[^\n;]*--post|\bInvoke-(?:RestMethod|WebRequest)\b[^\n;]*(?:-Method\s+(?:Post|Put|Patch|Delete)\b|-Body\b|-InFile\b)|\bcurl\b[^\n;]*(?:--data\S*|-d\b|--upload-file\b|-X\s*(?:POST|PUT|PATCH|DELETE)\b)",
        "payment": r"\bstripe\b",
        "credential_use": r"\bgh\s+auth\s+token\b|\bprintenv\b|(?:^|[;&|]\s*)\s*env\s*(?:$|[;&|])|\bGet-ChildItem\s+env:|\bcmdkey\b|\bsecurity\s+find-\S+|\bGet-StoredCredential\b|\b(?:op|vault)\s+read\b|\baws\s+sts\b",
    }
    for category, pattern in patterns.items():
        flags[category] |= bool(re.search(pattern, command, re.I))
    flags["external_send"] |= bool(re.search(r"\bcurl\b[^\n;]*(?:-F|-T)(?:\s|\S)", command))
    reasons = [c for c in CATEGORIES if policy.get("categories", {}).get(c, True) and flags[c]]
    for rule in policy.get("rules") or []:
        if not rule.get("enabled"):
            continue
        if (tool_rule(rule) or
            any(p.lower() in command.lower() for p in rule.get("commands") or []) or
            any(fnmatch.fnmatchcase(v.lower(), p.replace("\\", "/").lower()) for v in {*paths, *map(safepath.opened_path, paths)}
                for p in rule.get("paths") or [])):
            reasons.append("rule:" + rule["id"])
    return reasons


def _claude_builtin(action: dict) -> str:
    """Claude Code 내장 도구의 이름(소문자) — MCP 도구면 빈 글. `claude_action` 은 서버 · 도구 이름이 둘 다 있는 `mcp__<서버>__<도구>` 에만 `server` 를 단다
    (서버 이름이 빈 `mcp____ToolSearch` 는 나누지 않아 그 이름 그대로다). 그래서 MCP 서버가 도구 이름을 `ToolSearch` · `TodoWrite` 로 지어도 내장 도구로 읽히지 않는다(D646).
    빈 `server` 는 서버가 없는 것이다 — `tool_input` 없는 요청은 요청 모양의 기본값 `""` 를 싣는다."""
    if action.get("source") != "claude" or action.get("server"):
        return ""
    return str(action.get("tool") or "").lower()


def needs_approval(action: dict, policy: dict) -> tuple[bool, list[str]]:
    if policy.get("mode") == "none" or action.get("source") in {"del", "platform"}:
        return False, []
    builtin = _claude_builtin(action)
    # 할 일 목록은 어느 모드에서도 묻지 않는다. 지연 로드한 도구(MCP)의 정의를 불러오기만 하는 `ToolSearch` 는 Approve everything(`all`)에서만 빼고 — 불러온 도구는
    # 부를 때 따로 묻는다 — `auto` 에서는 사람이 쓴 규칙대로 잰다(범주에는 걸리지 않는다, D646)
    if builtin == "todowrite" or (builtin == "toolsearch" and policy.get("mode", "all") == "all") or (
            action.get("source") == "acp" and action.get("kind") == "think"):
        return False, []
    reasons = classify(action, policy)
    if policy.get("mode", "all") == "all":
        return True, reasons or ["all"]
    return bool(reasons), reasons
