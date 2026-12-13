"""Projects: the student's work, stored as the same state object the page uses.

The whole S object is one TEXT column, so nothing about the existing UI, print
layout or exporters changes. Images are pulled out into project_assets because
a handful of base64 photos inside the state would make every save expensive.
"""
import base64
import json
import re
import uuid

from auth import iso


def _rid(prefix):
    return prefix + uuid.uuid4().hex[:20]


def strip_images(state):
    """Return (state_without_image_bytes, [(asset_id, mime, bytes)])."""
    assets = []
    images = state.get("images") if isinstance(state, dict) else None
    if not isinstance(images, list):
        return state, assets
    clean = []
    for img in images:
        if not isinstance(img, dict):
            continue
        data = img.get("data") or ""
        copy = {k: v for k, v in img.items() if k != "data"}
        if isinstance(data, str) and data.startswith("data:") and ";base64," in data:
            head, b64 = data.split(";base64,", 1)
            mime = head[5:] or "image/png"
            try:
                raw = base64.b64decode(b64, validate=False)
            except Exception:
                raw = b""
            asset_id = copy.get("asset") or _rid("a")
            copy["asset"] = asset_id
            if raw:
                assets.append((asset_id, mime, raw))
        clean.append(copy)
    state = dict(state)
    state["images"] = clean
    return state, assets


def inline_images(db, state):
    images = state.get("images") if isinstance(state, dict) else None
    if not isinstance(images, list):
        return state
    out = []
    for img in images:
        if not isinstance(img, dict):
            continue
        copy = dict(img)
        asset_id = copy.get("asset")
        if asset_id and not copy.get("data"):
            row = db.one("SELECT mime, bytes FROM project_assets WHERE id = ?", (asset_id,))
            if row and row.get("bytes") is not None:
                raw = row["bytes"]
                if isinstance(raw, memoryview):
                    raw = raw.tobytes()
                if isinstance(raw, str):
                    raw = raw.encode("latin-1", "ignore")
                copy["data"] = "data:%s;base64,%s" % (row.get("mime") or "image/png",
                                                      base64.b64encode(raw).decode("ascii"))
        out.append(copy)
    state = dict(state)
    state["images"] = out
    return state


def progress_of(raw_state):
    """How far a project got, from the section states the page already keeps."""
    try:
        state = json.loads(raw_state or "{}")
    except Exception:
        state = {}
    sections = state.get("sections") or {}
    done = 0
    running = 0
    total = 0
    for value in sections.values():
        if not isinstance(value, dict):
            continue
        total += 1
        if str(value.get("text") or "").strip():
            done += 1
        elif value.get("state") == "run":
            running += 1
    for person in (state.get("individual") or []):
        if not isinstance(person, dict):
            continue
        total += 1
        if str(person.get("text") or "").strip():
            done += 1
    words = 0
    for value in sections.values():
        if isinstance(value, dict):
            words += len(re.findall(r"[^\s]+", str(value.get("text") or "")))
    # the page records how many words a finished run still fell short of the floor by; the panel and
    # the student see the same number
    short = state.get("shortOfFloor") or None
    short = int(short.get("short") or 0) if isinstance(short, dict) else 0
    return {"sections_done": done, "sections_total": total, "sections_running": running, "words": words,
            "short_of_floor": short}


def list_projects(db, student_id):
    rows = db.query(
        "SELECT id, name, subject, topic, version, created_at, updated_at, state "
        "FROM projects WHERE student_id = ? AND deleted = 0 ORDER BY updated_at DESC", (student_id,))
    out = []
    for row in rows:
        out.append({
            "id": row["id"], "name": row["name"], "subject": row["subject"],
            "topic": row["topic"], "version": row["version"],
            "created_at": row["created_at"], "updated_at": row["updated_at"],
            "progress": progress_of(row.get("state")),
        })
    return out


def get_project(db, student_id, project_id, with_images=True):
    row = db.one("SELECT * FROM projects WHERE id = ? AND deleted = 0", (project_id,))
    if not row or (student_id and row["student_id"] != student_id):
        return None
    try:
        state = json.loads(row.get("state") or "{}")
    except Exception:
        state = {}
    if with_images:
        state = inline_images(db, state)
    return {
        "id": row["id"], "name": row["name"], "subject": row["subject"], "topic": row["topic"],
        "version": row["version"], "created_at": row["created_at"], "updated_at": row["updated_at"],
        "state": state, "student_id": row["student_id"],
    }


