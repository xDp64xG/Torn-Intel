import asyncio
import sys
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from cryptography.fernet import Fernet
import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from repositories.bank_request_repository import BankRequestRepository
from services.discord_bot_service import (
    ReviveDiscordStore,
    _factions_for_member_roles,
    _torn_member_ids_for_name,
    validate_user_api_key,
)
from services.database import Database


class _Logger:
    def success(self, *_args, **_kwargs):
        pass


def test_bank_request_repository_migrates_legacy_table_and_normalizes_faction(tmp_path):
    class _Settings:
        database_path = tmp_path / "bank-requests.db"

    database = Database(_Settings(), _Logger())
    database.execute(
        """
        CREATE TABLE bank_requests (
            request_id TEXT PRIMARY KEY,
            requester_id INTEGER,
            requester_name TEXT NOT NULL,
            amount INTEGER NOT NULL,
            source TEXT,
            notes TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            raw_payload TEXT,
            created_at INTEGER NOT NULL,
            discord_posted_at INTEGER,
            channel_id TEXT,
            message_id TEXT
        )
        """
    )
    database.execute(
        "INSERT INTO bank_requests (request_id, requester_name, amount, created_at) VALUES (?, ?, ?, ?)",
        ("legacy", "OldUser", 100, 1),
    )
    database.commit()

    repository = BankRequestRepository(database)
    legacy = database.select("SELECT faction_tag FROM bank_requests WHERE request_id = ?", ("legacy",))[0]
    created = repository.create_request({
        "requester_id": 123,
        "requester_name": "NewUser",
        "amount": 250,
        "faction_tag": "gth",
    })

    assert legacy["faction_tag"] == "GTS"
    assert created["faction_tag"] == "GTH"
    database.close()


def test_withdraw_faction_is_resolved_only_from_one_matching_role():
    settings = SimpleNamespace(
        list_factions=lambda: [
            SimpleNamespace(tag="GTS", name="Glory to Saints", role_name="Saints"),
            SimpleNamespace(tag="GTH", name="Glory to Heroes", role_name="Spartan"),
        ]
    )
    saints = SimpleNamespace(name="saints")
    spartan = SimpleNamespace(name="Spartan")
    banker = SimpleNamespace(name="Bankers")

    assert [item.tag for item in _factions_for_member_roles(settings, [saints, banker])] == ["GTS"]
    assert [item.tag for item in _factions_for_member_roles(settings, [spartan])] == ["GTH"]
    assert [item.tag for item in _factions_for_member_roles(settings, [saints, spartan])] == ["GTS", "GTH"]
    assert _factions_for_member_roles(settings, [banker]) == []


def test_discord_withdraw_request_is_stored_for_selected_faction(tmp_path):
    store = ReviveDiscordStore(tmp_path / "discord-withdraw.db")
    row = store.create_bank_request(
        requester_id=12345,
        requester_name="SaintsMember",
        amount=500000,
        faction_tag="GTS",
    )

    pending = store.list_unposted_bank_requests()
    assert row["faction_tag"] == "GTS"
    assert len(pending) == 1
    assert pending[0]["requester_id"] == 12345
    assert pending[0]["amount"] == 500000


def test_discord_withdraw_is_idempotent_by_interaction_not_amount(tmp_path):
    store = ReviveDiscordStore(tmp_path / "withdraw-idempotency.db")

    def create(target: ReviveDiscordStore, interaction_id: int):
        return target.create_bank_request(
            requester_id=12345, requester_name="Member", amount=500000, faction_tag="GTS",
            interaction_id=interaction_id,
        )

    first = create(store, 111)
    reopened = ReviveDiscordStore(store.database_path)
    repeated = create(reopened, 111)
    separate = create(reopened, 222)

    assert first["request_id"] == repeated["request_id"]
    assert first["request_id"] != separate["request_id"]
    assert len(store.list_unposted_bank_requests()) == 2


def test_add_display_name_lookup_requires_unique_exact_torn_name():
    roster = {
        "members": {
            "123": {"id": 123, "name": "PlayerOne"},
            "456": {"id": 456, "name": "PlayerOneAlt"},
            "bad": {"id": "not-an-id", "name": "PlayerOne"},
        }
    }
    duplicate_roster = {"members": [{"id": 789, "name": "PLAYERONE"}]}

    assert _torn_member_ids_for_name(roster, " playerone ") == {123}
    assert _torn_member_ids_for_name(duplicate_roster, "PlayerOne") == {789}
    assert _torn_member_ids_for_name(roster, "Player") == set()


