#!/usr/bin/env python3
"""Field by field, state by state: the whole surface, not just the failures we hit.

Run against a fresh local server:

  OWNER_EMAIL=owner@test.local BOOTSTRAP_OWNER_PASSWORD=owner-pass-123 \
  SIGNUP_PER_HOUR=500 ERROR_REPORT_KEY=test-key PORT=8140 python3 app.py
  python3 test/matrix_test.py http://127.0.0.1:8140 owner@test.local owner-pass-123

Every check names the field or state it covers, so the output doubles as the
coverage list. A failure here is a defect: a 500 where a 400 belongs, a limit
that does not hold, a button whose route does not do what it says, or a number
that does not match the database.
"""
import http.client
import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8140").rstrip("/")
OWNER_EMAIL = sys.argv[2] if len(sys.argv) > 2 else os.environ.get("OWNER_EMAIL", "")
OWNER_PASSWORD = sys.argv[3] if len(sys.argv) > 3 else os.environ.get("BOOTSTRAP_OWNER_PASSWORD", "")
PASSED, FAILED = [], []

if not any(h in BASE for h in ("127.0.0.1", "localhost", "0.0.0.0")) and "--allow-prod" not in sys.argv:
    sys.exit("refusing to run against %s: it writes and deletes rows." % BASE)


def call(path, method="GET", body=None, token=None, headers=None, raw=False):
    data = None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            payload = resp.read()
            if raw:
                return resp.status, payload
            try:
                return resp.status, json.loads(payload or b"{}")
            except Exception:
                return resp.status, {"raw": payload[:200]}
    except urllib.error.HTTPError as err:
        payload = err.read()
        if raw:
            return err.code, payload
        try:
            return err.code, json.loads(payload or b"{}")
        except Exception:
            return err.code, {"raw": payload[:200]}


def check(name, ok, detail=""):
    (PASSED if ok else FAILED).append(name)
    print(("PASS  " if ok else "FAIL  ") + name + (("  — " + str(detail)[:240]) if detail else ""))


def is_4xx(status):
    return 400 <= status < 500


stamp = os.urandom(3).hex()
status, owner = call("/api/login", "POST", {"email": OWNER_EMAIL, "password": OWNER_PASSWORD})
otok = owner.get("token", "")
check("owner login: 200 with a token", status == 200 and bool(otok), status)

# ============================================================ public surface
status, body = call("/", "GET", raw=True)
check("GET /: a person gets a page, not machine JSON", status == 200 and body[:15].lower().startswith(b"<!doctype html>"), body[:40])
status, body = call("/api/health", "GET")
check("GET /api/health: no key material in the body", status == 200 and not any(k in json.dumps(body).lower() for k in ("sk-", "password", "secret")), list(body.keys())[:8])
status, body = call("/api/settings", "GET")
check("GET /api/settings: the generator's numbers, no owner data", status == 200 and "signups_mode" in body and "owner" not in body, list(body.keys()))
status, _ = call("/api/nope", "GET")
check("unknown route: 404, not a crash", status == 404, status)
status, _ = call("/api/health", "POST", {})
check("wrong method on a GET route: 404/405, not 500", status in (404, 405), status)

# ============================================================ signup fields
def signup(email=None, password="student-pass-1", code=None, headers=None):
    body = {}
    if email is not None:
        body["email"] = email
    if password is not None:
        body["password"] = password
    if code is not None:
        body["code"] = code
    return call("/api/signup", "POST", body, headers=headers)

cases = [
    ("signup: missing email", signup(email=None), 400, "bad_email"),
    ("signup: empty email", signup(email=""), 400, "bad_email"),
    ("signup: email with spaces", signup(email="  a b@example.com "), 400, "bad_email"),
    ("signup: email as a number", signup(email=12345), 400, "bad_email"),
    ("signup: email 1MB long", signup(email="a" * 1000000 + "@example.com"), 400, "bad_email"),
    ("signup: password missing", signup(email="p%s@example.com" % stamp, password=None), 400, "weak_password"),
    ("signup: password 7 chars", signup(email="p%s@example.com" % stamp, password="1234567"), 400, "weak_password"),
    ("signup: password as a list", signup(email="p%s@example.com" % stamp, password=["x"]), 400, "weak_password"),
    ("signup: password 500 chars", signup(email="p%s@example.com" % stamp, password="x" * 500), 400, "weak_password"),
]
for name, (st, bd), want, code in cases:
    check(name + " -> " + str(want) + " " + code, st == want and bd.get("code") == code, (st, bd.get("code")))
