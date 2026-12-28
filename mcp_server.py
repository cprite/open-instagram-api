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
    "Chats are identified by thread_id (the thread_fbid from list_threads); posts and reels by "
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
ThreadId = Annotated[str, Field(description="The chat's thread_fbid, as returned by list_threads.")]
Username = Annotated[str, Field(description="Instagram username without the @, e.g. 'nasa'. A numeric user id also works.")]
Shortcode = Annotated[str, Field(description="The post's or reel's shortcode: the `code` field in results, or the "
                                             "part after /p/ or /reel/ in its URL (e.g. 'C9xYz12AbCd').")]
Cursor = Annotated[str | None, Field(description="next_cursor from the previous page of this same call; omit for the first page.")]
MessageId = Annotated[str, Field(description="The message's `id` from read_messages or get_new_messages.")]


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
        description="'inbox' = normal chats; 'requests' = message requests from people you don't follow. "
                    "Ignored when unread_only is true.")] = "inbox",
                 unread_only: Annotated[bool, Field(
                     description="True returns only chats waiting for YOUR reply (their newest message is from someone "
                                 "else), from the inbox and the requests together.")] = False) -> dict:
    """List your DM chats, OR only the ones waiting for your reply: this one tool does both.
    Default: the chats of one folder, newest activity first (about 20), as {"threads": [{thread_fbid, thread_id,
    title, is_group, folder, users, last_activity_ms, last_message}]}.
    With unread_only=true (use it for "who's waiting for me?"): {"awaiting_reply_inbox": n,
    "awaiting_reply_requests": n, "inbox": [{thread_fbid, title, last_activity_ms, snippet}], "requests": [...]}.
    Use a chat's thread_fbid as thread_id in the other message tools."""
    if unread_only:
        return _call("GET", "/unread")
    return _call("GET", "/threads", {"folder": folder})


@mcp.tool(annotations=READ)
def read_messages(thread_id: ThreadId, cursor: Cursor = None) -> dict:
    """Read one chat's messages (about 20 per page). They come oldest first, so the LAST item is the newest message.
    Each message has id, timestamp_ms, sender_username,
    is_from_me, kind (text, image, reel, post, story, link, video, ...), text, and shared media details when it's a
    share. Returns {"messages": [...], "next_cursor"}: pass next_cursor for older messages. Doesn't mark the chat as seen."""
    return _call("GET", f"/threads/{thread_id}/messages", {"cursor": cursor})


@mcp.tool(annotations=WRITE)
def send_message(thread_id: ThreadId,
                 text: Annotated[str | None, Field(
                     description="The message text, 1-4000 characters. Emoji are fine. Omit to send only a photo.")] = None,
                 photo_path: Annotated[str | None, Field(
                     description="Path of a JPEG or PNG file on the machine running this server (~ is expanded) to send "
                                 "as a photo. Omit to send only text.")] = None,
                 reply_to_message_id: Annotated[str | None, Field(
                     description="Optional: the id of a message in this chat to reply to (shown as a quoted reply). "
                                 "Applies to the text.")] = None) -> dict:
    """Send a text message, a photo, or both to a chat as you: this one tool does all three. Give `text`,
    `photo_path`, or both (the photo goes first, then the text). The recipient sees it immediately; there's no draft.
    Returns {"message_id", "timestamp_ms"} for a single send, or {"photo": {...}, "text": {...}} for both; keep
    message_id if you may need to unsend it with delete. To forward an Instagram post or reel use share_post.
    Confirm the wording with the user before sending on their behalf."""
    if not (text and text.strip()) and not photo_path:
        raise RuntimeError("Give text, photo_path, or both.")
    sent = {}
    if photo_path:
        p = _file(photo_path)
        with open(p, "rb") as f:
            sent["photo"] = _call("POST", f"/threads/{thread_id}/photos", files={"file": (p.name, f)})
    if text and text.strip():
        sent["text"] = _call("POST", f"/threads/{thread_id}/messages",
                             json_body={"text": text, "reply_to_message_id": reply_to_message_id})
    return sent if len(sent) == 2 else next(iter(sent.values()))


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
            ge=0)] = None,
        wait_seconds: Annotated[int, Field(
            description="0 (default) answers at once. 1-300 WAITS that long for the NEXT incoming message instead and "
                        "returns it the moment it arrives; minutes and since_ms are then ignored.", ge=0, le=300)] = 0) -> dict:
    """Check for incoming DMs across all chats, OR wait for the next one: this one tool does both.
    Default (wait_seconds=0): returns immediately with the messages from other people in a look-back window. Give
    `minutes`, or `since_ms` to continue from the last message you saw; with neither, the last 60 minutes.
    Returns {"messages": [...], "since_ms"}, oldest first, with the same fields as read_messages plus thread_fbid; an
    empty list means nothing new.
    With wait_seconds=N: blocks on the realtime stream until the next incoming DM (usually delivered within a
    second) and returns {"messages": [message], "timed_out": false}, or {"messages": [], "timed_out": true} if
    nothing came in during that time (tell the person "no new message arrived", not the field name). Your own
    messages are skipped."""
    if wait_seconds:
        return _wait_for_message(wait_seconds)
    return _call("GET", "/updates", {"since_ms": _since_ms(minutes, since_ms)})


