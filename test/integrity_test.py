#!/usr/bin/env python3
"""Data integrity: two writers at once, images that must survive, and what a
backup actually contains.

Run against a fresh local server:
  OWNER_EMAIL=owner@test.local BOOTSTRAP_OWNER_PASSWORD=owner-pass-123 \
  SIGNUP_PER_HOUR=500 PORT=8150 python3 app.py
  python3 test/integrity_test.py http://127.0.0.1:8150 owner@test.local owner-pass-123
"""
import base64
import json
import os
import sys
import threading
import urllib.error
import urllib.request

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8150").rstrip("/")
OWNER_EMAIL = sys.argv[2] if len(sys.argv) > 2 else os.environ.get("OWNER_EMAIL", "")
OWNER_PASSWORD = sys.argv[3] if len(sys.argv) > 3 else os.environ.get("BOOTSTRAP_OWNER_PASSWORD", "")
PASSED, FAILED = [], []

if not any(h in BASE for h in ("127.0.0.1", "localhost")) and "--allow-prod" not in sys.argv:
    sys.exit("refusing to run against %s: it writes rows." % BASE)


def call(path, method="GET", body=None, token=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as err:
        try:
            return err.code, json.loads(err.read() or b"{}")
        except Exception:
            return err.code, {}


def check(name, ok, detail=""):
    (PASSED if ok else FAILED).append(name)
    print(("PASS  " if ok else "FAIL  ") + name + (("  — " + str(detail)[:240]) if detail else ""))


stamp = os.urandom(3).hex()
status, owner = call("/api/login", "POST", {"email": OWNER_EMAIL, "password": OWNER_PASSWORD})
otok = owner.get("token", "")
status, made = call("/api/signup", "POST", {"email": "i%s@example.com" % stamp, "password": "student-pass-1"})
tok = made.get("token", "")
sid = (made.get("student") or {}).get("id", "")
status, created = call("/api/projects", "POST", {"name": "تكامل", "state": {}}, token=tok)
pid = ((created.get("project") or {}).get("id")) or ""
check("a project to work on", bool(pid), status)

# ---------------------------------------------------------------- two writers, same version
results = []
lock = threading.Lock()


def writer(n, version):
    status, body = call("/api/projects/" + pid, "PUT", {"state": {"topic": "كاتب %d" % n}, "version": version}, token=tok)
    with lock:
        results.append((n, status))


threads = [threading.Thread(target=writer, args=(i, 1)) for i in range(2)]
for t in threads:
    t.start()
for t in threads:
    t.join()
codes = sorted(s for _, s in results)
check("two writers on the same version: one wins, one gets the newer copy", codes == [200, 409], codes)

status, detail = call("/api/projects/" + pid, token=tok)
current = (detail.get("project") or {}).get("version")
check("two writers: the stored version moved exactly once", current == 2, current)

# ---------------------------------------------------------------- a storm of writes, each with the current version
survivors = []


def racer(i):
    status, body = call("/api/projects/" + pid, "GET", token=tok)
    version = ((body.get("project") or {}).get("version")) or 1
    status, body = call("/api/projects/" + pid, "PUT", {"state": {"topic": "racer %d" % i}, "version": version}, token=tok)
    with lock:
        survivors.append(status)


threads = [threading.Thread(target=racer, args=(i,)) for i in range(12)]
for t in threads:
    t.start()
for t in threads:
    t.join()
ok_count = survivors.count(200)
check("a storm of 12 writers: every answer is a 200 or a 409, never a 500",
      all(s in (200, 409) for s in survivors), sorted(survivors))
status, detail = call("/api/projects/" + pid, token=tok)
version = (detail.get("project") or {}).get("version")
check("the storm left no lost write: version == 2 + successful writes", version == 2 + ok_count, (version, ok_count))
check("and the state is one of the writers', not a mix", (detail.get("project") or {}).get("state", {}).get("topic", "").startswith("racer")
      or (detail.get("project") or {}).get("state", {}).get("topic", "").startswith("كاتب"),
      (detail.get("project") or {}).get("state"))

# ---------------------------------------------------------------- an image must survive the round trip
png = base64.b64encode(bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000a49444154789c63600000020001"
    "0d0a2db40000000049454e44ae426082")).decode()
state = {"topic": "صورة", "images": [{"data": "data:image/png;base64," + png, "cap": "غلاف"}]}
status, _ = call("/api/projects/" + pid, "PUT", {"state": state, "version": version}, token=tok)
check("saving a project with an image works", status == 200, status)
status, detail = call("/api/projects/" + pid, token=tok)
images = ((detail.get("project") or {}).get("state") or {}).get("images") or []
check("the image comes back with its bytes intact",
      bool(images) and images[0].get("data", "").endswith(png), (len(images), (images[0] if images else {}).get("data", "")[:30]))
check("the caption beside the image survived too", bool(images) and images[0].get("cap") == "غلاف", images)

# ---------------------------------------------------------------- a dangling asset reference degrades, never 500s
status, detail = call("/api/projects/" + pid, token=tok)
version = ((detail.get("project") or {}).get("version")) or 1
status, _ = call("/api/projects/" + pid, "PUT",
                 {"state": {"images": [{"asset": "does-not-exist", "cap": "x"}]}, "version": version}, token=tok)
status, detail = call("/api/projects/" + pid, token=tok)
check("an image pointing at a missing asset reads back without a 500", status == 200, status)

# ---------------------------------------------------------------- what the backup holds
status, exported = call("/api/admin/export?assets=1", token=otok)
projects = [p for p in exported.get("projects", []) if p["id"] == pid]
check("the export carries the project and its parsed state",
      bool(projects) and isinstance(projects[0].get("state"), dict), bool(projects))
check("with assets=1 the export carries the image bytes",
      any(a.get("base64") for a in exported.get("assets", [])), len(exported.get("assets", [])))
check("the export names the student it belongs to", any(s["id"] == sid for s in exported.get("students", [])), sid)

call("/api/admin/students/%s/delete" % sid, "POST", {"confirm_email": "i%s@example.com" % stamp}, token=otok)

print()
print("%d checks, %d failed" % (len(PASSED) + len(FAILED), len(FAILED)))
if FAILED:
    print("failed: " + "; ".join(FAILED))
sys.exit(1 if FAILED else 0)
