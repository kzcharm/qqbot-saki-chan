"""Compare complete QQ payloads with captured pre-refactor responses.

The adapters execute the real shared service; only external API calls, identity,
clock and random greeting choices are fixed. Golden files were captured before
extracting the QQ handlers' feature logic.
"""

import asyncio
import importlib
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
TEMP = tempfile.TemporaryDirectory()
os.environ["BOT_DATABASE_PATH"] = str(Path(TEMP.name) / "bot.sqlite3")
import nonebot

nonebot.init(_env_file=None, driver="~httpx+~websockets", log_level="ERROR")
assert nonebot.load_plugin("src.plugins.gokz")
from nonebot.adapters.qq import Message
from src.plugins.gokz.application import service

STEAM = "76561197960278073"
MAP = {
    "id": "map-1",
    "name": "bkz_cakewalk",
    "authors": ["Author"],
    "review_summary": {
        "reviews_count": 1,
        "overall_avg": 4,
        "gameplay_count": 1,
        "gameplay_avg": 5,
        "visuals_count": 1,
        "visuals_avg": 3,
        "comments_count": 1,
    },
}
PLAYER = {
    "name": "Steam Name",
    "alias": "Player Name",
    "steamid64": STEAM,
    "primary_scope": "KZT",
    "avatar_hash": "a" * 40,
}
RECORD = {
    "uuid": "run-1",
    "steam_id": STEAM,
    "id": "run-1",
    "time": 61.25,
    "teleports": 0,
    "points": 123,
    "rating": 9.5,
    "map_tier": 1,
    "map_name": MAP["name"],
    "player_name": "Player Name",
    "server_name": "Test Server",
    "created_on": "2026-10-01T10:00:00Z",
    "mode": "KZT",
}
RANK = {
    "player": PLAYER,
    "scope": "KZT",
    "rank": 20,
    "rank_regional": 2,
    "region": "cn",
    "rating": 9.5,
    "points": 12345,
    "unique_map_finishes": 10,
    "wrs_nub": 1,
}
BANS = [
    {
        "ban_type": "bhop_hack",
        "player": {"display_name": "Player Name"},
        "notes": "Notes",
        "server": {"id": "server-1"},
        "created_at": "2026-10-01T10:00:00Z",
        "expires_at": None,
    }
]
STATS = {
    "steamid64": STEAM,
    "most_played_server": {
        "all_time": {
            "total_seconds": 7200,
            "entries": [{"label": "Test Server", "total_seconds": 7200}],
        },
        "last_365_days": {
            "total_seconds": 3600,
            "entries": [{"label": "Recent Server", "total_seconds": 3600}],
        },
    },
}
REVIEWS = {
    "count": 1,
    "data": [
        {
            "player": {"display_name": "Player Name"},
            "content": {
                "overall": 4,
                "visuals": 3,
                "gameplay": 5,
                "comment": {"text": "A good map"},
            },
        }
    ],
}
SERVER = {
    "ip": "127.0.0.1",
    "port": 27015,
    "group": {"custom_id": "axekz", "name": "AXE", "country": "CN"},
    "live_status": {
        "is_online": True,
        "hostname": "AXE Test",
        "map": MAP["name"],
        "player_count": 1,
        "max_players": 20,
        "players": [{"name": "Player Name"}],
    },
}


async def api(path, params=None, **kwargs):
    path = path.removeprefix("https://api.gokz.top/v1")
    params = params or kwargs
    if path == f"/players/{STEAM}":
        return dict(PLAYER)
    if "social-links" in path:
        return {"data": []} if path.startswith("/player-social") else []
    if path.endswith("/stats"):
        return STATS
    if path.endswith("/jumpstats") or path.endswith("/tournament-achievements"):
        return {"data": []}
    if path.startswith("/leaderboards/players"):
        return dict(RANK)
    if path == "/maps":
        return [MAP]
    if path == "/maps/reviews":
        return REVIEWS
    if path == "/players/search":
        return {"data": [PLAYER]}
    if path == "/servers":
        return {"data": [SERVER]}
    raise AssertionError(path)


