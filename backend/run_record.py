"""run 하나의 기록(`run.json`)을 적고 읽는 자리 — 호출이 만 개여도 서버가 멈추지 않게(D851). 스웜의 장부 파일도 같은 모양으로 적고 읽는다.

**전문은 한 곳에만 둔다.** 호출마다 보낸 글과 답은 `nodes/<폴더>/` 의 `prompt.txt` · `output.txt` 에 이미 있다. 기록에도 함께 실으면 조각 만 개에 64MB 이고, 여는 화면과 목록과 이어 하기가 그것을
통째로 읽는다. 그래서 스웜이 시킨 호출이 `WHOLE` 을 넘는 run 은 그 호출들의 기록에 답의 앞부분만 싣는다. 전문이 있는 폴더는 `texts.folder` 가, 덜어 낸 것은 `texts.cut` 이 말한다. 그래프의
노드와 더 작은 run 의 기록은 전과 같다. 전문이 필요하면 `whole` 로 읽는다.

**흐르는 말도 그 폴더에 있다.** 일꾼 천이 하는 말과 쓰는 도구를 모두 run 의 사건으로 흘리면 사건이 수십만이고, 화면은 그 가운데 사람이 연 세션 하나만 보인다. 그런 run 의
호출은 말을 `Stream` 에 접어 두었다가 끝날 때 한 번 적는다(`stream.ndjson`). 어느 폴더인지는 그 호출의 `node_start` 가 말한다(`stream`).

**긴 목록은 한 줄에 하나씩 적는다.** 파이썬은 JSON 한 덩이를 푸는 동안 다른 스레드를 모두 세운다(17MB 에 0.15초). 줄로 나눠 적으면 조금씩 풀 수 있다. 긴 목록이 없는 기록은 전처럼 들여 쓴다.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional

from backend import safepath

WHOLE = 500                     # 스웜이 시킨 호출이 이보다 많은 run 은 전문을 `nodes/` 에만 둔다
HEAD = 240                      # 그 기록에 남기는 답의 앞부분(글자)
LONG = 500                      # 항목이 이보다 많은 목록은 한 줄에 하나씩 적는다
CHUNK = 64                      # 한 번에 푸는 줄
PROMPT, ANSWER, STREAM = "prompt.txt", "output.txt", "stream.ndjson"
ROW = 4_000                     # 이어지는 말은 한 줄이 이만큼 찰 때까지 잇는다(글자)
_BY_ROW = b'{\n"'               # 줄로 나눠 적은 기록의 머리 — 들여 쓴 기록은 `{` 다음 줄이 빈칸으로 시작한다


# ── 호출의 전문 ──────────────────────────────────────────────────────────
def lighten(record: dict[str, Any]) -> None:
    """호출 하나의 기록에서 전문을 덜어 낸다. 전문이 어느 폴더에 있는지 모르는 기록은 그대로 둔다."""
    kept = record.get("texts")
    if not isinstance(kept, dict) or kept.get("cut"):
        return
    record["prompt_composed"], cut = "", ["prompt"]
    if len(record.get("output_raw") or "") > HEAD:
        record["output_raw"], record["output_parsed"] = record["output_raw"][:HEAD], None
        cut.append("output")
    record["texts"] = {**kept, "cut": cut}


def light(record: dict[str, Any]) -> bool:
    """전문을 덜어 낸 기록인가 — 이런 기록의 글은 앞부분이라 답으로 되살리지 않는다."""
    kept = record.get("texts")
    return isinstance(kept, dict) and bool(kept.get("cut"))


def texts(run_dir: Path, folder: Any) -> Optional[dict[str, str]]:
    """`nodes/<folder>` 에 있는 전문 `{prompt, output}` — 그런 호출이 없으면 None. 글을 내지 않고 끝난 호출에는 답 파일이 없다."""
    where = safepath.child(Path(run_dir) / "nodes", folder)
    if where is None:
        return None
    found = {}
    for key, name in (("prompt", PROMPT), ("output", ANSWER)):
        try:
            found[key] = (where / name).read_bytes().decode("utf-8")
        except (OSError, ValueError):
            continue
    return {"prompt": "", "output": "", **found} if found else None


def whole(run_dir: Any, record: dict[str, Any]) -> dict[str, Any]:
    """전문을 되찾은 기록. 줄이지 않은 기록이거나 파일이 없으면 받은 그대로다."""
    got = texts(Path(run_dir), record["texts"].get("folder")) if light(record) and run_dir else None
    return {**record, "prompt_composed": got["prompt"], "output_raw": got["output"], "texts": {"folder": record["texts"]["folder"]}} if got is not None else record


# ── 호출이 흘린 말 ───────────────────────────────────────────────────────
class Stream:
    """도는 호출 하나가 한 말과 쓴 도구 — `node_output` 사건에서 어느 노드의 몇 번째인지만 뺀 줄들이다(그것은 폴더가 말한다). 잇달아 온 조각은 한 줄로 자란다. 읽는 쪽(화면 ·
    작업 기록)도 그 조각들을 잇기 때문에 뜻은 같다. 그 첫 조각만은 제 줄로 남는다 — 언제 시작했는지(생각한 시간, 첫 말까지)를 그 줄의 시각이 말한다. 자라는 것은 늘 마지막 줄이라,
    이어 읽는 쪽은 마지막에 받은 줄부터 다시 청한다."""

    def __init__(self, folder: str):
        self.folder = folder
        self.rows: list[dict[str, Any]] = []
        self._grows = False                                         # 마지막 줄이 앞 줄의 말을 잇는 것인가

    def add(self, row: dict[str, Any]) -> None:
        last = self.rows[-1] if self.rows else {}
        goes_on = _goes_on(last, row)
        if not (goes_on and self._grows):
            self.rows.append(row)
            self._grows = goes_on
            return
        fresh = row.get("text_mode") == "replace"
        last.update({**row, "text": row["text"] if fresh else last["text"] + row["text"]}, **({"text_mode": last["text_mode"]} if "text_mode" in last and not fresh else {}))

    def only_said(self, answer: str) -> bool:
        """답 말고는 남길 것이 없는가 — 그 글은 `output.txt` 에 있다."""
        return all(row.get("kind") in ("text", "say") and row.get("text_mode") != "replace" and "parent_id" not in row for row in self.rows) \
            and "".join(row.get("text") or "" for row in self.rows).strip() == answer.strip()

    def dumps(self) -> str:
        return "".join(json.dumps(row, ensure_ascii=False, default=str) + "\n" for row in self.rows)


def _goes_on(last: dict[str, Any], row: dict[str, Any]) -> bool:
    kind = row.get("kind")
    if (kind != last.get("kind") or last.get("block_done") or not isinstance(row.get("text"), str) or not isinstance(last.get("text"), str)
            or any(row.get(key) != last.get(key) for key in ("block_id", "call_id", "parent_id"))):
        return False
    if row.get("text_mode") == "replace":
        return bool(row.get("call_id") if kind == "tool_output" else row.get("block_id"))
    if len(last["text"]) + len(row["text"]) > ROW:
        return False
    if row.get("block_id") or kind == "tool_output":
        return row.get("text_mode") == "append" and "text_mode" in last
    return kind in ("text", "say")


def heard(runner: Any, *, node: Optional[str] = None, folder: Optional[str] = None) -> dict[str, list[dict[str, Any]]]:
    """이 러너의 도는 호출이 지금까지 흘린 말 `{폴더: 줄들}` — 말을 따로 두는 호출만이고, 노드나 폴더로 하나를 고른다. 다른 스레드에서 불러도 된다."""
    live = dict(getattr(runner, "_streams", None) or {})
    return {kept.folder: list(kept.rows) for nid, kept in live.items() if nid == node or kept.folder == folder}


def stream(run_dir: Path, folder: Any) -> list[dict[str, Any]]:
    """끝난 호출이 흘린 말. 답만 말한 호출은 따로 남긴 것이 없으므로 그 답이 한 줄이다."""
    where = safepath.child(Path(run_dir) / "nodes", folder)
    try:
        data = (where / STREAM).read_bytes() if where is not None else b""
    except OSError:
        answer = (texts(run_dir, folder) or {}).get("output")
        return [{"kind": "text", "text": answer}] if answer else []
    rows = []
    for line in data.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


# ── 파일 ─────────────────────────────────────────────────────────────────
def large(doc: dict[str, Any]) -> bool:
    """한 줄에 하나씩 적을 만큼 긴 목록이 있는가."""
    return any(isinstance(value, (list, dict)) and len(value) > LONG for value in doc.values())


def dumps(doc: dict[str, Any]) -> str:
    return "".join(_pieces(doc)) if large(doc) else json.dumps(doc, ensure_ascii=False, indent=2)


def _pieces(doc: dict[str, Any]) -> Iterator[str]:
    comma = "{\n"
    for key, value in doc.items():
        yield comma
        comma = ",\n"
        if not isinstance(value, (list, dict)) or len(value) <= LONG:
            yield _pair(key, value)
            continue
        yield f"{json.dumps(key)}: {'[' if isinstance(value, list) else '{'}\n"
        rows = (_line(row) for row in value) if isinstance(value, list) else (_pair(k, v) for k, v in value.items())
        yield next(rows)
        for row in rows:
            yield ",\n"
            yield row
        yield "\n]" if isinstance(value, list) else "\n}"
    yield "\n}"


def with_rows(head: bytes, key: str, rows: Iterable[bytes]) -> bytes:
    """이미 옮겨 적은 줄들을 `key` 의 목록으로 잇는다. `head` 는 그 목록을 뺀 나머지를 한 줄로 적은 객체다."""
    return b"".join([b"{\n", head[1:-1], b",\n", _line(key).encode("utf-8"), b": [\n", b",\n".join(rows), b"\n]\n}"])


def _line(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _pair(key: Any, value: Any) -> str:
    return _line({key: value})[1:-1]


def loads(data: bytes) -> Any:
    """적힌 기록을 푼다. 못 풀면 `json.loads` 와 같은 예외(ValueError)다."""
    if data.startswith(_BY_ROW):
        try:
            return _by_row(data)
        except ValueError:
            pass                    # 다른 도구가 다르게 줄을 나눈 파일이다
    return json.loads(data.decode("utf-8"))


def read(path: Path) -> Any:
    return loads(Path(path).read_bytes())


_known: dict[str, tuple[int, int, Any]] = {}


def status(path: Path) -> Any:
    """기록의 `status`. 파일이 그대로면 앞서 읽은 답이다 — 끝난 run 의 사건과 지도를 이어 묻는 화면이 물을 때마다 기록 전부를 풀지 않게."""
    st, key = path.stat(), str(path)
    hit = _known.get(key)
    if hit is None or hit[:2] != (st.st_mtime_ns, st.st_size):
        doc = read(path)
        if len(_known) >= 512:
            _known.clear()
        hit = _known[key] = (st.st_mtime_ns, st.st_size, doc.get("status") if isinstance(doc, dict) else None)
    return hit[2]


def _by_row(data: bytes) -> dict[str, Any]:
    doc: dict[str, Any] = {}
    into: Any = None                # 지금 채우는 긴 목록
    held: list[bytes] = []

    def pour() -> None:
        rows = b"\n".join(held).removesuffix(b",")
        held.clear()
        if isinstance(into, list):
            into.extend(json.loads(b"[" + rows + b"]"))
        else:
            into.update(json.loads(b"{" + rows + b"}"))

    lines = data.split(b"\n")
    if lines[-1] != b"}":
        raise ValueError("the record does not end where it should")
    for line in lines[1:-1]:
        if into is None and line.endswith((b": [", b": {")):
            into = doc[json.loads(line[:-3])] = [] if line.endswith(b"[") else {}
        elif into is None:
            doc.update(json.loads(b"{" + line.removesuffix(b",") + b"}"))
        elif line in (b"]", b"],", b"}", b"},"):
            pour()
            into = None
        else:
            held.append(line)
            if len(held) == CHUNK:
                pour()
    if into is not None:
        raise ValueError("a list of the record was not closed")
    return doc
