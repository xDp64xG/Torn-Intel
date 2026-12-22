"""Encrypted officer-managed member and faction-pool API keys."""

from __future__ import annotations

import sqlite3
import time
from contextlib import closing
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


class ManagedApiKeyStore:
    def __init__(self, database_path, encryption_key):
        self.database_path = Path(database_path)
        self.encryption_key = str(encryption_key or "").strip()
        with closing(sqlite3.connect(self.database_path)) as conn, conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS managed_api_keys (
                    kind TEXT NOT NULL CHECK (kind IN ('member', 'pool')),
                    faction_id INTEGER NOT NULL,
                    faction_tag TEXT NOT NULL,
                    torn_user_id INTEGER NOT NULL,
                    user_name TEXT NOT NULL,
                    api_key_ciphertext TEXT NOT NULL,
                    updated_by TEXT NOT NULL,
                    updated_at INTEGER NOT NULL,
                    PRIMARY KEY (kind, faction_id, torn_user_id)
                )
            """)

    def cipher(self):
        if not self.encryption_key:
            raise RuntimeError("TORN_USER_API_KEY_ENCRYPTION_KEY is not configured.")
        try:
            return Fernet(self.encryption_key.encode("ascii"))
        except (ValueError, UnicodeEncodeError):
            raise RuntimeError("TORN_USER_API_KEY_ENCRYPTION_KEY must be a valid Fernet key.") from None

    def save(self, kind, faction_id, faction_tag, torn_user_id, user_name, api_key, updated_by):
        if kind not in ("member", "pool"):
            raise ValueError("Invalid managed API-key type.")
        ciphertext = self.cipher().encrypt(api_key.encode("utf-8")).decode("ascii")
        with closing(sqlite3.connect(self.database_path)) as conn, conn:
            conn.execute("""
                INSERT INTO managed_api_keys VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(kind, faction_id, torn_user_id) DO UPDATE SET
                    faction_tag = excluded.faction_tag, user_name = excluded.user_name,
                    api_key_ciphertext = excluded.api_key_ciphertext,
                    updated_by = excluded.updated_by, updated_at = excluded.updated_at
            """, (kind, int(faction_id), str(faction_tag).upper(), int(torn_user_id),
                  str(user_name), ciphertext, str(updated_by), int(time.time())))

    def remove(self, kind, faction_id, torn_user_id):
        if kind not in ("member", "pool"):
            raise ValueError("Invalid managed API-key type.")
        with closing(sqlite3.connect(self.database_path)) as conn, conn:
            cursor = conn.execute(
                "DELETE FROM managed_api_keys WHERE kind = ? AND faction_id = ? AND torn_user_id = ?",
                (kind, int(faction_id), int(torn_user_id)),
            )
            return cursor.rowcount > 0

    def list_pool_owners(self, faction_id):
        with closing(sqlite3.connect(self.database_path)) as conn, conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT torn_user_id, user_name FROM managed_api_keys "
                "WHERE kind = 'pool' AND faction_id = ? ORDER BY user_name, torn_user_id",
                (int(faction_id),),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_keys(self, kind, faction_id=None, torn_user_id=None):
        if kind not in ("member", "pool"):
            raise ValueError("Invalid managed API-key type.")
        query = "SELECT * FROM managed_api_keys WHERE kind = ?"
        params = [kind]
        if faction_id is not None:
            query += " AND faction_id = ?"
            params.append(int(faction_id))
        if torn_user_id is not None:
            query += " AND torn_user_id = ?"
            params.append(int(torn_user_id))
        query += " ORDER BY updated_at DESC, rowid DESC"
        with closing(sqlite3.connect(self.database_path)) as conn, conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(query, params).fetchall()
        if not rows:
            return []
        cipher = self.cipher()
        result = []
        for row in rows:
            item = dict(row)
            try:
                item["api_key"] = cipher.decrypt(item.pop("api_key_ciphertext").encode("ascii")).decode("utf-8")
            except (InvalidToken, UnicodeEncodeError, UnicodeDecodeError):
                raise RuntimeError("A managed API key could not be decrypted; check the encryption key.") from None
            result.append(item)
        return result
