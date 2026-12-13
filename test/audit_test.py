#!/usr/bin/env python3
"""Permanent self-checks for the failure classes that bit us.

Run against a fresh local server started like this (the signup ceiling is lowered
so the test does not have to make five hundred requests):

  OWNER_EMAIL=owner@test.local BOOTSTRAP_OWNER_PASSWORD=owner-pass-123 \
  SIGNUP_PER_HOUR=5 PORT=8130 python3 app.py
  python3 test/audit_test.py http://127.0.0.1:8130 owner@test.local owner-pass-123

Each check is here because the thing it tests was broken once:
 1. a client-written X-Forwarded-For must not reset a rate-limit bucket
 2. a student must not be able to leave rows on another student's project
 3. those event/export rows must be throttled
 4. a prompt too large for one call is refused before it costs a provider call
 5. a refused generate must not leak a reserved daily call (or the student is
    locked out of a quota they never used)
 6. signing in successfully must not count against the login ceiling
 7. failing to sign in must
 8. the external error-push route must be throttled
"""
import http.client
import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8130").rstrip("/")
OWNER_EMAIL = sys.argv[2] if len(sys.argv) > 2 else os.environ.get("OWNER_EMAIL", "")
OWNER_PASSWORD = sys.argv[3] if len(sys.argv) > 3 else os.environ.get("BOOTSTRAP_OWNER_PASSWORD", "")
PASSED, FAILED = [], []

_LOCAL = ("127.0.0.1", "localhost", "0.0.0.0")
if not any(h in BASE for h in _LOCAL) and "--allow-prod" not in sys.argv:
    sys.exit("refusing to run against %s: it creates and deletes student rows." % BASE)


