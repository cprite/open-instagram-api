"""Example: a traffic-light profile photo. Red while you're busy, yellow in between, green when you're free.

1. Make the three versions from your current photo (or put your own red.jpg / yellow.jpg / green.jpg in traffic_light/):
       python3 examples/traffic_light_pfp.py make my_photo.jpg
2. Edit the schedule in traffic_light.json (created on first run), then run this every few minutes, e.g. with cron:
       */5 * * * * cd /path/to/open-instagram-api && python3 examples/traffic_light_pfp.py >> traffic_light.log 2>&1
   It changes the photo only when the colour should change, so Instagram sees a few changes a day, not one per run.
3. Set a colour by hand at any time (the schedule takes over again at its next switch):
       python3 examples/traffic_light_pfp.py red
"""
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

HOME = Path(__file__).resolve().parent.parent   # repo root
CONFIG = HOME / "traffic_light.json"
STATE = HOME / "traffic_light_state.json"
IMAGES = HOME / "traffic_light"
API = os.environ.get("IGDM_API", "http://127.0.0.1:8765")

DEFAULT_CONFIG = {
    "timezone": "Europe/London",
    # each entry: from this time on, use this colour (until the next entry; wraps past midnight)
    "schedule": [["09:00", "red"], ["17:00", "yellow"], ["20:00", "green"], ["23:00", "red"]],
    "days_off": ["sat", "sun"],       # green all day
}
COLOURS = {"red": (230, 30, 30), "yellow": (240, 200, 20), "green": (40, 200, 70)}


def load_config():
    if not CONFIG.exists():
        CONFIG.write_text(json.dumps(DEFAULT_CONFIG, indent=1))
    return {**DEFAULT_CONFIG, **json.loads(CONFIG.read_text())}


def colour_now(cfg, now):
    if now.strftime("%a").lower() in cfg["days_off"]:
        return "green"
    entries = sorted(cfg["schedule"])
    current = entries[-1][1]          # before the day's first switch, the last colour of the day is still on
    for start, colour in entries:
        if start <= now.strftime("%H:%M"):
            current = colour
    return current


def make(photo):
    """Tint the photo three ways: shadows stay dark, light areas take the colour, so faces stay recognisable."""
    from PIL import Image, ImageOps
    IMAGES.mkdir(exist_ok=True)
    grey = ImageOps.autocontrast(Image.open(photo).convert("L"))
    mid = sorted(grey.getdata())[grey.width * grey.height // 2]       # the photo's typical brightness gets the full colour
    mid = min(max(mid, 40), 215)
    for name, rgb in COLOURS.items():
        ImageOps.colorize(grey, black=(10, 10, 10), mid=rgb, white=(255, 255, 240),
                          blackpoint=0, whitepoint=255, midpoint=mid).save(IMAGES / f"{name}.jpg", quality=95)
        print("wrote", IMAGES / f"{name}.jpg")


def set_photo(colour):
    token = (HOME / "api_token").read_text().strip()
    with open(IMAGES / f"{colour}.jpg", "rb") as f:
        r = requests.put(f"{API}/account/photo", headers={"Authorization": f"Bearer {token}"},
                         files={"file": (f"{colour}.jpg", f, "image/jpeg")}, timeout=180)
    r.raise_for_status()


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "make":
        return make(sys.argv[2])
    cfg = load_config()
    now = datetime.now(ZoneInfo(cfg["timezone"]))
    manual = sys.argv[1] if len(sys.argv) == 2 else None
    if manual and manual not in COLOURS:
        sys.exit(f"usage: {sys.argv[0]} [red|yellow|green | make PHOTO]")
    colour = manual or colour_now(cfg, now)
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    if not manual and state.get("colour") == colour:
        return
    set_photo(colour)
    STATE.write_text(json.dumps({"colour": colour, "at": now.isoformat(timespec="seconds")}))
    print(f"{now:%Y-%m-%d %H:%M} profile photo -> {colour}", flush=True)


if __name__ == "__main__":
    main()
