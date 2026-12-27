"""설치본 씨앗 빌더(D147) — 공개 설치 파일에 싣는 `registry/` 를 허용 목록으로 굽는다. 출하 팀이 없어 `structures/` 는 싣지 않는다.

    python scripts/build_seed.py --out <폴더> [--ref <커밋> | --src <폴더>] [--version <판>] [--overlay <폴더>]

이 레포의 작업 트리는 이 기계의 라이브 데이터 뿌리이기도 하다(로스터 · 설정 · 사용자 모델 행 · 개인 경로가 든 스킬 · 하네스 실측 칸).
그대로 실으면 공개물에 이 기계의 상태가 실린다 — 그래서 허용 목록으로 걸러 굽고, 검사를 지나야 끝난다. 까닭은 D147 이다.

- 노드 스킬 · 루브릭 · 영혼 · 역할 파일은 **참조되는 것만** 싣는다. 이름을 드는 출하물은 Del 의 안내 스킬(`agents/*/skills/*.md`,
  색인 `node-skills-catalog.md` 은 빼고 — 거버넌스가 그것에 모든 스킬을 나열하게 한다)뿐이다. 백틱으로 드는 이름은 느슨하다 — 위생에
  걸리면 빼고 적는다(Del 의 스킬 글은 뿌리에 없는 이름을 지운다). 예시 JSON 에 큰따옴표로 드는 이름은 Del 이 그대로 베끼므로 엄격하다 —
  없거나 위생에 걸리면 빌드가 실패한다. 그런 이름이 없으면 문서는 하나도 실리지 않는다.
- 모델 카탈로그는 사용자 행을 빼고, 내장 행에 절대 경로가 있으면 빌드가 실패한다. notes 에서 Artificial Analysis 의 수치와 이 기계 ·
  계정의 상태를 말하는 문장을 뺀다. 하네스 카탈로그는 큐레이션 칸만(허용 목록) 싣고 `yolo` · `env` 는 플래그 · 단순 값만 받는다.
- 씨앗 전체가 위생 문자열(JSON 은 문자열 값을 풀어서) · 절대 경로 · 비밀 · 메일 주소 검사를 지나야 끝나고, `structures/` 아래 파일이
  하나라도 있으면 실패한다(팀을 싣지 않는다). 임시 폴더에 굽고 검사를 지난 뒤에 옮긴다 — 실패한 씨앗은 남지 않는다. 옛 판이 깐
  프리셋은 설치본의 판 병합이 걷는다(`backend/bootstrap.py` 의 `_merge_presets`).
- `--overlay` 는 시험 손잡이다 — 그 폴더의 문서(`registry/<kind>/*.md`)를 얹고(허용 목록은 거치지 않는다, 검사는 거친다) `.remove`
  (한 줄에 씨앗 상대 경로 하나, 씨앗에 있는 것만)로 뺀다. 아무것도 커밋하지 않고 한 HEAD 에서 N 과 N+1 씨앗을 굽는다. overlay 에
  `structures/` 가 있으면 빌드가 실패한다 — 씨앗은 팀을 싣지 않는다.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from pathlib import Path
from typing import Any, Iterator, Optional

REPO = Path(__file__).resolve().parents[1]
if sys.path[:1] != [str(REPO)]:
    sys.path.insert(0, str(REPO))

from backend import skill_store  # noqa: E402
from scripts.internal_skills import (  # noqa: E402
    ascii_lower,
    hygiene_hits,
    hygiene_rules,
    name_mentions,
    private_skill_names,
)

MANIFEST = "seed-manifest.json"
DOC_KINDS = ("skills", "rubrics", "souls", "prompts")
INDEX_SKILL = "node-skills-catalog.md"
#: 씨앗 하네스 행에 남기는 칸 — 이 레포가 고른 큐레이션 칸만. 이 기계의 프로브 칸(`headless` · `measured` · `measured_on`)과 사람이
#: 쓴 덮어쓰기(`command_override`)는 빠지고, 새로 생기는 칸도 여기 더하기 전에는 빠진다
HARNESS_FIELDS = ("id", "name", "detect", "detect_aliases", "launch", "inject",
                  "inject_separator", "resume", "yolo", "env",
                  "docs_url", "source", "login", "install", "notes", "auth_file",
                  # 로그인 확인(D696) - 빠지면 설치본은 Cursor · Devin · OpenCode 의 로그인을 끝내 모른다
                  "auth",
                  # Chat 의 모델 · 강도 · `/` 명령 선언(D523) — 설치본의 Chat 도 같은 목록을 보인다
                  "chat",
                  # 다른 CLI 로 이어진 하네스가 어디로 갔는가(D862) - 빠지면 설치본에서 옛 Cursor 의 사람이 갈아타는 길을 잃는다
                  "successor")
HARNESS_TOP = ("note", "harnesses")
#: 마스터 플랜 4-22 — 씨앗에서만 과금 경고 없는 모델로(추적본과 개발 기계의 기본은 그대로)
SEED_CLAUDE_DEFAULT = "claude-opus-5-6"
_MD_REF = re.compile(r"`([a-z0-9_]+\.md)`")
_QUOTED_MD = re.compile(r"\"([a-z0-9_]+\.md)\"")
#: notes 에서 문장째 빼는 것 — Artificial Analysis 의 수치(공개물에 싣지 않는다)와 이 기계 · 계정의 상태
_AA = re.compile(r"artificial\s*analysis|artificialanalysis|intelligence\s+index|지능\s*지수|\bAA\b", re.I)
_MACHINE = re.compile(r"이 기계|this machine|Max\s*구독|Max\s+subscription", re.I)
_SENTENCE = re.compile(r"(?<=[.!?。])\s+")
#: 씨앗 문자열에 있으면 안 되는 모양 — 절대 경로(Windows 드라이브 · UNC · 사용자 홈 · WSL 마운트)
_ABS_PATH = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]|\\\\[\w.$-]+\\|/(?:home|Users)/[^/\s\"']+|/mnt/[a-z]/")
#: 비밀처럼 생긴 것 — 벤더 키 접두 · 토큰 · 사설 키 머리
_SECRET = re.compile(r"\b(?:sk-(?:ant-|proj-)?[A-Za-z0-9_-]{16,}|xai-[A-Za-z0-9]{16,}|gh[pousr]_[A-Za-z0-9]{20,}"
                     r"|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{20,}|xox[abprs]-[A-Za-z0-9-]{10,})"
                     r"|-----BEGIN [A-Z ]*PRIVATE KEY-----|\bBearer\s+[A-Za-z0-9._~+/-]{16,}")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_EXAMPLE_EMAIL = re.compile(r"@example\.(?:com|org|net)$", re.I)
_YOLO_TOKEN = re.compile(r'[-\w.:=*"]{1,64}')
_ENV_KEY = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
_ENV_VALUE = re.compile(r"[\w.:-]{1,64}")


class SeedBuildError(RuntimeError):
    pass


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_json(p: Path) -> Any:
    return json.loads(p.read_text(encoding="utf-8"))


def _write_bytes(p: Path, data: bytes) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)


def _write_json(p: Path, doc: Any) -> None:
    _write_bytes(p, (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def _lf(data: bytes) -> bytes:
    """줄 끝을 LF 로 — 매니페스트 해시는 바이트 그대로라, 같은 글이 CRLF 로 들어오면 업데이트가 손댄 문서로 본다."""
    return data.replace(b"\r\n", b"\n")


def _strings(o: Any) -> Iterator[str]:
    """JSON 문서 안의 모든 문자열(키 포함) — 파일 바이트로는 `C:\\\\Users` 처럼 이스케이프돼 위생 문자열이 안 걸린다."""
    if isinstance(o, str):
        yield o
    elif isinstance(o, dict):
        for k, v in o.items():
            yield str(k)
            yield from _strings(v)
    elif isinstance(o, list):
        for x in o:
            yield from _strings(x)


def named_refs(src: Path) -> tuple[set[str], set[str]]:
    """(Del 이 예시 JSON 에 큰따옴표로 드는 이름, Del 이 백틱으로 드는 이름)."""
    quoted: set[str] = set()
    ticked: set[str] = set()
    for skill in sorted(src.glob("agents/*/skills/*.md")):
        if skill.name == INDEX_SKILL:
            continue
        text = skill.read_text(encoding="utf-8")
        quoted.update(_QUOTED_MD.findall(text))
        ticked.update(_MD_REF.findall(text))
    return quoted, ticked


def strip_sentences(notes: Any) -> Any:
    """notes 에서 Artificial Analysis 의 수치나 이 기계 · 계정의 상태를 말하는 문장을 뺀다."""
    if not isinstance(notes, str) or not (_AA.search(notes) or _MACHINE.search(notes)):
        return notes
    return " ".join(s for s in _SENTENCE.split(notes) if not (_AA.search(s) or _MACHINE.search(s))).strip()


def seed_models(rows: list[dict], notes: list[str], catalog: Optional[Any] = None) -> list[dict]:
    """씨앗의 `models.json` 행 — 모델 목록 · 강도 · 단가는 카탈로그(`registry/model-catalog.json`, 코드와 함께 출하)가 채우므로 행에는
    없다. 검증은 카탈로그를 입힌 행으로 한다(`catalog` 는 굽는 트리의 카탈로그 — 굽는 코드의 것이 아니다)."""
    from backend import model_catalog
    from backend.storage import validate_model_entry

    catalog = catalog if catalog is not None else model_catalog.load(use_user=False)
    out = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("id"):
            continue
        if row.get("source") == "user":
            notes.append(f"models.json: dropped user row {row['id']}")
            continue
        row = dict(row)
        row["notes"] = strip_sentences(row.get("notes"))
        bad = [s for s in _strings(row) if _ABS_PATH.search(s)]
        if bad:
            raise SeedBuildError(f"models.json row {row['id']} carries an absolute path: {bad[0][:80]!r}")
        if row["id"] == "claude-code":
            if SEED_CLAUDE_DEFAULT not in (model_catalog.project_row(row, catalog).get("submodels") or []):
                raise SeedBuildError(f"claude-code has no {SEED_CLAUDE_DEFAULT} in its submodels")
            row["cli_model"] = SEED_CLAUDE_DEFAULT
        errs = validate_model_entry(model_catalog.project_row(row, catalog), projected=True)
        if errs:
            raise SeedBuildError(f"models.json row {row['id']}: {'; '.join(errs)}")
        out.append(row)
    return out


def seed_harnesses(doc: dict) -> dict:
    rows = []
    for row in doc.get("harnesses") or []:
        if not isinstance(row, dict):
            continue
        r = {k: v for k, v in row.items() if k in HARNESS_FIELDS}
        yolo, env = r.get("yolo"), r.get("env")
        if yolo is not None and not (isinstance(yolo, list) and all(isinstance(t, str) and _YOLO_TOKEN.fullmatch(t)
                                                                    for t in yolo)):
            raise SeedBuildError(f"harnesses.json {r.get('id')}: yolo is not a list of plain flags: {yolo!r}")
        if env is not None and not (isinstance(env, dict) and all(
                isinstance(k, str) and _ENV_KEY.fullmatch(k) and isinstance(v, str) and _ENV_VALUE.fullmatch(v)
                for k, v in env.items())):
            raise SeedBuildError(f"harnesses.json {r.get('id')}: env is not a map of plain switches")
        rows.append(r)
    return {k: v for k, v in doc.items() if k in HARNESS_TOP} | {"harnesses": rows}


def _overlay(overlay: Optional[Path]) -> tuple[dict[str, Path], list[str]]:
    """얹을 문서(씨앗 상대 경로 → 원본)와 뺄 경로. 팀(`structures/`)은 받지 않는다 — 조용히 무시하면 시험이 엉뚱한 씨앗을 굽는다."""
    if overlay is None:
        return {}, []
    tdir = overlay / "structures"
    teams = sorted(p.relative_to(overlay).as_posix() for p in tdir.rglob("*") if p.is_file()) if tdir.is_dir() else []
    if teams:
        raise SeedBuildError(f"the overlay holds {teams[0]} — the seed ships no teams, so overlays take documents only")
    adds: dict[str, Path] = {}
    for kind in DOC_KINDS:
        for p in sorted(overlay.glob(f"registry/{kind}/*.md")):
            adds[f"registry/{kind}/{p.name}"] = p
    removes: list[str] = []
    rm = overlay / ".remove"
    if rm.is_file():
        removes = [line.strip().replace("\\", "/") for line in rm.read_text(encoding="utf-8").splitlines()
                   if line.strip() and not line.strip().startswith("#")]
    return adds, removes


def build(src: Path, out: Path, *, version: Optional[str] = None, commit: Optional[str] = None,
          overlay: Optional[Path] = None) -> dict:
    """`src`(레포 모양의 폴더)에서 씨앗을 `out` 에 굽는다. 반환은 매니페스트에 `notes`(뺀 것들의 이유)를 더한 것."""
    src, out = Path(src), Path(out)
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise SeedBuildError(f"output folder is not empty: {out}")
    hygiene = hygiene_rules(src)
    needles = list(hygiene["forbidden_strings"]) + list(hygiene["seed_only_strings"])
    private_names = private_skill_names(src / "registry")
    if overlay is not None:
        private_names += private_skill_names(Path(overlay) / "registry")
    if version is None:
        version = tomllib.loads((src / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    notes: list[str] = []
    overlay_docs, removes = _overlay(overlay)

    # 문서 — 참조되는 것만(출하 팀이 없어 이름을 드는 것은 Del 의 스킬뿐이다)
    def source(kind: str, name: str) -> Optional[bytes]:
        rel = f"registry/{kind}/{name}"
        if rel in overlay_docs:
            return overlay_docs[rel].read_bytes()
        p = src / "registry" / kind / name
        return p.read_bytes() if p.is_file() else None

    docs: dict[str, bytes] = {}

    def take(kind: str, name: str, strict: Optional[str]) -> None:
        rel = f"registry/{kind}/{name}"
        if rel in docs:
            return
        data = source(kind, name)
        if data is None:
            if strict:
                raise SeedBuildError(f"{strict} references {rel}, which does not exist")
            return
        if kind == "skills":
            visibility = skill_store.visibility_bytes(data, name=name)
            if visibility != "public":
                if strict:
                    raise SeedBuildError(f"{strict} references {rel}, which is {visibility}")
                notes.append(f"{rel}: left out ({visibility})")
                return
        hits = hygiene_hits(data, needles)
        if hits:
            if strict:
                raise SeedBuildError(f"{strict} references {rel}, which fails hygiene: {hits}")
            notes.append(f"{rel}: left out (hygiene: {', '.join(hits)})")
            return
        docs[rel] = _lf(data)

    del_quoted, del_ticked = named_refs(src)
    why = "an example in Del's skills"
    for name in sorted(del_quoted):
        kinds = [k for k in DOC_KINDS if source(k, name) is not None]
        if not kinds:
            raise SeedBuildError(f"{why} names {name}, which is in no registry folder")
        for kind in kinds:
            take(kind, name, why)
    for name in sorted(del_ticked):
        for kind in DOC_KINDS:
            if source(kind, name) is not None:
                take(kind, name, None)
    for rel, p in overlay_docs.items():
        docs.setdefault(rel, _lf(p.read_bytes()))
    for rel in removes:
        if rel not in docs:
            raise SeedBuildError(f".remove names {rel}, which is not in the seed")
        del docs[rel]

    # 카탈로그
    from backend import model_catalog

    catalog = model_catalog.load(builtin_path=src / "registry" / model_catalog.FILE_NAME, use_user=False)
    models = seed_models(_read_json(src / "registry" / "models.json"), notes, catalog)
    harnesses = seed_harnesses(_read_json(src / "registry" / "harnesses.json"))
    aliases = _lf((src / "registry" / "benchmark_aliases.json").read_bytes())
    # 종량 비용 문의 출력 상한 증거 표 - 빠지면 설치본의 종량 길이 모두 닫힌다(Nebula N1 design §6.3). 출하본은 비어 있다
    spend_bounds = _lf((src / "registry" / "spend_bounds.json").read_bytes())

    # 임시 폴더에 굽고, 검사를 지나면 옮긴다
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.parent / f".{out.name}.partial-{os.getpid()}"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir()
    try:
        for rel, data in docs.items():
            _write_bytes(tmp / rel, data)
        _write_json(tmp / "registry" / "models.json", models)
        _write_json(tmp / "registry" / "harnesses.json", harnesses)
        _write_bytes(tmp / "registry" / "benchmark_aliases.json", aliases)
        _write_bytes(tmp / "registry" / "spend_bounds.json", spend_bounds)
        _check(tmp, needles, private_names=sorted(set(private_names)))
        files = {p.relative_to(tmp).as_posix(): sha256(p.read_bytes()) for p in sorted(tmp.rglob("*")) if p.is_file()}
        manifest = {"seed_version": version, "commit": commit, "files": files,
                    "models_submodels": {r["id"]: list(model_catalog.project_row(r, catalog).get("submodels") or []) for r in models}}
        _write_json(tmp / MANIFEST, manifest)
        if out.exists():
            out.rmdir()
        tmp.rename(out)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return {**manifest, "notes": notes}


def _check(out: Path, needles: list[str], *, private_names: Optional[list[str]] = None) -> None:
    for p in sorted(out.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(out).as_posix()
        if rel.startswith("structures/"):
            raise SeedBuildError(f"{rel}: the seed ships no teams")
        data = p.read_bytes()
        if rel.startswith("registry/skills/") and rel.endswith(".md"):
            visibility = skill_store.visibility_bytes(data, name=p.name)
            if visibility != "public":
                raise SeedBuildError(f"{rel}: {visibility} skills cannot be shipped")
        texts = [rel, data.decode("utf-8")]
        if rel.endswith(".json"):
            texts += list(_strings(json.loads(data.decode("utf-8"))))
        for t in texts:
            mentions = name_mentions(t, private_names or [])
            if mentions:
                raise SeedBuildError(f"{rel}: names a private skill: {', '.join(mentions)}")
            hits = hygiene_hits(t.encode("utf-8"), needles)
            if hits:
                raise SeedBuildError(f"{rel}: hygiene hit {hits}")
            m = _ABS_PATH.search(t)
            if m:
                raise SeedBuildError(f"{rel}: absolute path {t[max(0, m.start() - 20):m.end() + 20]!r}")
            if _SECRET.search(t):
                raise SeedBuildError(f"{rel}: something that looks like a secret")
            for m in _EMAIL.finditer(t):
                if not _EXAMPLE_EMAIL.search(m.group()):
                    raise SeedBuildError(f"{rel}: an e-mail address")
    for s in _strings(_read_json(out / "registry" / "models.json")):
        if _AA.search(s):
            raise SeedBuildError(f"registry/models.json still cites Artificial Analysis: {s[:80]!r}")
    for p in sorted(out.glob("registry/*/*.md")):
        if re.search(r"artificial\s*analysis|intelligence\s+index|지능\s*지수", p.read_text(encoding="utf-8"), re.I):
            raise SeedBuildError(f"{p.relative_to(out).as_posix()} cites Artificial Analysis")


def archive(ref: str, dest: Path, repo: Path = REPO) -> str:
    """`git archive <ref>` 를 dest 에 풀고 커밋 sha 를 돌려준다 — 작업 트리(이 기계의 라이브 뿌리)를 읽지 않는다."""
    sha = subprocess.run(["git", "-C", str(repo), "rev-parse", ref], capture_output=True, text=True, encoding="utf-8",
                         check=True).stdout.strip()
    blob = subprocess.run(["git", "-C", str(repo), "archive", "--format=tar", sha], capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(blob)) as tar:
        tar.extractall(dest, filter="data")
    return sha


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Build the desktop seed (the registry catalogs and the documents Del's "
                                             "skills name; no teams) from a commit or a folder.")
    ap.add_argument("--out", required=True)
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--ref", help="git commit to build from (default when --src is absent: HEAD)")
    group.add_argument("--src", help="repository-shaped folder to build from")
    ap.add_argument("--version", help="seed version (default: the project version)")
    ap.add_argument("--commit", help="commit recorded in the manifest when --src is used")
    ap.add_argument("--overlay", help="test overlay folder (registry documents to add, .remove to drop)")
    args = ap.parse_args(argv)
    out = Path(args.out)
    overlay = Path(args.overlay) if args.overlay else None
    try:
        if args.src:
            src = Path(args.src)
            if str(src) not in sys.path:
                sys.path.insert(0, str(src))                  # 그 폴더의 backend 로 검증한다
            result = build(src, out, version=args.version, commit=args.commit, overlay=overlay)
        else:
            with tempfile.TemporaryDirectory(prefix="nabla-seed-src-") as tmp:
                sha = archive(args.ref or "HEAD", Path(tmp))
                sys.path.insert(0, tmp)
                result = build(Path(tmp), out, version=args.version, commit=sha, overlay=overlay)
    except SeedBuildError as exc:
        print(f"seed build failed: {exc}", file=sys.stderr)
        return 1
    for line in result["notes"]:
        print(f"  {line}")
    print(f"seed {result['seed_version']} written to {out} ({len(result['files'])} files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
