import json
import urllib.error
import urllib.request

import pytest

import web


def test_the_page_serves_its_view_and_nothing_else():
    board = web.Board()
    server = web.serve(board, "127.0.0.1", 0)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        board.set({"headline": "現在有 1 個工作在跑"})
        with urllib.request.urlopen(base + "/data.json") as r:
            assert json.loads(r.read()) == {"headline": "現在有 1 個工作在跑"}
            assert r.headers["Cache-Control"] == "no-store"
        with urllib.request.urlopen(base + "/") as r:
            assert b"<title>Argus</title>" in r.read()
        for path in ("/../app.py", "/web.py", "/data.json/../x"):
            with pytest.raises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(base + path)
            assert e.value.code == 404
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(urllib.request.Request(base + "/data.json", data=b"x", method="POST"))
        assert e.value.code == 501                                            # no writes
    finally:
        server.shutdown()


@pytest.mark.parametrize("host", ["", "0.0.0.0", "::"])
def test_every_interface_is_refused(host):
    with pytest.raises(ValueError):
        web.serve(web.Board(), host, 0)
