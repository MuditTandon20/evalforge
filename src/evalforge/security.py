"""API key generation & verification.

Key format:  ef_<prefix>_<secret>     e.g.  ef_3fa1b2c4_Zt9...

* ``prefix`` (8 hex chars) is stored in plaintext + indexed -> O(1) lookup.
* Only SHA-256(full key) is stored. If the DB leaks, keys can't be used.
* Why SHA-256 and not bcrypt/argon2? Those are for *low-entropy* human
  passwords. Our secret has 256 bits of randomness, so brute force is already
  impossible, and a fast hash keeps per-request auth at microseconds.
* ``hmac.compare_digest`` -> constant-time compare, no timing side channel.
* The ``ef_`` prefix makes leaked keys greppable by secret scanners (GitHub
  secret scanning, gitleaks) — the same trick Stripe (``sk_live_``) uses.
"""

import hashlib
import hmac
import secrets

KEY_TAG = "ef"


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def generate_api_key() -> tuple[str, str, str]:
    """Return (plaintext_key, prefix, key_hash)."""
    prefix = secrets.token_hex(4)
    secret = secrets.token_urlsafe(32)
    key = f"{KEY_TAG}_{prefix}_{secret}"
    return key, prefix, hash_key(key)


def parse_prefix(key: str) -> str:
    parts = key.split("_", 2)
    if len(parts) != 3 or parts[0] != KEY_TAG or len(parts[1]) != 8:
        raise ValueError("malformed api key")
    return parts[1]


def verify_key(key: str, stored_hash: str) -> bool:
    return hmac.compare_digest(hash_key(key), stored_hash)
