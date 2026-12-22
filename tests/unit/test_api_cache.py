import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from gateways.torn_gateway import TornGateway
from services.api_cache import ApiCache


def test_cache_persists_expires_and_does_not_cache_errors(tmp_path, monkeypatch):
    clock = [1_800_000_000]
    monkeypatch.setattr("services.api_cache.time.time", lambda: clock[0])
    path = tmp_path / "cache.db"
    fetch = Mock(return_value={"inventory": []})
    valid = lambda payload: "error" not in payload

    cache = ApiCache(path)
    assert cache.get_or_fetch("GTS:medical", 43200, fetch, valid)[0] == {"inventory": []}
    clock[0] += 43199
    ApiCache(path).get_or_fetch("GTS:medical", 43200, fetch, valid)
    assert fetch.call_count == 1
    clock[0] += 1
    fetch.return_value = {"error": "temporarily unavailable"}
    assert cache.get_or_fetch("GTS:medical", 43200, fetch, valid)[0]["error"]
    assert cache.get("GTS:medical", 43200) is None
    fetch.return_value = {"inventory": [{"id": 1}]}
    assert cache.get_or_fetch("GTS:medical", 43200, fetch, valid)[0] == fetch.return_value
    assert fetch.call_count == 3


def test_cache_single_flight_across_instances_and_threads(tmp_path):
    path = tmp_path / "cache.db"
    caches = [ApiCache(path), ApiCache(path)]
    calls = []

    def fetch():
        calls.append(1)
        time.sleep(0.1)
        return {"inventory": []}

    def read(index):
        return caches[index].get_or_fetch("GTS:medical", 43200, fetch, lambda _: True)

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(read, range(2)))
    assert results[0] == results[1]
    assert calls == [1]


def test_cache_single_flight_across_processes(tmp_path):
    path = tmp_path / "cache.db"
    ApiCache(path)
    counter = tmp_path / "fetches.txt"
    code = """
import sys, time
from pathlib import Path
from services.api_cache import ApiCache
def fetch():
    with Path(sys.argv[2]).open('a') as handle:
        handle.write('fetch\\n')
    time.sleep(0.2)
    return {'inventory': []}
print(ApiCache(sys.argv[1]).get_or_fetch('GTS:medical', 43200, fetch, lambda _: True)[0])
"""
    processes = [
        subprocess.Popen(
            [sys.executable, "-c", code, str(path), str(counter)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        for _ in range(2)
    ]
    try:
        for process in processes:
            stdout, stderr = process.communicate(timeout=15)
            assert process.returncode == 0, stderr
            assert "'inventory': []" in stdout
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait()
    assert counter.read_text().splitlines() == ["fetch"]


def test_inventory_cache_is_shared_by_pool_category_and_faction_identity(tmp_path):
    faction = SimpleNamespace(faction_id=111)
    settings = SimpleNamespace(
        database_path=tmp_path / "cache.db", base_url="https://api.torn.com",
        get_faction=lambda _: faction,
    )
    gateway = TornGateway(Mock(), settings, Mock())
    gateway._get_v2 = Mock(return_value={
        "inventory": [{"id": 1, "amount": 2, "loaned": None}],
        "_metadata": {"links": {"next": None}},
    })
    first = gateway.faction_inventory("medical", pool="GTS")
    restarted = TornGateway(Mock(), settings, Mock())
    restarted._get_v2 = gateway._get_v2
    assert restarted.faction_inventory("medical", pool="GTS") == first
    assert first["_tornintel_fetched_at"] > 0
    assert gateway._get_v2.call_count == 1
    restarted.faction_inventory("drugs", pool="GTS")
    restarted.faction_inventory("medical", pool="GTH")
    faction.faction_id = 222
    restarted.faction_inventory("medical", pool="GTS")
    assert gateway._get_v2.call_count == 4


def test_invalid_inventory_is_not_cached(tmp_path):
    settings = SimpleNamespace(
        database_path=tmp_path / "cache.db", base_url="https://api.torn.com",
        get_faction=lambda _: SimpleNamespace(faction_id=111),
    )
    gateway = TornGateway(Mock(), settings, Mock())
    gateway._get_v2 = Mock(return_value={"inventory": [{"id": 1, "amount": 2}]})
    for _ in range(2):
        with pytest.raises(ValueError, match="loan information"):
            gateway.faction_inventory("medical", pool="GTS")
    assert gateway._get_v2.call_count == 2


def test_inventory_cache_never_saves_partial_pages(tmp_path):
    settings = SimpleNamespace(
        database_path=tmp_path / "cache.db", base_url="https://api.torn.com",
        get_faction=lambda _: SimpleNamespace(faction_id=111),
    )
    gateway = TornGateway(Mock(), settings, Mock())
    first_page = {
        "inventory": [{"id": 742, "amount": 1, "loaned": None}],
        "_metadata": {"links": {"next": "page2"}},
    }
    last_page = {
        "inventory": [{"id": 743, "amount": 2, "loaned": None}],
        "_metadata": {"links": {"next": None}},
    }
    gateway._get_v2 = Mock(side_effect=[
        {**first_page}, {"error": {"code": 7}},
        {**first_page}, last_page,
    ])
    assert gateway.faction_inventory("temporary", pool="GTS") == {"error": {"code": 7}}
    result = gateway.faction_inventory("temporary", pool="GTS")
    assert [row["id"] for row in result["inventory"]] == [742, 743]
    assert gateway.faction_inventory("temporary", pool="GTS") == result
    assert gateway._get_v2.call_count == 4


def test_inventory_cache_accepts_empty_terminal_page_when_total_is_reached(tmp_path):
    settings = SimpleNamespace(
        database_path=tmp_path / "cache.db", base_url="https://api.torn.com",
        get_faction=lambda _: SimpleNamespace(faction_id=111),
    )
    gateway = TornGateway(Mock(), settings, Mock())
    items = [{"id": n, "amount": 1, "loaned": None} for n in range(1, 126)]

    def page(_scope, _selection, **params):
        offset = params["offset"]
        return {
            "inventory": items[offset:offset + 100],
            "_metadata": {"total": 125, "links": {"next": "stale-next-link"}},
        }

    gateway._get_v2 = Mock(side_effect=page)
    result = gateway.faction_inventory("armor", pool="GTS")
    assert result["inventory"] == items
    assert gateway.faction_inventory("armor", pool="GTS") == result
    assert [call.kwargs["offset"] for call in gateway._get_v2.call_args_list] == [0, 100, 125]


def test_inventory_cache_rejects_empty_page_before_total_even_with_next_link(tmp_path):
    settings = SimpleNamespace(
        database_path=tmp_path / "cache.db", base_url="https://api.torn.com",
        get_faction=lambda _: SimpleNamespace(faction_id=111),
    )
    gateway = TornGateway(Mock(), settings, Mock())
    items = [{"id": n, "amount": 1, "loaned": None} for n in range(1, 126)]
    gateway._get_v2 = Mock(side_effect=lambda _scope, _selection, **params: {
        "inventory": items[params["offset"]:params["offset"] + 100],
        "_metadata": {"total": 126, "links": {"next": "next-page"}},
    })

    for _ in range(2):
        with pytest.raises(ValueError, match="empty page before completion"):
            gateway.faction_inventory("armor", pool="GTS")
    assert gateway._get_v2.call_count == 6
