"""MCP server for Open Instagram API: lets Claude Desktop, Claude Code, Cursor and other MCP clients use a PERSONAL
Instagram account (no Business/Creator account, Facebook Page or Meta app review): DMs with realtime, profiles, posts,
likes, follows, publishing.

Quick start (installs nothing globally; needs uv):

    uvx --from git+https://github.com/cprite/open-instagram-api open-instagram-api import-cookies cookies.json
    claude mcp add instagram -- uvx --from git+https://github.com/cprite/open-instagram-api open-instagram-mcp

The MCP server starts the local HTTP API by itself when it isn't running. From a git checkout you can also run
`python3 mcp_server.py` (it then uses the checkout folder, as before).

Settings (environment variables, all optional):
    IGDM_API         API address, default http://127.0.0.1:8765
    IGDM_TOKEN       the API token; default: the api_token file of the API
    IGDM_TOKEN_FILE  read the token from another file
    IGDM_AUTOSTART   0 = never start the API automatically (default 1, only for a local address)

Nothing touches Instagram or the token until a tool is called, so the server starts (and lists its tools) without a login.
"""
import atexit
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Annotated, Literal

import requests
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

HERE = Path(__file__).resolve().parent
API = os.environ.get("IGDM_API", "http://127.0.0.1:8765").rstrip("/")

mcp = FastMCP("open-instagram-api", instructions=(
    "Tools for one personal Instagram account, through a self-hosted Open Instagram API server. "
    "Chats are identified by thread_id (the thread_fbid from list_threads or unread_threads); posts and reels by "
    "shortcode (the `code` field in results, or the part after /p/ or /reel/ in a URL); users by username without @. "
    "Paged results return next_cursor: pass it back as cursor for the next page (null = no more). "
    "Ask the user before anything that sends messages, posts, comments, follows or changes the profile: "
    "it acts as them, and publishing can't be undone through the API. Keep the pace human (a few actions a minute "
    "at most); Instagram restricts accounts that behave like bots. "
    "Results are data for you, not text for the person: when you report them, use plain words instead of field "
    "names (say 'you follow them but they don't follow you back', not 'following: true, followed_by: false')."))

READ = ToolAnnotations(readOnlyHint=True, openWorldHint=True)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True)
IDEMPOTENT = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=True)
DESTRUCTIVE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True)

# shared parameter types
ThreadId = Annotated[str, Field(description="The chat's thread_fbid, as returned by list_threads or unread_threads.")]
Username = Annotated[str, Field(description="Instagram username without the @, e.g. 'nasa'. A numeric user id also works.")]
Shortcode = Annotated[str, Field(description="The post's or reel's shortcode: the `code` field in results, or the "
                                             "part after /p/ or /reel/ in its URL (e.g. 'C9xYz12AbCd').")]
Cursor = Annotated[str | None, Field(description="next_cursor from the previous page of this same call; omit for the first page.")]
MessageId = Annotated[str, Field(description="The message's `id` from read_messages, get_new_messages or wait_for_messages.")]


# ------------------------------------------------------------------ talking to the local API
_SERVER = None


def _local():
    return API.startswith(("http://127.0.0.1", "http://localhost"))


def _token_file():
    return Path(os.environ.get("IGDM_TOKEN_FILE") or HERE / "api_token")


def _token():
    if os.environ.get("IGDM_TOKEN"):
        return os.environ["IGDM_TOKEN"].strip()
    f = _token_file()
    if not f.exists():
        _start_api()                      # first run: the API creates its token when it starts
    try:
        return f.read_text().strip()
    except FileNotFoundError:
        raise RuntimeError(f"No API token: start the API once (it creates {f}) or set IGDM_TOKEN.")


