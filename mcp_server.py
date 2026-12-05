"""MCP server for Open Instagram API: lets Claude Desktop, Claude Code, Cursor and other MCP clients use your
Instagram account (DMs with realtime, profiles, posts, likes, follows, publishing) through the local HTTP API.

Run the API first (`python3 server.py`), then point your MCP client at this file:

    {"mcpServers": {"instagram": {"command": "python3", "args": ["/path/to/open-instagram-api/mcp_server.py"]}}}

Settings (environment variables, all optional):
    IGDM_API         API address, default http://127.0.0.1:8765
    IGDM_TOKEN       the API token; default: the contents of api_token next to this file
    IGDM_TOKEN_FILE  read the token from another file

Nothing touches Instagram or the token until a tool is called, so the server starts (and lists its tools) without a login.
"""
import json
import os
import time
from pathlib import Path
from typing import Literal

import requests
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

HERE = Path(__file__).resolve().parent
API = os.environ.get("IGDM_API", "http://127.0.0.1:8765").rstrip("/")

mcp = FastMCP("open-instagram-api", instructions=(
    "Tools for one Instagram account, through a self-hosted Open Instagram API server. "
    "Chats are identified by thread_id (the thread_fbid from list_threads); posts and reels by shortcode "
    "(the `code` field in results, or the part after /p/ or /reel/ in a URL). Paged results return next_cursor: pass it back as cursor for more. "
    "Ask the user before anything that sends messages, posts, comments, follows or changes the profile: "
    "it acts as them, and publishing can't be undone through the API. Keep the pace human; Instagram restricts "
    "accounts that behave like bots."))

READ = ToolAnnotations(readOnlyHint=True, openWorldHint=True)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True)
DESTRUCTIVE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True)


def _token():
    if os.environ.get("IGDM_TOKEN"):
        return os.environ["IGDM_TOKEN"].strip()
    f = Path(os.environ.get("IGDM_TOKEN_FILE") or HERE / "api_token")
    try:
        return f.read_text().strip()
    except FileNotFoundError:
        raise RuntimeError(f"No API token: start the API once (python3 server.py creates {f}) or set IGDM_TOKEN.")


def _call(method, path, params=None, json_body=None, files=None, data=None, timeout=120):
    params = {k: v for k, v in (params or {}).items() if v is not None}
    try:
        r = requests.request(method, API + path, params=params, json=json_body, files=files, data=data,
                             headers={"Authorization": f"Bearer {_token()}"}, timeout=timeout)
    except requests.ConnectionError:
        raise RuntimeError(f"Can't reach the Open Instagram API at {API}. Is `python3 server.py` running?")
    try:
        body = r.json()
    except ValueError:
        body = {"text": r.text[:500]}
    if r.status_code >= 400:
        detail = body.get("error") or body.get("detail") or body
        raise RuntimeError(f"HTTP {r.status_code}: {json.dumps(detail, ensure_ascii=False)[:500]}")
    return body


def _file(path):
    p = Path(path).expanduser()
    if not p.is_file():
        raise RuntimeError(f"File not found: {p}")
    return p


# ------------------------------------------------------------------ messages
@mcp.tool(annotations=READ)
def list_threads(folder: Literal["inbox", "requests"] = "inbox") -> dict:
    """List DM chats (newest first). folder="requests" lists message requests from people you don't follow."""
    return _call("GET", "/threads", {"folder": folder})


@mcp.tool(annotations=READ)
def unread_threads() -> dict:
    """Chats whose newest message wasn't sent by you, i.e. ones waiting for a reply (inbox and requests)."""
    return _call("GET", "/unread")


@mcp.tool(annotations=READ)
def read_messages(thread_id: str, cursor: str | None = None) -> dict:
    """Read the newest messages of a chat (about 20). Pass next_cursor as cursor for older ones."""
    return _call("GET", f"/threads/{thread_id}/messages", {"cursor": cursor})


@mcp.tool(annotations=WRITE)
def send_message(thread_id: str, text: str, reply_to_message_id: str | None = None) -> dict:
    """Send a text message to a chat, optionally as a reply to one of its messages."""
    return _call("POST", f"/threads/{thread_id}/messages", json_body={"text": text, "reply_to_message_id": reply_to_message_id})


@mcp.tool(annotations=WRITE)
def send_photo(thread_id: str, path: str) -> dict:
    """Send an image file (path on this machine) to a chat."""
    p = _file(path)
    with open(p, "rb") as f:
        return _call("POST", f"/threads/{thread_id}/photos", files={"file": (p.name, f)})


