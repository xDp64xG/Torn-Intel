"""Shared faction CPR tables used by reports and Discord alerts."""

from __future__ import annotations

import json
from pathlib import Path


def crp_table_path(faction_tag=None):
    filename = "oc_crp_table_gth.json" if str(faction_tag or "").strip().upper() == "GTH" else "oc_crp_table.json"
    return Path(__file__).resolve().parents[2] / "data" / filename


def load_crp_table(path):
    with path.open(encoding="utf-8") as handle:
        payload = json.load(handle)
    return parse_crp_table(payload)


def parse_crp_table(payload):
    table = {}
    for crime in payload["crimes"]:
        positions = {}
        for role in crime["roles"]:
            minimum = int(role["min_cpr"])
            if not 0 <= minimum <= 100:
                raise ValueError(f"Invalid CPR minimum for {crime['name']}: {minimum}")
            positions[str(role["position"]).strip().lower()] = minimum
        table[str(crime["name"]).strip().lower()] = {
            "tier": int(crime["tier"]),
            "positions": positions,
        }
    return table


def table_minimum(table, crime_name, position):
    entry = table.get(str(crime_name).strip().lower())
    return entry["positions"].get(str(position).strip().lower()) if entry else None