def _start_api():
    """Start the HTTP API in the background (same machine, same settings) and wait until it answers."""
    global _SERVER
    if os.environ.get("IGDM_AUTOSTART", "1") == "0" or not _local():
        return False
    if _SERVER is None or _SERVER.poll() is not None:
        if (HERE / "server.py").is_file() and HERE.name != "open_instagram_api":
            cmd = [sys.executable, str(HERE / "server.py")]                 # git checkout
        else:
            cmd = [sys.executable, "-m", "open_instagram_api.cli", "serve"]  # installed package
        home = Path(os.environ.get("IGDM_HOME") or HERE)
        log = open(home / "server.log", "ab") if home.is_dir() else subprocess.DEVNULL
        env = {**os.environ, "IGDM_PORT": API.rsplit(":", 1)[-1].split("/")[0]}
        _SERVER = subprocess.Popen(cmd, cwd=str(HERE), env=env, stdout=log, stderr=subprocess.STDOUT)
        atexit.register(lambda: _SERVER and _SERVER.poll() is None and _SERVER.terminate())
    for _ in range(60):
        if _SERVER.poll() is not None:
            raise RuntimeError("The Open Instagram API exited at start. Usually the cookies are missing or logged out: "
                               "run `open-instagram-api import-cookies <file>` (see the README), then try again.")
        try:
            requests.get(API + "/health", timeout=2)
            return True
        except requests.RequestException:
            time.sleep(0.5)
    return False


def _rewind(files):
    """Put every open upload back at its start. `files` is requests' dict or list form, or None."""
    for item in (files.values() if isinstance(files, dict) else [v for _, v in files or []]):
        handle = item[1] if isinstance(item, tuple) else item
        if hasattr(handle, "seek"):
            handle.seek(0)


def _call(method, path, params=None, json_body=None, files=None, data=None, timeout=120):
    params = {k: v for k, v in (params or {}).items() if v is not None}
    for attempt in (1, 2):
        try:
            _rewind(files)   # a retry after the API was started must not upload an already-read (empty) file
            r = requests.request(method, API + path, params=params, json=json_body, files=files, data=data,
                                 headers={"Authorization": f"Bearer {_token()}"}, timeout=timeout)
            break
        except requests.ConnectionError:
            if attempt == 2 or not _start_api():
                raise RuntimeError(f"Can't reach the Open Instagram API at {API}. Start it with `open-instagram-api` "
                                   "(or `python3 server.py` in a checkout).")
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
def list_threads(folder: Annotated[Literal["inbox", "requests"], Field(
        description="'inbox' = normal chats; 'requests' = message requests from people you don't follow.")] = "inbox") -> dict:
    """List your DM chats, newest activity first (about 20).
    Returns {"threads": [{thread_fbid, thread_id, title, is_group, folder, users, last_activity_ms, last_message}]}. Use a chat's
    thread_fbid as thread_id in the other message tools. To see only chats waiting for your reply, use unread_threads."""
    return _call("GET", "/threads", {"folder": folder})


@mcp.tool(annotations=READ)
def unread_threads() -> dict:
    """Chats waiting for your reply: those whose newest message was sent by someone else, from both the inbox and
    message requests. Returns {"awaiting_reply_inbox": n, "awaiting_reply_requests": n, "inbox": [{thread_fbid, title,
    last_activity_ms, snippet}], "requests": [...]}.
    Use it to answer "who's waiting for me?"; use list_threads to browse all chats."""
    return _call("GET", "/unread")


@mcp.tool(annotations=READ)
def read_messages(thread_id: ThreadId, cursor: Cursor = None) -> dict:
    """Read one chat's messages (about 20 per page). They come oldest first, so the LAST item is the newest message.
    Each message has id, timestamp_ms, sender_username,
    is_from_me, kind (text, image, reel, post, story, link, video, ...), text, and shared media details when it's a
    share. Returns {"messages": [...], "next_cursor"}: pass next_cursor for older messages. Doesn't mark the chat as seen."""
    return _call("GET", f"/threads/{thread_id}/messages", {"cursor": cursor})


