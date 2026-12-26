"""AES-GCM at rest and a separate HMAC equality scope.

Keys come from the environment. Missing, short, or identical keys fail closed.
This module does not log plaintext. Python cannot guarantee that a str is wiped
from process memory after a comparison.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
from dataclasses import dataclass

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_KEY_BYTES = 32


@dataclass(frozen=True)
class IdentifierKeys:
    encryption_key: bytes
    hmac_key: bytes
    key_id: str


def _decode_key(name: str) -> bytes:
    raw = os.getenv(name, "").strip()
    if not raw:
        raise ValueError(f"{name} is missing")
    try:
        decoded = base64.b64decode(raw, validate=True)
    except Exception as exc:
        raise ValueError(f"{name} is not valid base64") from exc
    if len(decoded) != _KEY_BYTES:
        raise ValueError(f"{name} must be exactly {_KEY_BYTES} bytes")
    return decoded


def load_identifier_keys() -> IdentifierKeys:
    encryption_key = _decode_key("PAIRCLERK_IDENTIFIER_ENCRYPTION_KEY")
    hmac_key = _decode_key("PAIRCLERK_IDENTIFIER_HMAC_KEY")
    key_id = os.getenv("PAIRCLERK_IDENTIFIER_KEY_ID", "").strip()
    if not key_id:
        raise ValueError("PAIRCLERK_IDENTIFIER_KEY_ID is missing")
    if encryption_key == hmac_key:
        raise ValueError("Identifier encryption and equality keys must differ")
    return IdentifierKeys(encryption_key, hmac_key, key_id)


def associated_data(tenant: str, source: str, external_id: str, purpose: str, type_code: str, value_form: str) -> bytes:
    # Unit separator keeps the binding unambiguous without a NUL byte, which PostgreSQL text rejects.
    return "\x1f".join((tenant, source, external_id, purpose, type_code, value_form)).encode("utf-8")


def encrypt_identifier(plaintext: str, *, key: bytes, aad: bytes) -> tuple[str, str]:
    if len(key) != _KEY_BYTES:
        raise ValueError("Identifier encryption key is missing or too short")
    nonce = os.urandom(12)
    ciphertext = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), aad)
    return base64.b64encode(nonce).decode("ascii"), base64.b64encode(ciphertext).decode("ascii")


def decrypt_identifier(nonce_b64: str, ciphertext_b64: str, *, key: bytes, aad: bytes) -> str:
    try:
        nonce = base64.b64decode(nonce_b64, validate=True)
        ciphertext = base64.b64decode(ciphertext_b64, validate=True)
        plaintext = AESGCM(key).decrypt(nonce, ciphertext, aad)
    except Exception as exc:
        raise ValueError("Identifier ciphertext failed authentication") from exc
    return plaintext.decode("utf-8")


def equality_index(normalized_key: str, *, hmac_key: bytes, scope: str) -> str:
    """Keyed equality token. Not a partial-identifier index and not a plain hash."""
    if "partial" in scope.casefold():
        raise ValueError("Partial identifier indexes are not created")
    if len(hmac_key) != _KEY_BYTES:
        raise ValueError("Identifier equality key is missing or too short")
    material = b"equality\x00" + scope.encode("utf-8") + b"\x00" + normalized_key.encode("utf-8")
    digest = hmac.new(hmac_key, material, hashlib.sha256).hexdigest()
    plain = hashlib.sha256(normalized_key.encode("utf-8")).hexdigest()
    if digest == plain:
        raise ValueError("Identifier equality index failed closed")
    return digest
