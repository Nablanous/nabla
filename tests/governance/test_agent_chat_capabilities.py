"""하네스 행마다 Chat 능력 선언(D523) — 모델 · 강도 · `/` 명령을 적거나 "없음" 을 적는다.

정본은 `registry/harnesses.json` 의 `chat` 칸 하나다:

    "chat": {"models": "catalog" | "none", "efforts": "catalog" | "none",
             "commands": [{"name": "/model", "action": "model"}, …],
             "sources": ["https://…"], "checked_on": "2026-10-29" | null}

1. 모든 행이 이 칸을 갖는다 — 빠진 행이 없다(새 행을 더하면 선언도 같이 적는다).
2. models · efforts 는 그 행을 들이면 잇는 `models.json` 엔트리(`harness_catalog.entry_for` — 스캔과 같은 규칙)에서 Chat 이 실제로 목록을 보이는가와
   같다. 목록 자체(모델 이름 · 강도 단계)는 `registry/model-catalog.json` 이 정본이라 여기 다시 적지 않는다(D487) — 이 칸은 "카탈로그에서 온다 / 없다" 만 말한다.
3. 명령은 그 CLI 가 문서에 적은 자기 이름이고(`sources` · `checked_on` 이 근거), 하는 일은 Nabla 의 동작 넷(`model` · `effort` · `new` · `login`) 가운데 하나거나
   `cli`(그 CLI 에 글 그대로 보낸다 — D533)다. 동작마다 Nabla 가 그 에이전트에 실제로 할 수 있어야 줄을 둔다 — 모델 · 강도는 카탈로그 목록이 있어야, 로그인은
   공식 로그인 명령 표(`LOGIN_COMMANDS`)에 행이 있어야, `cli` 는 그 행을 들이면 잇는 엔트리의 어댑터가 프롬프트를 글 그대로 넘겨야
   (`passes_slash_commands`) 한다. `cli` 줄만 화면 문구 `label` 을 갖는다. 문서를 아직 대조하지 않은 행은 `checked_on: null` 이고 명령이 없다
   ("모른다" 를 "없다" 와 섞지 않는다).
4. 씨앗(`scripts/build_seed.py`)이 이 칸을 싣는다. 이 칸을 읽던 웹 Chat 의 `/` 목록(`frontend/src/lib/chatCommands.js`)은 Nabla 의 Chat 화면과 함께 걷었다(D654) -
   로스터의 파생 칸(`chat_commands`)과 터미널 Chat 이 D651 3단계까지 그대로 읽는다.
"""
from __future__ import annotations

import json
import re
from datetime import date

import pytest

from _paths import REPO_ROOT
from backend import harness_catalog, single, storage
from backend.agent_installers import LOGIN_COMMANDS
from backend.executor.adapters import passes_slash_commands

HARNESSES = REPO_ROOT / "registry" / "harnesses.json"
ACTIONS = {"model", "effort", "new", "login", "cli"}
NAME = re.compile(r"^/[A-Za-z0-9][A-Za-z0-9_:-]*$")


def _rows() -> list[dict]:
    return [r for r in json.loads(HARNESSES.read_text(encoding="utf-8"))["harnesses"] if isinstance(r, dict)]


ROWS = _rows()
IDS = [r["id"] for r in ROWS]


def _choices(entry: dict) -> list[str]:
    """Chat 모델 칩의 고를 이름(`frontend/src/lib/nodeFamily.js` 의 `submodelChoices` · `rosterSubmodels` 와 같은 규칙)."""
    subs = [s for s in (entry.get("submodels") or []) if isinstance(s, str) and s]
    if subs == ["agent-default"]:
        return []
    retiring = entry.get("retiring") if isinstance(entry.get("retiring"), dict) else {}
    return [s for s in dict.fromkeys(subs) if not (isinstance(retiring.get(s), (int, float)) and retiring[s] < 0)]