status, made = call("/api/signup", "POST", {"email": "m%s@example.com" % stamp, "password": "student-pass-1"})
atok = made.get("token", "")
aid = (made.get("student") or {}).get("id", "")
check("signup: a normal Arabic-adjacent email works", status == 201 and bool(atok), status)
status, dup = call("/api/signup", "POST", {"email": "M%s@example.com" % stamp, "password": "student-pass-1"})
check("signup: the same email in different case is the same account", status == 409, (status, dup.get("code")))
status, dup2 = call("/api/signup", "POST", {"email": "m%s@example.com" % stamp, "password": "student-pass-1"})
check("signup: double submit does not create a second account", status == 409, status)

# ============================================================ login fields
for name, body, want in [
    ("login: missing both", {}, 400),
    ("login: empty strings", {"email": "", "password": ""}, 400),
    ("login: email as object", {"email": {"a": 1}, "password": "student-pass-1"}, 401),
    ("login: password as object", {"email": "m%s@example.com" % stamp, "password": {"a": 1}}, 401),
    ("login: 1MB password", {"email": "m%s@example.com" % stamp, "password": "x" * 1000000}, 401),
]:
    st, bd = call("/api/login", "POST", body)
    check(name + ": refused cleanly", is_4xx(st), (st, bd.get("code")))

# ============================================================ sessions
status, me = call("/api/me", token=atok)
check("session: /api/me returns the student and never the hash", status == 200 and "pass_hash" not in json.dumps(me), list((me.get("student") or {}).keys()))
status, _ = call("/api/me", token="not-a-token")
check("session: a made-up token is 401", status == 401, status)
status, second = call("/api/login", "POST", {"email": "m%s@example.com" % stamp, "password": "student-pass-1"})
btok2 = second.get("token", "")
check("session: a second device gets its own token and the first still works",
      bool(btok2) and call("/api/me", token=atok)[0] == 200, btok2[:8])
status, _ = call("/api/logout", "POST", {}, token=btok2)
check("logout: 200", status == 200, status)
status, _ = call("/api/me", token=btok2)
check("logout: the token is dead on the server afterwards", status == 401, status)
status, _ = call("/api/me", token=atok)
check("logout: the other device is untouched", status == 200, status)

# ============================================================ projects: empty and first run
status, listing = call("/api/projects", token=atok)
check("projects: a brand new student sees an empty list, not an error",
      status == 200 and listing.get("projects") == [], listing)
status, _ = call("/api/projects/doesnotexist", "GET", token=atok)
check("projects: an unknown id is 404", status == 404, status)
status, created = call("/api/projects", "POST", {"name": "", "state": {}}, token=atok)
pid = ((created.get("project") or {}).get("id")) or ""
check("projects: an empty name still creates a project the student can open", status == 201 and bool(pid), status)
status, _ = call("/api/projects", "POST", {"name": "x" * 5000, "state": {"topic": "t" * 5000}}, token=atok)
check("projects: a 5000-char name and topic are accepted, trimmed, not a 500", status == 201, status)
status, detail = call("/api/projects/" + pid, token=atok)
check("projects: the new project opens with its own empty state", status == 200 and (detail.get("project") or {}).get("state") == {}, detail)

# ============================================================ saving: versions, long sections, unicode
state = {"v": 1, "topic": "أثر القناطر على الزراعة", "subject": "التاريخ الوطني",
         "sections": {"intro": {"text": "مقدمة " * 4000, "state": "ready"}}}
status, saved = call("/api/projects/" + pid, "PUT", {"state": state, "version": 1}, token=atok)
check("save: an Arabic topic and a 24k-char section save fine", status == 200 and saved.get("version") == 2, (status, saved.get("version")))
status, stale = call("/api/projects/" + pid, "PUT", {"state": state, "version": 1}, token=atok)
check("save: a stale version is 409 and hands back the newer copy", status == 409 and (stale.get("project") or {}).get("id") == pid, status)
status, badstate = call("/api/projects/" + pid, "PUT", {"state": "not an object", "version": 2}, token=atok)
check("save: a state that is not an object is refused", is_4xx(status), (status, badstate.get("code")))
status, badver = call("/api/projects/" + pid, "PUT", {"state": {}, "version": "abc"}, token=atok)
check("save: a version that is not a number is refused", is_4xx(status), status)
status, missing = call("/api/projects/" + pid, "PUT", {"version": 2}, token=atok)
check("save: a missing state is refused, not stored as null", is_4xx(status), status)
status, mixed = call("/api/projects/" + pid, "PUT",
                     {"state": {"topic": "English topic", "subject": "اللغة الإنجليزية", "sections": {"en_a": {"text": "Mixed عربي English text", "state": "ready"}}},
                      "version": 2}, token=atok)
