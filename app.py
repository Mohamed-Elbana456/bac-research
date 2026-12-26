#!/usr/bin/env python3
"""Munjez research backend.

A small, dependency-light HTTP service: accounts, server-side projects, and one
place where every model call goes so the free keys can be pooled and rotated.
It runs on MARFA as a Python project (Procfile -> python3 -u server/app.py) and
on a laptop with no setup beyond `python3 server/app.py`.
"""
import hmac
import json
import os
import threading
import re
import sys
import time
import traceback
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import admin as admin_views
import auth
import errlog
import projects
import settings as settings_mod
from config import Config
from db import Db
from pool import Busy, Pool
from genqueue import FairQueue, Job

CONFIG = Config()
DB = Db(CONFIG.database_url)
POOL = Pool(CONFIG, DB)
QUEUE = FairQueue(POOL, workers=CONFIG.workers)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
STARTED = time.time()

# ---------------------------------------------------------------- rate limits
# In-memory, per process: enough for the shape of attack that matters here, somebody guessing
# passwords or scripting signups. A restart forgets the counters, which is honest to say out loud.
_RATE = {}
_RATE_LOCK = threading.Lock()


def _peer_ip(handler):
    return handler.client_address[0] if handler.client_address else "unknown"


def _client_ip(handler):
    """The address to rate-limit by.

    A client writes its own X-Forwarded-For, and the FIRST entry is the one it
    wrote: keying on that let anyone reset the login and signup buckets with a
    fake header. A proxy appends the address it saw, so the entries on the right
    are the ones nobody can choose. TRUSTED_PROXY_HOPS says how many of them our
    own infrastructure added (1 on MARFA); anything further left is ignored, and
    at 0 the header is ignored completely and only the socket address counts.
    """
    hops = CONFIG.trusted_proxy_hops
    if hops <= 0:
        return _peer_ip(handler)
    parts = [p.strip() for p in (handler.headers.get("X-Forwarded-For") or "").split(",") if p.strip()]
    if len(parts) >= hops:
        return parts[-hops]
    return _peer_ip(handler)


def _prune(bucket, window, now):
    hits = [t for t in _RATE.get(bucket, []) if now - t < window]
    _RATE[bucket] = hits
    return hits


def rate_blocked(bucket, limit, window):
    """Look, charge nothing. A successful login must not count against the ceiling
    for that account, or a student who signs in on several devices locks himself out."""
    now = time.time()
    with _RATE_LOCK:
        return len(_prune(bucket, window, now)) >= limit


def rate_hit(bucket, window=300):
    now = time.time()
    with _RATE_LOCK:
        hits = _prune(bucket, window, now)
        hits.append(now)
        if len(_RATE) > 5000:
            for k in [k for k, v in list(_RATE.items()) if not v or now - v[-1] > window][:1000]:
                _RATE.pop(k, None)


def rate_limited(bucket, limit, window):
    """Check and charge in one step, for a route where every attempt is a bad one."""
    now = time.time()
    with _RATE_LOCK:
        hits = _prune(bucket, window, now)
        if len(hits) >= limit:
            return True
        hits.append(now)
        if len(_RATE) > 5000:
            for k in [k for k, v in list(_RATE.items()) if not v or now - v[-1] > window][:1000]:
                _RATE.pop(k, None)
    return False


def rate_response(handler, retry_after=60):
    return json_response(handler, 429, {"error": "too many attempts, wait a moment",
                                        "code": "rate_limited", "retry_after": retry_after,
                                        "counted_as": _client_ip(handler)})


# ---------------------------------------------------------------- helpers
def json_response(handler, status, payload):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


PAGE_ROOT = """<!DOCTYPE html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>مُنجِز</title>
<style>body{font:16px/1.8 system-ui,Tahoma,sans-serif;background:#f4f1ea;color:#16202e;margin:0;
display:flex;min-height:100vh;align-items:center;justify-content:center;padding:24px}
.card{background:#fff;border:1px solid #dcd6c8;border-radius:14px;padding:26px;max-width:520px}
h1{font-size:20px;margin:0 0 10px}p{margin:0 0 12px;color:#4b5563}
a{color:#b98b2f;font-weight:700}</style></head><body><div class="card">
<h1>مُنجِز — خادم المشروعات البحثية</h1>
<p>الخادم شغال. الصفحة اللي بتستخدمها الطلبة هنا:</p>
<p><a href="https://mohamed-elbana456.github.io/bac-research/">افتح أداة المشروعات</a></p>
<p>لوحة المالك: <a href="/admin">/admin</a> — وحالة الخدمة للفحص الآلي: <code>/api/health</code></p>
</div></body></html>"""


def html_response(handler, status, page):
    body = page.encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "text/html; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


def download_response(handler, filename, payload, content_type="application/json; charset=utf-8"):
    """A file the owner asked for, with the browser told to save it."""
    if not isinstance(payload, (bytes, bytearray)):
        payload = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    handler.send_response(200)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(payload)))
    handler.send_header("Content-Disposition", 'attachment; filename="%s"' % filename)
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(payload)


def cors_headers(handler):
    origin = handler.headers.get("Origin", "")
    if origin and (origin in CONFIG.origins or "*" in CONFIG.origins):
        handler.send_header("Access-Control-Allow-Origin", origin)
        handler.send_header("Vary", "Origin")
        handler.send_header("Access-Control-Allow-Credentials", "true")
    handler.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
    handler.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
    handler.send_header("Access-Control-Max-Age", "86400")


def session_of(handler):
    header = handler.headers.get("Authorization", "") or ""
    token = header[7:].strip() if header.lower().startswith("bearer ") else ""
    if not token:
        return None
    hashed = auth.token_hash(token, CONFIG.pepper)
    row = DB.one("SELECT s.id AS session_id, s.student_id, s.expires_at, st.email, st.status, st.daily_cap "
                 "FROM sessions s JOIN students st ON st.id = s.student_id WHERE s.token_hash = ?", (hashed,))
    if not row:
        return None
    if row["expires_at"] < auth.iso():
        DB.exec("DELETE FROM sessions WHERE id = ?", (row["session_id"],))
        return None
    if (row.get("status") or "active") != "active":
        return None
    DB.exec("UPDATE sessions SET last_seen_at = ? WHERE id = ?", (auth.iso(), row["session_id"]))
    return row


