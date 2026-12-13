"""Telegram alerts for the owner.

The owner wants to hear about a broken run himself, not read it later. The bot
token and chat id come from the environment (TELEGRAM_ALERT_TOKEN,
TELEGRAM_ALERT_CHAT_ID); when either is missing the app behaves exactly as
before and simply sends nothing.

Three things are worth a message: an unhandled server error, the same error
repeating, and a generation that fails for a student. Everything else stays in
the error log. Messages are deduplicated by a key and rate-limited, because an
alert channel that pings forty times for one bug gets muted and then misses the
one that mattered.
"""
import json
import os
import threading
import time
import urllib.request

API = os.environ.get("TELEGRAM_ALERT_API", "https://api.telegram.org").rstrip("/")
REPEAT_WINDOW_SECONDS = 10 * 60      # "3 times in 10 minutes" as asked
SAME_ALERT_QUIET_SECONDS = 30 * 60   # one message per key per half hour
MIN_GAP_SECONDS = 5                  # never flood the chat

_lock = threading.Lock()
_last_sent = {}       # key -> unix time of the last message sent for that key
_last_any = [0.0]


def token():
    return (os.environ.get("TELEGRAM_ALERT_TOKEN") or "").strip()


def chat_id():
    return (os.environ.get("TELEGRAM_ALERT_CHAT_ID") or "").strip()


def enabled():
    return bool(token() and chat_id())


def _post(text):
    """Send one message. Never raises, never blocks the request for long."""
    if not enabled():
        return False
    url = "%s/bot%s/sendMessage" % (API, token())
    body = json.dumps({"chat_id": chat_id(), "text": text,
                       "disable_web_page_preview": True}).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return 200 <= resp.status < 300
    except Exception as exc:  # noqa: BLE001 - a failed alert must never fail a request
        try:
            import sys
            # the token is never printed: only the reason
            sys.stderr.write("telegram alert failed: %s\n" % type(exc).__name__)
        except Exception:
            pass
        return False


def _should_send(key, urgent=False):
    now = time.time()
    with _lock:
        last = _last_sent.get(key, 0)
        if now - last < SAME_ALERT_QUIET_SECONDS:
            return False
        # a repeat or a stopped run is the message that matters most, so it may land
        # closer to the previous one; only the per-key quiet still applies to it
        if not urgent and now - _last_any[0] < MIN_GAP_SECONDS:
            return False
        _last_sent[key] = now
        _last_any[0] = now
        return True


def send(text, key, background=True, urgent=False):
    """Send if this key has been quiet. Returns True when a message went out."""
    if not enabled():
        return False
    if not _should_send(key, urgent):
        return False
    if background:
        threading.Thread(target=_post, args=(text,), daemon=True).start()
        return True
    return _post(text)


def _line(kind, route, request_id, reason):
    return "%s\nroute: %s\nrequest: %s\n%s" % (kind, route, request_id, reason)


def error(request_id, route, method, message, when):
    """An unhandled server error."""
    return send(_line("خطأ في الخادم", "%s %s" % (method, route), request_id,
                      "الوقت: %s\nالسبب: %s" % (when, str(message)[:300])),
                key="error:%s:%s" % (route, str(message)[:120]))


def repeats(route, message, hits):
    """The same error came back often enough to be a bug, not a hiccup."""
    return send("خطأ متكرر\nroute: %s\n%d مرات في %d دقائق\nالسبب: %s"
                % (route, hits, REPEAT_WINDOW_SECONDS // 60, str(message)[:300]),
                key="repeat:%s:%s" % (route, str(message)[:120]), urgent=True)


def generate_failed(request_id, student_id, reason):
    """A student's generation stopped. The one alert that is always worth sending."""
    return send(_line("توليد اتوقف لطالب", "/api/generate", request_id,
                      "الطالب: %s\nالسبب: %s" % (str(student_id)[:40], str(reason)[:300])),
                key="generate:%s" % str(reason)[:80], urgent=True)