def test_user_api_key_must_match_linked_torn_identity(monkeypatch):
    class _Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def read(self):
            return b'{"player_id": 456, "name": "OtherPlayer"}'

    monkeypatch.setattr("services.faction_alerts.urlopen", lambda *_args, **_kwargs: _Response())

    try:
        validate_user_api_key("test-api-key", 123, 456, "https://api.torn.com")
    except ValueError as exc:
        assert "does not belong" in str(exc)
    else:
        raise AssertionError("key belonging to another Torn identity was accepted")


def test_user_api_key_is_encrypted_and_od_baseline_is_retrievable(tmp_path):
    api_key = "secret-test-api-key"
    encryption_key = Fernet.generate_key().decode("ascii")
    database_path = tmp_path / "user-api-keys.db"
    store = ReviveDiscordStore(database_path, api_key_encryption_key=encryption_key)
    store.set_user_torn_id(10, 123)
    store.set_user_api_key(10, 123, 456, "gth", api_key, "Member", 7)

    with sqlite3.connect(database_path) as conn:
        ciphertext = conn.execute(
            "SELECT api_key_ciphertext FROM discord_user_api_keys WHERE discord_user_id = ?",
            ("10",),
        ).fetchone()[0]

    assert ciphertext != api_key
    keys = store.get_user_api_keys_for_faction(456)
    baseline = store.get_od_baseline(456, 123)
    assert len(keys) == 1
    assert keys[0]["api_key"] == api_key
    assert keys[0]["faction_tag"] == "GTH"
    assert baseline == {"user_name": "Member", "last_known_od_count": 7, "source": "personal key"}

    store.set_user_api_key(10, 123, 456, "gth", "rotated-key", "Member", 9)
    assert store.get_od_baseline(456, 123)["last_known_od_count"] == 9

    store.set_user_torn_id(10, 789)
    assert store.get_user_api_keys_for_faction(456) == []


def test_officer_member_keys_are_encrypted_and_self_submission_takes_priority(tmp_path):
    encryption_key = Fernet.generate_key().decode("ascii")
    database_path = tmp_path / "managed-keys.db"
    store = ReviveDiscordStore(database_path, api_key_encryption_key=encryption_key)
    store.managed_api_keys.save("member", 456, "GTH", 123, "Member", "manual-secret", 99)
    with sqlite3.connect(database_path) as conn:
        ciphertext = conn.execute("SELECT api_key_ciphertext FROM managed_api_keys").fetchone()[0]
    assert ciphertext != "manual-secret"
    reopened = ReviveDiscordStore(database_path, api_key_encryption_key=encryption_key)
    assert reopened.get_user_api_key_for_torn_id(123) == "manual-secret"
    assert reopened.get_user_api_keys_for_faction(456)[0]["api_key"] == "manual-secret"
    reopened.set_user_torn_id(10, 123)
    reopened.set_user_api_key(10, 123, 456, "GTH", "self-secret", "Member", 7)
    assert reopened.get_user_api_key_for_torn_id(123) == "self-secret"
    assert [row["api_key"] for row in reopened.get_user_api_keys_for_faction(456)] == ["self-secret"]
    assert reopened.managed_api_keys.remove("member", 456, 123)
    assert reopened.get_user_api_key_for_torn_id(123) == "self-secret"