def call(path, method="GET", body=None, token=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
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
    print(("PASS  " if ok else "FAIL  ") + name + (("  — " + str(detail)[:260]) if detail else ""))


stamp = os.urandom(3).hex()
status, owner = call("/api/login", "POST", {"email": OWNER_EMAIL, "password": OWNER_PASSWORD})
check("owner signs in", status == 200, status)
otok = owner.get("token", "")

# ---- a real student to work with
status, made = call("/api/signup", "POST", {"email": "a%s@example.com" % stamp, "password": "student-pass-1"})
if status == 429:
    print("\n(the signup ceiling is full; restart the server before running this suite)")
    sys.exit(1)
atok = made.get("token", "")
aid = (made.get("student") or {}).get("id", "")
status, made_b = call("/api/signup", "POST", {"email": "b%s@example.com" % stamp, "password": "student-pass-1"})
btok = made_b.get("token", "")
bid = (made_b.get("student") or {}).get("id", "")

status, created = call("/api/projects", "POST", {"name": "مشروع أ", "state": {"topic": "موضوع"}}, token=atok)
pid = ((created.get("project") or {}).get("id")) or ""

# ---- 1. a fake X-Forwarded-For does not buy a new bucket
# The ceiling is per address, so the exact number of attempts before the refusal
# depends on what this server has already seen. What must hold is that a flood of
# attempts, each with a different fake address, ends in a refusal anyway.
seen = []
for i in range(1, 12):
    status, body = call("/api/signup", "POST",
                        {"email": "xff%s%d@example.com" % (stamp, i), "password": "student-pass-1"},
                        headers={"X-Forwarded-For": "10.9.9.%d" % i})
    seen.append(status)
    if status == 429:
        break
status, body = call("/api/signup", "POST",
                    {"email": "xff%s99@example.com" % stamp, "password": "student-pass-1"},
                    headers={"X-Forwarded-For": "10.9.9.200, 10.9.9.201"})
check("fake client addresses do not buy new buckets: the flood ends in a refusal",
      seen[-1] == 429 and status == 429, (seen, status))

# ---- 2. no rows on someone else's project
status, _ = call("/api/projects/%s/events" % pid, "POST", {"kind": "generate"}, token=btok)
check("another student cannot log an event on my project", status == 404, status)
status, _ = call("/api/projects/%s/exports" % pid, "POST", {"kind": "pdf"}, token=btok)
check("another student cannot record an export on my project", status == 404, status)
status, _ = call("/api/projects/%s/events" % pid, "POST", {"kind": "generate", "detail": "x" * 5000}, token=atok)
check("the owner of the project can", status == 200, status)

# ---- 2b. a route that answers before reading its body must not poison the connection
host = BASE.split("//", 1)[1].split("/")[0]
conn = http.client.HTTPConnection(host, timeout=30)
try:
    def keepalive_post(path, body, token):
        conn.request("POST", path, body=json.dumps(body),
                     headers={"Content-Type": "application/json", "Authorization": "Bearer " + token})
        r = conn.getresponse()
        return r.status, r.read()
    a1 = keepalive_post("/api/projects/%s/events" % pid, {"kind": "x"}, btok)[0]
    a2 = keepalive_post("/api/projects/%s/exports" % pid, {"kind": "pdf"}, btok)[0]
    a3 = keepalive_post("/api/projects/%s/exports" % pid, {"kind": "pdf"}, btok)[0]
    check("a 404 answered without reading the body does not break the next request",
          a1 == 404 and a2 == 404 and a3 == 404, (a1, a2, a3))
finally:
    conn.close()

# ---- 3. those routes are throttled
statuses = []
for i in range(130):
    status, _ = call("/api/projects/%s/exports" % pid, "POST", {"kind": "pdf"}, token=atok)
    statuses.append(status)
    if status == 429:
        break
check("export rows are throttled", statuses[-1] == 429, (len(statuses), statuses[-1]))

# ---- 4. a prompt too big for one call is refused, before a provider is paid
big = " ".join(["كلمة"] * 60000)
status, body = call("/api/generate", "POST",
                    {"messages": [{"role": "user", "content": big}], "max_tokens": 500}, token=atok)
check("an oversized prompt is a 400, not a paid call", status == 400 and body.get("code") == "prompt_too_big", body)

# ---- 5. a refused generate leaks no reserved daily call
call("/api/admin/students/%s/cap" % aid, "POST", {"cap": 1}, token=otok)
status, first = call("/api/generate", "POST", {"messages": [{"role": "user", "content": "اكتب سطر"}],
                                              "max_tokens": 200}, token=atok)
status2, second = call("/api/generate", "POST", {"messages": [{"role": "user", "content": "اكتب سطر"}],
                                                "max_tokens": 200}, token=atok)
check("a failed generate gives the reserved call back (no false daily_cap)",
      status == status2 and first.get("code") == second.get("code"), (status, first.get("code"), status2, second.get("code")))
call("/api/admin/students/%s/cap" % aid, "POST", {"cap": "default"}, token=otok)

# ---- 6/7. the login ceiling counts failures, not successes
ok_count = 0
for i in range(12):
    status, _ = call("/api/login", "POST", {"email": "a%s@example.com" % stamp, "password": "student-pass-1"})
    if status == 200:
        ok_count += 1
check("twelve good logins in a row are all allowed", ok_count == 12, ok_count)
bad = []
for i in range(12):
    status, body = call("/api/login", "POST", {"email": "b%s@example.com" % stamp, "password": "wrong-pass-9"})
    bad.append(status)
    if status == 429:
        break
check("wrong passwords are still refused after ten tries", bad.count(401) == 10 and bad[-1] == 429, bad)

# ---- 8. the external error-push route is throttled
hits = []
for i in range(40):
    status, _ = call("/api/errors/report", "POST", {"message": "boom %d" % i},
                     headers={"X-Error-Key": "not-the-key"})
    hits.append(status)
    if status == 429:
        break
if hits and hits[0] == 503:
    print("SKIP  the push route throttles a flood  — start the server with ERROR_REPORT_KEY set")
else:
    check("a flood of wrong keys on the push route is throttled", hits[-1] == 429, (len(hits), hits[-1]))

# ---- cleanup
for sid, email in ((aid, "a%s@example.com" % stamp), (bid, "b%s@example.com" % stamp)):
    if sid:
        call("/api/admin/students/%s/delete" % sid, "POST", {"confirm_email": email}, token=otok)

print()
print("%d passed, %d failed" % (len(PASSED), len(FAILED)))
sys.exit(1 if FAILED else 0)