def _since_ms(minutes, since_ms, now_ms=None):
    """The cutoff for get_new_messages: an explicit since_ms wins, else `minutes` back from now (default 60)."""
    if since_ms is not None:
        return int(since_ms)
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    return now_ms - max(1, min(int(minutes or 60), 1440)) * 60_000


def _wait_for_message(seconds):
    """Block on the realtime stream until the next incoming DM or until `seconds` have passed."""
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
    editable settings use get_my_account; for their posts, reels or stories use get_user_media. Private accounts show counts but not posts."""
    return _call("GET", f"/users/{username}")


@mcp.tool(annotations=READ)
def get_user_media(username: Username,
                   kind: Annotated[Literal["posts", "reels", "stories"], Field(
                       description="'posts' = everything on the profile grid (photos, carousels, videos, reels); "
                                   "'reels' = only the Reels tab; 'stories' = stories that are live right now.")] = "posts",
                   cursor: Cursor = None,
                   count: Annotated[int, Field(description="Items per page, 1-50 (default 12). Not used for stories.",
                                               ge=1, le=50)] = 12) -> dict:
    """A user's posts, reels OR stories: this one tool does all three, chosen with `kind`. Newest first.
    posts: {"items": [{code, url, kind, taken_at, caption, like_count, comment_count, image_url, video_url,
    carousel, ...}], "next_cursor"}.
    reels: the same shape with play_count.
    stories: {"items": [{pk, kind (photo/video), image_url, video_url, taken_at, expiring_at}]}, empty when none are
    live (they expire after 24 h); no paging.
    One post in detail: get_post. Empty for private accounts you don't follow."""
    if kind == "stories":
        return _call("GET", f"/users/{username}/stories")
    if kind == "reels":
        return _call("GET", f"/users/{username}/reels", {"cursor": cursor, "count": max(1, min(count, 50))})
    return _call("GET", f"/users/{username}/posts", {"cursor": cursor, "count": max(6, min(count, 50))})


