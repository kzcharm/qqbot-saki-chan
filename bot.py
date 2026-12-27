import nonebot
from nonebot.config import Env

from healthcheck import HEALTH_PATH
from runtime import enabled_platforms


HEALTH_PATH.unlink(missing_ok=True)
environment = Env().environment
nonebot.init(
    log_level="INFO",
    _env_file=(".env", f".env.{environment}", f".env.{environment}.local"),
)
driver = nonebot.get_driver()
for platform in enabled_platforms(driver.config):
    if platform == "qq":
        from src.qq_adapter import QQAdapter

        driver.register_adapter(QQAdapter)
    else:
        from nonebot.adapters.discord import Adapter as DiscordAdapter

        driver.register_adapter(DiscordAdapter)
# NoneBot logs plugin import errors and continues with the plugins that loaded.
plugins = {plugin.module_name for plugin in nonebot.load_from_toml("pyproject.toml")}
required = {"src.plugins.gokz", "nonebot_plugin_authrespond", "nonebot_plugin_localstore"}
if missing := required - plugins:
    raise RuntimeError(f"Unable to load required plugins: {', '.join(sorted(missing))}")
nonebot.run()