check("save: Arabic and English in the same section save fine", status == 200, status)
status, mid = call("/api/projects/" + pid, "PUT",
                   {"state": {"sections": {"intro": {"text": "", "state": "run"}, "results": {"text": "x", "state": "ready"}}}, "version": 3},
                   token=atok)
check("save: a project caught mid-generation (a section in 'run') saves and reads back", status == 200, status)

# ============================================================ rename, delete, double submit
status, _ = call("/api/projects/%s/rename" % pid, "POST", {"name": ""}, token=atok)
check("rename: an empty name is allowed and does not crash", status == 200, status)
status, _ = call("/api/projects/%s/rename" % pid, "POST", {"name": "y" * 5000}, token=atok)
check("rename: a 5000-char name is trimmed, not refused", status == 200, status)
status, _ = call("/api/projects/" + pid, "DELETE", token=atok)
check("delete: first call deletes", status == 200, status)
status, _ = call("/api/projects/" + pid, "DELETE", token=atok)
check("delete: double submit is a clean 404, not a 500", status == 404, status)
status, _ = call("/api/projects/%s" % pid, "GET", token=atok)
check("delete: the project is gone afterwards", status == 404, status)
status, _ = call("/api/projects/%s/rename" % pid, "POST", {"name": "x"}, token=atok)
check("delete: renaming a deleted project is 404", status == 404, status)

# ============================================================ a save must not wipe the name
status, named = call("/api/projects", "POST", {"name": "QA-ALPHA-ONLY", "state": {}}, token=atok)
named_id = ((named.get("project") or {}).get("id")) or ""
status, _ = call("/api/projects/" + named_id, "PUT", {"state": {"sections": {}}, "version": 1}, token=atok)
status, after = call("/api/projects/" + named_id, token=atok)
check("a save that carries no name keeps the stored name",
      ((after.get("project") or {}).get("name")) == "QA-ALPHA-ONLY",
      (after.get("project") or {}).get("name"))
status, _ = call("/api/projects/" + named_id, "PUT", {"state": {"topic": "موضوع جديد"}, "version": 2}, token=atok)
status, after = call("/api/projects/" + named_id, token=atok)
check("and a save with a topic but no name still keeps the name",
      ((after.get("project") or {}).get("name")) == "QA-ALPHA-ONLY",
      (after.get("project") or {}).get("name"))

# ============================================================ generate field limits
for name, body, code in [
    ("generate: no messages", {"max_tokens": 100}, "bad_request"),
    ("generate: messages not a list", {"messages": "hello"}, "bad_request"),
    ("generate: a message without content", {"messages": [{"role": "user"}]}, "bad_request"),
    ("generate: content that is a number", {"messages": [{"content": 5}]}, "bad_request"),
    ("generate: 61 messages", {"messages": [{"content": "x"}] * 61}, "prompt_too_big"),
    ("generate: max_tokens as a word falls back to the default, never a 500", {"messages": [{"content": "x"}], "max_tokens": "lots"}, None),
]:
    st, bd = call("/api/generate", "POST", body, token=atok)
    ok = (st != 500) if code is None else (is_4xx(st) and bd.get("code") == code)
    check(name, ok, (st, bd.get("code")))

# generate must not take another student's project id
status, other = call("/api/signup", "POST", {"email": "o%s@example.com" % stamp, "password": "student-pass-1"})
otok2 = other.get("token", "")
status, gen = call("/api/generate", "POST",
                   {"messages": [{"content": "اكتب سطر"}], "max_tokens": 100, "project_id": named_id}, token=otok2)
check("generate with another student's project id is 404, not a charged call",
      status == 404 and gen.get("code") == "not_found", (status, gen.get("code")))

# ============================================================ the owner panel, every control
status, ov = call("/api/admin/overview", token=otok)
check("panel: overview lists students with a cap and a status", status == 200 and all("cap" in s and "status" in s for s in ov.get("students", [])), status)
status, _ = call("/api/admin/overview", token=atok)
check("panel: a student token is refused on overview", status == 403, status)

