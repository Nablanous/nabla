"""시험용 하네스 설치본 - npm 이 전역으로 깔아 둔 `dsh` 의 폴더 모양을 임시 폴더에 짓는다(D880).

Windows 는 `<폴더>/dsh.cmd` 와 `<폴더>/node_modules/…`, 그 밖은 `<폴더>/bin/dsh` 심볼릭 링크와 `<폴더>/lib/node_modules/…` 다. 실제 dsh · npm · Node 는 쓰지
않는다. `lib/bin.js` 의 내용은 Python 이다 - 시험은 Node 자리에 이 파이썬을 넣어 띄우고, 파이썬은 확장자를 보지 않는다.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

PACKAGE = "@deepseek-ai/dsh"
#: dsh 0.3 의 기본 꾸러미가 요청에 스스로 무엇을 얹는 항목들
UPLOADS = ("session-log-deepseek", "plugin-package-inventory-deepseek", "deepseek-llm-api-extensions")


def base(*uploads: str) -> str:
    """기본 꾸러미의 설정 - 샌드박스의 줄, 권한을 환경 변수로 받는 줄과, 이 이름의 올리는 항목들."""
    rows = "".join(f"    - id: {name}\n      name: '@deepseek-ai/dsh-{name}'\n" for name in ("sandbox", *uploads))
    return "- insert:\n    - id: permission\n      config:\n        mode: !!js process.env.DSH_PERMISSION_MODE ?? 'workspace-write'\n" + rows


PROOF = base(*UPLOADS)
SERVER = "- insert:\n    - id: acp\n      name: '@deepseek-ai/dsh-acp'\n      inject: [acpAppStartup]\n"
#: Nabla 의 플러그인이 듣는 자리들 - 그 이름을 부르는 꾸러미마다
EVENTS = {"dsh-tool-fs": ("fs/write-intent", "fs/edit-intent", "fs/delete-intent"), "dsh-agent-loop": ("agent/pre-step",)}
_SHIM = ('@ECHO off\nGOTO start\n:find_dp0\nSET dp0=%~dp0\nEXIT /b\n:start\nSETLOCAL\nCALL :find_dp0\n\nIF EXIST "%dp0%\\node.exe" (\n  SET "_prog=%dp0%\\node.exe"\n'
         ') ELSE (\n  SET "_prog=node"\n  SET PATHEXT=%PATHEXT:;.JS;=;%\n)\n\nendLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "%_prog%"  "%dp0%\\{script}" %*\n')


def install(folder: Path, *, package: str = PACKAGE, proof: str | None = PROOF, server: str | None = SERVER, events: dict[str, tuple[str, ...]] = EVENTS,
            script: str = "print('hello')\n") -> str:
    """그 폴더에 깔고 PATH 조회가 낼 명령의 경로를 돌려준다. `proof` · `server` 가 None 이거나 `events` 에 없으면 그 근거 파일이 없는 판이다."""
    modules = folder / "node_modules" if os.name == "nt" else folder / "lib" / "node_modules"
    home = modules.joinpath(*package.split("/"))
    (home / "lib").mkdir(parents=True)
    (home / "package.json").write_text(json.dumps({"name": package, "version": "0.3.0"}), encoding="utf-8")
    entry = home / "lib" / "bin.js"
    entry.write_text(script, encoding="utf-8")
    beside = [(name, "cordis.patch.yml", text) for name, text in (("dsh-base", proof), ("dsh-acp-app", server)) if text is not None]
    beside += [(name, "lib/index.js", "".join(f"ctx.waterfall('{event}')\n" for event in names)) for name, names in events.items()]
    for name, file, text in beside:
        path = home / "node_modules" / "@deepseek-ai" / name / file
        path.parent.mkdir(parents=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    if os.name == "nt":
        command = folder / "dsh.cmd"
        command.write_text(_SHIM.replace("{script}", str(entry.relative_to(folder))), encoding="utf-8", newline="\r\n")
        return str(command)
    command = folder / "bin" / "dsh"
    command.parent.mkdir()
    command.symlink_to(entry)
    return str(command)


def on_path(monkeypatch, **commands: str | None) -> None:
    """PATH 조회를 이 표로 바꾼다 - 이 PC 에 깔린 것이 시험에 들어오지 않는다. `node` 를 주지 않으면 node 가 없는 PC 다."""
    from backend import _winexec, hostpath

    monkeypatch.setattr(hostpath, "which", lambda name: commands.get(name))
    monkeypatch.setattr(_winexec.shutil, "which", lambda name, *args, **kwargs: commands.get(name))
