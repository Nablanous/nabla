"""연결 방식이 말하는 과금(D527) — Hermes 는 설치(프로필)마다 계정 · OAuth 연결이면 구독, API 키 연결이면 종량이고, dsh 는 키라 종량이다.

잠그는 것 넷. ① 같은 PC 의 Hermes 둘이 프로필마다 다른 답을 낸다(선언 하나를 모두에 씌우지 않는다). ② 키 연결은 종량 증거라 사람의 선언이 낮추지 못하고,
계정 연결은 자격 파일이 있을 때만 구독이다. ③ 판정하지 않는 제공자(둘 다 되는 Anthropic 등)는 모름 = 종량이고 사람이 선언할 수 있다.
④ `auth.json` · `.env` 는 열지 않는다 — 있는지와 `config.yaml` 의 제공자 이름만 본다.
"""
from __future__ import annotations

import builtins
import json
import pathlib

import pytest

from backend import agent_billing, roster, spend_gate as gate, storage

SENTINEL = "sentinel-not-a-real-credential"


def _cli(model_id: str, args: list[str], home: pathlib.Path, command: str = "hermes") -> dict:
    return {"id": model_id, "interface": "cli", "adapter": "external", "command": command, "cli_model": "agent-default",
            "submodels": ["agent-default"], "cli": {"args": args, "output": "text", "env": {"HERMES_HOME": str(home)}}}


@pytest.fixture
def world(tmp_path, monkeypatch):
    """임시 뿌리 — Hermes 홈 하나(기본 프로필 `nous` + 자격 파일, `nabla-worker` 프로필 `openrouter`)와 그것을 가리키는 등록 넷, dsh 등록 하나."""
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    hermes = tmp_path / "hermes-home"
    worker = hermes / "profiles" / "nabla-worker"
    worker.mkdir(parents=True)
    (hermes / "config.yaml").write_text("model:\n  default: hermes-4-405b\n  provider: nous\n", encoding="utf-8")
    (hermes / "auth.json").write_text(json.dumps({"providers": {"nous": {"refresh_token": SENTINEL}}}), encoding="utf-8")
    (hermes / ".env").write_text(f"OPENROUTER_API_KEY={SENTINEL}\n", encoding="utf-8")
    (worker / "config.yaml").write_text("model:\n  default: some/model\n  provider: openrouter\n", encoding="utf-8")
    (worker / ".env").write_text(f"OPENROUTER_API_KEY={SENTINEL}\n", encoding="utf-8")
    models = [
        _cli("hermes-cli", ["chat", "-q", "{prompt}"], hermes),
        _cli("hermes-worker", ["--profile", "nabla-worker", "chat", "-q", "{prompt}"], hermes),
        _cli("hermes-flag", ["chat", "--provider", "openrouter", "-q", "{prompt}"], hermes),
        _cli("dsh-agent", ["--profile", "headless", "{prompt}"], hermes, command="dsh"),
    ]
    reg = tmp_path / "registry"
    (reg / "roster").mkdir(parents=True)
    (reg / "models.json").write_text(json.dumps(models), encoding="utf-8")
    docs = {"hermes": ("cli", "hermes-cli"), "hermes-worker": ("cli", "hermes-worker"), "hermes-flag": ("cli", "hermes-flag"),
            "dsh-agent": ("dsh", "dsh-agent")}
    for aid, (runtime, model_id) in docs.items():
        (reg / "roster" / f"{aid}.json").write_text(json.dumps(
            {"id": aid, "name": aid, "runtime": runtime, "engine": {"model_id": model_id}, "harness": {}, "source": "user"}), encoding="utf-8")
    return {"hermes": hermes, "worker": worker}


def _classify(aid: str) -> dict:
    doc = roster.get_agent(aid)
    entry = roster.model_entry(doc)
    pair = gate.make_pair(agent_id=aid, harness=entry["id"], model=gate.effective_model(entry), effort="")
    return gate.classify_pair(pair, entry)


def test_each_hermes_install_is_billed_by_its_own_connection(world):
    """같은 PC 의 Hermes 둘 — 기본 프로필은 Nous Portal 계정(구독), `nabla-worker` 프로필은 OpenRouter 키(종량)."""
    main = agent_billing.connection(roster.get_agent("hermes"))
    worker = agent_billing.connection(roster.get_agent("hermes-worker"))
    assert main == {"vendor": "hermes", "auth_method": "account", "logged_in": True, "provider": "nous"}
    assert worker == {"vendor": "hermes", "auth_method": "api_key", "logged_in": None, "provider": "openrouter"}
    assert _classify("hermes") == {"class": gate.SUBSCRIPTION, "basis": "official_status"}
    assert _classify("hermes-worker") == {"class": gate.METERED, "basis": "official_status"}


def test_the_provider_flag_of_the_run_declaration_wins_over_config_yaml(world):
    got = agent_billing.connection(roster.get_agent("hermes-flag"))
    assert got["provider"] == "openrouter" and got["auth_method"] == "api_key"         # config.yaml 은 nous 지만 그 호출은 openrouter 로 돈다
    assert _classify("hermes-flag")["class"] == gate.METERED


def test_an_account_connection_without_its_credential_file_is_not_a_subscription(world):
    (world["hermes"] / "auth.json").unlink()
    assert agent_billing.connection(roster.get_agent("hermes"))["logged_in"] is False
    assert _classify("hermes") == {"class": gate.METERED, "basis": "unknown"}                 # 모름 = 종량 - 사람이 선언할 수 있다


def test_a_key_connection_is_metered_evidence_that_a_declaration_cannot_lower(world):
    for aid in ("hermes-worker", "dsh-agent"):
        doc = roster.get_agent(aid)
        entry = roster.model_entry(doc)
        pair = gate.make_pair(agent_id=aid, harness=entry["id"], model=gate.effective_model(entry), effort="")
        ident = agent_billing.connection(doc, entry)
        assert ident["auth_method"] == "api_key"
        declared = gate.billing_class(pair, entry, roster_doc=doc, binding={"billing": "subscription"}, identity=ident)
        assert declared == {"class": gate.METERED, "basis": "official_status"}, aid
    assert _classify("dsh-agent") == {"class": gate.METERED, "basis": "official_status"}


