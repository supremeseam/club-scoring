"""Shared test setup.

Real password hashing is slow on purpose, and most tests log someone in. Tests that don't look at the stored hash use a
fast one instead, which takes the suite from minutes to seconds. `tests/test_auth_hardening.py` checks that the real
settings keep a slow hash.
"""
import pytest

FAST_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]


@pytest.fixture(autouse=True)
def fast_password_hashing(settings):
    settings.PASSWORD_HASHERS = FAST_HASHERS
