#!/usr/bin/env python3
"""The per-IP ceiling must not be resettable by a client-written X-Forwarded-For.

Run against a fresh local server started with SIGNUP_PER_HOUR=5:
  python3 test/rate_limit_test.py http://127.0.0.1:8125
It signs up throwaway students on purpose, so point it at a local server only.
"""
import json, sys, urllib.request, urllib.error

BASE = sys.argv[1]


def post(path, body, xff=None):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(), method="POST")
    req.add_header("Content-Type", "application/json")
    if xff is not None:
        req.add_header("X-Forwarded-For", xff)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read() or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or "{}")
        except Exception:
            return e.code, {}


print("-- five signups, each with a different fake XFF entry in front of the proxy's own")
for i in range(1, 6):
    st, body = post("/api/signup", {"email": "s%d@example.com" % i, "password": "pass-pass-1"},
                    xff="9.9.9.%d, 127.0.0.1" % i)
    print("  attempt", i, st, body.get("code"))
print("-- the sixth, with yet another fake entry: must be refused, and it says what it counted")
st, body = post("/api/signup", {"email": "s6@example.com", "password": "pass-pass-1"}, xff="9.9.9.99, 127.0.0.1")
print("  attempt 6", st, body.get("code"), body.get("counted_as"))
print("-- a request with no XFF at all lands in the same bucket")
st, body = post("/api/signup", {"email": "s7@example.com", "password": "pass-pass-1"})
print("  attempt 7", st, body.get("code"), body.get("counted_as"))
