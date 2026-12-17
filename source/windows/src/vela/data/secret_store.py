"""Secret store: Windows Credential Manager through ``keyring`` (CONTRACTS §2).

Replaces ``SecretCipher``/Android Keystore. ``keyring`` 25.7.0 API
verified against the installed source (``keyring/core.py``):
``get_password(service, username) -> str | None``,
``set_password(service, username, password)``,
``delete_password(service, username)`` which raises
``keyring.errors.PasswordDeleteError`` if the entry does not exist. Expected
backend on Windows: ``keyring.backends.Windows.WinVaultKeyring`` (entries of type
``CRED_TYPE_GENERIC``, target = service name).

Credential Manager limit: the blob of a generic credential is at most
2560 bytes (``CRED_MAX_CREDENTIAL_BLOB_SIZE``) and the backend writes it
in UTF-16. For this reason the value is split into chunks of :data:`CHUNK_CHARS`
characters (at most 4 UTF-16 bytes each: 2000 bytes), stored as entries
``<service>:<key>#<n>``.

The store is injectable (:class:`SecretStore`): tests use an in-memory store
and never touch the real Credential Manager.
"""

from __future__ import annotations

from typing import Any, Protocol

import keyring
import keyring.errors

SERVICE = "VELA-XDCC"
"""Prefix of the targets in the Credential Manager (no personal data in the name)."""
CHUNK_CHARS = 500
_USERNAME = "vela"
_MAX_CHUNKS = 64


class SecretStoreError(Exception):
    """Secret store error (code ``SEC-STORE``); the message never contains the secret."""


class SecretStore(Protocol):
    """Key → text secret store."""

    def get(self, key: str) -> str | None:
        """Stored secret, ``None`` if absent."""
        ...

    def set(self, key: str, value: str) -> None:
        """Store or replace the secret."""
        ...

    def delete(self, key: str) -> None:
        """Remove the secret; no error if it does not exist (idempotent)."""
        ...


class KeyringBackend(Protocol):
    """Subset of the ``keyring`` API used here (the ``keyring`` module itself satisfies it)."""

    def get_password(self, service_name: str, username: str) -> str | None:
        """See ``keyring.get_password``."""
        ...

    def set_password(self, service_name: str, username: str, password: str) -> None:
        """See ``keyring.set_password``."""
        ...

    def delete_password(self, service_name: str, username: str) -> None:
        """See ``keyring.delete_password``."""
        ...


class KeyringSecretStore:
    """:class:`SecretStore` on the Credential Manager, split into chunks.

    ``backend`` = ``None`` uses the ``keyring`` module (system backend).
    """

    def __init__(self, backend: KeyringBackend | None = None, service: str = SERVICE) -> None:
        self._backend: Any = backend if backend is not None else keyring
        self._service = service

    def _target(self, key: str, n: int) -> str:
        return f"{self._service}:{key}#{n}"

    def get(self, key: str) -> str | None:
        """Reassemble the chunks in order; ``None`` if the first is missing."""
        parts: list[str] = []
        try:
            for n in range(_MAX_CHUNKS):
                part = self._backend.get_password(self._target(key, n), _USERNAME)
                if part is None:
                    break
                parts.append(part)
        except keyring.errors.KeyringError as e:
            raise SecretStoreError(f"secret read failed: {type(e).__name__}") from None
        return "".join(parts) if parts else None

    def set(self, key: str, value: str) -> None:
        """Write the chunks and remove the excess ones of a previous longer value."""
        chunks = [value[i : i + CHUNK_CHARS] for i in range(0, len(value), CHUNK_CHARS)] or [""]
        if len(chunks) > _MAX_CHUNKS:
            raise SecretStoreError("secret too long")
        try:
            for n, chunk in enumerate(chunks):
                self._backend.set_password(self._target(key, n), _USERNAME, chunk)
        except keyring.errors.KeyringError as e:
            raise SecretStoreError(f"secret write failed: {type(e).__name__}") from None
        self._delete_from(key, len(chunks))

    def delete(self, key: str) -> None:
        """Remove all chunks of the key."""
        self._delete_from(key, 0)

    def _delete_from(self, key: str, start: int) -> None:
        try:
            for n in range(start, _MAX_CHUNKS):
                if self._backend.get_password(self._target(key, n), _USERNAME) is None:
                    break
                try:
                    self._backend.delete_password(self._target(key, n), _USERNAME)
                except keyring.errors.PasswordDeleteError:
                    break
        except keyring.errors.KeyringError as e:
            raise SecretStoreError(f"secret removal failed: {type(e).__name__}") from None


def active_backend_name() -> str:
    """Qualified name of the active ``keyring`` backend (diagnostics, no access to secrets)."""
    kr = keyring.get_keyring()
    return f"{type(kr).__module__}.{type(kr).__qualname__}"
