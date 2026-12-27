"""GOKZ command behavior shared by every transport."""

from __future__ import annotations

import asyncio
import hashlib
import math
import time
from dataclasses import replace
from itertools import batched
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import nonebot_plugin_localstore as store
from sqlalchemy import delete, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, col, select

from ..api.global_status import check_global_api
from ..api.gokz_top import (
    GOKZTopAPIError,
    fetch_personal_bans,
    fetch_personal_best,
    fetch_personal_recent,
    fetch_run_history,
    fetch_world_record,
)
from ..api.helper import fetch_json, put_json
from ..config import GOKZ_TOP_API_URL as BASE
from ..config import QQ_BOT_SECRET
from ..core.binding_code import verify_binding_code
from ..core.config import MAP_TIERS
from ..core.daily_map import get_daily_maps, get_maps, utc_today
from ..core.kreedz import format_kzmode
from ..core.kz.player_card import player_card_screenshot_async, website_base_url
from ..core.map_lookup import resolve_map_name
from ..core.profile import public_social_links
from ..core.server_status import resolve_server_group_slug
from ..core.steam_user import validate_steamid64
from ..db.db import engine
from ..db.models import BindingCodeRedemption, GroupServerSetting, PlatformPreference, User
from .catalog import COMMANDS
from .context import RequestContext
from .links import FEEDBACK_GROUP_URL
from .models import CommandInput, Result, UserError


def text(ctx: RequestContext, en: str, zh: str) -> str:
    return en if ctx.platform == "discord" else zh


def preference(ctx: RequestContext, mode: str | None = None) -> str:
    with Session(engine) as session:
        if ctx.platform == "qq":
            row = session.get(User, ctx.account_id)
        else:
            row = session.get(PlatformPreference, ctx.storage_key)
            if row is None:
                row = PlatformPreference(account_key=ctx.storage_key)
        value = str(format_kzmode(mode or (row.mode if row else "OVR"), "m")).upper()
        if mode and row:
            row.mode = value
            session.add(row)
            session.commit()
        return value


async def binding(ctx: RequestContext, account: str | None = None) -> str | None:
    account = account or ctx.account_id
    if ctx.platform == "discord":
        with Session(engine) as session:
            row = session.get(PlatformPreference, f"discord:{account}")
            return row.steamid if row else None
    with Session(engine) as session:
        row = session.get(User, account)
        return row.steamid if row else None


async def player(
    ctx: RequestContext, request: CommandInput, *, own: bool = False
) -> str:
    if not own and request.steamid:
        try:
            return validate_steamid64(request.steamid)
        except (ValueError, TypeError):
            raise UserError("Invalid SteamID64.", "请输入正确的 17 位 SteamID64。")
    steamid = await binding(ctx, None if own else request.user)
    if steamid is None:
        raise UserError(
            "Connect your account with /bind first.", "请先使用 /bind 绑定账号。"
        )
    return steamid


async def read(path: str, **params: Any) -> Any:
    data = await fetch_json(f"{BASE}{path}", params=params or None, timeout=30)
    if data is None or isinstance(data, dict) and data.get("detail"):
        if (
            isinstance(data, dict)
            and isinstance(data.get("detail"), str)
            and "not found" in data["detail"].casefold()
        ):
            raise UserError(
                "No matching player or resource was found.", "未找到对应的玩家或资源。"
            )
        raise UserError(
            "GOKZ.TOP is temporarily unavailable. Please try again.",
            "GOKZ.TOP 暂时不可用，请稍后重试。",
            tone="error",
        )
    return data


async def map_result(
    ctx: RequestContext, name: str, request: CommandInput
) -> tuple[str, int | None] | Result:
    if not request.arguments:
        raise UserError("Please provide a map name.", "请输入地图名。")
    try:
        maps = await get_maps(request.mode or "KZT")
    except Exception:
        maps = None
    tiers = MAP_TIERS if maps is None else {m["name"]: m["tier"] for m in maps}
    map_name, choices = resolve_map_name(request.arguments[0], tiers)
    if choices:
        return Result(
            text(ctx, "Choose a map", "请选择地图"),
            choices=[
                (
                    candidate,
                    name,
                    replace(request, arguments=(candidate, *request.arguments[1:])),
                )
                for candidate in choices
            ],
        )
    if not map_name:
        raise UserError("Map not found.", "未找到该地图。")
    return map_name, tiers.get(map_name)


def add_fields(
    result: Result,
    data: dict[str, Any],
    labels: tuple[tuple[str, str, str], ...],
    ctx: RequestContext,
) -> None:
    for key, en, zh in labels:
        if data.get(key) is not None:
            result.fields.append((text(ctx, en, zh), str(data[key])))


async def add_record_profiles(records: list[dict | None]) -> None:
    holders = {
        str(record["steam_id"]) for record in records if record and record.get("steam_id")
    }
    profiles = await asyncio.gather(*(
        asyncio.wait_for(read(f"/players/{holder}", refresh_steam_profile="false"), timeout=3)
        for holder in holders
    ), return_exceptions=True)
    by_holder = {
        holder: profile
        for holder, profile in zip(holders, profiles) if isinstance(profile, dict)
    }
    for record in records:
        if record and (profile := by_holder.get(str(record.get("steam_id")))):
            record["avatar_hash"] = profile.get("avatar_hash")
            if not record.get("player_name"):
                record["player_name"] = profile.get("alias") or profile.get("name") or profile.get("display_name")


