"""실프로세스 시험의 TestClient 도 같은 Bearer 기본값을 받는다. 서버의 자격 검사는 그대로다."""
import os


def install() -> None:
    from starlette.testclient import TestClient

    original = TestClient.__init__

    def authenticated(self, *args, **kwargs):
        import httpx

        headers = httpx.Headers(kwargs.get("headers") or {})
        headers.setdefault("Authorization", "Bearer " + os.environ["NABLA_API_TOKEN"])
        kwargs["headers"] = headers
        original(self, *args, **kwargs)

    TestClient.__init__ = authenticated