def require_student(handler):
    session = session_of(handler)
    if not session:
        json_response(handler, 401, {"error": "sign in first", "code": "unauthorized"})
        return None
    return session


def require_owner(handler, quiet=False):
    session = session_of(handler)
    if not session:
        if not quiet:
            json_response(handler, 401, {"error": "sign in first", "code": "unauthorized"})
        return None
    if (session["email"] or "").lower() != CONFIG.owner_email:
        if not quiet:
            json_response(handler, 403, {"error": "owner only", "code": "forbidden"})
        return None
    return session


def as_text(value, default=""):
    """A JSON field that must be a string. Anything else becomes the default,
    so a malformed body gets a 400 from the checks below instead of a 500."""
    return value if isinstance(value, str) else default


def as_int(value, default):
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return default


def read_json(handler):
    handler.body_read = True
    length = int(handler.headers.get("Content-Length") or 0)
    if length <= 0:
        return {}
    if length > CONFIG.max_body:
        raise ValueError("body too large")
    raw = handler.rfile.read(length)
    return json.loads(raw.decode("utf-8") or "{}")


_INFLIGHT = {}
_INFLIGHT_LOCK = threading.Lock()


def inflight_add(student_id, delta):
    """Calls a student has in flight right now.

    The usage row is only written when a call finishes, so checking the cap
    against it alone let a burst of parallel requests pass the same check and
    run past the ceiling. Reserving here closes that gap.
    """
    with _INFLIGHT_LOCK:
        n = _INFLIGHT.get(student_id, 0) + delta
        if n <= 0:
            _INFLIGHT.pop(student_id, None)
            return 0
        _INFLIGHT[student_id] = n
        return n


def inflight_get(student_id):
    with _INFLIGHT_LOCK:
        return _INFLIGHT.get(student_id, 0)


def calls_today(student_id):
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    row = DB.one("SELECT COALESCE(SUM(calls), 0) AS n FROM usage WHERE student_id = ? AND day = ?", (student_id, day))
    return int((row or {}).get("n") or 0)


def new_session(student_id, user_agent):
    token = auth.new_token()
    now = time.time()
    DB.exec("INSERT INTO sessions (id, student_id, token_hash, created_at, last_seen_at, expires_at, user_agent) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("s" + os.urandom(10).hex(), student_id, auth.token_hash(token, CONFIG.pepper),
             auth.iso(now), auth.iso(now),
             auth.iso(now + CONFIG.session_days * 86400), (user_agent or "")[:300]))
    return token


# ---------------------------------------------------------------- routes
def handle_signup(handler):
    body = read_json(handler)
    if rate_limited("signup:" + _client_ip(handler), CONFIG.signup_per_hour, 3600):
        return rate_response(handler, 600)
    mode = settings_mod.get(DB, "signups_mode")
    if mode == "closed":
        return json_response(handler, 403, {"error": "التسجيل مقفول دلوقتي - جرّب تاني بعدين",
                                            "code": "signups_closed"})
    email = auth.normalise_email(body.get("email"))
    password = as_text(body.get("password"))
    if not EMAIL_RE.match(email):
        return json_response(handler, 400, {"error": "that is not a valid email", "code": "bad_email"})
    if len(password) < 8 or len(password) > 200:
        # an unbounded password means hashing a megabyte per signup, which is a
        # cheap way to make the server do expensive work
        return json_response(handler, 400, {"error": "the password needs at least 8 characters", "code": "weak_password"})
    if DB.one("SELECT id FROM students WHERE email = ?", (email,)):
        return json_response(handler, 409, {"error": "this email already has an account", "code": "exists"})
    code = as_text(body.get("code")).strip().upper()
    if mode == "code":
        problem = admin_views.invite_problem(DB, code)
        if problem:
            return json_response(handler, 403, {"error": problem, "code": "invite_required"})
    student_id = "s" + os.urandom(10).hex()
    DB.exec("INSERT INTO students (id, email, pass_hash, created_at, last_login_at, status) VALUES (?, ?, ?, ?, ?, 'active')",
            (student_id, email, auth.hash_password(password), auth.iso(), auth.iso()))
    if mode == "code":
        used = admin_views.use_invite(DB, code)
        admin_views.log_action(DB, email, "invite:use", code,
                               (used or {}).get("uses", 1) - 1, (used or {}).get("uses", 1),
                               _client_ip(handler))
    token = new_session(student_id, handler.headers.get("User-Agent"))
    json_response(handler, 201, {"token": token, "student": {"id": student_id, "email": email},
                                 "owner": email == CONFIG.owner_email})


def handle_login(handler):
    body = read_json(handler)
    email = auth.normalise_email(body.get("email"))
    password = as_text(body.get("password"))
    ip_bucket = "login-ip:" + _client_ip(handler)
    mail_bucket = "login-email:" + email[:120]
    if rate_blocked(ip_bucket, 30, 300) or rate_blocked(mail_bucket, 10, 300):
        return rate_response(handler, 120)
    if len(password) > 200:
        # never hand a megabyte to the hash function
        rate_hit(ip_bucket)
        rate_hit(mail_bucket)
        return json_response(handler, 401, {"error": "wrong email or password", "code": "bad_login"})
    row = DB.one("SELECT id, email, pass_hash, status FROM students WHERE email = ?", (email,))
    if not row or not auth.verify_password(password, row["pass_hash"]):
        # only a failed attempt is charged, so signing in often never locks a real student out
        rate_hit(ip_bucket)
        rate_hit(mail_bucket)
        return json_response(handler, 401, {"error": "wrong email or password", "code": "bad_login"})
    if (row.get("status") or "active") != "active":
        return json_response(handler, 403, {"error": "this account is switched off", "code": "disabled"})
    DB.exec("UPDATE students SET last_login_at = ? WHERE id = ?", (auth.iso(), row["id"]))
    token = new_session(row["id"], handler.headers.get("User-Agent"))
    json_response(handler, 200, {"token": token, "student": {"id": row["id"], "email": row["email"]},
                                 "owner": row["email"].lower() == CONFIG.owner_email})


