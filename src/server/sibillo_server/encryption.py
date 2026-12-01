"""Encryption of the secrets stored in the database (MOD-002, ADR-0051, ADR-0099, ADR-0156).

AES-256-GCM under the key of `SIBILLO_SECRET_KEY`. The identifier of the
row is the associated data, so a ciphertext copied to another row does not
decrypt. A stored secret starts with the byte of its format, so that a new
key or algorithm can take another one later.
"""

from __future__ import annotations

import os
import uuid

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

NONCE_BYTES = 12
# The format of a stored secret: this byte, a 12-byte nonce, and the ciphertext with its tag (ADR-0156).
FORMAT = b"\x01"


def _seal(key: bytes, plaintext: str, associated: bytes) -> bytes:
    nonce = os.urandom(NONCE_BYTES)
    return FORMAT + nonce + AESGCM(key).encrypt(nonce, plaintext.encode(), associated)


def _open(key: bytes, stored: bytes, associated: bytes) -> str:
    if stored[:1] != FORMAT:
        raise ValueError("the stored secret is of another format than this version of Sibillo reads")
    nonce, sealed = stored[1 : 1 + NONCE_BYTES], stored[1 + NONCE_BYTES :]
    return AESGCM(key).decrypt(nonce, sealed, associated).decode()


def encrypt(key: bytes, configuration_id: uuid.UUID, plaintext: str) -> bytes:
    return _seal(key, plaintext, configuration_id.bytes)


def decrypt(key: bytes, configuration_id: uuid.UUID, ciphertext: bytes) -> str:
    return _open(key, ciphertext, configuration_id.bytes)


def _labelled(row_id: uuid.UUID, label: str) -> bytes:
    return row_id.bytes + b":" + label.encode()


def encrypt_labelled(key: bytes, row_id: uuid.UUID, label: str, plaintext: str) -> bytes:
    """Encrypt one of a row's secrets, with the row's ID and the secret's label as associated data (ADR-0099)."""
    return _seal(key, plaintext, _labelled(row_id, label))


def decrypt_labelled(key: bytes, row_id: uuid.UUID, label: str, ciphertext: bytes) -> str:
    return _open(key, ciphertext, _labelled(row_id, label))
