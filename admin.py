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
    students = _rows(db, "SELECT id, email, created_at, last_login_at, status, daily_cap FROM students ORDER BY created_at DESC")
    projects = _rows(db, "SELECT id, student_id, name, subject, topic, updated_at, state FROM projects WHERE deleted = 0")
    usage = _rows(db, "SELECT student_id, day, SUM(calls) AS calls, SUM(tokens) AS tokens FROM usage GROUP BY student_id, day")
    exports = _rows(db, "SELECT student_id, kind, created_at FROM exports")

    by_student = {}
    for project in projects:
        entry = by_student.setdefault(project["student_id"], {"projects": 0, "done": 0, "total": 0, "words": 0, "last": "", "short": 0})
        entry["projects"] += 1
        progress = progress_of(project.get("state"))
        entry["done"] += progress["sections_done"]
        entry["total"] += progress["sections_total"]
        entry["words"] += progress["words"]
        # a paper every section of which is written can still be under the word floor: the page records
        # that, so the panel says so instead of calling the paper finished
        short = progress.get("short_of_floor") or 0
        entry["short"] = max(entry.get("short") or 0, int(short or 0))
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
        stats = by_student.get(student["id"], {"projects": 0, "done": 0, "total": 0, "words": 0, "last": "", "short": 0})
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
            "short_of_floor": int(stats.get("short") or 0),
            "last_activity": stats["last"],
            "exports": export_counts.get(student["id"], 0),
            "calls_today": usage_today.get(student["id"], 0),
            "calls_total": usage_total.get(student["id"], 0),
            "stuck": bool(stats["projects"]) and pct < 100 and stats["last"] and _stale(stats["last"], hours=6),
            "status": student.get("status") or "active",
            "cap": student.get("daily_cap"),
        })
    return {"students": out, "today": today, "owner": owner_email, "cap": daily_cap}


def _stale(stamp, hours=6):
    try:
        then = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except Exception:
        return False
    return (datetime.now(timezone.utc) - then).total_seconds() > hours * 3600


def student_detail(db, student_id):
    student = db.one("SELECT id, email, created_at, last_login_at, status, daily_cap FROM students WHERE id = ?", (student_id,))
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


# ---------------------------------------------------------------- actions
def log_action(db, actor, action, target="", before=None, after=None, ip=""):
    """Every admin change lands here: who, what, from what to what, when."""
    import os
    try:
        db.exec("INSERT INTO admin_actions (id, actor, action, target, before_value, after_value, ip, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ("aa" + os.urandom(9).hex(), actor or "", action, (target or "")[:200],
                 _flat(before), _flat(after), (ip or "")[:80], _now()))
    except Exception:
        # the log must never be the reason an owner action fails
        pass


def _flat(value):
    if value is None:
        return ""
    text = str(value)
    return text[:8000]


def _now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def actions(db, limit=200):
    return _rows(db, "SELECT id, actor, action, target, before_value, after_value, ip, created_at "
                     "FROM admin_actions ORDER BY created_at DESC LIMIT ?", (int(limit),))


def project_detail(db, project_id):
    import json
    row = db.one("SELECT id, student_id, name, subject, topic, state, version, created_at, updated_at, deleted "
                 "FROM projects WHERE id = ?", (project_id,))
    if not row:
        return None
    try:
        state = json.loads(row.get("state") or "{}")
    except Exception:
        state = {}
    student = db.one("SELECT id, email FROM students WHERE id = ?", (row["student_id"],)) or {}
    assets = _rows(db, "SELECT id, mime, created_at FROM project_assets WHERE project_id = ?", (project_id,))
    project = {k: v for k, v in row.items() if k != "state"}
    project["progress"] = progress_of(row.get("state"))
    return {"project": project, "student": student, "state": state, "assets": assets}


def delete_project(db, project_id):
    """Hidden from the student, not erased: a mistake here stays recoverable."""
    row = db.one("SELECT id, student_id, name FROM projects WHERE id = ? AND deleted = 0", (project_id,))
    if not row:
        return None
    db.exec("UPDATE projects SET deleted = 1, updated_at = ? WHERE id = ?", (_now(), project_id))
    return row


def set_student_status(db, student_id, status):
    row = db.one("SELECT id, email, status FROM students WHERE id = ?", (student_id,))
    if not row:
        return None
    db.exec("UPDATE students SET status = ? WHERE id = ?", (status, student_id))
    if status != "active":
        # a blocked student loses every session at once, not when their token expires
        db.exec("DELETE FROM sessions WHERE student_id = ?", (student_id,))
    return row


def set_student_cap(db, student_id, cap):
    row = db.one("SELECT id, email, daily_cap FROM students WHERE id = ?", (student_id,))
    if not row:
        return None
    db.exec("UPDATE students SET daily_cap = ? WHERE id = ?", (cap, student_id))
    return row


def reset_password(db, student_id, new_hash):
    row = db.one("SELECT id, email FROM students WHERE id = ?", (student_id,))
    if not row:
        return None
    db.exec("UPDATE students SET pass_hash = ? WHERE id = ?", (new_hash, student_id))
    db.exec("DELETE FROM sessions WHERE student_id = ?", (student_id,))
    return row


def delete_student(db, student_id):
    """The whole student: account, sessions, projects, photos, events, usage, exports.

    Hard delete, because that is what the owner asked for, and the confirmation
    step plus the audit row is what makes it safe. The owner's own account is
    refused by the caller, never here.
    """
    row = db.one("SELECT id, email FROM students WHERE id = ?", (student_id,))
    if not row:
        return None
    db.exec("DELETE FROM project_assets WHERE project_id IN (SELECT id FROM projects WHERE student_id = ?)", (student_id,))
    db.exec("DELETE FROM project_events WHERE student_id = ?", (student_id,))
    db.exec("DELETE FROM exports WHERE student_id = ?", (student_id,))
    db.exec("DELETE FROM usage WHERE student_id = ?", (student_id,))
    db.exec("DELETE FROM sessions WHERE student_id = ?", (student_id,))
    db.exec("DELETE FROM projects WHERE student_id = ?", (student_id,))
    db.exec("DELETE FROM students WHERE id = ?", (student_id,))
    return row


