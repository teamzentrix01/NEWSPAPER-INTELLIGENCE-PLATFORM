import base64
import hashlib
import hmac
import json
import os
import secrets
import time


def password_hash(password):
    salt = secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
    return (salt + key).hex()


def password_ok(password, encoded):
    raw = bytes.fromhex(encoded)
    actual = hashlib.scrypt(password.encode(), salt=raw[:16], n=2**15, r=8, p=1, maxmem=64 * 1024**2)
    return hmac.compare_digest(raw[16:], actual)


def token(purpose, ttl, **data):
    key = os.environ["SIGNING_SECRET"].encode()
    if len(key) < 32:
        raise ValueError("SIGNING_SECRET needs at least 32 characters")
    body = base64.urlsafe_b64encode(
        json.dumps(dict(data, purpose=purpose, exp=int(time.time()) + ttl)).encode()
    ).decode()
    return body + "." + hmac.new(key, body.encode(), "sha256").hexdigest()


def verify(value, purpose):
    body, sig = value.split(".")
    expected = hmac.new(os.environ["SIGNING_SECRET"].encode(), body.encode(), "sha256").hexdigest()
    if not hmac.compare_digest(sig, expected):
        raise ValueError("Invalid signature")
    data = json.loads(base64.urlsafe_b64decode(body))
    if data["purpose"] != purpose or data["exp"] <= time.time():
        raise ValueError("Expired or invalid token")
    return data