def test_a_provider_that_can_be_either_is_left_to_a_declaration(world):
    """Anthropic 은 Claude Max OAuth 와 API 키 둘 다 된다 · Copilot 은 기기 로그인과 토큰 · custom 과 그 별칭(ollama · local)은 끝점이 정한다 · `auto` 는 가진 자격으로
    고른다 — 이름만으로 갈리지 않는다. 표에 없는 이름은 여기가 아니라 종량이다(아래 — API 는 API)."""
    for provider in ("anthropic", "Claude", "copilot", "custom", "custom:office-gpu", "ollama", "lmstudio", "LM_Studio", "auto"):
        (world["hermes"] / "config.yaml").write_text(f"model:\n  provider: {provider}\n", encoding="utf-8")
        assert agent_billing.connection(roster.get_agent("hermes")) is None, provider
        assert _classify("hermes") == {"class": gate.METERED, "basis": "unknown"}, provider
    doc, entry = roster.get_agent("hermes"), roster.model_entry(roster.get_agent("hermes"))
    pair = gate.make_pair(agent_id="hermes", harness=entry["id"], model=gate.effective_model(entry), effort="")
    assert gate.billing_class(pair, entry, roster_doc=doc, binding={"billing": "subscription"},
                              identity=agent_billing.connection(doc, entry)) == {"class": gate.SUBSCRIPTION, "basis": "declared"}


def test_openrouter_over_oauth_and_cloud_credentials_are_still_metered():
    """OpenRouter 는 OAuth 로 붙어도 크레딧이 토큰마다 줄고, Vertex · Bedrock 은 클라우드 자격의 종량이다 — 계정 연결이라고 구독으로 읽지 않는다."""
    assert {"openrouter", "vertex", "bedrock"} <= agent_billing.HERMES_METERED_PROVIDERS
    assert not agent_billing.HERMES_ACCOUNT_PROVIDERS & agent_billing.HERMES_METERED_PROVIDERS
    assert not {"anthropic", "copilot", "copilot-acp", "custom", "lmstudio", "actual"} & (
        agent_billing.HERMES_ACCOUNT_PROVIDERS | agent_billing.HERMES_METERED_PROVIDERS)


def test_credential_files_are_never_opened(world, monkeypatch):
    """`auth.json` 은 있는지만, `.env` 는 아예 보지 않는다 — 두 파일을 여는 순간 이 시험이 실패한다."""
    secret = {"auth.json", ".env"}

    def guard(name):
        if pathlib.Path(str(name)).name in secret:
            raise AssertionError(f"opened {pathlib.Path(str(name)).name}")

    real_open, real_read, real_bytes, real_path_open = builtins.open, pathlib.Path.read_text, pathlib.Path.read_bytes, pathlib.Path.open
    monkeypatch.setattr(builtins, "open", lambda f, *a, **k: (guard(f), real_open(f, *a, **k))[1])
    monkeypatch.setattr(pathlib.Path, "read_text", lambda self, *a, **k: (guard(self), real_read(self, *a, **k))[1])
    monkeypatch.setattr(pathlib.Path, "read_bytes", lambda self, *a, **k: (guard(self), real_bytes(self, *a, **k))[1])
    monkeypatch.setattr(pathlib.Path, "open", lambda self, *a, **k: (guard(self), real_path_open(self, *a, **k))[1])
    got = [agent_billing.connection(roster.get_agent(aid)) for aid in ("hermes", "hermes-worker", "hermes-flag", "dsh-agent")]
    assert [g["auth_method"] for g in got] == ["account", "api_key", "api_key", "api_key"]
    assert SENTINEL not in json.dumps(got)


def test_other_agents_are_not_judged_here(world):
    assert agent_billing.connection({"id": "x", "runtime": "cli", "engine": {"command": "kimi"}}) is None
    assert agent_billing.connection(None) is None


def _write_doc(world_root: pathlib.Path, doc: dict) -> None:
    (world_root / "registry" / "roster" / f"{doc['id']}.json").write_text(json.dumps({"harness": {}, "source": "user", **doc}), encoding="utf-8")


def test_the_measured_headless_argv_decides_the_provider_like_the_real_run(world, tmp_path):
    """PR #294 리뷰 P1 — 프로필은 `nous` 인데 어댑터가 쓰는 실측 argv(`engine.headless.args`)가 `--provider openrouter` 로 돌면 그 실행은 유료다."""
    _write_doc(tmp_path, {"id": "hermes-measured", "name": "m", "runtime": "cli", "engine": {
        "model_id": "hermes-cli", "headless": {"args": ["chat", "--provider", "openrouter", "-q", "{prompt}"]}}})
    got = agent_billing.connection(roster.get_agent("hermes-measured"))
    assert got["auth_method"] == "api_key" and got["provider"] == "openrouter"
    assert _classify("hermes-measured") == {"class": gate.METERED, "basis": "official_status"}


def test_an_account_flag_on_one_path_does_not_make_the_other_paths_a_subscription(world, tmp_path):
    """선언 argv 만 `--provider nous` 이고 실측 argv 에는 플래그가 없다 — 실측 형태는 프로필의 제공자(여기서는 openrouter)로 돈다. 형태 하나라도 종량이면 종량이다."""
    (world["hermes"] / "config.yaml").write_text("model:\n  provider: openrouter\n", encoding="utf-8")
    models = json.loads((tmp_path / "registry" / "models.json").read_text(encoding="utf-8"))
    models.append(_cli("hermes-nous-flag", ["chat", "--provider", "nous", "-q", "{prompt}"], world["hermes"]))
    (tmp_path / "registry" / "models.json").write_text(json.dumps(models), encoding="utf-8")
    _write_doc(tmp_path, {"id": "hermes-split", "name": "s", "runtime": "cli", "engine": {
        "model_id": "hermes-nous-flag", "headless": {"args": ["chat", "-q", "{prompt}"]}}})
    assert agent_billing.connection(roster.get_agent("hermes-split"))["auth_method"] == "api_key"