def offered(row: dict) -> tuple[str, str]:
    """(models, efforts) — 그 행의 엔트리로 Chat 이 목록을 보이는가. 모델은 기본과 다른 이름이 하나라도 있어야(한 줄짜리 목록은 칩이 숨는다),
    강도는 엔트리나 모델별 목록에 단계가 하나라도 있어야 한다. 엔트리는 표시명에 강도가 박힌 변종을 두 축으로 쪼갠 모양이다(`enrich_models` 와 같다)."""
    entry = harness_catalog.entry_for(row, storage.read_model_rows())
    if not entry:
        return "none", "none"
    entry = single.split_submodel_efforts(entry)
    default = entry.get("default_submodel") or entry.get("cli_model") or (entry.get("api") or {}).get("model")
    models = "catalog" if any(s != default for s in _choices(entry)) else "none"
    per_model = entry.get("submodel_efforts") if isinstance(entry.get("submodel_efforts"), dict) else {}
    efforts = bool(single.supported_efforts(entry)) or any(isinstance(v, list) and v for v in per_model.values())
    return models, ("catalog" if efforts else "none")


@pytest.mark.parametrize("row", ROWS, ids=IDS)
def test_every_row_declares_its_chat_capabilities(row):
    chat = row.get("chat")
    assert isinstance(chat, dict), f"{row['id']}: chat 선언이 없다 — models · efforts · commands 를 적거나 none 을 적는다"
    assert set(chat) == {"models", "efforts", "commands", "sources", "checked_on"}, (row["id"], sorted(chat))
    assert chat["models"] in ("catalog", "none") and chat["efforts"] in ("catalog", "none"), row["id"]
    assert isinstance(chat["commands"], list) and isinstance(chat["sources"], list), row["id"]


@pytest.mark.parametrize("row", ROWS, ids=IDS)
def test_model_and_effort_declarations_match_what_chat_offers(row):
    models, efforts = offered(row)
    assert (row["chat"]["models"], row["chat"]["efforts"]) == (models, efforts), (
        f"{row['id']}: 선언 {row['chat']['models']}/{row['chat']['efforts']} ≠ 카탈로그 {models}/{efforts} — "
        "model-catalog.json 을 바꿨으면 이 행의 chat 선언도 같은 커밋에서 고친다")


@pytest.mark.parametrize("row", ROWS, ids=IDS)
def test_commands_are_documented_names_for_actions_nabla_can_do(row):
    chat = row["chat"]
    commands, sources, checked = chat["commands"], chat["sources"], chat["checked_on"]
    if checked is None:
        assert commands == [] and sources == [], f"{row['id']}: 문서를 대조하지 않은 행은 명령을 적지 않는다"
        return
    assert date.fromisoformat(checked) <= date.today(), row["id"]
    assert sources and all(isinstance(s, str) and s.startswith("https://") for s in sources), row["id"]
    names = [c.get("name") for c in commands]
    assert len({n.lower() for n in names}) == len(names), (row["id"], names)
    for c in commands:
        keys = {"name", "action", "label"} if c.get("action") == "cli" else {"name", "action"}
        assert set(c) == keys and NAME.match(c["name"]) and c["action"] in ACTIONS, (row["id"], c)
        if c["action"] == "cli":
            assert isinstance(c["label"], str) and c["label"].strip(), f"{row['id']}: {c['name']} — 화면 문구가 비었다"
        if c["action"] == "model":
            assert "catalog" in (chat["models"], chat["efforts"]), f"{row['id']}: {c['name']} — 고를 모델 · 강도 목록이 없다"
        if c["action"] == "effort":
            assert chat["efforts"] == "catalog", f"{row['id']}: {c['name']} — 강도 목록이 없다"
        if c["action"] == "login":
            assert row["id"] in LOGIN_COMMANDS, f"{row['id']}: {c['name']} — 공식 로그인 명령 표에 없는 하네스다(앱 안 창을 못 연다)"
    assert len([c for c in commands if c["action"] == "new"]) <= 1, row["id"]


@pytest.mark.parametrize("row", [r for r in ROWS if any(c.get("action") == "cli" for c in r["chat"]["commands"])],
                         ids=lambda r: r["id"])
def test_a_cli_command_row_reaches_an_adapter_that_passes_it_verbatim(row):
    """`cli` 줄은 그 CLI 에 글 그대로 간다(D533) — 행을 들이면 잇는 엔트리의 어댑터가 프롬프트 앞에 아무것도 붙이지 않아야 한다."""
    entry = harness_catalog.entry_for(row, storage.read_model_rows())
    assert entry is not None and passes_slash_commands(entry), (
        f"{row['id']}: `cli` 명령을 적었는데 그 어댑터가 `passes_slash_commands` 를 선언하지 않았다")


def test_the_seed_carries_the_chat_declaration():
    import sys

    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    import build_seed  # noqa: E402

    assert "chat" in build_seed.HARNESS_FIELDS
