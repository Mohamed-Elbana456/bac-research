#!/usr/bin/env python3
"""Owner-panel controls, over HTTP, against a running server.

Run: python3 test/admin_test.py http://127.0.0.1:8123 owner@example.com 'owner-password'

It signs up a throwaway student, then proves every owner control on that student
and deletes it at the end. It refuses a remote target unless --allow-prod is
passed, for the same reason backend_test.py does: it writes real rows.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8123").rstrip("/")
OWNER_EMAIL = sys.argv[2] if len(sys.argv) > 2 else os.environ.get("OWNER_EMAIL", "")
OWNER_PASSWORD = sys.argv[3] if len(sys.argv) > 3 else os.environ.get("BOOTSTRAP_OWNER_PASSWORD", "")
PASSED, FAILED = [], []

_LOCAL = ("127.0.0.1", "localhost", "0.0.0.0")
if not any(h in BASE for h in _LOCAL) and "--allow-prod" not in sys.argv:
    sys.exit("refusing to run against %s: this suite creates and deletes student rows.\n"
             "Pass --allow-prod if you really mean to do that on that database." % BASE)


def call(path, method="GET", body=None, token=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            payload = resp.read().decode()
            try:
                return resp.status, json.loads(payload or "{}")
            except Exception:
                return resp.status, {"raw": payload[:400]}
    except urllib.error.HTTPError as err:
        payload = err.read().decode()
        try:
            return err.code, json.loads(payload or "{}")
        except Exception:
            return err.code, {"raw": payload[:400]}


def check(name, ok, detail=""):
    (PASSED if ok else FAILED).append(name)
    print(("PASS  " if ok else "FAIL  ") + name + (("  — " + str(detail)[:300]) if detail else ""))


stamp = os.urandom(3).hex()
student = "adm%s@example.com" % stamp
password = "student-pass-1"

status, owner = call("/api/login", "POST", {"email": OWNER_EMAIL, "password": OWNER_PASSWORD})
check("owner signs in", status == 200 and owner.get("owner"), status)
otok = owner.get("token", "")

status, signup = call("/api/signup", "POST", {"email": student, "password": password})
check("a test student exists", status == 201 and signup.get("token"), status)
stok = signup.get("token", "")
sid = (signup.get("student") or {}).get("id", "")

status, me = call("/api/me", token=stok)
check("the student can read their own session", status == 200, status)

# ---- a student token reaches nothing under /api/admin
for route, method in [("/api/admin/overview", "GET"), ("/api/admin/settings", "GET"),
                      ("/api/admin/actions", "GET"), ("/api/admin/export", "GET")]:
    status, _ = call(route, method, token=stok)
    check("student token refused on " + route, status == 403, status)
status, _ = call("/api/admin/students/%s/delete" % sid, "POST", {"confirm_email": student}, token=stok)
check("student token cannot delete an account", status == 403, status)
status, _ = call("/api/admin/settings", "POST", {"patch": {"signups_open": False}}, token=stok)
check("student token cannot change settings", status == 403, status)

# ---- settings
status, before = call("/api/admin/settings", token=otok)
check("owner reads settings", status == 200 and "settings" in before, status)
original = (before.get("settings") or {})
status, changed = call("/api/admin/settings", "POST", {"patch": {"words_target": 4300, "words_min": 3200}}, token=otok)
check("owner changes the word target", status == 200 and (changed.get("settings") or {}).get("words_target") == 4300,
      changed.get("errors"))
status, public = call("/api/settings")
check("the public settings the generator reads carry the change",
      public.get("words_target") == 4300 and public.get("words_min") == 3200, public)
status, bad = call("/api/admin/settings", "POST", {"patch": {"words_min": 10}}, token=otok)
check("a value outside its range is refused", status == 400 and bad.get("errors"), bad)
status, bad = call("/api/admin/settings", "POST", {"patch": {"words_min": 9000, "words_max": 4000}}, token=otok)
check("an impossible window is refused", status == 400 and any("words_min" in e for e in bad.get("errors", [])), bad)
status, after_bad = call("/api/admin/settings", token=otok)
check("a refused patch leaves the stored settings untouched",
      (after_bad.get("settings") or {}).get("words_min") == 3200, (after_bad.get("settings") or {}).get("words_min"))
call("/api/admin/settings", "POST", {"patch": {"words_min": original.get("words_min", 3000),
                                               "words_target": original.get("words_target", 3800)}}, token=otok)

# ---- per-student cap
status, capped = call("/api/admin/students/%s/cap" % sid, "POST", {"cap": 7}, token=otok)
check("owner sets a per-student cap", status == 200 and capped.get("cap") == 7, capped)
status, detail = call("/api/admin/students/" + sid, token=otok)
check("the student page shows the new cap", (detail.get("cap") == 7 and (detail.get("student") or {}).get("daily_cap") == 7), detail.get("cap"))
status, capped = call("/api/admin/students/%s/cap" % sid, "POST", {"cap": "default"}, token=otok)
check("the cap can go back to the default", status == 200 and capped.get("cap") is None, capped)

# ---- block / unblock
status, blocked = call("/api/admin/students/%s/status" % sid, "POST", {"status": "blocked"}, token=otok)
check("owner blocks the student", status == 200 and blocked.get("status") == "blocked", blocked)
status, _ = call("/api/me", token=stok)
check("a blocked student's session stops working at once", status == 401, status)
status, login_blocked = call("/api/login", "POST", {"email": student, "password": password})
check("a blocked student cannot sign in", status == 403 and login_blocked.get("code") == "disabled", login_blocked)
status, unblocked = call("/api/admin/students/%s/status" % sid, "POST", {"status": "active"}, token=otok)
check("owner unblocks", status == 200 and unblocked.get("status") == "active", unblocked)
status, login = call("/api/login", "POST", {"email": student, "password": password})
check("the student can sign in again", status == 200 and login.get("token"), status)
stok = login.get("token", "")

# ---- password reset
status, reset = call("/api/admin/students/%s/password" % sid, "POST", {}, token=otok)
new_password = reset.get("password") or ""
check("owner resets the password and is shown the new one once",
      status == 200 and len(new_password) >= 8 and reset.get("generated") is True, status)
status, _ = call("/api/me", token=stok)
check("the reset closes the student's open sessions", status == 401, status)
status, old_login = call("/api/login", "POST", {"email": student, "password": password})
check("the old password no longer works", status == 401, old_login.get("code"))
status, new_login = call("/api/login", "POST", {"email": student, "password": new_password})
check("the new password works", status == 200 and new_login.get("token"), status)
stok = new_login.get("token", "")

# ---- projects: list, read, delete
state = {"v": 1, "subject": "التاريخ الوطني", "topic": "أثر القناطر الخيرية على الزراعة",
         "sections": {"intro": {"text": "مقدمة حقيقية عن الموضوع " * 20, "state": "ready"}}}
status, created = call("/api/projects", "POST", {"name": "مشروع اختبار", "state": state}, token=stok)
pid = ((created.get("project") or {}).get("id")) or ""
check("the student has a project", status == 201 and pid, status)
status, listing = call("/api/admin/students/" + sid, token=otok)
check("owner sees the student's project", status == 200 and any(p["project_id"] == pid for p in listing.get("sections", [])), status)
status, proj = call("/api/admin/projects/" + pid, token=otok)
text = (((proj.get("state") or {}).get("sections") or {}).get("intro") or {}).get("text", "")
check("owner reads the project's contents",
      status == 200 and "مقدمة حقيقية" in text and (proj.get("student") or {}).get("email") == student,
      (status, len(text), (proj.get("student") or {}).get("email")))
status, _ = call("/api/admin/projects/%s/delete" % pid, "POST", {}, token=otok)
check("deleting a project needs the confirm flag", status == 400, status)
status, _ = call("/api/admin/projects/%s/delete" % pid, "POST", {"confirm": True}, token=otok)
check("owner deletes the project", status == 200, status)
status, listing = call("/api/projects", token=stok)
check("the project is gone from the student's list", status == 200 and not any(p["id"] == pid for p in listing.get("projects", [])), status)

# ---- export
req = urllib.request.Request(BASE + "/api/admin/export", method="GET")
req.add_header("Authorization", "Bearer " + otok)
with urllib.request.urlopen(req, timeout=120) as resp:
    raw = resp.read().decode()
    disp = resp.headers.get("Content-Disposition") or ""
exported = json.loads(raw)
check("export is a file the browser saves", "attachment" in disp and "munjez-export" in disp, disp)
check("export carries the students and the audit log",
      any(s["email"] == student for s in exported.get("students", [])) and len(exported.get("admin_actions", [])) > 0,
      list(exported.keys()))

# ---- signups: open, invite code, closed
def signup(email, code=None):
    body = {"email": email, "password": "student-pass-1"}
    if code is not None:
        body["code"] = code
    return call("/api/signup", "POST", body)


def arabic(text):
    return any("\u0600" <= ch <= "\u06FF" for ch in (text or ""))


status, _ = call("/api/admin/settings", "POST", {"patch": {"signups_mode": "code"}}, token=otok)
check("owner switches signups to invite codes", status == 200, status)
status, nocode = signup("nocode%s@example.com" % stamp)
check("a signup without a code is refused, in Arabic",
      status == 403 and nocode.get("code") == "invite_required" and arabic(nocode.get("error")), nocode)

status, made = call("/api/admin/invites", "POST", {"max_uses": 1, "note": "اختبار"}, token=otok)
code = ((made.get("invite") or {}).get("code")) or ""
check("owner creates an invite code", status == 201 and bool(code), made)

status, ok = signup("code%s@example.com" % stamp, code)
check("a signup with a valid code works", status == 201 and ok.get("token"), ok)
coded_id = ((ok.get("student") or {}).get("id")) or ""

status, reuse = signup("reuse%s@example.com" % stamp, code)
check("the same code is refused once it is used up",
      status == 403 and reuse.get("code") == "invite_required" and "خلص" in (reuse.get("error") or ""), reuse)

status, bad = signup("wrong%s@example.com" % stamp, "ZZZZ-ZZZZ")
check("an unknown code is refused", status == 403 and "مش موجود" in (bad.get("error") or ""), bad)

status, exp = call("/api/admin/invites", "POST", {"expires_minutes": 1}, token=otok)
exp_code = ((exp.get("invite") or {}).get("code")) or ""
check("a code can be created with an expiry", status == 201 and bool(exp_code), exp)
time.sleep(62)
status, expired = signup("exp%s@example.com" % stamp, exp_code)
check("an expired code is refused", status == 403 and "انتهت" in (expired.get("error") or ""), expired)

status, rev = call("/api/admin/invites", "POST", {"max_uses": 3}, token=otok)
rev_code = ((rev.get("invite") or {}).get("code")) or ""
status, _ = call("/api/admin/invites/%s/revoke" % rev_code, "POST", {}, token=otok)
check("owner revokes a code", status == 200, status)
status, revoked = signup("rev%s@example.com" % stamp, rev_code)
check("a revoked code is refused", status == 403 and "ملغي" in (revoked.get("error") or ""), revoked)

status, listing = call("/api/admin/invites", token=otok)
rows = {r["code"]: r for r in listing.get("invites", [])}
check("the panel lists codes with their uses",
      rows.get(code, {}).get("uses") == 1 and int(rows.get(rev_code, {}).get("revoked") or 0) == 1,
      rows.get(code))

status, _ = call("/api/admin/settings", "POST", {"patch": {"signups_mode": "closed"}}, token=otok)
status, closed = signup("closed%s@example.com" % stamp)
check("with signups off every signup is refused",
      status == 403 and closed.get("code") == "signups_closed", closed)
status, _ = call("/api/admin/settings", "POST", {"patch": {"signups_mode": "open"}}, token=otok)
status, reopened = signup("open%s@example.com" % stamp)
check("signups work again once reopened", status == 201, status)
reopen_id = ((reopened.get("student") or {}).get("id")) or ""
if reopen_id:
    call("/api/admin/students/%s/delete" % reopen_id,
         "POST", {"confirm_email": "open%s@example.com" % stamp}, token=otok)
if coded_id:
    call("/api/admin/students/%s/delete" % coded_id,
         "POST", {"confirm_email": "code%s@example.com" % stamp}, token=otok)

# ---- delete the student, with its two confirms
status, _ = call("/api/admin/students/%s/delete" % sid, "POST", {}, token=otok)
check("deleting a student needs the typed email", status == 400, status)
status, _ = call("/api/admin/students/%s/delete" % sid, "POST", {"confirm_email": "wrong@example.com"}, token=otok)
check("the wrong email is refused", status == 400, status)
status, deleted = call("/api/admin/students/%s/delete" % sid, "POST", {"confirm_email": student}, token=otok)
check("owner deletes the student with the right email", status == 200 and deleted.get("deleted"), deleted)
status, gone = call("/api/login", "POST", {"email": student, "password": new_password})
check("the deleted account cannot sign in", status == 401, status)
status, _ = call("/api/admin/students/" + sid, token=otok)
check("the deleted student is gone from the panel", status == 404, status)

# ---- the owner account is protected
status, self_delete = call("/api/admin/students/" + ((owner.get("student") or {}).get("id") or "x") + "/delete",
                           "POST", {"confirm_email": OWNER_EMAIL}, token=otok)
check("the owner account cannot be deleted", status == 400 and self_delete.get("code") == "cannot_delete_owner", self_delete)

# ---- the audit log holds every change with before and after
status, actions = call("/api/admin/actions?limit=200", token=otok)
rows = actions.get("actions") or []
names = [r.get("action") for r in rows]
for wanted in ("student:cap", "student:status", "student:password", "project:delete", "student:delete",
               "setting:words_target", "setting:signups_mode", "invite:create", "invite:use", "invite:revoke"):
    check("audit log has " + wanted, wanted in names, names[:12])
student_delete = [r for r in rows if r.get("action") == "student:delete"]
check("the delete row names who did it and from what to what",
      bool(student_delete) and student_delete[0].get("actor") == OWNER_EMAIL
      and student_delete[0].get("target") == student, student_delete[:1])

print()
print("%d passed, %d failed" % (len(PASSED), len(FAILED)))
sys.exit(1 if FAILED else 0)
