# -*- coding: utf-8 -*-
# 상류 고지 — deepseek-harness (https://github.com/deepseek-ai/deepseek-harness, dsh CLI 인 npm 패키지 `@deepseek-ai/dsh` 는 apps/cli),
# MIT License, Copyright (c) 2026 DeepSeek. 라이선스 원문: https://github.com/deepseek-ai/deepseek-harness/blob/master/LICENSE
# 이 파일은 dsh 의 프리셋 규칙(id 꼴 · 파일 이름 · 뿌리 순서 · 패치 문법)을 따르고 dsh 문서 몇 문장을 인용하며, 출하 프리셋의 줄은 실행 때 사용자의
# dsh 설치본에서 읽어 바꾸지 않고 옮긴다. 따른 것 · 판 · 라이선스 전문은 THIRD_PARTY_LICENSES.md 의 deepseek-harness 절에 있고, 이 파일은 NOTICE 에도 적혀 있다.
"""dsh 가 출하하는 **에이전트 프리셋**을 읽어 headless 패치로 번역한다 (D96 후속).

## 왜 이 파일이 따로 있나

`harness.py` 는 **패치를 쓴다**. 이 파일은 **dsh 의 재료를 읽는다.** 방향이 반대라 섞지 않는다.
그리고 이쪽은 dsh 설치본을 읽기만 하고 아무것도 쓰지 않는다 — 그 성질이 파일 단위로
보이는 편이 안전하다.

## dsh 의 층이 둘이고 우리는 아래 것만 쓴다 (2026-08-26 실측)

dsh 에서 "에이전트 하나"의 단위는 **프리셋 디렉터리**다 — `agent.cordis.yml` 한 장에
선택적으로 `preset.yml`(표시용)과 `skills/` 가 붙는다. 출하본 넷이 있다:

    standard  标准模式 — 완전한 코딩 에이전트
    code      PTC 模式 — Code Mode SDK 로 도구를 TypeScript 프로그램으로 묶는다
    minimal   极简模式 — 지속 bash + str_replace_editor 둘뿐
    cordis    创造模式 — **에이전트를 만드는 에이전트**. 런타임을 읽고 쓴다

⚠️ **그런데 프리셋은 `--profile headless` 에서 mount 되지 않는다.** `dsh-agent`(에이전트
팩토리)가 `agentPresets` 를 아예 부르지 않고, 호출자는 `dsh-client-connection` ·
`dsh-client-ui-agent-preset` · `dsh-host-apiproxy` · `dsh-subagent` · `dsh-tool-cordis`
뿐이다 — 전부 web/apiproxy 경로다. 그래서 **프리셋을 `~/.dsh/.agent-presets/` 에 만들어 봐야
1회성 실행에는 안 실린다.**

⇒ 우리는 프리셋을 **재료로만** 쓴다. 출하본의 `agent.cordis.yml` 을 읽어 headless 스택에
맞는 패치로 **번역**한다. headless 는 `standard` 를 이미 평탄화해서 들고 있어서(그룹 내
19행 중 16행이 최상위) 대부분은 오버라이드로 붙고, 빠진 것만 `insert:` 로 들어간다.

## 패치 문법 (`dsh-app-boot/lib/index.js::applyEntryPatches` 실측)

    - id: <기존 id>          # 오버라이드. `name` 을 적으면 **일치해야** 하고 아니면 통째로 무시된다
      config: {...}
      disabled: true

    - insert:                # 최상위에 새 행을 넣는다
        - id: ...
          name: ...

    - id: <그룹 id>          # 그룹 안에 넣는다. 대상이 그룹이 아니면 무시된다
      insert: [...]

⚠️ **오버라이드에는 `name` 을 절대 안 적는다.** 적었다가 한 글자라도 다르면 dsh 가 경고만
내고 그 행을 통째로 건너뛴다 — 조용히 안 먹는 패치가 된다.

## YAML 파서를 쓰지 않는다 — 이번엔 이유가 다르다

`harness.py` 는 "모양이 고정이라" 안 썼다. 여기는 반대로 **모양이 임의**다(중첩 그룹 ·
블록 스칼라 · `isolate` 맵 · `!!js` 태그). 그래서 파싱해서 다시 쓰는 대신 **원문 줄을 그대로
들고 옮긴다.** 우리가 해석을 잘못할 여지가 없고, dsh 가 출하한 표현이 한 글자도 안 바뀐다.
옮겨 싣는 줄은 dsh(MIT, Copyright (c) 2026 DeepSeek)의 출하 프리셋 원문이고, 그 출처 표기는 이 파일 머리 ·
THIRD_PARTY_LICENSES.md · NOTICE 에 있다.
"""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import Any, Optional

