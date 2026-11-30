import json
from pathlib import Path

import httpx

FIXTURES = Path(__file__).parent / "fixtures" / "library"


def fixture(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


class FakeServer:
    """경로마다 응답을 차례로 내주는 가짜 도서관 API. 받은 요청을 남긴다."""

    def __init__(self, routes=None):
        self.routes = {k: list(v) for k, v in (routes or {}).items()}
        self.requests = []

    def handler(self, request):
        self.requests.append(request)
        queue = self.routes.get(request.url.path)
        if not queue:
            return httpx.Response(404, json={"success": False, "code": "error.notFound"})
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        if isinstance(item, httpx.Response):
            return item
        return httpx.Response(200, json=item)

    def client(self):
        return httpx.Client(transport=httpx.MockTransport(self.handler))

    def paths(self):
        return [r.url.path for r in self.requests]


class FakeKeyring:
    def __init__(self):
        self.data = {}

    def get_password(self, service_name, username):
        return self.data.get((service_name, username))

    def set_password(self, service_name, username, password):
        self.data[(service_name, username)] = password

    def delete_password(self, service_name, username):
        from keyring.errors import PasswordDeleteError

        if (service_name, username) not in self.data:
            raise PasswordDeleteError("없음")
        del self.data[(service_name, username)]


LOGIN = "/pyxis-api/api/login"
VALIDATE = "/pyxis-api/api/validate"
