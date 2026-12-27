"""라우트를 처음 쓰일 때 조립한다(D782).

FastAPI 는 `@router.get(…)` 한 줄마다 그 자리에서 인자 · 본문 · 응답의 검증기를 짓고, `include_router` 한 라우터는 첫 요청 때 접두를 붙여 한 번 더 짓는다. 라우트가 700개에
가까운 이 서버는 켤 때와 앱이 여는 첫 요청에서 그 일만 0.8초쯤 했고, 라우터 60개를 겹겹이 훑느라 요청마다 1~2ms 를 더 썼다. 사람이 한 번 켜서 쓰는 라우트는 수십 개다.

- `LazyRoute` 는 경로 · 메서드 · 처리기만 적어 둔다. 처음 맞았거나 누가 들여다볼 때(OpenAPI · 시험) `APIRoute` 로 조립하고, 그 뒤는 `APIRoute` 그대로다. 맞는지 볼 때는 경로의
  고정된 앞부분이 요청에 있는지부터 봐서, 아닌 라우트는 정규식도 짓지 않는다.
- `LazyAPI` 는 붙인 라우터를 접두까지 합친 납작한 목록으로 편다. 순서는 그대로다(먼저 붙인 것이 먼저 맞는다 - `route_order.golden.json`). 수명 · 사건 · 검사는 FastAPI 의 `include_router` 가
  그대로 한다. 접두 말고 다른 것(태그 · 의존성 · 응답)을 더한 include 는 펴지 않는다.
- 이 모듈을 import 하면 그 뒤에 만드는 `APIRouter()` 의 라우트가 `LazyRoute` 다. 라우터를 만드는 모듈이 70개라 하나씩 적게 하면 빠뜨린 모듈이 조용히 느리다. 먼저 만든 라우터의
  라우트는 FastAPI 의 것 그대로 붙는다 - 느릴 뿐 답은 같다.

잘못 적은 라우트는 이제 켤 때가 아니라 조립할 때 던진다. `tests/surface/test_lazy_routes.py` 가 모든 라우트를 조립해 FastAPI 가 지은 것과 대조한다.
"""
from __future__ import annotations

import threading
from dataclasses import fields, is_dataclass
from typing import Any, Callable, Iterator

from fastapi import APIRouter, FastAPI
from fastapi.datastructures import Default, DefaultPlaceholder
from fastapi.routing import APIRoute, APIWebSocketRoute
from starlette.routing import BaseRoute, Match, compile_path, get_name

_NO_MATCH: tuple[Match, dict[str, Any]] = (Match.NONE, {})
_PATH_FIELDS = frozenset(("path_regex", "path_format", "param_convertors"))
#: 라우트가 정하지 않으면 붙이는 쪽의 것을 받는 선택 → include 문맥의 칸
_INHERITED = {"response_class": "default_response_class", "strict_content_type": "strict_content_type", "generate_unique_id_function": "generate_unique_id_function"}
#: 펼 때 옮기는 include 문맥의 칸. 이 밖의 칸에 무엇이든 차 있으면 그 묶음은 펴지 않는다(FastAPI 판마다 칸이 다르다)
_CARRIED = frozenset(("included_router", "prefix", "dependency_overrides_provider", *_INHERITED.values()))
_UNSET = Default(None)
_building = threading.RLock()