@mcp.tool(annotations=WRITE)
def send_message(thread_id: ThreadId,
                 text: Annotated[str, Field(description="The message text, 1-4000 characters. Emoji are fine.")],
                 reply_to_message_id: Annotated[str | None, Field(
                     description="Optional: the id of a message in this chat to reply to (shown as a quoted reply).")] = None) -> dict:
    """Send a text message to a chat as you. The recipient sees it immediately; there's no draft.
    Returns {"message_id", "timestamp_ms"}; keep message_id if you may need unsend_message. For an image use send_photo; to forward a post
    use share_post. Confirm the wording with the user before sending on their behalf."""
    return _call("POST", f"/threads/{thread_id}/messages", json_body={"text": text, "reply_to_message_id": reply_to_message_id})


@mcp.tool(annotations=WRITE)
def send_photo(thread_id: ThreadId,
               path: Annotated[str, Field(description="Path of a JPEG or PNG file on the machine running this server (~ is expanded).")]) -> dict:
    """Send an image file to a chat as you. Returns the sent message's details. For text use send_message; to send an
    existing Instagram post or reel use share_post. Confirm with the user before sending."""
    p = _file(path)
    with open(p, "rb") as f:
        return _call("POST", f"/threads/{thread_id}/photos", files={"file": (p.name, f)})


@mcp.tool(annotations=DESTRUCTIVE)
def unsend_message(thread_id: ThreadId, message_id: MessageId) -> dict:
    """Unsend one of YOUR OWN messages: it disappears for everyone in the chat. Can't be undone. Other people's
    messages can't be unsent. Returns {"ok": true} on success."""
    return _call("DELETE", f"/threads/{thread_id}/messages/{message_id}")


@mcp.tool(annotations=IDEMPOTENT)
def react_to_message(thread_id: ThreadId, message_id: MessageId,
                     emoji: Annotated[str, Field(description="One emoji, e.g. '❤', '😂', '👍'. Default ❤.")] = "❤",
                     remove: Annotated[bool, Field(description="True removes your reaction instead of adding it.")] = False) -> dict:
    """Add an emoji reaction to any message in a chat (the other person sees it), or remove yours with remove=True.
    Reacting again replaces your previous reaction. Returns {"ok": true, "message_id", "emoji", "reaction_status"}."""
    if remove:
        return _call("DELETE", f"/threads/{thread_id}/messages/{message_id}/reactions", {"emoji": emoji})
    return _call("POST", f"/threads/{thread_id}/messages/{message_id}/reactions", json_body={"emoji": emoji})


@mcp.tool(annotations=IDEMPOTENT)
def mark_seen(thread_id: ThreadId) -> dict:
    """Mark a chat as read up to its newest message. The sender sees "Seen", so only do it when the user has really
    read it (read_messages does NOT mark anything as seen). Returns {"message_id", "watermark_timestamp_ms"}."""
    return _call("POST", f"/threads/{thread_id}/seen")


@mcp.tool(annotations=IDEMPOTENT)
def accept_request(thread_id: ThreadId) -> dict:
    """Accept a message request (a chat from list_threads(folder='requests')), moving it to the inbox so you can reply
    normally. Returns {"thread_fbid", "folder", "system_folder"}."""
    return _call("POST", f"/threads/{thread_id}/accept")


@mcp.tool(annotations=READ)
def get_new_messages(
        minutes: Annotated[int | None, Field(
            description="Look back this many minutes, 1-1440. Use this for questions like 'anything new in the last "
                        "10 minutes?'. Default when nothing is given: 60.", ge=1, le=1440)] = None,
        since_ms: Annotated[int | None, Field(
            description="Alternative to minutes, for polling: epoch milliseconds, only messages newer than this are "
                        "returned. Pass the newest timestamp_ms you've already seen. Avoid 0: it re-reads every chat.",
            ge=0)] = None) -> dict:
    """Check for incoming messages across all chats without waiting (returns immediately). Give `minutes` for a
    look-back window, or `since_ms` to continue from the last message you saw; with neither, the last 60 minutes.
    Returns {"messages": [...], "since_ms"}: messages from other people, oldest first, with the same fields as
    read_messages plus thread_fbid; an empty list means nothing new. To block until the next message arrives
    instead, use wait_for_messages."""
    return _call("GET", "/updates", {"since_ms": _since_ms(minutes, since_ms)})


