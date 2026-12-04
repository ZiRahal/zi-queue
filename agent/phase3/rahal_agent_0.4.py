#!/usr/bin/env python3
"""rahal-agent: pull-only, signed, allowlisted command runner. Python stdlib only.

Reads commands from a private GitHub repo (or a local dir for tests), verifies an
ssh-keygen signature, runs only allowlisted verbs, writes a result file back.
No shell is ever invoked with command text. Dry-run is the default.
"""
import base64, datetime as dt, json, os, re, shutil, subprocess, sys, tarfile, time
import urllib.error, urllib.request
from email.utils import parsedate_to_datetime

VERSION = "0.4"
HOME = os.path.expanduser("~/rahal-agent")
CFG = os.path.join(HOME, "config.json")
STATE = os.path.join(HOME, "state")
SEEN = os.path.join(STATE, "seen.json")
LOG = os.path.join(HOME, "log", "agent.log")
SIGNERS = os.path.join(HOME, "allowed_signers")
TOKEN = os.path.join(HOME, "token")
KILL_LOCAL = os.path.join(HOME, "KILL")
NAMESPACE = "rahal-agent"
IDENT = "rahal"
VERBS = {"status", "backup", "start", "stop", "update"}
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
REQ_IN = os.path.join(HOME, "req", "in")
REQ_OUT = os.path.join(HOME, "req", "out")
REQ_TMP = os.path.join(HOME, "req", "tmp")   # same filesystem: rename into req/in is atomic
SITE_IN = os.path.join(HOME, "req", "site", "in")
SITE_OUT = os.path.join(HOME, "req", "site", "out")
SITE_TMP = os.path.join(HOME, "req", "site", "tmp")
SITE_WAIT_SECONDS = 400
NAME_RE = re.compile(r"^[a-z0-9]{1,30}$")
ALLOWED_SHAS = "/etc/rahal-agent/allowed_bot_shas"   # root-owned, one 40-hex per line
BOT_WAIT_SECONDS = 240
MAX_PER_HOUR = 6
MAX_SKEW_SECONDS = 120
POLL_SECONDS = 60
HEARTBEAT_SECONDS = 3600


def utcnow():
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def log(msg):
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    line = "%s %s" % (utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"), msg)
    with open(LOG, "a") as f:
        f.write(line + "\n")
    print(line, flush=True)


def load_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save_json_atomic(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


class DirSource:
    """Test source: commands/ and results/ in a local folder."""
    def __init__(self, root):
        self.root = root

    def server_time(self):
        return None

    def list_commands(self):
        d = os.path.join(self.root, "commands")
        return sorted(os.listdir(d)) if os.path.isdir(d) else []

    def read(self, name):
        with open(os.path.join(self.root, "commands", name), "rb") as f:
            return f.read()

    def read_script(self, name):
        with open(os.path.join(self.root, "scripts", name + ".sh"), "rb") as f:
            return f.read()

    def write_result(self, name, data):
        d = os.path.join(self.root, "results")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, name), "wb") as f:
            f.write(data)


class GitHubSource:
    def __init__(self, repo):
        self.repo = repo
        self.last_date = None
        with open(TOKEN) as f:
            self.token = f.read().strip()

    def _req(self, path, method="GET", body=None, raw=False):
        url = "https://api.github.com/repos/%s/contents/%s" % (self.repo, path)
        h = {"Authorization": "Bearer " + self.token, "User-Agent": "rahal-agent",
             "X-GitHub-Api-Version": "2022-11-28",
             "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json"}
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers=h)
        with urllib.request.urlopen(req, timeout=30) as r:
            self.last_date = r.headers.get("Date")
            return r.read()

    def server_time(self):
        try:
            return parsedate_to_datetime(self.last_date).astimezone(dt.timezone.utc).replace(tzinfo=None)
        except (TypeError, ValueError):
            return None

    def list_commands(self):
        try:
            items = json.loads(self._req("commands"))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return []
            raise
        return sorted(i["name"] for i in items if i.get("type") == "file")

    def read(self, name):
        if "/" in name or ".." in name:
            raise ValueError("bad name")
        return self._req("commands/" + name, raw=True)

    def read_script(self, name):
        if not NAME_RE.match(name):
            raise ValueError("bad script name")
        return self._req("scripts/" + name + ".sh", raw=True)

    def write_result(self, name, data):
        path = "results/" + name
        body = {"message": "agent result " + name, "content": base64.b64encode(data).decode()}
        try:  # existing file needs its sha
            cur = json.loads(self._req(path))
            body["sha"] = cur["sha"]
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
        self._req(path, method="PUT", body=body)