@mcp.tool(annotations=DESTRUCTIVE)
def unsend_message(thread_id: str, message_id: str) -> dict:
    """Unsend (delete for everyone) one of your own messages."""
    return _call("DELETE", f"/threads/{thread_id}/messages/{message_id}")


@mcp.tool(annotations=WRITE)
def react_to_message(thread_id: str, message_id: str, emoji: str = "❤", remove: bool = False) -> dict:
    """React to a message with an emoji, or remove your reaction (remove=True)."""
    if remove:
        return _call("DELETE", f"/threads/{thread_id}/messages/{message_id}/reactions", {"emoji": emoji})
    return _call("POST", f"/threads/{thread_id}/messages/{message_id}/reactions", json_body={"emoji": emoji})


@mcp.tool(annotations=WRITE)
def mark_seen(thread_id: str) -> dict:
    """Mark a chat as seen (the sender sees "Seen")."""
    return _call("POST", f"/threads/{thread_id}/seen")


@mcp.tool(annotations=WRITE)
def accept_request(thread_id: str) -> dict:
    """Accept a message request, moving the chat to the inbox."""
    return _call("POST", f"/threads/{thread_id}/accept")


@mcp.tool(annotations=READ)
def get_new_messages(since_ms: int = 0) -> dict:
    """Incoming messages newer than since_ms (epoch milliseconds). Use the newest timestamp_ms you've seen."""
    return _call("GET", "/updates", {"since_ms": since_ms})


@mcp.tool(annotations=READ)
def wait_for_messages(seconds: int = 60) -> dict:
    """Wait for the next incoming DM on the realtime stream (up to `seconds`, max 300) and return it as soon as it
    arrives. Your own messages are skipped. timed_out=True means nothing came in."""
    seconds = max(1, min(int(seconds), 300))
    deadline, connected = time.time() + seconds, False
    try:
        with requests.get(API + "/events", headers={"Authorization": f"Bearer {_token()}"}, stream=True,
                          timeout=(10, min(30, seconds + 1))) as r:   # keep-alives come every 15 s
            connected = True
            if r.status_code >= 400:
                raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")
            for line in r.iter_lines(decode_unicode=True):
                if line and line.startswith("data: "):
                    ev = json.loads(line[6:])
                    if ev.get("type") == "message" and not ev["message"].get("is_from_me"):
                        return {"messages": [ev["message"]], "timed_out": False}
                if time.time() > deadline:
                    break
    except requests.ReadTimeout:
        pass
    except requests.ConnectionError:
        if not connected:                 # a quiet stream surfaces as a ConnectionError mid-read: that's just a timeout
            raise RuntimeError(f"Can't reach the Open Instagram API at {API}. Is `python3 server.py` running?")
    return {"messages": [], "timed_out": True}


# ------------------------------------------------------------------ browsing
@mcp.tool(annotations=READ)
def search(query: str) -> dict:
    """Search Instagram for users, hashtags and places."""
    return _call("GET", "/search", {"q": query})


@mcp.tool(annotations=READ)
def get_profile(username: str) -> dict:
    """A user's profile: name, bio, follower counts, privacy, etc."""
    return _call("GET", f"/users/{username}")


@mcp.tool(annotations=READ)
def get_user_posts(username: str, cursor: str | None = None, count: int = 12) -> dict:
    """A user's posts, newest first (count 6-50)."""
    return _call("GET", f"/users/{username}/posts", {"cursor": cursor, "count": max(6, min(count, 50))})


@mcp.tool(annotations=READ)
def get_user_reels(username: str, cursor: str | None = None, count: int = 12) -> dict:
    """A user's reels, newest first."""
    return _call("GET", f"/users/{username}/reels", {"cursor": cursor, "count": max(1, min(count, 50))})


@mcp.tool(annotations=READ)
def get_user_stories(username: str) -> dict:
    """A user's current stories (empty if none are live)."""
    return _call("GET", f"/users/{username}/stories")


@mcp.tool(annotations=READ)
def get_followers(username: str, which: Literal["followers", "following"] = "followers",
                  cursor: str | None = None, count: int = 25) -> dict:
    """Who follows a user (which="followers") or whom they follow (which="following")."""
    return _call("GET", f"/users/{username}/{which}", {"cursor": cursor, "count": max(1, min(count, 100))})


@mcp.tool(annotations=READ)
def get_friendship(username: str) -> dict:
    """Your relationship with a user: following, followed_by, requested, etc."""
    return _call("GET", f"/users/{username}/friendship")


