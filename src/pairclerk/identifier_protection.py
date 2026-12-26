"""Keyed, scope-separated tokens for identifier equality lookups.

Partial identifiers are not blocking keys. A partial lookup token can be built
only with HMAC key material that is distinct from the full-identifier key.
Plain hashes are not lookup tokens.
"""

from __future__ import annotations

import hashlib
import hmac

MIN_KEY_BYTES = 32
_SCOPES = frozenset({"full-id", "partial-last4"})


def _as_key(key: bytes | bytearray, label: str) -> bytes:
    if not isinstance(key, (bytes, bytearray)) or len(key) < MIN_KEY_BYTES:
        raise ValueError(f"{label} is missing or too short")
    return bytes(key)


def scoped_blind_index(value: str, *, key: bytes, scope: str) -> str:
    """HMAC-SHA256 equality token. The value is not included in errors."""
    if scope not in _SCOPES:
        raise ValueError("Unknown identifier index scope")
    if not isinstance(value, str):
        raise ValueError("Identifier index input must be text")
    material = scope.encode("utf-8") + b"\x00" + value.encode("utf-8")
    return hmac.new(_as_key(key, "Identifier index key"), material, hashlib.sha256).hexdigest()


def partial_identifier_lookup_token(value: str, *, partial_key: bytes, full_key: bytes) -> str:
    """Partial-identifier token. Refuses a shared key and a plain digest of the value."""
    partial = _as_key(partial_key, "Partial identifier index key")
    full = _as_key(full_key, "Full identifier index key")
    if partial == full:
        raise ValueError("Partial identifier index requires key material distinct from the full-id key")
    digest = scoped_blind_index(value, key=partial, scope="partial-last4")
    plain = hashlib.sha256(value.encode("utf-8")).hexdigest()
    if digest == plain:
        raise ValueError("Identifier index construction failed closed")
    return digest
