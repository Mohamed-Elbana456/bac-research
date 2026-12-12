"""The key pool: every free provider key, its own rate state, and failover.

A call takes the healthiest key, and if that key says no (429, 5xx, timeout,
dead model) the next key and then the next provider is tried before the student
sees anything. Rate state is kept per key and written to the database, so a
restart on a sleeping instance does not reset a daily quota the provider has
already counted.
"""
import collections
import threading
import time
from datetime import datetime, timezone

import providers as provider_api


class Busy(Exception):
    """No key can take the call right now."""

    def __init__(self, retry_after):
        super().__init__("busy")
        self.retry_after = max(1, int(retry_after))


class Key:
    __slots__ = ("provider", "label", "secret", "next_at", "fails", "day", "day_calls", "window", "dead_until", "last_used")

    def __init__(self, provider, label, secret, next_at=0.0, fails=0, day="", day_calls=0):
        self.provider = provider
        self.label = label
        self.secret = secret
        self.next_at = next_at
        self.fails = fails
        self.day = day
        self.day_calls = day_calls
        self.window = collections.deque()
        self.dead_until = 0.0
        self.last_used = 0.0

    @property
    def name(self):
        return "%s/%s" % (self.provider, self.label)


def _today():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


class Pool:
    def __init__(self, config, db):
        self.config = config
        self.db = db
        self.lock = threading.Lock()
        self.keys = []
        self._load()

    def _load(self):
        for provider, values in self.config.keys.items():
            if provider not in provider_api.PROVIDERS:
                continue
            for label, secret in values:
                row = None
                try:
                    row = self.db.one("SELECT next_at, fails, day, day_calls FROM key_state "
                                      "WHERE provider = ? AND key_label = ?", (provider, label))
                except Exception:
                    row = None
                key = Key(provider, label, secret,
                          float(row["next_at"] or 0) if row else 0.0,
                          int(row["fails"] or 0) if row else 0,
                          (row["day"] or "") if row else "",
                          int(row["day_calls"] or 0) if row else 0)
                self.keys.append(key)

    # ---- state ---------------------------------------------------------
    def _persist(self, key):
        try:
            sql = ("INSERT INTO key_state (provider, key_label, next_at, fails, day, day_calls) "
                   "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (provider, key_label) DO UPDATE SET "
                   "next_at = EXCLUDED.next_at, fails = EXCLUDED.fails, day = EXCLUDED.day, "
                   "day_calls = EXCLUDED.day_calls") if self.db.is_pg else \
                  ("INSERT INTO key_state (provider, key_label, next_at, fails, day, day_calls) "
                   "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (provider, key_label) DO UPDATE SET "
                   "next_at = excluded.next_at, fails = excluded.fails, day = excluded.day, "
                   "day_calls = excluded.day_calls")
            self.db.exec(sql, (key.provider, key.label, key.next_at, key.fails, key.day, key.day_calls))
        except Exception:
            pass

    def _charge(self, key):
        today = _today()
        if key.day != today:
            key.day = today
            key.day_calls = 0
        key.day_calls += 1
        now = time.time()
        key.window.append(now)
        while key.window and key.window[0] < now - 60:
            key.window.popleft()
        self._persist(key)

    def _park(self, key, seconds, hard=False):
        key.next_at = time.time() + max(1.0, seconds)
        key.fails += 1
        if hard:
            key.dead_until = time.time() + seconds
        self._persist(key)

    # ---- selection -----------------------------------------------------
    def _capacity(self, key, now):
        spec = provider_api.PROVIDERS.get(key.provider, {})
        per_minute = spec.get("per_minute", 20)
        per_day = spec.get("per_day", 1000)
        while key.window and key.window[0] < now - 60:
            key.window.popleft()
        day_calls = key.day_calls if key.day == _today() else 0
        return {
            "ready_at": max(key.next_at, key.dead_until),
            "minute_room": per_minute - len(key.window),
            "day_room": per_day - day_calls,
        }

    def candidates(self):
        """Spread the load: least recently used key first, then the healthiest.

        Sorting by headroom alone sent every call to the provider with the biggest
        allowance (Cloudflare), which concentrates a project's sections on one
        provider. Round-robin over keys keeps all five working in parallel, which
        is what actually raises throughput; a parked key still falls to the back
        because it is not ready yet.
        """
        now = time.time()
        scored = []
        with self.lock:
            for key in self.keys:
                cap = self._capacity(key, now)
                if cap["minute_room"] <= 0 or cap["day_room"] <= 0:
                    continue
                not_ready = 1 if cap["ready_at"] > now else 0
                scored.append((not_ready, key.last_used, -cap["minute_room"], key))
        scored.sort(key=lambda item: (item[0], item[1], item[2]))
        return [item[3] for item in scored]

    def snapshot(self):
        now = time.time()
        ready = 0
        soonest = None
        with self.lock:
            for key in self.keys:
                cap = self._capacity(key, now)
                if cap["ready_at"] <= now and cap["minute_room"] > 0 and cap["day_room"] > 0:
                    ready += 1
                else:
                    wait = max(0.0, cap["ready_at"] - now)
                    soonest = wait if soonest is None else min(soonest, wait)
        return {"keys": len(self.keys), "ready": ready, "next_ready_in": round(soonest or 0, 1),
                "providers": sorted({k.provider for k in self.keys})}

    # ---- the call ------------------------------------------------------
    def generate(self, messages, max_tokens, on_attempt=None):
        """One reply, whatever it takes. Raises Busy when nothing can serve it."""
        tried = set()
        last_wait = None
        for _ in range(max(1, len(self.keys) * 2)):
            # candidates() takes the lock itself; taking it again here deadlocks
            picked = None
            for key in self.candidates():
                if key.name not in tried:
                    picked = key
                    break
            if picked is None:
                break
            tried.add(picked.name)
            models = self.config.models.get(picked.provider) or [""]
            started = time.time()
            with self.lock:
                self._charge(picked)
                # stamp the key when the call STARTS: six requests that arrive
                # together then see each other and rotate instead of all choosing
                # the same provider before any of them finishes.
                picked.last_used = time.time()
            text = ""
            tokens = 0
            failed = False
            refused_model = False
            for model in models:
                try:
                    text, tokens = provider_api.call(picked.provider, picked.secret, model, messages, max_tokens,
                                                     self.config.cloudflare_account)
                except provider_api.ProviderError as err:
                    status = err.status
                    if on_attempt:
                        on_attempt("%s:%s" % (picked.name, model), status, str(err.message)[:160])
                    if status in (400, 404, 422):
                        # this key cannot use this model: try the next model on the same key
                        refused_model = True
                        continue
                    if status == 429:
                        wait = err.retry_after or 45
                        self._park(picked, min(wait, 600))
                        last_wait = min(wait, 600)
                    elif status in (401, 403):
                        self._park(picked, 1800, hard=True)
                    else:
                        self._park(picked, 30)
                        last_wait = 30
                    failed = True
                    break
                except Exception as err:  # noqa: BLE001 - never let one key kill the call
                    self._park(picked, 30)
                    if on_attempt:
                        on_attempt("%s:%s" % (picked.name, model), 0, str(err)[:160])
                    failed = True
                    break
                failed = False
                refused_model = False
                break
            if failed:
                continue
            if refused_model:
                # every model on this key refused the request as a bad request
                self._park(picked, 600, hard=True)
                last_wait = 30
                continue
            if not str(text or "").strip():
                self._park(picked, 20)
                if on_attempt:
                    on_attempt(picked.name, 0, "empty reply")
                continue
            elapsed = int((time.time() - started) * 1000)
            with self.lock:
                picked.fails = 0
                picked.last_used = time.time()
                self._persist(picked)
            return {"text": text, "provider": picked.name, "ms": elapsed, "tokens": tokens}
        # nothing worked: tell the student how long to wait, honestly
        wait = last_wait or 20
        if not self.keys:
            raise Busy(30)
        raise Busy(wait)

    def record_usage(self, db, student_id, provider, tokens):
        day = _today()
        try:
            sql = ("INSERT INTO usage (id, student_id, day, provider, calls, tokens) VALUES (?, ?, ?, ?, 1, ?) "
                   "ON CONFLICT (student_id, day, provider) DO UPDATE SET calls = usage.calls + 1, "
                   "tokens = usage.tokens + EXCLUDED.tokens") if db.is_pg else \
                  ("INSERT INTO usage (id, student_id, day, provider, calls, tokens) VALUES (?, ?, ?, ?, 1, ?) "
                   "ON CONFLICT (student_id, day, provider) DO UPDATE SET calls = calls + 1, tokens = tokens + excluded.tokens")
            db.exec(sql, ("u" + str(abs(hash((student_id, day, provider))) % 10 ** 18), student_id, day, provider, tokens))
        except Exception:
            pass
