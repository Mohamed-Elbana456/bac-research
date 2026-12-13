#!/usr/bin/env python3
"""Where it gives up: a burst of students at once, measured.

Run against a fresh local server:
  OWNER_EMAIL=owner@test.local BOOTSTRAP_OWNER_PASSWORD=owner-pass-123 \
  SIGNUP_PER_HOUR=500 PORT=8160 python3 app.py
  python3 test/load_test.py http://127.0.0.1:8160
"""
import json
import os
import statistics
import sys
import threading
import time
import urllib.error
import urllib.request

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8160").rstrip("/")
PASSED, FAILED = [], []

if not any(h in BASE for h in ("127.0.0.1", "localhost")) and "--allow-prod" not in sys.argv:
    sys.exit("refusing to run against %s." % BASE)


def call(path, method="GET", body=None, token=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    started = time.time()
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            resp.read()
            return resp.status, time.time() - started
    except urllib.error.HTTPError as err:
        err.read()
        return err.code, time.time() - started
    except Exception:
        return 0, time.time() - started


def check(name, ok, detail=""):
    (PASSED if ok else FAILED).append(name)
    print(("PASS  " if ok else "FAIL  ") + name + (("  — " + str(detail)[:240]) if detail else ""))


def burst(label, n, fn):
    results = []
    lock = threading.Lock()

    def one(i):
        status, seconds = fn(i)
        with lock:
            results.append((status, seconds))

    threads = [threading.Thread(target=one, args=(i,)) for i in range(n)]
    started = time.time()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    wall = time.time() - started
    times = sorted(s for _, s in results)
    p50 = statistics.median(times) * 1000
    p95 = times[int(len(times) * 0.95) - 1] * 1000
    # 503 is the honest answer when no provider keys are configured; 500 and a dead
    # socket are what this looks for
    bad = [s for s, _ in results if s == 0 or s >= 500 and s != 503]
    print("  %-28s %3d at once: wall %.1fs, p50 %.0f ms, p95 %.0f ms, failures %d"
          % (label, n, wall, p50, p95, len(bad)))
    return [s for s, _ in results], bad


def json_call(path, method="GET", body=None, token=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as err:
        try:
            return err.code, json.loads(err.read() or b"{}")
        except Exception:
            return err.code, {}


stamp = os.urandom(3).hex()
status, made = json_call("/api/signup", "POST", {"email": "load%s@example.com" % stamp, "password": "student-pass-1"})
with urllib.request.urlopen(urllib.request.Request(BASE + "/api/login", data=json.dumps(
        {"email": "load%s@example.com" % stamp, "password": "student-pass-1"}).encode(),
        headers={"Content-Type": "application/json"}, method="POST")) as resp:
    tok = json.loads(resp.read())["token"]

codes, bad = burst("health (no session)", 60, lambda i: call("/api/health"))
check("60 unauthenticated requests at once: none fail", not bad, bad)

codes, bad = burst("projects list", 40, lambda i: call("/api/projects", token=tok))
check("40 signed-in list reads at once: none fail", not bad, bad)

status, created = json_call("/api/projects", "POST", {"name": "حمل", "state": {}}, token=tok)
pid = ((created.get("project") or {}).get("id")) or ""


def save(i):
    return call("/api/projects/" + pid, "PUT", {"state": {"topic": "حمل %d" % i}, "version": None}, token=tok)


# version None means "no version check" only if the server allows it: it does not, so
# every write after the first answers 409. What matters here is that none of them 500.
codes, bad = burst("project saves", 30, save)
check("30 saves at once: every answer is 200 or 409, no 500s", not bad and set(codes) <= {200, 409}, sorted(set(codes)))

codes, bad = burst("generate (no keys configured)", 20, lambda i: call(
    "/api/generate", "POST", {"messages": [{"content": "اكتب سطر"}], "max_tokens": 100}, token=tok))
check("20 generation requests at once: none fail with a 500 or a dead socket",
      not bad and set(codes) <= {200, 429, 503}, (sorted(set(codes)), bad))

codes, bad = burst("signup storm", 20, lambda i: call(
    "/api/signup", "POST", {"email": "storm%s%d@example.com" % (stamp, i), "password": "student-pass-1"}))
check("20 signups at once: the ceiling refuses the extras instead of failing them",
      all(c in (201, 429) for c in codes), sorted(set(codes)))

print()
print("%d checks, %d failed" % (len(PASSED) + len(FAILED), len(FAILED)))
sys.exit(1 if FAILED else 0)
