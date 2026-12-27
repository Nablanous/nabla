"""에이전트 로고의 해소 규칙(D503) — `frontend/src/lib/agentLogoMap.js` 를 node 로 불러 표로 잰다.

로고 표(`assets/agent-logos/MANIFEST.json`)가 "어느 id 가 어느 로고인가" 를 말하고, 이 모듈이 에이전트 문서 하나를 로고 키로 푸는 규칙을 갖는다:
서버가 조인한 `harness_id` → 명령 이름 → Hermes 표지 → dsh 런타임 → 이 PC 의 모델 → 엔진 모델의 제공자 → 중립 로고. 이 시험은 그 규칙이 (1) 아는 id 는 전부 자기 로고로 풀고
(2) 모르는 id · 이상한 입력(`constructor` · `__proto__` · 빈 값)은 던지지 않고 중립 로고로 풀며 (3) 어떤 입력도 표에 없는 키를 내지 않는 것을 잠근다.
파일과 출처 쪽(해시 · 라이선스 · SVG 안전)은 `tests/governance/test_agent_logos.py` 가 잰다.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET

import pytest

from _paths import REPO_ROOT
from _optional import needs, needs_seed_roster

LIB = REPO_ROOT / "frontend" / "src" / "lib"
MAP = LIB / "agentLogoMap.js"
FAMILY = LIB / "nodeFamily.js"
CLOUD = REPO_ROOT / "frontend" / "src" / "features" / "agent-hub" / "personalServices.js"
PERSONAL = LIB / "personalAgent.js"
CONNECT = REPO_ROOT / "frontend" / "src" / "features" / "agent-hub" / "connect" / "connectModel.js"
LOGOS = REPO_ROOT / "frontend" / "src" / "assets" / "agent-logos"
MANIFEST = json.loads((LOGOS / "MANIFEST.json").read_text(encoding="utf-8"))
FALLBACK = MANIFEST["fallback"]

# 호출 한 줄은 [대상, 이름, 인자들] — 대상은 "resolver"(만든 해소기) 거나 모듈 경로. 함수면 부르고 상수면 값을 돌려준다.
RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [manifestPath, callsPath] = process.argv.slice(2)
const mods = {}
const load = async (p) => (mods[p] ??= await import(pathToFileURL(p).href))
const manifest = JSON.parse(readFileSync(manifestPath, 'utf8'))
const spec = JSON.parse(readFileSync(callsPath, 'utf8'))
const map = await load(spec.map)
const { API_RUNTIMES } = await load(spec.family)
const resolver = map.createLogoResolver(manifest, { apiRuntimes: API_RUNTIMES })
const out = []
for (const [target, name, args] of spec.items) {
  const owner = target === 'resolver' ? resolver : target === 'map' ? map : await load(target)
  const value = owner[name]
  out.push((typeof value === 'function' ? value.apply(owner, args || []) : value) ?? null)
}
process.stdout.write(JSON.stringify(out))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


def _js(tmp_path, items):
    runner = tmp_path / "agent-logo-map.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    calls = tmp_path / "calls.json"
    calls.write_text(json.dumps({"map": str(MAP), "family": str(FAMILY), "items": items}, ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([_node(), str(runner), str(LOGOS / "MANIFEST.json"), str(calls)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    out = json.loads(proc.stdout)
    assert len(out) == len(items)
    return out


def _known(key):
    assert key in MANIFEST["logos"], f"표에 없는 로고 키 {key!r}"
    return key


def _agent_key(agent, ref=None):
    return ("resolver", "agentKey", [agent, ref])


# ── 아는 id 는 전부 자기 로고로 ─────────────────────────────────────────
def test_every_harness_name_resolves_by_reference_and_by_command(tmp_path):
    """카탈로그 id · 감지 명령 전부가 — id 하나로 부를 때도, 명령 이름만 있는 에이전트 문서(서버 조인이 빈 편)로도 — 표가 말하는 로고로 풀린다."""
    table = MANIFEST["ids"]["harness"]
    names = sorted(table)
    items = [_agent_key(None, n) for n in names] + [_agent_key({"id": f"mine-{n}", "runtime": "cli", "engine": {"command": n}}) for n in names]
    out = _js(tmp_path, items)
    by_ref, by_command = out[:len(names)], out[len(names):]
    for name, ref_key, cmd_key in zip(names, by_ref, by_command):
        assert _known(ref_key) == table[name], f"{name} (id 로 부를 때)"
        assert _known(cmd_key) == table[name], f"{name} (명령 이름으로)"


def test_the_server_joined_harness_id_wins_over_everything_else(tmp_path):
    """서버가 조인한 `harness_id` 가 정본이다 — 엔진이 다른 말을 해도(Hermes 표지 · 다른 제공자의 모델) 조인이 이긴다."""
    docs = [
        {"id": "hermes-x", "harness_id": "claude", "runtime": "cli", "engine": {"command": "hermes", "model_id": "hermes"}},
        {"id": "a", "harness_id": "cursor", "runtime": "cli", "engine": {"command": "claude", "model_id": "claude-code"}},
        {"id": "b", "harness_id": "dsh", "runtime": "dsh", "engine": {"model_id": "kimi"}},
    ]
    assert _js(tmp_path, [_agent_key(d) for d in docs]) == ["claude", "cursor", "deepseek"]


EXPECTED_ROSTER = {  # 이 레포의 로스터 편마다 기대하는 얼굴 — 새 편은 아래 시험이 "중립이 아님" 만 잰다
    "agy": "antigravity", "claude": "claude", "codex": "openai", "cursor": "cursor", "deepseek-v4-flash": "deepseek",
    "grok": "grok", "hermes": "hermes", "kimi": "kimi", "opencode": "opencode",
}


@needs_seed_roster
def test_every_roster_agent_gets_a_real_face(tmp_path, monkeypatch):
    """`registry/roster/*.json` 전부가 서버 조인(`harness_id`)을 얹은 문서로 중립이 아닌 로고를 얻는다 — 조인은 pty 전송로의 `harness_row_for` 그대로다."""
    from backend import storage
    from backend.executor.sessions import harness_row_for

    monkeypatch.setattr(storage, "registry_dir", lambda: REPO_ROOT / "registry")
    models = json.loads((REPO_ROOT / "registry" / "models.json").read_text(encoding="utf-8"))
    models = models.get("models", []) if isinstance(models, dict) else models
    docs = []
    for path in sorted((REPO_ROOT / "registry" / "roster").glob("*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        engine = doc.get("engine") or {}
        entry = next((m for m in models if isinstance(m, dict) and m.get("id") == engine.get("model_id")), None)
        cmd = (engine.get("command") or (entry or {}).get("command") or "").strip()
        merged = {**(entry or {}), **({"command": cmd} if cmd else {})}
        row = harness_row_for(doc["id"], merged) if doc.get("runtime") in ("cli", "dsh") else None
        docs.append({**doc, "harness_id": (row or {}).get("id")})
    assert docs
    keys = _js(tmp_path, [_agent_key(d) for d in docs])
    for doc, key in zip(docs, keys):
        assert _known(key) != FALLBACK, f"{doc['id']}: 중립 로고다 — 하네스 {doc['harness_id']!r}, 런타임 {doc.get('runtime')!r}"
        if doc["id"] in EXPECTED_ROSTER:
            assert key == EXPECTED_ROSTER[doc["id"]], doc["id"]


# ── 모르는 입력은 던지지 않고 중립으로 ──────────────────────────────────
HOSTILE = ["no-such-agent", "", "constructor", "__proto__", "toString", "hasOwnProperty", "valueOf", "../x", "x\n", "a" * 500]
# id 로 부를 때는 대소문자와 모양까지 정확해야 한다(표는 서버가 정한 id 를 그대로 적는다). 이름 짐작(모델 id · 서브모델)은 일부러 느슨하니 이 목록은 거기에 쓰지 않는다.
HOSTILE_REF = HOSTILE + ["Claude", "CLAUDE ", "../claude", "claude\n"]


def test_unknown_and_hostile_inputs_fall_back_to_the_neutral_logo(tmp_path):
    items = [_agent_key(None, None)] + [_agent_key(None, n) for n in HOSTILE_REF]
    items += [_agent_key({}), _agent_key({"id": "x"}), _agent_key({"id": "x", "engine": None}), _agent_key({"harness_id": "no-such-harness"})]
    items += [_agent_key({"id": n, "harness_id": n, "runtime": n, "engine": {"command": n, "model_id": n, "submodel": n, "model": n}}) for n in HOSTILE]
    items += [("resolver", name, [n]) for name in ("harnessKey", "providerKey", "serviceKey") for n in HOSTILE_REF]
    items += [("resolver", "modelKey", [n, n]) for n in HOSTILE] + [("resolver", "modelKey", [None, None]), ("resolver", "modelKey", [])]
    out = _js(tmp_path, items)
    assert set(map(_known, out)) == {FALLBACK}


def test_a_neutral_row_does_not_swallow_the_provider_fallback(tmp_path):
    """`aider` 는 중립 로고로 가는 하네스 행이다 — 그 id 가 왔다고 엔진 모델의 제공자 마크까지 가려선 안 된다(D198: 모르는 하네스는 제공자 마크 → 중립)."""
    docs = [{"id": "aider-gpt", "harness_id": "aider", "runtime": "cli", "engine": {"command": "aider", "model_id": "codex"}},
            {"id": "aider-api", "harness_id": "aider", "runtime": "openai_compat", "engine": {"model_id": "custom", "model": "gpt-5"}}]
    assert _js(tmp_path, [_agent_key(d) for d in docs]) == ["openai", "openai"]


# ── Hermes · dsh · API 런타임 ──────────────────────────────────────────
HERMES_DOCS = [
    {"id": "hermes", "runtime": "cli", "engine": {"command": "hermes"}},
    {"id": "hermes-nabla-worker", "runtime": "cli", "engine": {"command": "/home/someone/.local/bin/hermes", "wsl_distro": "Ubuntu"}},
    {"id": "nabla-worker", "runtime": "cli", "engine": {"command": "wsl.exe", "args": ["-d", "Ubuntu", "--", "env", "HERMES_HOME=/home/someone/.hermes/profiles/nabla-worker", "hermes", "chat"]}},
    {"id": "w", "runtime": "cli", "engine": {"command": "C:\\Users\\someone\\bin\\Hermes.EXE"}},
    {"id": "p", "runtime": "cli", "engine": {"command": "x"}, "provenance": {"origin": "/usr/bin/hermes"}},
    {"id": "s", "runtime": "cli", "engine": {"command": "x", "stream": {"format": "hermes-text"}}},
    {"id": "m", "runtime": "cli", "engine": {"command": "x", "model_id": "hermes-acp"}},
    {"id": "h", "runtime": "cli", "engine": {"command": "x", "headless": {"args": ["HERMES_HOME=/x"]}}},
]


def test_hermes_agents_are_recognised_without_the_server_join(tmp_path):
    out = _js(tmp_path, [_agent_key(d) for d in HERMES_DOCS] + [("map", "isHermesAgent", [d]) for d in HERMES_DOCS])
    assert out[:len(HERMES_DOCS)] == ["hermes"] * len(HERMES_DOCS)
    assert all(out[len(HERMES_DOCS):])
    not_hermes = [{"id": "kimi", "runtime": "cli", "engine": {"command": "kimi"}}, {"id": "x", "engine": {"command": "hermesque"}}, {"id": "y", "engine": {"args": ["hermesx"]}}]
    assert _js(tmp_path, [("map", "isHermesAgent", [d]) for d in not_hermes]) == [False] * len(not_hermes)


def test_dsh_runtime_and_npm_shims_resolve_to_deepseek(tmp_path):
    docs = [
        {"id": "dsh", "runtime": "cli", "engine": {"command": "dsh"}},
        {"id": "dsh-cmd", "runtime": "cli", "engine": {"command": "C:\\Users\\someone\\AppData\\Roaming\\npm\\dsh.cmd"}},
        {"id": "my-dsh-agent", "runtime": "dsh", "engine": {"model_id": "my-dsh-agent"}},
    ]
    assert _js(tmp_path, [_agent_key(d) for d in docs]) == ["deepseek"] * 3


API_CASES = [
    ({"id": "a", "runtime": "openai_compat", "engine": {"model_id": "deepseek-api", "model": "deepseek-flash"}}, "deepseek"),
    ({"id": "b", "runtime": "openai_compat", "engine": {"model_id": "custom-endpoint", "model": "gpt-5.6"}}, "openai"),
    ({"id": "c", "runtime": "anthropic", "engine": {"model_id": "custom", "model": "claude-opus-4"}}, "claude"),
    ({"id": "d", "runtime": "gemini_interactions", "engine": {"model_id": "gemini-api"}}, "gemini"),
    ({"id": "e", "runtime": "openai_compat", "engine": {"model_id": "custom-endpoint", "model": "mystery-1"}}, FALLBACK),
    # 이 PC 의 모델로 도는 편은 그 모델의 로고이고(D810), 이름에서 갈래를 읽지 못하면 엔진 모델의 이름을 짐작하지 않고 이 PC 의 모델 그림이다(D768)
    ({"id": "k", "runtime": "openai_compat", "on_local_model": True, "local_model": "deepseek-r1:8b", "engine": {"model_id": "k", "model": "labs:ep_0123456789abcdef@r1"}}, "deepseek"),
    ({"id": "l", "runtime": "openai_compat", "on_local_model": True, "local_model": "my-own-model", "engine": {"model_id": "l", "model": "gpt-5.6"}}, "local-models"),
    ({"id": "m", "runtime": "openai_compat", "on_local_model": True, "local_model": None, "engine": {"model_id": "m", "model": "deepseek-r1:8b"}}, "local-models"),
    ({"id": "n", "runtime": "openai_compat", "on_local_model": False, "local_model": "qwen3:8b", "engine": {"model_id": "custom-endpoint", "model": "gpt-5.6"}}, "openai"),
    # 명령 런타임은 모델 이름을 짐작하지 않는다 — `local-…` 가 Ollama 마크를 얻지 않는다. 등록 모델 id 표와 서브모델만 본다.
    ({"id": "f", "runtime": "cli", "engine": {"command": "some-unknown-cli", "model_id": "local-reviewer"}}, FALLBACK),
    ({"id": "g", "runtime": "cli", "engine": {"command": "some-unknown-cli", "model_id": "kimi"}}, "kimi"),
    ({"id": "h", "runtime": "cli", "engine": {"command": "some-unknown-cli", "submodel": "claude-opus-4"}}, "claude"),
    # `external` 제공자(ACP 로 붙는 바깥 에이전트의 모델 행)는 브랜드가 아니다 — 마크 없이 중립. 모델 id 가 Hermes 표지(`hermes-…`)면 Hermes 다.
    ({"id": "i", "runtime": "cli", "engine": {"command": "some-unknown-cli", "model_id": "opencode-acp"}}, FALLBACK),
    ({"id": "j", "runtime": "cli", "engine": {"command": "some-unknown-cli", "model_id": "hermes-acp"}}, "hermes"),
]


def test_provider_fallback_follows_the_engine_model(tmp_path):
    out = _js(tmp_path, [_agent_key(doc) for doc, _ in API_CASES])
    for (doc, expected), key in zip(API_CASES, out):
        assert key == expected, f"{doc['id']}: {doc}"


# ── 모델 → 제공자 → 로고 ───────────────────────────────────────────────
PROVIDER_CASES = [
    ("claude-code", None, "anthropic"), ("claude-api", None, "anthropic"), ("codex", None, "openai"), ("kimi", None, "moonshot"), ("grok-cli", None, "xai"),
    ("antigravity", None, "google"), ("gemini-api", None, "google"), ("deepseek-api", None, "deepseek"), ("qwen-local", None, "ollama"), ("sakana-api", None, "sakana"),
    ("kimi-acp", None, "moonshot"), ("grok-acp", None, "xai"), ("openai-deep-research", None, "openai"),
    ("gpt-5.6", None, "openai"), ("o3-mini", None, "openai"), ("claude-opus-4", None, "anthropic"), ("mistral-large", None, "mistral"),
    ("llama3.2", None, "ollama"), ("sakana-fugu", None, "sakana"), ("openrouter/auto", None, "openrouter"),
    # 게이트웨이(antigravity)는 서브모델이 먼저다 — Claude 를 고른 블록에 Gemini 로고가 붙지 않게
    ("antigravity", "claude-opus-4", "anthropic"), ("antigravity", "gpt-oss-120b", "openai"), ("antigravity", "gemini-3.6", "google"),
    ("mystery-model", None, None), (None, None, None), ("", None, None), ("constructor", None, None), ("__proto__", None, None),
    ("hermes", None, None), ("opencode", None, None),
]


def test_models_resolve_to_a_provider_and_that_provider_to_the_logo_the_table_names(tmp_path):
    table = MANIFEST["ids"]["provider"]
    items = [("map", "providerOf", [m, s]) for m, s, _ in PROVIDER_CASES]
    items += [("resolver", "providerKey", [p]) for p in table] + [("resolver", "modelKey", [m, s]) for m, s, _ in PROVIDER_CASES]
    items += [("resolver", "providerKey", ["external"])]
    out = _js(tmp_path, items)
    n = len(PROVIDER_CASES)
    providers, by_provider, by_model, external = out[:n], out[n:n + len(table)], out[n + len(table):-1], out[-1]
    for (model, sub, expected), got in zip(PROVIDER_CASES, providers):
        assert got == expected, f"providerOf({model!r}, {sub!r})"
    assert by_provider == [table[p] for p in table]
    for (model, sub, provider), key in zip(PROVIDER_CASES, by_model):
        assert _known(key) == (table[provider] if provider in table else FALLBACK), (model, sub)
    assert external == FALLBACK


# ── 이 PC 에서 도는 모델의 이름 → 갈래 → 로고(D810) ─────────────────────
# 이름은 Hugging Face 의 저장소, 파일, Ollama · LM Studio · llama.cpp · vLLM 의 모델 id 다. 갈래마다 하나 이상 있다
FAMILY_CASES = [
    ("Qwen/Qwen3-8B-GGUF", "qwen"), ("qwen3:8b", "qwen"), ("bartowski/QwQ-32B-GGUF", "qwen"),
    ("unsloth/Llama-3.2-3B-Instruct-GGUF", "llama"), ("llama3.2:3b", "llama"), ("meta-llama/Meta-Llama-3.1-8B", "llama"),
    ("google/gemma-3-4b-it-qat-q4_0-gguf", "gemma"), ("gemma3:4b", "gemma"),
    ("bartowski/mistralai_Devstral-Small-2-24B-Instruct-2512-GGUF", "mistral"), ("unsloth/Ministral-3-8B-Instruct-2512-GGUF", "mistral"), ("mixtral:8x7b", "mistral"),
    ("deepseek-r1:8b", "deepseek"), ("ggml-org/gpt-oss-20b-GGUF", "gpt-oss"), ("gpt-oss:20b", "gpt-oss"), ("microsoft_Phi-4-mini-instruct", None),
    ("nvidia/NVIDIA-Nemotron-3-Nano-30B-A3B-GGUF", "nemotron"), ("moonshotai/Kimi-K2-Instruct", "kimi"), ("moonshotai/Moonlight-16B-A3B", "kimi"),
    ("unsloth/GLM-4.7-Flash-GGUF", "glm"), ("THUDM/chatglm3-6b", "glm"), ("MiniMaxAI/MiniMax-M2", "minimax"),
    ("tencent/Hunyuan-7B-Instruct-GGUF", "hunyuan"), ("tencent/HY-MT1.5-1.8B-GGUF", "hunyuan"), ("baidu/ERNIE-4.5-21B-A3B-PT", "ernie"),
    ("ByteDance-Seed/Seed-OSS-36B-Instruct", "seed"), ("XiaomiMiMo/MiMo-7B-RL", "mimo"), ("naver-hyperclovax/HyperCLOVAX-SEED-Text-Instruct-1.5B", "hyperclova"),
    ("kakaocorp/kanana-1.5-8b-instruct", "kanana"), ("upstage/SOLAR-10.7B-Instruct-v1.0", "solar"), ("LiquidAI/LFM2-1.2B-GGUF", "lfm"),
    ("CohereLabs/c4ai-command-r-08-2024", "command"), ("command-r:35b", "command"), ("aya-expanse:8b", "command"), ("openbmb/MiniCPM4-8B", "minicpm"),
    ("xai-org/grok-2", "grok"), ("ggml-org/SmolLM3-3B-GGUF", "smollm"),
    # 이름에 갈래가 둘이면 먼저 나온 쪽이고, 한 이름의 두 토막이면 만든 곳의 것이다
    ("unsloth/DeepSeek-R1-0528-Qwen3-8B-GGUF", "deepseek"), ("deepseek-ai/DeepSeek-R1-Distill-Llama-8B", "deepseek"),
    ("nvidia/Llama-3.1-Nemotron-Nano-8B-v1", "nemotron"), ("nvidia/Mistral-NeMo-Minitron-8B-Base", "nemotron"),
    ("nvidia/OpenReasoning-Nemotron-7B-GGUF, Qwen/Qwen2.5-7B", "nemotron"),
    # Labs 는 온 곳을 가까운 것부터 적는다 - 저장소의 이름이 말하지 않으면 그 바탕이다
    ("Menlo/Jan-nano-gguf, Qwen/Qwen3-4B", "qwen"),
    # 파일의 경로는 폴더의 이름을 보지 않는다
    ("C:\\Users\\me\\llama-models\\Qwen3-8B-Q4_K_M.gguf", "qwen"), ("/home/me/llama.cpp/models/stories260K.gguf", None), ("/models/gemma-3-4b-it.gguf", "gemma"),
    # 이름이 비슷할 뿐인 것
    ("ggml-org/llama.cpp", None), ("ollama", None), ("TinyLlama/TinyLlama-1.1B-Chat-v1.0", None), ("stories260K", None), ("ibm-granite/granite-4.0-h-small-GGUF", None),
    ("LGAI-EXAONE/EXAONE-4.0-32B-GGUF", None), ("allenai/Olmo-3-7B-Instruct", None), ("my-recommend-assistant", None), ("labs:ep_0123456789abcdef@r2", None),
]


def test_a_model_on_this_computer_wears_the_logo_of_its_family(tmp_path):
    table = MANIFEST["ids"]["model"]
    out = _js(tmp_path, [("map", "modelFamily", [name]) for name, _ in FAMILY_CASES] + [("resolver", "familyKey", [name]) for name, _ in FAMILY_CASES])
    families, keys = out[:len(FAMILY_CASES)], out[len(FAMILY_CASES):]
    for (name, expected), family, key in zip(FAMILY_CASES, families, keys):
        assert family == expected, name
        assert key == (_known(table[expected]) if expected else None), name
    assert {family for _, family in FAMILY_CASES if family} == set(table), "갈래마다 위의 표에 이름이 하나 있다"


def test_the_family_table_and_the_logo_table_name_the_same_families():
    source = MAP.read_text(encoding="utf-8")
    rules = source[source.index("const MODEL_FAMILIES = {"):source.index("export function modelFamily")]
    assert set(re.findall(r"^  '?([\w-]+)'?: /", rules, re.M)) == set(MANIFEST["ids"]["model"])


@needs("backend.labs")
def test_every_model_labs_offers_has_a_logo(tmp_path):
    """Labs 가 권하는 모델과 가르칠 바탕 모델은 처음 보는 화면에 선다 - 하나만 로고가 없으면 빠진 것으로 읽힌다."""
    labs = REPO_ROOT / "backend" / "labs"
    offered = [repo for path in (labs / "library" / "suggestions.json", labs / "training" / "bases.json")
               for repo in re.findall(r'"repo_id":\s*"([^"]+)"', path.read_text(encoding="utf-8"))]
    assert len(offered) >= 5
    keys = _js(tmp_path, [("resolver", "familyKey", [repo]) for repo in offered])
    assert [repo for repo, key in zip(offered, keys) if key is None] == []


def test_a_strange_model_name_has_no_logo(tmp_path):
    names = [*HOSTILE, None, 7, "/", "C:\\", "\\\\server\\share\\model.gguf", "l" * 5000]
    assert _js(tmp_path, [("resolver", "familyKey", [name]) for name in names]) == [None] * len(names)


# ── 채팅 엔진의 드라이버(D710) ──────────────────────────────────────────
# 엔진 전용 에이전트의 얼굴은 드라이버 id 로 찾는다. 카탈로그 id 인 드라이버는 하네스 표가, 아닌 둘은 해소기의 드라이버 표가 푼다 - 채팅 엔진이 그 인스턴스에 그리는
# 마크와 같다(localModel 은 Ollama · LM Studio · Nabla Labs 가 함께 쓰는 드라이버라 서버 그림이다, D768). 매니페스트에 제 마크가 없는 드라이버는 중립이다
DRIVER_FACES = {
    "localModel": "local-models", "claudeAgent": "claude",
    "codex": "openai", "cursor": "cursor", "grok": "grok", "opencode": "opencode", "pi": "pi", "antigravity": "antigravity", "kiro": "kiro",
    "muse": FALLBACK, "fx": FALLBACK, "acpRegistry": FALLBACK, "openaiCompatible": FALLBACK,
}


def test_engine_drivers_resolve_to_the_mark_the_chat_engine_draws(tmp_path):
    out = _js(tmp_path, [_agent_key(None, d) for d in DRIVER_FACES])
    assert dict(zip(DRIVER_FACES, out)) == DRIVER_FACES
    # 드라이버 이름은 하네스 표에 오르지 않는다(하네스 표는 카탈로그 이름만 - test_agent_logos.py 가 잠근다)
    assert not {"localModel", "claudeAgent"} & set(MANIFEST["ids"]["harness"])
    # 문서가 있는 편(로스터)은 드라이버 표를 보지 않는다 - id 가 드라이버 이름과 같아도 그 문서의 규칙(하네스 → 제공자 → 중립)이 이긴다
    docs = [{"id": "localModel", "runtime": "cli", "engine": {"command": "some-unknown-cli"}},
            {"id": "claudeAgent", "runtime": "openai_compat", "engine": {"model_id": "custom-endpoint", "model": "mystery-1"}}]
    assert _js(tmp_path, [_agent_key(d) for d in docs]) == [FALLBACK, FALLBACK]


def test_the_two_claude_agents_wear_one_mark(tmp_path):
    """Claude 의 얼굴은 어느 길로 와도 주황 별 하나다(D769 - 예전에는 하네스가 픽셀 캐릭터 `claude-code`, 제공자가 별이었다): 로스터 문서 · 명령 이름 · 엔진 드라이버 ·
    API 런타임의 모델 이름 · 서비스."""
    ways = [_agent_key({"id": "claude", "harness_id": "claude"}), _agent_key({"id": "mine", "runtime": "cli", "engine": {"command": "claude"}}), _agent_key(None, "claude"),
            _agent_key(None, "claudeAgent"), _agent_key({"id": "c", "runtime": "anthropic", "engine": {"model_id": "custom", "model": "claude-opus-4"}}),
            ("resolver", "modelKey", ["claude-code", None]), ("resolver", "providerKey", ["anthropic"]), ("resolver", "serviceKey", ["claude"])]
    assert _js(tmp_path, ways) == ["claude"] * len(ways)


# ── MCP 서버 → 앱(D769) ─────────────────────────────────────────────────
# 장비 목록은 MCP 서버를 앱으로 읽는다: 아는 앱의 서버는 그 앱의 아이콘 · 이름이고, 사람이 직접 더한 서버(Custom MCP)는 `app` 이 null 이라 플러그 그림과 제 이름으로 선다.
# [서버 id, 사람이 준 이름 또는 None, 기대하는 앱, 기대하는 이름]
SERVER_CASES = [
    ("notion", None, "notion", "Notion"),
    ("claude.ai Notion", None, "notion", "Notion"),                          # Claude 커넥터의 이름 꼴
    ("claude.ai Google Drive", None, "google-drive", "Google Drive"),
    ("plugin:productivity:linear", None, "linear", "Linear"),                # Claude 플러그인이 들고 온 서버 - 플러그인 이름은 앱이 아니다
    ("plugin:github:notes", None, None, "plugin:github:notes"),
    ("mcp-server-github", None, "github", "GitHub"),
    ("GitHub MCP Server", None, "github", "GitHub"),
    ("notion-mcp", None, "notion", "Notion"),
    ("official_sentry_remote_api", None, "sentry", "Sentry"),
    ("huggingface", None, "hugging-face", "Hugging Face"),                   # 띄어쓰기는 가리지 않는다
    ("hugging_face", None, "hugging-face", "Hugging Face"),
    ("jira", None, "atlassian", "Atlassian"),
    ("confluence-mcp", None, "atlassian", "Atlassian"),
    ("gdrive", None, "google-drive", "Google Drive"),
    ("claude.ai Read AI", None, "read-ai", "Read AI"),                       # 붙이는 말(`ai`)이 제 이름에 든 앱
    ("read", None, None, "read"),
    ("filesystem", None, "filesystem", "Filesystem"),                        # 마크를 MCP 에서 빌린 앱은 제 id 가 이름이다("Model Context Protocol" 이 아니다)
    ("srv-1", "Notion", "notion", "Notion"),                                 # 이름이 앱을 말한다
    ("notion-mcp", "Team wiki", "notion", "Team wiki"),                      # 사람이 따로 지은 이름은 그대로 - 앱(그림)은 id 가 안다
    ("github", "Linear", "linear", "Linear"),                                # 둘이 다르면 사람이 준 이름이 이긴다
    ("docs", "Docs server", None, "Docs server"),
    ("weather", None, None, "weather"),
    ("weather", "", None, "weather"),
    ("mcp-server", None, None, "mcp-server"),                                # 붙이는 말뿐인 이름은 아무 앱도 아니다
    ("github-notes", None, None, "github-notes"),                            # 앱 이름이 들어 있기만 한 서버를 그 앱이라 하지 않는다
    ("notional", None, None, "notional"),
    ("makefile", None, None, "makefile"),
]


def test_a_server_reads_as_the_app_it_belongs_to(tmp_path):
    out = _js(tmp_path, [("resolver", "serverApp", [i] if name is None else [i, name]) for i, name, _app, _shown in SERVER_CASES])
    for (server, name, app, shown), got in zip(SERVER_CASES, out):
        assert got == {"app": app, "name": shown}, (server, name)


def test_every_catalog_app_is_found_under_the_names_its_servers_carry(tmp_path):
    """새 앱이 표에 오르면 그 앱의 서버도 저절로 그 앱으로 선다 - 붙이는 말(`SERVER_NOISE`)과 겹치는 id 의 앱이 생기면 여기서 드러난다."""
    apps = MANIFEST["ids"]["app"]
    assert len(apps) >= 30, "앱 표를 못 읽었다"
    shapes = ["{}", "claude.ai {}", "plugin:kit:{}", "mcp-server-{}", "{}-mcp", "{} MCP Server"]
    asked = [(app, shape) for app in sorted(apps) for shape in shapes]
    out = _js(tmp_path, [("resolver", "serverApp", [shape.format(app)]) for app, shape in asked])
    for (app, shape), got in zip(asked, out):
        assert got["app"] == app, shape.format(app)
        assert got["name"] == (MANIFEST["logos"][app]["name"] if apps[app] == app else "Filesystem"), shape.format(app)
    assert [a for a in apps if apps[a] != a] == ["filesystem"], "마크를 빌린 앱이 늘었다 - 그 앱의 이름도 위에서 재야 한다"


def test_a_server_with_a_hostile_name_is_a_custom_one(tmp_path):
    names = ["", "constructor", "__proto__", "toString", ":", "::", "plugin:x:", "한글 서버", "a" * 500, "claude"]
    out = _js(tmp_path, [("resolver", "serverApp", [n]) for n in names] + [("resolver", "serverApp", [n, n]) for n in names])
    assert out == [{"app": None, "name": n} for n in names] * 2


# ── 클라우드 개인 에이전트 · 설정의 봇 줄 ──────────────────────────────
# Grok Bot · dot · Muse 는 소유자가 고른 아바타 그림이다(D514 - 예전에는 xAI · OpenAI 의 마크와 글자 획을 빌렸다). Duet 은 제 캐릭터(`claude-duet`)를 쓴다
# (D769 - 앞서는 흰 판에 앉은 앱 아이콘, 그 앞에는 Claude 마크였다)
SERVICE_FACES = {"claude-duet": "claude-duet", "dot": "dot-avatar", "gemini": "gemini", "grok-bot": "grok-bot-avatar", "muse": "muse-avatar", "other": FALLBACK}


def test_cloud_personal_agents_and_bots_have_their_own_faces(tmp_path):
    """Agent Hub 의 클라우드 비서(`CLOUD_SERVICES`)와 Settings › Connections 의 봇 줄(`BOTS` · `OTHER_BOT`)이 같은 얼굴 표(`ids.service`)를 쓴다."""
    items = [(str(CLOUD), "CLOUD_SERVICES", []), (str(CONNECT), "BOTS", []), (str(CONNECT), "OTHER_BOT", []), (str(PERSONAL), "SERVICE_FACE", [])]
    cloud, bots, other, faces = _js(tmp_path, items)
    ids = [s["id"] for s in cloud] + [b["id"] for b in bots] + [other["id"]]
    assert set(ids) == set(SERVICE_FACES)
    out = _js(tmp_path, [("resolver", "serviceKey", [i]) for i in ids])
    for service_id, key in zip(ids, out):
        assert key == SERVICE_FACES[service_id], service_id
    # 개요가 서비스 이름으로 주는 얼굴(`SERVICE_FACE` 의 값은 하네스 id)도 중립이 아니다
    faces_out = _js(tmp_path, [_agent_key(None, face) for face in faces.values()])
    assert all(_known(k) != FALLBACK for k in faces_out), dict(zip(faces.values(), faces_out))
    assert _js(tmp_path, [("resolver", "serviceKey", ["cue"]), ("resolver", "serviceKey", [None]), ("resolver", "serviceKey", ["constructor"])]) == [FALLBACK, FALLBACK, FALLBACK]


def test_catalog_apps_resolve_to_their_mark_or_to_nothing(tmp_path):
    """Apps 카탈로그의 앱 id 는 `ids.app` 의 마크로 풀리고, 표에 없는 앱 · 이상한 입력은 null 이다(부르는 쪽이 글자 표지를 그린다 - 중립 로고가 아니다).
    2026-11-05 결정(D583 의 9) 뒤로 처음의 아홉 앱은 모두 마크가 있다 — Filesystem 은 MCP 프로젝트의 마크(`mcp`)로 풀린다. 마크를 구할 수 없는 앱은
    `test_agent_logos.MONOGRAM_APPS` 에 있다."""
    apps = ["github", "notion", "linear", "google-drive", "supabase", "slack", "playwright", "filesystem", "vercel", "custom-wiki"]
    out = _js(tmp_path, [("resolver", "appKey", [a]) for a in apps] + [("resolver", "appKey", [n]) for n in (None, "constructor", "__proto__")])
    assert out == ["github", "notion", "linear", "google-drive", "supabase", "slack", "playwright", "mcp", "vercel", None, None, None, None]


def test_expert_tools_resolve_to_their_mark_or_to_nothing(tmp_path):
    """전문 도구의 id 는 `ids.tool` 의 마크로 풀리고(D843), 마크가 없는 도구 · 이상한 입력은 null 이다(부르는 쪽이 도구의 선 그림을 그린다 - 중립 로고가 아니다)."""
    tools = ["blender", "davinci-resolve", "wolfram-cloud", "openai-images", "higgsfield", None, "constructor", "__proto__"]
    out = _js(tmp_path, [("resolver", "toolKey", [t]) for t in tools])
    assert out == ["blender", "davinci-resolve", "wolfram", "openai", None, None, None, None]


def test_no_input_ever_produces_a_key_outside_the_manifest(tmp_path):
    items = [_agent_key(None, n) for n in HOSTILE_REF] + [("resolver", "serviceKey", [n]) for n in HOSTILE_REF] + [("resolver", "providerKey", [n]) for n in HOSTILE_REF]
    items += [("resolver", "nameOf", [k]) for k in ("claude", "constructor", None, "no-such-logo", FALLBACK)]
    out = _js(tmp_path, items)
    assert all(k in MANIFEST["logos"] for k in out[:-5])
    assert out[-5:] == ["Claude", "Agent", "Agent", "Agent", "Agent"]       # 접근 이름은 브랜드 이름 — 모르면 중립 로고의 이름


# ── SVG 글 → 안쪽 그림 ─────────────────────────────────────────────────
MARKS = [(key, e) for key, e in sorted(MANIFEST["logos"].items()) if e["tone"] in ("mono", "tint")]


def test_every_filled_mark_parses_into_its_paths(tmp_path):
    texts = {key: (LOGOS / entry["files"]["mark"]).read_text(encoding="utf-8") for key, entry in MARKS}
    assert len(texts) >= 10, "mono · tint 마크가 이렇게 적을 리 없다 — 표를 못 읽었다"
    out = _js(tmp_path, [("map", "parseMarkup", [t]) for t in texts.values()])
    for (key, text), parsed in zip(texts.items(), out):
        assert parsed, f"{key}: 인라인으로 못 읽는다"
        root = ET.fromstring(text.encode("utf-8"))
        paths = [el.attrib["d"] for el in root.iter() if el.tag.endswith("path")]
        assert [p["d"] for p in parsed["paths"]] == paths, key
        assert parsed["viewBox"] == " ".join(str(float(n)).rstrip("0").rstrip(".") for n in root.attrib["viewBox"].replace(",", " ").split()), key


def test_markup_that_cannot_be_drawn_inline_is_refused_not_guessed(tmp_path):
    bad = [None, "", "not svg", "<svg><path d='M0 0'/></svg>", "<svg viewBox='0 0 0 0'><path d='M0 0'/></svg>", "<svg viewBox='0 0 24'><path d='M0 0'/></svg>",
           "<svg viewBox='a b c d'><path d='M0 0'/></svg>", "<svg viewBox='0 0 24 24'></svg>", "<svg viewBox='0 0 24 24'><path/></svg>"]
    assert _js(tmp_path, [("map", "parseMarkup", [t]) for t in bad]) == [None] * len(bad)
    (ok,) = _js(tmp_path, [("map", "parseMarkup", ["<svg viewBox='0 0 24 24'><path fill-rule='evenodd' d=\"M0 0h24v24z\"/></svg>"])])
    assert ok == {"viewBox": "0 0 24 24", "paths": [{"d": "M0 0h24v24z", "fillRule": "evenodd"}]}


def test_only_the_dispatch_table_names_what_it_must_never_touch(tmp_path):
    """해소기는 표 밖(상속 속성)을 읽지 않는다 — 서버가 정한 서비스 이름이 `constructor` 여도 함수가 아니라 중립 로고다."""
    out = _js(tmp_path, [("resolver", "serviceKey", ["constructor"]), ("resolver", "harnessKey", ["toString"]), ("resolver", "entry", ["constructor"]), ("resolver", "entry", ["__proto__"])])
    assert out == [FALLBACK, FALLBACK, None, None]
    assert re.fullmatch(r"[a-z-]+", FALLBACK)
