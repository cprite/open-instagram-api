"""Commands for the packaged install (`uvx --from git+https://github.com/cprite/open-instagram-api ...`).

    open-instagram-api import-cookies FILE   check an instagram.com cookie export (JSON or cookies.txt) and store it
    open-instagram-api check-cookies [FILE]  which account a cookie file logs in as (default: the stored one)
    open-instagram-api [serve]               run the HTTP API on 127.0.0.1:8765 (IGDM_PORT to change)
    open-instagram-api mcp                   run the MCP server (starts the HTTP API by itself when needed);
    open-instagram-mcp                       the same, as its own command

Your files (cookies.json, api_token, state) live in ~/.open-instagram-api, or in IGDM_HOME if set.

A program that starts the API itself can keep the login out of that folder: with IGDM_COOKIES_STDIN=1 the API reads
the cookies as one JSON line from stdin, keeps them in memory only, and exits when the pipe is closed.
"""
import json
import os
import runpy
import shutil
import sys
import tempfile
from pathlib import Path

PKG = Path(__file__).resolve().parent


def home():
    h = Path(os.environ.get("IGDM_HOME") or Path.home() / ".open-instagram-api").expanduser()
    h.mkdir(mode=0o700, parents=True, exist_ok=True)
    return h


def _env():
    h = home()
    os.environ["IGDM_HOME"] = str(h)
    os.environ.setdefault("IGDM_TOKEN_FILE", str(h / "api_token"))
    if (PKG / "ops_catalog.json").exists():
        os.environ.setdefault("IGDM_CATALOG", str(PKG / "ops_catalog.json"))
    if (PKG / "doc_ids.json").exists() and not (h / "doc_ids.json").exists():
        shutil.copy(PKG / "doc_ids.json", h / "doc_ids.json")
    return h


def _to_json(path):
    """A cookie export as the JSON list the API reads. Accepts JSON (Cookie-Editor etc.) or Netscape cookies.txt."""
    text = Path(path).expanduser().read_text()
    try:
        data = json.loads(text)
        return data if isinstance(data, list) else data.get("cookies", [])
    except ValueError:
        pass
    out = []
    for line in text.splitlines():
        http_only = line.startswith("#HttpOnly_")
        line = line[len("#HttpOnly_"):] if http_only else line
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) != 7:
            continue
        domain, _, cpath, secure, exp, name, value = parts
        c = {"domain": domain, "path": cpath, "secure": secure == "TRUE", "httpOnly": http_only, "name": name, "value": value}
        if exp not in ("", "0"):
            c["expirationDate"] = int(exp)
        out.append(c)
    return out


def _check(path):
    if not Path(path).exists():
        sys.exit(f"No cookie file at {path}. Run `open-instagram-api import-cookies <file>` first.")
    sys.argv = ["check_cookies", str(path)]
    runpy.run_module("open_instagram_api.check_cookies", run_name="__main__")


def import_cookies(src):
    h = _env()
    cookies = _to_json(src)
    if not cookies:
        sys.exit("No cookies found in that file. Export instagram.com cookies as JSON or cookies.txt while logged in.")
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d) / "cookies.json"
        tmp.write_text(json.dumps(cookies))
        os.chmod(tmp, 0o600)
        _check(tmp)                                   # exits with a message if the session isn't valid
        shutil.copy(tmp, h / "cookies.json")
    os.chmod(h / "cookies.json", 0o600)
    print(f"Saved to {h / 'cookies.json'}. Keep that browser session logged in (don't press Log out).")


def serve():
    h = _env()
    if os.environ.get("IGDM_COOKIES_STDIN") != "1" and not (h / "cookies.json").exists():
        sys.exit(f"No cookies yet: run `open-instagram-api import-cookies <file>` first (stored in {h}).")
    import uvicorn
    from open_instagram_api import server
    uvicorn.run(server.app, host="127.0.0.1", port=int(os.environ.get("IGDM_PORT", 8765)))


def api():
    args = sys.argv[1:]
    if not args or args[0] == "serve":
        return serve()
    if args[0] == "import-cookies" and len(args) == 2:
        return import_cookies(args[1])
    if args[0] == "mcp":
        return mcp()
    if args[0] == "check-cookies":
        _env()
        return _check(args[1] if len(args) > 1 else home() / "cookies.json")
    sys.exit(__doc__)


def mcp():
    _env()
    from open_instagram_api import mcp_server
    mcp_server.main()


if __name__ == "__main__":
    api()
