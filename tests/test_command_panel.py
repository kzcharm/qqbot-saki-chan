import copy
import importlib.util
import sys
from pathlib import Path
import unittest
from unittest.mock import patch

import nonebot

nonebot.init(_env_file=None, log_level="ERROR")
ROOT = Path(__file__).resolve().parents[1]


def load(name, relative):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


catalog = load("panel_test.application.catalog", "src/plugins/gokz/application/catalog.py")
panel = load("panel_test.core.command_panel", "src/plugins/gokz/core/command_panel.py")


class CommandPanelTests(unittest.TestCase):
    def test_catalog_has_clear_descriptions_within_platform_limits(self):
        for spec in catalog.COMMANDS:
            with self.subTest(command=spec.name):
                self.assertTrue(0 < len(spec.zh) <= 30)
                self.assertTrue(0 < len(spec.en) <= 100)
                self.assertLessEqual(len(spec.name) + 1, 14)
                self.assertEqual(panel.COMMAND_DESCRIPTIONS[spec.name], spec.zh)

    def test_panel_includes_featured_primary_commands_and_excludes_secondary_commands(self):
        commands = panel.collect_commands()
        names = [name for name, _, _ in commands]
        self.assertEqual(names[0], "/daily")
        self.assertIn("/activity", names)
        self.assertIn("/ccf", names)
        self.assertEqual(len(names), panel.PANEL_ITEM_LIMIT)
        self.assertNotIn("/group_info", names)
        self.assertNotIn("/set_server", names)
        self.assertNotIn("/compliment", names)
        self.assertNotIn("/活跃", names)
        self.assertNotIn("/pw", names)
        self.assertNotIn("/comment", names)
        self.assertNotIn("/api", names)
        self.assertIn("/rate", names)

    def test_new_catalog_entry_needs_no_matcher_or_description_mapping(self):
        spec = catalog.CommandSpec("new_feature", "Show new feature", "查看新功能")
        with patch.object(panel, "COMMANDS", (spec, *(entry for entry in catalog.COMMANDS if entry.name != "review"))):
            self.assertIn(("/new_feature", spec.zh, False), panel.collect_commands())

    def test_full_panel_cannot_silently_drop_a_new_command(self):
        spec = catalog.CommandSpec("new_feature", "Show new feature", "查看新功能")
        with patch.object(panel, "COMMANDS", (*catalog.COMMANDS, spec)), self.assertRaisesRegex(ValueError, "21 commands.*20 slots"):
            panel.collect_commands()

    def test_invalid_metadata_stops_publication_instead_of_truncating(self):
        spec = catalog.CommandSpec("x" * 14, "Show feature", "查看功能")
        with patch.object(panel, "COMMANDS", (spec,)), self.assertRaises(ValueError):
            panel.collect_commands()

    def test_panel_payload_contains_catalog_descriptions(self):
        payload = panel._panel_payload([("/activity", "生成最近365天活跃日历", False)], 1)
        self.assertEqual(payload["remark"], "gokz-qqbot commands 1")
        self.assertEqual(payload["items"][0]["desc"], "生成最近365天活跃日历")


class PanelSyncTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        old = {"type": "command", "name": "rank", "desc": "Old description", "only_admin": False}
        self.records = {
            "c2c": [
                {"panel_id": "managed", "version": 4, "panel": {"remark": "gokz-qqbot commands 1", "items": [old]}},
                {"panel_id": "mp_legacy", "version": 2, "panel": {"remark": None, "items": [old], "custom": "preserve"}},
                {"panel_id": "old", "version": 1, "panel": {"remark": "gokz-qqbot commands 2", "items": [old]}},
                {"panel_id": "custom", "version": 1, "panel": {"remark": "unrelated panel", "items": [old]}},
            ],
            "group": [],
        }
        self.calls = []

    async def request(self, bot, method, path, **kwargs):
        self.calls.append((method, path))
        if method == "GET":
            return {"records": copy.deepcopy(self.records[kwargs["params"]["scope"]])}
        if method == "POST":
            self.records[kwargs["json"]["scope"]].append({
                "panel_id": "new", "version": 1, "panel": copy.deepcopy(kwargs["json"]["panel"]),
            })
            return {}
        record = next(record for rows in self.records.values() for record in rows if record["panel_id"] == path.split("/")[-1])
        if method == "DELETE":
            for rows in self.records.values():
                if record in rows:
                    rows.remove(record)
            return {}
        self.assertEqual(kwargs["json"]["panel"]["version"], record["version"])
        record["panel"] = copy.deepcopy(kwargs["json"]["panel"])
        record["version"] += 1
        # QQ normalizes the command prefix in its responses.
        for item in record["panel"]["items"]:
            item["name"] = item["name"].removeprefix("/")
        return {}

    async def test_updates_managed_and_legacy_panels_creates_group_and_verifies(self):
        unrelated = copy.deepcopy(self.records["c2c"][-1])
        with patch.object(panel, "_request", side_effect=self.request):
            await panel.sync_command_panels(object())
        self.assertNotIn("old", [record["panel_id"] for record in self.records["c2c"]])
        self.assertEqual(self.records["c2c"][-1], unrelated)
        legacy = next(record for record in self.records["c2c"] if record["panel_id"] == "mp_legacy")
        self.assertEqual(legacy["panel"]["custom"], "preserve")
        names = [item["name"] for item in legacy["panel"]["items"]]
        self.assertIn("activity", names)
        self.assertEqual(len(names), 20)
        self.assertEqual(self.calls.count(("GET", "v2/panels")), 4)

    async def test_ignored_legacy_update_is_detected_by_readback(self):
        async def ignore_legacy(bot, method, path, **kwargs):
            if method == "PUT" and path.endswith("mp_legacy"):
                return {}
            return await self.request(bot, method, path, **kwargs)

        with patch.object(panel, "_request", side_effect=ignore_legacy), self.assertRaisesRegex(RuntimeError, "does not match"):
            await panel.sync_command_panels(object())

    async def test_stale_managed_panel_is_recreated(self):
        async def stale(bot, method, path, **kwargs):
            if method == "PUT" and path.endswith("managed"):
                self.records["c2c"] = [record for record in self.records["c2c"] if record["panel_id"] != "managed"]
                raise RuntimeError("40030006: no longer exists")
            return await self.request(bot, method, path, **kwargs)

        with patch.object(panel, "_request", side_effect=stale):
            await panel.sync_command_panels(object())
        self.assertEqual(self.calls.count(("POST", "v2/panels")), 2)

    async def test_api_failure_is_not_swallowed(self):
        with patch.object(panel, "_request", side_effect=RuntimeError("QQ unavailable")), self.assertRaisesRegex(RuntimeError, "QQ unavailable"):
            await panel.sync_command_panels(object())