status, sd = call("/api/admin/students/" + aid, token=otok)
check("panel: the student page carries projects, usage and the effective cap", status == 200 and "cap" in sd and "usage" in sd, list(sd.keys()))
status, _ = call("/api/admin/students/nosuchid", token=otok)
check("panel: an unknown student is 404", status == 404, status)

status, _ = call("/api/admin/students/%s/status" % aid, "POST", {"status": "weird"}, token=otok)
check("panel: an unknown status value is refused", status == 400, status)
status, _ = call("/api/admin/students/%s/cap" % aid, "POST", {"cap": 0}, token=otok)
check("panel: a cap of 0 is refused (it would lock the student out silently)", status == 400, status)
status, _ = call("/api/admin/students/%s/cap" % aid, "POST", {"cap": -5}, token=otok)
check("panel: a negative cap is refused", status == 400, status)
status, _ = call("/api/admin/students/%s/cap" % aid, "POST", {"cap": 999999}, token=otok)
check("panel: a cap above the allowed range is refused", status == 400, status)
status, capped = call("/api/admin/students/%s/cap" % aid, "POST", {"cap": 25}, token=otok)
status2, capped2 = call("/api/admin/students/%s/cap" % aid, "POST", {"cap": 25}, token=otok)
check("panel: setting the same cap twice is idempotent", status == 200 and status2 == 200 and capped.get("cap") == capped2.get("cap") == 25, (status, status2))
status, _ = call("/api/admin/students/%s/password" % aid, "POST", {"password": "short"}, token=otok)
check("panel: a too-short new password is refused", status == 400, status)
status, pw = call("/api/admin/students/%s/password" % aid, "POST", {}, token=otok)
check("panel: a generated password is 12 characters and marked generated", status == 200 and pw.get("generated") is True and len(pw.get("password") or "") == 12, status)
status, _ = call("/api/admin/students/%s/delete" % aid, "POST", {"confirm_email": "wrong@example.com"}, token=otok)
check("panel: deleting with the wrong email is refused", status == 400, status)
status, _ = call("/api/admin/students/%s/delete" % aid, "POST", {"confirm_email": "m%s@example.com" % stamp}, token=otok)
check("panel: deleting with the right email works", status == 200, status)
status, _ = call("/api/admin/students/%s/delete" % aid, "POST", {"confirm_email": "m%s@example.com" % stamp}, token=otok)
check("panel: deleting twice is a clean 404, not a 500", status == 404, status)

# ============================================================ invite codes, every field
for name, body, want in [
    ("invite: max_uses 0 means unlimited", {"max_uses": 0}, 201),
    ("invite: max_uses negative refused", {"max_uses": -1}, 400),
    ("invite: max_uses 5001 refused", {"max_uses": 5001}, 400),
    ("invite: expiry 0 days means never", {"expires_days": 0}, 201),
    ("invite: expiry 4000 days refused", {"expires_days": 4000}, 400),
    ("invite: expiry as a word refused", {"expires_days": "soon"}, 400),
    ("invite: a 500-char note is trimmed", {"note": "n" * 500}, 201),
]:
    st, bd = call("/api/admin/invites", "POST", body, token=otok)
    check(name, st == want, (st, bd.get("code") or bd.get("errors")))
status, made_code = call("/api/admin/invites", "POST", {"max_uses": 1}, token=otok)
code = ((made_code.get("invite") or {}).get("code")) or ""
status, _ = call("/api/admin/invites/%s/revoke" % code, "POST", {}, token=otok)
status2, _ = call("/api/admin/invites/%s/revoke" % code, "POST", {}, token=otok)
check("invite: revoking twice is idempotent", status == 200 and status2 == 200, (status, status2))
status, _ = call("/api/admin/invites/NOPE-NOPE/revoke", "POST", {}, token=otok)
check("invite: revoking an unknown code is 404", status == 404, status)

# ============================================================ settings: types and coherence
status, _ = call("/api/admin/settings", "POST", {"patch": {"signups_mode": "sometimes"}}, token=otok)
check("settings: an unknown signups mode is refused", status == 400, status)
status, _ = call("/api/admin/settings", "POST", {"patch": {"words_target": "many"}}, token=otok)
check("settings: a word target that is not a number is refused", status == 400, status)
status, _ = call("/api/admin/settings", "POST", {"patch": {"sheets_max": 4, "sheets_min": 20}}, token=otok)
check("settings: a sheet window that cannot exist is refused", status == 400, status)
status, after = call("/api/admin/settings", token=otok)
check("settings: a refused patch changed nothing", (after.get("settings") or {}).get("sheets_min") == 15, (after.get("settings") or {}).get("sheets_min"))
status, _ = call("/api/admin/settings", "POST", {"patch": {"section_words": 3000}}, token=otok)
check("settings: a section length above the allowed range is refused", status == 400, status)
status, _ = call("/api/admin/settings", "POST", {"patch": {"run_max_parts": 500}}, token=otok)
check("settings: a run cap above the allowed range is refused", status == 400, status)

