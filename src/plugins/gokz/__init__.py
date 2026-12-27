import re
import traceback

import nonebot
from nonebot import logger
from nonebot.log import default_format
from nonebot.plugin import PluginMetadata

nonebot.require("nonebot_plugin_alconna")
nonebot.require("nonebot_plugin_localstore")

from . import config  # noqa: F401 - load the environment before opening the database
from .core.send_retry import patch_qq_send_retry
from .db import models  # noqa: F401 - register tables before initialization
from .db.db import create_db_and_tables

__plugin_meta__ = PluginMetadata(
    name="gokz",
    description="A Plugin for GOKZ",
    usage="",
)

_CREDENTIAL = re.compile(
    r"""KZTOP[A-Za-z0-9]+|(?:interaction_)?token['"]?\s*[:=]\s*['"][^'"]+['"]"""
    r"""|/(?:interactions|webhooks)/\d+/[^/\s'"]+"""
)


def _redact_credentials(record: dict) -> None:
    # NoneBot logs the complete event before any command or preprocessor runs.
    nonebot._log_patcher(record)
    if error := record["exception"]:
        details = "".join(traceback.format_exception(*error))
        if _CREDENTIAL.search(details):
            record["message"] += "\n" + details
            record["exception"] = None
    record["message"] = _CREDENTIAL.sub("[redacted]", record["message"])


logger.configure(patcher=_redact_credentials)
logger.add(
    "error.log", level="ERROR", format=default_format, rotation="1 week", diagnose=False
)
patch_qq_send_retry()

create_db_and_tables()

unified = nonebot.load_plugin("src.plugins.gokz.plugins.unified")
if unified is None:
    raise RuntimeError("Unable to load the unified GOKZ command application")
sub_plugins = {unified}
for module in ("general", "gokz_top", "kzglobal", "api_status", "perfectworld", "feedback"):
    plugin = nonebot.load_plugin(f"src.plugins.gokz.plugins.{module}")
    if plugin is None:
        raise RuntimeError(f"Unable to load preserved QQ handlers: {module}")
    sub_plugins.add(plugin)