class Finished(BaseException):
    pass


def normalize(outputs):
    messages = []
    for output in outputs:
        msg = Message(output)
        messages.append(
            [
                {
                    "type": seg.type,
                    "data": json.loads(
                        json.dumps(
                            {
                                key: value for key, value in seg.data.items()
                                if key != "file_name" or value is not None
                            },
                            default=lambda x: x.model_dump(exclude_none=True)
                            if hasattr(x, "model_dump")
                            else str(x),
                            ensure_ascii=False,
                        )
                    ),
                }
                for seg in msg
            ]
        )
    return messages


@patch("src.plugins.gokz.plugins.kzglobal.verified_card", new=AsyncMock(side_effect=lambda content: content))
async def capture(module_name, command, text):
    module = importlib.import_module(f"src.plugins.gokz.plugins.{module_name}")
    matcher_name = {"ban": "ban_", "mp": "progress", "rank_update": "rank"}.get(
        command, command
    )
    matcher = getattr(module, matcher_name)
    fn = matcher.handlers[0].call
    outputs = []

    async def finish(message, **kwargs):
        outputs.append(message)
        raise Finished()

    cd = SimpleNamespace(
        error=None,
        steamid=STEAM,
        steamid2=None,
        qid="qq-user",
        mode="kzt",
        args=tuple(text.split()),
        update=command == "rank_update",
    )
    event = SimpleNamespace(
        get_user_id=lambda: "qq-user", group_id=None, group_openid=None
    )
    bot = SimpleNamespace(
        send=AsyncMock(side_effect=lambda ev, message: outputs.append(message))
    )
    arguments = {"event": event, "bot": bot, "args": Message(text)}
    import inspect

    arguments = {
        k: v for k, v in arguments.items() if k in inspect.signature(fn).parameters
    }
    with (
        patch.object(module, "CommandData", return_value=cd, create=True),
        patch.object(module, "render_progress_card", AsyncMock(return_value=b"progress-card"), create=True),
        patch.object(module, "render_server_playtime_card", AsyncMock(return_value=b"server-playtime-card"), create=True),
        patch.object(module, "render_activity_card", AsyncMock(return_value=b"activity-card"), create=True),
        patch.object(
            matcher,
            "send",
            AsyncMock(side_effect=lambda message, **kwargs: outputs.append(message)),
        ),
        patch.object(matcher, "finish", AsyncMock(side_effect=finish)),
        patch.object(service, "read", side_effect=api),
        patch.object(service, "binding", AsyncMock(return_value=STEAM)),
        patch.object(service, "preference", return_value="KZT"),
        patch.object(service, "get_maps", AsyncMock(return_value=None)),
        patch.object(service, "resolve_map_name", return_value=(MAP["name"], [])),
        patch.object(service, "fetch_personal_best", AsyncMock(side_effect=[
            {**RECORD, "rank": 42, "total_count": 1280},
            {**RECORD, "rank": 18, "total_count": 460},
        ])),
        patch.object(service, "fetch_world_record", AsyncMock(return_value=RECORD)),
        patch.object(service, "fetch_personal_recent", AsyncMock(return_value={
            **RECORD, "rank": 42, "total_count": 1280,
            "rankings": {"NUB": {"points": 123, "rank": 42, "total_count": 1280},
                         "PRO": {"points": 110, "rank": 18, "total_count": 460}},
        })),
        patch.object(service, "fetch_personal_bans", AsyncMock(return_value=BANS)),
        patch.object(
            service, "fetch_run_history", AsyncMock(return_value={"data": [{**RECORD, "is_pb": True}]})
        ),
        patch.object(service, "put_json", AsyncMock(return_value={"message": "Updated"})),
        patch.object(
            asyncio, "create_task", side_effect=lambda coroutine: coroutine.close()
        ),
    ):
        try:
            await fn(**arguments)
        except Finished:
            pass
    return normalize(outputs)