@mcp.tool(annotations=READ)
def get_post(shortcode: str) -> dict:
    """One post or reel: caption, media URLs, author, like and comment counts."""
    return _call("GET", f"/media/{shortcode}")


@mcp.tool(annotations=READ)
def get_comments(shortcode: str, cursor: str | None = None, sort: Literal["popular", "newest"] = "popular") -> dict:
    """Comments on a post or reel."""
    return _call("GET", f"/media/{shortcode}/comments", {"cursor": cursor, "sort": sort})


@mcp.tool(annotations=READ)
def get_feed(feed: Literal["timeline", "reels", "explore"] = "timeline", cursor: str | None = None) -> dict:
    """Your home feed, reels feed or explore page."""
    return _call("GET", f"/feed/{feed}", {"cursor": cursor})


@mcp.tool(annotations=READ)
def get_hashtag(tag: str) -> dict:
    """Posts for a hashtag (without the #)."""
    return _call("GET", f"/tags/{tag.lstrip('#')}")


@mcp.tool(annotations=READ)
def get_notifications() -> dict:
    """Your activity feed: likes, comments, follows, mentions."""
    return _call("GET", "/notifications")


# ------------------------------------------------------------------ actions
@mcp.tool(annotations=WRITE)
def like_post(shortcode: str, unlike: bool = False) -> dict:
    """Like a post or reel, or remove the like (unlike=True)."""
    return _call("DELETE" if unlike else "POST", f"/media/{shortcode}/like")


@mcp.tool(annotations=WRITE)
def save_post(shortcode: str, unsave: bool = False) -> dict:
    """Save a post to your saved items, or remove it (unsave=True)."""
    return _call("DELETE" if unsave else "POST", f"/media/{shortcode}/save")


@mcp.tool(annotations=WRITE)
def follow_user(username: str, unfollow: bool = False) -> dict:
    """Follow a user, or unfollow them (unfollow=True)."""
    return _call("DELETE" if unfollow else "POST", f"/users/{username}/follow")


@mcp.tool(annotations=WRITE)
def comment_on_post(shortcode: str, text: str) -> dict:
    """Write a comment on a post or reel. Returns the comment's id (comment_pk)."""
    return _call("POST", f"/media/{shortcode}/comments", json_body={"text": text})


@mcp.tool(annotations=DESTRUCTIVE)
def delete_comment(shortcode: str, comment_pk: str) -> dict:
    """Delete one of your comments."""
    return _call("DELETE", f"/media/{shortcode}/comments/{comment_pk}")


@mcp.tool(annotations=WRITE)
def share_post(shortcode: str, thread_id: str | None = None, usernames: list[str] | None = None) -> dict:
    """Send a post or reel into a chat (thread_id) or to people by username."""
    if not thread_id and not usernames:
        raise RuntimeError("Give thread_id or usernames.")
    return _call("POST", f"/media/{shortcode}/share", json_body={"thread_id": thread_id, "users": usernames})


# ------------------------------------------------------------------ publishing and account
@mcp.tool(annotations=DESTRUCTIVE)
def publish_post(image_paths: list[str], caption: str = "") -> dict:
    """Publish a photo post (1 image) or carousel (2-10 images) from files on this machine.
    PERMANENT: posts can't be deleted through the API. Confirm with the user first."""
    if not 1 <= len(image_paths) <= 10:
        raise RuntimeError("Give 1 to 10 images.")
    paths = [_file(p) for p in image_paths]
    handles = [open(p, "rb") for p in paths]
    try:
        return _call("POST", "/media", files=[("files", (p.name, h)) for p, h in zip(paths, handles)],
                     data={"caption": caption}, timeout=300)
    finally:
        for h in handles:
            h.close()


@mcp.tool(annotations=READ)
def get_my_account() -> dict:
    """Your own profile settings: username, name, bio, privacy, profile photo."""
    return _call("GET", "/account")


@mcp.tool(annotations=WRITE)
def update_profile(biography: str | None = None, first_name: str | None = None) -> dict:
    """Change your bio and/or display name. Fields you leave out stay as they are."""
    return _call("PATCH", "/account", json_body={"biography": biography, "first_name": first_name})


@mcp.tool(annotations=WRITE)
def set_profile_photo(path: str) -> dict:
    """Set your profile photo from an image file (it's centre-cropped to a square)."""
    p = _file(path)
    with open(p, "rb") as f:
        return _call("PUT", "/account/photo", files={"file": (p.name, f)})


if __name__ == "__main__":
    mcp.run()
