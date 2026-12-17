"""Server profiles in SQLite with secrets in the Credential Manager (port of `ServerRepository.kt`).

The ``server_profiles`` table never contains secrets: only the ``has_secrets``
flag. Secrets (server password, SASL password, on-connect commands,
channel keys) are serialized as JSON and stored in the injected store
(:class:`vela.data.secret_store.SecretStore`) under the key ``profile:<id>``.
Ids use ``AUTOINCREMENT``: a deleted id is never reassigned, so an orphaned
secret never ends up on another profile.

Order of operations in :meth:`ServerRepository.save`: row and secret in the
same SQLite transaction; if the secret store fails, the row is rolled back.

Threading: no state of its own; per-thread connection of
:class:`vela.data.database.Database`.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from typing import Any

from vela.data.database import Database
from vela.data.index_repository import now_ms
from vela.data.secret_store import SecretStore, SecretStoreError
from vela.data.server_profile import ProfileSecrets, ServerProfile, validate


class InvalidProfileError(ValueError):
    """Invalid profile (equivalent of `IllegalArgumentException` on Android)."""

    def __init__(self, fields: list[str]) -> None:
        super().__init__("invalid profile: " + ", ".join(fields))
        self.fields = fields


def _secret_key(profile_id: int) -> str:
    return f"profile:{profile_id}"


def _none_if_blank(s: str | None) -> str | None:
    if s is None:
        return None
    t = s.strip()
    return t or None


class ServerRepository:
    """Server profile access; ``clock`` is injectable for tests."""

    def __init__(self, db: Database, secrets: SecretStore, clock: Callable[[], int] = now_ms) -> None:
        self._db = db
        self._secrets = secrets
        self._clock = clock

    def list_profiles(self) -> list[ServerProfile]:
        """List ordered by name, without secrets: the list UI does not need them."""
        rows = self._db.connection().execute("SELECT * FROM server_profiles ORDER BY name COLLATE NOCASE, id")
        return [self._to_model(r, None) for r in rows.fetchall()]

    def get(self, profile_id: int) -> ServerProfile | None:
        """Profile with the secrets read from the store; ``None`` if the id does not exist."""
        r = self._db.connection().execute("SELECT * FROM server_profiles WHERE id = ?", (profile_id,)).fetchone()
        if r is None:
            return None
        if not r["has_secrets"]:
            return self._to_model(r, ProfileSecrets())
        raw = self._secrets.get(_secret_key(profile_id))
        if raw is None:
            return self._to_model(r, ProfileSecrets(), missing=True)
        try:
            data: Any = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("unrecognized secrets format")
            secrets = ProfileSecrets.from_json_dict(data)
        except ValueError:
            raise SecretStoreError("unrecognized secrets format") from None
        return self._to_model(r, secrets)

    def save(self, p: ServerProfile) -> int:
        """Create (``id`` = 0) or update a profile; returns the id. Raises :class:`InvalidProfileError`."""
        errors = validate(p)
        if errors:
            raise InvalidProfileError([e.field for e in errors])
        has_secrets = not p.secrets.is_empty
        values = (
            p.name.strip(), p.host.strip(), p.port, int(p.tls), _none_if_blank(p.nick), _none_if_blank(p.alt_nick),
            p.username.strip(), p.realname.strip(), _none_if_blank(p.sasl_account), "\n".join(p.auto_join),
            int(has_secrets),
        )  # fmt: skip
        with self._db.transaction() as conn:
            if p.id == 0:
                cur = conn.execute(
                    "INSERT INTO server_profiles (name, host, port, tls, nick, alt_nick, username, realname, "
                    "sasl_account, auto_join, has_secrets, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (*values, self._clock()),
                )
                if cur.lastrowid is None:
                    raise sqlite3.DatabaseError("profile insert returned no id")
                pid = int(cur.lastrowid)
            else:
                pid = p.id
                cur = conn.execute(
                    "UPDATE server_profiles SET name = ?, host = ?, port = ?, tls = ?, nick = ?, alt_nick = ?, "
                    "username = ?, realname = ?, sasl_account = ?, auto_join = ?, has_secrets = ? WHERE id = ?",
                    (*values, pid),
                )
                if cur.rowcount == 0:
                    # Android silently ignores updating a nonexistent id; here it is an explicit
                    # error, so no secret is written for a profile that does not exist.
                    raise LookupError(f"profilo {pid} inesistente")
            if has_secrets:
                self._secrets.set(_secret_key(pid), json.dumps(p.secrets.to_json_dict(), ensure_ascii=False))
            else:
                self._secrets.delete(_secret_key(pid))
        return pid

    def delete(self, profile_id: int) -> None:
        """Delete the profile and its secrets."""
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM server_profiles WHERE id = ?", (profile_id,))
            self._secrets.delete(_secret_key(profile_id))

    @staticmethod
    def _to_model(r: sqlite3.Row, secrets: ProfileSecrets | None, missing: bool = False) -> ServerProfile:
        return ServerProfile(
            id=int(r["id"]),
            name=str(r["name"]),
            host=str(r["host"]),
            port=int(r["port"]),
            tls=bool(r["tls"]),
            nick=r["nick"],
            alt_nick=r["alt_nick"],
            username=str(r["username"]),
            realname=str(r["realname"]),
            sasl_account=r["sasl_account"],
            auto_join=tuple(c for c in str(r["auto_join"]).split("\n") if c.strip()),
            secrets=secrets if secrets is not None else ProfileSecrets(),
            secrets_missing=missing,
        )
