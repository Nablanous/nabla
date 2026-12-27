"""맥의 파이썬 층을 다른 운영체제에서 꾸러미로 모은다(D832) - 규칙은 `code_pack.py` 그대로다.

`code_pack.py` 는 곁에 확장 모듈이 있는 바이트코드를 꾸러미에 넣지 않는데(파이썬은 확장 모듈을 먼저 고른다), 그 확장자를 저를 돌리는 파이썬에게 묻는다.
짓는 기계의 답은 맥의 것이 아니므로 macOS 의 CPython 3.12 가 하는 답으로 바꿔 준다.
"""
import importlib.machinery
import runpy
from pathlib import Path

importlib.machinery.EXTENSION_SUFFIXES[:] = [".cpython-312-darwin.so", ".abi3.so", ".so"]
runpy.run_path(str(Path(__file__).resolve().parents[1] / "code_pack.py"), run_name="__main__")