def record_result(
    ctx: RequestContext,
    title: str,
    records: list[tuple[str, dict[str, Any] | None]],
    scope: str,
) -> Result:
    result = Result(
        title,
        data={"records": dict(records), "map_name": title, "scope": scope},
        category="records",
    )
    if records and any(record for _, record in records):
        result.image = f"{BASE}/maps/images/{quote(title, safe='')}.webp"
        result.links = [
            (
                text(ctx, "Map leaderboard", "地图排名"),
                f"{website_base_url()}/maps/{quote(title, safe='')}/maptop",
            )
        ]
    for kind, record in records:
        if not record:
            continue
        player_data = record.get("player") or {}
        seconds = float(record["time"])
        mins, secs = divmod(seconds, 60)
        value = f"{int(mins)}:{secs:06.3f} · {record.get('teleports', 0)} TP"
        value += f"\n{player_data.get('display_name') or record.get('player_name') or record.get('steam_id') or ''}"
        value += f"\n{record.get('mode', scope)} · T{record.get('map_tier', '?')}"
        scores = []
        for category, row in (record.get("rankings") or {"": record}).items():
            prefix = f"{category} " if category else ""
            if row.get("points") is not None:
                scores.append((prefix + text(ctx, "Points", "积分"), str(row["points"])))
            if row.get("rank") is not None:
                position = f"#{row['rank']}"
                if row.get("total_count") is not None:
                    position += f" / {row['total_count']}"
                scores.append((prefix + text(ctx, "Rank", "排名"), position))
        if record.get("rating") is not None:
            scores.append((text(ctx, "Rating", "评分"), str(record["rating"])))
        result.entries.append({**record, "kind": kind, "scores": scores})
        for label, score in scores:
            value += f"\n{label}: {score}"
        if record.get("server_name"):
            value += f"\n{record['server_name']}"
        if record.get("created_on"):
            value += f"\n{record['created_on']}"
        result.fields.append((kind, value))
    if not result.fields:
        result.description = text(ctx, "No records found.", "未找到记录。")
    return result


async def execute(ctx: RequestContext, name: str, request: CommandInput) -> Result:
    """The single feature entrypoint used by both adapter integrations."""
    try:
        return await _execute(ctx, name, request)
    except GOKZTopAPIError as exc:
        raise UserError(
            "GOKZ.TOP is temporarily unavailable. Please try again.",
            "GOKZ.TOP API服务暂时不可用，请稍后再试。",
            tone="error",
        ) from exc


