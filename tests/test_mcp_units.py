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

    # Merged tools: one tool, several jobs. Each job must reach its own route, and a wrong call must fail locally.
    import tempfile
    calls = []
    m._call = lambda method, path, params=None, **kw: calls.append((method, path)) or {"ok": True, "message_id": "mid.1"}
    with tempfile.TemporaryDirectory() as td:
        img, vid = f"{td}/a.jpg", f"{td}/v.mp4"
        for name in (img, vid):
            open(name, "wb").write(b"x")
        m.list_threads(); m.list_threads(unread_only=True)
        m.send_message("1", text="hi"); m.send_message("1", photo_path=img)
        both = m.send_message("1", text="hi", photo_path=img)
        assert set(both) == {"photo", "text"}
        m.get_user_media("nasa"); m.get_user_media("nasa", kind="reels"); m.get_user_media("nasa", kind="stories")
        m.publish("post", [img], "c"); m.publish("reel", [vid], "c"); m.publish("story", [img])
        m.delete("post", shortcode="C1"); m.delete("comment", shortcode="C1", comment_pk="9")
        m.delete("message", thread_id="1", message_id="mid.1")
        m.update_profile(biography="b"); m.update_profile(photo_path=img)
        m.follow_user("nasa"); m.follow_user("nasa", unfollow=True); m.block_user("nasa"); m.block_user("nasa", unblock=True)
        expected = [("GET", "/threads"), ("GET", "/unread"), ("POST", "/threads/1/messages"), ("POST", "/threads/1/photos"),
                    ("POST", "/threads/1/photos"), ("POST", "/threads/1/messages"), ("GET", "/users/nasa/posts"),
                    ("GET", "/users/nasa/reels"), ("GET", "/users/nasa/stories"), ("POST", "/media"), ("POST", "/reels"),
                    ("POST", "/stories"), ("DELETE", "/media/C1"), ("DELETE", "/media/C1/comments/9"),
                    ("DELETE", "/threads/1/messages/mid.1"), ("PATCH", "/account"), ("PUT", "/account/photo"),
                    ("POST", "/users/nasa/follow"), ("DELETE", "/users/nasa/follow"), ("POST", "/users/nasa/block"),
                    ("DELETE", "/users/nasa/block")]
        assert calls == expected, [c for c in zip(calls, expected) if c[0] != c[1]][:3]
        before = len(calls)
        for bad in (lambda: m.send_message("1"), lambda: m.delete("comment", shortcode="C1"),
                    lambda: m.delete("message", thread_id="1"), lambda: m.delete("post"),
                    lambda: m.publish("story", [img], "a caption"), lambda: m.publish("reel", [vid, vid]),
                    lambda: m.update_profile()):
            try:
                bad()
                raise AssertionError("a wrong call was accepted")
            except RuntimeError:
                pass
        assert len(calls) == before, "a wrong call reached the API"
    seen = {}
    m._call = lambda method, path, params=None, **kw: seen.update(path=path, params=params) or {"items": []}
    m.get_followers("someone", search="friend", count=25)
    assert seen == {"path": "/users/someone/followers", "params": {"cursor": None, "count": 25, "search": "friend"}}, seen
    print("merged tools: ok")


if __name__ == "__main__":
    main()