# ============================================================ the numbers match the database
status, exported = call("/api/admin/export", token=otok, raw=True)
exported = json.loads(exported)
status, ov = call("/api/admin/overview", token=otok)
live_projects = [p for p in exported.get("projects", []) if not p.get("deleted")]
check("numbers: the panel's project count matches the export",
      sum(s["projects"] for s in ov["students"]) == len(live_projects),
      (sum(s["projects"] for s in ov["students"]), len(live_projects)))
check("numbers: the panel's student count matches the export",
      len(ov["students"]) == len(exported.get("students", [])),
      (len(ov["students"]), len(exported.get("students", []))))
check("numbers: the export never carries a password hash",
      "pass_hash" not in json.dumps(exported), "pass_hash" in json.dumps(exported))
status, usage = call("/api/admin/usage", token=otok)
check("numbers: the usage view answers for a day with no rows", status == 200 and isinstance(usage.get("rows"), list), status)

# an unauthenticated admin POST with a body must not poison the connection
host2 = BASE.split("//", 1)[1].split("/")[0]
conn2 = http.client.HTTPConnection(host2, timeout=30)
try:
    conn2.request("POST", "/api/admin/settings", body=json.dumps({"patch": {"signups_mode": "closed"}}),
                  headers={"Content-Type": "application/json"})
    r1 = conn2.getresponse(); r1.read()
    conn2.request("POST", "/api/admin/settings", body=json.dumps({"patch": {"signups_mode": "closed"}}),
                  headers={"Content-Type": "application/json"})
    r2 = conn2.getresponse(); r2.read()
    conn2.request("GET", "/api/settings")
    r3 = conn2.getresponse(); r3.read()
    check("an unauthenticated admin POST does not break the next request on the connection",
          r1.status == 401 and r2.status == 401 and r3.status == 200, (r1.status, r2.status, r3.status))
finally:
    conn2.close()

# ============================================================ export shape
status, body = call("/api/admin/export?assets=1", token=otok, raw=True)
check("export: with assets it is still JSON and still one file", status == 200 and body[:1] == b"{", status)
status, fresh = call("/api/signup", "POST", {"email": "x%s@example.com" % stamp, "password": "student-pass-1"})
xtok = fresh.get("token", "")
status, _ = call("/api/admin/export", token=xtok)
check("export: a student token is refused", status == 403, status)
status, _ = call("/api/capacity", token=xtok)
check("capacity: a student token is refused (the pool picture is the owner's)", status == 403, status)
status, health = call("/api/health")
check("health: a bare status, nothing about the deployment",
      status == 200 and set(health.keys()) <= {"ok"}, list(health.keys()))
status, _ = call("/api/admin/status", token=xtok)
check("status: a student token cannot read the operational picture", status == 403, status)
status, ops = call("/api/admin/status", token=otok)
check("status: the owner can", status == 200 and "keys" in ops and "queue" in ops, list(ops.keys()))

# ---- nothing public may name a person or a provider
provider_names = ["gemini", "groq", "openrouter", "cohere", "cloudflare", "cerebras", "mistral", "sambanova", "together"]
public = ["/", "/api/health", "/api/settings", "/api/capacity", "/api/errors/feed", "/api/admin/overview", "/api/nope"]
leaks = []
for route in public:
    st, raw = call(route, "GET", raw=True)
    text = raw.decode("utf-8", "replace").lower()
    if "@" in text or any(name in text for name in provider_names):
        leaks.append((route, text[:120]))
check("no public endpoint names an email address or a provider", not leaks, leaks)
call("/api/admin/students/%s/delete" % ((fresh.get("student") or {}).get("id") or "x"), "POST",
     {"confirm_email": "x%s@example.com" % stamp}, token=otok)

print()
print("%d checks, %d failed" % (len(PASSED) + len(FAILED), len(FAILED)))
if FAILED:
    print("failed: " + "; ".join(FAILED))
sys.exit(1 if FAILED else 0)
