"""이름 → 경로의 경계(D117) — id·자산 이름으로 파일 경로를 만드는 자리가 전부 여기를 지난다.

감사 S-2·S-3(2026-09-25): 로스터·하네스 id, 노드의 자산 이름(soul·skills·rubric·role_file)이 검증 없이 경로에
붙어서 Windows 의 역슬래시·`..` 로 레지스트리 밖 `.json`·`.yml` 을 읽고 지웠고, 자산 이름 하나로 `NABLA_ROOT/.env`
가 모델 프롬프트에 실렸다.

두 겹이다. (1) 이름이 **한 조각**인가 — 구분자(`/`·`\\`)·드라이브(`C:`)·`.`·`..`·NUL 이 없다. (2) 해석된 경로가 **자기
폴더 안**인가. (1)만 두면 규칙이 넓어질 때 조용히 구멍이 되고, (2)만 두면 이름 규칙이 흐려진다.
"""
from __future__ import annotations

import hashlib
import os
import re
import stat
from pathlib import Path
from typing import Any, Optional

_BAD_CHARS = frozenset("/\\:\x00")
# 폴더 이름에 못 쓰는 나머지 글자(Windows) — 구분자는 아니지만 쓰기가 OSError 로 실패하거나 뜻이 바뀐다
_WIN_BAD_CHARS = frozenset('<>"|?*')
_SHORT_NAME = re.compile(r"[^.~]{1,6}~[0-9]{1,6}(?:\.[^.]{0,3})?")
# 확장자가 붙어도 장치로 풀리는 이름(Windows) — `artifacts/CON` 은 폴더가 아니라 콘솔이다
_WIN_DEVICE_NAMES = frozenset(
    {"con", "prn", "aux", "nul", "conin$", "conout$"}
    | {f"{p}{d}" for p in ("com", "lpt") for d in "0123456789¹²³"}
)


def plain_name(name: Any) -> bool:
    """폴더를 가로지르지 않는 한 조각짜리 파일 이름인가."""
    if not isinstance(name, str) or not name or name in (".", ".."):
        return False
    if any(c in _BAD_CHARS for c in name):
        return False
    return Path(name).name == name


def opened_path(path: Any) -> str:
    """같은 경로를 **실제로 열리는 이름**으로 적은 글(`/` 로 잇는다). 이름으로 비밀 파일을 가리는 검사가 쓴다 - 디스크는 보지 않는다.

    Windows 는 한 파일을 여러 이름으로 연다. `.env::$DATA`(스트림 표기)와 `.env.` · `.env `(끝의 점과 빈칸)는 모두 `.env` 이고, `.ssh::$INDEX_ALLOCATION`
    은 `.ssh` 폴더다. 그래서 드라이브 글자 말고는 조각을 첫 `:` 에서 자르고 끝의 점과 빈칸을 버린다. 8.3 짧은 이름은 글자만으로 풀 수 없다(`short_name`)."""
    text = str(path).replace("\\", "/")
    drive, rest = (text[:2], text[2:]) if text[1:2] == ":" and text[0].isascii() and text[0].isalpha() else ("", text)
    return drive + "/".join(part if part in (".", "..") else part.split(":", 1)[0].rstrip(". ") for part in rest.split("/"))


def short_name(name: str) -> bool:
    """Windows 의 8.3 짧은 이름 꼴인가(`ENV~1` · `CREDEN~1.JSO`). 원래 이름은 그 폴더를 읽어야 안다."""
    return _SHORT_NAME.fullmatch(name) is not None


def network_path(text: str) -> bool:
    r"""열어 보기만 해도 다른 컴퓨터에 로그인하게 되는 표기인가 — `resolve()` · `is_dir()` · `git -C` 보다 먼저 묻는다(D438).

    Windows 는 `\\host\share` 를 푸는 순간 그 컴퓨터에 이 계정의 로그인(NTLM)을 보낸다. 앞의 구분자 둘은 섞어 적어도(`\/host`) 같은 뜻이고, 커널 표기 `\??\UNC\host` 는
    `Path` 를 지나면 `/??/UNC/host` 로 적어도 닿는다. 장치 경로(`\\?\` · `\\.\`)와 WSL(`\\wsl$`)도 걸린다. 글자만 본다 — 붙여 둔 드라이브와 링크 너머는
    `accounts.store.leads_to_network` 가 잰다."""
    return text.strip().replace("/", "\\").startswith(("\\\\", "\\??\\"))


