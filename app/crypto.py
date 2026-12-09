"""Encrypts users' AI keys at rest, and shows only their last four characters."""

from cryptography.fernet import Fernet, InvalidToken


class KeyBox:
    def __init__(self, key: str):
        self._fernet = Fernet(key.encode())

    def seal(self, secret: str) -> str:
        return self._fernet.encrypt(secret.encode()).decode()

    def open(self, sealed: str | None) -> str:
        if not sealed:
            return ""
        try:
            return self._fernet.decrypt(sealed.encode()).decode()
        except InvalidToken:  # the encryption key changed: the user must enter the key again
            return ""


def masked(secret: str) -> str:
    return f"••••{secret[-4:]}" if len(secret) > 8 else ("••••" if secret else "")