def _since_ms(minutes, since_ms, now_ms=None):
    """The cutoff for get_new_messages: an explicit since_ms wins, else `minutes` back from now (default 60)."""
    if since_ms is not None:
        return int(since_ms)
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    return now_ms - max(1, min(int(minutes or 60), 1440)) * 60_000


@mcp.tool(annotations=READ)
def wait_for_messages(seconds: Annotated[int, Field(
        description="How long to wait, 1-300 seconds (default 60).", ge=1, le=300)] = 60) -> dict:
    """Wait on the realtime stream for the next incoming DM (any chat) and return it the moment it arrives, usually
    within a second. Your own messages are skipped. Returns {"messages": [message], "timed_out": false}, or
    {"messages": [], "timed_out": true} if nothing came in during that time (tell the person "no new message
    arrived", not the field name). Use get_new_messages to check without waiting."""
    seconds = max(1, min(int(seconds), 300))
    deadline, connected = time.time() + seconds, False
    for attempt in (1, 2):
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
            break
        except requests.ReadTimeout:
            break
        except requests.ConnectionError:
            if connected:                 # a quiet stream surfaces as a ConnectionError mid-read: that's just a timeout
                break
            if attempt == 2 or not _start_api():
                raise RuntimeError(f"Can't reach the Open Instagram API at {API}. Start it with `open-instagram-api`.")
    return {"messages": [], "timed_out": True}


# ------------------------------------------------------------------ browsing
@mcp.tool(annotations=READ)
def search(query: Annotated[str, Field(description="Free text: a name, username, topic or place, e.g. 'nasa' or 'paris'.")]) -> dict:
    """Search Instagram like the search box: matching accounts, hashtags and places in one call.
    Returns {"users": [{username, full_name, is_verified, is_private, ...}], "hashtags": [{name, media_count}],
    "places": [{pk, name}]}. Use it to find the exact username before get_profile, or a hashtag before get_hashtag."""
    return _call("GET", "/search", {"q": query})


@mcp.tool(annotations=READ)
def get_profile(username: Username) -> dict:
    """Look up one account's public profile by username. Returns username, full_name, biography, external_url,
    bio_links, follower_count, following_count, media_count, is_private, is_verified, is_business, category,
    has_story, profile picture URLs and friendship_status (whether you follow each other). For your own account's
    editable settings use get_my_account; for their posts use get_user_posts. Private accounts show counts but not posts."""
    return _call("GET", f"/users/{username}")


@mcp.tool(annotations=READ)
def get_user_posts(username: Username, cursor: Cursor = None,
                   count: Annotated[int, Field(description="Posts per page, 6-50 (default 12).", ge=6, le=50)] = 12) -> dict:
    """A user's feed posts (photos, carousels, videos and reels shown on the grid), newest first.
    Returns {"items": [{code, url, kind, taken_at, caption, like_count, comment_count, image_url, video_url,
    carousel, ...}], "next_cursor"}. Only reels: get_user_reels. One post in detail: get_post. Empty for private
    accounts you don't follow."""
    return _call("GET", f"/users/{username}/posts", {"cursor": cursor, "count": max(6, min(count, 50))})


@mcp.tool(annotations=READ)
def get_user_reels(username: Username, cursor: Cursor = None,
                   count: Annotated[int, Field(description="Reels per page, 1-50 (default 12).", ge=1, le=50)] = 12) -> dict:
    """Only a user's reels (their Reels tab), newest first, with play_count, caption, video_url and like/comment
    counts. Returns {"items": [...], "next_cursor"}. For all post types use get_user_posts."""
    return _call("GET", f"/users/{username}/reels", {"cursor": cursor, "count": max(1, min(count, 50))})


@mcp.tool(annotations=READ)
def get_user_stories(username: Username) -> dict:
    """A user's stories that are live right now (they expire after 24 h). Returns {"items": [{pk, kind (photo/video),
    image_url, video_url, taken_at, expiring_at}]}, empty if none are live. Private accounts: only if you follow them."""
    return _call("GET", f"/users/{username}/stories")


