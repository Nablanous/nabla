// 동봉 파이썬 층의 규칙 가운데 운영체제를 가리지 않는 것(D145 · D781) - Windows 판(`stage-runtime.mjs`)과 맥판(`mac/stage-runtime.mjs`, D832)이 함께 쓴다.
// 값을 고치면 두 판의 층이 모두 다시 지어진다(층의 키에 든다).

// 표준 라이브러리를 CPython 임베디드 배포판처럼 바이트코드만 이름순으로 담는다. 자료 파일을 여는 패키지는 통째로 바깥에 둔다. 압축하지 않는다 -
// 파이썬이 뜰 때마다 푸는 값이 없고, 꾸러미의 색인이 이 파일 안의 자리를 가리킨다. 설치 파일은 어차피 통째로 압축된다.
export const ZIP_STDLIB = String.raw`
from pathlib import Path
import py_compile, sys, tempfile, zipfile

root = Path(sys.argv[1])
lib = root / "Lib"
sources = sorted((p for p in lib.rglob("*.py")
                  if p.relative_to(lib).parts[0] not in {"ctypes", "email", "site-packages"}),
                 key=lambda p: p.relative_to(lib).as_posix())
with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(root / "python312.zip", "w") as archive:
    compiled = Path(tmp) / "module.pyc"
    for src in sources:
        name = src.relative_to(lib).as_posix()
        py_compile.compile(str(src), cfile=str(compiled), dfile="nabla/stdlib/" + name,
                           doraise=True, invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
        archive.writestr(zipfile.ZipInfo(name + "c"), compiled.read_bytes(), zipfile.ZIP_STORED)
for src in sources:
    src.unlink()
`

// 미리 컴파일하는 꾸러미(`Lib/site-packages` 아래 이름) - 백엔드가 기동하며 부르는 것(import · uvicorn 설정 · 기억 저장소 예열 · 키 저장소)과
// 곧이어 쓰는 것이다. 백엔드는 `-B` 로 뜨므로 여기 없는 꾸러미는 켤 때마다 소스에서 다시 컴파일된다. 이 층에 없는 이름(다른 플랫폼 · 선택
// 의존성)은 `targets` 가 거른다.
export const HOT = ('fastapi starlette pydantic pydantic_core uvicorn anyio click yaml httpx httpcore h11 idna sniffio certifi ' +
  'sqlalchemy typing_extensions.py annotated_types jsonschema referencing rpds attrs cryptography jwt websockets watchfiles ' +
  'annotated_doc typing_inspection python_multipart multipart authlib opentelemetry rich pygments httptools wsproto dotenv brotli.py ' +
  'alembic mako markupsafe keyring win32ctypes jaraco more_itertools cffi pycparser pyte').split(' ')
// PostgreSQL 방언 초기화는 다른 드라이버 모듈도 가져간다. 소스는 남겨 두고 이 경로의 캐시만 생략한다.
export const SQLALCHEMY_EXCLUDE = /[\\/]sqlalchemy[\\/](?:ext[\\/](?:mypy|asyncio)[\\/]|dialects[\\/]postgresql[\\/](?:asyncpg|pg8000|psycopg2cffi)\.py$)/

// 꾸러미(`code.pack`)에 모으는 뿌리 - 층의 `PTH` 와 같은 차례다. 그리고 낱개로도 남기는 것: `backend` 를 부르지 않는 훅이 쓰는 표준 라이브러리와,
// `backend` 보다 먼저 httpx 를 부르는 띄우개(`backend/mcp/engine_launch.py`)가 읽는 꾸러미다.
export const PACK_ROOTS = ['python312.zip', 'Lib', 'Lib/site-packages']
export const PACK_KEEP = ['email', 'email.*', 'ctypes', 'ctypes.*', 'httpx', 'httpx.*', 'idna', 'idna.*', 'brotli']
