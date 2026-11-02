"""
tests/test_security.py
========================
Unit tests for password hashing (Argon2id) and JWT token generation/validation.
No database required — pure unit tests.
"""
from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from jose import JWTError

from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    needs_rehash,
    verify_password,
)


class TestArgon2Password:
    def test_hash_is_not_plaintext(self):
        hashed = hash_password("mysecretpassword")
        assert hashed != "mysecretpassword"
        assert hashed.startswith("$argon2")

    def test_verify_correct_password(self):
        hashed = hash_password("correct-horse-battery-staple")
        assert verify_password("correct-horse-battery-staple", hashed) is True

    def test_verify_wrong_password(self):
        hashed = hash_password("correct-horse-battery-staple")
        assert verify_password("wrong-password", hashed) is False

    def test_verify_never_raises(self):
        # Should return False, not raise
        result = verify_password("anything", "not-a-valid-hash")
        assert result is False

    def test_two_hashes_differ(self):
        h1 = hash_password("same-password")
        h2 = hash_password("same-password")
        # Argon2 includes a random salt — hashes must differ
        assert h1 != h2


class TestJWT:
    def test_create_and_decode_token(self):
        user_id = uuid.uuid4()
        token = create_access_token(user_id)
        decoded_id = decode_access_token(token)
        assert decoded_id == str(user_id)

    def test_tampered_token_raises(self):
        user_id = uuid.uuid4()
        token = create_access_token(user_id)
        tampered = token[:-5] + "XXXXX"
        with pytest.raises(JWTError):
            decode_access_token(tampered)

    def test_invalid_token_raises(self):
        with pytest.raises(JWTError):
            decode_access_token("not.a.token")

    def test_token_contains_user_uuid(self):
        user_id = uuid.uuid4()
        token = create_access_token(user_id)
        sub = decode_access_token(token)
        assert uuid.UUID(sub) == user_id