def test_a_resume_template_and_the_last_flag_and_the_end_of_options_follow_argparse(world, tmp_path):
    _write_doc(tmp_path, {"id": "hermes-resume", "name": "r", "runtime": "cli", "engine": {
        "model_id": "hermes-cli", "resume": {"args": ["--provider", "openrouter", "--resume", "latest", "-q", "{prompt}"]}}})
    assert agent_billing.connection(roster.get_agent("hermes-resume"))["auth_method"] == "api_key"      # 재개 형태는 유료 제공자로 돈다
    _write_doc(tmp_path, {"id": "hermes-last", "name": "l", "runtime": "cli", "engine": {
        "model_id": "hermes-cli", "headless": {"args": ["chat", "--provider", "openrouter", "--provider", "nous", "-q", "{prompt}"]}}})
    last = agent_billing.connection(roster.get_agent("hermes-last"))
    assert last["auth_method"] == "account" and last["provider"] == "nous"                              # argparse 는 마지막 값이 이긴다
    _write_doc(tmp_path, {"id": "hermes-dashdash", "name": "d", "runtime": "cli", "engine": {
        "model_id": "hermes-cli", "headless": {"args": ["chat", "-q", "--", "--provider", "openrouter", "{prompt}"]}}})
    assert agent_billing.connection(roster.get_agent("hermes-dashdash"))["provider"] == "nous"          # `--` 뒤는 글이다
    _write_doc(tmp_path, {"id": "hermes-placeholder", "name": "p", "runtime": "cli", "engine": {
        "model_id": "hermes-cli", "headless": {"args": ["chat", "--provider", "{provider}", "-q", "{prompt}"]}}})
    assert agent_billing.connection(roster.get_agent("hermes-placeholder")) is None                     # 정할 수 없는 값은 판정하지 않는다


def test_api_is_api_a_flat_rate_key_plan_is_pay_per_use_and_never_a_subscription(world):
    """owner 결정(2026-10-29): Kimi · GLM · Alibaba 의 코딩 플랜처럼 API 키로 붙는 정액 요금제도 종량이다 — 선언으로도 구독이 되지 않는다."""
    for provider in ("kimi-coding", "zai", "alibaba-coding-plan", "minimax", "opencode-go"):
        (world["worker"] / "config.yaml").write_text(f"model:\n  provider: {provider}\n", encoding="utf-8")
        doc, entry = roster.get_agent("hermes-worker"), roster.model_entry(roster.get_agent("hermes-worker"))
        ident = agent_billing.connection(doc, entry)
        assert ident["auth_method"] == "api_key", provider
        pair = gate.make_pair(agent_id="hermes-worker", harness=entry["id"], model=gate.effective_model(entry), effort="")
        assert gate.billing_class(pair, entry, roster_doc=doc, binding={"billing": "subscription"}, identity=ident) == {
            "class": gate.METERED, "basis": "official_status"}, provider


def test_a_cli_registration_that_names_an_api_key_is_pay_per_use_but_an_api_row_keeps_its_own_rules(world, tmp_path):
    _write_doc(tmp_path, {"id": "kimi-key", "name": "k", "runtime": "cli", "engine": {"command": "kimi", "args": ["--print", "{prompt}"]},
                          "auth": {"api_key_env": "KIMI_API_KEY"}})
    got = agent_billing.connection(roster.get_agent("kimi-key"), {"interface": "cli", "command": "kimi"})
    assert got == {"vendor": "registration", "auth_method": "api_key", "logged_in": None, "provider": None}
    assert gate._official(got) == gate.METERED
    local = {"id": "local-api", "name": "l", "runtime": "openai_compat", "engine": {"model_id": "x"}, "auth": {"api_key_env": "LOCAL_DUMMY_KEY"}}
    assert agent_billing.connection(local, {"interface": "api", "api": {"base_url": "http://127.0.0.1:11434/v1"}}) is None


def _profile(world_root: pathlib.Path, name: str, provider: str, signed_in: bool) -> pathlib.Path:
    home = world_root / "hermes-home" / "profiles" / name
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(f"model:\n  provider: {provider}\n", encoding="utf-8")
    if signed_in:
        (home / "auth.json").write_text(json.dumps({"providers": {provider: {"refresh_token": SENTINEL}}}), encoding="utf-8")
    return home


def _add_model(world_root: pathlib.Path, row: dict) -> None:
    path = world_root / "registry" / "models.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps([*rows, row]), encoding="utf-8")


def test_a_group_that_drops_out_without_its_value_is_judged_like_the_real_run(world, tmp_path):
    """PR #294 리뷰 2회차 P1 — 기본 argv 가 `--provider openrouter` 이고 `model_args` 가 `--provider nous --model {model}` 이면, 모델을 고르지 않은 실행은
    그 묶음이 빠져 OpenRouter 로 돈다(어댑터 `_fill`). 묶음을 늘 넣던 판정은 Nous 구독으로 읽었다."""
    row = _cli("hermes-groups", ["chat", "--provider", "openrouter", "-q", "{prompt}"], world["hermes"])
    row["cli"]["model_args"] = ["--provider", "nous", "--model", "{model}"]
    _add_model(tmp_path, row)
    _write_doc(tmp_path, {"id": "hermes-groups", "name": "g", "runtime": "cli", "engine": {"model_id": "hermes-groups"}})
    got = agent_billing.connection(roster.get_agent("hermes-groups"))
    assert got["auth_method"] == "api_key" and got["provider"] == "openrouter"


