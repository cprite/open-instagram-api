"""Phase D: publishing — photo posts, carousels, caption edits, comments.

Not offered (Instagram ignores them from scripts — they return null / "payload": null and do nothing): publishing
reels (configure_to_clips) and deleting posts (web/create/<id>/delete/). Like block/restrict, these comet-envelope
endpoints are only honoured from instagram.com's own page JavaScript.

Flow captured from instagram.com's "New post" dialog:
  photo:    POST /rupload_igphoto/fb_uploader_<id> (raw JPEG)  ->  POST /api/v1/media/configure/
  carousel: one rupload_igphoto per item (no share_type)      ->  POST /api/v1/media/configure_sidecar/ (JSON)
  edit:     POST /api/v1/media/<pk>/edit_media/ (JSON caption_text)
  comment:  PolarisPostCommentInputRevampedMutation;  delete: usePolarisPostDeleteCommentMutation
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from .client import IGError
from .read import media as norm_media, pk_to_shortcode
from .social import _media_pk

PROVENANCE = json.dumps({"origin": ["EXTERNAL"]}, separators=(",", ":"))


def _upload_id() -> str:
    return str(int(time.time() * 1000))


def _image_size(path: Path):
    from PIL import Image, UnidentifiedImageError
    try:
        with Image.open(path) as im:
            return im.size
    except UnidentifiedImageError:
        raise IGError(f"{Path(path).name} is not an image this API can read (JPEG, PNG or WEBP)", 400)


def mp4_info(data: bytes) -> dict:
    """Width, height and duration (ms) of an MP4/MOV file, read from its header boxes (moov/mvhd and the video
    track's tkhd). No external tools needed."""
    import struct

    def boxes(buf, start, end):
        i = start
        while i + 8 <= end:
            size, kind = struct.unpack(">I4s", buf[i:i + 8])
            head = 8
            if size == 1:
                size, head = struct.unpack(">Q", buf[i + 8:i + 16])[0], 16
            elif size == 0:
                size = end - i
            if size < head:
                return
            yield kind, i + head, i + size
            i += size

    duration_ms, width, height = 0, 0, 0
    for kind, a, b in boxes(data, 0, len(data)):
        if kind != b"moov":
            continue
        for k2, a2, b2 in boxes(data, a, b):
            if k2 == b"mvhd":
                v = data[a2]
                timescale, duration = struct.unpack(">IQ" if v == 1 else ">II", data[a2 + (20 if v == 1 else 12):a2 + (32 if v == 1 else 20)])
                duration_ms = int(duration * 1000 / timescale) if timescale else 0
            elif k2 == b"trak":
                for k3, a3, b3 in boxes(data, a2, b2):
                    if k3 == b"tkhd":
                        w, h = struct.unpack(">II", data[b3 - 8:b3])
                        if w >> 16 and h >> 16:
                            width, height = w >> 16, h >> 16
    if not (duration_ms and width and height):
        raise IGError("could not read the video's size and length; give an MP4 (H.264 video, AAC audio)", 400)
    return {"width": width, "height": height, "duration_ms": duration_ms}


def _as_jpeg(path: Path) -> bytes:
    """Instagram's web uploader sends JPEG; convert anything else (PNG, WEBP…)."""
    from PIL import Image
    import io
    if path.suffix.lower() in (".jpg", ".jpeg"):
        return path.read_bytes()
    with Image.open(path) as im:
        buf = io.BytesIO()
        im.convert("RGB").save(buf, "JPEG", quality=92)
        return buf.getvalue()



class PublishMixin:
    def _upload_photo(self, path: Path, upload_id: str, extra: dict | None = None):
        w, h = _image_size(path)
        params = {"media_type": 1, "upload_id": upload_id, "upload_media_height": h, "upload_media_width": w,
                  "provenance_metadata": PROVENANCE, **(extra or {})}
        return self.rupload("igphoto", upload_id, _as_jpeg(path), params, "image/jpeg")

    def post_photo(self, path: str, caption: str = ""):
        p = Path(path)
        uid = _upload_id()
        self._upload_photo(p, uid, {"share_type": "feed"})
        j = self.rest("POST", "media/configure/", data={
            "archive_only": "false", "caption": caption, "clips_share_preview_to_feed": "1", "disable_comments": "0",
            "disable_oa_reuse": "false", "like_and_view_counts_disabled": "0", "media_share_flow": "creation_flow",
            "source_type": "library", "upload_id": uid, "video_subtitles_enabled": "0"}, write=True)
        return self._posted(j)

    def post_story(self, path: str):
        """Publish a photo as a story (visible for 24 hours). Same upload as a post, then the website's
        configure_to_story call. Returns the story's pk and code; delete_post(code) removes it early."""
        uid = _upload_id()
        self._upload_photo(Path(path), uid)
        j = self.rest("POST", "media/configure_to_story/", data={
            "caption": "", "configure_mode": "1", "share_to_facebook": "", "share_to_fb_destination_id": "",
            "share_to_fb_destination_type": "USER", "upload_id": uid}, write=True)
        m = j.get("media") or {}
        if not m.get("pk"):
            raise IGError("story publish returned no media", 502, j)
        return {"ok": True, "media_pk": str(m["pk"]), "code": m.get("code"), "product_type": m.get("product_type"),
                "expires_in_hours": 24}

    def post_reel(self, path: str, caption: str = ""):
        """Publish an MP4 as a reel. Upload to i.instagram.com/rupload_igvideo (Instagram picks the cover frame),
        then configure_to_clips, repeated while Instagram answers 202 "still processing"."""
        import random
        import string
        from .client import APP_ID, ASBD_ID
        blob = Path(path).read_bytes()
        info = mp4_info(blob)
        if not 3_000 <= info["duration_ms"] <= 15 * 60_000:
            raise IGError("a reel must be between 3 seconds and 15 minutes long", 400)
        self.bootstrap()
        uid, name = _upload_id(), None
        name = f"fb_uploader_{uid}"
        params = {"client-passthrough": "1", "is_clips_video": "1", "extract_cover_frame": "1", "for_album": False,
                  "is_sidecar": "0", "media_type": 2, "upload_id": uid, "upload_media_duration_ms": info["duration_ms"],
                  "upload_media_height": info["height"], "upload_media_width": info["width"],
                  "video_edit_params": {"crop_height": info["height"], "crop_width": info["width"], "crop_x1": 0,
                                        "crop_y1": 0, "mute": False, "trim_end": info["duration_ms"] / 1000,
                                        "trim_start": 0},
                  "video_format": "video/mp4", "video_transform": None, "provenance_metadata": PROVENANCE}
        session_id = ":" + ":".join("".join(random.choices(string.ascii_lowercase + string.digits, k=6)) for _ in range(2))
        headers = {"Offset": "0", "X-Entity-Length": str(len(blob)), "X-Entity-Name": name,
                   "X-Instagram-Rupload-Params": json.dumps(params, separators=(",", ":")), "X-IG-App-ID": APP_ID,
                   "X-ASBD-ID": ASBD_ID, "X-Instagram-AJAX": str(self.tokens.get("rev") or ""),
                   "X-Web-Session-ID": session_id, "X-IG-Max-Touch-Points": "0",
                   "Origin": "https://www.instagram.com", "Referer": "https://www.instagram.com/"}
        with self.lock:
            r = self.s.post(f"https://i.instagram.com/rupload_igvideo/{name}", data=blob, headers=headers, timeout=600)
        try:
            up = r.json()
        except ValueError:
            raise IGError(f"video upload HTTP {r.status_code}", 502, r.text[:200])
        if up.get("status") != "ok":
            raise IGError("video upload failed", 502, up)
        body = {"archive_only": "false", "caption": caption, "clips_share_preview_to_feed": "1", "disable_comments": "0",
                "disable_oa_reuse": "false", "like_and_view_counts_disabled": "0", "media_share_flow": "creation_flow",
                "source_type": "library", "upload_id": uid, "video_subtitles_enabled": "0",
                "hide_from_profile_grid": "0", "clips_creation_entry_point": "clips", "longform_clip_metadata": "{}"}
        payload = {}
        for attempt in range(20):                      # the website retries up to 20 times while the video is processed
            payload, _ = self.comet_api_post("media/configure_to_clips/", body)
            if payload.get("statusCode") != 202:
                break
            time.sleep(min(3 * 2 ** attempt, 64))
        m = payload.get("media") or {}
        if not m.get("pk"):
            raise IGError("reel publish returned no media (still processing or refused)", 502, payload)
        return {"code": m.get("code"), "pk": str(m["pk"]), "id": m.get("id"), "product_type": m.get("product_type"),
                "url": f"https://www.instagram.com/reel/{m.get('code')}/"}

    def post_carousel(self, paths: list[str], caption: str = ""):
        if not 2 <= len(paths) <= 10:
            raise IGError("a carousel needs 2-10 images", 400)
        children = []
        for p in paths:
            uid = _upload_id()
            self._upload_photo(Path(p), uid)
            children.append({"upload_id": uid})
            time.sleep(0.05)   # distinct millisecond upload ids
        j = self.rest("POST", "media/configure_sidecar/", json_body={
            "archive_only": False, "caption": caption, "children_metadata": children, "client_sidecar_id": _upload_id(),
            "disable_comments": "0", "like_and_view_counts_disabled": 0, "media_share_flow": "creation_flow",
            "source_type": "library"}, write=True)
        return self._posted(j)

    @staticmethod
    def _posted(j: dict):
        m = j.get("media") or {}
        if not m.get("pk") and not m.get("id"):
            raise IGError("publish returned no media", 502, j)
        pk = str(m.get("pk") or m.get("id")).split("_")[0]
        out = norm_media(m) if m.get("code") else {"pk": pk, "code": pk_to_shortcode(pk)}
        out["code"] = out.get("code") or pk_to_shortcode(pk)
        out["url"] = out.get("url") or f"https://www.instagram.com/p/{out['code']}/"
        return out

    def delete_post(self, code: str):
        """Delete one of your own posts or reels for good (the website's "Delete" menu item)."""
        info = self.media_info(code)                          # 404 when the post does not exist
        pk = _media_pk(code)
        me = self.s.cookies.get("ds_user_id", domain=".instagram.com")
        author = info.get("user") or {}
        owner = str(author.get("pk") or author.get("id") or "")
        if owner and me and owner != str(me):
            raise IGError("you can only delete your own posts", 403)
        shortcode = info.get("code") or code
        r = self.comet_post(f"web/create/{pk}_{me}/delete/", "comet.igweb.PolarisDesktopPostRoute",
                            f"https://www.instagram.com/p/{shortcode}/")
        if not r.get("did_delete"):
            raise IGError("Instagram did not confirm the deletion", 502, r)
        return {"ok": True, "deleted": True, "code": shortcode, "media_pk": pk}

    def edit_caption(self, code: str, caption: str):
        pk = _media_pk(code)
        self.rest("POST", f"media/{pk}/edit_media/", json_body={
            "caption_text": caption, "coauthor_invites": json.dumps({"added": [], "in": [], "removed": []}),
            "usertags": json.dumps({"added": [], "in": [], "removed": []})}, write=True)
        return {"ok": True, "media_pk": pk}

    def comment(self, code: str, text: str):
        pk = _media_pk(code)
        d = self.op("PolarisPostCommentInputRevampedMutation", {"data": {"comment_text": text, "media_id": pk},
                                                                "root_connections": []}, write=True)
        node = next(iter(d.values()), {}) if isinstance(d, dict) else {}
        c = (node or {}).get("comment") or node or {}
        return {"ok": True, "media_pk": pk, "comment_pk": str(c.get("pk") or c.get("id") or "") or None, "result": node}

    def delete_comment(self, code: str, comment_pk: str):
        pk = _media_pk(code)
        d = self.op("usePolarisPostDeleteCommentMutation", {"input": {
            "actor_id": self.tokens.get("av"), "client_mutation_id": "1", "comment_id": str(comment_pk), "media_id": pk}},
            write=True)
        return {"ok": True, "media_pk": pk, "comment_pk": str(comment_pk), "result": next(iter(d.values()), None)}