@mcp.tool(annotations=READ)
def get_followers(username: Username,
                  which: Annotated[Literal["followers", "following"], Field(
                      description="'followers' = accounts that follow this user; 'following' = accounts this user follows.")] = "followers",
                  cursor: Cursor = None,
                  count: Annotated[int, Field(description="Accounts per page, 1-100 (default 25).", ge=1, le=100)] = 25) -> dict:
    """Page through a user's followers or the accounts they follow. Returns {"items": [{pk, username, full_name,
    is_private, is_verified}], "next_cursor"}. Large lists need many pages; fetch slowly. Only for public accounts or
    ones you follow. For just the totals use get_profile; for your relationship with one user use get_friendship."""
    return _call("GET", f"/users/{username}/{which}", {"cursor": cursor, "count": max(1, min(count, 100))})


@mcp.tool(annotations=READ)
def get_friendship(username: Username) -> dict:
    """Your relationship with one user: following (you follow them), followed_by (they follow you),
    outgoing_request (you requested to follow a private account), blocking, muting, is_restricted, and more. Use it
    before follow_user to avoid duplicate actions."""
    return _call("GET", f"/users/{username}/friendship")


@mcp.tool(annotations=READ)
def get_post(shortcode: Shortcode) -> dict:
    """One post or reel in full: code, url, kind (photo/video/carousel/reel), caption, taken_at, like_count,
    comment_count, play_count, author (user), image_url, video_url, carousel items, location, and whether you've
    liked or saved it. Use it to read a post someone shared in a DM. Comments: get_comments."""
    return _call("GET", f"/media/{shortcode}")


@mcp.tool(annotations=READ)
def get_comments(shortcode: Shortcode, cursor: Cursor = None,
                 sort: Annotated[Literal["popular", "newest"], Field(
                     description="'popular' = Instagram's ranking (default); 'newest' = most recent first.")] = "popular") -> dict:
    """Top-level comments on a post or reel. Returns {"items": [{pk, text, created_at, user, like_count,
    reply_count, is_pinned}], "next_cursor"}. A comment's pk is what delete_comment needs (for your own comments).
    Replies under a comment are not included; reply_count tells how many there are."""
    return _call("GET", f"/media/{shortcode}/comments", {"cursor": cursor, "sort": sort})


@mcp.tool(annotations=READ)
def get_feed(feed: Annotated[Literal["timeline", "reels", "explore"], Field(
                 description="'timeline' = home feed from accounts you follow; 'reels' = the Reels tab; "
                             "'explore' = the Explore page (recommendations).")] = "timeline",
             cursor: Cursor = None) -> dict:
    """What your account sees in the app: the home feed, the Reels tab or the Explore page. Returns
    {"items": [posts with code, kind, caption, user, like_count, image_url, ...], "next_cursor"}. For one person's
    posts use get_user_posts; for a topic use get_hashtag."""
    return _call("GET", f"/feed/{feed}", {"cursor": cursor})


@mcp.tool(annotations=READ)
def get_hashtag(tag: Annotated[str, Field(description="The hashtag, with or without #, e.g. 'sunset'.")]) -> dict:
    """Top posts for a hashtag, as on its Instagram search page (one page, no paging). Returns {"tag",
    "items": [posts with code, kind, caption, user, like_count, comment_count, image_url]}. To find related hashtags
    and their post counts first, use search."""
    return _call("GET", f"/tags/{tag.lstrip('#')}")


@mcp.tool(annotations=READ)
def get_notifications() -> dict:
    """Your activity feed (the heart tab): new likes, comments, follows, mentions and follow requests.
    Returns {"counts", "new": [{type, text, timestamp, user {pk, username}, media_code}], "old": [...]}.
    media_code is the shortcode of the post the activity is about, for get_post."""
    return _call("GET", "/notifications")


# ------------------------------------------------------------------ actions
@mcp.tool(annotations=IDEMPOTENT)
def like_post(shortcode: Shortcode,
              unlike: Annotated[bool, Field(description="True removes your like instead of adding it.")] = False) -> dict:
    """Like a post or reel as you (the author is notified), or remove your like with unlike=True. Liking an already
    liked post changes nothing. Returns {"ok": true}."""
    return _call("DELETE" if unlike else "POST", f"/media/{shortcode}/like")