def test_an_appended_resume_template_comes_after_the_groups_like_the_real_run(world, tmp_path):
    """덧붙는 재개는 묶음 뒤에 온다(어댑터: base + groups + resume) — 재개 실행의 마지막 `--provider` 는 재개 템플릿의 것이다."""
    row = _cli("hermes-tail", ["chat", "-q", "{prompt}"], world["hermes"])
    row["supports_session"] = True
    row["cli"]["usage_file_args"] = ["--provider", "nous", "--usage-file", "{usage_file}"]
    _add_model(tmp_path, row)
    _write_doc(tmp_path, {"id": "hermes-tail", "name": "t", "runtime": "cli", "engine": {
        "model_id": "hermes-tail", "resume": {"args": ["--provider", "openrouter", "--resume", "{session}"]}}})
    got = agent_billing.connection(roster.get_agent("hermes-tail"))
    assert got["auth_method"] == "api_key" and got["provider"] == "openrouter"


def test_each_run_form_reads_its_own_profile_and_credential_file(world, tmp_path):
    """PR #294 리뷰 2회차 P1 — 첫 실행은 `--profile acct`(Nous 계정), 통째로 갈아끼우는 재개는 `--profile paid`(OpenRouter 키)면 재개 실행은 유료다.
    모든 형태가 계정 제공자여도 자격 파일은 형태마다 그 프로필에서 본다."""
    _profile(tmp_path, "acct", "nous", signed_in=True)
    _profile(tmp_path, "paid", "openrouter", signed_in=False)
    _profile(tmp_path, "acct-unsigned", "nous", signed_in=False)
    _add_model(tmp_path, _cli("hermes-acct", ["--profile", "acct", "chat", "-q", "{prompt}"], world["hermes"]))
    for aid, other in (("hermes-paid-resume", "paid"), ("hermes-acct-resume", "acct"), ("hermes-unsigned-resume", "acct-unsigned")):
        _write_doc(tmp_path, {"id": aid, "name": aid, "runtime": "cli", "engine": {
            "model_id": "hermes-acct", "resume": {"args": ["--profile", other, "--resume", "latest", "-q", "{prompt}"]}}})
    paid = agent_billing.connection(roster.get_agent("hermes-paid-resume"))
    assert paid["auth_method"] == "api_key" and paid["provider"] == "openrouter"
    assert agent_billing.connection(roster.get_agent("hermes-acct-resume")) == {
        "vendor": "hermes", "auth_method": "account", "logged_in": True, "provider": "nous"}
    unsigned = agent_billing.connection(roster.get_agent("hermes-unsigned-resume"))
    assert unsigned["auth_method"] == "account" and unsigned["logged_in"] is False                  # 재개 프로필에는 자격 파일이 없다 — 구독이 아니다
    assert gate._official(unsigned) is None


def test_acp_rows_and_unreadable_profile_names_follow_the_same_rules(world, tmp_path):
    _add_model(tmp_path, {"id": "hermes-acp-nous", "interface": "cli", "adapter": "acp", "command": "hermes",
                          "acp": {"args": ["acp"], "env": {"HERMES_HOME": str(world["hermes"])}}})
    _add_model(tmp_path, {"id": "hermes-acp-paid", "interface": "cli", "adapter": "acp", "command": "hermes",
                          "acp": {"args": ["--provider", "openrouter", "acp"], "env": {"HERMES_HOME": str(world["hermes"])}}})
    _write_doc(tmp_path, {"id": "hermes-acp-nous", "name": "a", "runtime": "cli", "engine": {"model_id": "hermes-acp-nous"}})
    _write_doc(tmp_path, {"id": "hermes-acp-paid", "name": "b", "runtime": "cli", "engine": {"model_id": "hermes-acp-paid"}})
    assert agent_billing.connection(roster.get_agent("hermes-acp-nous"))["auth_method"] == "account"
    assert agent_billing.connection(roster.get_agent("hermes-acp-paid"))["auth_method"] == "api_key"
    _write_doc(tmp_path, {"id": "hermes-bad-profile", "name": "x", "runtime": "cli", "engine": {
        "model_id": "hermes-cli", "headless": {"args": ["--profile", "Bad Name!", "chat", "-q", "{prompt}"]}}})
    assert agent_billing.connection(roster.get_agent("hermes-bad-profile")) is None                     # Hermes 가 받지 않는 이름 — 판정하지 않는다


def test_a_later_paid_run_form_wins_over_an_earlier_undecided_one(world, tmp_path):
    """PR #294 리뷰 3회차 P1 — 앞 형태(기본 프로필 `anthropic` — 판정 불가)에서 곧바로 멈추면 재개 argv 의 `--provider openrouter` 를 못 보고,
    사람의 Subscription 선언이 유료 재개를 구독으로 열었다. 모든 형태를 끝까지 보고 종량 증거가 이긴다."""
    (world["hermes"] / "config.yaml").write_text("model:\n  provider: anthropic\n", encoding="utf-8")
    _write_doc(tmp_path, {"id": "hermes-late-paid", "name": "l", "runtime": "cli", "engine": {
        "model_id": "hermes-cli", "resume": {"args": ["--provider", "openrouter", "--resume", "latest", "-q", "{prompt}"]}}})
    doc = roster.get_agent("hermes-late-paid")
    entry = roster.model_entry(doc)
    got = agent_billing.connection(doc, entry)
    assert got["auth_method"] == "api_key" and got["provider"] == "openrouter"
    pair = gate.make_pair(agent_id="hermes-late-paid", harness=entry["id"], model=gate.effective_model(entry), effort="")
    assert gate.billing_class(pair, entry, roster_doc=doc, binding={"billing": "subscription"}, identity=got) == {
        "class": gate.METERED, "basis": "official_status"}
    _write_doc(tmp_path, {"id": "hermes-bad-then-paid", "name": "b", "runtime": "cli", "engine": {
        "model_id": "hermes-cli", "headless": {"args": ["--profile", "Bad Name!", "chat", "-q", "{prompt}"]},
        "resume": {"args": ["--provider", "openrouter", "--resume", "latest", "-q", "{prompt}"]}}})
    assert agent_billing.connection(roster.get_agent("hermes-bad-then-paid"))["auth_method"] == "api_key"   # 틀린 프로필의 형태도 멈추지 않는다
    _write_doc(tmp_path, {"id": "hermes-bad-and-paid", "name": "c", "runtime": "cli", "engine": {
        "model_id": "hermes-cli", "headless": {"args": ["--profile", "Bad Name!", "chat", "--provider", "openrouter", "-q", "{prompt}"]}}})
    assert agent_billing.connection(roster.get_agent("hermes-bad-and-paid"))["auth_method"] == "api_key"  # 명시한 유료 제공자는 프로필을 몰라도 종량이다


