#!/usr/bin/env python3
"""rahal-site-ctl: root helper. Runs one hash-pinned website script per SIGNED request.
Root verifies the signature itself (namespace rahal-site, root-owned signers file), so a
compromised agent user cannot forge a run. No script runs without: valid signature, matching
sha256, not expired, id never used before, no KILL file. A backup is taken before each run."""
import hashlib, json, os, re, subprocess, tarfile, tempfile, time, shutil, datetime as dt

BASE = os.environ.get("RSC_BASE", "/var/lib/rahalagent/rahal-agent/req/site")
SIGNERS = os.environ.get("RSC_SIGNERS", "/etc/rahal-agent/site_signers")
KILL = os.environ.get("RSC_KILL", "/etc/rahal-agent/KILL")
STATE = os.environ.get("RSC_STATE", "/var/lib/rahal-site")
BACKUPS = os.environ.get("RSC_BACKUPS", "/var/backups/rahal-site")
TARGETS = os.environ.get("RSC_TARGETS", "/opt/zibot-ui:/opt/zibot/current").split(":")
OWNER = os.environ.get("RSC_OWNER", "rahalagent")
IN, OUT = BASE + "/in", BASE + "/out"
ID_RE = re.compile(r"^[A-Za-z0-9-]{1,40}$")
NAME_RE = re.compile(r"^[a-z0-9]{1,30}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
SECRET_RE = re.compile(r"(?i)(token|secret|passw\w*|api[-]?key|authorization)\s*[=:]\s*\S+")
MAX_PER_HOUR = 10
RUN_SECONDS = 300
PATHENV = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


def rd(path, limit):
    import stat as _s
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        st = os.fstat(fd)
        if not _s.S_ISREG(st.st_mode) or st.st_size > limit:
            return None
        return os.read(fd, limit + 1)
    finally:
        os.close(fd)


def verify(payload, sig):
    if not os.path.exists(SIGNERS):
        return False
    d = tempfile.mkdtemp(prefix="rsc")
    try:
        p = os.path.join(d, "s")
        with open(p, "wb") as f:
            f.write(sig)
        r = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", SIGNERS, "-I", "rahal",
                            "-n", "rahal-site", "-s", p], input=payload, capture_output=True, timeout=20)
        return r.returncode == 0
    finally:
        shutil.rmtree(d, ignore_errors=True)


def seen_ids():
    try:
        with open(STATE + "/seen") as f:
            return [l.split()[0:2] for l in f if l.strip()]
    except OSError:
        return []


def backup(cid):
    os.makedirs(BACKUPS, mode=0o700, exist_ok=True)
    name = cid + ".tgz"
    with tarfile.open(os.path.join(BACKUPS, name), "w:gz") as t:
        for tdir in TARGETS:
            if not os.path.isdir(tdir):
                continue
            real = os.path.realpath(tdir)
            t.add(real, arcname=os.path.basename(tdir.rstrip("/")) or "x",
                  filter=lambda ti: None if ti.name.endswith((".env", ".key", "token")) else ti)
    for o in sorted(os.listdir(BACKUPS), key=lambda n: os.path.getmtime(os.path.join(BACKUPS, n)))[:-10]:
        os.remove(os.path.join(BACKUPS, o))
    return name


def handle(cid, payload, sig, script):
    if os.path.exists(KILL):
        return {"ok": False, "error": "kill"}
    if payload is None or sig is None or script is None:
        return {"ok": False, "error": "bad_files"}
    if not verify(payload, sig):
        return {"ok": False, "error": "bad_signature"}
    try:
        c = json.loads(payload.decode())
        if not isinstance(c, dict) or set(c) != {"id", "name", "sha256", "not_after"}:
            return {"ok": False, "error": "bad_fields"}
        if c["id"] != cid or not NAME_RE.match(c["name"]) or not SHA_RE.match(c["sha256"]):
            return {"ok": False, "error": "bad_values"}
        na = dt.datetime.strptime(c["not_after"], "%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, KeyError, TypeError, UnicodeDecodeError):
        return {"ok": False, "error": "bad_json"}
    if dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) > na:
        return {"ok": False, "error": "expired"}
    if hashlib.sha256(script).hexdigest() != c["sha256"]:
        return {"ok": False, "error": "sha_mismatch"}
    if any(s[0] == cid for s in seen_ids()):
        return {"ok": False, "error": "replayed"}
    recent = [s for s in seen_ids() if len(s) > 1 and s[1].isdigit() and time.time() - int(s[1]) < 3600]
    if len(recent) >= MAX_PER_HOUR:
        return {"ok": False, "error": "rate_limit"}
    os.makedirs(STATE, mode=0o700, exist_ok=True)
    with open(STATE + "/seen", "a") as f:   # record first so a crash cannot replay
        f.write("%s %d\n" % (cid, int(time.time())))
    bk = backup(cid)
    d = tempfile.mkdtemp(prefix="rscrun")
    try:
        sp = os.path.join(d, "script.sh")
        with open(sp, "wb") as f:
            f.write(script)
        env = {"PATH": PATHENV, "LANG": "C.UTF-8", "HOME": "/root"}
        try:
            r = subprocess.run(["/bin/bash", "--noprofile", "--norc", sp], cwd="/tmp", env=env,
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, timeout=RUN_SECONDS)
            out, rc = r.stdout.decode("utf-8", "replace"), r.returncode
        except subprocess.TimeoutExpired as e:
            out, rc = (e.stdout or b"").decode("utf-8", "replace") + "\nTIMEOUT", 124
    finally:
        shutil.rmtree(d, ignore_errors=True)
    out = "\n".join(SECRET_RE.sub(r"\1=REDACTED", l) for l in out.splitlines())
    return {"ok": rc == 0, "rc": rc, "name": c["name"], "sha256": c["sha256"],
            "backup": bk, "output": out[-6000:]}


def main():
    os.makedirs(OUT, exist_ok=True)
    if not os.path.isdir(IN):
        return
    for cid in sorted(os.listdir(IN)):
        d = os.path.join(IN, cid)
        res = {"ok": False, "error": "bad_request"}
        try:
            if ID_RE.match(cid) and os.path.isdir(d) and not os.path.islink(d):
                res = handle(cid, rd(d + "/cmd.json", 2000), rd(d + "/cmd.sig", 3000),
                             rd(d + "/script.sh", 65536))
        except Exception as e:
            res = {"ok": False, "error": type(e).__name__}
        shutil.rmtree(d, ignore_errors=True)
        if ID_RE.match(cid):
            res["id"] = cid
            tmp = os.path.join(OUT, "." + cid + ".tmp")
            with open(tmp, "w") as f:
                json.dump(res, f)
            try:
                shutil.chown(tmp, OWNER, OWNER)
            except (LookupError, PermissionError):
                pass
            os.replace(tmp, os.path.join(OUT, cid + ".json"))
        print("handled", cid, res.get("ok"), res.get("error", ""))


if __name__ == "__main__":
    main()