def _resolved(path: Path) -> Path:
    """`resolve()` 결과에서 Windows 의 `\\\\?\\` 확장 경로 접두사를 걷는다 — 같은 위치가 늘 같은 모양이 되게.

    CPython 3.12 의 `ntpath.realpath` 는 접두사를 벗기기 전에 경로를 한 번 더 열어 보고, 검증 탐침이 같은 경로를 돌려주거나 첫
    탐침과 같은 오류 코드를 낼 때만 벗긴다. 아직 없는 경로를 푸는 동안 다른 스레드가 폴더를 만들면 첫 탐침은 3(PATH_NOT_FOUND),
    검증은 2(FILE_NOT_FOUND)라 접두사가 **남는다** — 같은 `resolve()` 가 때에 따라 `C:\\x` 와 `\\\\?\\C:\\x` 를 낸다. 한쪽만 접두사가 붙은
    두 경로는 `parents` 로 비교하면 안에 있는데도 밖이 되어, 첫 사용 때 둘이 동시에 락 폴더를 만들면 Repository 락이 "안전하지
    않은 경로"로 거절됐다(2026-10-19). 비교에만 쓰는 값이라 접두사를 걷어도 I/O 에는 영향이 없고, 양쪽에 같은 변환을 건다.
    드라이브 글자 꼴(`\\\\?\\C:\\`)과 UNC 꼴(`\\\\?\\UNC\\`)만 바꾸고 `\\\\?\\Volume{...}` 같은 나머지는 그대로 둔다.
    """
    resolved = Path(path).resolve()
    if os.name != "nt":
        return resolved
    text = str(resolved)
    if text.startswith("\\\\?\\UNC\\"):
        return Path("\\\\" + text[8:])
    if text.startswith("\\\\?\\") and text[5:6] == ":":
        return Path(text[4:])
    return resolved


def inside(base: Path, candidate: Path) -> bool:
    """`candidate` 를 해석한 경로가 `base` 를 해석한 경로 안(또는 그 자체)인가. 못 풀면 False."""
    try:
        b = _resolved(base)
        c = _resolved(candidate)
    except (OSError, RuntimeError, ValueError):
        return False
    return c == b or b in c.parents


def _no_link_at(base: Path, leaf: str) -> bool:
    """`base/leaf` 가 링크가 아니라고 확인됐는가 — 보통 파일 · 폴더이거나 아무것도 없으면, 푼 자리는 푼 `base` 바로 아래다.

    `inside` 와 같은 답을 두 경로를 끝까지 풀지 않고 낸다(Windows 의 `resolve()` 는 파일을 두 번 연다 — 로스터를 읽는 요청 하나가 같은 폴더를
    수백 번 풀었다). 확신하지 못하면 False 이고 부른 쪽이 끝까지 푼다: 링크 · 재분석 지점, 다른 이름으로 풀리는 끝 글자(Windows 는 끝의 점 · 빈칸을
    버려 `.. ` 가 부모가 된다)와 장치 이름, 읽지 못한 자리."""
    if leaf[-1:] in ("", ".", " ") or reserved_device_name(leaf):
        return False
    try:
        st = os.lstat(os.path.join(base, leaf))
    except FileNotFoundError as exc:
        return getattr(exc, "winerror", None) in (None, 2, 3)          # 이름이 너무 길어도 같은 예외다(206) — 그때는 모른다
    except (OSError, ValueError):
        return False
    reparse = getattr(st, "st_reparse_tag", 0) or getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    return (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)) and not reparse


def child_entry(base: Path, name: Any, suffix: str = "") -> Optional[Path]:
    """디스크를 건드리기 전의 한 조각 검사. 링크 자체를 검사할 때만 직접 쓰고, 열 때는 child 를 쓴다."""
    if not plain_name(name) or not isinstance(suffix, str) or any(c in _BAD_CHARS for c in suffix):
        return None
    # 접미사까지 합친 경로가 같은 폴더 바로 밑이어야 한다. 비슷한 이름의 이웃 폴더와 구분한다.
    prefix = os.path.join(os.path.abspath(base), "")
    path = os.path.normpath(os.path.join(prefix, name + suffix))
    if not path.startswith(prefix):
        return None
    leaf = path[len(prefix):]
    if not plain_name(leaf) or leaf != name + suffix:
        return None
    return Path(base) / leaf


