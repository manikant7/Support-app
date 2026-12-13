"""Encrypts credentials for other systems before they are stored.

The key is SUPPORTAPP_SECRET_KEY. To replace it, put the new one first and keep the old one,
separated by a comma: everything that is saved from then on uses the new one.
"""

import base64
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi import HTTPException, status

from supportapp.core.config import get_settings


class SecretUnreadableError(Exception):
    """It was encrypted with a key that is no longer configured."""


def _derive(key: str) -> Fernet:
    hkdf = HKDF(algorithm=SHA256(), length=32, salt=None, info=b"supportapp credentials")
    return Fernet(base64.urlsafe_b64encode(hkdf.derive(key.encode())))


@lru_cache(maxsize=4)
def _cipher(keys: str) -> MultiFernet:
    return MultiFernet([_derive(key.strip()) for key in keys.split(",")])


def encrypt(text: str) -> str:
    keys = get_settings().secret_key.get_secret_value()
    if not keys:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "credentials cannot be stored, because SUPPORTAPP_SECRET_KEY is not set",
        )
    return _cipher(keys).encrypt(text.encode()).decode()


def decrypt(token: str) -> str:
    keys = get_settings().secret_key.get_secret_value()
    try:
        if not keys:
            raise SecretUnreadableError("SUPPORTAPP_SECRET_KEY is not set")
        return _cipher(keys).decrypt(token).decode()
    except InvalidToken as error:
        raise SecretUnreadableError("SUPPORTAPP_SECRET_KEY has changed") from error
