"""Persistent, manually entered faction weapon donations."""

import sqlite3
import time
from contextlib import closing
from pathlib import Path


class WeaponDonationRepository:
    def __init__(self, database_path):
        self.database_path = Path(database_path)
        with closing(sqlite3.connect(self.database_path)) as conn, conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS discord_weapon_donations (
                    entry_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    faction_id INTEGER NOT NULL,
                    weapon_name TEXT NOT NULL,
                    bonus_one TEXT NOT NULL,
                    bonus_two TEXT,
                    quality REAL NOT NULL,
                    damage REAL NOT NULL,
                    accuracy REAL NOT NULL,
                    donor_torn_id INTEGER NOT NULL,
                    donor_name TEXT NOT NULL,
                    donor_discord_id TEXT,
                    created_at INTEGER NOT NULL
                )
            """)

    def add(self, faction_id, weapon_name, bonus_one, bonus_two, quality, damage, accuracy,
            donor_torn_id, donor_name, donor_discord_id=None):
        with closing(sqlite3.connect(self.database_path)) as conn, conn:
            cursor = conn.execute(
                """INSERT INTO discord_weapon_donations
                   (faction_id, weapon_name, bonus_one, bonus_two, quality, damage, accuracy,
                    donor_torn_id, donor_name, donor_discord_id, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (faction_id, weapon_name, bonus_one, bonus_two, quality, damage, accuracy,
                 donor_torn_id, donor_name, str(donor_discord_id) if donor_discord_id else None,
                 int(time.time())),
            )
            return cursor.lastrowid

    def list_for_faction(self, faction_id):
        with closing(sqlite3.connect(self.database_path)) as conn, conn:
            conn.row_factory = sqlite3.Row
            return [dict(row) for row in conn.execute(
                "SELECT * FROM discord_weapon_donations WHERE faction_id = ? ORDER BY entry_id",
                (faction_id,),
            )]

    def remove(self, faction_id, entry_id):
        with closing(sqlite3.connect(self.database_path)) as conn, conn:
            return conn.execute(
                "DELETE FROM discord_weapon_donations WHERE faction_id = ? AND entry_id = ?",
                (faction_id, entry_id),
            ).rowcount == 1