def export_all(db, include_assets=False):
    """Everything, as one JSON-able object: the owner's own backup."""
    import base64
    import json
    students = _rows(db, "SELECT id, email, created_at, last_login_at, status, daily_cap FROM students ORDER BY created_at")
    projects = _rows(db, "SELECT id, student_id, name, subject, topic, state, version, created_at, updated_at, deleted FROM projects")
    out_projects = []
    for project in projects:
        try:
            state = json.loads(project.pop("state") or "{}")
        except Exception:
            state = {}
        project["state"] = state
        out_projects.append(project)
    assets = []
    if include_assets:
        rows = _rows(db, "SELECT id, project_id, mime, bytes, created_at FROM project_assets")
        for row in rows:
            raw = row.pop("bytes", None)
            if isinstance(raw, memoryview):
                raw = raw.tobytes()
            row["base64"] = base64.b64encode(raw or b"").decode("ascii")
            assets.append(row)
    return {
        "exported_at": _now(),
        "students": students,
        "projects": out_projects,
        "assets": assets,
        "assets_included": bool(include_assets),
        "usage": _rows(db, "SELECT student_id, day, provider, calls, tokens FROM usage ORDER BY day"),
        "exports": _rows(db, "SELECT id, project_id, student_id, kind, created_at FROM exports ORDER BY created_at"),
        "project_events": _rows(db, "SELECT id, project_id, student_id, kind, section, provider, ms, ok, detail, created_at "
                                    "FROM project_events ORDER BY created_at"),
        "errors": _rows(db, "SELECT id, ts, request_id, route, method, status, message, detail, student_id, source FROM errors ORDER BY ts"),
        "admin_actions": actions(db, limit=5000),
    }


# ---------------------------------------------------------------- invite codes
def _new_code():
    import secrets
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # no 0/O/1/I: read out loud without a guess
    return "-".join("".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(2))


def create_invite(db, actor, max_uses=None, expires_at=None, note=""):
    code = _new_code()
    for _ in range(6):
        if not db.one("SELECT code FROM invite_codes WHERE code = ?", (code,)):
            break
        code = _new_code()
    db.exec("INSERT INTO invite_codes (code, created_at, created_by, max_uses, uses, expires_at, revoked, note) "
            "VALUES (?, ?, ?, ?, 0, ?, 0, ?)",
            (code, _now(), actor or "", max_uses, expires_at, (note or "")[:200]))
    return db.one("SELECT * FROM invite_codes WHERE code = ?", (code,))


def list_invites(db, limit=200):
    return _rows(db, "SELECT code, created_at, created_by, max_uses, uses, expires_at, revoked, note "
                     "FROM invite_codes ORDER BY created_at DESC LIMIT ?", (int(limit),))


def get_invite(db, code):
    return db.one("SELECT * FROM invite_codes WHERE code = ?", ((code or "").strip().upper(),))


def revoke_invite(db, code):
    row = get_invite(db, code)
    if not row:
        return None
    db.exec("UPDATE invite_codes SET revoked = 1 WHERE code = ?", (row["code"],))
    return row


def invite_problem(db, code):
    """None when the code may be used now, otherwise the sentence the student sees."""
    if not (code or "").strip():
        return "لازم كود دعوة علشان تعمل حساب. اطلبه من مسؤول المنصة."
    row = get_invite(db, code)
    if not row:
        return "الكود ده مش موجود. راجع الكود اللي معاك."
    if row.get("revoked"):
        return "الكود ده ملغي ومش بيشتغل."
    if row.get("expires_at") and str(row["expires_at"]) < _now():
        return "الكود ده انتهت صلاحيته."
    if row.get("max_uses") is not None and int(row.get("uses") or 0) >= int(row["max_uses"]):
        return "الكود ده خلص عدد مرات الاستخدام."
    return None


def use_invite(db, code):
    row = get_invite(db, code)
    if not row:
        return None
    db.exec("UPDATE invite_codes SET uses = uses + 1 WHERE code = ?", (row["code"],))
    return get_invite(db, row["code"])

# ---- password reset requests ---------------------------------------------
def list_reset_requests(db, limit=50):
    """Open requests only: a used or dismissed one is history, not work."""
    rows = _rows(db, "SELECT id, email, status, created_at, code_at FROM password_resets "
                     "WHERE status = 'pending' ORDER BY created_at DESC LIMIT ?", (max(1, min(limit, 200)),))
    return [{"id": r["id"], "email": r["email"], "created_at": r["created_at"],
             "code_issued_at": r.get("code_at")} for r in rows]


def issue_reset_code(db, request_id):
    row = db.one("SELECT id, email FROM password_resets WHERE id = ? AND status = 'pending'", (request_id,))
    if not row:
        return None
    import auth
    code = auth.new_reset_code()
    db.exec("UPDATE password_resets SET code_hash = ?, code_at = ? WHERE id = ?",
            (auth.reset_code_hash(code), auth.iso(), request_id))
    return {"id": request_id, "email": row["email"], "code": code}


def dismiss_reset_request(db, request_id):
    row = db.one("SELECT id FROM password_resets WHERE id = ? AND status = 'pending'", (request_id,))
    if not row:
        return False
    import auth
    db.exec("UPDATE password_resets SET status = 'dismissed', used_at = ? WHERE id = ?", (auth.iso(), request_id))
    return True
