"""Example bot: save a post to a collection, get a short research report about it.

You save something interesting (a reel about a tool, a repo, a technique…) into one of your saved collections and
forget about it. This bot watches that collection. When a post is added it:
  1. exports the caption, the video/photos/carousel slides and a few video frames into a temporary folder, and
     transcribes the speech if you give it a whisper.cpp server (WHISPER_URL, its /inference endpoint);
  2. runs your research command with a brief on stdin, inside that folder, so the agent can open the files
     (default: `claude -p`, Claude Code's non-interactive mode, which can search the web);
  3. posts the command's answer to a Discord webhook (a forum channel's webhook opens one thread per post),
     or prints it;
  4. deletes the folder: nothing from the post stays on disk.

Instagram has no realtime event for saves, so the collection is polled: every 30–90 s (random), and every
13–17 min during quiet hours. Saving a post that's already in the collection moves it to the top; that counts
as a new save too, unless it was already researched.

  python examples/saved_to_research.py --collection Research
  python examples/saved_to_research.py --collection IT --webhook https://discord.com/api/webhooks/… \
      --command "claude -p --allowedTools WebSearch,WebFetch,Read"

The first run marks what's already in the collection as seen (--backfill N researches the newest N instead).
"""
import argparse
import json
import os
import random
import re
import shlex
import shutil
import subprocess
import tempfile
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

HOME = Path(__file__).resolve().parent.parent   # repo root
STATE = HOME / "saved_research_state.json"
API = os.environ.get("IGDM_API", "http://127.0.0.1:8765")
TOKEN = (HOME / "api_token").read_text().strip()
H = {"Authorization": f"Bearer {TOKEN}"}

BRIEF = """I saved this Instagram {kind} because it looked interesting. Find out what's behind it.

Post: {url}
Author: @{author}

Caption:
{caption}

Speech in the video (automatic transcript, may have mistakes):
{transcript}

The post's files are in the current folder: {files}
Look at the images: slides and video frames often carry the real content (text, code, screenshots).

Work out what it is really about (a tool, a repo, a technique, a product, an idea), find the primary sources
(official repo, docs, site, paper; check them, don't guess URLs) and say whether it's worth my time.
Answer in under 1800 characters, Markdown, no preamble:
**<one line: what it is>**
**What it is** 2–3 sentences.
**Sources** 2–5 links, one per line.
**How I could use it** 1–3 bullets.
**Verdict** try now / bookmark / skip, and why."""


def log(*a):
    print(datetime.now().strftime("%F %T"), *a, flush=True)


def api(path, **params):
    r = requests.get(API + path, params=params, headers=H, timeout=60)
    r.raise_for_status()
    return r.json()


def load_state():
    try:
        return json.loads(STATE.read_text())
    except (FileNotFoundError, ValueError):
        return {}


def save_state(st):
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1))
    tmp.replace(STATE)


# ---------- export ----------
def download(url, path):
    with requests.get(url, timeout=120, stream=True) as r:
        r.raise_for_status()
        with open(path, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                f.write(chunk)
    return path


def frames(video, folder, n, prefix):
    try:
        dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                    str(video)], capture_output=True, text=True).stdout.strip())
    except (ValueError, FileNotFoundError):
        return []
    out = []
    for i in range(n):
        p = folder / f"{prefix}frame{i + 1}.jpg"
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-ss", f"{dur * (i + 0.5) / n:.2f}", "-i", str(video),
                        "-frames:v", "1", "-vf", "scale=720:-2", str(p)], capture_output=True)
        if p.exists():
            out.append(p)
    return out


def transcribe(video, folder):
    url = os.environ.get("WHISPER_URL")                  # e.g. http://127.0.0.1:9000/inference (whisper.cpp server)
    if not url:
        return None
    wav = folder / "audio.wav"
    if subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000",
                       str(wav)], capture_output=True).returncode or not wav.exists():
        return None                                          # no audio track
    try:
        with open(wav, "rb") as f:
            text = requests.post(url, files={"file": f}, data={"response_format": "json"}, timeout=300).json()["text"]
    except (requests.RequestException, ValueError, KeyError) as e:
        log("  transcription failed:", e)
        return None
    finally:
        wav.unlink(missing_ok=True)
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    while len(lines) > 1 and lines[-1] == lines[-2]:      # Whisper repeats "Thank you." over music at the end
        lines.pop()
    text = "\n".join(lines)
    return text if len(re.sub(r"\W", "", text)) > 15 else "(no speech)"