def verify_signature(payload, sig):
    if not os.path.exists(SIGNERS):
        return False
    tmp = os.path.join(STATE, "sig.tmp")
    os.makedirs(STATE, exist_ok=True)
    with open(tmp, "wb") as f:
        f.write(sig)
    try:
        r = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", SIGNERS, "-I", IDENT,
                            "-n", NAMESPACE, "-s", tmp],
                           input=payload, capture_output=True, timeout=20)
        return r.returncode == 0
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def parse_command(payload):
    """Return (cmd, error). Strict: unknown fields or bad values are rejected."""
    try:
        c = json.loads(payload.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None, "not json"
    if not isinstance(c, dict) or set(c) - {"id", "verb", "arg", "not_after"}:
        return None, "bad fields"
    if not isinstance(c.get("id"), str) or not ID_RE.match(c["id"]):
        return None, "bad id"
    if c.get("verb") not in VERBS:
        return None, "verb not allowed"
    arg = c.get("arg", "")
    if c["verb"] == "update":
        if not isinstance(arg, str) or not SHA_RE.match(arg):
            return None, "update needs a 40-hex sha"
    elif arg != "":
        return None, "this verb takes no argument"
    try:
        na = dt.datetime.strptime(c["not_after"], "%Y-%m-%dT%H:%M:%SZ")
    except (KeyError, TypeError, ValueError):
        return None, "bad not_after"
    if utcnow() > na:
        return None, "expired"
    return c, None


def run_verb(c, cfg):
    v = c["verb"]
    if v == "status":
        du = shutil.disk_usage("/")
        with open("/proc/uptime") as f:
            up = f.read().split()[0]
        return {"ok": True, "agent": VERSION, "uptime_s": int(float(up)),
                "disk_free_gb": round(du.free / 1e9, 1), "dry_run": cfg["dry_run"]}
    if v == "backup":
        out_dir = os.path.join(HOME, "backups")
        os.makedirs(out_dir, exist_ok=True)
        name = "state-%s.tgz" % utcnow().strftime("%Y%m%d-%H%M%S")
        with tarfile.open(os.path.join(out_dir, name), "w:gz") as t:
            if os.path.isdir(STATE):
                t.add(STATE, arcname="state", filter=lambda ti: None if ti.name.endswith("sig.tmp") else ti)
        olds = sorted(os.listdir(out_dir))[:-5]
        for o in olds:
            os.remove(os.path.join(out_dir, o))
        return {"ok": True, "file": name}
    # start / stop / update go to the root helper through a request file.
    # The agent itself never gets root and never runs the bot.
    if v == "update":
        if not sha_allowed(c["arg"]):
            return {"ok": False, "error": "sha_not_allowlisted"}
    return bot_request(c["id"], v, c.get("arg", ""))


def site_request(cid, payload, sig, script):
    """Hand a signed website-script request to the root helper. The agent does NOT verify
    or run anything: the root helper verifies the signature, sha256 and expiry itself."""
    if not (os.path.isdir(SITE_IN) and os.path.isdir(SITE_TMP)):
        return {"ok": False, "error": "not_configured"}
    d = os.path.join(SITE_TMP, cid)
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    for fn, data in (("cmd.json", payload), ("cmd.sig", sig), ("script.sh", script)):
        with open(os.path.join(d, fn), "wb") as f:
            f.write(data)
    os.replace(d, os.path.join(SITE_IN, cid))
    out = os.path.join(SITE_OUT, cid + ".json")
    end = time.time() + SITE_WAIT_SECONDS
    while time.time() < end:
        if os.path.exists(out):
            res = load_json(out, {"ok": False, "error": "bad_result"})
            try:
                os.remove(out)
            except OSError:
                pass
            return res
        time.sleep(2)
    return {"ok": False, "error": "helper_timeout"}


def sha_allowed(sha):
    try:
        with open(ALLOWED_SHAS) as f:
            return sha in {ln.strip() for ln in f if ln.strip() and not ln.startswith("#")}
    except OSError:
        return False


def bot_request(cid, action, sha):
    if not (os.path.isdir(REQ_IN) and os.path.isdir(REQ_TMP)):
        return {"ok": False, "error": "not_configured"}
    req = {"id": cid, "action": action, "sha": sha}
    tmp = os.path.join(REQ_TMP, cid + ".tmp")
    with open(tmp, "w") as f:
        json.dump(req, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, os.path.join(REQ_IN, cid + ".json"))
    out = os.path.join(REQ_OUT, cid + ".json")
    end = time.time() + BOT_WAIT_SECONDS
    while time.time() < end:
        if os.path.exists(out):
            res = load_json(out, {"ok": False, "error": "bad_result"})
            try:
                os.remove(out)
            except OSError:
                pass
            return res
        time.sleep(2)
    return {"ok": False, "error": "helper_timeout"}


def process(src, cfg, seen, sent):
    names = src.list_commands()
    st = src.server_time()
    if st is not None and abs((utcnow() - st).total_seconds()) > MAX_SKEW_SECONDS:
        log("clock skew over %ds vs server: refusing all commands" % MAX_SKEW_SECONDS)
        return
    if "KILL" in names:
        log("remote KILL present: refusing all commands")
        return
    for n in names:
        if not n.endswith(".json") or n == "KILL":
            continue
        cid = n[:-5]
        if cid in seen:
            continue
        if cid.startswith("site-"):
            process_site(src, cfg, seen, sent, names, n, cid)
            continue
        sig_name = n + ".sig"
        if sig_name not in names:
            continue  # signature not uploaded yet, check again next poll
        if len([t for t in sent if time.time() - t < 3600]) >= MAX_PER_HOUR:
            log("rate limit reached, deferring")
            return
        payload = src.read(n)
        sig = src.read(sig_name)
        seen[cid] = int(time.time())  # remember first so a crash cannot replay it
        save_json_atomic(SEEN, seen)
        if not verify_signature(payload, sig):
            log("rejected %s: bad signature" % cid)
            continue
        c, err = parse_command(payload)
        if err:
            log("rejected %s: %s" % (cid, err))
            continue
        if c["id"] != cid:
            log("rejected %s: id mismatch" % cid)
            continue
        sent.append(time.time())
        if cfg["dry_run"]:
            res = {"ok": True, "dry_run": True, "would_run": c["verb"]}
        else:
            try:
                res = run_verb(c, cfg)
            except Exception as e:  # keep the loop alive
                res = {"ok": False, "error": type(e).__name__}
        res.update({"id": cid, "verb": c["verb"], "at": utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")})
        src.write_result(cid + ".json", json.dumps(res).encode())
        log("done %s %s ok=%s dry_run=%s" % (cid, c["verb"], res.get("ok"), cfg["dry_run"]))


def process_site(src, cfg, seen, sent, names, n, cid):
    if n + ".sig" not in names or not ID_RE.match(cid):
        return
    if len([t for t in sent if time.time() - t < 3600]) >= MAX_PER_HOUR:
        log("rate limit reached, deferring")
        return
    seen[cid] = int(time.time())
    save_json_atomic(SEEN, seen)
    payload, sig = src.read(n), src.read(n + ".sig")
    sent.append(time.time())
    try:
        name = json.loads(payload.decode("utf-8")).get("name", "")
        if cfg["dry_run"]:
            res = {"ok": True, "dry_run": True, "would_run_script": name}
        else:
            res = site_request(cid, payload, sig, src.read_script(name))
    except Exception as e:
        res = {"ok": False, "error": type(e).__name__}
    res.update({"id": cid, "verb": "site", "at": utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")})
    src.write_result(cid + ".json", json.dumps(res).encode())
    log("done %s site ok=%s dry_run=%s" % (cid, res.get("ok"), cfg["dry_run"]))


def main():
    cfg = {"repo": "ZiRahal/zi-queue", "dry_run": True}
    cfg.update(load_json(CFG, {}))
    src = DirSource(os.environ["RAHAL_AGENT_DIR"]) if os.environ.get("RAHAL_AGENT_DIR") else GitHubSource(cfg["repo"])
    seen = load_json(SEEN, {})
    sent = []
    last_hb = 0
    log("agent %s start dry_run=%s" % (VERSION, cfg["dry_run"]))
    while True:
        cfg.update(load_json(CFG, {}))
        if os.path.exists(KILL_LOCAL):
            log("local KILL present: idle")
        else:
            try:
                process(src, cfg, seen, sent)
                if time.time() - last_hb > HEARTBEAT_SECONDS:
                    hb = {"agent": VERSION, "dry_run": cfg["dry_run"],
                          "at": utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")}
                    src.write_result("heartbeat.json", json.dumps(hb).encode())
                    last_hb = time.time()
            except Exception as e:
                log("poll error %s" % type(e).__name__)
        if os.environ.get("RAHAL_AGENT_ONCE"):
            return
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()