def test_the_hermes_home_comes_from_the_env_the_real_adapter_uses(world, tmp_path, monkeypatch):
    """PR #294 리뷰 3회차 P1 — ACP 실행은 `acp.env` 로, 외부 어댑터는 `clean_env` + `cli.env` 로 돈다. 판정이 다른 환경(`cli.env` · `engine.env`)으로
    홈을 풀면 Nous 계정 홈의 증거로 OpenRouter 키 홈의 유료 실행을 구독으로 읽는다."""
    paid = tmp_path / "paid-home"
    paid.mkdir()
    (paid / "config.yaml").write_text("model:\n  provider: openrouter\n", encoding="utf-8")
    _add_model(tmp_path, {"id": "hermes-acp-split", "interface": "cli", "adapter": "acp", "command": "hermes",
                          "cli": {"env": {"HERMES_HOME": str(world["hermes"])}},                 # 판정이 예전에 읽던 자리(Nous 계정 홈)
                          "acp": {"args": ["acp"], "env": {"HERMES_HOME": str(paid)}}})       # 실제 ACP 실행의 자리(OpenRouter 키 홈)
    _write_doc(tmp_path, {"id": "hermes-acp-split", "name": "a", "runtime": "cli", "engine": {"model_id": "hermes-acp-split"}})
    got = agent_billing.connection(roster.get_agent("hermes-acp-split"))
    assert got["auth_method"] == "api_key" and got["provider"] == "openrouter"
    monkeypatch.setenv("HERMES_HOME", str(paid))                                                 # 외부 어댑터는 사람의 환경을 그대로 물려준다
    _add_model(tmp_path, {"id": "hermes-plain", "interface": "cli", "adapter": "external", "command": "hermes",
                          "cli": {"args": ["chat", "-q", "{prompt}"], "output": "text"}})
    _write_doc(tmp_path, {"id": "hermes-engine-env", "name": "e", "runtime": "cli", "engine": {
        "model_id": "hermes-plain", "env": {"HERMES_HOME": str(world["hermes"])}}})                 # 이 행의 실행은 engine.env 를 쓰지 않는다
    got = agent_billing.connection(roster.get_agent("hermes-engine-env"))
    assert got["auth_method"] == "api_key" and got["provider"] == "openrouter"


def test_hermes_provider_aliases_and_case_are_normalized_like_the_resolver(world):
    """PR #294 리뷰 4회차 P1 — 공식 별칭(`alibaba_coding` · `kimi-cn` · `glm` …)이 표에 없어 증거가 None 이 되고 사람의 선언이 비용 문을 열었다.
    Hermes 의 `resolve_provider` 와 같이 `strip().lower()` 다음 `_PROVIDER_ALIASES` 로 정본 id 를 정한다(argv · config.yaml 둘 다)."""
    paid = {"alibaba_coding": "alibaba-coding-plan", "Alibaba_Coding_Plan": "alibaba-coding-plan", "kimi-cn": "kimi-coding-cn",
            "moonshot": "kimi-coding", "GLM": "zai", "zhipu": "zai", "hf": "huggingface", "aws": "bedrock", "ollama_cloud": "ollama-cloud",
            " Kilo ": "kilocode", "vercel": "ai-gateway"}
    for raw, canon in paid.items():
        (world["worker"] / "config.yaml").write_text(f"model:\n  provider: {raw.strip()}\n", encoding="utf-8")
        got = agent_billing.connection(roster.get_agent("hermes-worker"))
        assert got["auth_method"] == "api_key" and got["provider"] == canon, raw
        doc, entry = roster.get_agent("hermes-worker"), roster.model_entry(roster.get_agent("hermes-worker"))
        pair = gate.make_pair(agent_id="hermes-worker", harness=entry["id"], model=gate.effective_model(entry), effort="")
        assert gate.billing_class(pair, entry, roster_doc=doc, binding={"billing": "subscription"}, identity=got) == {
            "class": gate.METERED, "basis": "official_status"}, raw                      # 선언으로 낮추지 못한다
    for raw, canon in {"chatgpt": "openai-codex", "grok-oauth": "xai-oauth", "qwen-portal": "qwen-oauth", "MiniMax_OAuth": "minimax-oauth"}.items():
        (world["hermes"] / "config.yaml").write_text(f"model:\n  provider: {raw}\n", encoding="utf-8")
        got = agent_billing.connection(roster.get_agent("hermes"))
        assert got["auth_method"] == "account" and got["provider"] == canon and got["logged_in"] is True, raw
    _write_doc(world["hermes"].parent, {"id": "hermes-flag-alias", "name": "f", "runtime": "cli", "engine": {
        "model_id": "hermes-cli", "headless": {"args": ["chat", "--provider", "alibaba_coding", "-q", "{prompt}"]}}})
    assert agent_billing.connection(roster.get_agent("hermes-flag-alias"))["provider"] == "alibaba-coding-plan"   # argv 의 값도 같은 정규화