@mcp.tool(annotations=READ)
def get_followers(username: Username,
                  which: Annotated[Literal["followers", "following"], Field(
                      description="'followers' = accounts that follow this user; 'following' = accounts this user follows.")] = "followers",
                  search: Annotated[str | None, Field(
                      description="Check ONE account: a username (or part of a name) to look for inside the list. Returns "
                                  "only the matching accounts. Use this for 'does X follow Y?'.")] = None,
                  cursor: Cursor = None,
                  count: Annotated[int, Field(description="Accounts per page. Instagram returns at most 25 whatever you ask.",
                                              ge=1, le=25)] = 25) -> dict:
    """List a user's followers (or the accounts they follow), OR check whether one specific account is among them.
    Returns {"items": [{pk, username, full_name, is_private, is_verified}], "next_cursor"}. Only for public
    accounts or ones you follow.
    To check one account, pass `search` with its username: an exact match in `items` means it IS in the list, an
    empty `items` means it is not. This is reliable for any account.
    Paging the whole list is COMPLETE ONLY FOR YOUR OWN ACCOUNT. For anyone else Instagram reshuffles the list
    between pages: some accounts repeat and others are skipped (expect roughly 80-90% of the real list). So never
    conclude from a paged list of someone else's followers that an account unfollowed them; confirm each suspect
    with `search` first. Totals: get_profile. Your own relationship with one user: get_friendship."""
    return _call("GET", f"/users/{username}/{which}", {"cursor": cursor, "count": max(1, min(count, 25)), "search": search})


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
    reply_count, is_pinned}], "next_cursor"}. A comment's pk is what delete (kind='comment') needs, for your own comments.
    Replies under a comment are not included; reply_count tells how many there are."""
    return _call("GET", f"/media/{shortcode}/comments", {"cursor": cursor, "sort": sort})


@mcp.tool(annotations=READ)
def get_feed(feed: Annotated[Literal["timeline", "reels", "explore"], Field(
                 description="'timeline' = home feed from accounts you follow; 'reels' = the Reels tab; "
                             "'explore' = the Explore page (recommendations).")] = "timeline",
             cursor: Cursor = None) -> dict:
    """What your account sees in the app: the home feed, the Reels tab or the Explore page. Returns
    {"items": [posts with code, kind, caption, user, like_count, image_url, ...], "next_cursor"}. For one person's
    posts use get_user_media; for a topic use get_hashtag."""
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
    """Like OR unlike a post or reel as you: this one tool does both (unlike=true removes your like). The author is
    notified of a like. Liking an already
    liked post changes nothing. Returns {"ok": true}."""
    return _call("DELETE" if unlike else "POST", f"/media/{shortcode}/like")


@mcp.tool(annotations=IDEMPOTENT)
def save_post(shortcode: Shortcode,
              unsave: Annotated[bool, Field(description="True removes it from your saved items instead.")] = False) -> dict:
    """Save OR unsave a post or reel: this one tool does both (unsave=true removes it). Saved items are private
    bookmarks; nobody is notified.
    Returns {"ok": true}."""
    return _call("DELETE" if unsave else "POST", f"/media/{shortcode}/save")


@mcp.tool(annotations=IDEMPOTENT)
def follow_user(username: Username,
                unfollow: Annotated[bool, Field(
                    description="False (default) follows. True UNFOLLOWS, or cancels a follow request that is still pending.")] = False) -> dict:
    """Follow OR unfollow a user as you: this one tool does both. Default follows; pass unfollow=true to stop
    following. For a private account, following sends a follow request. The user is notified of a follow, not of an
    unfollow. Returns {"ok": true, "user_pk"}. Check get_friendship first (already following?) and afterwards
    (following, or a pending request?). Following many accounts quickly gets accounts restricted."""
    return _call("DELETE" if unfollow else "POST", f"/users/{username}/follow")


@mcp.tool(annotations=DESTRUCTIVE)
def block_user(username: Username,
               unblock: Annotated[bool, Field(
                   description="False (default) blocks. True UNBLOCKS: removes your block on this user.")] = False) -> dict:
    """Block OR unblock a user as you: this one tool does both. Default blocks; pass unblock=true to remove a block.
    A blocked user can't find your profile, see your posts or message you, and isn't told. Blocking also ends any
    follow between the two accounts, and unblocking does NOT bring it back, so confirm with the user before
    blocking. Returns {"ok": true, "user_pk", "blocking"}; get_friendship shows the current state."""
    return _call("DELETE" if unblock else "POST", f"/users/{username}/block")


@mcp.tool(annotations=WRITE)
def comment_on_post(shortcode: Shortcode,
                    text: Annotated[str, Field(description="The comment text; @mentions and emoji work.")]) -> dict:
    """Post a public comment as you on a post or reel (the author is notified). Returns {"comment_pk", ...}: keep it
    to delete the comment later with delete (kind='comment'). Confirm the wording with the user first."""
    return _call("POST", f"/media/{shortcode}/comments", json_body={"text": text})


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
def publish(kind: Annotated[Literal["post", "reel", "story"], Field(
                description="'post' = photo post (1 image) or carousel (2-10 images); 'reel' = one MP4 video; "
                            "'story' = one photo that disappears after 24 hours.")],
            files: Annotated[list[str], Field(
                description="Paths of files on this machine. post: 1-10 JPEG or PNG images, carousel in this order. "
                            "reel: exactly one MP4 (H.264 video, AAC audio), 3 seconds to 15 minutes, vertical 9:16 "
                            "fills the screen. story: exactly one JPEG or PNG, portrait 9:16 (1080x1920) fills the "
                            "screen.", min_length=1, max_length=10)],
            caption: Annotated[str, Field(
                description="Caption for a post or reel; hashtags and @mentions work. May be empty. Stories have no "
                            "caption: leave it empty.")] = "") -> dict:
    """Publish a post, a reel OR a story on your profile: this one tool does all three, chosen with `kind`.
    Everything is public at once, so show the user the files and caption and get a clear yes first.
    post: photo or carousel. reel: Instagram picks the cover frame, no music or trimming, and it can take a minute
    or two while the video is processed, so wait for the answer. story: photos only, no stickers or links, gone
    after 24 hours.
    Returns {"code", "url"} (story: {"ok", "media_pk", "code"}); keep the code, it is what delete needs to remove
    the item again."""
    paths = [_file(p) for p in files]
    if kind == "post":
        handles = [open(p, "rb") for p in paths]
        try:
            return _call("POST", "/media", files=[("files", (p.name, h)) for p, h in zip(paths, handles)],
                         data={"caption": caption}, timeout=300)
        finally:
            for h in handles:
                h.close()
    if len(paths) != 1:
        raise RuntimeError(f"A {kind} takes exactly one file.")
    with open(paths[0], "rb") as f:
        if kind == "reel":
            return _call("POST", "/reels", files={"file": (paths[0].name, f)}, data={"caption": caption}, timeout=900)
        if caption.strip():
            raise RuntimeError("Stories have no caption; leave it empty.")
        return _call("POST", "/stories", files={"file": (paths[0].name, f)})


@mcp.tool(annotations=DESTRUCTIVE)
def delete(kind: Annotated[Literal["post", "comment", "message"], Field(
               description="'post' = one of your own posts, reels or stories; 'comment' = one of your comments (or a "
                           "comment on your own post); 'message' = unsend one of your own DMs.")],
           shortcode: Annotated[str | None, Field(
               description="For kind 'post' and 'comment': the post's shortcode (the `code` field in results, or the "
                           "part after /p/ or /reel/ in its URL).")] = None,
           comment_pk: Annotated[str | None, Field(
               description="For kind 'comment' only: the comment's pk, from comment_on_post or get_comments.")] = None,
           thread_id: Annotated[str | None, Field(
               description="For kind 'message' only: the chat's thread_fbid.")] = None,
           message_id: Annotated[str | None, Field(
               description="For kind 'message' only: the message's `id` from read_messages or send_message.")] = None) -> dict:
    """Delete a post, a comment OR a message of yours for good: this one tool does all three, chosen with `kind`.
    PERMANENT in every case and can't be restored through the API, so name the exact item to the user and get a
    clear yes first.
    kind='post' needs shortcode: removes your own post, reel or story with its likes and comments; anyone else's is
    refused.
    kind='comment' needs shortcode and comment_pk.
    kind='message' needs thread_id and message_id: unsends your own DM, so it disappears for everyone in the chat;
    other people's messages can't be unsent.
    Returns {"ok": true, ...}."""
    def need(**values):
        missing = [name for name, value in values.items() if not value]
        if missing:
            raise RuntimeError(f"delete kind='{kind}' needs: {', '.join(missing)}.")
    if kind == "post":
        need(shortcode=shortcode)
        return _call("DELETE", f"/media/{shortcode}")
    if kind == "comment":
        need(shortcode=shortcode, comment_pk=comment_pk)
        return _call("DELETE", f"/media/{shortcode}/comments/{comment_pk}")
    need(thread_id=thread_id, message_id=message_id)
    return _call("DELETE", f"/threads/{thread_id}/messages/{message_id}")


@mcp.tool(annotations=READ)
def get_my_account() -> dict:
    """Your own account's settings as the edit-profile page shows them: pk, username, first_name (display name),
    full_name, biography, external_url, is_private, gender and profile_pic_url. Use it before
    update_profile to see the current values; use get_profile for follower counts."""
    return _call("GET", "/account")


@mcp.tool(annotations=IDEMPOTENT)
def update_profile(biography: Annotated[str | None, Field(description="New bio text (max 150 characters); omit to keep it.")] = None,
                   first_name: Annotated[str | None, Field(description="New display name; omit to keep it.")] = None,
                   photo_path: Annotated[str | None, Field(
                       description="Path of a JPEG or PNG on this machine to use as the new profile photo (centre-cropped "
                                   "to a square); omit to keep the current photo.")] = None) -> dict:
    """Change your bio, display name and/or profile photo: this one tool does all three. Fields you leave out stay
    as they are. Changes are public immediately. The old profile photo isn't kept, so make sure the user has a copy.
    Returns {"ok": true} plus the new values (and "photo" when a photo was set). Tip: read get_my_account first so
    you can restore the old text if asked."""
    if biography is None and first_name is None and not photo_path:
        raise RuntimeError("Give biography, first_name or photo_path.")
    out = {}
    if biography is not None or first_name is not None:
        out = _call("PATCH", "/account", json_body={"biography": biography, "first_name": first_name})
    if photo_path:
        p = _file(photo_path)
        with open(p, "rb") as f:
            out = {**out, "photo": _call("PUT", "/account/photo", files={"file": (p.name, f)})}
    return out


def main():
    mcp.run()


if __name__ == "__main__":
    main()