def create_project(db, student_id, name="", state=None):
    state = state if isinstance(state, dict) else {}
    now = iso()
    project_id = "p" + uuid.uuid4().hex[:20]
    db.exec("INSERT INTO projects (id, student_id, name, subject, topic, state, version, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)",
            (project_id, student_id, str(name)[:200], str(state.get("subject") or "")[:200],
             str(state.get("topic") or "")[:400], "{}", now, now))
    if state:
        save_project(db, student_id, project_id, state, base_version=1)
    return get_project(db, student_id, project_id)


def save_project(db, student_id, project_id, state, base_version=None):
    """Write the state. Returns (ok, payload).

    A version mismatch is a 409 carrying the server's copy: that replaces the old
    per-tab stamp, and it also holds when the other writer is another device.
    """
    row = db.one("SELECT student_id, version FROM projects WHERE id = ? AND deleted = 0", (project_id,))
    if not row or row["student_id"] != student_id:
        return False, {"error": "no such project", "code": "not_found"}
    if base_version is not None and int(base_version) != int(row["version"]):
        return False, {"error": "someone saved a newer copy", "code": "conflict",
                       "project": get_project(db, student_id, project_id)}
    if not isinstance(state, dict):
        return False, {"error": "state must be an object", "code": "bad_state"}
    clean, assets = strip_images(state)
    payload = json.dumps(clean, ensure_ascii=False)
    now = iso()
    # The page sends {state, version} and nothing else, and the name used to be taken from
    # state.topic: a save before a topic was chosen replaced the stored name with "" and the
    # card read "بدون اسم". An empty incoming value keeps what is already stored.
    db.exec("UPDATE projects SET state = ?, "
            "name = COALESCE(NULLIF(?, ''), name), "
            "subject = COALESCE(NULLIF(?, ''), subject), "
            "topic = COALESCE(NULLIF(?, ''), topic), "
            "version = version + 1, updated_at = ? WHERE id = ?",
            (payload, str(state.get("projectName") or "")[:200],
             str(state.get("subject") or "")[:200], str(state.get("topic") or "")[:400], now, project_id))
    for asset_id, mime, raw in assets:
        sql = ("INSERT INTO project_assets (id, project_id, mime, bytes, created_at) VALUES (?, ?, ?, ?, ?) "
               "ON CONFLICT (id) DO NOTHING") if db.is_pg else \
              ("INSERT OR IGNORE INTO project_assets (id, project_id, mime, bytes, created_at) VALUES (?, ?, ?, ?, ?)")
        db.exec(sql, (asset_id, project_id, mime, raw, now))
    row = db.one("SELECT version FROM projects WHERE id = ?", (project_id,))
    return True, {"id": project_id, "version": row["version"], "updated_at": now}


def rename_project(db, student_id, project_id, name):
    row = db.one("SELECT student_id FROM projects WHERE id = ? AND deleted = 0", (project_id,))
    if not row or row["student_id"] != student_id:
        return False
    db.exec("UPDATE projects SET name = ?, updated_at = ? WHERE id = ?", (str(name)[:200], iso(), project_id))
    return True


def delete_project(db, student_id, project_id):
    row = db.one("SELECT student_id FROM projects WHERE id = ? AND deleted = 0", (project_id,))
    if not row or row["student_id"] != student_id:
        return False
    db.exec("UPDATE projects SET deleted = 1, updated_at = ? WHERE id = ?", (iso(), project_id))
    return True


def log_event(db, project_id, student_id, kind, section=None, provider=None, ms=None, ok=True, detail=None):
    try:
        db.exec("INSERT INTO project_events (id, project_id, student_id, kind, section, provider, ms, ok, detail, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("e" + uuid.uuid4().hex[:20], project_id, student_id, kind, section, provider, ms,
                 1 if ok else 0, (detail or "")[:400], iso()))
    except Exception:
        pass


def record_export(db, project_id, student_id, kind):
    try:
        db.exec("INSERT INTO exports (id, project_id, student_id, kind, created_at) VALUES (?, ?, ?, ?, ?)",
                ("x" + uuid.uuid4().hex[:20], project_id, student_id, kind, iso()))
    except Exception:
        pass


def owns(db, student_id, project_id):
    """Does this project belong to this student? Events and exports used to be
    written against any project id, so one student could leave rows on another
    student's project and in the owner's counters."""
    row = db.one("SELECT student_id FROM projects WHERE id = ? AND deleted = 0", (project_id,))
    return bool(row) and row["student_id"] == student_id
