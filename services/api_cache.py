"""Persistent, cross-process single-flight caching for non-secret API payloads."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from services.instance_lock import InstanceAlreadyRunning, single_instance


class ApiCache:
    def __init__(self, database_path):
        self.database_path = Path(database_path).resolve()
        with closing(sqlite3.connect(self.database_path)) as conn, conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS api_response_cache (
                    cache_key TEXT PRIMARY KEY,
                    fetched_at INTEGER NOT NULL,
                    payload TEXT NOT NULL
                )
            """)

    def get(self, key, ttl):
        with closing(sqlite3.connect(self.database_path)) as conn, conn:
            row = conn.execute(
                "SELECT payload, fetched_at FROM api_response_cache WHERE cache_key = ?", (key,),
            ).fetchone()
        if row and 0 <= time.time() - row[1] < ttl:
            return json.loads(row[0]), row[1]
        return None

    def get_or_fetch(self, key, ttl, fetch, valid, *, force=False):
        cached = None if force else self.get(key, ttl)
        if cached is not None:
            return cached
        # Include the database identity so independent deployments do not block each other.
        identity = f"{self.database_path}:{key}".encode("utf-8")
        name = "api-cache-" + hashlib.sha256(identity).hexdigest()[:24]
        deadline = time.monotonic() + 180
        while True:
            try:
                with single_instance(name, lock_dir=self.database_path.parent):
                    cached = None if force else self.get(key, ttl)
                    if cached is not None:
                        return cached
                    payload = fetch()
                    fetched_at = int(time.time())
                    if valid(payload):
                        with closing(sqlite3.connect(self.database_path)) as conn, conn:
                            conn.execute(
                                "INSERT OR REPLACE INTO api_response_cache VALUES (?, ?, ?)",
                                (key, fetched_at, json.dumps(payload)),
                            )
                    return payload, fetched_at
            except InstanceAlreadyRunning:
                if time.monotonic() >= deadline:
                    raise TimeoutError("Timed out waiting for a shared Torn API cache refresh.") from None
                time.sleep(0.05)


def faction_cache_key(settings, pool, selection):
    faction = settings.get_faction(pool)
    faction_id = faction.faction_id if faction else None
    return json.dumps([settings.base_url, str(pool).upper(), faction_id, selection])