from backend import hostpath

DSH_COMMAND = "dsh"

# dsh 자신의 프리셋 id 규칙(`dsh-agent-presets` README). Nabla 의 `_ID_RE` 와 **다르다** —
# 밑줄이 없고 첫 글자에 숫자가 허용된다. 남의 규칙이므로 우리 것으로 대체하지 않는다.
PRESET_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")

# 프리셋 디렉터리 안의 파일 이름. dsh 가 정한 것이라 상수로 박는다.
COMPOSITION_FILE = "agent.cordis.yml"
METADATA_FILE = "preset.yml"
SKILLS_DIRNAME = "skills"

# `persona` 행은 headless 에 **없다**. 대신 `system-prompt` 플러그인의 `config.persona` 가
# 그 자리다(D103 이 먼저 찾아 둔 자리). 번역기가 여기로 보낸다.
PERSONA_ROW_ID = "persona"
SYSTEM_PROMPT_ROW_ID = "system-prompt"

# 테스트가 실제 설치본에 기대지 않게 하는 문. 값이 있으면 그 경로를 출하 뿌리로 쓴다.
SHIPPED_ROOT_ENV = "NABLA_DSH_PRESET_ROOT"

# ⚠️⚠️ **`--dump-config` 통과는 실행 가능을 뜻하지 않는다** (2026-08-26 실측).
#
# `cordis` 프리셋을 번역해 넣었더니 합성은 종료코드 0 으로 통과했는데 **부팅이 깨졌다**:
#
#     Error: dsh: plugin tree failed to load: dsh: 1 entry did not activate
#     @deepseek-ai/dsh-tool-cordis: pending (waiting for services: dynamicCordisRunner, cordisInspect)
#
# `dsh-agent-presets` README 가 이미 이 실패를 이름 붙여 뒀다 — *"A row that never became
# usable … a row still waiting for a service the composition never supplies"*. 합성은
# 트리를 만들 뿐이고 **활성화는 서비스가 다 모여야** 된다. 프리셋의 행은 그 프리셋이 얹히는
# 호스트 합성이 서비스를 대 준다는 전제로 쓰였는데, headless 는 그 전제가 다르다.
#
# ⇒ 번역기가 **동반 행을 같이 넣는다.** 짐작으로 넣지 않는다 — 실제로 부팅이 깨진 것만
#    실측해서 여기 적는다. 넣고 다시 돌리니 종료코드 0 · 4.7초에 답이 나왔다.
COMPANIONS: dict[str, tuple[tuple[str, str], ...]] = {
    # 런타임을 읽고 쓰는 도구. 두 서비스를 `dsh-cordis-host-runner` 가 같이 제공한다.
    "tool-cordis": (("cordis-host-runner", "@deepseek-ai/dsh-cordis-host-runner"),),
}