RESET_CODE_TTL = 72 * 3600          # an owner-issued code is good for three days


def handle_reset_request(handler):
    """A student who forgot the password asks from the app.

    Nothing is emailed any more: the request lands in the owner panel and the
    owner hands back a one-time code, so no mail token can expire under it. The
    answer is identical whether or not the address has an account, so the route
    cannot be used to find out who is registered.
    """
    if rate_limited("reset-req:" + _client_ip(handler), 6, 3600):
        return rate_response(handler, 300)
    body = read_json(handler)
    if not isinstance(body, dict):
        body = {}
    email = auth.normalise_email(as_text(body.get("email")))
    # Only the shape of the input is refused. Whether an address has an account is never
    # revealed: a valid address that is not registered gets exactly the same answer as a
    # registered one, so the route cannot be used to find out who is on the tool.
    if not EMAIL_RE.match(email):
        return json_response(handler, 400, {"error": "اكتب إيميل صحيح علشان نبعت الطلب.",
                                            "code": "bad_email"})
    row = DB.one("SELECT id, email FROM students WHERE email = ?", (email,))
    if row:
        open_row = DB.one("SELECT id FROM password_resets WHERE email = ? AND status = 'pending'", (email,))
        if not open_row:
            DB.exec("INSERT INTO password_resets (id, email, status, created_at, ip) "
                    "VALUES (?, ?, 'pending', ?, ?)",
                    ("r" + os.urandom(10).hex(), row["email"], auth.iso(), _client_ip(handler)))
    return json_response(handler, 200, {"ok": True})


def handle_reset_complete(handler):
    """The student types the code the owner gave him and a new password."""
    if rate_limited("reset-use:" + _client_ip(handler), 20, 900):
        return rate_response(handler, 300)
    body = read_json(handler)
    email = auth.normalise_email(as_text(body.get("email")))
    code = as_text(body.get("code")).strip().upper().replace(" ", "")
    password = as_text(body.get("password"))
    if len(password) < 8 or len(password) > 200:
        return json_response(handler, 400, {"error": "كلمة المرور لازم 8 حروف على الأقل",
                                            "code": "weak_password"})
    row = DB.one("SELECT id, email, code_hash, code_at FROM password_resets "
                 "WHERE email = ? AND status = 'pending' ORDER BY created_at DESC LIMIT 1", (email,))
    if not row:
        return json_response(handler, 400, {"error": "مفيش طلب استعادة مفتوح للإيميل ده. اطلب من التطبيق الأول.",
                                            "code": "no_request"})
    if not row.get("code_hash"):
        return json_response(handler, 400, {"error": "المشرف لسه ما أصدرش كود للطلب ده.",
                                            "code": "no_code"})
    if row["code_hash"] != auth.reset_code_hash(code):
        return json_response(handler, 400, {"error": "الكود غلط. راجع الكود اللي المشرف قاله لك.",
                                            "code": "bad_code"})
    issued = row.get("code_at") or ""
    try:
        age = time.time() - time.mktime(time.strptime(issued, "%Y-%m-%dT%H:%M:%SZ"))
    except Exception:
        age = 0
    if age > RESET_CODE_TTL:
        return json_response(handler, 400, {"error": "الكود قديم. اطلب كود جديد من المشرف.",
                                            "code": "expired_code"})
    student = DB.one("SELECT id FROM students WHERE email = ?", (email,))
    if not student:
        return json_response(handler, 400, {"error": "no account", "code": "no_account"})
    admin_views.reset_password(DB, student["id"], auth.hash_password(password))
    DB.exec("UPDATE password_resets SET status = 'used', used_at = ? WHERE id = ?", (auth.iso(), row["id"]))
    admin_views.log_action(DB, email, "student:password-reset", email, "one-time code", "new password set",
                           _client_ip(handler))
    return json_response(handler, 200, {"ok": True, "email": email})


def handle_logout(handler):
    session = session_of(handler)
    if session:
        DB.exec("DELETE FROM sessions WHERE id = ?", (session["session_id"],))
    json_response(handler, 200, {"ok": True})


def handle_me(handler):
    session = require_student(handler)
    if not session:
        return
    json_response(handler, 200, {
        "student": {"id": session["student_id"], "email": session["email"]},
        "owner": session["email"].lower() == CONFIG.owner_email,
        "calls_today": calls_today(session["student_id"]),
        "daily_cap": CONFIG.daily_calls,
        "capacity": POOL.snapshot(),
    })


def handle_projects(handler, method):
    session = require_student(handler)
    if not session:
        return
    if method == "GET":
        return json_response(handler, 200, {"projects": projects.list_projects(DB, session["student_id"]),
                                            "capacity": POOL.snapshot()})
    if method == "POST":
        body = read_json(handler)
        project = projects.create_project(DB, session["student_id"], as_text(body.get("name")) or "مشروع جديد",
                                          body.get("state") or {})
        return json_response(handler, 201, {"project": project})


