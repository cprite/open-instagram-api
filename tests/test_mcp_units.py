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

    import struct
    try:
        from igdm.publish import mp4_info
    except ImportError:
        sys.path.insert(0, ".")
        from igdm.publish import mp4_info

    def box(kind, payload):
        return struct.pack(">I4s", 8 + len(payload), kind) + payload

    mvhd = box(b"mvhd", bytes(12) + struct.pack(">II", 1000, 6500) + bytes(80))
    video_tkhd = box(b"tkhd", bytes(76) + struct.pack(">II", 720 << 16, 1280 << 16))
    audio_tkhd = box(b"tkhd", bytes(76) + struct.pack(">II", 0, 0))
    movie = box(b"ftyp", b"isom" + bytes(4)) + box(b"moov", mvhd + box(b"trak", audio_tkhd) + box(b"trak", video_tkhd))
    assert mp4_info(movie) == {"width": 720, "height": 1280, "duration_ms": 6500}
    try:
        mp4_info(b"not a video")
        raise AssertionError("garbage was accepted as a video")
    except Exception as e:
        assert "could not read" in str(e)
    print("mp4 header reader: ok")


if __name__ == "__main__":
    main()
