"""Shopify's proof-of-work challenge, and its round trip in HttpClient.get.

The page below keeps only what the solver reads from the real one, captured on
ludisphere.fr on 2026-12-30.
"""

from __future__ import annotations

import hashlib
import json
import time
from http.cookiejar import Cookie

import pytest
import requests

from scraper import shopify_challenge as sc
from scraper.http import HttpClient

ID = [18, 5, 175, 202, 211, 253, 93, 55, 113, 206, 86, 99, 199, 76, 57, 118]
URL = "https://shop.example/products.json?limit=1"


def _page(difficulty=8, target="/products.json?limit=1"):
    data = json.dumps(
        {"token": "tok", "id": ID, "difficulty": difficulty, "target": target}
    )
    return (
        "<title>Verify your browser</title>"
        f'<script id="challenge-data" type="application/json" nonce="x==">{data}</script>'
        '<script>new TextEncoder().encode("shopify-challenge-v1")</script>'
    )


def _cookie(domain="shop.example", expires=None, value="pass"):
    return Cookie(
        0, sc.COOKIE, value, None, False, domain, True, False, "/", True, True,
        expires or int(time.time()) + 900, False, None, None, {},
    )


class _Resp:
    def __init__(self, status, text="", url=URL):
        self.status_code, self.text, self.url = status, text, url

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _Session:
    def __init__(self, gets, post_status=303, cookie=True):
        self.cookies = requests.cookies.RequestsCookieJar()
        self.headers = {}
        self._gets, self._post_status, self._cookie = list(gets), post_status, cookie
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(("GET", url))
        return self._gets.pop(0)

    def post(self, url, **kwargs):
        self.calls.append(("POST", url))
        self.posted = kwargs
        if self._cookie:
            self.cookies.set_cookie(_cookie())
        return _Resp(self._post_status)


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr("scraper.http.time.sleep", lambda s: None)
    return HttpClient(rate_limit_delay=0, clearance_path=tmp_path / sc.CACHE_FILENAME)


def _challenge():
    return _Resp(403, _page())


def test_solve_finds_the_first_valid_counter():
    n = sc.solve(sc.parse(_page(difficulty=10)))

    def zero_bits(k):
        digest = hashlib.sha256(sc.PREFIX + bytes(ID) + k.to_bytes(8, "big")).digest()
        return 256 - int.from_bytes(digest, "big").bit_length()

    assert zero_bits(n) >= 10
    assert all(zero_bits(k) < 10 for k in range(n))


def test_unexpected_challenges_are_refused():
    with pytest.raises(sc.ShopifyChallengeError, match="difficulty"):
        sc.solve(sc.parse(_page(difficulty=40)))
    with pytest.raises(sc.ShopifyChallengeError, match="unreadable"):
        sc.parse("<html></html>")
    with pytest.raises(sc.ShopifyChallengeError, match="leaves the shop"):
        sc.submit_url(URL, "https://elsewhere.example/x")


def test_get_solves_retries_and_keeps_the_pass(client, tmp_path):
    session = client._local.session = _Session([_challenge(), _Resp(200, "{}")])

    assert client.get(URL).text == "{}"

    assert session.calls == [
        ("GET", URL), ("POST", URL + "&__shopify_challenge=submit"), ("GET", URL),
    ]
    payload = json.loads(session.posted["data"][sc.FIELD])
    # No behaviour signals: we have none, and must not invent any.
    assert set(payload) == {"token", "solution", "solve_ms"}

    # The next run starts with the pass.
    fresh = _Session([])
    sc.ClearanceStore(tmp_path / sc.CACHE_FILENAME).load_into(fresh)
    assert fresh.cookies.get(sc.COOKIE) == "pass"


def test_lapsed_pass_and_corrupt_file_are_ignored(tmp_path):
    path = tmp_path / sc.CACHE_FILENAME
    session = _Session([])
    path.write_text(
        json.dumps({"shop.example": {"value": "old", "expires": time.time() + 5}})
    )
    sc.ClearanceStore(path).load_into(session)
    path.write_text("[1, 2")
    sc.ClearanceStore(path).load_into(session)
    path.write_text("[1, 2]")
    sc.ClearanceStore(path).load_into(session)
    assert not list(session.cookies)


def test_plain_403_is_not_a_challenge(client):
    session = client._local.session = _Session([_Resp(403, "Forbidden")])
    with pytest.raises(RuntimeError, match="403"):
        client.get(URL)
    assert session.calls == [("GET", URL)]


def test_still_challenged_fails_without_looping(client):
    session = client._local.session = _Session([_challenge(), _challenge()])
    with pytest.raises(sc.ShopifyChallengeError, match="still challenged"):
        client.get(URL)
    assert [c[0] for c in session.calls] == ["GET", "POST", "GET"]


@pytest.mark.parametrize("answer", [{"post_status": 403}, {"cookie": False}])
def test_run_stops_answering_after_repeated_refusals(client, answer):
    for _ in range(sc.MAX_REFUSALS):
        client._local.session = _Session([_challenge()], **answer)
        with pytest.raises(sc.ShopifyChallengeError, match="refused"):
            client.get(URL)

    session = client._local.session = _Session([_challenge()])
    with pytest.raises(sc.ShopifyChallengeError, match="not answered"):
        client.get(URL)
    assert [c[0] for c in session.calls] == ["GET"]


def test_an_accepted_answer_resets_the_refusals(client):
    for _ in range(sc.MAX_REFUSALS + 1):
        client._local.session = _Session([_challenge()], post_status=403)
        with pytest.raises(sc.ShopifyChallengeError, match="refused"):
            client.get(URL)
        client._local.session = _Session([_challenge(), _Resp(200, "{}")])
        assert client.get(URL).text == "{}"
        assert client._refusals == 0


def test_answer_queues_on_the_group_clock(client, monkeypatch):
    seen = []
    monkeypatch.setattr(client, "_throttle", lambda url, group=None: seen.append(group))
    client._local.session = _Session([_challenge(), _Resp(200, "{}")])
    client.get(URL, throttle_group="shopify")
    assert seen == ["shopify"] * 3


def test_lapsed_pass_is_replaced_not_duplicated(client):
    """Over real curl_cffi: a restored pass must not shadow the new one."""
    pytest.importorskip("curl_cffi")
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    sent = []

    class Shop(BaseHTTPRequestHandler):
        def do_GET(self):
            sent.append(self.headers.get("Cookie") or "")
            ok = sent[-1] == f"{sc.COOKIE}=new"
            body = (b"{}" if ok else _page().encode())
            self.send_response(200 if ok else 403)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(303)
            self.send_header("Set-Cookie", f"{sc.COOKIE}=new; Path=/; Max-Age=900")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Shop)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        client._clearances._passes["127.0.0.1"] = {
            "value": "old", "expires": time.time() + 300,
        }
        url = f"http://127.0.0.1:{server.server_port}/products.json"
        assert client.get(url, impersonate="chrome").text == "{}"
    finally:
        server.shutdown()
        server.server_close()
    assert sent == [f"{sc.COOKIE}=old", f"{sc.COOKIE}=new"]


def test_dry_run_client_writes_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr("scraper.http.time.sleep", lambda s: None)
    monkeypatch.chdir(tmp_path)
    client = HttpClient(rate_limit_delay=0)
    client._local.session = _Session([_challenge(), _Resp(200, "{}")])
    client.get(URL)
    assert not list(tmp_path.iterdir())