def test_api_is_api_an_unknown_provider_name_is_metered_not_left_to_a_declaration(world):
    """계정 제공자도 판정 보류도 아닌 이름(표에 없는 별칭 · 새 제공자 · 문서에 끝점 이름으로만 나오는 `alibaba-cn`)은 종량 증거다 — 선언으로 구독이 되지 않는다.
    Hermes 는 모르는 제공자를 `invalid_provider` 로 거절하므로 이 판정이 막는 실행은 돈을 쓰지 않는다."""
    for raw in ("alibaba-cn", "some-new-provider", "openai"):
        (world["worker"] / "config.yaml").write_text(f"model:\n  provider: {raw}\n", encoding="utf-8")
        doc, entry = roster.get_agent("hermes-worker"), roster.model_entry(roster.get_agent("hermes-worker"))
        got = agent_billing.connection(doc, entry)
        assert got["auth_method"] == "api_key", raw
        pair = gate.make_pair(agent_id="hermes-worker", harness=entry["id"], model=gate.effective_model(entry), effort="")
        assert gate.billing_class(pair, entry, roster_doc=doc, binding={"billing": "subscription"}, identity=got)["class"] == gate.METERED, raw


def test_an_explicit_default_profile_reads_the_root_home(world, tmp_path):
    """PR #294 리뷰 4회차 P1 — `--profile default` 는 Hermes 가 받는 이름이고 루트 홈을 뜻한다(`normalize_profile_name` · `get_profile_dir`). 옛 추출기가 None 을 돌려
    판정 불가가 되어 사람의 선언이 이겼다. 루트의 제공자를 본다 — 루트가 OpenRouter 면 종량, Nous 계정이면 그 루트의 자격 파일로 구독."""
    for aid, flag in (("hermes-default", ["--profile", "default"]), ("hermes-default-eq", ["--profile=Default"]), ("hermes-p-default", ["-p", "DEFAULT"])):
        _write_doc(tmp_path, {"id": aid, "name": aid, "runtime": "cli", "engine": {
            "model_id": "hermes-cli", "headless": {"args": [*flag, "chat", "-q", "{prompt}"]}}})
        assert agent_billing.connection(roster.get_agent(aid)) == {"vendor": "hermes", "auth_method": "account", "logged_in": True, "provider": "nous"}, aid
    (world["hermes"] / "config.yaml").write_text("model:\n  provider: openrouter\n", encoding="utf-8")
    got = agent_billing.connection(roster.get_agent("hermes-default"))
    assert got["auth_method"] == "api_key" and got["provider"] == "openrouter"
    # HERMES_HOME 이 프로필 폴더를 가리켜도 `default` 는 그 조부모(루트)다 — 프로필 폴더의 계정 설정을 읽지 않는다
    _add_model(tmp_path, _cli("hermes-in-profile", ["--profile", "default", "chat", "-q", "{prompt}"], world["worker"]))
    (world["worker"] / "config.yaml").write_text("model:\n  provider: nous\n", encoding="utf-8")
    _write_doc(tmp_path, {"id": "hermes-in-profile", "name": "i", "runtime": "cli", "engine": {"model_id": "hermes-in-profile"}})
    got = agent_billing.connection(roster.get_agent("hermes-in-profile"))
    assert got["auth_method"] == "api_key" and got["provider"] == "openrouter"


def test_an_abbreviated_provider_option_is_read_like_argparse(world, tmp_path):
    """PR #294 리뷰 5회차 P1 — Hermes 의 파서는 `allow_abbrev` 가 기본값이라 `--prov openrouter` · `--prov=openrouter` 를 `--provider` 로 받는다. 정확한 꼴만 찾던
    판정은 Nous 프로필의 실제 OpenRouter 실행을 구독으로 읽었다. `--profile` 은 argparse 옵션이 아니어서 `--pro` 도 `--provider` 다."""
    for aid, args in (("hermes-prov", ["chat", "--prov", "openrouter", "-q", "{prompt}"]),
                      ("hermes-prov-eq", ["chat", "--prov=openrouter", "-q", "{prompt}"]),
                      ("hermes-pro", ["chat", "--pro", "OpenRouter", "-q", "{prompt}"]),
                      ("hermes-provide", ["chat", "--provide=kimi-cn", "-q", "{prompt}"])):
        _write_doc(tmp_path, {"id": aid, "name": aid, "runtime": "cli", "engine": {"model_id": "hermes-cli", "headless": {"args": args}}})
        got = agent_billing.connection(roster.get_agent(aid))
        assert got is not None and got["auth_method"] == "api_key", aid
    _write_doc(tmp_path, {"id": "hermes-prov-nous", "name": "n", "runtime": "cli", "engine": {
        "model_id": "hermes-cli", "headless": {"args": ["chat", "--prov", "chatgpt", "-q", "{prompt}"]}}})
    assert agent_billing.connection(roster.get_agent("hermes-prov-nous"))["provider"] == "openai-codex"   # 축약의 값도 같은 정규화


