import hashlib
import hmac
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
TEMP = tempfile.TemporaryDirectory()
os.environ["BOT_DATABASE_PATH"] = str(Path(TEMP.name) / "bot.sqlite3")
import nonebot

nonebot.init(_env_file=None, driver="~httpx+~websockets", log_level="WARNING")
assert nonebot.load_plugin("src.plugins.gokz")
assert any(p.name == "unified" for p in nonebot.get_loaded_plugins())

from nonebot.adapters.discord.api import MessageFlag
from nonebot.adapters.discord.commands.storage import _application_command_storage
from src.plugins.gokz.application import service
from src.plugins.gokz.application.catalog import BY_NAME, COMMANDS
from src.plugins.gokz.application.commands import (
    definition,
    discord_request,
    request_from_result,
)
from src.plugins.gokz.application.context import RequestContext
from src.plugins.gokz.application.models import CommandInput, Result, UserError
from src.plugins.gokz.presentation import discord, qq


class ApplicationTests(unittest.IsolatedAsyncioTestCase):
    def request(self, name, raw):
        parsed = definition(BY_NAME[name]).parse(raw)
        self.assertTrue(parsed.matched, str(parsed.error_info))
        return request_from_result(parsed, name)

    def test_slash_options_are_lossless(self):
        options = [
            SimpleNamespace(name=k, value=v)
            for k, v in {
                "map": "cakewalk",
                "mode": "VNL",
                "user": "123",
                "comment": "great map -m is part of this comment",
            }.items()
        ]
        request = discord_request(BY_NAME["comment"], options)
        self.assertEqual(request.arguments, ("cakewalk",))
        self.assertEqual(request.comment, "great map -m is part of this comment")
        self.assertEqual(request.mode, "VNL")
        self.assertEqual(request.user, "123")
        rated = discord_request(
            BY_NAME["rate"],
            [
                SimpleNamespace(name=k, value=v)
                for k, v in {
                    "map": "cakewalk",
                    "overall": 5,
                    "comment": '-m "literal comment"',
                }.items()
            ],
        )
        self.assertEqual(rated.arguments, ("cakewalk",))
        self.assertEqual(rated.overall, 5)
        self.assertEqual(rated.comment, '-m "literal comment"')

        self.assertEqual(self.request("pb", "/pb cakewalk skz -u").mode, "skz")
        self.assertTrue(self.request("pb", "/pb cakewalk skz -u").update)

    def test_all_slash_commands_have_english_metadata(self):
        self.assertEqual(len(_application_command_storage), len(COMMANDS))
        for spec in COMMANDS:
            config = _application_command_storage[spec.name]
            self.assertEqual(config.description, spec.en)
            self.assertTrue(config.description.isascii())
        self.assertEqual(_application_command_storage["bind"].options[0].name, "code")

    async def test_shared_code_binds_both_platforms_independently(self):
        secret = "integration-test-secret"
        raw = (12345).to_bytes(4, "big") + (2000000000).to_bytes(4, "big")
        raw += hmac.new(secret.encode(), raw, hashlib.sha256).digest()[:8]
        number = int.from_bytes(raw, "big")
        encoded = ""
        alphabet = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
        while number:
            number, n = divmod(number, 62)
            encoded = alphabet[n] + encoded
        code = "KZTOP" + encoded.zfill(22)
        qqctx = RequestContext("qq", "same-id")
        dcctx = RequestContext("discord", "same-id")
        with (
            patch.object(service, "QQ_BOT_SECRET", secret),
            patch.object(
                service, "read", AsyncMock(return_value={"name": "Test Player"})
            ),
        ):
            for ctx in (qqctx, dcctx):
                result = await service.execute(
                    ctx, "bind", CommandInput(arguments=(code,))
                )
                self.assertTrue(result.private)
                self.assertEqual(await service.binding(ctx), "76561197960278073")
            service.preference(qqctx, "SKZ")
            service.preference(dcctx, "VNL")
            self.assertEqual(service.preference(qqctx), "SKZ")
            self.assertEqual(service.preference(dcctx), "VNL")
            with self.assertRaises(UserError):
                await service.execute(
                    dcctx, "bind", CommandInput(arguments=("KZTOPinvalid",))
                )
        # Discord cannot change which QQ user owns this Steam account.
        self.assertEqual(await service.binding(qqctx), await service.binding(dcctx))

    async def test_pb_uses_same_feature_for_both_platforms(self):
        request = CommandInput(
            arguments=("bkz_cakewalk",), steamid="76561197960278073", mode="KZT"
        )
        record = {
            "time": 61.25,
            "teleports": 2,
            "map_tier": 1,
            "player_name": "A Player",
        }
        with (
            patch.object(service, "get_maps", AsyncMock()),
            patch.object(
                service,
                "read",
                AsyncMock(return_value=[{"id": 1, "name": "bkz_cakewalk"}]),
            ),
            patch.object(
                service, "fetch_personal_best", AsyncMock(return_value=record)
            ) as fetch,
        ):
            for ctx in (RequestContext("qq", "a"), RequestContext("discord", "b")):
                result = await service.execute(ctx, "pb", request)
                self.assertIn("1:01.250", result.fields[0][1])
                self.assertEqual(result.title, "bkz_cakewalk")
            self.assertEqual(fetch.await_count, 4)

    async def test_help_is_english_and_controls_are_author_bound(self):
        result = await service.execute(
            RequestContext("discord", "123"), "help", CommandInput()
        )
        self.assertFalse(any("\u4e00" <= c <= "\u9fff" for c in result.description))
        result.choices = [("KZT", "mode", CommandInput(arguments=("KZT",)))]
        rendered = discord.render(result, "123")
        token = next(reversed(discord.choices))
        self.assertIsNone(discord.resolve_choice("gokz:" + token, "456"))
        self.assertEqual(discord.resolve_choice("gokz:" + token, "123")[0], "mode")
        with patch.object(discord.time, "monotonic", return_value=10**20):
            self.assertIsNone(discord.resolve_choice("gokz:" + token, "123"))
        self.assertIn("embeds", rendered)

    async def test_profile_uses_public_social_link_endpoint(self):
        steam = "76561197960278073"

        async def api(path, **kwargs):
            routes = {
                f"/players/{steam}": {"steamid64": steam, "name": "Test Player"},
                f"/player-social-links/players/{steam}": {
                    "data": [
                        {
                            "platform": "youtube",
                            "verified": True,
                            "url": "https://youtube.com/@test",
                        }
                    ]
                },
                f"/players/{steam}/stats": {},
                f"/leaderboards/players/{steam}": {"rank": 3, "rating": 100},
            }
            if path not in routes:
                raise UserError(
                    "GOKZ.TOP is temporarily unavailable. Please try again.", "API错误"
                )
            return routes[path]

        with patch.object(service, "read", side_effect=api):
            result = await service.execute(
                RequestContext("discord", "a"), "profile", CommandInput(steamid=steam)
            )
        self.assertIn(("youtube", "https://youtube.com/@test"), result.links)
        self.assertEqual(result.title, "Test Player")

    async def test_profile_survives_optional_section_failure(self):
        steam = "76561197960278073"

        async def api(path, **kwargs):
            if path == f"/players/{steam}":
                return {"steamid64": steam, "name": "Test Player"}
            raise UserError("Unavailable", "不可用", tone="error")

        with patch.object(service, "read", side_effect=api):
            result = await service.execute(
                RequestContext("discord", "a"), "profile", CommandInput(steamid=steam)
            )
        self.assertEqual(result.title, "Test Player")
        self.assertEqual(result.tone, "warning")
        self.assertEqual(discord.render(result, "a")["embeds"][0].color, 0xF1C40F)
        from src.plugins.gokz.core.profile import profile_markdown

        data = result.data
        self.assertIn(
            "玩家资料",
            profile_markdown(
                data["player"],
                data["links"],
                stats=data["stats"],
                jumpstats=data["jumpstats"],
                achievements=data["achievements"],
                leaderboard=data["rank"],
            ),
        )

    def test_player_server_layouts_and_relative_pr_dates(self):
        profile = {
            "steamid64": "76561197960278073",
            "name": "Test Player",
            "avatar_hash": "a" * 40,
            "last_played_at": "2026-01-01T00:00:00Z",
        }
        rank = {
            "rank": 12,
            "rating": 1234.56,
            "rating_easy": 1200,
            "rating_hard": 1300,
            "points": 4000,
            "unique_map_finishes": 42,
        }
        result = Result(
            "Test Player",
            category="rank",
            entries=[{"player": profile, "rank": rank, "scope": "OVR"}],
        )
        embed = discord.render(result, "a")["embeds"][0]
        self.assertEqual(embed.author.name, "Test Player")
        self.assertIn("avatars.steamstatic.com", embed.thumbnail.url)
        self.assertIn("#12", embed.description)
        self.assertIn("1,234.56", embed.fields[0].value)
        server = {
            "ip": "127.0.0.1",
            "port": 27015,
            "region": "DE",
            "map_tier": 3,
            "live_status": {
                "hostname": "Test Server",
                "map": "bkz_cakewalk",
                "player_count": 2,
                "max_players": 16,
                "players": [{"name": "Player"}],
            },
        }
        embed = discord.render(
            Result("Servers", category="servers", entries=[server]), "a"
        )["embeds"][0]
        self.assertIn("connect 127.0.0.1:27015", embed.fields[0].value)
        self.assertIn("2/16", embed.fields[0].value)
        record = {"kind": "PR", "time": 60, "created_on": "2026-01-01T00:00:00Z"}
        embed = discord.render(
            Result("Map", category="records", entries=[record]), "a"
        )["embeds"][0]
        self.assertTrue(
            next(f.value for f in embed.fields if f.name == "Date").endswith(":R>")
        )
        self.assertNotEqual(
            discord.render(Result("Warning", tone="warning"), "a")["embeds"][0].color,
            discord.render(Result("Error", tone="error"), "a")["embeds"][0].color,
        )

    async def test_stale_commands_only_removed_after_global_sync(self):
        from src.plugins.gokz.presentation.discord_commands import (
            remove_stale_guild_commands,
        )

        legacy = SimpleNamespace(id="1", name="ban", type=1)
        unrelated = SimpleNamespace(id="2", name="custom", type=1)
        context_menu = SimpleNamespace(id="3", name="ban", type=3)
        bot = SimpleNamespace(
            application_id="app",
            bot_info=SimpleNamespace(application_commands={"*": ["*"]}),
            get_global_application_commands=AsyncMock(
                return_value=[SimpleNamespace(name=s.name) for s in COMMANDS]
            ),
            get_current_user_guilds=AsyncMock(
                return_value=[SimpleNamespace(id="guild")]
            ),
            get_guild_application_commands=AsyncMock(
                return_value=[legacy, unrelated, context_menu]
            ),
            delete_guild_application_command=AsyncMock(),
        )
        self.assertEqual(await remove_stale_guild_commands(bot), 1)
        bot.delete_guild_application_command.assert_awaited_once_with(
            application_id="app", guild_id="guild", command_id="1"
        )
        bot.delete_guild_application_command.reset_mock()
        bot.bot_info.application_commands = {"*": ["test-guild"]}
        self.assertEqual(await remove_stale_guild_commands(bot), 0)
        bot.delete_guild_application_command.assert_not_awaited()

    async def test_status_colours_ban_details_and_record_images(self):
        from src.plugins.gokz.api.global_status import GlobalAPIStatus

        ctx = RequestContext("discord", "123")
        for available, colour in ((True, 0x2ECC71), (False, 0xE74C3C)):
            with patch.object(
                service,
                "check_global_api",
                AsyncMock(return_value=GlobalAPIStatus(available, 123)),
            ):
                result = await service.execute(ctx, "api", CommandInput())
                self.assertEqual(
                    discord.render(result, "123")["embeds"][0].color, colour
                )
        ban = {
            "ban_type": "bhop_hack",
            "notes": "Repeated automated jumps",
            "server_id": 7,
            "created_at": "2026-01-01T00:00:00Z",
            "expires_at": None,
            "player": {"display_name": "Test Player"},
        }
        with (
            patch.object(
                service, "player", AsyncMock(return_value="76561197960278073")
            ),
            patch.object(service, "fetch_personal_bans", AsyncMock(return_value=[ban])),
        ):
            result = await service.execute(ctx, "ban", CommandInput())
        embed = discord.render(result, "123")["embeds"][0]
        self.assertIn("Bhop Hack", embed.fields[0].name)
        self.assertIn("Repeated automated jumps", embed.fields[0].value)
        self.assertIn("Never", embed.fields[0].value)
        self.assertIn("<t:", embed.fields[0].value)
        self.assertEqual(embed.color, 0xE74C3C)
        record = {
            "time": 61.25,
            "teleports": 2,
            "map_tier": 3,
            "map_name": "bkz_cakewalk",
            "mode": "KZT",
            "player_name": "Test Player",
            "created_on": "2026-01-01T00:00:00Z",
        }
        for kind in ("PR", "NUB", "PRO"):
            result = service.record_result(ctx, "bkz_cakewalk", [(kind, record)], "KZT")
            embed = discord.render(result, "123")["embeds"][0]
            self.assertIn("/maps/images/bkz_cakewalk.webp", embed.image.url)
            self.assertTrue(any(f.inline for f in embed.fields))
            self.assertIn("**1:01.250**", embed.fields[0].value)

    async def test_public_result_survives_deferred_response_aliasing(self):
        # Discord treats the first followup after a deferred ACK as an edit
        # of @original, unless the original response was completed explicitly.
        messages = {}
        pending = [False]

        async def acknowledge(**kwargs):
            pending[0] = True
            messages["original"] = {
                "private": bool(kwargs["response"].data.flags & MessageFlag.EPHEMERAL)
            }

        async def edit_original(**payload):
            pending[0] = False
            messages["original"] = {
                "private": messages["original"]["private"],
                **payload,
            }

        async def followup(**payload):
            key = "original" if pending[0] else "followup"
            messages[key] = {"private": pending[0], **payload}
            pending[0] = False

        async def delete_original(**kwargs):
            messages.pop("original", None)

        bot = SimpleNamespace(
            create_interaction_response=AsyncMock(side_effect=acknowledge),
            edit_origin_interaction_response=AsyncMock(side_effect=edit_original),
            create_followup_message=AsyncMock(side_effect=followup),
            delete_origin_interaction_response=AsyncMock(side_effect=delete_original),
        )
        event = SimpleNamespace(
            id="1", token="fake", application_id="2", get_user_id=lambda: "123"
        )
        await discord.defer(bot, event)
        await discord.deliver(bot, event, Result("Records", "Keep this result"))
        public = [m for m in messages.values() if not m["private"] and m.get("embeds")]
        self.assertEqual(
            len(public), 1, "The deferred-response cleanup deleted the actual result"
        )
        self.assertEqual(public[0]["embeds"][0].title, "Records")
        bot.delete_origin_interaction_response.assert_not_awaited()

    async def test_private_ack_and_public_result(self):
        bot = SimpleNamespace(
            create_interaction_response=AsyncMock(),
            create_followup_message=AsyncMock(),
            delete_origin_interaction_response=AsyncMock(),
            edit_origin_interaction_response=AsyncMock(),
        )
        event = SimpleNamespace(
            id="1", token="token", application_id="2", get_user_id=lambda: "123"
        )
        await discord.defer(bot, event)
        ack = bot.create_interaction_response.call_args.kwargs["response"]
        self.assertEqual(ack.data.flags, MessageFlag(0))
        await discord.deliver(bot, event, Result("Records", "Public result"))
        bot.create_followup_message.assert_not_awaited()
        bot.delete_origin_interaction_response.assert_not_awaited()
        await discord.defer(bot, event, private=True)
        ack = bot.create_interaction_response.call_args.kwargs["response"]
        self.assertEqual(ack.data.flags, MessageFlag.EPHEMERAL)
        await discord.deliver(
            bot, event, Result("Binding", "Private result", private=True)
        )
        self.assertEqual(bot.edit_origin_interaction_response.await_count, 2)

    async def test_discord_event_routes_through_nonebot(self):
        from nonebot.adapters.discord import Adapter, Bot
        from nonebot.adapters.discord.config import BotInfo
        from nonebot.adapters.discord.event import ApplicationCommandInteractionEvent
        from nonebot.message import handle_event

        try:
            adapter = nonebot.get_adapter(Adapter)
        except (KeyError, ValueError):
            nonebot.get_driver().register_adapter(Adapter)
            adapter = nonebot.get_adapter(Adapter)
        event = ApplicationCommandInteractionEvent.model_validate(
            {
                "id": "100",
                "application_id": "1450135161294422291",
                "type": 2,
                "data": {"id": "101", "name": "help", "type": 1},
                "channel_id": "102",
                "user": {
                    "id": "103",
                    "username": "tester",
                    "discriminator": "0",
                    "avatar": None,
                },
                "token": "private-interaction-token",
                "version": 1,
                "locale": "en-US",
                "app_permissions": "0",
                "entitlements": [],
                "authorizing_integration_owners": {},
                "context": 1,
                "attachment_size_limit": 10485760,
            }
        )
        bot = Bot(adapter, "1450135161294422291", BotInfo(token="fake"))
        records = []
        self.addCleanup(nonebot.logger.remove, nonebot.logger.add(records.append))
        with (
            patch.object(
                Bot, "create_interaction_response", AsyncMock(), create=True
            ) as ack,
            patch.object(
                Bot, "create_followup_message", AsyncMock(), create=True
            ) as send,
            patch.object(
                Bot, "delete_origin_interaction_response", AsyncMock(), create=True
            ) as delete,
            patch.object(
                Bot, "edit_origin_interaction_response", AsyncMock(), create=True
            ) as edit,
        ):
            await handle_event(bot, event)
            self.assertIn("ApplicationCommandInteractionEvent", "".join(records))
            self.assertNotIn(event.token, "".join(records))
            ack.assert_awaited_once()
            send.assert_not_awaited()
            edit.assert_awaited_once()
            delete.assert_not_awaited()

    async def test_qq_event_routes_through_nonebot(self):
        from nonebot.adapters.qq import Bot
        from src.qq_adapter import QQAdapter as Adapter
        from nonebot.adapters.qq.config import BotInfo
        from nonebot.adapters.qq.event import C2CMessageCreateEvent
        from nonebot.message import handle_event

        try:
            adapter = nonebot.get_adapter(Adapter)
        except (KeyError, ValueError):
            nonebot.get_driver().register_adapter(Adapter)
            adapter = nonebot.get_adapter(Adapter)
        event = C2CMessageCreateEvent.model_validate(
            {
                "id": "q100",
                "content": "/help",
                "timestamp": "2026-10-30T10:00:00Z",
                "author": {"id": "qq-user", "user_openid": "qq-user"},
            }
        )
        bot = Bot(adapter, "123", BotInfo(id="123", token="fake", secret="fake"))
        with patch.object(Bot, "send", AsyncMock()) as send:
            await handle_event(bot, event)
            send.assert_awaited_once()
            message = (
                send.call_args.args[1]
                if len(send.call_args.args) > 1
                else send.call_args.kwargs["message"]
            )
            from nonebot.adapters.qq import Message

            self.assertTrue(
                any(segment.type == "file_image" for segment in Message(message)),
                "QQ /help must retain its original help image, not generic Markdown",
            )
            code = "KZTOP" + "B" * 22
            records = []
            self.addCleanup(nonebot.logger.remove, nonebot.logger.add(records.append))
            bind = C2CMessageCreateEvent.model_validate(
                {**event.model_dump(exclude={"message"}), "content": f"/bind {code}"}
            )
            await handle_event(bot, bind)
            self.assertIn("/bind [redacted]", "".join(records))
            self.assertNotIn(code, "".join(records))
            self.assertIn(code, bind.content)

    async def test_qq_group_command_requires_a_complete_name(self):
        from nonebot.adapters.qq import Bot
        from nonebot.adapters.qq.config import BotInfo
        from nonebot.adapters.qq.event import GroupMessageCreateEvent
        from src.qq_adapter import QQAdapter

        if QQAdapter.get_name() not in nonebot.get_adapters():
            nonebot.get_driver().register_adapter(QQAdapter)
        bot = Bot(nonebot.get_adapter(QQAdapter), "123", BotInfo(id="123", secret="fake"))
        for text, arguments in (
            ("/sign", None),
            ("/serveraxekz", None),
            ("/s", ()),
            ("/s  axekz", ("axekz",)),
            ("/server axekz", ("axekz",)),
        ):
            with (
                self.subTest(text=text),
                patch.object(service, "execute", AsyncMock(return_value=Result(
                    "Servers", data={"servers": [], "identifier": None}
                ))) as execute,
                patch.object(Bot, "send", AsyncMock()) as send,
            ):
                event = GroupMessageCreateEvent.model_validate({
                    "id": f"group-command-{text}",
                    "content": text,
                    "timestamp": "2026-10-30T10:00:00Z",
                    "group_id": "test-group",
                    "group_openid": "test-group",
                    "author": {"id": "qq-user", "member_openid": "qq-user", "member_role": "member", "bot": False},
                })
                await bot.handle_event(event)
                if arguments is None:
                    execute.assert_not_awaited()
                    send.assert_not_awaited()
                else:
                    execute.assert_awaited_once()
                    self.assertEqual(execute.await_args.args[1], "server")
                    self.assertEqual(execute.await_args.args[2].arguments, arguments)
                    send.assert_awaited_once()

    async def test_only_qq_bot_superusers_can_toggle_the_current_groups_voice(self):
        from nonebot.adapters.qq import Bot
        from nonebot.adapters.qq.config import BotInfo
        from nonebot.adapters.qq.event import GroupMessageCreateEvent
        from src.plugins.gokz.core.pr_compliment import compliments_enabled
        from src.qq_adapter import QQAdapter

        if QQAdapter.get_name() not in nonebot.get_adapters():
            nonebot.get_driver().register_adapter(QQAdapter)
        bot = Bot(nonebot.get_adapter(QQAdapter), "123", BotInfo(id="123", secret="fake"))
        with patch.object(nonebot.get_driver().config, "superusers", {"qq:root"}):
            for user, toggle, enabled in (
                ("member", "on", False), ("root", "on", True),
                ("root", "invalid", True), ("root", "off", False),
            ):
                event = GroupMessageCreateEvent.model_validate({
                    "id": f"{user}-{toggle}", "content": f"/compliment {toggle}",
                    "timestamp": "2026-10-30T10:00:00Z",
                    "group_id": "voice-group", "group_openid": "voice-group",
                    "author": {"id": user, "member_openid": user, "member_role": "admin", "bot": False},
                })
                with patch.object(Bot, "send", AsyncMock()) as send:
                    await bot.handle_event(event)
                    self.assertEqual(send.await_count, int(user == "root"))
                self.assertEqual(compliments_enabled("voice-group"), enabled)
                self.assertFalse(compliments_enabled("another-group"))

    async def test_qq_record_event_uses_shared_executor_once(self):
        from nonebot.adapters.qq import Bot
        from src.qq_adapter import QQAdapter as Adapter
        from nonebot.adapters.qq.config import BotInfo
        from nonebot.adapters.qq.event import C2CMessageCreateEvent
        from nonebot.adapters.qq.models import Dispatch
        from nonebot.adapters.qq.models.guild import User as QQUser
        from nonebot.message import handle_event
        from nonebot_plugin_alconna.uniseg.functions import get_message_id
        from sqlmodel import Session
        from src.plugins.gokz.db.models import User

        if Adapter.get_name() not in nonebot.get_adapters():
            nonebot.get_driver().register_adapter(Adapter)
        adapter = nonebot.get_adapter(Adapter)
        with Session(service.engine) as session:
            session.add(
                User(
                    qid="shared-qq",
                    name="Player",
                    steamid="76561197960278073",
                    mode="KZT",
                )
            )
            session.commit()
        event = C2CMessageCreateEvent.model_validate(
            {
                "id": "q-record",
                "content": "/pb bkz_cakewalk",
                "timestamp": "2026-10-30T10:00:00Z",
                "author": {"id": "shared-qq", "user_openid": "shared-qq"},
            }
        )
        bot = Bot(adapter, "123", BotInfo(id="123", token="fake", secret="fake"))
        result = Result(
            "bkz_cakewalk",
            data={"map_name": "bkz_cakewalk", "records": {"NUB": None, "PRO": None},
                  "target_player": {"player_name": "Player", "steam_id": "76561197960278073"}},
        )
        with (
            patch.object(service, "execute", AsyncMock(return_value=result)) as execute,
            patch.object(Bot, "send", AsyncMock()) as send,
        ):
            await handle_event(bot, event)
            execute.assert_awaited_once()
            self.assertEqual(execute.call_args.args[0].platform, "qq")
            self.assertEqual(execute.call_args.args[1], "pb")
            send.assert_awaited_once()
            title = send.call_args.args[1][0].data["markdown"].content.splitlines()[0]
            self.assertEqual(title, r"# [Player](https://gokz.top/profile/76561197960278073) on [bkz\_cakewalk](https://gokz.top/maps/bkz_cakewalk/maptop)  · T3  ")
        event = C2CMessageCreateEvent.model_validate(
            {
                "id": "q-card",
                "content": "/kz",
                "timestamp": "2026-10-30T10:00:00Z",
                "author": {"id": "shared-qq", "user_openid": "shared-qq"},
            }
        )
        card_file = Path(TEMP.name) / "player-card.png"
        card_file.write_bytes(b"player card image")
        with (
            patch.object(
                service,
                "read",
                AsyncMock(return_value={"steamid64": "76561197960278073"}),
            ),
            patch.object(service, "website_base_url", return_value="https://gokz.top"),
            patch.object(
                service,
                "player_card_screenshot_async",
                AsyncMock(return_value=str(card_file)),
            ) as render,
            patch.object(Bot, "send", AsyncMock()) as send,
        ):
            await handle_event(bot, event)
            send.assert_awaited_once()
            self.assertEqual(send.call_args.args[1].type, "file_image")

            send.reset_mock()
            render.side_effect = RuntimeError("capture failed")
            await handle_event(bot, event)
            send.assert_awaited_once()
            self.assertEqual(
                send.call_args.kwargs["message"],
                "玩家卡片生成失败，可直接查看资料：\nhttps://gokz.top/profile/76561197960278073",
            )

            send.reset_mock()
            render.side_effect = None
            render.return_value = str(Path(TEMP.name) / "missing-player-card.png")
            await handle_event(bot, event)
            send.assert_awaited_once_with(event, "图片生成失败，请稍后重试。")

        bot.self_info = QQUser(id="123", username="test-bot", bot=True)
        for kind, author_fields, extra in (
            ("GROUP_MESSAGE_CREATE", {}, {}),
            ("GROUP_AT_MESSAGE_CREATE", {"member_role": "admin"}, {"msg_elements": [{"content": "quoted text"}]}),
        ):
            with (
                self.subTest(kind=kind),
                patch.object(service, "execute", AsyncMock(return_value=Result("Player", file=card_file))),
                patch.object(Bot, "send_to_group", AsyncMock()) as send_group,
            ):
                payload = Dispatch.model_validate({
                    "op": 0, "t": kind, "s": 1,
                    "d": {
                        "id": f"card-{kind}",
                        "content": " /kz",
                        "timestamp": "2026-10-30T10:00:00Z",
                        "group_id": "test-group",
                        "group_openid": "test-group",
                        "author": {"id": "shared-qq", "member_openid": "shared-qq", "bot": False, **author_fields},
                        **extra,
                    },
                })
                group_event = adapter.payload_to_event(payload)
                self.assertEqual(group_event.author.member_role, author_fields.get("member_role", "member"))
                await bot.handle_event(group_event)
                send_group.assert_awaited_once()
                reply = send_group.call_args.kwargs
                self.assertEqual(reply["group_openid"], "test-group")
                self.assertEqual(reply["msg_id"], f"card-{kind}")
                self.assertEqual(reply["message"].type, "file_image")
                self.assertEqual(get_message_id(group_event, bot), reply["msg_id"])

    async def test_review_writes_use_same_rules_and_bound_actor_on_both_platforms(self):
        steam = "76561197960278073"

        async def api(path, **kwargs):
            if path == "/maps":
                return [{"id": "map-id", "name": "bkz_cakewalk"}]
            if path == "/maps/reviews":
                return {
                    "data": [
                        {
                            "content": {
                                "overall": 4,
                                "visuals": 3,
                                "comment": {"text": "old", "language": "en"},
                            }
                        }
                    ]
                }
            raise AssertionError(path)

        with (
            patch.object(service, "get_maps", AsyncMock()),
            patch.object(
                service, "resolve_map_name", return_value=("bkz_cakewalk", [])
            ),
            patch.object(service, "read", side_effect=api),
            patch.object(service, "binding", AsyncMock(return_value=steam)),
            patch.object(service, "QQ_BOT_SECRET", "test-secret"),
            patch.object(service, "put_json", AsyncMock(return_value={})) as write,
        ):
            for platform in ("qq", "discord"):
                ctx = RequestContext(platform, "actor")
                for name in ("rate", "comment"):
                    result = await service.execute(
                        ctx,
                        name,
                        CommandInput(
                            arguments=("cakewalk",),
                            overall=5,
                            comment="a multiword comment -m literal",
                            steamid="76561198000000000",
                        ),
                    )
                    payload = write.call_args.kwargs["json_data"]
                    self.assertEqual(payload["steamid64"], steam)
                    self.assertEqual(
                        payload["content"]["comment"]["text"],
                        "a multiword comment -m literal",
                    )
                    self.assertTrue(result.data["saved"])
                    if name == "comment":
                        self.assertEqual(payload["content"]["overall"], 4)
                        self.assertEqual(
                            payload["content"]["comment"]["language"], "en"
                        )
                count = write.await_count
                for request in (
                    CommandInput(arguments=("cakewalk",), overall=6),
                    CommandInput(
                        arguments=("cakewalk",), overall=4, comment="x" * 1001
                    ),
                ):
                    with self.assertRaises(UserError):
                        await service.execute(ctx, "rate", request)
                self.assertEqual(write.await_count, count)

                for detail in (
                    "Pending moderation. Your submission is private until approved.",
                    "This text violates the community rules. Please revise it.",
                ):
                    write.return_value = {"detail": detail}
                    with self.assertRaises(UserError) as error:
                        await service.execute(
                            ctx, "comment", CommandInput(arguments=("cakewalk",), comment="test")
                        )
                    self.assertEqual(error.exception.en, detail)
                write.return_value = {
                    "detail": "Remove the sexually explicit text art.",
                    "reason_code": "sexual_text_art",
                    "localized_details": {
                        "en": "Remove the sexually explicit text art.",
                        "zh-CN": "请删除色情字符画。",
                    },
                }
                with self.assertRaises(UserError) as error:
                    await service.execute(
                        ctx, "comment", CommandInput(arguments=("cakewalk",), comment="test")
                    )
                self.assertEqual(error.exception.en, "Remove the sexually explicit text art.")
                self.assertEqual(error.exception.zh, "请删除色情字符画。")
                write.return_value = {}

    async def test_missing_server_distribution_is_supported_on_both_platforms(self):
        with patch.object(
            service, "read", AsyncMock(return_value={"most_played_server": None})
        ):
            for platform in ("qq", "discord"):
                result = await service.execute(
                    RequestContext(platform, "actor"),
                    "ccf",
                    CommandInput(steamid="76561197960278073"),
                )
                self.assertEqual(result.description, "—")
                self.assertIsNone(result.data["stats"]["most_played_server"])

    async def test_ccf_selects_actual_period_on_both_platforms(self):
        all_time = {"entries": [{"label": "All server", "total_seconds": 7200}]}
        recent = {"entries": [{"label": "Recent server", "total_seconds": 3600}]}
        with patch.object(service, "read", AsyncMock(return_value={
            "most_played_server": {"all_time": all_time, "last_365_days": recent},
        })) as read:
            for platform in ("qq", "discord"):
                for argument in ((), ("all",), ("all_time",), ("recent",), ("last_year",), ("year",), ("last_365_days",)):
                    result = await service.execute(
                        RequestContext(platform, "actor"), "ccf",
                        CommandInput(steamid="76561197960278073", arguments=argument),
                    )
                    expected = all_time if not argument or argument[0] in {"all", "all_time"} else recent
                    self.assertEqual(result.data["distribution"], expected)
                    self.assertIn(expected["entries"][0]["label"], result.description)
                for argument in ("pb", "100h", "unknown"):
                    count = read.await_count
                    with self.assertRaises(UserError):
                        await service.execute(
                            RequestContext(platform, "actor"), "ccf",
                            CommandInput(steamid="76561197960278073", arguments=(argument,)),
                        )
                    self.assertEqual(read.await_count, count)

    async def test_activity_resolves_player_and_captures_calendar(self):
        from src.plugins.gokz.core.kz import player_card
        from src.plugins.gokz.presentation import activity_card as card

        with tempfile.TemporaryDirectory() as directory, patch.object(card.store, "get_cache_dir", return_value=Path(directory)):
            def capture(url, path, **kwargs):
                self.assertIn("/cards/activity/76561197960278073?lang=", url)
                self.assertEqual(kwargs, {"width": 1200, "test_id": "activity-card", "light_theme": True})
                path.write_bytes(b"calendar")

            with patch.object(player_card, "capture_player_card", side_effect=capture) as render:
                for platform, lang in (("qq", "zh-CN"), ("discord", "en")):
                    result = await service.execute(RequestContext(platform, "actor"), "activity", CommandInput(steamid="76561197960278073"))
                    self.assertEqual(result.data, {"steamid": "76561197960278073", "lang": lang})
                    self.assertEqual(await card.render_activity_card(result.data), b"calendar")
                    self.assertTrue(render.call_args.args[0].endswith(f"lang={lang}"))
                    self.assertEqual(list(Path(directory).iterdir()), [])
                render.side_effect = RuntimeError("Browser failed")
                with self.assertRaises(RuntimeError):
                    await card.render_activity_card(result.data)
                self.assertEqual(list(Path(directory).iterdir()), [])
                render.reset_mock()
                with self.assertRaises(ValueError):
                    await card.render_activity_card({"steamid": "../bad", "lang": "zh-CN"})
                render.assert_not_called()

    async def test_ccf_captures_webpage_and_removes_temporary_files(self):
        from src.plugins.gokz.core.kz import player_card
        from src.plugins.gokz.presentation import server_playtime_card as card

        def capture(url, path, **kwargs):
            self.assertIn("/cards/server-playtime/76561197960278073?period=", url)
            self.assertEqual(kwargs, {"width": 1200, "test_id": "server-playtime-card", "light_theme": True})
            path.write_bytes(b"website-card")

        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(card.store, "get_cache_dir", return_value=Path(directory)),
            patch.object(player_card, "capture_player_card", side_effect=capture) as render,
        ):
            for period in ("all", "recent"):
                self.assertEqual(await card.render_server_playtime_card({
                    "steamid": "76561197960278073", "preset": period,
                }), b"website-card")
                self.assertTrue(render.call_args.args[0].endswith(f"period={period}&lang=zh-CN"))
                self.assertEqual(list(Path(directory).iterdir()), [])
            render.side_effect = RuntimeError("Browser failed")
            with self.assertRaises(RuntimeError):
                await card.render_server_playtime_card({"steamid": "76561197960278073", "preset": "all"})
            self.assertEqual(list(Path(directory).iterdir()), [])
            render.reset_mock()
            with self.assertRaises(ValueError):
                await card.render_server_playtime_card({"steamid": "../invalid", "preset": "all"})
            render.assert_not_called()

    async def test_progress_card_captures_shared_website_view_and_cleans_up(self):
        from src.plugins.gokz.core.kz import player_card
        from src.plugins.gokz.presentation import progress_card
        from urllib.parse import urlsplit, parse_qs

        data = {"steamid": "76561197960278073", "map_id": 123, "map_name": "kz_test & more", "scope": "KZT"}
        def capture(url, path, **kwargs):
            self.assertEqual(kwargs, {"width": 1200, "test_id": "run-history-card", "timezone_id": "Asia/Shanghai"})
            self.assertEqual(parse_qs(urlsplit(url).query)["mapName"], [data["map_name"]])
            self.assertEqual(parse_qs(urlsplit(url).query)["lang"], ["zh-CN"])
            path.write_bytes(b"website-card")

        with tempfile.TemporaryDirectory() as directory, patch.object(
            progress_card.store, "get_cache_dir", return_value=Path(directory)
        ), patch.object(progress_card, "website_base_url", return_value="https://example.test"), patch.object(
            player_card, "capture_player_card", side_effect=capture
        ) as screenshot:
            self.assertEqual(await progress_card.render_progress_card(data), b"website-card")
            self.assertEqual(list(Path(directory).iterdir()), [])
            with self.assertRaises(ValueError):
                await progress_card.render_progress_card({**data, "map_id": "../bad"})
            self.assertEqual(screenshot.call_count, 1)
            screenshot.side_effect = RuntimeError("capture failed")
            with self.assertRaises(RuntimeError):
                await progress_card.render_progress_card(data)
            self.assertEqual(list(Path(directory).iterdir()), [])

    async def test_progress_calculations_are_shared_and_split_teleported_runs(self):
        records = [
            {"time": t, "teleports": tp, "created_on": str(i)}
            for i, (t, tp) in enumerate([(20, 1), (21, 1), (15, 1), (10, 0)])
        ]
        with (
            patch.object(service, "get_maps", AsyncMock()),
            patch.object(
                service, "resolve_map_name", return_value=("bkz_cakewalk", [])
            ),
            patch.object(
                service,
                "read",
                AsyncMock(return_value=[{"id": "map", "name": "bkz_cakewalk"}]),
            ),
            patch.object(
                service, "fetch_run_history", AsyncMock(return_value={"data": records})
            ),
        ):
            results = [
                await service.execute(
                    RequestContext(platform, "actor"),
                    "mp",
                    CommandInput(arguments=("cakewalk",), steamid="76561197960278073"),
                )
                for platform in ("qq", "discord")
            ]
            self.assertEqual(results[0].data, results[1].data)
            self.assertEqual(
                [r["time"] for r, _ in results[0].data["progress"]["NUB"]], [15, 20]
            )
            self.assertEqual(results[0].data["progress"]["NUB"][0][1], 1)
            self.assertEqual(
                [r["time"] for r, _ in results[0].data["progress"]["PRO"]], [10]
            )

    async def test_zz_catalog_feature_without_qq_view_automatically_runs_on_both_platforms(
        self,
    ):
        from nonebot.adapters.qq import Adapter, Bot
        from nonebot.adapters.qq.config import BotInfo
        from nonebot.adapters.qq.event import C2CMessageCreateEvent, GroupMessageCreateEvent
        from nonebot.matcher import matchers
        from nonebot.message import handle_event
        from src.plugins.gokz.application.catalog import CommandSpec
        from src.plugins.gokz.plugins import unified

        before = {m for group in matchers.values() for m in group}
        unified.register(
            CommandSpec("shared_feature_probe", "Test shared feature", "测试共享功能")
        )
        try:
            adapter = nonebot.get_adapter(Adapter)
            event = C2CMessageCreateEvent.model_validate(
                {
                    "id": "q-probe",
                    "content": "/shared_feature_probe",
                    "timestamp": "2026-10-30T10:00:00Z",
                    "author": {"id": "qq-user", "user_openid": "qq-user"},
                }
            )
            bot = Bot(adapter, "123", BotInfo(id="123", token="fake", secret="fake"))
            with (
                patch.object(
                    service,
                    "execute",
                    AsyncMock(return_value=Result("共享结果", "one feature")),
                ) as execute,
                patch.object(Bot, "send", AsyncMock()) as send,
            ):
                group_event = GroupMessageCreateEvent.model_validate({
                    "id": "q-group-probe",
                    "content": "/shared_feature_probe",
                    "timestamp": event.timestamp,
                    "group_id": "test-group",
                    "group_openid": "test-group",
                    "author": {"id": "qq-user", "member_openid": "qq-user", "member_role": "member", "bot": False},
                })
                for incoming in (event, group_event):
                    with self.subTest(qq_event=type(incoming).__name__):
                        execute.reset_mock()
                        send.reset_mock()
                        await bot.handle_event(incoming)
                        execute.assert_awaited_once()
                        self.assertEqual(execute.call_args.args[1], "shared_feature_probe")
                        send.assert_awaited_once()
                        self.assertIn("one feature", str(send.call_args))
            self.assertIn("shared_feature_probe", _application_command_storage)
            from nonebot.adapters.discord import Adapter as DiscordAdapter
            from nonebot.adapters.discord import Bot as DiscordBot
            from nonebot.adapters.discord.config import BotInfo as DiscordInfo
            from nonebot.adapters.discord.event import (
                ApplicationCommandInteractionEvent,
            )

            discord_event = ApplicationCommandInteractionEvent.model_validate(
                {
                    "id": "100",
                    "application_id": "1450135161294422291",
                    "type": 2,
                    "data": {"id": "101", "name": "shared_feature_probe", "type": 1},
                    "channel_id": "102",
                    "user": {
                        "id": "103",
                        "username": "tester",
                        "discriminator": "0",
                        "avatar": None,
                    },
                    "token": "fake",
                    "version": 1,
                    "locale": "en-US",
                    "app_permissions": "0",
                    "entitlements": [],
                    "authorizing_integration_owners": {},
                    "context": 0,
                    "attachment_size_limit": 10485760,
                }
            )
            dc_bot = DiscordBot(
                nonebot.get_adapter(DiscordAdapter),
                "1450135161294422291",
                DiscordInfo(token="fake"),
            )
            with (
                patch.object(
                    service,
                    "execute",
                    AsyncMock(return_value=Result("Shared result", "one feature")),
                ) as execute,
                patch.object(
                    service, "player", AsyncMock(return_value="76561197960278073")
                ),
                patch.object(
                    DiscordBot, "create_interaction_response", AsyncMock(), create=True
                ),
                patch.object(
                    DiscordBot,
                    "edit_origin_interaction_response",
                    AsyncMock(),
                    create=True,
                ) as edit,
            ):
                await handle_event(dc_bot, discord_event)
                execute.assert_awaited_once()
                self.assertEqual(execute.call_args.args[0].platform, "discord")
                self.assertEqual(execute.call_args.args[1], "shared_feature_probe")
                edit.assert_awaited_once()

        finally:
            for group in list(matchers.values()):
                for matcher in list(group):
                    if matcher not in before:
                        matcher.destroy()
            _application_command_storage.pop("shared_feature_probe", None)

    def test_qq_command_panel_uses_catalog_descriptions(self):
        from src.plugins.gokz.core.command_panel import collect_commands

        commands = collect_commands()
        self.assertEqual(commands[0][0], "/daily")
        panel = {name: description for name, description, _ in commands}
        self.assertEqual(panel["/profile"], BY_NAME["profile"].zh)
        self.assertEqual(panel["/pb"], BY_NAME["pb"].zh)
        self.assertEqual(panel["/activity"], BY_NAME["activity"].zh)

    async def test_qq_health_waits_for_successful_panel_sync(self):
        from nonebot.adapters.qq import Bot as QQBot
        from unittest.mock import MagicMock
        from src.plugins.gokz.plugins import unified

        bot = MagicMock(spec=QQBot)
        bot.self_id = "panel-health-test"
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(unified, "HEALTH_PATH", Path(directory) / "health.json"),
            patch.dict(nonebot.get_driver().bots, {bot.self_id: bot}),
            patch.object(unified, "connected_platforms", {}),
            patch.object(unified, "pending_publications", {}),
            patch.object(unified, "sync_command_panels", AsyncMock(side_effect=RuntimeError("panel failed"))) as sync,
        ):
            with self.assertRaisesRegex(RuntimeError, "panel failed"):
                await unified.connected(bot)
            self.assertFalse(unified.HEALTH_PATH.exists())
            self.assertEqual(unified.connected_platforms, {})
            sync.side_effect = None
            await unified.connected(bot)
            self.assertEqual(unified.connected_platforms, {bot.self_id: "qq"})
            self.assertEqual(unified.HEALTH_PATH.read_text(), '["qq"]')

    async def test_old_qq_panel_sync_cannot_restore_health_after_disconnect(self):
        import asyncio
        from unittest.mock import MagicMock
        from nonebot.adapters.qq import Bot as QQBot
        from src.plugins.gokz.plugins import unified

        bot = MagicMock(spec=QQBot)
        bot.self_id = "reconnecting"
        bots = nonebot.get_driver().bots
        loop = asyncio.get_running_loop()
        old, current = loop.create_future(), loop.create_future()
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(unified, "HEALTH_PATH", Path(directory) / "health.json"),
            patch.dict(bots, {bot.self_id: bot}),
            patch.object(unified, "connected_platforms", {"other": "qq"}),
            patch.object(unified, "pending_publications", {}),
            patch.object(unified, "sync_command_panels", MagicMock(side_effect=[old, current])),
        ):
            first = asyncio.create_task(unified.connected(bot))
            await asyncio.sleep(0)
            del bots[bot.self_id]
            await unified.disconnected(bot)
            bots[bot.self_id] = bot
            second = asyncio.create_task(unified.connected(bot))
            await asyncio.sleep(0)
            old.set_result(None)
            await first
            self.assertEqual(unified.HEALTH_PATH.read_text(), '["qq"]')
            current.set_result(None)
            await second
            self.assertEqual(unified.HEALTH_PATH.read_text(), '["qq", "qq"]')

    def test_renderer_limits_and_qq_commands(self):
        result = Result("x" * 400, "x" * 5000, fields=[("y" * 300, "z" * 2000)] * 40)
        payload = discord.render(result, "123")
        embed = payload["embeds"][0]
        self.assertLessEqual(len(embed.fields), 25)
        self.assertLessEqual(
            len(embed.title)
            + len(embed.description)
            + sum(len(f.name) + len(f.value) for f in embed.fields),
            6000,
        )
        self.assertIn(
            "-m VNL",
            qq.command_text("pb", CommandInput(arguments=("cakewalk",), mode="VNL")),
        )

    async def test_admin_commands_restricted(self):
        with self.assertRaises(UserError):
            await service.execute(
                RequestContext("discord", "a"),
                "set_server",
                CommandInput(arguments=("axekz",)),
            )


if __name__ == "__main__":
    unittest.main()