# ── 어느 프리셋이 headless 로 옮겨지는가 (2026-08-26 실측, dsh 0.1.1-rc.2) ──────
#
# 넷을 전부 번역해 **실제로 부팅**시켜 본 결과다. `--dump-config` 는 넷 다 통과했으므로
# 이 표는 dump 로는 못 얻는다.
#
#   standard  BOOT OK    2.0초   오버라이드 15 · insert 3
#   code      BOOT OK    2.3초   오버라이드 15 · insert 4
#   cordis    BOOT OK    2.6초   오버라이드 15 · insert 5 (동반 행 포함)
#   minimal   BOOT FAIL  1.1초   "failed to apply loader entry include (cordis:include)"
#
# **`minimal` 이 안 되는 이유는 구조가 아니라 서비스 충돌이다.** 그 프리셋의 그룹
# (`persistent-shell`·`filesystem`)은 진짜 서비스를 소유한다 — `fs-local` 이 파일시스템을,
# `pty` 가 터미널 레지스트리를 발행한다. 프리셋 안에서는 `isolate` 실이 그것을 호스트와
# 갈라 주는데, 평탄화하면 실이 사라져 **headless 가 이미 발행한 이름과 부딪힌다.**
# `dsh-agent-presets` README 가 같은 것을 경고한다 — *"A row that published a service into
# the root realm … the second preset publishing the same name collides with the first."*
#
# standard·code·cordis 의 그룹(`planning`·`compaction`·`delegation`)은 왜 되는가:
# 그 자식들이 **headless 최상위에 이미 있어서** insert 가 아니라 오버라이드로 붙기 때문이다.
# 즉 새 서비스를 발행하지 않는다.
#
# ⚠️ 이것은 **정적으로 판정할 수 없다** — YAML 만 봐서는 어느 행이 서비스를 발행하는지 모른다.
#    그래서 짐작을 코드에 넣지 않고 실측만 적는다. `verify()` 가 다시 잰다.
HEADLESS_BOOT: dict[str, dict[str, str]] = {
    "standard": {"status": "ok"},
    "code": {"status": "ok"},
    "cordis": {"status": "ok"},
    "minimal": {
        "status": "fails",
        "reason": "flattening its groups drops the isolate realms, so fs-local and pty "
                  "collide with services the headless host already publishes",
    },
}


# ── dsh 설치본 찾기 ───────────────────────────────────────────────────
def _dsh_exe() -> Optional[str]:
    """PATH 의 dsh. `harness.dsh_path()` 와 같은 규칙을 쓴다(Windows PATHEXT)."""
    return shutil.which(hostpath.resolve_exe(DSH_COMMAND)) or shutil.which(DSH_COMMAND)


def shipped_root() -> Optional[Path]:
    """dsh 가 출하하는 프리셋 폴더.

    실행 파일에서 거슬러 올라가 `node_modules/@deepseek-ai/dsh/config/agent-presets` 를
    찾는다. npm 전역 설치의 모양이 호스트마다 달라서(Windows 는 `…/npm/dsh.cmd` 옆에
    `node_modules/`, POSIX 는 `…/bin/dsh` 가 `../lib/node_modules/…` 로 가는 심링크)
    **한 가지 모양을 가정하지 않고 위로 훑는다.**
    """
    env = os.environ.get(SHIPPED_ROOT_ENV)
    if env:
        p = Path(env).expanduser()
        return p if p.is_dir() else None

    exe = _dsh_exe()
    if not exe:
        return None
    tail = Path("node_modules/@deepseek-ai/dsh/config/agent-presets")
    # 심링크면 실체 쪽에도 답이 있을 수 있어 둘 다 훑는다.
    seeds = {Path(exe).parent}
    try:
        seeds.add(Path(exe).resolve().parent)
    except OSError:
        pass
    for seed in seeds:
        for base in (seed, *seed.parents):
            cand = base / tail
            if cand.is_dir():
                return cand
            # POSIX 전역 설치: `<prefix>/lib/node_modules/…`
            cand = base / "lib" / tail
            if cand.is_dir():
                return cand
    return None


def dsh_home() -> Path:
    """`$DSH_HOME`, 없으면 `~/.dsh`. dsh 의 `dsh-home-paths` 와 같은 규칙이다."""
    env = os.environ.get("DSH_HOME")
    return Path(env).expanduser() if env else Path.home() / ".dsh"