def test_a_run_that_ignores_the_user_config_does_not_use_config_yaml_as_evidence(world, tmp_path):
    """PR #294 리뷰 5회차 P1 — `--ignore-user-config` · `--safe-mode`(축약 포함)나 환경의 `HERMES_IGNORE_USER_CONFIG` · `HERMES_SAFE_MODE` 가 있으면 Hermes 는
    `config.yaml` 을 읽지 않고 자격만 읽는다. 설정의 Nous 를 구독 증거로 쓰면 자동 선택된 OpenRouter 키 실행이 구독이 된다 — 그때는 `HERMES_INFERENCE_PROVIDER`,
    그다음 `auto`(판정하지 않는다)다."""
    for aid, flag in (("hermes-iuc", "--ignore-user-config"), ("hermes-iuc-short", "--ignore-u"), ("hermes-safe", "--safe-mode"), ("hermes-sa", "--sa")):
        _write_doc(tmp_path, {"id": aid, "name": aid, "runtime": "cli", "engine": {
            "model_id": "hermes-cli", "headless": {"args": ["chat", flag, "-q", "{prompt}"]}}})
        assert roster.get_agent(aid) is not None, aid
        assert agent_billing.connection(roster.get_agent(aid)) is None, aid                       # 설정 없이는 auto — 판정하지 않는다(선언에 맡긴다)
    for aid, name, value, expect in (("hermes-iuc-env1", "HERMES_IGNORE_USER_CONFIG", "1", None), ("hermes-safe-env", "HERMES_SAFE_MODE", "true", None),
                                     ("hermes-iuc-env0", "HERMES_IGNORE_USER_CONFIG", "0", "account")):
        row = _cli(aid, ["chat", "-q", "{prompt}"], world["hermes"])
        row["cli"]["env"][name] = value
        _add_model(tmp_path, row)
        _write_doc(tmp_path, {"id": aid, "name": aid, "runtime": "cli", "engine": {"model_id": aid}})
        doc = roster.get_agent(aid)
        assert doc is not None, aid                                                              # 판정의 None 이 문서 없음 때문이 아니게
        got = agent_billing.connection(doc)
        assert (got["auth_method"] if got else None) == expect, (name, value)
    row = _cli("hermes-env-paid", ["chat", "--safe-mode", "-q", "{prompt}"], world["hermes"])
    row["cli"]["env"]["HERMES_INFERENCE_PROVIDER"] = "openrouter"
    _add_model(tmp_path, row)
    _write_doc(tmp_path, {"id": "hermes-env-paid", "name": "p", "runtime": "cli", "engine": {"model_id": "hermes-env-paid"}})
    got = agent_billing.connection(roster.get_agent("hermes-env-paid"))
    assert got["auth_method"] == "api_key" and got["provider"] == "openrouter"                  # 설정을 무시하면 환경의 제공자가 정한다


def test_the_environment_provider_fills_in_when_config_yaml_names_none(world, tmp_path):
    """Hermes 의 순서는 `config.yaml` 의 `model.provider`, 그다음 `HERMES_INFERENCE_PROVIDER`, 그다음 `auto` 다 — 설정이 비면 환경의 제공자로 판정한다."""
    (world["hermes"] / "config.yaml").write_text("model:\n  default: some-model\n", encoding="utf-8")
    for value, expect in (("openrouter", "api_key"), ("nous", "account"), ("", None)):
        row = _cli(f"hermes-envp-{value or 'empty'}", ["chat", "-q", "{prompt}"], world["hermes"])
        row["cli"]["env"]["HERMES_INFERENCE_PROVIDER"] = value
        _add_model(tmp_path, row)
        _write_doc(tmp_path, {"id": row["id"], "name": row["id"], "runtime": "cli", "engine": {"model_id": row["id"]}})
        assert roster.get_agent(row["id"]) is not None, row["id"]
        got = agent_billing.connection(roster.get_agent(row["id"]))
        assert (got["auth_method"] if got else None) == expect, value


def test_an_inline_model_map_is_read_and_an_unreadable_config_does_not_fall_back_to_the_environment(world, tmp_path):
    """PR #294 리뷰 6회차 P1 — `model: {default: …, provider: openrouter}` 를 요약기가 놓쳐 "제공자 없음"으로 읽고 `HERMES_INFERENCE_PROVIDER=nous` + `auth.json`
    으로 구독이라 했다. 흐름 꼴도 읽고, 확실히 읽지 못하는 꼴은 환경 변수로 넘어가지 않고 판정하지 않는다."""
    cases = (("model: {default: some/model, provider: openrouter}\n", "api_key"),
             ("model: {\n  default: some/model,\n  provider: \"OpenRouter\"\n}\n", "api_key"),
             ("model: {default: hermes-4-405b, provider: nous}\n", "account"),
             ("model: {default: some/model}\n", "account"),                       # 읽었고 제공자 없음 — 환경의 nous
             ("base: &b {provider: openrouter}\nmodel: *b\n", "api_key"),         # alias resolves via PyYAML -> openrouter (pay per use)
             ("model:\n  <<: *b\n", None),
             ("model:\n  provider: nous\nmodel:\n  provider: openrouter\n", None))
    for n, (text, expect) in enumerate(cases):
        home = tmp_path / f"inline-{n}"
        home.mkdir()
        (home / "config.yaml").write_text(text, encoding="utf-8")
        (home / "auth.json").write_text(json.dumps({"providers": {"nous": {"refresh_token": SENTINEL}}}), encoding="utf-8")
        row = _cli(f"hermes-inline-{n}", ["chat", "-q", "{prompt}"], home)
        row["cli"]["env"]["HERMES_INFERENCE_PROVIDER"] = "nous"
        _add_model(tmp_path, row)
        _write_doc(tmp_path, {"id": row["id"], "name": row["id"], "runtime": "cli", "engine": {"model_id": row["id"]}})
        assert roster.get_agent(row["id"]) is not None, row["id"]
        got = agent_billing.connection(roster.get_agent(row["id"]))
        assert (got["auth_method"] if got else None) == expect, text


