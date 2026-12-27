"""A file upload that is retried (the API was not running yet on the first try) must send the whole file again.

Run: python tests/test_mcp_units.py   (needs the package installed, no Instagram account)
"""
import io
import sys

import requests

try:
    from open_instagram_api import mcp_server as m
except ImportError:      # running from a source checkout
    sys.path.insert(0, ".")
    import mcp_server as m


class Reply:
    status_code = 200

    def json(self):
        return {"ok": True}


def main():
    sent = []

    def fake_request(method, url, files=None, **kw):
        handle = files["file"][1]
        body = handle.read()
        if not sent:
            sent.append(body)
            raise requests.ConnectionError("API not running yet")
        sent.append(body)
        return Reply()

    m.requests.request = fake_request
    m._start_api = lambda: True
    m._token = lambda: "token"
    payload = b"\x89PNG fake image bytes"
    assert m._call("PUT", "/account/photo", files={"file": ("p.png", io.BytesIO(payload))}) == {"ok": True}
    assert sent == [payload, payload], f"retry sent {sent[1]!r} instead of the whole file"

    handles = [io.BytesIO(b"one"), io.BytesIO(b"two")]
    for h in handles:
        h.read()
    m._rewind([("files", ("a.jpg", handles[0])), ("files", ("b.jpg", handles[1]))])
    assert [h.tell() for h in handles] == [0, 0]
    m._rewind(None)
    print("upload retry: ok")

    now = 1_800_000_000_000
    assert m._since_ms(10, None, now) == now - 10 * 60_000
    assert m._since_ms(None, None, now) == now - 60 * 60_000          # default window: one hour
    assert m._since_ms(10, 1234, now) == 1234                         # an explicit since_ms wins
    assert m._since_ms(99999, None, now) == now - 1440 * 60_000       # capped at one day
    seen = {}
    m._call = lambda method, path, params=None, **kw: seen.update(method=method, path=path, params=params) or {"messages": []}
    m.get_new_messages(minutes=10)
    assert seen["path"] == "/updates" and abs(seen["params"]["since_ms"] - (int(__import__("time").time() * 1000) - 600_000)) < 5_000
    print("get_new_messages window: ok")


if __name__ == "__main__":
    main()
