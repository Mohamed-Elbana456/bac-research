"""Owner settings, stored in the database so a redeploy keeps them.

The generator reads these at run time, not at boot: the page asks for them every
time it loads and the server reads them on every signup and every generate, so a
change in the panel takes effect on the next run with no redeploy.
"""

DEFAULTS = {
    "signups_mode": "open",      # open = anyone, code = an invite code, closed = nobody
    "daily_cap_default": 0,      # 0 means "use DAILY_CALLS_PER_STUDENT from the env"
    "words_min": 3500,           # the owner's floor: no paper under 3,500 words, checked by the export guard
    "words_max": 5000,
    "words_target": 4200,        # what the prompts aim at, so a normal run lands above the floor
    "sheets_min": 15,            # the printed-page window
    "sheets_max": 17,
    "section_words": 220,        # what one generated part is asked for
    "run_max_parts": 60,         # how many parts one run may queue
}

LIMITS = {
    "daily_cap_default": (0, 5000),
    "words_min": (300, 20000),
    "words_max": (300, 20000),
    "words_target": (300, 20000),
    "sheets_min": (3, 80),
    "sheets_max": (3, 80),
    "section_words": (60, 1500),
    "run_max_parts": (1, 200),
}

INT_KEYS = tuple(k for k in DEFAULTS if k not in ("signups_mode",))
SIGNUP_MODES = ("open", "code", "closed")


def _cast(key, raw):
    """A stored value is TEXT in the table; give back the type the code expects."""
    if key == "signups_mode":
        text = str(raw).strip().lower()
        return text if text in SIGNUP_MODES else DEFAULTS[key]
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return DEFAULTS[key]


def all_values(db):
    """Every setting, with the defaults filling anything never written."""
    values = dict(DEFAULTS)
    try:
        rows = db.query("SELECT key, value FROM settings")
    except Exception:
        rows = []
    for row in rows:
        key = row.get("key")
        if key in DEFAULTS:
            values[key] = _cast(key, row.get("value"))
    return values


def get(db, key):
    return all_values(db).get(key, DEFAULTS.get(key))


def coerce(key, value):
    """Validate one incoming value. Returns (ok, value_or_message)."""
    if key not in DEFAULTS:
        return False, "unknown setting"
    if key == "signups_mode":
        text = str(value).strip().lower() if isinstance(value, (str, bool)) else ""
        if isinstance(value, bool):
            text = "open" if value else "closed"
        if text in SIGNUP_MODES:
            return True, text
        return False, "signups_mode must be open, code or closed"
    if isinstance(value, bool):
        return False, "%s must be a number" % key
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return False, "%s must be a number" % key
    low, high = LIMITS[key]
    if number < low or number > high:
        return False, "%s must be between %d and %d" % (key, low, high)
    return True, number


def set_many(db, patch, actor="", when=""):
    """Write the valid values. Returns (changes, errors).

    The whole patch is checked against the values it would produce before any of
    it is written, so a window that would not make sense leaves the stored
    settings exactly as they were. A change is (key, before, after) so the caller
    can put the real from/to in the audit log, not just "settings changed".
    """
    current = all_values(db)
    prospective = dict(current)
    accepted, errors = [], []
    for key, value in (patch or {}).items():
        ok, result = coerce(key, value)
        if not ok:
            errors.append(result)
            continue
        if current.get(key) == result:
            continue
        prospective[key] = result
        accepted.append((key, current.get(key), result))
    if prospective["words_min"] > prospective["words_max"]:
        errors.append("words_min cannot be above words_max")
    if prospective["sheets_min"] > prospective["sheets_max"]:
        errors.append("sheets_min cannot be above sheets_max")
    if errors:
        return [], errors
    changes = []
    for key, before, after in accepted:
        db.exec("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (key) DO UPDATE SET value = ?, updated_at = ?, updated_by = ?",
                (key, _to_text(after), when, actor, _to_text(after), when, actor))
        changes.append((key, before, after))
    return changes, errors


def _to_text(value):
    if isinstance(value, bool):
        return "1" if value else "0"
    return str(value)


def cap_for(db, student=None, env_default=200):
    """The per-student cap: their own override, then the owner's default, then the env."""
    values = all_values(db)
    if student and student.get("daily_cap") not in (None, "", 0):
        try:
            return int(student["daily_cap"])
        except (TypeError, ValueError):
            pass
    if values.get("daily_cap_default"):
        return int(values["daily_cap_default"])
    return int(env_default or 0)