def user_root() -> Path:
    """사용자가 만든 프리셋 자리. dsh 가 `<dshHome>/.agent-presets` 로 파생한다.

    ⚠️ **우리는 여기에 쓰지 않는다.** headless 가 프리셋을 안 태우므로 여기 써도 우리
    실행에는 안 실린다. 읽기만 하는 이유는 사용자가 dsh web 에서 만든 프리셋이 있으면
    그것도 재료로 고를 수 있어야 하기 때문이다.
    """
    return dsh_home() / ".agent-presets"


def preset_roots() -> list[tuple[Path, str]]:
    """훑을 뿌리를 dsh 의 우선순위 그대로 낸다 — 출하본이 먼저, 사용자 것이 뒤.

    dsh 가 그렇게 정했다: *"a shipped `standard` still shadows a home directory that
    claimed the name"*. 순서를 뒤집으면 같은 id 에서 우리와 dsh 의 답이 갈린다.
    """
    out: list[tuple[Path, str]] = []
    s = shipped_root()
    if s:
        out.append((s, "system"))
    out.append((user_root(), "user"))
    return out


# ── preset.yml (표시용) ───────────────────────────────────────────────
# ── 표시 언어 (2026-08-26) ────────────────────────────────────────────
# dsh 출하본의 `preset.yml` 은 표시명을 **중국어**로 적는다(실측: 标准模式 · PTC 模式 ·
# 极简模式 · 创造模式). 그대로 올리면 빌더의 "Start from" 이 통째로 중국어가 된다 —
# 이 레포의 언어 경계는 "사람이 보는가, 모델이 읽는가"이고 표시면은 영어다.
#
# ⚠️ **벤더 원문을 지우지 않는다.** `vendor_name`·`vendor_description` 으로 남긴다.
#    dsh 가 판올림해 프리셋 설명이 바뀌었을 때 대조할 원본이 없으면 갈라진 것을 못 알아챈다 —
#    번역만 남기고 원문을 버리는 것은 `HEADLESS_BOOT` 이 실측만 싣는 것과 같은 병이 된다.
ENGLISH: dict[str, dict[str, str]] = {
    "standard": {
        "name": "Standard",
        "description": "Full coding agent — file edits, shell, file and web search, "
                       "skills, planning, goals, subagents and workflows.",
    },
    "code": {
        "name": "Code Mode (PTC)",
        "description": "Everything Standard has, with tools exposed through the Code Mode "
                       "SDK so the model composes multi-step work as one TypeScript program.",
    },
    "minimal": {
        "name": "Minimal",
        "description": "Two-tool coding agent — a persistent bash and str_replace_editor, "
                       "nothing else.",
    },
    "cordis": {
        "name": "Creation",
        "description": "For authoring custom agent presets — everything Standard has, plus "
                       "runtime inspection, plugin experiments and preset-authoring guidance.",
    },
}

# 한중일 표의문자 + 그 구두점. 표시 문자열이 이 대역을 물면 화면에 그대로 못 올린다.
_CJK = re.compile(r"[　-〿㐀-䶿一-鿿豈-﫿]")


def display_meta(pid: str, meta: dict[str, Any]) -> dict[str, Any]:
    """벤더 메타 → 화면에 쓸 이름·설명. 원문은 `vendor_*` 로 보존한다.

    규칙은 **한 줄**이다: *읽을 수 있는 원문은 그대로 두고, 못 읽는 칸만 갈아끼운다.*

    - 원문이 라틴 문자면 **그대로 쓴다.** 아는 프리셋이라도 마찬가지다 — dsh 가 나중에
      영어로 바꾸면 우리 표가 조용히 무의미해지는 것이 옳은 퇴화다. 벤더가 읽히면 벤더가 이긴다.
    - 원문이 비었거나 CJK 를 물면 위 `ENGLISH` 표로 떨어진다.
    - 표에도 없으면 그 칸을 **비운다.** `list_presets` 의 `setdefault` 가 id 로 채운다.
      **번역을 지어내지 않는다** — 원문은 `vendor_*` 에 그대로 있고 화면이 툴팁으로 낸다.
    """
    out = dict(meta)
    known = ENGLISH.get(pid) or {}

    for key in ("name", "description"):
        raw = (meta.get(key) or "").strip()
        if raw:
            out[f"vendor_{key}"] = raw
        if raw and not _CJK.search(raw):
            continue                      # 읽힌다 — 벤더가 이긴다
        if known.get(key):
            out[key] = known[key]
        else:
            out.pop(key, None)            # 지어내지 않는다
    return out


