"""Server profiles and secrets: port of `ServerRepositoryTest.kt` with an in-memory secret store.

No test touches the real Credential Manager: :class:`MemorySecretStore` and
:class:`FakeKeyring` replace ``keyring``.
"""

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import keyring.errors
import pytest

from vela.data.database import Database
from vela.data.secret_store import CHUNK_CHARS, KeyringSecretStore, SecretStoreError
from vela.data.server_profile import ProfileSecrets, ServerProfile
from vela.data.server_repository import InvalidProfileError, ServerRepository


class MemorySecretStore:
    """In-memory secret store for tests."""

    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.fail_on_set = False

    def get(self, key: str) -> str | None:
        return self.data.get(key)

    def set(self, key: str, value: str) -> None:
        if self.fail_on_set:
            raise SecretStoreError("store unavailable")
        self.data[key] = value

    def delete(self, key: str) -> None:
        self.data.pop(key, None)


class FakeKeyring:
    """Mimic the ``keyring`` contract (delete of a missing entry → PasswordDeleteError)."""

    def __init__(self) -> None:
        self.entries: dict[tuple[str, str], str] = {}

    def get_password(self, service_name: str, username: str) -> str | None:
        return self.entries.get((service_name, username))

    def set_password(self, service_name: str, username: str, password: str) -> None:
        self.entries[(service_name, username)] = password

    def delete_password(self, service_name: str, username: str) -> None:
        if (service_name, username) not in self.entries:
            raise keyring.errors.PasswordDeleteError(service_name)
        del self.entries[(service_name, username)]


@pytest.fixture
def env(tmp_path: Path) -> Iterator[tuple[ServerRepository, MemorySecretStore, Database]]:
    db = Database(tmp_path)
    store = MemorySecretStore()
    yield ServerRepository(db, store, clock=lambda: 1000), store, db
    db.close()


SECRETS = ProfileSecrets.of(
    server_password="hunter2",
    sasl_password="s3cret",
    perform_commands=["PRIVMSG NickServ :IDENTIFY hunter2"],
    channel_keys={"#p": "k3y"},
)


def test_secrets_never_on_disk_and_round_trip(
    env: tuple[ServerRepository, MemorySecretStore, Database], tmp_path: Path
) -> None:
    repo, store, db = env
    pid = repo.save(
        ServerProfile(name="Network", host="irc.example.net", sasl_account="acct", auto_join=("#p",), secrets=SECRETS)
    )
    db.connection().execute("PRAGMA wal_checkpoint(TRUNCATE)")
    for f in tmp_path.iterdir():
        blob = f.read_bytes()
        for plain in ("hunter2", "s3cret", "k3y", "IDENTIFY"):
            assert plain.encode() not in blob, f"in chiaro in {f.name}: {plain}"
            assert plain.encode("utf-16-le") not in blob
    assert f"profile:{pid}" in store.data
    loaded = repo.get(pid)
    assert loaded is not None
    assert loaded.secrets == SECRETS
    assert loaded.auto_join == ("#p",)
    assert loaded.sasl_account == "acct"
    assert loaded.secrets_missing is False
    # The list does not read the secrets.
    assert [p.secrets for p in repo.list_profiles()] == [ProfileSecrets()]
    assert "hunter2" not in repr(loaded)


def test_no_profiles_preloaded(env: tuple[ServerRepository, MemorySecretStore, Database]) -> None:
    repo, _, _ = env
    assert repo.list_profiles() == []


def test_invalid_profile_is_rejected(env: tuple[ServerRepository, MemorySecretStore, Database]) -> None:
    repo, store, _ = env
    with pytest.raises(InvalidProfileError) as e:
        repo.save(ServerProfile(name="", host="bad host"))
    assert e.value.fields == ["name", "host"]
    assert repo.list_profiles() == []
    assert store.data == {}


def test_update_trims_keeps_created_at_and_removes_cleared_secrets(
    env: tuple[ServerRepository, MemorySecretStore, Database],
) -> None:
    repo, store, db = env
    pid = repo.save(ServerProfile(name="Network", host="irc.example.net", secrets=SECRETS))
    loaded = repo.get(pid)
    assert loaded is not None
    repo.save(replace(loaded, name="  Network 2 ", alt_nick="", sasl_account="  ", secrets=ProfileSecrets()))
    again = repo.get(pid)
    assert again is not None
    assert (again.name, again.alt_nick, again.sasl_account, again.secrets) == (
        "Network 2", None, None, ProfileSecrets()
    )
    assert store.data == {}
    row = db.connection().execute("SELECT created_at FROM server_profiles WHERE id = ?", (pid,)).fetchone()
    assert row[0] == 1000
    with pytest.raises(LookupError):
        repo.save(replace(again, id=999))


def test_secret_store_failure_rolls_back_the_row(env: tuple[ServerRepository, MemorySecretStore, Database]) -> None:
    repo, store, _ = env
    store.fail_on_set = True
    with pytest.raises(SecretStoreError):
        repo.save(ServerProfile(name="Network", host="irc.example.net", secrets=SECRETS))
    assert repo.list_profiles() == []


def test_missing_secrets_are_flagged_and_delete_removes_them(
    env: tuple[ServerRepository, MemorySecretStore, Database],
) -> None:
    repo, store, _ = env
    a = repo.save(ServerProfile(name="B net", host="irc.example.net", secrets=SECRETS))
    b = repo.save(ServerProfile(name="a net", host="irc.example.org"))
    assert [p.id for p in repo.list_profiles()] == [b, a]  # order by name, case-insensitive
    store.data.clear()  # the user removed the entry from the Credential Manager
    got = repo.get(a)
    assert got is not None and got.secrets_missing and got.secrets == ProfileSecrets()
    store.data[f"profile:{a}"] = "not json"
    with pytest.raises(SecretStoreError):
        repo.get(a)
    repo.delete(a)
    assert repo.get(a) is None
    assert store.data == {}
    c = repo.save(ServerProfile(name="Fresh", host="irc.example.net"))
    assert c > a  # AUTOINCREMENT: ids never reassigned


def test_keyring_store_chunks_long_values_and_cleans_up() -> None:
    fake = FakeKeyring()
    store = KeyringSecretStore(fake, service="TEST")
    long_value = "é" * (CHUNK_CHARS * 2 + 7)
    store.set("profile:1", long_value)
    assert len(fake.entries) == 3
    assert all(len(v) <= CHUNK_CHARS for v in fake.entries.values())
    assert store.get("profile:1") == long_value
    store.set("profile:1", "short")
    assert store.get("profile:1") == "short"
    assert list(fake.entries) == [("TEST:profile:1#0", "vela")]
    store.delete("profile:1")
    store.delete("profile:1")  # idempotent
    assert fake.entries == {}
    assert store.get("profile:1") is None
    store.set("empty", "")
    assert store.get("empty") == ""