async def _execute(ctx: RequestContext, name: str, request: CommandInput) -> Result:
    if name in {"set_server", "group_rank"} and not ctx.is_admin:
        raise UserError(
            "This command is restricted to bot administrators.",
            "该命令仅限机器人管理员使用。",
        )
    if name == "help":
        return Result(
            text(ctx, "GOKZ commands", "GOKZ 指令"),
            "\n".join(
                f"/{s.name} — {s.en if ctx.platform == 'discord' else s.zh}"
                for s in COMMANDS
                if not s.admin or ctx.is_admin
            ),
        )
    if name == "feedback":
        return Result(
            text(ctx, "Feedback", "问题反馈"),
            links=[
                ("GOKZ.TOP", website_base_url()),
                (
                    text(ctx, "Support group", "反馈群"),
                    FEEDBACK_GROUP_URL,
                ),
            ],
        )
    if name == "bind":
        if not request.arguments:
            return Result(
                text(ctx, "Connect your Steam account", "绑定 Steam 账号"),
                text(
                    ctx,
                    "Sign in with Steam on GOKZ.TOP, generate a code and run `/bind code:KZTOP…`. Each code is case-sensitive and works once across QQ and Discord. Check the expiry on the website.",
                    "在网站登录 Steam 并生成绑定码，然后发送 /bind KZTOP…。每个绑定码只能使用一次，建议私聊发送。",
                ),
                links=[
                    (
                        text(ctx, "Generate binding code", "生成绑定码"),
                        f"{website_base_url()}/settings/binding-code",
                    )
                ],
                private=True,
            )
        if not QQ_BOT_SECRET:
            raise UserError(
                "Binding is not configured. Contact the bot administrator.",
                "绑定码功能未配置，请联系管理员",
            )
        try:
            code = request.arguments[0]
            verified = verify_binding_code(code, QQ_BOT_SECRET)
            steamid = validate_steamid64(verified["steamid64"])
        except ValueError:
            raise UserError(
                "Invalid or expired binding code.", "绑定码无效或已过期，请重新生成"
            )
        digest = hashlib.sha256(code.encode("ascii")).hexdigest()
        reused = UserError(
            "This binding code has already been used. Generate a new one.",
            "该绑定码已使用，请重新生成。",
        )
        with Session(engine) as session:
            if session.get(BindingCodeRedemption, digest):
                raise reused
        data = await read(f"/players/{steamid}")
        if not isinstance(data, dict) or not data.get("name"):
            raise UserError(
                "No GOKZ player was found for this account. Complete a GOKZ map first.",
                "用户不存在. 你至少上传过一次GOKZ记录吗?\n(最近才入坑的玩家绑不上是正常的)",
            )
        try:
            with Session(engine) as session, session.begin():
                # This write serializes competing claims, including other processes.
                claim = session.connection().execute(
                    insert(BindingCodeRedemption)
                    .values(digest=digest, expires_at=verified["expires_at"])
                    .on_conflict_do_nothing(index_elements=["digest"])
                )
                if not claim.rowcount:
                    raise reused
                now = int(time.time())
                if verified["expires_at"] < now:
                    raise UserError("Binding code expired.", "绑定码已过期，请重新生成。")
                session.execute(delete(BindingCodeRedemption).where(
                    col(BindingCodeRedemption.expires_at) < now
                ))
                if ctx.platform == "discord":
                    session.execute(update(PlatformPreference).where(
                        PlatformPreference.steamid == steamid,
                        PlatformPreference.account_key != ctx.storage_key,
                    ).values(steamid=None))
                    row = session.get(PlatformPreference, ctx.storage_key) or PlatformPreference(
                        account_key=ctx.storage_key
                    )
                    row.steamid = steamid
                else:
                    session.execute(delete(User).where(
                        User.steamid == steamid, User.qid != ctx.account_id
                    ))
                    row = session.get(User, ctx.account_id) or User(qid=ctx.account_id)
                    row.steamid, row.name = steamid, data["name"]
                session.add(row)
        except SQLAlchemyError as exc:
            raise UserError(
                "Could not save your binding. Please try again.",
                "暂时无法保存绑定，请重试。",
                tone="error",
            ) from exc
        return Result(
            text(ctx, "Account connected", "绑定成功"),
            f"{data.get('name') or steamid}\n{steamid}",
            private=True,
            data={"name": data.get("name") or steamid, "steamid": steamid},
        )
    if name == "api":
        status = await check_global_api()
        return Result(
            "GlobalAPI",
            text(
                ctx,
                "Available" if status.available else "Unavailable",
                "可用" if status.available else "不可用",
            ),
            fields=[
                (text(ctx, "Response time", "响应时间"), f"{status.response_ms:.0f} ms")
            ]
            + (
                [
                    (
                        text(ctx, "Details", "详情"),
                        (
                            "Request timed out after 10 seconds."
                            if "超时" in status.error
                            else "The API returned an invalid response."
                            if "无效" in status.error
                            else "Unable to connect to the API."
                            if "网络" in status.error
                            else status.error
                        )
                        if ctx.platform == "discord"
                        else status.error,
                    )
                ]
                if status.error
                else []
            ),
            tone="success" if status.available else "error",
            data={"status": status},
        )
    if name in {"server", "group_info", "set_server"}:
        return await servers(ctx, name, request)
    if name == "find":
        query = " ".join(request.arguments)
        if not query:
            raise UserError("Please provide a player name.", "请输入玩家名。")
        data = await read("/players/search", q=query, limit=10)
        return Result(
            text(ctx, "Player search", "查找玩家"),
            "\n".join(
                f"{p.get('alias') or p.get('name')} · {p['steamid64']}"
                for p in data.get("data", [])
            )
            or text(ctx, "No players found.", "未找到玩家。"),
            data={"players": data.get("data", [])},
        )
    if name == "group_rank":
        if not ctx.conversation_id or ctx.member_ids is None:
            raise UserError("Run this command in a server.", "请在群聊中使用该命令。")
        users = []
        with Session(engine) as session:
            for ids in batched(ctx.member_ids, 500):
                if ctx.platform == "qq":
                    statement = select(User).where(col(User.qid).in_(ids))
                else:
                    statement = select(PlatformPreference).where(
                        col(PlatformPreference.account_key).in_([f"discord:{i}" for i in ids]),
                        col(PlatformPreference.steamid).is_not(None),
                    )
                users.extend(session.exec(statement).all())
        rankings = []
        for batch in batched(users, 8):
            rows = await asyncio.gather(
                *(read(f"/leaderboards/players/{u.steamid}", scope="OVR") for u in batch)
            )
            for user, row in zip(batch, rows):
                profile = row.get("player") or {}
                player_name = profile.get("display_name") or profile.get("name") or getattr(user, "name", None)
                rankings.append((row.get("rank"), player_name or user.steamid))
        rankings.sort(key=lambda item: (item[0] or math.inf, item[1]))
        return Result(
            text(ctx, "Server rankings", "群内玩家排名"),
            "\n".join(f"{label}: {rank or '—'}" for rank, label in rankings[:20])
            or text(ctx, "No linked members.", "群内还没有已绑定的玩家。"),
            private=True,
        )
    if name == "mode":
        await player(ctx, request, own=True)
        chosen = request.arguments[0] if request.arguments else request.mode
        try:
            scope = preference(ctx, chosen)
        except ValueError:
            raise UserError("Choose OVR, KZT, SKZ, or VNL.", "模式格式不正确")
        return Result(
            text(ctx, "Default mode", "默认模式"),
            scope,
            data={"scope": scope},
            choices=[
                (m, "mode", CommandInput(arguments=(m,)))
                for m in ("OVR", "KZT", "SKZ", "VNL")
            ],
        )
    if name == "daily" and (request.user or request.steamid):
        raise UserError("Daily maps are for your own account only.", "每日地图只能为自己抽取。")
    if name == "info":
        if request.steamid:
            raise UserError("Select a linked user or use /profile.", "请指定用户，或使用 /profile 查询玩家资料。")
        ctx = replace(ctx, account_id=request.user or ctx.account_id)
        request = CommandInput()
    try:
        scope = str(format_kzmode(request.mode or preference(ctx), "m")).upper()
    except ValueError:
        raise UserError(
            "Invalid mode. Choose OVR, KZT, SKZ, or VNL.", "模式格式不正确。"
        )
    request = replace(request, mode=scope)
    # Public WR/review queries do not require an account binding.
    steamid = (
        None
        if name in {"wr", "review"}
        else await player(ctx, request, own=name in {"rate", "comment", "pk", "daily"})
    )
    if name in {"info", "profile", "kz"}:
        if name == "info":
            with Session(engine) as session:
                account = (
                    session.get(User, ctx.account_id)
                    if ctx.platform == "qq"
                    else None
                )
                account_name = account.name if account else steamid
            return Result(
                text(ctx, "Linked account", "绑定信息"),
                fields=[("SteamID64", steamid), (text(ctx, "Mode", "模式"), scope)],
                data={"account_name": account_name, "steamid": steamid, "scope": scope},
            )
        data = await read(f"/players/{steamid}")
        if not isinstance(data, dict) or not data.get("steamid64"):
            raise UserError(
                "No GOKZ player profile was found.",
                "未找到 GOKZ.TOP 玩家资料，或 API 暂时不可用，请稍后再试。",
            )
        title = data.get("alias") or data.get("name") or steamid
        result = Result(
            title,
            links=[
                ("GOKZ.TOP", f"{website_base_url()}/profile/{steamid}"),
                ("Steam", f"https://steamcommunity.com/profiles/{steamid}"),
            ],
        )
        result.fields = [("SteamID64", steamid), (text(ctx, "Mode", "模式"), scope)]
        result.data = {"player": data, "steamid": steamid, "scope": scope}
        if name == "profile":
            optional = await asyncio.gather(
                read(f"/player-social-links/players/{steamid}"),
                read(f"/players/{steamid}/stats"),
                read(f"/leaderboards/players/{steamid}", scope=scope),
                read(
                    f"/players/{steamid}/jumpstats",
                    type="LJ",
                    limit=1,
                    sort_by="distance",
                    sort_order="desc",
                ),
                read(f"/players/{steamid}/tournament-achievements"),
                return_exceptions=True,
            )
            links_data, stats, rank, jumpstats, achievements = [
                value if isinstance(value, dict) else {} for value in optional
            ]
            for collection in (links_data, jumpstats, achievements):
                if not isinstance(collection.get("data"), list):
                    collection["data"] = []
            links = public_social_links(links_data["data"])
            result.data.update(
                links=links,
                stats=stats,
                rank=rank,
                jumpstats=jumpstats,
                achievements=achievements,
            )
            result.links.extend(
                (str(link.get("platform", "Profile")), link["url"]) for link in links
            )
            result.category = "profile"
            result.entries = [
                {"player": data, "stats": stats, "rank": rank, "scope": scope}
            ]
            add_fields(
                result,
                rank,
                (
                    ("rank", "Rank", "排名"),
                    ("rating", "Rating", "评分"),
                    ("unique_map_finishes", "Maps finished", "完成地图数"),
                ),
                ctx,
            )
            if any(isinstance(value, Exception) for value in optional):
                result.tone = "warning"
                result.footer = text(
                    ctx,
                    "Some profile details are temporarily unavailable.",
                    "部分资料暂时不可用。",
                )
        if name == "kz":
            try:
                result.file = Path(
                    await player_card_screenshot_async(
                        steamid,
                        scope,
                        store.get_cache_dir("player_cards"),
                        request.update,
                        ctx.locale,
                    )
                )
            except Exception as exc:
                raise UserError(
                    f"Card generation failed. View your profile: {website_base_url()}/profile/{steamid}",
                    f"玩家卡片生成失败，可直接查看资料：\n{website_base_url()}/profile/{steamid}",
                ) from exc
        return result
    if name in {"pb", "wr", "mp", "review", "rate", "comment"}:
        selected = await map_result(ctx, name, request)
        if isinstance(selected, Result):
            return selected
        map_name, map_tier = selected
        if name in {"pb", "wr"}:
            records = await asyncio.gather(
                *(
                    fetch_personal_best(steamid, map_name, scope, t)
                    if name == "pb"
                    else fetch_world_record(map_name, scope, t)
                    for t in ("NUB", "PRO")
                )
            )
            target = None
            if ctx.platform == "qq":
                if name == "pb" and not any(records):
                    target = {"steam_id": steamid}
                    await add_record_profiles([target])
                else:
                    await add_record_profiles(records)
            result = record_result(
                ctx, map_name, list(zip(("NUB", "PRO"), records)), scope
            )
            result.data["map_tier"] = map_tier
            if target:
                result.data["target_player"] = target
            result.links = [
                (
                    text(ctx, "Map leaderboard", "地图排名"),
                    f"{website_base_url()}/maps/{quote(map_name)}/maptop",
                )
            ]
            result.image = f"{BASE}/maps/images/{quote(map_name)}.webp"
            return result
        maps = await read("/maps", name=map_name, limit=10)
        map_data = next((m for m in maps if m["name"] == map_name), None)
        if map_data is None:
            raise UserError("Map not found.", "未找到地图。")
        if name == "mp":
            histories = await asyncio.gather(
                *(
                    fetch_run_history(steamid, map_data["id"], scope, t)
                    for t in ("NUB", "PRO")
                ),
                return_exceptions=True,
            )
            if all(isinstance(h, Exception) for h in histories):
                raise UserError(
                    "Run history is unavailable.",
                    "GOKZ.TOP API服务暂时不可用，请稍后再试。",
                    tone="error",
                )
            progress = {}
            result = Result(
                map_name,
                data={"map_name": map_name, "scope": scope, "steamid": steamid},
            )
            for kind, history in zip(("NUB", "PRO"), histories):
                records = history.get("data", []) if isinstance(history, dict) else []
                bests = personal_bests(records)
                progress[kind] = bests
                result.fields.append(
                    (
                        kind,
                        "\n".join(
                            f"{r['time']:.3f}s · {r['created_on']}"
                            for r, _ in reversed(bests[:10])
                        )
                        or "—",
                    )
                )
            result.data["map_id"] = map_data["id"]
            result.data["progress"] = progress
            result.data["unavailable_types"] = [
                kind for kind, history in zip(("NUB", "PRO"), histories)
                if isinstance(history, Exception)
            ]
            return result
        return await reviews(ctx, name, request, map_data, steamid)
    if name == "pr":
        record = await fetch_personal_recent(steamid, scope)
        if ctx.platform == "qq":
            await add_record_profiles([record])
        result = record_result(
            ctx,
            record.get("map_name", "PR") if record else "PR",
            [("PR", record)],
            scope,
        )
        result.record = record
        return result
    if name == "ban":
        rows = await fetch_personal_bans(steamid)
        return Result(
            text(ctx, "Ban history", "封禁记录"),
            text(ctx, "No bans found.", "未找到封禁记录。") if not rows else "",
            fields=[
                (
                    str(r.get("ban_type", "other")).replace("_", " "),
                    str(r.get("notes") or r.get("reason") or "—"),
                )
                for r in rows[:5]
            ],
            category="bans",
            entries=rows[:5],
            data={"bans": rows, "steamid": steamid},
            footer=text(
                ctx,
                f"{len(rows)} records · showing {min(5, len(rows))}",
                f"共 {len(rows)} 条 · 显示 {min(5, len(rows))} 条",
            ),
            tone="success" if not rows else "error",
        )
    if name in {"rank", "pk"}:
        if name == "pk":
            opponent = request.arguments[0] if request.arguments else request.steamid
            if request.user:
                opponent = await binding(ctx, request.user)
            if not opponent:
                raise UserError(
                    "Select an opponent or provide their SteamID64.",
                    "请指定对手或提供 SteamID64。",
                )
            opponent = await player(ctx, CommandInput(steamid=opponent))
        if request.update:
            refresh = await put_json(f"{BASE}/leaderboards/players/{steamid}", timeout=30)
            if not isinstance(refresh, dict) or refresh.get("detail") or not refresh.get("message"):
                raise UserError(
                    "Could not refresh the ranking. Please try again later.",
                    "排名更新失败，请稍后重试。",
                    tone="error",
                )
        rank = await read(f"/leaderboards/players/{steamid}", scope=scope)
        result = Result(text(ctx, "Player rankings", "玩家排名"))
        keys = (
            ("rank", "Rank", "排名"),
            ("rank_regional", "Regional rank", "地区排名"),
            ("rating", "Rating", "评分"),
            ("rating_easy", "Easy rating", "简单图评分"),
            ("rating_hard", "Hard rating", "困难图评分"),
            ("points", "Points", "积分"),
            ("wrs_nub", "NUB world records", "NUB 世界记录"),
            ("wrs_pro", "PRO world records", "PRO 世界记录"),
            ("unique_map_finishes", "Maps finished", "完成地图数"),
        )
        if name == "rank":
            add_fields(result, rank, keys, ctx)
            try:
                profile = await read(f"/players/{steamid}")
            except UserError:
                profile = rank.get("player") or {"steamid64": steamid}
            result.data = {
                "player": profile,
                "rank": rank,
                "scope": scope,
                "steamid": steamid,
            }
            result.category = "rank"
            result.entries = [{"player": profile, "rank": rank, "scope": scope}]
            result.links = [
                ("GOKZ.TOP", f"{website_base_url()}/profile/{steamid}"),
                ("Steam", f"https://steamcommunity.com/profiles/{steamid}"),
            ]

        else:
            other = await read(f"/leaderboards/players/{opponent}", scope=scope)

            def value(row: dict, key: str) -> str:
                return str(row[key]) if row.get(key) is not None else "—"

            result.fields = [
                (text(ctx, en, zh), f"{value(rank, k)} / {value(other, k)}")
                for k, en, zh in keys
            ]
        return result
    if name == "daily":
        day = utc_today()
        assignments = await get_daily_maps(
            ctx.account_id if ctx.platform == "qq" else ctx.storage_key,
            steamid, scope, assignment_date=day,
        )
        if assignments is None:
            raise UserError(
                "Daily maps are temporarily unavailable.", "每日地图暂时不可用。"
            )
        return Result(
            text(ctx, "Daily maps", "每日地图"),
            str(day),
            data={"assignments": assignments, "date": day},
            fields=[
                (
                    text(ctx, en, zh),
                    f"{assignments[k].map_name}  · T{assignments[k].map_tier}  "
                    if assignments.get(k)
                    else "—",
                )
                for k, en, zh in (
                    ("new", "New map", "开荒新图"),
                    ("improvement", "Improve your PB", "挑战旧图"),
                )
            ],
        )
    if name == "activity":
        return Result(
            text(ctx, "Activity", "活跃记录"),
            text(ctx, "Last 365 days", "最近365天"),
            data={"steamid": steamid, "lang": ctx.locale},
            links=[(text(ctx, "View activity card", "查看活跃记录卡片"), f"{website_base_url()}/cards/activity/{steamid}?lang={ctx.locale}")],
        )
    if name == "ccf":
        period = (request.arguments or ("all",))[0].lower()
        period = {
            "all_time": "all",
            "last_year": "recent",
            "year": "recent",
            "last_365_days": "recent",
        }.get(period, period)
        if period not in {"all", "recent"}:
            raise UserError(
                "Choose all or recent (last 365 days).",
                "请选择 all（全部）或 recent（最近365天）。",
            )
        data = await read(f"/players/{steamid}/stats")
        distribution = data.get("most_played_server") or {}
        selected = (
            distribution.get("all_time" if period == "all" else "last_365_days") or {}
        )
        groups = selected.get("entries") or []
        return Result(
            text(ctx, "Most-played servers (all time)", "常玩服务器（全部）")
            if period == "all"
            else text(ctx, "Most-played servers (last 365 days)", "常玩服务器（最近365天）"),
            "\n".join(
                f"{g.get('label', '—')}: {float(g.get('total_seconds', 0)) / 3600:.2f}h"
                for g in groups[:10]
            )
            or "—",
            data={
                "stats": data,
                "preset": period,
                "distribution": selected,
                "steamid": steamid,
            },
        )
    if name == "pw":
        data = await perfect_world(steamid, (request.arguments or ("S20",))[0])
        summary = perfect_world_summary(data)
        result = Result(
            "Perfect World",
            str(data.get("name", "")),
            data={"stats": data, "summary": summary, "steamid": steamid},
        )
        add_fields(
            result,
            data,
            (
                ("pvpScore", "Score", "分数"),
                ("pwRating", "Rating", "Rating"),
                ("kd", "K/D", "K/D"),
                ("adr", "ADR", "ADR"),
                ("winRate", "Win rate", "胜率"),
            ),
            ctx,
        )
        result.fields.append((text(ctx, "Rank", "段位"), summary["rank"]))
        if summary["match_count"] is not None:
            result.fields.append((text(ctx, "Matches", "总场次"), str(summary["match_count"])))
        if summary["ratings"]:
            result.fields.append((
                text(ctx, "Recent 5 rating", "最近5场Rating"),
                f"{summary['ratings_avg']:.2f}",
            ))
        return result
    raise UserError("Unknown command.", "未知指令。")


