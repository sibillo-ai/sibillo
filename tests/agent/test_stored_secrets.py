"""The format of the secrets stored in the database (MOD-002, ADR-0051, ADR-0156).

A stored secret is the byte 0x01, a 12-byte nonce and the AES-256-GCM
ciphertext with its tag, so that a later key or algorithm can take another
first byte (specs/contracts/database.md, "Stored secrets").
"""

from __future__ import annotations

import os
import uuid

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from sibillo_server.encryption import decrypt, decrypt_labelled, encrypt, encrypt_labelled

KEY = os.urandom(32)
ROW = uuid.uuid4()
PLAINTEXT = "sk-a-secret"
NONCE_BYTES = 12
TAG_BYTES = 16


@pytest.mark.spec("MOD-002", "OPS-005")
def test_a_stored_secret_starts_with_its_format() -> None:
    for stored in (encrypt(KEY, ROW, PLAINTEXT), encrypt_labelled(KEY, ROW, "access", PLAINTEXT)):
        assert stored[0] == 0x01
        assert len(stored) == 1 + NONCE_BYTES + len(PLAINTEXT.encode()) + TAG_BYTES
        assert PLAINTEXT.encode() not in stored
    assert decrypt(KEY, ROW, encrypt(KEY, ROW, PLAINTEXT)) == PLAINTEXT
    assert decrypt_labelled(KEY, ROW, "access", encrypt_labelled(KEY, ROW, "access", PLAINTEXT)) == PLAINTEXT


@pytest.mark.spec("MOD-002", "OPS-005")
def test_the_format_is_the_documented_one() -> None:
    stored = encrypt(KEY, ROW, PLAINTEXT)
    nonce, sealed = stored[1 : 1 + NONCE_BYTES], stored[1 + NONCE_BYTES :]
    # The associated data is the row's ID, as before the first byte (ADR-0051).
    assert AESGCM(KEY).decrypt(nonce, sealed, ROW.bytes).decode() == PLAINTEXT


@pytest.mark.spec("MOD-002", "OPS-005")
@pytest.mark.parametrize("first", [b"", b"\x00", b"\x02", b"\xff"], ids=["none", "zero", "two", "ff"])
def test_a_secret_of_another_format_is_refused(first: bytes) -> None:
    # Not 0x01 as its first byte, so that a secret without a format byte never passes for one by chance.
    nonce = b"\x07" + os.urandom(NONCE_BYTES - 1)
    stored = first + nonce + AESGCM(KEY).encrypt(nonce, PLAINTEXT.encode(), ROW.bytes)
    with pytest.raises(ValueError, match="format"):
        decrypt(KEY, ROW, stored)
