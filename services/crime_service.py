"""
services/crime_service.py

Turns raw Torn OC crime payloads into parsed slot and CPR rows.
"""

import time

from modules.crimes.parser import CrimeParser
from services.api_cache import ApiCache, faction_cache_key


class CrimeSnapshotError(RuntimeError):
    """A sanitized, actionable failure to obtain an OC snapshot."""


def snapshot_failure_message(snapshot):
    error = snapshot.get("error")
    code = snapshot.get("error_code")
    if code is None and isinstance(error, dict):
        code = error.get("code")
    if isinstance(code, int) and not isinstance(code, bool) and 0 <= code <= 999:
        hint = {
            2: "The selected faction pool contains an invalid API key.",
            5: "Torn rate-limited the faction API key.",
            7: "Check that the key owner belongs to the selected faction.",
            14: "The faction API key reached its daily read limit.",
            16: "Check the key's access level and its owner's faction API permissions.",
            21: "Torn rejected the OC category.",
        }.get(code, "Check the selected faction and its API key permissions.")
        return f"Torn API error {code}. {hint}"
    if snapshot.get("error_kind") == "roster":
        return "Torn did not return a usable faction member roster."
    return "Torn returned an invalid or incomplete OC snapshot."


class CrimeService:

    CRIME_PAGE_SIZE = 100
    MAX_AVAILABLE_PAGES = 10

    def __init__(self, gateway, logger):
        self.gateway = gateway
        self.logger = logger
        settings = getattr(gateway, "settings", None)
        database_path = getattr(settings, "database_path", None)
        self.api_cache = ApiCache(database_path) if database_path else None

    #######################################################

    def _resolve_faction_meta(self, faction=None):
        settings = getattr(self.gateway, "settings", None)
        if settings:
            cfg = settings.get_faction(faction)
            if cfg:
                return cfg.tag, cfg.faction_id
        tag = str(faction).strip().upper() if faction else "GTS"
        return tag, None

    def fetch_active_slots(self, faction=None):

        snapshot = self.fetch_snapshot(faction=faction)
        return snapshot["active_slots"]

    #######################################################

    def fetch_snapshot(self, faction=None, *, force=False):

        timestamp = int(time.time()) if force else None
        if self.api_cache is not None:
            tag, _ = self._resolve_faction_meta(faction)
            snapshot, _ = self.api_cache.get_or_fetch(
                faction_cache_key(self.gateway.settings, tag, "oc-snapshot"),
                60,
                lambda: self._fetch_snapshot(faction, timestamp=timestamp),
                lambda payload: bool(payload.get("ok")),
                force=force,
            )
            return snapshot
        return self._fetch_snapshot(faction, timestamp=timestamp)

    def _fetch_snapshot(self, faction=None, *, timestamp=None):
        faction_tag, faction_id = self._resolve_faction_meta(faction)
        response, has_members = self._fetch_crime_response(pool=faction_tag, timestamp=timestamp)

        if not isinstance(response, dict):
            return {
                "ok": False,
                "error": "Invalid response from Torn API",
                "faction_tag": faction_tag,
                "faction_id": faction_id,
                "members": [],
                "active_slots": [],
                "cpr_rows": [],
                "crime_status_rows": [],
            }

        if response.get("error"):
            self.logger.error(f"Crime API error ({faction_tag}): {response['error']}")
            return {
                "ok": False,
                "error": str(response["error"]),
                "error_code": response.get("error_code") if response.get("error_code") is not None
                else (response["error"].get("code") if isinstance(response["error"], dict) else None),
                "faction_tag": faction_tag,
                "faction_id": faction_id,
                "members": [],
                "active_slots": [],
                "cpr_rows": [],
                "crime_status_rows": [],
            }

        members = CrimeParser.parse_members(response, faction_id=faction_id, faction_tag=faction_tag) if has_members else self.fetch_roster_members(faction=faction, timestamp=timestamp)
        if not members:
            members = self.fetch_roster_members(faction=faction, timestamp=timestamp)

        item_names = self._get_item_name_map()
        member_names = {
            int(member["user_id"]): member["user_name"]
            for member in members
            if int(member.get("user_id") or 0) > 0
        }

        active_slots = CrimeParser.parse_slots(
            response,
            member_names=member_names,
            allowed_statuses={"recruiting", "planning"},
            item_names=item_names,
            faction_id=faction_id,
            faction_tag=faction_tag,
        )

        return {
            "ok": bool(members),
            **({"error_kind": "roster"} if not members else {}),
            "faction_tag": faction_tag,
            "faction_id": faction_id,
            "members": members,
            "active_slots": active_slots,
            "cpr_rows": CrimeParser.parse_cpr_rows(active_slots, faction_id=faction_id, faction_tag=faction_tag),
            "crime_status_rows": CrimeParser.parse_crime_status_rows(response, faction_id=faction_id, faction_tag=faction_tag),
        }

    #######################################################

    def _fetch_crime_response(self, pool="default", timestamp=None):

        limit = self.CRIME_PAGE_SIZE
        extra = {"timestamp": timestamp} if timestamp is not None else {}
        response = self.gateway.faction_basic_crimes_members_v2(category="all", limit=limit, pool=pool, **extra)
        has_members = True
        crimes = self._crime_batch(response)

        # Fallback if combined endpoint is unavailable.
        if crimes is None:
            response = self.gateway.faction_crimes_v2(category="all", limit=limit, pool=pool, **extra)
            has_members = False
            crimes = self._crime_batch(response)
            if crimes is None:
                if isinstance(response, dict) and response.get("error"):
                    return response, False
                return {"error": "Invalid crimes payload from Torn API"}, False

        if not self._has_more_crimes(response, crimes):
            return response, has_members

        # Keep recent completed statuses for delay resolution, but page through
        # available crimes separately so completed history cannot hide active OCs.
        available = {}
        for page in range(self.MAX_AVAILABLE_PAGES):
            offset = page * limit
            payload = self.gateway.faction_crimes_v2(
                category="available", offset=offset, limit=limit, pool=pool, **extra,
            )
            batch = self._crime_batch(payload)
            if batch is None:
                error = payload.get("error") if isinstance(payload, dict) else None
                return {
                    "error": f"Available crimes at offset {offset}: {error or 'invalid Torn API payload'}",
                    "error_code": error.get("code") if isinstance(error, dict) else None,
                }, False
            page_crimes = {int(crime["id"]): crime for crime in batch}
            has_more = self._has_more_crimes(payload, batch)
            if has_more and page_crimes.keys() <= available.keys():
                return {"error": f"Available crimes pagination did not advance at offset {offset}"}, False
            available.update(page_crimes)
            if not has_more:
                merged = {int(crime["id"]): crime for crime in crimes}
                merged.update(available)
                return {**response, "crimes": list(merged.values())}, has_members

        return {"error": "Available crimes pagination exceeded the snapshot page limit"}, False

    @staticmethod
    def _crime_batch(payload):
        if not isinstance(payload, dict) or payload.get("error"):
            return None
        crimes = payload.get("crimes")
        if isinstance(crimes, dict):
            crimes = list(crimes.values())
        if not isinstance(crimes, list):
            return None
        if any(not isinstance(crime, dict) or not str(crime.get("id") or "").isdecimal() for crime in crimes):
            return None
        return crimes

    def _has_more_crimes(self, payload, crimes):
        metadata = payload.get("_metadata")
        links = metadata.get("links") if isinstance(metadata, dict) else None
        if isinstance(links, dict) and "next" in links:
            return bool(links["next"])
        return len(crimes) >= self.CRIME_PAGE_SIZE

    #######################################################

    def fetch_cpr_rows(self, faction=None):

        snapshot = self.fetch_snapshot(faction=faction)

        return snapshot["active_slots"], snapshot["cpr_rows"]

    #######################################################

    def fetch_roster_members(self, faction=None, timestamp=None):

        faction_tag, faction_id = self._resolve_faction_meta(faction)
        extra = {"timestamp": timestamp} if timestamp is not None else {}
        response = self.gateway.faction_basic_crimes_members_v2(category="all", pool=faction_tag, **extra)
        members = CrimeParser.parse_members(response, faction_id=faction_id, faction_tag=faction_tag)

        if members:
            return members

        # Fallback for keys that cannot access the combined v2 endpoint.
        response = self.gateway.faction_basic(pool=faction_tag, **extra)
        return CrimeParser.parse_members(response, faction_id=faction_id, faction_tag=faction_tag)

    #######################################################

    def backfill_completed_slots(self, pages=50, faction=None):
        """
        Walk completed crimes pages for historical CPR accumulation.
        """
        faction_tag, faction_id = self._resolve_faction_meta(faction)
        member_names = self._get_member_name_map(faction=faction)
        item_names = self._get_item_name_map()
        all_slots = []

        for page in range(max(1, int(pages or 1))):
            offset = page * 100
            response = self.gateway.faction_crimes_v2(
                category="completed",
                offset=offset,
                limit=100,
                pool=faction_tag,
            )

            if not isinstance(response, dict) or response.get("error"):
                break

            page_slots = CrimeParser.parse_slots(
                response,
                member_names=member_names,
                allowed_statuses={"*"},
                item_names=item_names,
                faction_id=faction_id,
                faction_tag=faction_tag,
            )

            raw_crimes = response.get("crimes", [])
            raw_count = len(raw_crimes) if isinstance(raw_crimes, list) else len(raw_crimes or {})
            if raw_count == 0:
                break

            if page_slots:
                all_slots.extend(page_slots)

            if raw_count < 100:
                break

        return all_slots

    #######################################################

    def _get_member_name_map(self, faction=None):

        return {
            int(member["user_id"]): member["user_name"]
            for member in self.fetch_roster_members(faction=faction)
        }

    #######################################################

    def _get_item_name_map(self):

        response = self.gateway.torn_items()
        if not isinstance(response, dict):
            return {}

        items = response.get("items", {})
        if not isinstance(items, dict):
            return {}

        mapping = {}
        for item_id, payload in items.items():
            if not isinstance(payload, dict):
                continue
            name = payload.get("name")
            if not name:
                continue
            try:
                mapping[int(item_id)] = name
            except Exception:
                mapping[str(item_id)] = name

        return mapping
