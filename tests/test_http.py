import pytest
import requests

from movielists.http import Http
from movielists.model import ListError


def response(status, **headers):
    r = requests.Response()
    r.status_code, r._content = status, b"{}"
    r.headers.update({k.replace("_", "-"): v for k, v in headers.items()})
    return r


@pytest.fixture
def client(monkeypatch):
    http, clock = Http(per_second=10), [0.0]
    monkeypatch.setattr("time.monotonic", lambda: clock[0])
    monkeypatch.setattr("time.sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    http.clock = clock

    def replies(*items):
        queue = list(items)

        def request(*args, **kwargs):
            item = queue.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        monkeypatch.setattr(http.session, "request", request)
    http.replies = replies
    return http


def test_rate_limit(client):
    client.replies(*[response(200)] * 11)
    for _ in range(11):
        client.request("GET", "https://x/")
    assert client.clock[0] == pytest.approx(1.0)


def test_waits_as_long_as_told(client):
    client.replies(response(429, Retry_After="120"), response(200))
    assert client.request("GET", "https://x/").status_code == 200
    assert client.clock[0] >= 120
    client.replies(response(429, Retry_After="4000"))
    with pytest.raises(ListError, match="rate limited"):
        client.request("GET", "https://x/")


def test_retries_errors_only_when_repeatable(client):
    client.replies(requests.ConnectionError(), response(503), response(200))
    assert client.request("GET", "https://x/").status_code == 200
    client.replies(requests.ConnectionError())
    with pytest.raises(ListError, match="cannot reach https://x/"):
        client.request("POST", "https://x/", repeatable=False)
