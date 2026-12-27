import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import healthcheck
from runtime import enabled_platforms


class RuntimeTests(unittest.TestCase):
    def test_adapter_modes(self):
        for names in ("qq", "discord", "qq,discord"):
            config = SimpleNamespace(
                qq_bots=[{}], discord_bots=[{}], bot_platforms=names
            )
            self.assertEqual(enabled_platforms(config), tuple(names.split(",")))

    def test_qq_only_compatibility(self):
        self.assertEqual(
            enabled_platforms(SimpleNamespace(qq_bots=[{}])), ("qq",)
        )

    def test_missing_credentials_and_typo_fail(self):
        for names in ("discord", "q", ""):
            with self.assertRaises(ValueError):
                enabled_platforms(
                    SimpleNamespace(qq_bots=[{}], bot_platforms=names)
                )

    def test_process_environment_configuration(self):
        with patch.dict(
            "os.environ",
            {
                "QQ_BOTS": '[{"id":"123"}]',
                "DISCORD_BOTS": '[{"token":"fake"}]',
                "BOT_PLATFORMS": "qq,discord",
            },
        ):
            self.assertEqual(
                enabled_platforms(SimpleNamespace()), ("qq", "discord")
            )

    def test_no_accounts_fails_startup(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(ValueError):
                enabled_platforms(SimpleNamespace())

    def test_health_requires_every_enabled_account(self):
        config = {
            "QQ_BOTS": '[{"id": "1"}, {"id": "2"}]',
            "DISCORD_BOTS": '[{"token": "fake"}]',
            "BOT_PLATFORMS": " QQ, Discord, qq ",
        }
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(os.environ, config, clear=True),
            patch.object(healthcheck, "HEALTH_PATH", Path(directory) / "health.json"),
        ):
            for value in ('["qq", "discord"]', '{"qq": 2, "discord": 1}', "broken"):
                healthcheck.HEALTH_PATH.write_text(value)
                self.assertFalse(healthcheck.healthy())
            healthcheck.HEALTH_PATH.write_text('["discord", "qq", "qq"]')
            self.assertTrue(healthcheck.healthy())
            os.environ["QQ_BOTS"] = "{}"
            self.assertFalse(healthcheck.healthy())

    def test_startup_clears_old_health_and_stops_on_database_error(self):
        source = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copytree(source / "src", root / "src")
            for name in ("bot.py", "healthcheck.py", "runtime.py", "pyproject.toml"):
                shutil.copy(source / name, root)
            (root / "data").mkdir()
            (root / "data/gokz_maps.json").write_text("[]")
            health = root / "health.json"
            for database, succeeds in (("bot.sqlite3", True), ("data", False)):
                health.write_text('["qq"]')
                process = subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        "import healthcheck, nonebot, pathlib\n"
                        "healthcheck.HEALTH_PATH = pathlib.Path('health.json')\n"
                        "nonebot.run = lambda: print('driver started')\n"
                        "import bot",
                    ],
                    cwd=root,
                    env={
                        "HOME": directory,
                        "DRIVER": "~httpx+~websockets",
                        "QQ_BOTS": '[{"id":"123","secret":"fake"}]',
                        "BOT_DATABASE_PATH": database,
                    },
                    capture_output=True,
                    text=True,
                )
                self.assertFalse(health.exists())
                self.assertEqual(
                    process.returncode == 0, succeeds, process.stdout + process.stderr
                )
                self.assertEqual("driver started" in process.stdout, succeeds)
                if not succeeds:
                    self.assertIn("Unable to load required plugins: src.plugins.gokz", process.stderr)
