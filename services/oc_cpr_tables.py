"""Load and display CPR tables for Discord officer reports."""

from __future__ import annotations

import ipaddress
import json
import socket
from urllib.parse import urlsplit

import aiohttp
from aiohttp.abc import AbstractResolver
from aiohttp.resolver import DefaultResolver

from modules.crimes.requirements import crp_table_path, load_crp_table, parse_crp_table

MAX_TABLE_BYTES = 1024 * 1024


def validate_url(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ValueError("The table URL must be an HTTPS URL without credentials.")
    try:
        address = ipaddress.ip_address(parts.hostname)
    except ValueError:
        address = None
    if address is not None and not address.is_global:
        raise ValueError("The table URL must point to a public address.")
    if parts.port not in (None, 443):
        raise ValueError("The table URL must use the standard HTTPS port.")


class PublicResolver(AbstractResolver):
    def __init__(self):
        self.resolver = DefaultResolver()

    async def resolve(self, host, port=0, family=socket.AF_INET):
        addresses = await self.resolver.resolve(host, port, family)
        if not addresses or any(not ipaddress.ip_address(item["host"]).is_global for item in addresses):
            raise OSError("The table host must resolve only to public addresses.")
        return addresses

    async def close(self):
        await self.resolver.close()


async def fetch_table(url):
    validate_url(url)
    connector = aiohttp.TCPConnector(resolver=PublicResolver())
    try:
        async with aiohttp.ClientSession(
            connector=connector, timeout=aiohttp.ClientTimeout(total=15),
        ) as session:
            async with session.get(url, allow_redirects=False) as response:
                if response.status != 200:
                    raise ValueError(f"Table server returned HTTP {response.status}; redirects are not supported.")
                data = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    data.extend(chunk)
                    if len(data) > MAX_TABLE_BYTES:
                        raise ValueError("The table exceeds the 1 MiB limit.")
        payload = json.loads(data)
        crimes = payload["crimes"]
        if not isinstance(crimes, list) or not crimes:
            raise ValueError("The table must contain a nonempty crimes list.")
        for crime in crimes:
            if not isinstance(crime["name"], str) or not crime["name"].strip():
                raise ValueError("Each crime must have a name.")
            if not isinstance(crime["roles"], list) or not crime["roles"]:
                raise ValueError("Each crime must have a nonempty roles list.")
            for role in crime["roles"]:
                if not isinstance(role["position"], str) or not role["position"].strip():
                    raise ValueError("Each role must have a position.")
                if type(role["min_cpr"]) is not int:
                    raise ValueError("Each role minimum must be an integer.")
        return parse_crp_table(payload)
    except (aiohttp.ClientError, TimeoutError, OSError) as exc:
        raise RuntimeError("Could not retrieve the CPR table.") from exc
    except (KeyError, TypeError, UnicodeDecodeError) as exc:
        raise ValueError("The CPR table does not have the required format.") from exc


async def selected_table(tag, source):
    if source.startswith("https://"):
        return await fetch_table(source)
    if source == "standard":
        return load_crp_table(crp_table_path("GTS"))
    if source == "gth":
        return load_crp_table(crp_table_path("GTH"))
    if source == "default":
        return load_crp_table(crp_table_path(tag))
    raise ValueError("Unknown CPR table source.")


def source_label(tag, source):
    if source.startswith("https://"):
        return "Custom JSON URL"
    if source == "standard":
        return crp_table_path("GTS").name
    if source == "gth":
        return crp_table_path("GTH").name
    if source == "default":
        return f"{crp_table_path(tag).name} (faction default)"
    return "Invalid table source"


def format_table(tag, table, overrides):
    lines = [f"[{tag}] CPR base table", ""]
    for crime, entry in sorted(table.items(), key=lambda item: (item[1]["tier"], item[0])):
        lines.append(f"Tier {entry['tier']} - {crime}")
        lines.extend(f"  {position}: {minimum}%" for position, minimum in entry["positions"].items())
        lines.append("")
    lines.append("Alert overrides (role > whole crime > base table):")
    lines.extend(
        f"  {row['crime_name']} / {row['position']}: {row['min_cpr']}%" for row in overrides
    )
    if not overrides:
        lines.append("  None")
    return "\n".join(lines) + "\n"