async def servers(ctx: RequestContext, name: str, request: CommandInput) -> Result:
    key = (
        ctx.conversation_id
        if ctx.platform == "qq"
        else f"discord:{ctx.conversation_id}"
    )
    with Session(engine) as session:
        setting = session.get(GroupServerSetting, key) if ctx.conversation_id else None
        default = setting.server_group if setting else ""
    if name == "group_info":
        return Result(
            text(ctx, "Conversation settings", "群组设置"),
            f"{ctx.conversation_id or '—'}\n{default or '—'}",
            data={"conversation_id": ctx.conversation_id, "default": default},
        )
    identifier = " ".join(request.arguments).strip() or default
    if name == "set_server":
        if not request.arguments or (
            not ctx.conversation_id and len(request.arguments) != 2
        ):
            raise UserError(
                "Use /set_server group in a server.",
                "请在群聊中使用 /set_server 服务器组。",
            )
        if len(request.arguments) == 2:
            target, identifier = request.arguments
            key = target if ctx.platform == "qq" else f"discord:{target}"
    rows = []
    while True:
        data = await read("/servers", offset=len(rows), limit=200)
        page = data.get("data", [])
        rows.extend(page)
        if not page or len(rows) >= data.get("count", len(rows)):
            break
    slug = resolve_server_group_slug(rows, identifier) if identifier else None
    if name == "set_server":
        if not slug:
            raise UserError("Server group not found.", "未找到服务器组。")
        with Session(engine) as session:
            setting = session.get(GroupServerSetting, key) or GroupServerSetting(
                group_id=key, server_group=slug
            )
            setting.server_group = slug
            session.add(setting)
            session.commit()
        return Result(
            text(ctx, "Default server group updated", "默认服务器组已更新"),
            slug,
            data={"conversation_id": key.removeprefix("discord:"), "default": slug},
        )

    result = Result(
        text(ctx, "Live servers", "服务器状态"),
        category="servers",
        data={"servers": rows, "identifier": identifier, "slug": slug},
    )
    if identifier and not slug:
        result.tone = "warning"
    groups = {}
    for row in rows:
        group = row.get("group") or {}
        group_slug = group.get("custom_id")
        live = row.get("live_status") or {}
        if not group_slug or not live.get("is_online"):
            continue
        groups[group_slug] = group.get("name") or group_slug
        if slug == group_slug:
            result.entries.append(row)
            roster = " · ".join(
                str(p.get("name", "")) for p in live.get("players", [])[:15]
            )
            result.fields.append(
                (
                    str(live.get("hostname") or f"{row.get('ip')}:{row.get('port')}"),
                    f"{live.get('map', '—')} · {live.get('player_count', 0)}\n{roster}",
                )
            )
    if slug:
        result.title = groups.get(slug, slug)
        result.links = [
            (
                text(ctx, "Server group", "服务器组"),
                f"{website_base_url()}/servers/group/{quote(slug, safe='')}",
            )
        ]
        result.footer = text(
            ctx, f"{len(result.entries)} online servers", "在线服务器状态"
        )
        if not result.entries:
            result.tone = "warning"
            result.description = text(
                ctx, "No servers are currently online.", "当前没有在线服务器。"
            )
    if not slug:
        result.category = "server_groups"
        result.entries = [
            {
                "slug": key,
                "name": value,
                "servers": sum(
                    1
                    for row in rows
                    if (row.get("group") or {}).get("custom_id") == key
                    and (row.get("live_status") or {}).get("is_online")
                ),
                "players": sum(
                    int((row.get("live_status") or {}).get("player_count") or 0)
                    for row in rows
                    if (row.get("group") or {}).get("custom_id") == key
                    and (row.get("live_status") or {}).get("is_online")
                ),
            }
            for key, value in groups.items()
        ]
        if not groups:
            result.tone = "warning"
        result.description = "\n".join(f"{v} (`{k}`)" for k, v in groups.items()) or "—"
        result.choices = [
            (v, "server", CommandInput(arguments=(k,)))
            for k, v in list(groups.items())[:20]
        ]
    return result