class LazyRoute(APIRoute):
    """아직 조립하지 않은 `APIRoute`. 없는 칸을 처음 읽을 때 조립한다"""

    def __init__(self, path: str, endpoint: Callable[..., Any], **options: Any) -> None:
        # 부모를 부르지 않는다 - 부모의 `__init__` 이 조립이다
        self.path = path
        self.endpoint = endpoint
        self.methods = {method.upper() for method in options.get("methods") or ("GET",)}
        self.name = options.get("name") or get_name(endpoint)
        self._fixed = path.partition("{")[0]
        self._options = options
        self.built = False

    def __getattr__(self, name: str) -> Any:
        held = self.__dict__
        if name.startswith("__") or held.get("built") is not False:
            raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")
        with _building:
            if name not in held and name in _PATH_FIELDS:
                self.path_regex, self.path_format, self.param_convertors = compile_path(self.path)
            elif name not in held and not self.built:
                super().__init__(self.path, self.endpoint, **self._options)
                self.built = True
        return object.__getattribute__(self, name)

    def matches(self, scope: Any) -> tuple[Match, Any]:
        # 라우트가 맞추는 경로는 `scope["path"]` 의 끝부분이다(앞의 `root_path` 를 뗀 것) - 고정된 앞부분이 그 안에 없으면 맞을 수 없다
        if self._fixed not in scope["path"]:
            return _NO_MATCH
        return super().matches(scope)

    def under(self, prefix: str, inherited: dict[str, Any], overrides: Any) -> "LazyRoute":
        """접두를 붙인 새 라우트 - `include_router(prefix=…)` 가 짓는 것과 같다. 이 라우트는 조립하지 않는다"""
        options = {**self._options, "dependency_overrides_provider": overrides}
        options.update({key: value for key, value in inherited.items() if isinstance(options.get(key, _UNSET), DefaultPlaceholder)})
        return LazyRoute(prefix + self.path, self.endpoint, **options)


def _plain(context: Any) -> bool:
    """접두만 붙인 include 인가. 모르는 꼴이면 아니라고 본다"""
    if not is_dataclass(context) or getattr(context, "include_in_schema", None) is not True:
        return False
    return not any(getattr(context, field.name) for field in fields(context) if field.name not in _CARRIED and field.name != "include_in_schema")


def _flat(entry: BaseRoute, prefix: str, inherited: dict[str, Any], overrides: Any) -> Iterator[BaseRoute]:
    """`include_router` 가 넣은 묶음 하나 → 접두까지 합친 라우트들(등록 순서 그대로). 펼 수 없는 것은 그 자리에 FastAPI 의 묶음으로 남긴다"""
    router, context = getattr(entry, "original_router", None), getattr(entry, "include_context", None)
    if router is None or not _plain(context):
        yield _kept(entry, prefix)
        return
    prefix += context.prefix
    chosen = {key: getattr(context, field, _UNSET) for key, field in _INHERITED.items()}
    inherited = {**inherited, **{key: value for key, value in chosen.items() if not isinstance(value, DefaultPlaceholder)}}      # 안쪽이 정한 것이 먼저다
    for route in router.routes:
        if type(route) is LazyRoute:
            yield route.under(prefix, inherited, overrides)
        elif type(route) is APIWebSocketRoute:
            yield APIWebSocketRoute(prefix + route.path, endpoint=route.endpoint, name=route.name, dependencies=route.dependencies, dependency_overrides_provider=overrides)
        else:
            yield from _flat(route, prefix, inherited, overrides)


def _kept(entry: BaseRoute, prefix: str) -> BaseRoute:
    if not prefix and getattr(entry, "original_router", None) is not None:
        return entry
    alone = APIRouter()
    alone.routes.append(entry)
    holder = APIRouter()
    holder.include_router(alone, prefix=prefix)
    return holder.routes[0]


class LazyAPI(FastAPI):
    """붙인 라우터를 납작하게 펴는 `FastAPI`"""

    def __init__(self, **options: Any) -> None:
        super().__init__(**options)
        # FastAPI 는 수명 의존성(`Depends(scope="lifespan")`)을 모으려고 켤 때 모든 라우트의 조립 결과를 읽는다. Nabla 는 그것을 쓰지 않는다(시험이 잰다)
        self.router._iter_dependency_roots = lambda: iter(())  # type: ignore[method-assign]

    def include_router(self, router: APIRouter, **options: Any) -> None:
        before = len(self.router.routes)
        super().include_router(router, **options)
        overrides = self.router.dependency_overrides_provider
        self.router.routes[before:] = [route for entry in self.router.routes[before:] for route in _flat(entry, "", {}, overrides)]


APIRouter.__init__.__kwdefaults__["route_class"] = LazyRoute
