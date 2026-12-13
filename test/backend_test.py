#!/usr/bin/env python3
"""End-to-end check of the backend, over HTTP, against a running server.

Run: python3 test/backend_test.py http://127.0.0.1:8123 [--generate]
It creates throwaway students, so it refuses a remote target unless --allow-prod is passed.
It signs up two students, saves a project, reads it back from a second session,
proves the second student cannot see it, proves a stale version is refused, and
checks the owner views. With --generate it also makes one real model call
through the key pool, which needs a provider key in the environment.
"""
import json
import os
import sys
import urllib.error
import urllib.request

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8123").rstrip("/")
DO_GENERATE = "--generate" in sys.argv
PASSED, FAILED = [], []

# This suite signs up throwaway students. Point it at a local or staging server.
# Against the public backend it would leave test rows in the owner's dashboard,
# so a remote target needs --allow-prod said out loud.
_LOCAL = ("127.0.0.1", "localhost", "0.0.0.0")
if not any(h in BASE for h in _LOCAL) and "--allow-prod" not in sys.argv:
    sys.exit("refusing to run against %s: this suite creates student rows.\n"
             "Run it on a local/staging server, or pass --allow-prod if you really\n"
             "mean to write test students into that database." % BASE)


def call(path, method="GET", body=None, token=None, raw=False):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=240) as resp:
            payload = resp.read().decode()
            return resp.status, (payload if raw else json.loads(payload or "{}"))
    except urllib.error.HTTPError as err:
        payload = err.read().decode()
        try:
            return err.code, json.loads(payload or "{}")
        except Exception:
            return err.code, {"raw": payload}


def check(name, ok, detail=""):
    (PASSED if ok else FAILED).append(name)
    print(("PASS  " if ok else "FAIL  ") + name + (("  — " + str(detail)[:300]) if detail else ""))


stamp = os.urandom(3).hex()
student_a = "a%s@example.com" % stamp
student_b = "b%s@example.com" % stamp

status, health = call("/api/health")
check("health answers", status == 200 and health.get("ok"), health)
# health used to publish the storage backend, the owner's email and the provider key
# count to anyone; it is a bare status now and the picture lives behind the owner session
check("health is a bare status, not a deployment map", set(health.keys()) <= {"ok"}, list(health.keys()))

status, signup = call("/api/signup", "POST", {"email": student_a, "password": "student-pass-1"})
check("signup returns a session", status == 201 and signup.get("token"), signup)
token_a = signup.get("token", "")

status, again = call("/api/signup", "POST", {"email": student_a, "password": "student-pass-1"})
check("duplicate signup refused", status == 409, status)

status, weak = call("/api/signup", "POST", {"email": "w%s@example.com" % stamp, "password": "short"})
check("short password refused", status == 400, status)

status, junk = call("/api/signup", "POST", {"email": {"nested": 1}, "password": ["x"]})
check("a body with the wrong types is a 400, not a 500", status == 400, (status, junk))

status, junk = call("/api/login", "POST", {"email": [1, 2], "password": {"a": 1}})
check("login with wrong types is refused cleanly", status in (400, 401, 429), (status, junk))

status, bad = call("/api/login", "POST", {"email": student_a, "password": "wrong-pass"})
check("wrong password refused", status == 401, status)

status, login = call("/api/login", "POST", {"email": student_a, "password": "student-pass-1"})
check("login on a second device works", status == 200 and login.get("token"), status)
token_a2 = login.get("token", "")

state = {"v": 1, "subject": "التاريخ الوطني", "topic": "أثر القناطر الخيرية على الزراعة",
         "sections": {"intro": {"text": "مقدمة حقيقية عن الموضوع", "state": "ready"},
                      "results": {"text": "", "state": "empty"}},
         "members": [{"name": "طالب أ"}]}
status, created = call("/api/projects", "POST", {"name": "مشروع التاريخ"}, token_a)
project_id = (created.get("project") or {}).get("id", "")
check("project created", status == 201 and project_id, created)

status, saved = call("/api/projects/" + project_id, "PUT", {"state": state, "version": 1}, token_a)
check("state saved", status == 200 and saved.get("version") == 2, saved)

status, fetched = call("/api/projects/" + project_id, "GET", token=token_a2)
got = (fetched.get("project") or {}).get("state") or {}
check("second device reads the same project", status == 200 and got.get("topic") == state["topic"],
      {"status": status, "topic": got.get("topic")})

status, conflict = call("/api/projects/" + project_id, "PUT", {"state": state, "version": 1}, token_a2)
check("stale version refused with the newer copy", status == 409 and (conflict.get("project") or {}).get("id") == project_id,
      status)

status, listing = call("/api/projects", token=token_a)
check("project appears in the student's list", status == 200 and any(p["id"] == project_id for p in listing.get("projects", [])),
      len(listing.get("projects", [])))

status, signup_b = call("/api/signup", "POST", {"email": student_b, "password": "student-pass-2"})
token_b = signup_b.get("token", "")
status, peek = call("/api/projects/" + project_id, "GET", token=token_b)
check("another student cannot open the project", status == 404, status)
status, listing_b = call("/api/projects", token=token_b)
check("another student's list is empty", status == 200 and listing_b.get("projects") == [], listing_b)

status, admin_denied = call("/api/admin/overview", token=token_a)
check("admin views refuse a student", status == 403, status)

status, anon = call("/api/projects")
check("projects require a session", status == 401, status)

if DO_GENERATE:
    status, gen = call("/api/generate", "POST",
                       {"messages": [{"role": "system", "content": "أجب بالعربية في جملة واحدة."},
                                     {"role": "user", "content": "اكتب جملة واحدة عن نهر النيل."}],
                        "max_tokens": 120}, token_a)
    ok = status == 200 and len(str(gen.get("text") or "").strip()) > 5
    check("real generation through the key pool", ok, {"status": status, "provider": gen.get("provider"),
                                                       "text": str(gen.get("text"))[:120], "error": gen.get("error")})
    status, me = call("/api/me", token=token_a)
    check("usage counted after a call", status == 200 and me.get("calls_today", 0) >= 1, me.get("calls_today"))

print("\n%d passed, %d failed" % (len(PASSED), len(FAILED)))
if FAILED:
    print("failed: " + ", ".join(FAILED))
    sys.exit(1)