def _read_meta(d: Path) -> dict[str, Any]:
    """`preset.yml` 의 `name`·`description`·`order`.

    평평한 스칼라 셋뿐이라 손으로 읽는다. dsh 자신이 *"Every read failure degrades to no
    metadata"* 라고 정해 뒀으므로 **어떤 실패도 빈 값으로 떨어뜨린다** — 표시용 텍스트가
    없다고 프리셋을 못 쓰는 것은 아니다.
    """
    f = d / METADATA_FILE
    out: dict[str, Any] = {}
    try:
        text = f.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return out
    for line in text.splitlines():
        m = re.match(r"^(name|description|order):\s*(.*)$", line)
        if not m:
            continue
        key, val = m.group(1), m.group(2).strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "'\"":
            val = val[1:-1]
        if key == "order":
            try:
                out["order"] = int(val)
            except ValueError:
                pass
        elif val:
            out[key] = val
    return out


# ── 원문 보존 행 추출 ─────────────────────────────────────────────────
_ROW_RE = re.compile(r"^(\s*)- id: (\S+)\s*$")


def _blocks(lines: list[str], indent: int) -> list[tuple[str, list[str]]]:
    """주어진 들여쓰기 깊이의 `- id:` 행들을 (id, 원문 줄들)로 잘라 낸다.

    한 행의 몸통은 **다음 같은 깊이의 `- ` 가 나올 때까지**다. 주석과 빈 줄은 몸통에 남긴다 —
    dsh 가 쓴 설명을 우리가 지울 이유가 없고, 패치에 그대로 실려도 YAML 로 유효하다.
    """
    out: list[tuple[str, list[str]]] = []
    start: Optional[int] = None
    rid = ""
    for i, ln in enumerate(lines):
        m = _ROW_RE.match(ln)
        if m and len(m.group(1)) == indent:
            if start is not None:
                out.append((rid, lines[start:i]))
            start, rid = i, m.group(2)
        elif start is not None and ln.startswith(" " * indent + "- ") and not m:
            # 같은 깊이의 다른 리스트 항목(`- insert:` 등) — 여기서 끊는다
            out.append((rid, lines[start:i]))
            start = None
    if start is not None:
        out.append((rid, lines[start:]))
    return [(r, _rstrip_blanks(b)) for r, b in out]


def _rstrip_blanks(block: list[str]) -> list[str]:
    end = len(block)
    while end > 0 and not block[end - 1].strip():
        end -= 1
    return block[:end]


def _dedent(block: list[str], n: int) -> list[str]:
    return [ln[n:] if ln[:n].strip() == "" else ln.lstrip() for ln in block]


def _body_of(block: list[str]) -> dict[str, Any]:
    """한 행의 원문 블록 → 우리가 판단에 쓰는 최소 정보 + 원문 그대로의 줄들.

    **해석은 최소로만 한다.** `name`/`group`/`disabled` 유무만 보고 나머지는 안 읽는다 —
    `config:` 아래는 dsh 의 것이고 우리가 이해할 필요가 없다.
    """
    name = ""
    is_group = False
    for ln in block[1:]:
        if re.match(r"^\s+name:\s", ln) and not name:
            name = ln.split(":", 1)[1].strip().strip("'\"")
        if re.match(r"^\s+group:\s+true\s*$", ln):
            is_group = True
    return {"name": name, "group": is_group}


