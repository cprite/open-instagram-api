# Instagram web client: protocol notes

These are observations from the Instagram web client (`www.instagram.com`, web build `1053591692`, November 2026),
captured over the Chrome DevTools Protocol and analysed with [REA](https://github.com/morluto/rea). IDs below are
placeholders.

## 1. The legacy REST API is gone (on web)

| Request | Result with a valid session |
|---|---|
| `GET www.instagram.com/api/v1/direct_v2/inbox/` | `404` HTML page, rendered as logged-out |
| `GET www.instagram.com/api/v1/direct_v2/get_badge_count/` | `404` |
| `GET i.instagram.com/api/v1/direct_v2/inbox/` | `400 {"status":"Prompt has contribution","error_code":4415001}` (mobile clients only) |
| `GET www.instagram.com/api/v1/accounts/edit/web_form_data/` | `200`, so the session itself is fine |

## 2. GraphQL "Slide" messaging

`POST https://www.instagram.com/api/graphql`, `application/x-www-form-urlencoded`. The operations are persisted
queries, selected by `doc_id`.

### Form fields

```
av=<actor id>  __d=www  __user=0  __a=1  __req=<hex counter>  __hs=<haste_session>  dpr=1  __ccg=EXCELLENT
__rev=<server_revision>  __hsi=<hsi>  __comet_req=7  fb_dtsg=<DTSGInitialData token>  jazoest=2<sum of fb_dtsg char codes>
lsd=<LSD token>  __spin_r=<rev>  __spin_b=trunk  __spin_t=<spin_t>  fb_api_caller_class=RelayModern
fb_api_req_friendly_name=<Operation>  server_timestamps=true  variables=<json>  doc_id=<id>
```

All page-scoped values are in the HTML of `/direct/inbox/`:
`"DTSGInitialData",[],{"token":…}`, `"LSD",[],{"token":…}`, `"actorID"`, `"server_revision"`, `"haste_session"`,
`"hsi"` and `"__spin_t"`. Without `__hs`, `__hsi`, `__rev` and `__spin_*`, the server answers
`for (;;);{"error":1357054,…}`.

### Headers

`X-FB-Friendly-Name: <Operation>`, `X-FB-LSD`, `X-CSRFToken: <csrftoken cookie>`, `X-IG-App-ID: 936619743392459`,
`X-ASBD-ID: 359341`, `Origin`/`Referer: https://www.instagram.com/...`, and `Sec-Fetch-*: same-origin/cors/empty`.
REST `/api/v1/...` calls need the same `Sec-Fetch-*` headers: without them `friendships/<pk>/followers/` answers
`200` with an HTML page instead of JSON.

### Discovering doc_ids

Each operation ships as a tiny module in the JS bundles referenced by the inbox HTML:

```js
__d("IGDirectTextSendMutation_instagramRelayOperation",[],(function(a,b,c,d,e,f){e.exports="<doc_id>"}),null);
```

One inbox page references around 456 scripts that define around 334 operations.

### Operations

| Operation | Variables (observed) | Result path |
|---|---|---|
| `PolarisDirectInboxQuery` | `device_id_for_iris_subscription` (web device UUID) + relay provider flags | `data.get_slide_mailbox_for_iris_subscription.threads_by_folder.edges[].node.as_ig_direct_thread` |
| `PolarisDirectMessageRequestQuery` | same, plus `__relay_internal__pv__IGD30DayAgoTimestampMsrelayprovider` and `…IGDOldMessageRequestsSeeAllGKrelayprovider: true` | same; threads have `system_folder: "PENDING"` |
| `IGDThreadDetailQuery` | `{thread_fbid, min_uq_seq_id: null, …InitialMessagePageCount: 20, …StoryReplyGroupingEnabled: false}` (`thread_key` works too) | `data.get_slide_thread_nullable.as_ig_direct_thread` (`slide_messages.edges`, `users`, `viewer`, `thread_id`) |
| `IGDirectTextSendMutation` | `{ig_thread_igid: <thread_fbid>, offline_threading_id, text: {sensitive_string_value}, reply_to_message_id, mentions: [], send_attribution: "igd_web_chat_tab:in_thread", …nulls}` | `data.xig_direct_text_send_with_slide_messaging_response.{message_id, timestamp_ms}` |
| `useIGDMarkThreadAsReadMutation` | `{metadata: {ig_thread_igid: <thread_id>}, data: {item_id: "", message_id}}` | `…item_seen_mutation_with_slide_messaging_response.watermark_timestamp_ms` |
| `useIGDirectAcceptMessageRequestMutation` | `{thread_fbid, ig_inbox_folder: null, offline_threading_id}` | `data.ig_direct_accept_message_request.{system_folder, folder}` |

Notes:
- **IDs.** Threads have three: `thread_fbid` (used by most operations), `thread_key` (the peer's messaging fbid in
  1:1 chats) and `thread_id` (a long `3402823…` legacy id, needed by *mark-seen*).
- **`offline_threading_id`** is the client-generated id: `(epoch_ms << 22) | random_22_bits`.
- **`useIGDSystemFolderUnreadThreadCountQuery`** is misleadingly named. It returned already-read threads, so it isn't
  used for unread state.

### Message content

`slide_messages.edges[].node` has `content_type` and `content.__typename`:

| content_type | `__typename` | Meaning |
|---|---|---|
| `TEXT` | `SlideMessageText` | `text_body` |
| `IMAGES` | `SlideMessageImageContent` | `attachments[].{attachment_cdn_url, preview_cdn_url, preview_width/height}` |
| `MESSAGE_INLINE_SHARE` | `SlideMessageXMAContent` | shared reel/post/story/link: `xma.{target_url, header_title_text (author), preview_image.preview_image_decoration_type}` |

A **reel** is an XMA with `target_url` `instagram.com/reel/<shortcode>/` and `preview_image_decoration_type: "REEL"`.
Posts use `/p/` and stories `/stories/`. Outgoing messages that contain a URL also come back as XMA link shares,
with the text preserved in `text_body`.

## 3. Read-only browsing (profiles, posts, stories, comments, feeds)

Same GraphQL transport. Each web page type uses its own persisted operation; `ops_catalog.json` holds each
operation's doc_id and full variable template (with the `__relay_internal__pv__*` flags the server expects), built
from captures by `tools/build_catalog.py`. Some pages make no XHR at all: their queries are preloaded in the HTML
under `"expectedPreloaders":[{"queryID","variables","queryName"}]`, which the catalog builder also reads.

| Feature | Operation (or REST) | Key variables |
|---|---|---|
| search | `PolarisSearchBoxRefetchableQuery` | `data.query`, `data.context: "blended"`, `data.search_surface: "web_top_search"`, `hasQuery` |
| profile | `PolarisProfilePageContentQuery` | `id` (user pk) |
| posts | `PolarisProfilePostsQuery`, then `PolarisProfilePostsTabContentQuery_connection` | `username`, `data.count` (>= 6), `after` |
| reels tab | `PolarisProfileReelsTabContentQuery` / `…_connection` | `user_id`/`id`, `data.target_user_id`, `after` |
| tagged | `PolarisProfileTaggedTabContentQuery` | `user_id`, `count` |
| highlights | `PolarisProfileStoryHighlightsTrayContentQuery`; items `PolarisStoriesV3HighlightsPageQuery` | `user_id`; `reel_ids: ["highlight:<id>"]` |
| stories | `PolarisStoriesV3ReelPageStandaloneQuery`; tray `PolarisStoriesV3TrayContainerQuery` | `reel_ids_arr: [<user pk>]` |
| post | `PolarisPostRootQuery` (preloaded) | `shortcode` |
| comments | `PolarisPostCommentsContainerQuery` (preloaded), then `PolarisPostCommentsPaginationQuery` | `media_id`, `after`, `sort_order` |
| replies | `PolarisPostChildCommentsQuery` | `parent_comment_id`, `after` |
| reels feed | `PolarisClipsTabDesktopPaginationQuery` | `after` |
| hashtag | `PolarisKeywordSearchExplorePageRelayQuery` | `query: "#tag"` |
| location | `PolarisLocationPageTabContentQuery` (preloaded) / `…_connection` | `location_id`, `tab: ranked\|recent`, `after` |
| likers | `PolarisPostLikedByListDialogQuery` | `media_id`, `show_story_rings`; one page (up to 100), no cursor, no total |
| followers | REST `GET /api/v1/friendships/<pk>/followers/` (`following/`) | `count`, `max_id` |
| home feed | `PolarisFeedTimelineRootV2Query` (preloaded), then `PolarisFeedRootPaginationCachedQuery_subscribe` | `first`, `after`, `variant: home` |
| explore | REST `GET /api/v1/discover/topical_explore/` | `module=explore_popular`, `is_prefetch=false`, `is_nonpersonalized_explore=false`; next page: `max_id` and `session_paging_token`, both = the response's `max_id` |
| notifications | REST `GET /api/v1/news/inbox/` | |

Observations:
- **Gone from web REST:** `users/web_profile_info` (always 429 outside Instagram's own page loads), `users/<pk>/info`,
  `feed/user/<pk>`, `media/<pk>/comments`, `web/search/topsearch`, `feed/timeline/` (302 since 2026-11-21),
  `media/<pk>/likers/` and `discover/web/explore_grid/` (both 404 since 2026-12-24).
- **Username to pk:** the plain-HTTP profile page carries no ids; exact match in search results is reliable (works for
  private accounts too).
- **Follower lists of other people's large accounts** stop after the first page
  (`should_limit_list_of_followers: true`, no `next_max_id`), the same as on instagram.com.
- **Shortcode and media pk** are the same number: base64 over `A-Za-z0-9-_`.

## 4. Writes: actions, publishing, DMs, account

All of these were captured from instagram.com and re-sent from a script; each was verified by reading the result back.

| Feature | Operation (or endpoint) | Key inputs |
|---|---|---|
| like / unlike | `usePolarisLikeMediaXIGLikeMutation` / `…XIGUnlikeMutation` | `input: {actor_id, client_mutation_id, media_id}` |
| save / unsave | `usePolarisSaveMediaSaveMutation` / `…UnsaveMutation` | same `input` shape |
| follow / unfollow | `usePolarisFollowMutation` / `usePolarisUnfollowMutation` | `target_user_id`, `container_module` |
| comment | `PolarisPostCommentInputRevampedMutation` | `data: {comment_text, media_id}`, `root_connections: []` |
| delete comment | `usePolarisPostDeleteCommentMutation` | `input: {actor_id, comment_id, media_id}` |
| photo post | `POST /rupload_igphoto/fb_uploader_<upload_id>` (raw JPEG, `X-Instagram-Rupload-Params`), then REST `POST /api/v1/media/configure/` | `upload_id`, `caption` |
| carousel | one rupload per image, then REST `POST /api/v1/media/configure_sidecar/` (JSON) | `children_metadata: [{upload_id}]` |
| edit caption | REST `POST /api/v1/media/<pk>/edit_media/` (JSON) | `caption_text` |
| DM photo | `POST https://rupload.instagram.com/messenger_image/<uuid>?<page params>`, then `IGDirectMediaSendMutation` | `attachment_fbid`, `thread_id` |
| unsend | `IGDMessageUnsendDialogOffMsysMutation` | `message_id`, `send_data.thread_id` (long thread id) |
| react | `IGDirectReactionSendMutation` | `input: {emoji, message_id, thread_id, reaction_status: created\|deleted}` |
| share reel to chat | `IGDirectReelShareMutation` (only for `product_type == "clips"`) | `ig_media_igid`, `data.thread_id` or `data.recipient_users` |
| share post to chat | `IGDirectMediaShareMutation` (every non-reel post; the reel mutation returns `null` for these) | `data.media_id` (pk), `send_data.thread_id` or `send_data.recipient_users`, `send_data.offline_threading_id` |
| older messages | `IGDMessageListOffMsysQuery` | `id` (thread_fbid), `after` (cursor), `first` |
| edit profile | REST `POST /api/v1/web/accounts/edit/` (form) | `biography`, `first_name`, `username`, `chaining_enabled` |
| private / public | `useSettings2UpdateBooleanStorageMutation` | `storage_id: "account_privacy_setting"`, `value`, `callsite` |
| profile photo | `POST /rupload_igphoto/fb_uploader_<upload_id>` (square JPEG, no `share_type`), then `PolarisUserActionSetProfilePicMutation` | `upload_id`; result `xig_web_set_profile_picture.user` (may still show the old photo) |
| remove profile photo | `PolarisUserActionRemoveProfilePicMutation` | none; result `xig_remove_profile_picture.user` |

REST writes are signed with `fb_dtsg` (the long `NA…:<n>:<ts>` variant from the page HTML) and `jazoest`.

Reading your own profile fields: `GET /api/v1/accounts/edit/web_form_data/` only returns `first_name`,
`chaining_enabled` and `gender` now — `username`, `biography` and `external_url` left it. Those live in the
`PolarisViewer` relay payload embedded in the `www.instagram.com/accounts/edit/` page HTML, which is where
`GET /account` reads them from.

### Deleting a post

`POST /api/v1/web/create/<media pk>_<owner pk>/delete/` deletes one of your own posts, but only in the form the
website's page code uses ("comet" async request): the page tokens go in the form body (`fb_dtsg`, `lsd`, `jazoest`,
`__rev`, `__hsi`, `__spin_*`, `__crn=comet.igweb.PolarisDesktopPostRoute`, …) with the headers `X-FB-LSD`,
`X-ASBD-ID` and `X-IG-D: www`, and **without** `X-CSRFToken`, `X-IG-App-ID` or `X-Requested-With`. Sent with the
classic REST headers the same endpoint answers `{"payload": null}` and nothing happens. The page-state fields
(`__dyn`, `__csr`, `__hblp`, `__hsdp`, `__sjsp`, `__s`) are not needed. The answer is
`for (;;);{"__ar":1,"payload":{"did_delete":true,…}}`. Captured and verified in December 2026.

### Publishing a reel

The website's creation code (`PolarisAPIRuploadVideo`, `polarisVideoMergeUtils`, `polarisConfigureToClipsRetry`) does this:

1. `POST https://i.instagram.com/rupload_igvideo/fb_uploader_<upload_id>` with the raw MP4 and the headers `Offset: 0`,
   `X-Entity-Length`, `X-Entity-Name`, `X-IG-App-ID`, `X-ASBD-ID`, `X-Instagram-AJAX`, `X-Web-Session-ID` and
   `X-Instagram-Rupload-Params`: `client-passthrough`, `is_clips_video`, `for_album`, `is_sidecar`, `media_type: 2`,
   `upload_id`, the video's duration, height and width, `video_edit_params` (crop and trim), `video_format`,
   `video_transform` and `provenance_metadata`. `extract_cover_frame: "1"` lets Instagram pick the cover.
2. `POST /api/v1/media/configure_to_clips/` through the site's cometAsyncFetch wrapper: the ordinary REST headers,
   the page tokens in the form, the same fields as a photo post plus `hide_from_profile_grid`,
   `clips_creation_entry_point: "clips"` and `longform_clip_metadata`, and all of them again as
   `signed_body: "SIGNATURE.<json>"`. The answer is `{"__ar":1,"payload":{…}}`. `payload.statusCode: 202` means the
   video is still being processed; the site repeats the call with a growing pause (up to 20 times) until `payload.media`
   arrives with `product_type: "clips"`.

Sent as a plain REST call without the page tokens and `signed_body`, the same endpoint answers null. Verified in
December 2026.

### Publishing a story

The website's story code (`PolarisAPICreationFinalizeStory`) uploads the photo with the same
`rupload_igphoto/fb_uploader_<upload_id>` call as a post (no `share_type`) and then sends
`POST /api/v1/media/configure_to_story/` with `caption`, `configure_mode=1`, `share_to_facebook`,
`share_to_fb_destination_id`, `share_to_fb_destination_type=USER` and `upload_id`, using the ordinary REST headers.
The answer carries `media` with `product_type: "story"`. A story is deleted with the same call as a post.
(The same module has a second path, `/api/v1/web/create/configure_to_story/` with a `signed_body`, behind a feature
gate; it was not needed.) Verified in December 2026.

### Blocking and unblocking

The website sends `usePolarisBlockManyMutation` (`{"is_auto_block_enabled": null, "surface": null,
"target_user_ids": ["<pk>"]}`) and `usePolarisUnblockMutation` (`{"target_user_id": "<pk>"}`) to
`https://www.instagram.com/graphql/query`, with the usual GraphQL form fields and the header `X-Root-Field-Name`
(`xdt_block_many` / `xdt_unblock`). The answer is `{"data": {"xdt_block_many": [{"id": "<pk>"}]}}`. Posted to
`/api/graphql`, where the read queries go, the same mutations answer null and nothing happens. Verified in
December 2026 by checking `friendship_status.blocking` after each call.

### What a script can't do

Restricting and unrestricting (`usePolarisRestrictMutation`, `usePolarisUnrestrictMutation`) have not been made to
work: from a script they answered null. Deleting a post, publishing a reel and blocking were on this list until
December 2026; each works once the request has the website's own form (see the sections above), so restricting may
only need the same treatment. It has not been retried.

Also unavailable on the web client: editing DMs (the web menu only has Forward / Pin / Unsend), creating
highlights on desktop, and muting chats (done over the Lightspeed WebSocket, which this client doesn't implement).

> **Warning:** don't probe guessed REST write endpoints with web cookies. Calls to mobile-only paths such as
> `restrict_action/...` answered with a redirect to login, and the session was logged out right after, twice.
> Only call endpoints you've seen the website use.

## 5. Realtime: Meta DGW WebSocket gateways

The page opens several gateway sockets:
- `wss://gateway.instagram.com/ws/{lightspeed,realtime,streamcontroller,rpsignaling,mqttbypass}?x-dgw-appid=936619743392459&x-dgw-appversion=0&x-dgw-authtype=6:0&x-dgw-version=5&x-dgw-uuid=<actor id>&x-dgw-tier=prod&x-dgw-deviceid=<device uuid>`
- `wss://edge-chat.instagram.com/chat?sid=…&cid=…` (the legacy MQTT channel)

**New DMs arrive on `lightspeed`** (about 0.3–0.5 s after sending). `igdm/realtime.py` implements it.

### Framing

Every frame is `[type:1][0x00 0x00][len:uint16 LE][0x00][payload:len]`; a WebSocket message can hold several.

| type | meaning |
|---|---|
| `0x0f` | open stream; the server answers `{"code":200}` |
| `0x0d` | data: payload = `[seq][0x80]` + JSON `{"request_id", "payload": base64(protobuf)}` |
| `0x0c` | ack, payload `[seq, 0x00]` (the client acks every data frame) |
| `0x09` / `0x0a` | ping / pong (single byte; the client pings every ~10 s) |

### Subscribing

Connect with the session cookies and `Origin: https://www.instagram.com`, then send one `0x0f` frame with `{}` and
one `0x0d` frame with a sync request:

```json
{"app_id":"936619743392459","device_id":"<device uuid>","request_id":4,"type":2,
 "payload":"{\"database\":223,\"epoch_id\":0,\"failure_count\":0,\"last_applied_cursor\":\"{\\\"seq_id\\\":<seq>}\",
             \"sync_params\":\"{\\\"user_agent\\\":\\\"WMI Web\\\",\\\"snapshot_at_ms\\\":<now>,\\\"prevalidated_graphql_doc_id\\\":\\\"28290309580642466\\\"}\",\"version\":-3}"}
```

The device has to be registered first: run `PolarisDirectInboxQuery` with `device_id_for_iris_subscription` set to
the same device uuid, and use its `iris_inactive_subscription_uq_seq_id` as `<seq>`. Without that the gateway answers
with `MDCoreIrisOverflowDeviceNotFoundException` inside the protobuf payload and sends nothing.

### Events

The base64 payload is protobuf wrapping JSON GraphQL responses: `[{"data":{"slide_delta_processor":[…]}}]`.
A new message is a delta with `__typename: "SlideUQPPNewMessage"` carrying the same message fields as
`IGDThreadDetailQuery` (`message_id`, `text_body`, `sender_fbid`, `thread_fbid`, `content_type`, `timestamp_ms`,
`content` with the reel/post share).

Typing indicator (`mqttbypass`, a `0x0D` frame on topic `/ig_send_message`):

```json
{"action":"indicate_activity","activity_status":1,"client_context":"","thread_id":"<thread_fbid>"}
```

The server acks with `{"action":"item_ack","status":"ok",…}` on `/ig_send_message_response`.
