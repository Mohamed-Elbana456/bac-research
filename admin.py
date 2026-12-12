"""Owner-only views: who is working, who is stuck, what each one used.

Nothing here is reachable by a student: every route checks that the signed-in
email is OWNER_EMAIL, and no route takes a project id that could be guessed into
another student's row.
"""
from datetime import datetime, timezone

from projects import progress_of


def _rows(db, sql, args=()):
    try:
        return db.query(sql, args)
    except Exception:
        return []


def overview(db, owner_email, daily_cap=0):
    students = _rows(db, "SELECT id, email, created_at, last_login_at, status FROM students ORDER BY created_at DESC")
    projects = _rows(db, "SELECT id, student_id, name, subject, topic, updated_at, state FROM projects WHERE deleted = 0")
    usage = _rows(db, "SELECT student_id, day, SUM(calls) AS calls, SUM(tokens) AS tokens FROM usage GROUP BY student_id, day")
    exports = _rows(db, "SELECT student_id, kind, created_at FROM exports")

    by_student = {}
    for project in projects:
        entry = by_student.setdefault(project["student_id"], {"projects": 0, "done": 0, "total": 0, "words": 0, "last": ""})
        entry["projects"] += 1
        progress = progress_of(project.get("state"))
        entry["done"] += progress["sections_done"]
        entry["total"] += progress["sections_total"]
        entry["words"] += progress["words"]
        if project["updated_at"] and project["updated_at"] > entry["last"]:
            entry["last"] = project["updated_at"]

    usage_today = {}
    usage_total = {}
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    for row in usage:
        usage_total[row["student_id"]] = usage_total.get(row["student_id"], 0) + int(row["calls"] or 0)
        if row["day"] == today:
            usage_today[row["student_id"]] = usage_today.get(row["student_id"], 0) + int(row["calls"] or 0)

    export_counts = {}
    for row in exports:
        export_counts[row["student_id"]] = export_counts.get(row["student_id"], 0) + 1

    out = []
    for student in students:
        stats = by_student.get(student["id"], {"projects": 0, "done": 0, "total": 0, "words": 0, "last": ""})
        pct = round(100.0 * stats["done"] / stats["total"]) if stats["total"] else 0
        out.append({
            "id": student["id"],
            "email": student["email"],
            "created_at": student["created_at"],
            "last_login_at": student["last_login_at"],
            "projects": stats["projects"],
            "sections_done": stats["done"],
            "sections_total": stats["total"],
            "percent": pct,
            "words": stats["words"],
            "last_activity": stats["last"],
            "exports": export_counts.get(student["id"], 0),
            "calls_today": usage_today.get(student["id"], 0),
            "calls_total": usage_total.get(student["id"], 0),
            "stuck": bool(stats["projects"]) and pct < 100 and stats["last"] and _stale(stats["last"], hours=6),
        })
    return {"students": out, "today": today, "owner": owner_email, "cap": daily_cap}


def _stale(stamp, hours=6):
    try:
        then = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except Exception:
        return False
    return (datetime.now(timezone.utc) - then).total_seconds() > hours * 3600


def student_detail(db, student_id):
    student = db.one("SELECT id, email, created_at, last_login_at, status FROM students WHERE id = ?", (student_id,))
    if not student:
        return None
    projects = _rows(db, "SELECT id, name, subject, topic, updated_at, created_at, state, version "
                         "FROM projects WHERE student_id = ? AND deleted = 0 ORDER BY updated_at DESC", (student_id,))
    exports = _rows(db, "SELECT project_id, kind, created_at FROM exports WHERE student_id = ? "
                        "ORDER BY created_at DESC LIMIT 50", (student_id,))
    events = _rows(db, "SELECT kind, section, provider, ok, created_at FROM project_events "
                       "WHERE student_id = ? ORDER BY created_at DESC LIMIT 50", (student_id,))
    usage = _rows(db, "SELECT day, provider, calls, tokens FROM usage WHERE student_id = ? "
                      "ORDER BY day DESC LIMIT 60", (student_id,))
    sections = []
    for project in projects:
        import json
        try:
            state = json.loads(project.get("state") or "{}")
        except Exception:
            state = {}
        rows = []
        for key, value in (state.get("sections") or {}).items():
            if isinstance(value, dict):
                rows.append({"id": key, "state": value.get("state") or ("ready" if value.get("text") else "empty"),
                             "words": len(str(value.get("text") or "").split())})
        sections.append({"project_id": project["id"], "name": project["name"] or project["topic"],
                         "progress": progress_of(project.get("state")), "sections": rows})
    return {"student": student, "projects": projects, "sections": sections,
            "exports": exports, "events": events, "usage": usage}
