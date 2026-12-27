"""Capture the public website server-playtime card for QQ."""

import re
from urllib.parse import urlencode

import nonebot_plugin_localstore as store

from ..core.kz.player_card import render_temporary_card, website_base_url


async def render_server_playtime_card(data: dict) -> bytes:
    steamid, period = str(data["steamid"]), data["preset"]
    if not re.fullmatch(r"\d{17}", steamid) or period not in {"all", "recent"}:
        raise ValueError("Invalid player or period")
    url = f"{website_base_url()}/cards/server-playtime/{steamid}?{urlencode({'period': period, 'lang': 'zh-CN'})}"
    return await render_temporary_card(
        url, store.get_cache_dir("server_playtime_cards"), test_id="server-playtime-card", light_theme=True,
    )
