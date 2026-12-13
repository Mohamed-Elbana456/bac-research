"""Server-side error log.

Every 5xx the backend produces, and every exception that escapes a route, is
written here with the request id that was handed back to the browser, so a
student can quote one short string and the owner can find exactly what happened.

The point is not a log nobody reads: the same error repeating, or an error on a
route that stops a student mid-run (/api/generate, project save), is marked
loudly in the owner view instead of scrolling past.
"""
import json
import traceback
from datetime import datetime, timezone

STOPPING_ROUTES = ("/api/generate", "projects")
REPEAT_THRESHOLD = 3


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def recent_hits(db, route, message, seconds=600):
    """How many times this exact route+message has happened in the window."""
    since = datetime.now(timezone.utc).timestamp() - seconds
    try:
        row = db.one("SELECT COUNT(*) AS n FROM errors WHERE route = ? AND message = ? AND ts >= ?",
                     (route, message, datetime.utcfromtimestamp(since).isoformat(timespec="seconds")))
        return int((row or {}).get("n") or 0)
    except Exception:
        return 0


def record(db, request_id, route, method, status, message, detail=None, student_id=None):
    """Store one error. Never raise: a broken error log must not break a request."""
    try:
        detail = (detail or "")[:8000]
        db.exec("INSERT INTO errors (id, ts, request_id, route, method, status, message, detail, student_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (request_id, _now(), request_id, route, method, int(status or 500),
                 str(message or "")[:600], detail, student_id))
        return True
    except Exception:
        try:
            import sys
            sys.stderr.write("error-log write failed for %s %s: %s\n" % (method, route, message))
        except Exception:
            pass
        return False


def record_exception(db, request_id, route, method, exc, student_id=None):
    detail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    return record(db, request_id, route, method, 500, "%s: %s" % (type(exc).__name__, exc), detail, student_id)


def _is_stopping(route, status):
    if int(status or 500) < 500:
        return False
    return any(route.startswith("/api/" + r.strip("/")) or route == r for r in STOPPING_ROUTES)


def summary(db, hours=24, limit=50):
    """What the owner sees: what is failing, what repeats, and what stops a run."""
    rows = db.query("SELECT id, ts, request_id, route, method, status, message, student_id "
                    "FROM errors ORDER BY ts DESC LIMIT ?", (int(limit),))
    groups = db.query(
        "SELECT route, message, COUNT(*) AS hits, MIN(ts) AS first_seen, MAX(ts) AS last_seen, "
        "MAX(request_id) AS last_request_id FROM errors GROUP BY route, message "
        "ORDER BY hits DESC, last_seen DESC LIMIT ?", (int(limit),))
    total = db.one("SELECT COUNT(*) AS n FROM errors")
    today = db.one("SELECT COUNT(*) AS n FROM errors WHERE ts >= ?",
                   (datetime.now(timezone.utc).strftime("%Y-%m-%dT00:00:00"),))
    flagged = []
    for g in groups:
        hits = int(g.get("hits") or 0)
        reasons = []
        if hits >= REPEAT_THRESHOLD:
            reasons.append("repeats %d times" % hits)
        if _is_stopping(str(g.get("route") or ""), 500):
            reasons.append("can stop a student's run")
        if reasons:
            flagged.append(dict(g, reasons=reasons))
    return {
        "total": int((total or {}).get("n") or 0),
        "today": int((today or {}).get("n") or 0),
        "flagged": flagged,
        "groups": groups,
        "recent": rows,
    }
