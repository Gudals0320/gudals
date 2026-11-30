import httpx
import pytest

from doi_get import __version__
from doi_get.config import Config
from doi_get.fetch.http import USER_AGENT, HttpClient, make_client
from doi_get.fetch.ratelimit import RateLimiter
from doi_get.redact import register_secret


class FakeTime:
    def __init__(self):
        self.now = 0.0
        self.slept = []

    def clock(self):
        return self.now

    def sleep(self, s):
        self.slept.append(s)
        self.now += s


def client_with(handler, limiter=None):
    limiter = limiter or RateLimiter((0.0, 0.0))
    return HttpClient(limiter=limiter, transport=httpx.MockTransport(handler))


def test_user_agent_has_no_personal_info():
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(200, text="ok")

    with client_with(handler) as c:
        assert c.get("https://api.example.org/x").text == "ok"
    ua = seen[0].headers["user-agent"]
    assert ua == USER_AGENT == f"doi-get/{__version__}"
    assert "@" not in ua


def test_timeout_is_set():
    c = make_client(Config(), transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    assert c._client.timeout.read and c._client.timeout.connect


def test_rate_limit_per_host():
    t = FakeTime()
    limiter = RateLimiter((3.0, 3.0), clock=t.clock, sleep=t.sleep)
    c = client_with(lambda r: httpx.Response(200), limiter)
    c.get("https://a.example.org/1")
    c.get("https://b.example.org/1")  # 다른 호스트는 기다리지 않는다
    assert t.slept == []
    c.get("https://a.example.org/2")
    assert t.slept == [3.0]


def test_make_client_uses_config_interval():
    c = make_client(Config(request_interval=(1.0, 2.0)))
    assert c.limiter.interval == (1.0, 2.0)
    c.close()


def test_network_error_propagates():
    def handler(req):
        raise httpx.ConnectError("down", request=req)

    with pytest.raises(httpx.ConnectError):
        client_with(handler).get("https://a.example.org/x")


def test_logs_are_redacted(caplog):
    register_secret("s3cret-token")
    caplog.set_level("DEBUG", logger="doi_get")
    c = client_with(lambda r: httpx.Response(204))
    c.get("https://a.example.org/x", params={"token": "s3cret-token"})
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "a.example.org" in text
    assert "s3cret-token" not in text


def test_stream_reads_head():
    c = client_with(lambda r: httpx.Response(200, content=b"%PDF-1.7 rest"))
    with c.stream("GET", "https://a.example.org/x.pdf") as resp:
        head = next(resp.iter_bytes(4))
    assert head.startswith(b"%PDF")
