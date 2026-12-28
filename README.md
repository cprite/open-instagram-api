# Open Instagram API

### The Instagram API that works without a Business account.

Most Instagram APIs, including Meta's own, need a Business or Creator account, a Facebook Page and a reviewed Meta
app. This one works with your **personal** account: log in on instagram.com, export the cookies, and the API can do
what you can do on the website. It's self-hosted, free, and reverse-engineered from the Instagram website.

**Quick links:** [Why not the official API?](#why-not-the-official-api) · [Setup](#setup) · [Endpoints](#endpoints) · [Realtime](#realtime) · [Staying up to date](#staying-up-to-date) · [AI agents](#use-it-from-an-ai-agent) · [MCP server](#mcp-server) · [Examples](#examples) · [License](#license)

## Why not the official API?

Meta's official Instagram API only works for Professional (Business or Creator) accounts. It needs a registered
Meta app, and App Review before the app can use most permissions. Even then, it mostly covers your own account's
posts and the messages your business receives.

| | Official Instagram API | Open Instagram API |
|---|---|---|
| Account type | Business or Creator only | any account, including personal |
| Setup | Meta developer app, Facebook Page or Instagram login, App Review | export cookies, run `server.py` |
| Your DMs | only business inboxes | yes, with realtime (~0.5 s) |
| Other people's profiles and posts | basic data of other Business/Creator accounts only | any public account, plus stories, likers and (partial) followers |
| Like, follow, save, block | no | yes |
| Comment | on your own posts | on any post you can see |
| Publish | photos, carousels, reels and stories, after App Review | photos, carousels, reels and photo stories; delete them again |
| Cost | free, but tied to Meta's review rules | free, self-hosted, MIT |

The trade-off: it's unofficial and uses your account's web session, so Instagram can change or block it at any time
(see [Staying up to date](#staying-up-to-date)).

> Unofficial and not affiliated with Instagram or Meta. Automating an account can get it restricted, so try it on a test account first.

<sub>[↑ Back to top](#open-instagram-api)</sub>

## Setup

1. Export your instagram.com cookies to `cookies.json` (export while logged in; keep that browser logged in).
   Check the file with `python3 check_cookies.py cookies.json`.
2. Install and run:

```bash
pip install -r requirements.txt
python3 server.py
```

The API runs at `http://127.0.0.1:8765`. Send the token from `api_token` as `Authorization: Bearer <token>`.

The scripts in `tools/` (for capturing new requests from the website) also need `pip install -r requirements-tools.txt`.

<sub>[↑ Back to top](#open-instagram-api)</sub>

## Endpoints

```
Messages
GET    /threads                              list chats (?folder=requests for message requests)
GET    /threads/{id}/messages                read messages (?cursor= for older ones)
POST   /threads/{id}/messages                send {"text": "hi"}
POST   /threads/{id}/photos                  send a photo (multipart: file)
DELETE /threads/{id}/messages/{mid}          unsend
POST   /threads/{id}/messages/{mid}/reactions   react {"emoji": "❤"}   (DELETE to remove)
POST   /threads/{id}/seen                    mark as seen
POST   /threads/{id}/accept                  accept a message request
GET    /updates?since_ms=0                   new incoming messages

Browsing
GET    /search?q=nasa                        users, hashtags, places
GET    /users/{username}                     profile
GET    /users/{username}/posts               posts (?cursor= for the next page)
GET    /users/{username}/reels               reels
GET    /users/{username}/tagged              tagged posts
GET    /users/{username}/stories             live stories
GET    /users/{username}/highlights          highlights   ->  GET /highlights/{id}
GET    /users/{username}/followers           followers (also /following); complete only for your own account, see Limitation below
GET    /users/{username}/friendship          follow status
GET    /media/{shortcode}                    post or reel
GET    /media/{shortcode}/comments           comments     ->  GET /comments/{pk}/replies
GET    /media/{shortcode}/likers             likers
GET    /feed/timeline                        home feed (also /feed/reels, /feed/explore)
GET    /stories/tray                         stories from people you follow
GET    /tags/{tag}                           hashtag posts
GET    /locations/{id}                       location posts
GET    /notifications                        activity
GET    /saved                                saved collections
GET    /saved/{collection_id}                posts in one saved collection

Actions
POST   /media/{shortcode}/like               like (DELETE to unlike)
POST   /media/{shortcode}/save               save (DELETE to unsave)
POST   /users/{username}/follow              follow (DELETE to unfollow)
POST   /users/{username}/block               block (DELETE to unblock)
POST   /media/{shortcode}/comments           comment {"text": "nice"}
DELETE /media/{shortcode}/comments/{pk}      delete a comment
POST   /media/{shortcode}/share              send a post/reel to a chat {"thread_id": "..."} or {"users": ["name"]}

Publishing and account
POST   /media                                post 1 image, or 2-10 as a carousel (multipart: files, caption)
PATCH  /media/{shortcode}                    edit caption {"caption": "..."}
DELETE /media/{shortcode}                    delete your own post, reel or story (permanent)
POST   /stories                              publish one photo as a story (multipart: file)
POST   /reels                                publish one MP4 as a reel (multipart: file, caption)
GET    /account                              your profile settings
PATCH  /account                              edit {"biography", "first_name", "username"}
PUT    /account/privacy                      {"private": true}
PUT    /account/photo                        set the profile photo (multipart: file; cropped to a square)
DELETE /account/photo                        remove it
```

Add `?raw=1` to read endpoints to get Instagram's response untouched.

<sub>[↑ Back to top](#open-instagram-api)</sub>

## Realtime

```
GET    /events                               live DM events (Server-Sent Events), new messages in ~0.5 s
GET    /events/status                        connected / disconnected
```

```bash
curl -N -H "Authorization: Bearer $TOKEN" localhost:8765/events
data: {"type": "message", "message": {"id": "...", "kind": "reel", "text": null, "thread_fbid": "...", ...}}
```

The server holds one connection to Instagram's own realtime gateway (the WebSocket instagram.com listens on)
and reconnects by itself.

**Not supported:** restricting, video stories, highlights, and editing or muting messages. Instagram only
accepts these from its own website code or app, not from a script. See [docs/PROTOCOL.md](docs/PROTOCOL.md).

**Limitation: other people's follower lists are incomplete.** A complete list of followers or following is only
available for the account you are logged in as. For anyone else's account, Instagram re-orders the list on every
request and hands out pages by position, so entries move between pages while you read: some accounts come back
twice and others never appear. In a test on an account with 220 followers, paging to the end from another account
returned about 180 to 200 of them, while the owner's own session returned all 220. This is how instagram.com itself
behaves (the site hides the repeats); it is not something the API can correct. So don't use someone else's list to
decide who unfollowed them: an account missing from the list may simply have been skipped. Pages hold at most 25
entries whatever `count` you ask for.

Checking **one specific account** is reliable, for any public account: `GET /users/{username}/followers?search=<name>`
(the search box of Instagram's follower dialog) returns that account if it is in the list and nothing if it is not.

<sub>[↑ Back to top](#open-instagram-api)</sub>

## Staying up to date

Instagram changes its website often, and that can break endpoints. A health check runs every endpoint against a
test account each day; when something breaks, a fix is made and pushed here, usually the same day. If an endpoint
starts failing, pull the latest version (`git pull`) and restart the server.

<sub>[↑ Back to top](#open-instagram-api)</sub>

## Use it from an AI agent

The repository ships a skill that teaches Claude Code, OpenClaw and other agents how to use this API
([skills/open-instagram-api/SKILL.md](skills/open-instagram-api/SKILL.md)).

```bash
/plugin install open-instagram-api --marketplace cprite/open-instagram-api   # Claude Code
openclaw skills install @cprite/open-instagram-api                           # OpenClaw (ClawHub)
npx skills add cprite/open-instagram-api                                     # any agent (skills.sh)
```

### MCP server

27 tools for MCP apps (Claude Desktop, Claude Code, Cursor and others): chats and messages, waiting for new DMs in
realtime, profiles, posts, comments, likes, follows, blocking, sharing, and publishing photos, carousels, reels and
stories (and deleting them). Tools that can't be undone are marked as destructive, so the app asks before using them.

The tool list is kept short on purpose: related jobs share one tool, chosen with a parameter.

| Tool | What it covers | How to choose |
|---|---|---|
| `publish` | photo post, carousel, reel, story | `kind`: `post`, `reel` or `story` |
| `delete` | your post/reel/story, your comment, your DM (unsend) | `kind`: `post`, `comment` or `message` |
| `get_user_media` | a user's posts, reels or live stories | `kind`: `posts`, `reels` or `stories` |
| `send_message` | text, photo, or both | `text` and/or `photo_path` |
| `list_threads` | all chats, or only those waiting for your reply | `unread_only=true` |
| `get_new_messages` | check for new DMs, or wait for the next one | `wait_seconds` (0 = check now) |
| `update_profile` | bio, display name, profile photo | `biography`, `first_name`, `photo_path` |
| `follow_user` | follow, unfollow | `unfollow=true` |
| `block_user` | block, unblock | `unblock=true` |
| `like_post` | like, unlike | `unlike=true` |
| `save_post` | save, unsave | `unsave=true` |
| `react_to_message` | add or remove a reaction | `remove=true` |

Two commands, nothing to clone (needs [uv](https://docs.astral.sh/uv/); the package is
[on PyPI](https://pypi.org/project/open-instagram-api/)):

```bash
# 1. store your instagram.com cookies (a JSON export or cookies.txt); prints which account they log in as
uvx open-instagram-api import-cookies ~/Downloads/cookies.json

# 2. add it to Claude Code
claude mcp add instagram -- uvx open-instagram-api mcp
```

For Claude Desktop, Cursor and other apps, add this to the MCP config:

```json
{"mcpServers": {"instagram": {"command": "uvx", "args": ["open-instagram-api", "mcp"]}}}
```

`pip install open-instagram-api` works too and gives the same `open-instagram-api` command.

The MCP server starts the HTTP API by itself on first use and stops it when it exits. Your cookies, token and state
are kept in `~/.open-instagram-api` (or `IGDM_HOME`). `open-instagram-api` on its own runs just the HTTP API.

From a git checkout it works as before: run `python3 server.py`, then point the app at
`python3 /path/to/open-instagram-api/mcp_server.py` (`pip install -r requirements-mcp.txt` first).
`IGDM_API` and `IGDM_TOKEN` override the address and token; `IGDM_AUTOSTART=0` turns off starting the API.

[![Open Instagram API MCP server – quality and maintenance score on Glama](https://glama.ai/mcp/servers/cprite/open-instagram-api/badges/card.svg)](https://glama.ai/mcp/servers/cprite/open-instagram-api)

The server is also listed on [Glama](https://glama.ai/mcp/servers/cprite/open-instagram-api), where you can browse its tools,
see its quality score and try it in the [MCP Inspector](https://glama.ai/mcp/inspector) before installing.

<sub>[↑ Back to top](#open-instagram-api)</sub>

## Examples

- `examples/reel_autoreply.py` auto-replies to reels while you're busy, about a second after they arrive.
- `examples/gpt_command.py`: write `/gpt <question>` in any chat and a short answer from [Codex](https://github.com/openai/codex) appears there. It sees the recent chat and searches the web when needed.
- `examples/remind_command.py`: write `/remind Artem about his flight in 2 hours` in any chat and the reminder is posted into that chat when it's due. `/reminders` lists them, `/remind cancel` drops one. Codex reads the words, the time maths is done in code, and reminders survive restarts.
- `examples/auto_chat.py`: write `/start-auto` in a chat and Codex keeps talking to that friend in your voice while you're away. It learns your style from your last 50 messages to them, replies in short bursts with a typing delay, reacts with emoji when it fits, and never commits you to plans or money. `/stop-auto`, or writing in the chat yourself, stops it.
- `examples/traffic_light_pfp.py` turns your profile photo red while you're busy, yellow in between and green when you're free, on a schedule. It can make the three colour versions from your current photo.
- `examples/saved_to_research.py`: save a post to a collection (say "Research") and get a short report on it: what it is, sources, whether it's worth your time. It exports the caption, video and slides, transcribes the speech, has an agent (Claude Code by default) research it and posts the answer to a Discord forum thread.

<sub>[↑ Back to top](#open-instagram-api)</sub>

## License

MIT

<sub>[↑ Back to top](#open-instagram-api)</sub>