def test_an_explicit_api_key_or_base_url_is_pay_per_use_even_for_an_account_provider(world, tmp_path):
    """PR #294 리뷰 6회차 P1 — `--api-key` · `--base-url`(축약 · `=` 꼴 포함)을 argv 에 주면 제공자 이름 · `auth.json` 과 상관없이 키 · 끝점 연결이다."""
    for n, extra in enumerate((["--api-key", "{key}"], ["--api-key=x"], ["--base-url", "http://h/v1"], ["--base-u=http://h/v1"], ["--api-k", "x"])):
        aid = f"hermes-explicit-{n}"
        _write_doc(tmp_path, {"id": aid, "name": aid, "runtime": "cli", "engine": {
            "model_id": "hermes-cli", "headless": {"args": ["chat", "--provider", "nous", *extra, "-q", "{prompt}"]}}})
        assert roster.get_agent(aid) is not None, aid
        got = agent_billing.connection(roster.get_agent(aid))
        assert got is not None and got["auth_method"] == "api_key", extra
    _write_doc(tmp_path, {"id": "hermes-after-dashdash", "name": "d", "runtime": "cli", "engine": {
        "model_id": "hermes-cli", "headless": {"args": ["chat", "--provider", "nous", "-q", "--", "--api-key"]}}})
    got = agent_billing.connection(roster.get_agent("hermes-after-dashdash"))
    assert got is not None and got["auth_method"] == "account"                                   # `--` 뒤는 글이다
def test_round7_symlink_and_unsupported_yaml_forms_are_unreadable(tmp_path):
    U = agent_billing._UNREADABLE
    # PyYAML reads indented documents and top-level flow maps — openrouter (pay per use) is the correct reading (review 10 P2)
    (tmp_path / "config.yaml").write_text("  model:\n    default: x\n    provider: openrouter\n", encoding="utf-8")
    assert agent_billing._model_provider(tmp_path) == "openrouter"
    (tmp_path / "config.yaml").write_text("{model: {default: x, provider: openrouter}}\n", encoding="utf-8")
    assert agent_billing._model_provider(tmp_path) == "openrouter"
    (tmp_path / "config.yaml").write_text("model:\n  provider: openrouter\n", encoding="utf-8")
    assert agent_billing._model_provider(tmp_path) == "openrouter"
    other = tmp_path / "real"
    other.mkdir()
    (other / "config.yaml").write_text("model:\n  provider: openrouter\n", encoding="utf-8")
    link = tmp_path / "linkhome"
    link.mkdir()
    try:
        (link / "config.yaml").symlink_to(other / "config.yaml")
    except OSError:
        pytest.skip("symlinks not permitted")
    assert agent_billing._model_provider(link) is U
    assert agent_billing._model_provider(tmp_path / "missing") is None


def test_model_provider_uses_a_real_yaml_loader_round9(tmp_path):
    """PR #294 리뷰 9회차 P1: 이스케이프 키 · 따옴표 안 `provider:` — 실제 YAML 로더로 읽고, 실패는 `_UNREADABLE`."""
    from backend import agent_billing as ab

    def read(text):
        (tmp_path / "config.yaml").write_text(text, encoding="utf-8")
        return ab._model_provider(tmp_path)

    assert read('model: {default: x, "prov\\u0069der": openrouter}\n') == ab._canonical("openrouter")
    assert read('model: {default: x, note: "hint, provider: nous"}\n') is None
    assert read('model: {default: x, note: "hint, provider: nous", provider: openrouter}\n') == ab._canonical("openrouter")
    assert read("model:\n  default: x\n  provider: nous\n  provider: openrouter\n") is ab._UNREADABLE
    assert read("model: [1, 2\n") is ab._UNREADABLE
    assert read("a: 1\n---\nmodel: {provider: openrouter}\n") is ab._UNREADABLE
    assert read("model:\n  sub:\n    provider: nous\n") is None
    assert read("model: gpt\n") is None


def test_model_provider_mirrors_hermes_resolution_round10(tmp_path):
    """PR #294 review 10 P1: model.provider, then model.default.provider (mapping), then root provider."""
    cases = (("provider: openrouter\nmodel:\n  default: x\n", "openrouter"),
             ("model:\n  default:\n    model: x\n    provider: openrouter\n", "openrouter"),
             ("provider: nous\nmodel:\n  provider: openrouter\n", "openrouter"),
             ("provider: openrouter\nmodel: x\n", "openrouter"),
             ("provider: openrouter\n", "openrouter"),
             ("model:\n  default: x\n", None),
             ("provider: [a]\nmodel: {default: x}\n", agent_billing._UNREADABLE))
    for text, expect in cases:
        (tmp_path / "config.yaml").write_text(text, encoding="utf-8")
        assert agent_billing._model_provider(tmp_path) == expect or agent_billing._model_provider(tmp_path) is expect, text


def test_model_provider_mirrors_hermes_alias_keys_round11(tmp_path):
    """PR #294 review 11 P1: Hermes reads nested providers under model.default, model.model and model.name
    (hermes_cli/config.py::_normalize_root_model_keys) before the root provider."""
    U = agent_billing._UNREADABLE
    cases = (("provider: nous\nmodel:\n  name: {model: x, provider: openrouter}\n", "openrouter"),
             ("provider: nous\nmodel:\n  model: {model: x, provider: openrouter}\n", "openrouter"),
             ("model:\n  model: {model: x, provider: openrouter}\n", "openrouter"),
             ("model:\n  default: {model: x, provider: nous}\n  name: {model: y, provider: openrouter}\n", "nous"),
             ("model:\n  default: {model: x, provider: auto}\n  model: {model: y, provider: openrouter}\n", "openrouter"),
             ("model:\n  provider: auto\n  name: {model: x, provider: openrouter}\n", "openrouter"),
             ("model:\n  provider: nous\n  name: {model: x, provider: openrouter}\n", "nous"),
             ("provider: nous\nmodel:\n  name: x\n", "nous"),
             ("provider: nous\nmodel:\n  name: {model: x}\n", "nous"),
             ("model:\n  name: {model: x, provider: [a]}\n", U),
             ("model:\n  name: [x]\n", U),
             ("model:\n  name: {model: x, provider: \"\"}\n", U))
    for text, expect in cases:
        (tmp_path / "config.yaml").write_text(text, encoding="utf-8")
        got = agent_billing._model_provider(tmp_path)
        assert got is expect if expect is U else got == agent_billing._canonical(expect), (text, got)