CASES = [
    ("general", "profile", ""),
    ("kzglobal", "pb", "cakewalk"),
    ("kzglobal", "wr", "cakewalk"),
    ("kzglobal", "pr", ""),
    ("kzglobal", "ban", ""),
    ("kzglobal", "rank", ""),
    ("kzglobal", "rank_update", ""),
    ("kzglobal", "review", "cakewalk"),
    ("kzglobal", "rate", "cakewalk"),
    ("gokz_top", "find", "Player"),
    ("gokz_top", "ccf", ""),
    ("gokz_top", "mp", "cakewalk"),
    ("gokz_top", "server", "axekz"),
]


async def main():
    values = {
        f"{module}/{command}": await capture(module, command, text)
        for module, command, text in CASES
    }
    expected = json.loads((ROOT / "tests/fixtures/qq_payloads.json").read_text())
    from src.plugins.gokz.plugins.kzglobal import best_record_card

    shared = best_record_card(MAP["name"], {
        "NUB": {**RECORD, "points": 924, "rank": 37, "total_count": 23034},
        "PRO": {**RECORD, "points": 908, "rank": 33, "total_count": 3214},
    }, "KZT", world=False)
    assert shared.count("1分01秒250") == 1
    assert "\n\n## NUB / PRO 记录\n\n- " in shared
    assert "- NUB · 924 分 · 排名 37 / 23034" in shared
    assert "- PRO · 908 分 · 排名 33 / 3214" in shared
    for pro_uuid in ("another-run", None):
        separate = best_record_card(MAP["name"], {
            "NUB": RECORD, "PRO": {**RECORD, "uuid": pro_uuid},
        }, "KZT", world=True)
        assert separate.count("1分01秒250") == 2
        assert separate.count("Player Name") == 2
        assert separate.index("\n\n## NUB 世界记录\n\n- ") < separate.index("\n\n## PRO 世界记录\n\n- ")
        separate_pb = best_record_card(MAP["name"], {
            "NUB": RECORD, "PRO": {**RECORD, "uuid": pro_uuid},
        }, "KZT", world=False)
        assert separate_pb.index("\n\n## NUB 记录\n\n- ") < separate_pb.index("\n\n## PRO 记录\n\n- ")
    missing = best_record_card(MAP["name"], {"NUB": RECORD, "PRO": None}, "KZT", world=False)
    assert "## NUB 记录" in missing and "## PRO" not in missing
    for world in (False, True):
        empty = best_record_card(MAP["name"], {"NUB": None, "PRO": None}, "OVR", world=world, map_tier=7)
        assert "T7" in empty
        assert "## NUB" in empty and "## PRO" not in empty
        assert ("暂无世界记录" if world else "暂无通关记录") in empty
        assert empty.count("/maptop)") == 1
    with patch.object(service, "perfect_world", AsyncMock(return_value={
        "pvpScore": 1525, "winRate": 0.6, "historyPwRatings": None,
    })):
        text = (await capture("perfectworld", "pw", ""))[0][0]["data"]["text"]
        assert "1525" in text and "60.0%" in text and STEAM in text
        assert "None" not in text and "总场次" not in text
    for name in values:
        assert values[name] == expected[name], (
            f"{name}: QQ payload differs from the original\n{values[name]}\n{expected[name]}"
        )
    assert await capture("gokz_top", "ccf", "recent") == expected["gokz_top/ccf"]
    assert await capture("gokz_top", "activity", "") == [[{
        "type": "file_image", "data": {"content": "b'activity-card'"},
    }]]
    with patch.dict(STATS, {"most_played_server": None}):
        empty = await capture("gokz_top", "ccf", "recent")
        assert empty[0][0]["data"]["text"] == "该时间范围内未找到该玩家的游玩记录。"
    print(f"{len(values)} original QQ payloads preserved through shared features")


if __name__ == "__main__":
    asyncio.run(main())