def rows_of(text: str) -> list[dict[str, Any]]:
    """프리셋 합성 텍스트 → 평탄화한 행 목록.

    그룹은 **펼친다.** headless 가 이미 그렇게 들고 있기 때문이다 — `planning` ·
    `compaction` · `delegation` 세 그룹의 내용물 19행 중 16행이 headless 최상위에 있다
    (2026-08-26 실측). 그룹 껍데기째 넣으면 같은 플러그인이 두 번 실린다.

    ⚠️ 펼치면 `isolate` 실이 사라진다. headless 에서는 그게 맞다 — 프리셋이 mount 되지
    않으므로 실을 나눌 상대가 없고, 실제로 dsh 의 headless 합성도 실 없이 평탄하다.
    """
    lines = text.splitlines()
    out: list[dict[str, Any]] = []
    for rid, block in _blocks(lines, 0):
        info = _body_of(block)
        if info["group"]:
            # 그룹 몸통 안의 자식은 들여쓰기 4 — `  config:` 아래의 리스트다.
            for cid, cblock in _blocks(block, 4):
                cinfo = _body_of(cblock)
                out.append({"id": cid, "name": cinfo["name"], "from_group": rid,
                            "lines": _dedent(cblock, 4)})
            continue
        out.append({"id": rid, "name": info["name"], "from_group": None, "lines": block})
    return out


# ── 목록 ──────────────────────────────────────────────────────────────
def list_presets() -> list[dict[str, Any]]:
    """모든 뿌리가 지금 내놓는 프리셋. 앞 뿌리가 같은 id 를 이긴다.

    깨진 프리셋도 **목록에 넣는다** — dsh 가 그렇게 한다: *"a skipped directory would still
    occupy its id on disk while every surface shows nothing to delete"*. 숨기면 화면에서
    그 자리가 왜 안 되는지 설명할 수 없다.
    """
    seen: dict[str, dict[str, Any]] = {}
    for root, trust in preset_roots():
        if not root.is_dir():
            continue
        try:
            children = sorted(p for p in root.iterdir() if p.is_dir())
        except OSError:
            continue
        for d in children:
            pid = d.name
            if not PRESET_ID_RE.match(pid) or pid in seen:
                # id 로 못 쓰는 이름은 dsh 도 통째로 건너뛴다 — 어떤 복사본도 그 이름을 못 가진다
                continue
            comp = d / COMPOSITION_FILE
            row: dict[str, Any] = {
                "id": pid, "trust": trust, "path": str(comp),
                "skills": sorted(p.name for p in (d / SKILLS_DIRNAME).iterdir())
                          if (d / SKILLS_DIRNAME).is_dir() else [],
                **display_meta(pid, _read_meta(d)),
            }
            row.setdefault("name", pid)
            # 이 프리셋이 headless 로 옮겨지는지 — 실측한 것만 싣는다(위 HEADLESS_BOOT).
            # 안 재 본 것(사용자가 dsh web 에서 만든 것)은 `unknown` 이지 `ok` 가 아니다.
            row["headless"] = dict(HEADLESS_BOOT.get(pid, {"status": "unknown"}))
            try:
                text = comp.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as e:
                row["broken"] = f"composition unreadable: {e.__class__.__name__}"
                seen[pid] = row
                continue
            rows = rows_of(text)
            if not rows:
                row["broken"] = "composition holds no named plugin rows"
            row["rows"] = len(rows)
            seen[pid] = row
    return sorted(seen.values(), key=lambda r: (r.get("order", 999), r["id"]))


def read_composition(preset_id: str) -> str:
    """프리셋의 합성 텍스트를 **저장된 그대로** 돌려준다.

    id 는 한 조각 이름이어야 하고 해석된 폴더가 그 뿌리 안이어야 한다(D117) — 아니면 "없는 프리셋"(KeyError).
    """
    from backend import safepath

    for root, _ in preset_roots():
        folder = safepath.child(root, preset_id)
        if folder is None:
            continue
        f = folder / COMPOSITION_FILE
        if f.is_file():
            return f.read_text(encoding="utf-8")
    raise KeyError(preset_id)


