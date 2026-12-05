"""Phase E: your own account — read the profile form, edit profile fields, switch private/public.

Captured from instagram.com settings:
  read:     GET  /accounts/edit/  (HTML; profile fields live in the embedded PolarisViewer payload)
            GET  /api/v1/accounts/edit/web_form_data/  (first_name, chaining_enabled, gender)
  edit:     POST /api/v1/web/accounts/edit/  (form: biography, first_name, username, chaining_enabled)
  private:  useSettings2UpdateBooleanStorageMutation {storage_id: "account_privacy_setting", value, callsite}
  photo:    POST /rupload_igphoto/fb_uploader_<id> (square JPEG)  ->  PolarisUserActionSetProfilePicMutation {upload_id}
  no photo: PolarisUserActionRemoveProfilePicMutation {}
"""
from __future__ import annotations

import io
import json
import re
import time
from pathlib import Path

from .client import IGError, SessionExpired

EDITABLE = ("biography", "first_name", "username")
PHOTO_MAX = 1080   # the website crops to a square and uploads 1080x1080


def _square_jpeg(path: Path) -> tuple[bytes, int]:
    """Centre-crop to a square and scale down to PHOTO_MAX, like the website's photo picker does."""
    from PIL import Image, UnidentifiedImageError
    try:
        im = Image.open(path)
    except UnidentifiedImageError:
        raise IGError("not an image (use JPEG, PNG or WEBP)", 400)
    with im:
        im = im.convert("RGB")
        side = min(im.size)
        left, top = (im.width - side) // 2, (im.height - side) // 2
        im = im.crop((left, top, left + side, top + side))
        if side > PHOTO_MAX:
            im = im.resize((PHOTO_MAX, PHOTO_MAX), Image.LANCZOS)
            side = PHOTO_MAX
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=92)
        return buf.getvalue(), side

# IG moved username/biography/external_url/full_name out of web_form_data and into the PolarisViewer
# relay payload embedded in the /accounts/edit/ HTML. web_form_data now only carries first_name,
# chaining_enabled and gender.
_VIEWER_RX = re.compile(r'"PolarisViewer",\[\],')


class AccountMixin:
    def _edit_viewer(self) -> dict:
        """Profile fields (username, biography, full_name, external_url, is_private, ...) scraped from
        the PolarisViewer payload embedded in the /accounts/edit/ page HTML."""
        r = self.s.get("https://www.instagram.com/accounts/edit/", timeout=30)
        if r.status_code != 200 or "/accounts/login" in r.url:
            raise SessionExpired(f"accounts/edit page: HTTP {r.status_code} {r.url}")
        m = _VIEWER_RX.search(r.text)
        if not m:
            raise IGError("could not find profile data in accounts/edit page (IG web changed?)")
        try:
            obj, _ = json.JSONDecoder().raw_decode(r.text[m.end():])
        except ValueError as e:
            raise IGError(f"could not parse profile data from accounts/edit page: {e}")
        return (obj.get("data") or {}) if isinstance(obj, dict) else {}

    def account(self):
        v = self._edit_viewer()
        f = (self.rest("GET", "accounts/edit/web_form_data/").get("form_data")) or {}
        out = {
            "username": v.get("username"),
            "first_name": f.get("first_name"),
            "full_name": v.get("full_name"),
            "biography": v.get("biography"),
            "external_url": v.get("external_url"),
            "is_private": v.get("is_private"),
            "chaining_enabled": f.get("chaining_enabled"),
            "gender": f.get("gender"),
            "profile_pic_url": v.get("profile_pic_url"),
            "pk": v.get("id"),
            "fbid": v.get("fbid"),
        }
        return {k: val for k, val in out.items() if val is not None}

    def edit_profile(self, biography: str | None = None, first_name: str | None = None, username: str | None = None):
        v = self._edit_viewer()
        f = (self.rest("GET", "accounts/edit/web_form_data/").get("form_data")) or {}
        new = {"biography": v.get("biography") or "",
               "first_name": f.get("first_name") or v.get("full_name") or "",
               "username": v.get("username") or ""}
        for k, val in (("biography", biography), ("first_name", first_name), ("username", username)):
            if val is not None:
                new[k] = val
        if f.get("chaining_enabled", True):
            new["chaining_enabled"] = "on"
        j = self.rest("POST", "web/accounts/edit/", data=new, write=True)
        if j.get("status") not in (None, "ok"):
            raise IGError("profile edit failed", 502, j)
        return {"ok": True, **{k: new[k] for k in EDITABLE}}

    def set_private(self, private: bool):
        d = self.op("useSettings2UpdateBooleanStorageMutation", {"storage_id": "account_privacy_setting",
                                                                 "value": bool(private),
                                                                 "callsite": "igs2.account_privacy"}, write=True)
        r = d.get("xdt_api__v1__settings__set_bool") or {}
        if r.get("error_name_value"):
            raise IGError(f"privacy change refused: {r.get('fallback_message') or r['error_name_value']}", 409, r)
        return {"ok": True, "private": r.get("value")}

    def set_profile_pic(self, path: str):
        blob, side = _square_jpeg(Path(path))
        uid = str(int(time.time() * 1000))
        self.rupload("igphoto", uid, blob, {"media_type": 1, "upload_id": uid, "upload_media_height": side,
                                            "upload_media_width": side,
                                            "provenance_metadata": json.dumps({"origin": ["EXTERNAL"]}, separators=(",", ":"))},
                     "image/jpeg")
        d = self.op("PolarisUserActionSetProfilePicMutation", {"upload_id": uid}, write=True)
        return self._pic_result(d)

    def remove_profile_pic(self):
        d = self.op("PolarisUserActionRemoveProfilePicMutation", {}, write=True)
        return self._pic_result(d)

    @staticmethod
    def _pic_result(d: dict):
        """Instagram answers with {"xig_web_set_profile_picture"|"xig_remove_profile_picture": {"user": {...}}}.
        The user object there can still show the previous photo, so only acceptance is reported; read the new
        photo URL from GET /account."""
        r = next((v for v in (d or {}).values() if isinstance(v, dict)), None)
        if not (r or {}).get("user"):
            raise IGError("profile photo change was not accepted", 502, d)
        return {"ok": True}