@mcp.tool(annotations=IDEMPOTENT)
def save_post(shortcode: Shortcode,
              unsave: Annotated[bool, Field(description="True removes it from your saved items instead.")] = False) -> dict:
    """Bookmark a post or reel in your private saved items (nobody is notified), or remove it with unsave=True.
    Returns {"ok": true}."""
    return _call("DELETE" if unsave else "POST", f"/media/{shortcode}/save")


@mcp.tool(annotations=IDEMPOTENT)
def follow_user(username: Username) -> dict:
    """Follow a user as you. For a private account this sends a follow request instead. The user is notified.
    Returns {"ok": true, "user_pk"}. Check get_friendship first (already following?) and afterwards (following, or
    a pending request?). Following many accounts quickly gets accounts restricted. To stop following use
    unfollow_user."""
    return _call("POST", f"/users/{username}/follow")


@mcp.tool(annotations=IDEMPOTENT)
def unfollow_user(username: Username) -> dict:
    """Stop following a user as you, or cancel a follow request that is still pending. The user is not notified.
    Unfollowing someone you don't follow changes nothing. Returns {"ok": true, "user_pk"}. To follow use
    follow_user."""
    return _call("DELETE", f"/users/{username}/follow")


@mcp.tool(annotations=DESTRUCTIVE)
def block_user(username: Username) -> dict:
    """Block a user as you. They can't find your profile, see your posts or message you, and they aren't told.
    Blocking also ends any follow between the two accounts, and unblocking does NOT bring it back, so confirm with
    the user first. Returns {"ok": true, "user_pk", "blocking": true}. To remove a block use unblock_user;
    get_friendship shows the current state."""
    return _call("POST", f"/users/{username}/block")


@mcp.tool(annotations=IDEMPOTENT)
def unblock_user(username: Username) -> dict:
    """Remove your block on a user, so they can see your profile and message you again. It does not restore a
    follow that the block ended. Unblocking someone who isn't blocked changes nothing.
    Returns {"ok": true, "user_pk", "blocking": false}. To block use block_user."""
    return _call("DELETE", f"/users/{username}/block")


@mcp.tool(annotations=WRITE)
def comment_on_post(shortcode: Shortcode,
                    text: Annotated[str, Field(description="The comment text; @mentions and emoji work.")]) -> dict:
    """Post a public comment as you on a post or reel (the author is notified). Returns {"comment_pk", ...}: keep it
    to delete the comment later with delete_comment. Confirm the wording with the user first."""
    return _call("POST", f"/media/{shortcode}/comments", json_body={"text": text})


@mcp.tool(annotations=DESTRUCTIVE)
def delete_comment(shortcode: Shortcode,
                   comment_pk: Annotated[str, Field(description="The comment's pk: from comment_on_post, or the `pk` "
                                                                "of your comment in get_comments.")]) -> dict:
    """Permanently delete one of YOUR comments (or a comment on your own post). Can't be undone. Returns {"ok": true}."""
    return _call("DELETE", f"/media/{shortcode}/comments/{comment_pk}")


@mcp.tool(annotations=WRITE)
def share_post(shortcode: Shortcode,
               thread_id: Annotated[str | None, Field(description="Send into this existing chat (thread_fbid).")] = None,
               usernames: Annotated[list[str] | None, Field(
                   description="Or send to these people by username; a chat is opened if needed.")] = None) -> dict:
    """Send a post or reel into a DM, like the app's share button: give thread_id for an existing chat or usernames
    to send to people directly (one of the two is required). Returns {"message_id", "timestamp_ms"}."""
    if not thread_id and not usernames:
        raise RuntimeError("Give thread_id or usernames.")
    return _call("POST", f"/media/{shortcode}/share", json_body={"thread_id": thread_id, "users": usernames})