# ── 번역 ──────────────────────────────────────────────────────────────
def _persona_text(block: list[str]) -> Optional[str]:
    """`persona` 행의 `config.text` 블록 스칼라를 평문으로 편다.

    `>-`(접힌 스칼라)는 줄을 공백으로 잇고 빈 줄이 문단을 가른다. `|-`(그대로)는 줄바꿈을
    보존한다. **인라인 스칼라**(`text: 한 줄`)도 있다 — dsh 가 셋을 다 쓴다:
    standard 는 `>-`, cordis 는 `|-`, minimal 은 인라인이다(2026-08-26 실측).
    셋 중 하나만 다루면 그 프리셋의 인격이 조용히 사라진다.
    """
    style: Optional[str] = None
    body: list[str] = []
    base = 0
    for ln in block:
        if style is None:
            m = re.match(r"^(\s+)text:\s*([|>])[-+]?\d*\s*$", ln)
            if m:
                style, base = m.group(2), len(m.group(1)) + 2
                continue
            # 인라인 스칼라 — 여기서 끝난다. 따옴표는 벗긴다.
            m = re.match(r"^\s+text:\s+(\S.*?)\s*$", ln)
            if m:
                v = m.group(1)
                if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
                    v = v[1:-1]
                return v
            continue
        if ln.strip() and len(ln) - len(ln.lstrip()) < base:
            break
        body.append(ln[base:] if len(ln) >= base else "")
    if style is None:
        return None
    while body and not body[-1].strip():
        body.pop()
    if style == "|":
        return "\n".join(body)
    # 접힌 스칼라 — 빈 줄이 문단 경계다
    paras, cur = [], []
    for ln in body:
        if ln.strip():
            cur.append(ln.strip())
        elif cur:
            paras.append(" ".join(cur))
            cur = []
    if cur:
        paras.append(" ".join(cur))
    return "\n\n".join(paras)


def translate(preset_id: str, known_ids: set[str]) -> dict[str, Any]:
    """프리셋 → headless 패치 재료.

    `known_ids` 는 대상 프로파일이 이미 들고 있는 행 id 들이다(`harness.plugin_stack()`).
    있는 것은 오버라이드로, 없는 것은 `insert:` 로 간다.

    돌려주는 것은 **원문 줄 그대로**다. 여기서 YAML 을 다시 짜지 않는 이유는 위 모듈
    설명에 있다 — dsh 가 쓴 표현이 한 글자도 안 바뀌어야 한다.
    """
    text = read_composition(preset_id)
    overrides: list[dict[str, Any]] = []
    inserts: list[dict[str, Any]] = []
    persona: Optional[str] = None
    notes: list[str] = []

    for row in rows_of(text):
        rid = row["id"]
        if rid == PERSONA_ROW_ID:
            # headless 에 `persona` 행이 없다 — `system-prompt.config.persona` 가 그 자리다.
            persona = _persona_text(row["lines"])
            if persona is None:
                notes.append("persona row carried no readable text block")
            continue
        body = _rstrip_blanks([ln for ln in row["lines"][1:]
                               if not re.match(r"^\s+name:\s", ln)])
        if rid in known_ids:
            if not body:
                # 오버라이드할 것이 없는 행 — 이미 그 프로파일에 그대로 있다
                continue
            overrides.append({"id": rid, "lines": body, "from_group": row["from_group"]})
        else:
            inserts.append({"id": rid, "name": row["name"], "lines": row["lines"],
                            "from_group": row["from_group"]})

    # 동반 행 — 위 COMPANIONS 주석 참고. 넣는 행이 혼자 못 사는 경우다.
    have = known_ids | {i["id"] for i in inserts}
    for ins in list(inserts):
        for cid, cname in COMPANIONS.get(ins["id"], ()):
            if cid in have:
                continue
            have.add(cid)
            inserts.append({"id": cid, "name": cname, "from_group": None,
                            "lines": [f"- id: {cid}", f"  name: '{cname}'"]})
            notes.append(f"added {cid} — {ins['id']} does not activate without it")
    return {"preset": preset_id, "overrides": overrides, "inserts": inserts,
            "persona": persona, "notes": notes}


