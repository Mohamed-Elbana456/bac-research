#!/usr/bin/env python3
"""Pool mechanics without a real provider: a stub that answers 429, 500 and 200.

This proves rotation, parking and failover. A real key test is separate, because
the provider's own API is the only thing this stub cannot imitate.
"""
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

STUB_PORT = 8977
seen = []


class Stub(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        auth = self.headers.get("Authorization", "")
        key = auth.replace("Bearer ", "")
        seen.append(key)
        if key == "k-rate-limited":
            body = json.dumps({"error": "rate limited"}).encode()
            self.send_response(429)
            self.send_header("Retry-After", "2")
        elif key == "k-broken":
            body = json.dumps({"error": "boom"}).encode()
            self.send_response(500)
        elif key == "k-empty":
            body = json.dumps({"choices": [{"message": {"content": ""}}]}).encode()
            self.send_response(200)
        else:
            body = json.dumps({"choices": [{"message": {"content": "نهر النيل أطول أنهار العالم."}}],
                               "usage": {"completion_tokens": 11}}).encode()
            self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main():
    server = ThreadingHTTPServer(("127.0.0.1", STUB_PORT), Stub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    os.environ["GROQ_BASE_URL"] = "http://127.0.0.1:%d/chat" % STUB_PORT
    os.environ["GROQ_API_KEY_1"] = "k-rate-limited"
    os.environ["GROQ_API_KEY_2"] = "k-broken"
    os.environ["GROQ_API_KEY_3"] = "k-empty"
    os.environ["GROQ_API_KEY_4"] = "k-good"
    os.environ["DATABASE_URL"] = "sqlite:///data/pool_test.db"
    for stale in ("data/pool_test.db",):
        try:
            os.remove(os.path.join(HERE, stale))
        except OSError:
            pass

    from config import Config
    from db import Db
    from pool import Pool

    config = Config()
    db = Db("sqlite:///" + os.path.join(HERE, "data", "pool_test.db"))
    pool = Pool(config, db)
    print("keys loaded:", [k.name for k in pool.keys])
    attempts = []
    started = time.time()
    result = pool.generate([{"role": "user", "content": "اكتب جملة"}], 100,
                           on_attempt=lambda name, status, msg: attempts.append((name, status)))
    elapsed = time.time() - started
    ok = result["provider"] == "groq/groq-4" and "النيل" in result["text"]
    print(("PASS  " if ok else "FAIL  ") + "failover reached the healthy key", result, "in %.1fs" % elapsed)
    print("      attempts:", attempts)
    ok2 = len(attempts) == 3 and [a[0] for a in attempts] == ["groq/groq-1", "groq/groq-2", "groq/groq-3"]
    print(("PASS  " if ok2 else "FAIL  ") + "tried the rate-limited, broken and empty keys first", attempts)

    # the parked keys must be skipped, so the next call goes straight to the good one
    attempts.clear()
    started = time.time()
    pool.generate([{"role": "user", "content": "جملة تانية"}], 100,
                  on_attempt=lambda name, status, msg: attempts.append((name, status)))
    fast = time.time() - started
    ok3 = not attempts and fast < 1.0
    print(("PASS  " if ok3 else "FAIL  ") + "parked keys are skipped on the next call (%.2fs)" % fast)

    rows = db.query("SELECT provider, key_label, fails, next_at FROM key_state ORDER BY key_label")
    print("      key_state:", rows)
    ok4 = any(r["key_label"] == "groq-1" and float(r["next_at"] or 0) > time.time() for r in rows)
    print(("PASS  " if ok4 else "FAIL  ") + "the 429 parked its key in the database")
    server.shutdown()
    return 0 if (ok and ok2 and ok3 and ok4) else 1


if __name__ == "__main__":
    sys.exit(main())
