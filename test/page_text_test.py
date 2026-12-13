#!/usr/bin/env python3
"""The built page must not blame the wrong cause.

The delivered index.html carries its script compressed and base64'd, so this
reads it the way the browser does and then looks for the sentences that say what
actually happened. Each phrase here exists because the page used to say
something false in its place:

  * a rate-limited signup blamed the server ("مش قادر أوصل للسيرفر")
  * an expired session in the project list said the server was asleep
  * a failed save only turned a dot red, with no words at all

Run: python3 test/page_text_test.py [path/to/index.html]
"""
import base64
import os
import re
import sys
import zlib

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "index.html")

WANTED = [
    ("محاولات كتير في وقت قصير", "a rate-limited signup says so"),
    ("جلستك خلصت", "an ended session is named as an ended session"),
    ("شغلك مش وصل للسيرفر", "a failed save is said out loud"),
    ("مش قادر أفتح المشروع دلوقتي", "opening a project that fails says something the student can act on"),
    ("كود الدعوة", "the invite-code field exists"),
    ("كود الدعوة مش مظبوط", "an invite-code refusal has a sentence even when the server sends none"),
]


def script_text(path):
    """The page's own JavaScript, decompressed from the payload it ships."""
    raw = open(path, "r", encoding="utf-8", errors="replace").read()
    chunks = re.findall(r'B\+="([^"]*)"', raw)
    if not chunks:
        return raw
    joined = "".join(chunks)
    try:
        return zlib.decompress(base64.b64decode(joined), 16 + zlib.MAX_WBITS).decode("utf-8", "replace")
    except Exception:
        try:
            return zlib.decompress(base64.b64decode(joined)).decode("utf-8", "replace")
        except Exception:
            return ""


text = script_text(PAGE)
if not text:
    print("FAIL  could not read the page payload at %s" % PAGE)
    sys.exit(1)

failed = 0
for phrase, why in WANTED:
    ok = phrase in text
    print(("PASS  " if ok else "FAIL  ") + why + ("" if ok else "  — missing: " + phrase))
    failed += 0 if ok else 1

print()
print("%d checks, %d failed" % (len(WANTED), failed))
sys.exit(1 if failed else 0)