async def reviews(
    ctx: RequestContext,
    name: str,
    request: CommandInput,
    map_data: dict[str, Any],
    steamid: str | None,
) -> Result:
    map_id = map_data["id"]
    map_name = map_data["name"]
    if name == "review":
        # Map summaries cover every player's latest rating, including those
        # outside the small page of recent comments shown by the bot.
        totals = map_data.get("review_summary") or {}
        summary = {
            "overall": (totals.get("overall_avg", 0), totals.get("reviews_count", 0)),
            "visuals": (totals.get("visuals_avg") or 0, totals.get("visuals_count", 0)),
            "gameplay": (totals.get("gameplay_avg") or 0, totals.get("gameplay_count", 0)),
        }
        comment_count = totals.get("comments_count", 0)
        comments = []
        if comment_count:
            page = await read(
                "/maps/reviews", map_id=map_id, limit=5, with_comments_only="true"
            )
            comments = page["data"][:5]
        result = Result(
            map_name,
            data={
                "map": map_data,
                "scope": request.mode,
                "summary": summary,
                "comments": comments,
                "comment_count": comment_count,
            },
        )
        if not summary["overall"][1]:
            result.description = text(ctx, "No reviews yet.", "暂无评价。")
            return result
        result.description = "\n".join(
            f"{aspect.capitalize()} · {average:.1f} ★ ({count})"
            for aspect, (average, count) in summary.items()
            if count
        )
        result.description += f"\nComments · {comment_count}"
        for row in comments:
            content = row["content"]
            result.fields.append(
                (
                    row["player"]["display_name"],
                    f"{content['overall']} ★\n{content['comment']['text']}",
                )
            )
        return result

    # PUT replaces the website row. A newer in-game review must not overwrite
    # fields that the player left unchanged on their website review.
    for source in ("website", "latest"):
        rows = await read(
            "/maps/reviews", map_id=map_id, steamid64=steamid, source=source, limit=1
        )
        if rows["data"]:
            break
    existing = rows["data"][0]["content"] if rows["data"] else {}
    content = dict(existing)
    comment = request.comment
    if name == "rate":
        stars = request.overall
        trailing = list(request.arguments[1:])
        if stars is None and trailing:
            try:
                stars = int(trailing.pop(0))
            except ValueError:
                raise UserError(
                    "The overall rating must be between 1 and 5.",
                    "总体评分必须为 1–5。",
                )
        if stars is None:
            return Result(
                map_name,
                data={
                    "map_name": map_name,
                    "current_rating": existing.get("overall"),
                },
                choices=[
                    (f"{n} ★", "rate", replace(request, overall=n)) for n in range(1, 6)
                ],
            )
        content["overall"] = stars
        if request.gameplay is not None:
            content["gameplay"] = request.gameplay
        if request.visuals is not None:
            content["visuals"] = request.visuals
        if trailing and comment is None:
            comment = " ".join(trailing)
            parts = comment.split(maxsplit=2)
            if len(parts) >= 2 and all(t.lstrip("+-").isdecimal() for t in parts[:2]):
                if any(len(t) != 1 for t in parts[:2]):
                    raise UserError("Ratings must be between 1 and 5.", "评分必须为 1–5。")
                content.update(gameplay=int(parts[0]), visuals=int(parts[1]))
                comment = parts[2] if len(parts) == 3 else None
    else:
        if not existing.get("overall"):
            raise UserError(
                "Rate this map with /rate before adding a comment.",
                "请先使用 /rate 评分，再添加评论。",
            )
        comment = request.comment or " ".join(request.arguments[1:])
        if not comment.strip():
            raise UserError("Please provide a comment.", "请输入评论。")
    if comment and comment.strip():
        content["comment"] = {"text": comment.strip()}
    elif existing.get("comment"):
        content["comment"] = {"text": existing["comment"]["text"]}
    if any(
        not isinstance(v, int) or not 1 <= v <= 5
        for k, v in content.items()
        if k != "comment" and v is not None
    ):
        raise UserError("Ratings must be between 1 and 5.", "评分必须为 1–5。")
    if len((content.get("comment") or {}).get("text", "")) > 1000:
        raise UserError(
            "Comments must be at most 1,000 characters.", "评论最多 1000 个字符。"
        )
    payload = {"map_id": map_id, "content": content, "steamid64": steamid}
    url = f"{BASE}/maps/reviews"
    headers = {"X-QQ-Bot-Key": QQ_BOT_SECRET}
    result = await put_json(url, json_data=payload, headers=headers, timeout=30)
    if isinstance(result, dict):
        detail = result.get("detail")
        messages = result.get("localized_details")
        if isinstance(messages, dict) and isinstance(detail, str):
            zh = messages.get("zh-CN")
            if isinstance(zh, str) and zh:
                raise UserError(detail, zh)
        if detail == "Pending moderation. Your submission is private until approved.":
            raise UserError(detail, "评价正在审核中，通过后将自动发布。")
        if detail == "This text violates the community rules. Please revise it.":
            raise UserError(detail, "评论违反社区规则，请修改后重试。")
    if not isinstance(result, dict) or result.get("detail"):
        raise UserError(
            "Unable to save your review. Check that you have completed this map.",
            "无法保存评价，请确认已完成该地图。",
        )
    return Result(
        text(ctx, "Review saved", "评价已保存"),
        map_name,
        data={"map_name": map_name, "content": content, "saved": True},
    )