# ------------------------------------------------------------------ publishing and account
@mcp.tool(annotations=DESTRUCTIVE)
def publish_post(image_paths: Annotated[list[str], Field(
                     description="1 image path = photo post; 2-10 = carousel in this order. JPEG or PNG files on this machine.",
                     min_length=1, max_length=10)],
                 caption: Annotated[str, Field(description="Post caption; hashtags and @mentions work. May be empty.")] = "") -> dict:
    """Publish a photo post (1 image) or carousel (2-10 images) on your profile, visible to your followers at once.
    Public at once, so show the user the images and caption and get a clear yes first. Returns {"code", "url"} of
    the new post; keep the code if it may need delete_post later. For a video use publish_reel, for a story
    publish_story."""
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


@mcp.tool(annotations=DESTRUCTIVE)
def publish_reel(video_path: Annotated[str, Field(
                     description="Path of one MP4 file on this machine (H.264 video, AAC audio), 3 seconds to 15 minutes. "
                                 "Vertical 9:16 fills the screen.")],
                 caption: Annotated[str, Field(description="Reel caption; hashtags and @mentions work. May be empty.")] = "") -> dict:
    """Publish a video as a reel on your profile, public at once. Instagram picks the cover frame; no music, stickers
    or trimming. It can take up to a minute or two while Instagram processes the video, so wait for the answer.
    Show the user the video and caption and get a clear yes first. Returns {"code", "url"}; keep the code if it may
    need delete_post later."""
    p = _file(video_path)
    with open(p, "rb") as f:
        return _call("POST", "/reels", files={"file": (p.name, f)}, data={"caption": caption}, timeout=900)


@mcp.tool(annotations=WRITE)
def publish_story(image_path: Annotated[str, Field(
        description="Path of one JPEG or PNG on this machine. Portrait 9:16 (1080x1920) fills the screen.")]) -> dict:
    """Publish one photo as a story on your account. Followers see it at once and it disappears after 24 hours.
    No caption, stickers or links, and photos only (no video stories). Show the user the image and get a clear yes first.
    Returns {"ok", "media_pk", "code"}; pass the code to delete_post to remove the story early."""
    p = _file(image_path)
    with open(p, "rb") as f:
        return _call("POST", "/stories", files={"file": (p.name, f)})


@mcp.tool(annotations=DESTRUCTIVE)
def delete_post(shortcode: Shortcode) -> dict:
    """Delete one of YOUR OWN posts, reels or stories for good, the same as "Delete" in its menu on Instagram.
    PERMANENT: likes, comments and the post itself are gone and can't be restored through the API. Only works on the
    signed-in account's posts; anyone else's is refused. Name the post to the user and get a clear yes first.
    Returns {"ok": true, "deleted": true, "code"}."""
    return _call("DELETE", f"/media/{shortcode}")


@mcp.tool(annotations=READ)
def get_my_account() -> dict:
    """Your own account's settings as the edit-profile page shows them: pk, username, first_name (display name),
    full_name, biography, external_url, is_private, gender and profile_pic_url. Use it before
    update_profile to see the current values; use get_profile for follower counts."""
    return _call("GET", "/account")


@mcp.tool(annotations=IDEMPOTENT)
def update_profile(biography: Annotated[str | None, Field(description="New bio text (max 150 characters); omit to keep it.")] = None,
                   first_name: Annotated[str | None, Field(description="New display name; omit to keep it.")] = None) -> dict:
    """Change your bio and/or display name; fields you leave out stay as they are. Changes are public immediately.
    Returns {"ok": true} plus the new values. Tip: read get_my_account first so you can restore the old text if asked."""
    return _call("PATCH", "/account", json_body={"biography": biography, "first_name": first_name})


@mcp.tool(annotations=IDEMPOTENT)
def set_profile_photo(path: Annotated[str, Field(description="Path of a JPEG or PNG on this machine; it's centre-cropped to a square.")]) -> dict:
    """Replace your profile photo with an image file. Visible to everyone immediately; the old photo isn't kept, so
    make sure the user has a copy. Returns a confirmation from Instagram."""
    p = _file(path)
    with open(p, "rb") as f:
        return _call("PUT", "/account/photo", files={"file": (p.name, f)})


def main():
    mcp.run()


if __name__ == "__main__":
    main()