def test_managed_keys_allow_command_access_without_admin_or_pool_user_id(tmp_path, monkeypatch):
    discord = pytest.importorskip("discord")
    from discord.ext import commands
    from services.discord_api_keys import DiscordApiKeys

    faction = SimpleNamespace(tag="GTS", name="Saints", faction_id=456)
    settings = SimpleNamespace(
        list_factions=lambda: [faction], get_faction=lambda tag: faction if tag == "GTS" else None,
        discord_guild_id=None, base_url="https://example.test", comment="Torn Intel",
    )
    store = ReviveDiscordStore(tmp_path / "officer.db", Fernet.generate_key().decode("ascii"))
    gateway = SimpleNamespace(key_manager=Mock())
    validator = Mock(return_value={"torn_user_id": 123, "user_name": "Member", "od_count": 3})
    monkeypatch.setattr("services.discord_api_keys.validate_user_api_key", validator)
    monkeypatch.setattr("services.discord_api_keys.validate_faction_key_identity", validator)
    monkeypatch.setattr("services.discord_api_keys.check_faction_news_access", lambda *_: {"armorynews": False})

    def interaction(guild_id=777, user_id=42):
        return SimpleNamespace(
            guild=SimpleNamespace(id=guild_id) if guild_id else None, user=SimpleNamespace(id=user_id),
            permissions=SimpleNamespace(administrator=False, manage_guild=False),
            response=SimpleNamespace(send_message=AsyncMock(), send_modal=AsyncMock(), defer=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()),
            namespace=SimpleNamespace(faction="GTS"),
        )

    async def run():
        bot = commands.Bot(command_prefix="!", intents=discord.Intents.default())
        manager = DiscordApiKeys(bot, settings, gateway, store, Mock())
        command = bot.tree.get_command("ti_manage_api_key")
        assert command is not None
        assert command.default_permissions is None
        assert not command.get_parameter("torn_user_id").required
        assert command.get_parameter("pool_owner").autocomplete
        request = interaction(guild_id=999)
        await manager.manage(request, "GTS", "add_member")
        assert "required for member" in request.response.send_message.call_args.args[0]
        request.response.send_message.reset_mock()
        await manager.manage(request, "GTS", "add_member", 123)
        modal = request.response.send_modal.call_args.args[0]
        modal.api_key._value = "test-key-not-a-secret"
        other_user = interaction(guild_id=999, user_id=43)
        await modal.on_submit(other_user)
        other_server = interaction(guild_id=777)
        await modal.on_submit(other_server)
        validator.assert_not_called()
        await modal.on_submit(request)
        validator.assert_called_once_with("test-key-not-a-secret", 123, 456, settings.base_url, settings.comment)
        assert store.get_user_api_key_for_torn_id(123) == "test-key-not-a-secret"
        assert "Not confirmed: armorynews" in request.followup.send.call_args.args[0]
        validator.side_effect = ValueError("wrong owner")
        await manager.manage(request, "GTS", "add_member", 124)
        rejected = request.response.send_modal.call_args.args[0]
        rejected.api_key._value = "test-key-not-a-secret"
        await rejected.on_submit(request)
        assert store.get_user_api_key_for_torn_id(124) is None
        assert "could not be saved" in request.followup.send.call_args.args[0]
        validator.side_effect = None
        await manager.manage(request, "GTS", "add_pool")
        pool_modal = request.response.send_modal.call_args.args[0]
        pool_modal.api_key._value = "test-pool-not-a-secret"
        await pool_modal.on_submit(request)
        assert validator.call_args.args == ("test-pool-not-a-secret", None, 456, settings.base_url, settings.comment)
        gateway.key_manager.refresh_managed_keys.assert_called_once()
        assert store.managed_api_keys.list_keys("pool", 456)[0]["api_key"] == "test-pool-not-a-secret"
        choices = await manager.pool_owner_autocomplete(request, "mem")
        assert [(choice.name, choice.value) for choice in choices] == [("Member [123]", "123")]
        await manager.manage(request, "GTS", "remove_pool")
        assert "pool_owner suggestions" in request.response.send_message.call_args.args[0]
        assert store.managed_api_keys.list_keys("pool", 456)
        await manager.manage(request, "GTS", "remove_pool", pool_owner=choices[0].value)
        assert not store.managed_api_keys.list_keys("pool", 456)
        assert gateway.key_manager.refresh_managed_keys.call_count == 2
        dm = interaction(guild_id=None)
        await manager.manage(dm, "GTS", "add_pool")
        assert "server" in dm.response.send_message.call_args.args[0]
        await bot.close()

    asyncio.run(run())


def test_legacy_od_baseline_migration_preserves_count_but_does_not_guess_source(tmp_path):
    path = tmp_path / "legacy-od.db"
    with sqlite3.connect(path) as conn:
        conn.execute("""
            CREATE TABLE od_tracker_users (
                faction_id INTEGER, faction_tag TEXT, torn_user_id INTEGER, user_name TEXT,
                last_known_od_count INTEGER, updated_at INTEGER,
                PRIMARY KEY (faction_id, torn_user_id)
            )
        """)
        conn.execute("INSERT INTO od_tracker_users VALUES (99, 'GTS', 11, 'Member', 10, 123)")
    store = ReviveDiscordStore(path)
    assert store.get_od_baseline(99, 11) == {
        "user_name": "Member", "last_known_od_count": 10, "source": None,
    }
    store.set_od_baseline(99, "GTS", 11, "Member", 34, source="personal key")
    reopened = ReviveDiscordStore(path)
    assert reopened.get_od_baseline(99, 11)["source"] == "personal key"