def personal_bests(records: list[dict[str, Any]]) -> list[tuple[dict[str, Any], int]]:
    """Newest PB first, retaining completions between improvements."""
    bests = []
    completions = 0
    # The API orders runs and applies category eligibility and millisecond ties.
    for record in records:
        if record["is_pb"]:
            bests.append((record, completions))
            completions = 0
        else:
            completions += 1
    return list(reversed(bests))


async def perfect_world(steamid: str, season: str) -> dict[str, Any]:
    season = season.upper() if season.upper().startswith("S") else "S20"
    unavailable = UserError(
        "Perfect World statistics are unavailable. Please try again later.",
        "暂时无法获取完美平台数据，请稍后重试。",
        tone="error",
    )
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                "https://api.wmpvp.com/api/v2/csgo/pvpDetailDataStats",
                json={"steamId64": steamid, "csgoSeasonId": season},
                headers={"User-Agent": "okhttp/4.11.0", "t": str(int(time.time()))},
            )
            response.raise_for_status()
            body = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise unavailable from exc
    if not isinstance(body, dict) or body.get("statusCode", 0) != 0:
        raise unavailable
    data = body.get("data")
    if not isinstance(data, dict) or data.get("pvpScore") is None:
        raise unavailable
    history = data.get("historyPwRatings")
    if history is not None and not isinstance(history, list):
        raise unavailable
    values = [data.get(key) for key in ("pvpScore", "winRate", "headShotRatio", "pwRating", "avgWe", "kd", "rws", "adr")]
    for value in [*(v for v in values if v is not None), *(history or [])[:5]]:
        if type(value) not in (int, float) or not math.isfinite(value):
            raise unavailable
    return data


def perfect_world_summary(data: dict[str, Any]) -> dict[str, Any]:
    history = data.get("historyPwRatings")
    ratings = (history or [])[:5]
    score = data["pvpScore"]
    bands = (
        (1000, "D"),
        (1200, "D+"),
        (1400, "C"),
        (1600, "C+"),
        (1800, "B"),
        (2000, "B+"),
        (2200, "A"),
        (2400, "A+"),
    )
    return {
        "score": score,
        "ratings": ratings,
        "match_count": len(history) if history is not None else None,
        "rank": next((label for maximum, label in bands if score <= maximum), "S"),
        "ratings_avg": sum(ratings) / len(ratings) if ratings else None,
    }
