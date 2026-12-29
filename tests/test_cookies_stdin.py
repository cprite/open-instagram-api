"""With IGDM_COOKIES_STDIN=1 the client takes the login from stdin, writes no cookie file, and stops with its parent.

Run: python tests/test_cookies_stdin.py   (needs the package installed or a source checkout, no Instagram account)
"""
import json
import os
import subprocess
import sys
import tempfile

CHILD = """
import json, sys, time
try:
    from igdm import client
except ImportError:      # running from a source checkout
    sys.path.insert(0, ".")
    from igdm import client
cookies, on_disk = client._load_cookies()
print(json.dumps({"names": sorted(c["name"] for c in cookies), "on_disk": on_disk}), flush=True)
time.sleep(30)
"""


def run(line, home):
    env = {**os.environ, "IGDM_COOKIES_STDIN": "1", "IGDM_HOME": home}
    return subprocess.Popen([sys.executable, "-c", CHILD], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, env=env)


def main():
    with tempfile.TemporaryDirectory() as home:
        for line in ('{"sessionid": "s", "csrftoken": "c"}',
                     '[{"name": "sessionid", "value": "s"}, {"name": "csrftoken", "value": "c"}]'):
            p = run(line, home)
            p.stdin.write(line + "\n")
            p.stdin.flush()
            assert json.loads(p.stdout.readline()) == {"names": ["csrftoken", "sessionid"], "on_disk": False}
            p.stdin.close()                       # the parent goes away
            assert p.wait(timeout=10) == 0, "the client must exit when its stdin closes"
        assert not os.path.exists(os.path.join(home, "cookies.json")), "no cookie file may be written"

        p = run('{"csrftoken": "c"}', home)        # not a login
        out, err = p.communicate('{"csrftoken": "c"}\n', timeout=10)
        assert p.returncode != 0 and "sessionid" in err, err
    print("cookies from stdin: ok")


if __name__ == "__main__":
    main()