def child(base: Path, name: Any, suffix: str = "") -> Optional[Path]:
    """`base/<name><suffix>` — 이름이 한 조각이고 해석된 경로가 `base` 안일 때만. 아니면 None."""
    p = child_entry(base, name, suffix)
    if p is None:
        return None
    if _no_link_at(base, p.name):
        return p
    return p if inside(base, p) else None


def reserved_device_name(name: Any) -> bool:
    """Windows 가 장치로 푸는 이름인가(`con` · `nul` · `aux` · `prn` · `com1`~`com9` · `lpt1`~`lpt9` …) — 확장자가 붙어도(`con.json`)
    장치이고 대소문자를 가리지 않는다. 노드 id(`node_id_problem`)와 위임 연결 id(`tasks.valid_connection_id`)가 같은 판정을 쓴다."""
    return isinstance(name, str) and name.split(".", 1)[0].strip().lower() in _WIN_DEVICE_NAMES


def node_id_problem(nid: Any) -> Optional[str]:
    """노드 id 를 폴더 이름 한 조각으로 쓸 수 없으면 그 이유(영문 표시 문구), 쓸 수 있으면 None.

    노드 id 는 경로가 된다 — 러너의 `nodes/<seq>_<id>`·`artifacts/<id>`·스크래치 `<id>`·게이트 `gates/<id>-<회차>.md`,
    워크스페이스 모드의 `<repo>/.nabla/artifacts|inputs/<run>/<id>`. 2차 감사 V2-S-1(2026-09-25): 스키마에 id 패턴이
    없고 validator 도 막지 않아서, 가져온 번들·플랫폼이 저장한 팀·인라인 구조의 id 하나(`..\\..\\x`)로 run 폴더와 사용자
    레포 **밖**에 프롬프트·출력·인계 전문을 쓸 수 있었다(plan run 에서도 — 이 쓰기는 권한과 무관하다). validator 가 이
    함수로 ERROR 를 낸다. `#` 은 허용한다 — 러너가 만드는 인스턴스 id(`worker#2`)의 표기이고 경로에서는 `_` 가 된다.
    """
    if not isinstance(nid, str) or not nid.strip():
        return "is empty"
    if any(ord(c) < 32 for c in nid) or any(c in _WIN_BAD_CHARS for c in nid):
        return 'contains a character that cannot be used in a folder name (< > " | ? * or a control character)'
    if nid != nid.strip() or nid.endswith("."):
        return "starts or ends with a space, or ends with a dot"
    if not plain_name(nid.replace("#", "_")):
        return "contains a path separator (/ \\ :) or is '.' or '..'"
    if reserved_device_name(nid):
        return "is a reserved Windows device name"
    return None


# 폴더 이름에 그대로 쓰는 노드 id 의 길이. 중첩 팀의 id 는 `바깥.안.노드` 로 다섯 단계까지 이어 붙는데(`composite.MAX_DEPTH`) Windows 의 경로는
# 260 자까지라, 긴 id 를 그대로 쓰면 그 단계의 폴더를 못 만들어 run 이 실패한다.
SEGMENT_MAX = 80


def node_segment(nid: Any) -> str:
    """노드 id → 경로 **한 조각**. 노드 id 로 경로를 만드는 자리는 전부 이것을 지난다(V2-S-1).

    검증을 지나는 id 는 예전 규칙(`#`→`_`)과 **같은 글자**를 낸다 — 옛 run 의 `nodes/`·`artifacts/` 폴더 이름과 새 run 이
    어긋나지 않게. 검증을 안 지난 id(인라인 구조·옛 기록·러너 밖 호출자)는 경로로 풀리는 글자를 `_` 로 바꾸고 원래 id 의
    해시를 붙인다 — 정상 id 와 같은 폴더를 나눠 쓰지 않게(`a/b` 가 `a_b` 노드의 폴더에 쓰지 않게). `SEGMENT_MAX` 보다 긴 id 도
    앞부분과 해시로 줄인다. 결과는 언제나 `plain_name` 이라 `base / 결과` 는 `base` 밖으로 나가지 못한다.
    """
    if node_id_problem(nid) is None and len(nid) <= SEGMENT_MAX:
        return nid.replace("#", "_")
    text = str(nid)
    digest = hashlib.sha1(text.encode("utf-8", "surrogatepass")).hexdigest()[:8]
    safe = "".join(c if (c.isalnum() or c in "-_") else "_" for c in text).strip("_")[:48]
    return f"{safe}_{digest}" if safe else f"node_{digest}"