def export(code, folder):
    m = api(f"/media/{code}")
    parts = m.get("carousel") or [m]
    files, speech = [], []
    for i, p in enumerate(parts[:10], 1):
        tag = f"{i}-" if len(parts) > 1 else ""
        if p.get("video_url"):
            v = download(p["video_url"], folder / f"{tag}video.mp4")
            files += [v] + frames(v, folder, 2 if tag else 4, tag)
            t = transcribe(v, folder)
            if t:
                speech.append((f"video {i}: " if tag else "") + t)
        elif p.get("image_url"):
            files.append(download(p["image_url"], folder / f"{tag}photo.jpg"))
    return {"code": code, "url": m.get("url") or f"https://www.instagram.com/p/{code}/", "kind": m.get("kind") or "post",
            "author": (m.get("user") or {}).get("username") or "?", "caption": m.get("caption") or "(no caption)",
            "transcript": "\n\n".join(speech) or "(none)", "files": ", ".join(f.name for f in files) or "none"}


# ---------- research + delivery ----------
def research(info, folder, command):
    r = subprocess.run(shlex.split(command), input=BRIEF.format(**info), capture_output=True, text=True,
                       cwd=folder, timeout=1800)
    if r.returncode:
        raise RuntimeError(f"research command exited {r.returncode}: {r.stderr.strip()[-300:]}")
    return r.stdout.strip()


def deliver(info, report, webhook):
    if not webhook:
        print(f"\n===== {info['url']}\n{report}\n", flush=True)
        return
    title = next((l.strip() for l in info["caption"].splitlines() if l.strip()), info["kind"])
    body = {"content": f"{info['url']}\n\n{report}"[:2000], "allowed_mentions": {"parse": []},
            "thread_name": f"@{info['author']} · {title}"[:100]}
    r = requests.post(webhook, params={"wait": "true"}, json=body, timeout=30)
    if r.status_code == 400 and "thread_name" in r.text:     # not a forum channel: post without a thread
        body.pop("thread_name")
        r = requests.post(webhook, params={"wait": "true"}, json=body, timeout=30)
    r.raise_for_status()


def handle(code, args):
    folder = Path(tempfile.mkdtemp(prefix=f"saved-{code}-"))
    try:
        info = export(code, folder)
        log(f"  {code}: exported, researching…")
        deliver(info, research(info, folder, args.command), args.webhook)
        log(f"  {code}: done")
    except Exception as e:
        log(f"  {code}: failed: {e}")
    finally:
        shutil.rmtree(folder, ignore_errors=True)             # nothing from the post stays on disk


# ---------- main loop ----------
def wait_seconds(args):
    hm = datetime.now(ZoneInfo(args.timezone)).strftime("%H:%M")
    a, b = args.quiet.split("-")
    quiet = (a <= hm < b) if a < b else (hm >= a or hm < b)
    return random.uniform(780, 1020) if quiet else random.uniform(30, 90)


def find_collection(name):
    for c in api("/saved")["collections"]:
        if (c.get("name") or "").strip().lower() == name.lower():
            return c["id"]
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--collection", default="Research", help="saved collection to watch (by name)")
    ap.add_argument("--command", default="claude -p --allowedTools WebSearch,WebFetch,Read",
                    help="research command: gets the brief on stdin, runs in the post's folder, prints the report")
    ap.add_argument("--webhook", default=os.environ.get("RESEARCH_WEBHOOK"), help="Discord webhook (else print)")
    ap.add_argument("--quiet", default="00:30-08:30", help="hours with slow polling, HH:MM-HH:MM")
    ap.add_argument("--timezone", default="Europe/London")
    ap.add_argument("--backfill", type=int, default=0, help="on the first run, research the newest N posts")
    args = ap.parse_args()

    st = load_state()
    log(f"watching saved collection {args.collection!r}")
    while True:
        try:
            if not st.get("collection_id"):
                st["collection_id"] = find_collection(args.collection)
                if not st["collection_id"]:
                    st.setdefault("seen", [])                # created later: whatever it's created with is new
                    save_state(st)
                    time.sleep(max(wait_seconds(args), 60))
                    continue
            try:
                codes = [i["code"] for i in api(f"/saved/{st['collection_id']}")["items"] if i.get("code")]
            except requests.HTTPError:
                st["collection_id"] = None                   # renamed or deleted: look it up again
                continue
            if "seen" not in st:                              # first run: don't research what's already there
                st["seen"] = codes[args.backfill:]
            prev_top, done = st.get("top"), st.setdefault("researched", [])
            above = codes[:codes.index(prev_top)] if prev_top in codes else []
            new = [c for c in codes if c not in st["seen"] or (c in above and c not in done)]
            for code in reversed(new):                       # oldest save first
                log("new save:", code)
                st["seen"] = (st["seen"] + [code])[-500:] if code not in st["seen"] else st["seen"]
                st["researched"] = (done + [code])[-500:]
                done = st["researched"]
                save_state(st)
                handle(code, args)
            st["top"] = codes[0] if codes else None
            save_state(st)
        except requests.RequestException as e:
            log("poll error:", e)
        time.sleep(wait_seconds(args))


if __name__ == "__main__":
    main()
