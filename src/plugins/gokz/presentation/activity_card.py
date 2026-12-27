"""Capture the website's shared profile activity calendar for QQ."""

import re
from urllib.parse import urlencode

import nonebot_plugin_localstore as store

from ..core.kz.player_card import render_temporary_card, website_base_url


async def render_activity_card(data: dict) -> bytes:
    steamid, lang = str(data["steamid"]), data["lang"]
    if not re.fullmatch(r"\d{17}", steamid) or lang not in {"en", "zh-CN"}:
        raise ValueError("Invalid player or language")
    url = f"{website_base_url()}/cards/activity/{steamid}?{urlencode({'lang': lang})}"
    return await render_temporary_card(
        url, store.get_cache_dir("activity_cards"), test_id="activity-card", light_theme=True,
    )
