#!/usr/bin/env python3
"""rahal-bot-ctl: root helper. Runs only when a request file appears in req/in.
Does exactly four things: start, stop, update <sha> of the zi-bot service.
Requests come from a less-trusted user, so every field is re-validated here and
the SHA must be in the root-owned allowlist. No shell is ever used."""
import json, os, re, shutil, subprocess, sys, time, urllib.request, urllib.error

AGENT_HOME = "/var/lib/rahalagent/rahal-agent"
REQ_IN = AGENT_HOME + "/req/in"
REQ_OUT = AGENT_HOME + "/req/out"
ALLOWED = "/etc/rahal-agent/allowed_bot_shas"
GH_TOKEN_FILE = "/etc/rahal-agent/bot_gh_token"   # read-only token for the bot source repo
REPO = "ira7al/zi"
RELEASES = "/opt/zibot/releases"
CURRENT = "/opt/zibot/current"
UNIT = "zi-bot.service"
FILES = ["bot/zi_bot.py", "bot/zi_options.py", "bot/zi_assistant.py", "bot/zi_voice.py",
         "bot/zi_art.py", "bot/zi_train.py", "bot/zi_visual.py", "bot/zi_memory.py",
         "bot/zi_gate.py", "bot/zi_vstyles.py", "bot/zi_engines.py", "bot/zi_advisors.py"]
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
HEALTH_SECONDS = 45
SYSTEMCTL = "/usr/bin/systemctl"


def sysctl(*args):
    return subprocess.run([SYSTEMCTL, *args], capture_output=True, text=True, timeout=60)


def is_active():
    return sysctl("is-active", UNIT).stdout.strip() == "active"


def allowed(sha):
    try:
        with open(ALLOWED) as f:
            return sha in {l.strip() for l in f if l.strip() and not l.startswith("#")}
    except OSError:
        return False


def current_sha():
    try:
        return os.path.basename(os.readlink(CURRENT))
    except OSError:
        return None


def fetch(sha):
    with open(GH_TOKEN_FILE) as f:
        tok = f.read().strip()
    dest = os.path.join(RELEASES, sha)
    tmp = dest + ".tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, mode=0o755)
    for rel in FILES:
        url = "https://api.github.com/repos/%s/contents/%s?ref=%s" % (REPO, rel, sha)
        req = urllib.request.Request(url, headers={"Authorization": "Bearer " + tok,
                                                   "Accept": "application/vnd.github.raw",
                                                   "User-Agent": "rahal-bot-ctl"})
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read()
        if not data:
            raise ValueError("empty " + rel)
        with open(os.path.join(tmp, os.path.basename(rel)), "wb") as f:
            f.write(data)
    for fn in os.listdir(tmp):
        subprocess.run([sys.executable, "-m", "py_compile", os.path.join(tmp, fn)], check=True,
                       capture_output=True)
    shutil.copy("/opt/zibot/run_bot.py", os.path.join(tmp, "run_bot.py"))
    shutil.rmtree(dest, ignore_errors=True)
    os.replace(tmp, dest)
    return dest


def point(target):
    tmp = CURRENT + ".new"
    try:
        os.remove(tmp)
    except OSError:
        pass
    os.symlink(target, tmp)
    os.replace(tmp, CURRENT)


def healthy():
    end = time.time() + HEALTH_SECONDS
    time.sleep(5)
    while time.time() < end:
        if not is_active():
            return False
        time.sleep(3)
    return is_active()


def do_update(sha):
    if not SHA_RE.match(sha) or not allowed(sha):
        return {"ok": False, "error": "sha_not_allowlisted"}
    old = current_sha()
    try:
        dest = fetch(sha)
    except Exception as e:
        return {"ok": False, "error": "fetch_failed", "detail": type(e).__name__}
    was_active = is_active()
    point(dest)
    if not was_active:
        # never start the bot as a side effect of an update; only a signed start does that
        return {"ok": True, "sha": sha, "started": False}
    sysctl("restart", UNIT)
    if healthy():
        return {"ok": True, "sha": sha}
    if old and os.path.isdir(os.path.join(RELEASES, old)):
        point(os.path.join(RELEASES, old))
        sysctl("restart", UNIT)
        return {"ok": False, "error": "unhealthy_rolled_back", "back_to": old}
    sysctl("stop", UNIT)
    return {"ok": False, "error": "unhealthy_stopped"}


def handle(req):
    a = req.get("action")
    if a == "start":
        if current_sha() is None:
            return {"ok": False, "error": "no_release_installed"}
        sysctl("start", UNIT)
        time.sleep(6)   # a crash at startup (missing env, bad code) must not look like success
        return {"ok": is_active(), "active": is_active(), "sha": current_sha()}
    if a == "stop":
        sysctl("stop", UNIT)
        return {"ok": not is_active(), "active": is_active()}
    if a == "update":
        return do_update(req.get("sha", ""))
    return {"ok": False, "error": "bad_action"}


def read_req(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        if not os.path.isfile(path) or os.fstat(fd).st_size > 2000:
            return None
        return json.loads(os.read(fd, 2000).decode())
    finally:
        os.close(fd)


def main():
    if os.path.exists("/etc/rahal-agent/KILL"):
        print("KILL present, ignoring requests")
        for n in os.listdir(REQ_IN):
            os.remove(os.path.join(REQ_IN, n))
        return
    for n in sorted(os.listdir(REQ_IN)):
        if n.startswith("."):
            continue
        p = os.path.join(REQ_IN, n)
        cid = n[:-5]
        res = {"ok": False, "error": "bad_request"}
        try:
            if n.endswith(".json") and ID_RE.match(cid):
                req = read_req(p)
                if isinstance(req, dict) and req.get("id") == cid and set(req) <= {"id", "action", "sha"}:
                    res = handle(req)
        except Exception as e:
            res = {"ok": False, "error": type(e).__name__}
        try:
            os.remove(p)
        except OSError:
            pass
        if ID_RE.match(cid):
            tmp = os.path.join(REQ_OUT, "." + cid + ".tmp")
            with open(tmp, "w") as f:
                json.dump(res, f)
            shutil.chown(tmp, "rahalagent", "rahalagent")
            os.replace(tmp, os.path.join(REQ_OUT, cid + ".json"))
        print("handled", cid, res.get("ok"), res.get("error", ""))


if __name__ == "__main__":
    main()