def patch_lines(tr: dict[str, Any]) -> list[str]:
    """번역 결과 → 패치 YAML 줄들. `harness.build_patch` 가 이어 붙여 쓴다.

    ⚠️ 오버라이드에 `name:` 을 안 싣는다 — `applyEntryPatches` 가 이름이 다르면 그 행을
    통째로 건너뛰고 경고만 낸다. 조용히 안 먹는 패치가 되는 것이 가장 나쁜 결과다.
    """
    out: list[str] = []
    if tr["overrides"]:
        out.append(f"# ── {tr['preset']} 프리셋에서 가져온 오버라이드 ──")
        for o in tr["overrides"]:
            out.append(f"- id: {o['id']}")
            out.extend(o["lines"])
    if tr["inserts"]:
        out.append(f"# ── {tr['preset']} 프리셋에서 가져온 새 행 ──")
        out.append("- insert:")
        for ins in tr["inserts"]:
            out.extend("    " + ln if ln.strip() else "" for ln in ins["lines"])
    return out


# ── 부팅 검사 ─────────────────────────────────────────────────────────
VERIFY_TASK = "Reply with OK."


def launch_problem(exc: Exception) -> str:
    """명령 인자와 파일 경로는 돌려주지 않는다."""
    import subprocess

    if isinstance(exc, subprocess.TimeoutExpired):
        return "dsh didn't answer in time."
    return "Nabla couldn't start dsh. Check its installation."


def verify(patch: Path, *, task: str = VERIFY_TASK, timeout: int = 180) -> dict[str, Any]:
    """패치를 **실제로 부팅**시켜 본다. 합성이 아니라 활성화를 재는 유일한 방법이다.

    ⚠️ **모델을 한 번 부른다 — 과금이 붙는다.** 그래서 저장할 때마다 도는 것이 아니라
    사용자가 누를 때만 돈다. 부팅이 깨지면 모델을 부르기 전에 죽으므로 실패는 공짜다
    (실측: 실패 1.1초 / 성공 2.0~2.6초).

    dsh 의 감사 문구를 **그대로** 돌려준다. 우리가 고쳐 적으면 원인이 흐려진다.
    """
    import subprocess
    import time

    from backend.executor.adapters.cli_common import clean_env, run_sync

    exe = _dsh_exe()
    if not exe:
        return {"ok": False, "reason": "dsh is not on PATH", "code": None, "seconds": 0.0}
    t0 = time.time()
    try:
        # 환경은 어댑터(external_cli)와 같은 clean_env — Nabla 의 `.env` 키·DB URL 을 dsh 에 넘기지 않는다(D117, V2-A-8)
        r = run_sync([exe, "--profile", "headless", "--patch", str(patch), task], timeout=timeout, env=clean_env())
    except (OSError, subprocess.SubprocessError, RuntimeError) as e:          # RuntimeError = 못 펴는 shim(`_winexec.UnsafeShimError`)
        return {"ok": False, "reason": launch_problem(e),
                "code": None, "seconds": round(time.time() - t0, 1)}
    secs = round(time.time() - t0, 1)
    if r.returncode == 0:
        return {"ok": True, "code": 0, "seconds": secs,
                "answer": (r.stdout or "").strip()[:400]}
    # 활성화 실패 줄만 골라 낸다 — 스택 전체는 화면에 쓸모가 없다.
    picked = [ln.strip() for ln in (r.stderr or "").splitlines()
              if "did not activate" in ln or "pending (waiting" in ln
              or "failed to load" in ln or "failed to apply" in ln]
    return {"ok": False, "code": r.returncode, "seconds": secs,
            "reason": "\n".join(picked[:6]) or (r.stderr or "").strip()[:400]}
