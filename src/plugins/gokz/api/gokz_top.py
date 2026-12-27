"""GOKZ.TOP v1 queries used by the QQ command handlers."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

from ..config import GOKZ_TOP_API_URL as BASE_URL
from .helper import fetch_json


class GOKZTopAPIError(RuntimeError):
    """The v1 API could not provide a valid response."""


def _scope(mode: str) -> str:
    scopes = {
        "kz_timer": "KZT",
        "kz_simple": "SKZ",
        "kz_vanilla": "VNL",
    }
    return scopes.get(mode.lower(), mode.upper())


def _record(record: Mapping[str, Any]) -> dict[str, Any]:
    """Flatten the v1 player reference for legacy command formatters."""
    player = record.get("player")
    player = player if isinstance(player, Mapping) else {}
    return {
        **record,
        "player_name": player.get("display_name") or "未知玩家",
        "steam_id": record.get("steam_id") or player.get("steamid64"),
    }


async def _pb_records(**params: Any) -> list[dict[str, Any]]:
    data = await fetch_json(f"{BASE_URL}/records/pb", params=params)
    if not isinstance(data, list):
        raise GOKZTopAPIError("invalid PB response")
    return [_record(item) for item in data if isinstance(item, Mapping)]


async def _with_rank(
    record: dict[str, Any] | None, scope: str, record_type: str,
) -> dict[str, Any] | None:
    if record is None:
        return None
    response = await fetch_json(
        f"{BASE_URL}/records/rank",
        params={"uuid_list": [record["uuid"]], "scope": _scope(scope), "type": record_type},
    )
    rows = response.get("data") if isinstance(response, Mapping) else None
    if isinstance(rows, list):
        for row in rows:
            if isinstance(row, Mapping) and row.get("record_uuid") == record["uuid"]:
                return {**record, "rank": row.get("rank"), "total_count": row.get("total_count")}
    return record


async def fetch_personal_best(
    steamid64: str, map_name: str, scope: str, record_type: str,
) -> dict[str, Any] | None:
    records = await _pb_records(
        identifier=steamid64,
        map_name=map_name,
        scope=_scope(scope),
        type=record_type,
        stage=0,
        limit=1,
    )
    return await _with_rank(records[0] if records else None, scope, record_type)


async def fetch_personal_recent(steamid64: str, scope: str) -> dict[str, Any] | None:
    common = {
        "identifier": steamid64,
        "scope": _scope(scope),
        "stage": 0,
        "sort_by": "created_at",
        "sort_order": "desc",
        "limit": 1,
    }
    nub_records, pro_records = await asyncio.gather(
        _pb_records(**common, type="NUB"),
        _pb_records(**common, type="PRO"),
    )
    buckets = {kind: rows[0] for kind, rows in (("NUB", nub_records), ("PRO", pro_records)) if rows}
    if not buckets:
        return None
    recent = max(buckets.values(), key=lambda row: row["created_on"])
    matches = {}
    for kind, candidate in buckets.items():
        # Two maps can have PBs in the same second. Resolve a tied bucket on this map.
        if (candidate["uuid"] != recent["uuid"] and candidate["created_on"] == recent["created_on"]
                and candidate["map_name"] != recent["map_name"] and recent.get("teleports") == 0):
            rows = await _pb_records(identifier=steamid64, scope=_scope(scope), stage=0,
                                     map_name=recent["map_name"], type=kind, limit=1)
            candidate = rows[0] if rows else {}
        if candidate.get("uuid") == recent["uuid"]:
            matches[kind] = candidate
    ranked = await asyncio.gather(*(_with_rank(row, scope, kind) for kind, row in matches.items()))
    return {**ranked[0], "rankings": {
        kind: {key: row.get(key) for key in ("points", "rank", "total_count")}
        for kind, row in zip(matches, ranked)
    }}


async def fetch_world_record(
    map_name: str, scope: str, record_type: str,
) -> dict[str, Any] | None:
    records = await _pb_records(
        map_name=map_name,
        scope=_scope(scope),
        type=record_type,
        stage=0,
        sort_by="time",
        sort_order="asc",
        limit=1,
    )
    return records[0] if records else None


async def fetch_personal_bans(steamid64: str) -> list[dict[str, Any]]:
    data = await fetch_json(
        f"{BASE_URL}/bans",
        params={"steamid64": steamid64},
    )
    bans = data.get("data") if isinstance(data, Mapping) else None
    if not isinstance(bans, list):
        raise GOKZTopAPIError("invalid bans response")
    return [ban for ban in bans if isinstance(ban, dict)]


async def fetch_run_history(
    steamid64: str, map_id: int, scope: str, record_type: str,
) -> dict[str, Any]:
    data = await fetch_json(
        f"{BASE_URL}/records/run-history",
        params={
            "identifier": steamid64,
            "map_id": map_id,
            "stage": 0,
            "scope": _scope(scope),
            "type": record_type,
        },
    )
    rows = data.get("data") if isinstance(data, Mapping) else None
    if not isinstance(rows, list) or any(
        not isinstance(row, dict)
        or not isinstance(row.get("is_pb"), bool)
        or not isinstance(row.get("time"), (int, float))
        or not isinstance(row.get("created_on"), str)
        for row in rows
    ):
        raise GOKZTopAPIError("invalid run history response")
    return dict(data)