def handle_project(handler, project_id, method, sub=None):
    session = require_student(handler)
    if not session:
        return
    student_id = session["student_id"]
    if method == "GET" and not sub:
        project = projects.get_project(DB, student_id, project_id)
        if not project:
            return json_response(handler, 404, {"error": "no such project", "code": "not_found"})
        return json_response(handler, 200, {"project": project})
    if method == "PUT" and not sub:
        body = read_json(handler)
        ok, payload = projects.save_project(DB, student_id, project_id, body.get("state"), body.get("version"))
        if not ok:
            return json_response(handler, 409 if payload.get("code") == "conflict" else 404, payload)
        return json_response(handler, 200, payload)
    if method == "DELETE" and not sub:
        if not projects.delete_project(DB, student_id, project_id):
            return json_response(handler, 404, {"error": "no such project", "code": "not_found"})
        return json_response(handler, 200, {"ok": True})
    if method == "POST" and sub == "rename":
        body = read_json(handler)
        if not projects.rename_project(DB, student_id, project_id, body.get("name") or ""):
            return json_response(handler, 404, {"error": "no such project", "code": "not_found"})
        return json_response(handler, 200, {"ok": True})
    if method == "POST" and sub == "events":
        # the body is read before any early return: a request answered with its body
        # still in the socket breaks the next request on that same connection
        body = read_json(handler)
        if not projects.owns(DB, student_id, project_id):
            return json_response(handler, 404, {"error": "no such project", "code": "not_found"})
        if rate_limited("events:" + student_id, 240, 3600):
            return rate_response(handler, 300)
        projects.log_event(DB, project_id, student_id, as_text(body.get("kind"))[:60] or "event",
                           as_text(body.get("section"))[:60], as_text(body.get("provider"))[:60],
                           as_int(body.get("ms"), None),
                           body.get("ok", True), as_text(body.get("detail"))[:400])
        return json_response(handler, 200, {"ok": True})
    if method == "POST" and sub == "exports":
        body = read_json(handler)
        if not projects.owns(DB, student_id, project_id):
            return json_response(handler, 404, {"error": "no such project", "code": "not_found"})
        if rate_limited("exports:" + student_id, 120, 3600):
            return rate_response(handler, 300)
        projects.record_export(DB, project_id, student_id, as_text(body.get("kind"))[:40] or "export")
        return json_response(handler, 200, {"ok": True})
    return json_response(handler, 405, {"error": "method not allowed"})


REPORT_KEY_ENV = "ERROR_REPORT_KEY"


def report_key():
    return (os.environ.get(REPORT_KEY_ENV) or "").strip()


def key_ok(handler):
    """The shared secret, compared without leaking its length or prefix by timing."""
    want = report_key()
    if not want:
        return False
    got = (handler.headers.get("X-Error-Key") or "").strip()
    if not got or len(got) != len(want):
        return False
    return hmac.compare_digest(got, want)


