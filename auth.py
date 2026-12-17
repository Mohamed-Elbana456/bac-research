"""Passwords and sessions.

PBKDF2-HMAC-SHA256 from the standard library: no compiled dependency to break
the MARFA build, and 260k rounds is a sane cost for a login. Session tokens are
random, stored only as a peppered SHA-256, and sent by the client in an
Authorization header (the front-end is on github.io, so a third-party cookie
would be blocked by the browser anyway).
"""
import hashlib
import hmac
import secrets
import time

ROUNDS = 260000


def hash_password(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ROUNDS)
    return "pbkdf2$%d$%s$%s" % (ROUNDS, salt.hex(), digest.hex())


def verify_password(password, stored):
    try:
        algo, rounds, salt_hex, digest_hex = stored.split("$")
        if algo != "pbkdf2":
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(rounds))
        return hmac.compare_digest(digest.hex(), digest_hex)
    except Exception:
        return False


def new_token():
    return secrets.token_urlsafe(32)


def token_hash(token, pepper):
    return hashlib.sha256((pepper + "|" + token).encode("utf-8")).hexdigest()


def iso(ts=None):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts if ts is not None else time.time()))


def normalise_email(email):
    # a JSON body can carry anything here; a dict or a list used to raise and turn
    # a malformed signup into a 500 instead of a clean 400
    if not isinstance(email, str):
        return ""
    text = email.strip().lower()
    # a megabyte of text is not an address, and it used to be accepted and stored
    if len(text) > 254:
        return ""
    return text


def new_password(length=12):
    """A readable temporary password for an owner-run reset.

    No 0/O/1/l/I, so it can be read out over the phone without a second guess.
    """
    import secrets
    alphabet = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(length))

# ---- password reset codes -------------------------------------------------
# The reset no longer depends on an email token that expires: the student asks
# from the app, the request lands in the owner panel, and the owner hands back a
# short one-time code. The code is stored only as a hash, and it burns on use.
RESET_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"


def new_reset_code(length=6):
    import os
    raw = os.urandom(length)
    return "".join(RESET_ALPHABET[b % len(RESET_ALPHABET)] for b in raw)


def reset_code_hash(code):
    return hashlib.sha256(("munjez-reset|" + str(code or "").strip().upper()).encode("utf-8")).hexdigest()
