"""코드로 만든 도구(D805) - Studio 도구의 한 종류다(`operation: script`). 에이전트가 쓴 파이썬 함수 하나와 그 시험이고, 사람이 누른 뒤에 처음 돈다.

읽고 돌리고 시험하는 일은 `backend/toolsmith` 이 한다. 그 꾸러미가 없는 판에서는 이런 도구가 목록에 서지 않고 만들 수도 없다(`here`)."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

from pydantic import BaseModel, ConfigDict, Field

from backend import optional_modules, safepath, skill_store, verification_baseline

OPERATION = "script"
MAX_SOURCE = 12_000
MAX_TESTS = 12
MAX_FILE = 1_048_576                            # 도구에 넘기는 글 파일 하나(바이트)
MAX_GIVEN = 2_500_000                           # 받는 값 전부를 JSON 으로 적은 글자 - 가장 큰 파일 하나가 줄바꿈까지 들어간다
_bench = optional_modules.lazy("backend.toolsmith.bench")
_rules = optional_modules.lazy("backend.toolsmith.rules")
_PATH = re.compile(r"(?:\S{1,400}|[^\n]{1,300}[\\/][^\n]{1,100})\.[A-Za-z][A-Za-z0-9]{0,7}")
#: 받는 값의 꼴 → 하네스에 함수로 실을 때의 JSON Schema
_SHAPES: dict[str, dict[str, Any]] = {
    "string": {"type": "string"}, "integer": {"type": "integer"}, "number": {"type": "number"}, "boolean": {"type": "boolean"},
    "array": {"type": "array", "items": {}}, "object": {"type": "object"}, "file": {"type": "string", "format": "path"},
}


class CodeProblem(skill_store.SkillError):
    """에이전트가 쓴 코드나 그 시험이 까닭인 거절. 줄 번호와 나온 답이 든 글이지만 서버의 속사정이 아니라 그 코드를 고칠 쪽이 읽을 말이라, API 의 문에서도 가리지 않는다."""


class NotStarted(skill_store.SkillError):
    """코드가 아니라 이 PC 의 형편으로 돌리지 못했다 - 고칠 것이 없으니 다시 해 보면 된다."""

    def __init__(self) -> None:
        super().__init__("This computer could not start the tool. Try again")


class ToolTest(BaseModel):
    """시험 하나 - 받을 값과 나와야 할 답. `about` 은 그 답이 어디서 온 것인지다."""
    model_config = ConfigDict(extra="forbid")

    about: str = Field(min_length=1, max_length=200)
    arguments: dict[str, Any] = Field(max_length=16)
    expect: Any = None                          # 이 답과 같다(수는 `tolerance` 안)
    contains: str | None = Field(default=None, min_length=1, max_length=2_000)
    error: str | None = Field(default=None, min_length=1, max_length=300)
    tolerance: float | None = Field(default=None, ge=0, allow_inf_nan=False)


def here() -> bool:
    return optional_modules.present("backend.toolsmith")


@lru_cache(maxsize=256)
def inputs(source: str) -> tuple[dict[str, Any], ...]:
    """이 코드가 받는 것 - `{name, kind, required, about, choices?}`. 도구로 쓸 수 없는 코드면 `SkillError`."""
    if not here():
        raise skill_store.SkillError("This version of Nabla can't run tools made of code")
    try:
        made = _rules.read(source)
    except ValueError as exc:
        raise CodeProblem(str(exc)) from None
    return tuple({"name": item.name, "kind": item.kind, "required": item.required, "about": item.about, **({"choices": list(item.choices)} if item.choices else {})}
                 for item in made.inputs)


def schema(takes: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """받는 것(`inputs` 의 답)의 JSON Schema. 파일을 받는 자리(`format: path`)에는 글이 아니라 작업 폴더 안의 경로를 쓴다."""
    takes = list(takes)
    return {"type": "object", "additionalProperties": False, "required": [item["name"] for item in takes if item["required"]],
            "properties": {item["name"]: {**_SHAPES[item["kind"]], **({"enum": item["choices"]} if "choices" in item else {}),
                                          "description": item["about"] + (". Give the path of a text file in your working folder" if item["kind"] == "file" else "")}
                           for item in takes}}


def with_files(takes: Iterable[dict[str, Any]], given: dict[str, Any], folder: Path) -> dict[str, Any]:
    """파일을 받는 자리의 경로를 그 파일의 글로 바꾼다. 팀 실행의 다리가 쓴다 - Chat 에서는 엔진이 같은 일을 하고 글만 보낸다."""
    files = [item["name"] for item in takes if item["kind"] == "file" and given.get(item["name"]) is not None]
    return {**given, **{name: _text_of(name, given[name], folder) for name in files}}


def _text_of(name: str, path: Any, folder: Path) -> str:
    """작업 폴더 안의 글 파일만이다. 부른 에이전트가 그 파일을 읽을 수 없는 자리에 있을 수도 있어 열쇠를 담는 이름은 읽지 않는다."""
    if not isinstance(path, str) or not path.strip():
        raise CodeProblem(f"Give `{name}` the path of a text file in your working folder")
    target = folder / path.strip()
    if safepath.network_path(path) or not safepath.inside(folder, target):
        raise CodeProblem(f"`{path}` is outside your working folder")
    found = safepath._resolved(target)
    if verification_baseline._is_secret_path(found.relative_to(safepath._resolved(folder)).as_posix()):
        raise CodeProblem(f"`{path}` may hold keys, so a tool can't read it")
    try:
        if not found.is_file():
            raise CodeProblem(f"There is no file `{path}` in your working folder")
        if found.stat().st_size > MAX_FILE:
            raise CodeProblem(f"`{path}` is over 1 MB. Give a smaller part of it")
        return found.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        raise CodeProblem(f"`{path}` is not text in UTF-8") from None
    except OSError:
        raise CodeProblem(f"Nabla could not read `{path}`") from None


def problems(source: str, tests: list[ToolTest]) -> list[str]:
    """돌리지 않고 찾은 잘못 - 에이전트가 카드를 보이기 전에 듣는다."""
    if not here():
        return ["This version of Nabla can't run tools made of code"]
    return _bench.examine(source, _plain(tests), run=False).problems


def prove(source: str, tests: list[ToolTest]) -> dict[str, int]:
    """시험을 모두 돌린다. 틀린 답이 하나라도 있거나 코드를 고쳐도 시험이 알아채지 못하면 `CodeProblem` 이다."""
    inputs(source)
    return dict(_proof(source, json.dumps(_plain(tests))))


@lru_cache(maxsize=32)
def _proof(source: str, tests: str) -> tuple[tuple[str, int], ...]:
    """통과한 것만 기억한다 - 에이전트와 함께 만드는 도구는 저장소를 잠그기 전에 한 번, 저장할 때 한 번 묻는다."""
    try:
        report = _bench.examine(source, json.loads(tests))
    except _bench.NotReady:
        raise NotStarted from None
    if report.problems or report.weak:
        raise CodeProblem("\n".join([*report.problems, *report.weak]))
    return tuple(report.proof.items())


def call(source: str, given: dict[str, Any]) -> str:
    try:
        if len(json.dumps(given, ensure_ascii=False, allow_nan=False)) > MAX_GIVEN:
            raise CodeProblem("The inputs are too large. Keep a file under 1 MB")
        for item in inputs(source):
            if item["kind"] == "file" and _PATH.fullmatch(str(given.get(item["name"], "")).strip()):    # 경로의 글자를 파일의 글로 읽으면 그럴듯한 틀린 답이 나온다
                raise CodeProblem(f"`{item['name']}` takes the text of a file, not its path. In Chat, give the path in `files`")
        return _bench.call(source, given)
    except skill_store.SkillError:
        raise
    except _bench.NotReady:
        raise NotStarted from None
    except (ValueError, RecursionError) as exc:
        raise CodeProblem(str(exc)) from None


def _plain(tests: list[ToolTest]) -> list[dict[str, Any]]:
    return [test.model_dump(exclude_none=True) for test in tests]
