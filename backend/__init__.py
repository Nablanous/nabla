"""어느 `backend` 모듈로 뜨든 그 전에 거는 셋 - 설치본이면 바이트코드 꾸러미를 import 의 길에(D781, `codepack.py`), Windows 면 끝없이 기다리지 않는
소켓 쌍을(`_winpair.py`), 그리고 지금 폴더에서 프로그램을 찾지 않게(D821, `_program_lookup.py`). 꾸러미가 없는 checkout 과 Windows 가 아닌 곳에서는 아무 일도 없다"""
import os as _os

_APP = _os.path.dirname(_os.path.dirname(__file__))
if _os.path.exists(_os.path.join(_APP, "code.pack")):
    from backend import codepack as _codepack

    _codepack.install(_APP)
if _os.name == "nt":
    from backend import _program_lookup, _winpair

    _program_lookup.install()
    _winpair.install()