def handle_error_feed(handler, query):
    """New errors since a cursor, for a poller that acts on them.

    Authenticated either as the owner (a normal session token) or with the shared
    secret in X-Error-Key, so a watcher needs no student or owner password.
    """
    if not (key_ok(handler) or require_owner(handler, quiet=True)):
        return json_response(handler, 401, {"error": "authentication required", "code": "unauthorized"})
    since = (query.get("since") or [""])[0]
    limit = (query.get("limit") or ["200"])[0]
    payload = errlog.since(DB, since or None, limit)
    payload["server_time"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return json_response(handler, 200, payload)


def handle_error_report(handler):
    """A failure pushed in from outside the backend, e.g. the Qureo bot."""
    if not report_key():
        return json_response(handler, 503, {"error": "reporting is not configured", "code": "no_report_key"})
    body = read_json(handler)
    if not key_ok(handler):
        # a flood of guesses is throttled too, not just answered 401 forever
        if rate_blocked("report-key-bad:" + _client_ip(handler), 30, 60):
            return rate_response(handler, 60)
        rate_hit("report-key-bad:" + _client_ip(handler), 60)
        return json_response(handler, 401, {"error": "bad key", "code": "unauthorized"})
    if rate_limited("report:" + _client_ip(handler), 120, 60):
        return rate_response(handler, 60)
    message = str(body.get("message") or "").strip()
    if not message:
        return json_response(handler, 400, {"error": "message is required", "code": "bad_request"})
    rid = str(body.get("request_id") or "").strip() or os.urandom(6).hex()
    errlog.record(DB, rid, str(body.get("route") or "external")[:200], str(body.get("method") or "POST")[:10],
                  as_int(body.get("status"), 500), message,
                  str(body.get("detail") or "")[:8000], body.get("student_id"),
                  source=str(body.get("source") or "external")[:40])
    return json_response(handler, 201, {"ok": True, "request_id": rid})


def self_request_id(handler):
    return getattr(handler, "request_id", "") or ""


def handle_generate(handler):
    session = require_student(handler)
    if not session:
        return
    body = read_json(handler)
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages:
        return json_response(handler, 400, {"error": "messages are required", "code": "bad_request"})
    if len(messages) > 60:
        return json_response(handler, 400, {"error": "too many messages in one request", "code": "prompt_too_big"})
    total_chars = 0
    for message in messages:
        if not isinstance(message, dict) or "content" not in message:
            return json_response(handler, 400, {"error": "each message needs content", "code": "bad_request"})
        content = message.get("content")
        if not isinstance(content, str):
            return json_response(handler, 400, {"error": "each message needs text content", "code": "bad_request"})
        total_chars += len(content)
    if total_chars > 120000:
        return json_response(handler, 400, {"error": "the prompt is too long for one call", "code": "prompt_too_big",
                                            "chars": total_chars, "limit": 120000})
    max_tokens = as_int(body.get("max_tokens"), 1500)
    max_tokens = max(64, min(max_tokens, 8000))
    student_id = session["student_id"]
    used = calls_today(student_id)
    cap = settings_mod.cap_for(DB, session, CONFIG.daily_calls)
    if cap and used + inflight_get(student_id) >= cap:
        return json_response(handler, 429, {"error": "daily cap reached", "code": "daily_cap",
                                            "retry_after": 3600, "cap": cap, "used": used})
    project_id = as_text(body.get("project_id"))
    if project_id and not projects.owns(DB, student_id, project_id):
        # it used to generate and charge the caller for a project that is not theirs
        return json_response(handler, 404, {"error": "no such project", "code": "not_found"})
    if not POOL.keys:
        return json_response(handler, 503, {"error": "no provider keys configured", "code": "no_keys",
                                            "retry_after": 60})
    if cap:
        inflight_add(student_id, 1)
        handler.reserved_call = True
    job = Job(student_id, messages, max_tokens, as_text(body.get("tag"))[:80])

    def note(provider, status, message):
        # one line per attempt in MARFA's log: which key, which status, why
        sys.stderr.write("generate %s -> %s %s\n" % (provider, status, message))

    job.on_attempt = note
    started = time.time()
    try:
        result = QUEUE.submit(job, timeout=as_int(body.get("wait"), 200))
    except Busy as busy:
        _release_call(handler, student_id)
        return json_response(handler, 429, {"error": "all lanes are busy", "code": "busy",
                                            "retry_after": busy.retry_after,
                                            "capacity": POOL.snapshot(), "queue": QUEUE.snapshot()})
    except TimeoutError:
        _release_call(handler, student_id)
        return json_response(handler, 429, {"error": "the queue is long", "code": "busy", "retry_after": 25,
                                            "capacity": POOL.snapshot(), "queue": QUEUE.snapshot()})
    except Exception as err:  # noqa: BLE001
        traceback.print_exc()
        # a student's run stopped here, so it is stored with the id the browser was given
        errlog.record_exception(DB, self_request_id(handler), "/api/generate", "POST", err, student_id)
        _release_call(handler, student_id)
        return json_response(handler, 502, {"error": str(err)[:300], "code": "provider_error",
                                            "retry_after": 10, "request_id": self_request_id(handler)})
    POOL.record_usage(DB, student_id, result["provider"].split("/")[0], result.get("tokens") or 0)
    if body.get("project_id"):
        projects.log_event(DB, body["project_id"], student_id, "generate", body.get("section"),
                           result["provider"], result["ms"], True, "tokens=%s" % (result.get("tokens") or 0))
    _release_call(handler, student_id)
    json_response(handler, 200, {"text": result["text"], "provider": result["provider"], "ms": result["ms"],
                                 "tokens": result.get("tokens") or 0,
                                 "calls_today": used + 1, "daily_cap": cap or CONFIG.daily_calls,
                                 "elapsed_ms": int((time.time() - started) * 1000)})


def handle_whoami(handler):
    """Owner-only diagnostic: the address the limiter keys on, and where it came from."""
    session = require_owner(handler)
    if not session:
        return
    json_response(handler, 200, {
        "counted_as": _client_ip(handler),
        "peer": _peer_ip(handler),
        "x_forwarded_for": handler.headers.get("X-Forwarded-For") or "",
        "trusted_proxy_hops": CONFIG.trusted_proxy_hops,
    })


def handle_public_settings(handler):
    """The numbers the page needs to aim at: not secrets, and read on every load
    so an owner change reaches the next run without a redeploy."""
    values = settings_mod.all_values(DB)
    json_response(handler, 200, {
        "signups_mode": values["signups_mode"],
        "words_min": values["words_min"], "words_max": values["words_max"],
        "words_target": values["words_target"],
        "sheets_min": values["sheets_min"], "sheets_max": values["sheets_max"],
        "section_words": values["section_words"], "run_max_parts": values["run_max_parts"],
        "daily_cap": settings_mod.cap_for(DB, None, CONFIG.daily_calls),
    })


def _release_call(handler, student_id):
    if getattr(handler, "reserved_call", False):
        handler.reserved_call = False
        inflight_add(student_id, -1)


def handle_health(handler):
    """Public, and deliberately dull.

    It used to answer with the owner's email, how many provider keys were loaded
    and their names, the queue depth, the worker count and the storage backend:
    everything a stranger needs to map the deployment and time an attack. A
    health probe only needs to know the process answers and the database is
    reachable. The rest lives behind the owner session at /api/admin/status.
    """
    db_ok = True
    try:
        DB.one("SELECT 1 AS ok")
    except Exception:
        db_ok = False
    json_response(handler, 200, {"ok": db_ok})


def handle_admin_status(handler):
    """The operational picture, for the owner only."""
    session = require_owner(handler)
    if not session:
        return
    db_ok = True
    try:
        DB.one("SELECT 1 AS ok")
    except Exception:
        db_ok = False
    json_response(handler, 200, {
        "ok": db_ok, "uptime_s": int(time.time() - STARTED), "db": db_ok,
        "keys": POOL.snapshot(), "queue": QUEUE.snapshot(),
        "owner": CONFIG.owner_email,
        "daily_cap": settings_mod.cap_for(DB, None, CONFIG.daily_calls),
        "storage": "postgres" if DB.is_pg else "sqlite",
        "trusted_proxy_hops": CONFIG.trusted_proxy_hops,
    })


def keytest_report(timeout=10):
    """Ask every key in the pool one tiny question and say which ones answered.

    The pool snapshot only counts keys, so a key that quietly lost its quota
    looked exactly like a healthy one. This pings each key on its own, in
    parallel, with a short timeout, and reports the provider's own answer. It
    does not touch the pool's rate bookkeeping: the call goes straight to the
    provider, so a test never marks a good key as spent.
    """
    import providers as provider_api

    keys = list(POOL.keys)
    results = []
    lock = threading.Lock()

    def probe(key):
        models = CONFIG.models.get(key.provider) or [""]
        entry = {"name": key.name, "provider": key.provider, "label": key.label,
                 "model": models[0], "ok": False, "status": None, "ms": None, "error": "",
                 "attempts": [],
                 "day_calls": key.day_calls, "fails": key.fails,
                 "dead_for_s": max(0, int((key.dead_until or 0) - time.time()))}
        started = time.time()
        # a provider can keep the key and retire the model id, which is what
        # happened to OpenRouter's free deepseek slug: try the whole list, not
        # just the first one, so the report says which model still answers
        for model in models[:3]:
            try:
                text, _tokens = provider_api.call(
                    key.provider, key.secret, model,
                    [{"role": "user", "content": "Reply with the single word: OK"}], 5,
                    account=CONFIG.cloudflare_account, timeout=timeout)
                answered = bool((text or "").strip())
                entry["attempts"].append({"model": model, "ok": answered, "status": 200})
                entry["status"] = 200
                if answered:
                    entry["ok"] = True
                    entry["model"] = model
                    entry["error"] = ""
                    break
                entry["error"] = "empty answer"
            except provider_api.ProviderError as err:
                entry["attempts"].append({"model": model, "ok": False, "status": err.status,
                                          "error": (err.message or "")[:160]})
                entry["status"] = err.status
                entry["error"] = (err.message or "")[:200]
            except Exception as err:  # noqa: BLE001
                entry["attempts"].append({"model": model, "ok": False, "status": None,
                                          "error": "%s: %s" % (type(err).__name__, str(err)[:120])})
                entry["error"] = "%s: %s" % (type(err).__name__, str(err)[:160])
        entry["ms"] = int((time.time() - started) * 1000)
        with lock:
            results.append(entry)

    threads = []
    for key in keys:
        thread = threading.Thread(target=probe, args=(key,), daemon=True)
        thread.start()
        threads.append(thread)
    deadline = time.time() + timeout * 3 + 5
    for thread in threads:
        thread.join(max(0.1, deadline - time.time()))
    with lock:
        results.sort(key=lambda item: item["name"])
        return {"tested_at": auth.iso(), "results": list(results), "pool": POOL.snapshot()}


def handle_keytest(handler):
    """Owner only (reached through _admin_get, which already checked)."""
    json_response(handler, 200, keytest_report())


def handle_admin(handler, parts, query, method="GET"):
    """Owner only, both directions.

    require_owner answers 401 without a session and 403 for a student token, so
    nothing under /api/admin is reachable with a student's session, whatever the
    route. Every write here also leaves an audit row.
    """
    body = read_json(handler) if method == "POST" else None
    session = require_owner(handler)
    if not session:
        return
    actor = session["email"]
    if method == "GET":
        return _admin_get(handler, parts, query)
    return _admin_post(handler, parts, actor, _client_ip(handler), body)


def _admin_get(handler, parts, query):
    if parts == ["overview"]:
        return json_response(handler, 200, admin_views.overview(
            DB, CONFIG.owner_email, settings_mod.cap_for(DB, None, CONFIG.daily_calls)))
    if parts == ["settings"]:
        return json_response(handler, 200, {
            "settings": settings_mod.all_values(DB),
            "defaults": settings_mod.DEFAULTS,
            "limits": {k: list(v) for k, v in settings_mod.LIMITS.items()},
            "env_cap": CONFIG.daily_calls,
        })
    if parts == ["status"]:
        return handle_admin_status(handler)
    if parts == ["keytest"]:
        return handle_keytest(handler)
    if parts == ["whoami"]:
        return handle_whoami(handler)
    if parts == ["invites"]:
        return json_response(handler, 200, {"invites": admin_views.list_invites(DB),
                                            "mode": settings_mod.get(DB, "signups_mode")})
    if parts == ["actions"]:
        limit = as_int((query.get("limit") or ["200"])[0], 200)
        return json_response(handler, 200, {"actions": admin_views.actions(DB, max(1, min(limit, 2000)))})
    if parts == ["export"]:
        with_assets = (query.get("assets") or ["0"])[0] in ("1", "true", "yes")
        payload = admin_views.export_all(DB, include_assets=with_assets)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
        return download_response(handler, "munjez-export-%s.json" % stamp, payload)
    if parts and parts[0] == "students" and len(parts) > 1:
        detail = admin_views.student_detail(DB, parts[1])
        if not detail:
            return json_response(handler, 404, {"error": "no such student"})
        detail["cap"] = settings_mod.cap_for(DB, detail["student"], CONFIG.daily_calls)
        detail["cap_default"] = settings_mod.cap_for(DB, None, CONFIG.daily_calls)
        return json_response(handler, 200, detail)
    if parts and parts[0] == "projects" and len(parts) > 1:
        detail = admin_views.project_detail(DB, parts[1])
        if not detail:
            return json_response(handler, 404, {"error": "no such project"})
        return json_response(handler, 200, detail)
    if parts == ["reset-requests"]:
        return json_response(handler, 200, {"requests": admin_views.list_reset_requests(DB)})
    if parts == ["errors"]:
        return json_response(handler, 200, errlog.summary(DB, limit=50))
    if parts == ["usage"]:
        day = (query.get("day") or [datetime.now(timezone.utc).strftime("%Y-%m-%d")])[0]
        rows = DB.query("SELECT s.email, u.day, u.provider, u.calls, u.tokens FROM usage u "
                        "JOIN students s ON s.id = u.student_id WHERE u.day = ? ORDER BY u.calls DESC", (day,))
        return json_response(handler, 200, {"day": day, "rows": rows,
                                            "cap": settings_mod.cap_for(DB, None, CONFIG.daily_calls)})
    return json_response(handler, 404, {"error": "unknown admin route"})


def _admin_post(handler, parts, actor, ip, body=None):
    if body is None:
        body = read_json(handler)

    if parts == ["settings"]:
        patch = body.get("patch") if isinstance(body.get("patch"), dict) else body
        changes, errors = settings_mod.set_many(DB, patch, actor, auth.iso())
        for key, before, after in changes:
            admin_views.log_action(DB, actor, "setting:" + key, key, before, after, ip)
        return json_response(handler, 200 if not errors else 400, {
            "settings": settings_mod.all_values(DB), "changes": [list(c) for c in changes], "errors": errors})

    if len(parts) == 3 and parts[0] == "reset-requests":
        request_id, action = parts[1], parts[2]
        if action == "code":
            issued = admin_views.issue_reset_code(DB, request_id)
            if not issued:
                return json_response(handler, 404, {"error": "no such open request"})
            admin_views.log_action(DB, actor, "reset:code", issued["email"], "", "one-time code issued", ip)
            return json_response(handler, 200, {"ok": True, "code": issued["code"], "email": issued["email"],
                                                "valid_hours": RESET_CODE_TTL // 3600})
        if action == "dismiss":
            if not admin_views.dismiss_reset_request(DB, request_id):
                return json_response(handler, 404, {"error": "no such open request"})
            admin_views.log_action(DB, actor, "reset:dismiss", request_id, "", "dismissed", ip)
            return json_response(handler, 200, {"ok": True})

    if len(parts) == 3 and parts[0] == "students":
        student_id, action = parts[1], parts[2]
        row = DB.one("SELECT id, email, status, daily_cap FROM students WHERE id = ?", (student_id,))
        if not row:
            return json_response(handler, 404, {"error": "no such student"})

        if action == "password":
            given = as_text(body.get("password"))
            password = given or auth.new_password()
            if len(password) < 8:
                return json_response(handler, 400, {"error": "the password needs at least 8 characters",
                                                    "code": "weak_password"})
            if len(password) > 200:
                return json_response(handler, 400, {"error": "that password is too long", "code": "weak_password"})
            admin_views.reset_password(DB, student_id, auth.hash_password(password))
            admin_views.log_action(DB, actor, "student:password", row["email"], "old password",
                                   "new password set", ip)
            # shown once, to the owner, and never stored in clear anywhere
            return json_response(handler, 200, {"ok": True, "email": row["email"], "password": password,
                                                "generated": not bool(given),
                                                "sessions_cleared": True})

        if action == "status":
            status = as_text(body.get("status"))
            if status not in ("active", "blocked"):
                return json_response(handler, 400, {"error": "status must be active or blocked",
                                                    "code": "bad_status"})
            admin_views.set_student_status(DB, student_id, status)
            admin_views.log_action(DB, actor, "student:status", row["email"], row.get("status") or "active",
                                   status, ip)
            return json_response(handler, 200, {"ok": True, "status": status})

        if action == "cap":
            raw = body.get("cap")
            if raw in (None, "", "default"):
                admin_views.set_student_cap(DB, student_id, None)
                admin_views.log_action(DB, actor, "student:cap", row["email"],
                                       row.get("daily_cap") or "default",
                                       "default (%d)" % settings_mod.cap_for(DB, None, CONFIG.daily_calls), ip)
                return json_response(handler, 200, {"ok": True, "cap": None})
            cap = as_int(raw, -1)
            if cap < 1 or cap > 5000:
                return json_response(handler, 400, {"error": "the cap must be between 1 and 5000",
                                                    "code": "bad_cap"})
            admin_views.set_student_cap(DB, student_id, cap)
            admin_views.log_action(DB, actor, "student:cap", row["email"],
                                   row.get("daily_cap") or "default", cap, ip)
            return json_response(handler, 200, {"ok": True, "cap": cap})

        if action == "delete":
            # two explicit confirms: the email typed in the panel, and the owner's session
            confirm = auth.normalise_email(body.get("confirm_email"))
            if confirm != (row["email"] or "").lower():
                return json_response(handler, 400, {"error": "type the student's email to confirm the delete",
                                                    "code": "confirm_required"})
            if (row["email"] or "").lower() == CONFIG.owner_email:
                return json_response(handler, 400, {"error": "this is the owner account, it cannot be deleted",
                                                    "code": "cannot_delete_owner"})
            removed = admin_views.delete_student(DB, student_id)
            admin_views.log_action(DB, actor, "student:delete", row["email"], "account + projects", "deleted", ip)
            return json_response(handler, 200, {"ok": True, "deleted": bool(removed), "email": row["email"]})

        return json_response(handler, 404, {"error": "unknown student action"})

    if parts == ["invites"]:
        max_uses = body.get("max_uses")
        if max_uses in (None, "", 0, "0"):
            max_uses = None
        else:
            max_uses = as_int(max_uses, -1)
            if max_uses < 1 or max_uses > 5000:
                return json_response(handler, 400, {"error": "the use limit must be between 1 and 5000",
                                                    "code": "bad_max_uses"})
        days = body.get("expires_days")
        minutes = body.get("expires_minutes")
        expires_at = None
        if minutes not in (None, "", 0, "0"):
            minutes = as_int(minutes, -1)
            if minutes < 1 or minutes > 5256000:
                return json_response(handler, 400, {"error": "the expiry must be between 1 and 5256000 minutes",
                                                    "code": "bad_expiry"})
            expires_at = auth.iso(time.time() + minutes * 60)
        elif days not in (None, "", 0, "0"):
            days = as_int(days, -1)
            if days < 1 or days > 3650:
                return json_response(handler, 400, {"error": "the expiry must be between 1 and 3650 days",
                                                    "code": "bad_expiry"})
            expires_at = auth.iso(time.time() + days * 86400)
        invite = admin_views.create_invite(DB, actor, max_uses=max_uses, expires_at=expires_at,
                                           note=as_text(body.get("note")))
        admin_views.log_action(DB, actor, "invite:create", invite["code"],
                               "", "max_uses=%s expires=%s" % (max_uses or "unlimited", expires_at or "never"),
                               ip)
        return json_response(handler, 201, {"invite": invite})

    if len(parts) == 3 and parts[0] == "invites" and parts[2] == "revoke":
        row = admin_views.revoke_invite(DB, parts[1])
        if not row:
            return json_response(handler, 404, {"error": "no such code"})
        admin_views.log_action(DB, actor, "invite:revoke", row["code"], "active", "revoked", ip)
        return json_response(handler, 200, {"ok": True, "code": row["code"]})

    if len(parts) == 3 and parts[0] == "projects" and parts[2] == "delete":
        if body.get("confirm") is not True:
            return json_response(handler, 400, {"error": "confirm the delete first", "code": "confirm_required"})
        removed = admin_views.delete_project(DB, parts[1])
        if not removed:
            return json_response(handler, 404, {"error": "no such project"})
        admin_views.log_action(DB, actor, "project:delete", removed["id"],
                               removed.get("name") or "(no name)", "deleted", ip)
        return json_response(handler, 200, {"ok": True})

    return json_response(handler, 404, {"error": "unknown admin route"})


# ---------------------------------------------------------------- server
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Munjez/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

    def _dispatch(self, method):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        query = parse_qs(parsed.query)
        # one short id per request, handed to the browser and stored with any error, so a
        # student can say "it broke, id abc123" and the owner can find that exact request
        self.request_id = os.urandom(6).hex()
        try:
            if method == "OPTIONS":
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            if path in ("/admin", "/admin/") and method == "GET":
                return self._serve_admin_page()

            if path == "/" and method == "GET":
                # a person can be given this address; answer them in kind instead of
                # handing them machine JSON with no explanation
                return html_response(self, 200, PAGE_ROOT)

            if not path.startswith("/api"):
                return json_response(self, 404, {"error": "not found"})

            parts = [p for p in path.split("/") if p][1:]

            if parts == ["health"] and method == "GET":
                return handle_health(self)
            if parts == ["settings"] and method == "GET":
                return handle_public_settings(self)
            if parts == ["signup"] and method == "POST":
                return handle_signup(self)
            if parts == ["login"] and method == "POST":
                return handle_login(self)
            if parts == ["password-reset", "request"] and method == "POST":
                return handle_reset_request(self)
            if parts == ["password-reset", "complete"] and method == "POST":
                return handle_reset_complete(self)
            if parts == ["logout"] and method == "POST":
                return handle_logout(self)
            if parts == ["me"] and method == "GET":
                return handle_me(self)
            if parts == ["capacity"] and method == "GET":
                # the pool snapshot names the providers and how many keys are ready: that
                # is the owner's operational picture, not something a student may map
                if not require_owner(self):
                    return
                return json_response(self, 200, {"capacity": POOL.snapshot(), "queue": QUEUE.snapshot()})
            if parts == ["generate"] and method == "POST":
                return handle_generate(self)
            if parts == ["errors", "feed"] and method == "GET":
                return handle_error_feed(self, query)
            if parts == ["errors", "report"] and method == "POST":
                return handle_error_report(self)
            if parts == ["projects"] and method in ("GET", "POST"):
                return handle_projects(self, method)
            if len(parts) >= 2 and parts[0] == "projects":
                project_id = parts[1]
                sub = parts[2] if len(parts) > 2 else None
                return handle_project(self, project_id, method, sub)
            if parts and parts[0] == "admin" and method in ("GET", "POST"):
                return handle_admin(self, parts[1:], query, method)
            return json_response(self, 404, {"error": "not found"})
        except ValueError as err:
            return json_response(self, 400, {"error": str(err)[:200]})
        except Exception as err:  # noqa: BLE001
            traceback.print_exc()
            # stored, not just printed: MARFA's log disappears with the build dir, and an
            # error a student hits must still be there tomorrow with its request id
            errlog.record_exception(DB, self.request_id, path, method, err,
                                    (self.__dict__.get("student_id_for_error") or None))
            return json_response(self, 500, {"error": "server error", "detail": str(err)[:300],
                                             "request_id": self.request_id})
        finally:
            # a request answered before its body was read leaves bytes in the socket; on a
            # kept-alive connection those bytes are parsed as the next request, which is
            # exactly how a POST with a bad key came back 501 every other time
            try:
                if not getattr(self, "body_read", False) and int(self.headers.get("Content-Length") or 0) > 0:
                    self.close_connection = True
            except Exception:
                pass

    def _serve_admin_page(self):
        page = os.path.join(HERE, "admin.html")
        try:
            with open(page, "rb") as fh:
                body = fh.read()
        except OSError:
            return json_response(self, 404, {"error": "admin page missing"})
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def do_OPTIONS(self):
        self._dispatch("OPTIONS")

    def do_HEAD(self):
        # MARFA's health probe asks HEAD /: answer it instead of a 501, which
        # reads as an unhealthy app on the deploy screen.
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", "0")
            self.end_headers()
        except Exception:
            pass

    def end_headers(self):
        # HTTPS only, and these headers stop sniffing, framing and referrer leaks
        self.send_header("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        if self.path.split("?")[0].startswith("/api"):
            self.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        cors_headers(self)
        rid = self.__dict__.get("request_id")
        if rid:
            self.send_header("X-Request-Id", rid)
            self.send_header("Access-Control-Expose-Headers", "X-Request-Id")
        super().end_headers()


def ensure_owner():
    """Make sure the owner account exists after a wipe.

    The disk this runs on is disposable, so a redeploy can leave the database
    without the owner's account and lock the dashboard away. The owner email and
    a bootstrap password come from the environment, which does survive, and the
    password is hashed here exactly like any other.
    """
    if not CONFIG.owner_email:
        return
    row = DB.one("SELECT id FROM students WHERE email = ?", (CONFIG.owner_email,))
    if row:
        return
    password = os.environ.get("BOOTSTRAP_OWNER_PASSWORD", "")
    if not password:
        print("owner account missing and BOOTSTRAP_OWNER_PASSWORD is not set", flush=True)
        return
    DB.exec("INSERT INTO students (id, email, pass_hash, created_at, last_login_at, status) "
            "VALUES (?, ?, ?, ?, ?, 'active')",
            ("s" + os.urandom(10).hex(), CONFIG.owner_email, auth.hash_password(password), auth.iso(), auth.iso()))
    print("owner account created from the environment", flush=True)


def main():
    try:
        ensure_owner()
    except Exception as exc:  # noqa: BLE001 - never block startup on this
        print("owner bootstrap failed: %s" % exc, flush=True)
    server = ThreadingHTTPServer((CONFIG.host, CONFIG.port), Handler)
    server.daemon_threads = True
    print("munjez-research listening on %s:%s  storage=%s  keys=%s  workers=%s"
          % (CONFIG.host, CONFIG.port, "postgres" if DB.is_pg else "sqlite",
             CONFIG.describe_keys(), CONFIG.workers), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
