"""`registry/harnesses.json` 의 정본 규약 회귀 잠금.

카탈로그는 각 벤더의 공식 CLI 문서를 직접 참조해 관리하며(`source: "official"` 또는 `"local"`),
옛 `scripts/import_orca_harnesses.py` 와 Orca 전용 필드·환경변수·개인 경로는 제거되었다:

1. 모든 엔트리는 `https://` 로 시작하는 공식 `docs_url` 을 가진다.
2. 최상위 키는 `note` 와 `harnesses` 뿐이며, `imported_from` · `orca_settings_merged` 나
   엔트리별 Orca 전용 필드(`orca_hosted`, `expects_process`, `draft_flag`, `draft_env`,
   `requires`, `unsupported_on`, `command_override`)·`ORCA_*` 환경변수·개인 경로(개발 기계의 Windows 계정 이름, `app.asar`)가 없다.
   계정 이름은 글자로 적지 않고 dev 전용 식별자 표(`scripts/oss_identifiers.json`)의 해시로 대조한다. 표가 없는
   트리(공개판)에서는 그 단언만 건너뛴다.
3. 실측된 `headless` · `measured` · `measured_on` 과 확인된 `install` · `login`, 로컬 `dsh` 행이 유지된다.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re


REPO_ROOT = Path(__file__).resolve().parents[2]
HARNESSES_PATH = REPO_ROOT / "registry" / "harnesses.json"
IDENTIFIERS_PATH = REPO_ROOT / "scripts" / "oss_identifiers.json"

ORCA_ONLY_FIELDS = {
    "orca_hosted",
    "expects_process",
    "draft_flag",
    "draft_env",
    "requires",
    "unsupported_on",
    "command_override",
}

EXPECTED_CLI_DOCS: dict[str, tuple[str | None, str]] = {
    "aider": ("aider", "https://aider.chat/docs/"),
    "amp": ("amp", "https://ampcode.com/news/towards-a-new-cli"),
    "ante": ("ante", "https://github.com/AntigmaLabs/ante"),
    "antigravity": ("agy", "https://www.antigravity.google/docs/cli/install/"),
    "aug": ("auggie", "https://docs.augmentcode.com/cli/overview"),
    "autohand": ("autohand", "https://github.com/autohandai/code-cli"),
    "claude": ("claude", "https://code.claude.com/docs/en/cli-reference"),
    "claude-agent-teams": (None, "https://code.claude.com/docs/en/agent-teams"),
    "cline": ("cline", "https://cline.bot/cli"),
    "codebuff": ("codebuff", "https://www.codebuff.com/docs/help/quick-start"),
    "codex": ("codex", "https://developers.openai.com/codex/cli"),
    "command-code": ("command-code", "https://commandcode.ai/docs"),
    "continue": ("cn", "https://github.com/continuedev/continue/blob/main/extensions/cli/README.md"),
    "copilot": ("copilot", "https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/install-copilot-cli"),
    "crush": ("crush", "https://github.com/charmbracelet/crush"),
    "cursor": ("cursor-agent", "https://cursor.com/docs/cli/installation"),
    "devin": ("devin", "https://docs.devin.ai/cli/cloud"),
    "droid": ("droid", "https://docs.factory.com/ide-integrations"),
    "dsh": ("dsh", "https://github.com/deepseek-ai/deepseek-harness"),
    "gemini": ("gemini", "https://github.com/google-gemini/gemini-cli"),
    "goose": ("goose", "https://block.github.io/goose/"),
    "grok": ("grok", "https://docs.grok.com/build/cli/reference"),
    "hermes": ("hermes", "https://hermes-agent.nousresearch.com/docs/reference/cli-commands/"),
    "kilo": ("kilo", "https://kilo.ai/docs/cli"),
    "kimi": ("kimi", "https://moonshotai.github.io/kimi-cli/en/reference/kimi-command.html"),
    "kiro": ("kiro-cli", "https://kiro.dev/downloads/"),
    "mimo-code": ("mimo", "https://mimo.xiaomi.com"),
    "mistral-vibe": ("vibe", "https://docs.mistral.ai/vibe/code/cli/install-setup"),
    "oh-my-hermes": ("omh", "https://github.com/rlaope/oh-my-hermes"),
    "omp": ("omp", "https://github.com/can1357/oh-my-pi"),
    "openclaude": ("openclaude", "https://github.com/Twigpine/openclaude"),
    "openclaw": ("openclaw", "https://docs.openclaw.ai/cli"),
    "opencode": ("opencode", "https://opencode.ai/docs/"),
    "pi": ("pi", "https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/cli.md"),
    "prime-agent": ("prime-agent", "https://github.com/PrimeIntellect-ai/prime-agent"),
    "qwen-code": ("qwen", "https://qwenlm.github.io/qwen-code-docs/en/developers/development/deployment/"),
    "rovo": ("acli", "https://support.atlassian.com/rovo/docs/install-and-run-rovo-dev-cli-on-your-device/"),
    "trae": ("traecli", "https://docs.trae.cn/cli_get-started-with-trae-cli-2"),
}


def _load_doc() -> dict:
    return json.loads(HARNESSES_PATH.read_text(encoding="utf-8"))


def _windows_account_hashes() -> set[str]:
    """식별자 표의 Windows 계정 이름 해시(소문자 낱말의 sha256). 표가 없는 트리(공개판)에서는 빈 집합이다."""
    if not IDENTIFIERS_PATH.is_file():
        return set()
    table = json.loads(IDENTIFIERS_PATH.read_text(encoding="utf-8"))
    return {row["sha256"] for row in table.get("words", []) if row.get("category") == "account-windows"}


def test_orca_importer_script_is_removed():
    assert not (REPO_ROOT / "scripts" / "import_orca_harnesses.py").exists()


def test_harnesses_json_top_level_and_no_orca_or_personal_refs():
    raw = HARNESSES_PATH.read_text(encoding="utf-8")
    lowered = raw.lower()
    assert "orca" not in lowered
    assert "app.asar" not in lowered
    accounts = _windows_account_hashes()
    if accounts:                                                    # 공개판에는 표가 없어 이 단언만 건너뛴다
        words = {hashlib.sha256(word.encode("utf-8")).hexdigest() for word in re.findall(r"[a-z0-9]+", lowered)}
        assert not words & accounts

    doc = json.loads(raw)
    assert set(doc.keys()) == {"note", "harnesses"}
    assert len(doc["harnesses"]) >= 37


def test_every_harness_entry_has_official_docs_url_and_clean_schema():
    doc = _load_doc()
    for row in doc["harnesses"]:
        hid = row.get("id")
        assert isinstance(hid, str) and hid
        docs_url = row.get("docs_url")
        assert isinstance(docs_url, str) and docs_url.startswith("https://"), f"{hid} missing https docs_url"
        assert row.get("source") in ("official", "local"), f"{hid} has unexpected source {row.get('source')!r}"
        leaked = ORCA_ONLY_FIELDS & set(row.keys())
        assert not leaked, f"{hid} still has Orca-specific fields: {sorted(leaked)}"


def test_docs_url_matches_detect_and_launch_cli_for_every_entry():
    doc = _load_doc()
    by_id = {r["id"]: r for r in doc["harnesses"]}
    assert set(by_id) == set(EXPECTED_CLI_DOCS)

    for hid, (expected_detect, expected_docs_url) in EXPECTED_CLI_DOCS.items():
        row = by_id[hid]
        assert row.get("detect") == expected_detect, f"{hid} detect mismatch: {row.get('detect')!r}"
        assert row.get("docs_url") == expected_docs_url, f"{hid} docs_url mismatch: {row.get('docs_url')!r}"
        launch = row.get("launch") or []
        if launch:
            assert launch[0] == expected_detect, f"{hid} launch[0] {launch[0]!r} != detect {expected_detect!r}"

    trae = by_id["trae"]
    assert trae["detect"] == "traecli"
    assert trae["launch"] == ["traecli"]
    assert trae["docs_url"] == "https://docs.trae.cn/cli_get-started-with-trae-cli-2"
    assert "bytedance/trae-agent" not in trae["docs_url"]


def test_measured_headless_and_install_login_metadata_preserved():
    doc = _load_doc()
    by_id = {r["id"]: r for r in doc["harnesses"]}

    claude = by_id["claude"]
    assert claude["measured"] is True
    assert claude["headless"] == ["claude", "-p", "{prompt}"]
    assert claude["login"] == "claude auth login"

    codex = by_id["codex"]
    assert codex["measured"] is True
    assert codex["headless"] == ["codex", "exec", "{prompt}"]
    assert codex["login"] == "codex login"
    assert codex["install"]["win32"] == "npm i -g @openai/codex"


def test_tracked_harnesses_json_contains_local_dsh_row():
    doc = _load_doc()
    dsh = next((r for r in doc["harnesses"] if r.get("id") == "dsh"), None)
    assert dsh is not None, "registry/harnesses.json must carry a dsh row so scan() finds dsh on PATH"
    assert dsh["detect"] == "dsh"
    assert dsh["source"] == "local"
    assert dsh["headless"] is None and dsh["measured"] is False
    assert dsh["docs_url"] == "https://github.com/deepseek-ai/deepseek-harness"
    assert dsh["install"] == {
        "win32": "npm i -g @deepseek-ai/dsh",
        "linux": "npm i -g @deepseek-ai/dsh",
        "darwin": "npm i -g @deepseek-ai/dsh",
    }
