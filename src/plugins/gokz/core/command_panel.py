"""Publish and verify QQ panels from the shared command catalog."""

from __future__ import annotations

import json
from typing import Any

from nonebot import logger
from nonebot.adapters.qq import Bot
from nonebot.drivers import Request

from ..application.catalog import COMMANDS

PANEL_REMARK_PREFIX = "gokz-qqbot commands"
PANEL_ITEM_LIMIT = 20
PANEL_SCOPES = ("c2c", "group")
PANEL_EXCLUDED_COMMANDS = {
    "test", "markdown_test", "group_info",
    "api", "comment", "pw", "feedback",
}
PANEL_FEATURED_COMMANDS = ("daily", "ccf", "activity")
COMMAND_DESCRIPTIONS = {spec.name: spec.zh for spec in COMMANDS}


def _prioritize_commands(commands: list[tuple[str, str, bool]]) -> list[tuple[str, str, bool]]:
    featured = [item for item in commands if item[0].removeprefix("/") in PANEL_FEATURED_COMMANDS]
    return featured + [item for item in commands if item not in featured]


def collect_commands() -> list[tuple[str, str, bool]]:
    """Prefer primary names; aliases stay available without consuming panel slots."""
    commands = _prioritize_commands([
        (f"/{spec.name}", spec.zh, False)
        for spec in COMMANDS
        if not spec.admin and spec.name not in PANEL_EXCLUDED_COMMANDS
    ])
    for name, description, _ in commands:
        if len(name) > 14 or not 0 < len(description) <= 30:
            raise ValueError(f"Command panel metadata exceeds QQ limits: {name}")
    if len(commands) > PANEL_ITEM_LIMIT:
        raise ValueError(
            f"QQ panel has {len(commands)} commands but only {PANEL_ITEM_LIMIT} slots; "
            "review PANEL_EXCLUDED_COMMANDS instead of silently dropping commands"
        )
    return commands


async def _request(bot: Bot, method: str, path: str, **kwargs: Any) -> Any:
    request = Request(
        method,
        bot.adapter.get_api_base().joinpath(path),
        headers=await bot.get_authorization_header(),
        **kwargs,
    )
    response = await bot.adapter.request(request)
    if not 200 <= response.status_code < 300:
        detail = response.content.decode("utf-8", errors="replace") if isinstance(response.content, bytes) else response.content
        raise RuntimeError(f"QQ API {method} {path} failed: HTTP {response.status_code}: {detail}")
    return json.loads(response.content) if response.content else {}


def _panel_payload(items: list[tuple[str, str, bool]], index: int) -> dict[str, Any]:
    return {
        "items": [
            {"type": "command", "name": name, "desc": description, "only_admin": only_admin}
            for name, description, only_admin in items
        ],
        "remark": f"{PANEL_REMARK_PREFIX} {index}",
    }


async def sync_command_panels(bot: Bot) -> None:
    commands = collect_commands()
    if not commands:
        raise RuntimeError("No public GOKZ commands found for the QQ panel")
    expected = [(name.removeprefix("/"), description, admin) for name, description, admin in commands]
    for scope in PANEL_SCOPES:
        existing = await _request(bot, "GET", "v2/panels", params={"scope": scope, "limit": 50})
        records = existing.get("records", [])
        panels_by_remark = {
            record.get("panel", {}).get("remark"): record
            for record in records
            if (record.get("panel", {}).get("remark") or "").startswith(PANEL_REMARK_PREFIX)
        }
        panel = _panel_payload(commands, 1)
        for remark, record in panels_by_remark.items():
            if remark == panel["remark"]:
                continue
            try:
                await _request(bot, "DELETE", f"v2/panels/{record['panel_id']}")
            except RuntimeError as error:
                if "40030006" not in str(error):
                    raise

        previous = panels_by_remark.get(panel["remark"])
        if previous:
            panel["version"] = previous.get("version")
            try:
                await _request(bot, "PUT", f"v2/panels/{previous['panel_id']}", json={"panel": panel})
            except RuntimeError as error:
                if "40030006" not in str(error):
                    raise
                previous = None
                logger.warning("QQ {} panel no longer exists; recreating it", scope)
        if not previous:
            panel.pop("version", None)
            await _request(bot, "POST", "v2/panels", json={"scope": scope, "target_type": "all", "panel": panel})

        # QQ may display its legacy default panel instead of our managed panel.
        for record in records:
            if record.get("panel_id", "").startswith("mp_"):
                legacy = {**record["panel"], "items": panel["items"], "version": record.get("version")}
                await _request(bot, "PUT", f"v2/panels/{record['panel_id']}", json={"panel": legacy})

        saved = await _request(bot, "GET", "v2/panels", params={"scope": scope, "limit": 50})
        published = [
            record for record in saved.get("records", [])
            if record.get("panel", {}).get("remark") == panel["remark"]
            or record.get("panel_id", "").startswith("mp_")
        ]
        if not any(record["panel"].get("remark") == panel["remark"] for record in published):
            raise RuntimeError(f"QQ {scope} command panel was not published")
        for record in published:
            actual = [(item.get("name", "").removeprefix("/"), item.get("desc", ""), bool(item.get("only_admin"))) for item in record["panel"].get("items", [])]
            if actual != expected:
                raise RuntimeError(f"QQ {scope} panel {record['panel_id']} does not match the command catalog")
        logger.info("Verified {} commands across {} QQ {} panels", len(commands), len(published), scope)
