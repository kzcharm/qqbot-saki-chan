import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_binding_code import make_code
TEMP = tempfile.TemporaryDirectory()
os.environ["BOT_DATABASE_PATH"] = str(Path(TEMP.name) / "bot.sqlite3")
os.environ["GOKZ_TOP_API_URL"] = "https://api.example.test/v1/"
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

    async def test_group_binding_codes_are_single_use_across_platforms(self):
        secret = "integration-test-secret"
        qq = RequestContext("qq", "same-id", "group")
        dc = RequestContext("discord", "same-id", "guild")
        other = RequestContext("qq", "other", "group")

        async def bind(ctx, n):
            code = make_code(12346, 2000000000 + n, secret)
            return await service.execute(ctx, "bind", CommandInput(arguments=(code,)))

        with (
            patch.object(service, "QQ_BOT_SECRET", secret),
            patch.object(service, "read", return_value={"name": "Test Player"}) as read,
        ):
            self.assertTrue((await bind(qq, 1)).private)
            for ctx in (qq, dc, other):
                with self.assertRaisesRegex(UserError, "already been used"):
                    await bind(ctx, 1)
            read.assert_awaited_once()
            self.assertEqual(await service.binding(qq), "76561197960278074")
            self.assertIsNone(await service.binding(other))
            self.assertIsNone(await service.binding(dc))
            await bind(dc, 2)
            service.preference(qq, "SKZ")
            service.preference(dc, "VNL")
            self.assertEqual(service.preference(qq), "SKZ")
            self.assertEqual(service.preference(dc), "VNL")
            with self.assertRaises(UserError):
                await service.execute(dc, "bind", CommandInput(arguments=("KZTOPinvalid",)))
            read.return_value = {}
            with self.assertRaises(UserError):
                await bind(other, 3)
            read.return_value = {"name": "Test Player"}
            await bind(other, 3)
            self.assertIsNone(await service.binding(qq))
            self.assertEqual(await service.binding(other), await service.binding(dc))
            dc2 = RequestContext("discord", "new-owner")
            await bind(dc2, 4)
            self.assertIsNone(await service.binding(dc))
            self.assertEqual(service.preference(dc), "VNL")
            self.assertEqual(await service.binding(dc2), await service.binding(other))

    async def test_simultaneous_binding_code_claims_have_one_winner(self):
        barrier = asyncio.Barrier(2)
        async def lookup(path):
            await asyncio.wait_for(barrier.wait(), timeout=3)
            return {"name": "Race"}

        secret = "test-secret"
        request = CommandInput(arguments=(make_code(98765, 2000000000, secret),))
        contexts = [RequestContext("qq", qid, "group") for qid in ("a1", "a2")]
        with patch.object(service, "QQ_BOT_SECRET", secret), patch.object(service, "read", lookup):
            results = await asyncio.gather(
                *(service.execute(ctx, "bind", request) for ctx in contexts), return_exceptions=True
            )
        self.assertEqual(sum(isinstance(r, Result) for r in results), 1)
        self.assertEqual(sum(isinstance(r, UserError) for r in results), 1)
        for ctx, result in zip(contexts, results):
            self.assertEqual(bool(await service.binding(ctx)), isinstance(result, Result))

    async def test_binding_claim_rolls_back_if_transfer_fails(self):
        from sqlalchemy import event

        def fail(*args):
            raise service.SQLAlchemyError("write rejected")

        secret = "db-test-secret"
        request = CommandInput(arguments=(make_code(93456, 2000000000, secret),))
        ctx = RequestContext("qq", "retry", "group")
        with patch.object(service, "QQ_BOT_SECRET", secret), patch.object(
            service, "read", return_value={"name": "Retry"}
        ):
            event.listen(service.User, "before_insert", fail)
            try:
                with self.assertRaisesRegex(UserError, "save your binding"):
                    await service.execute(ctx, "bind", request)
            finally:
                event.remove(service.User, "before_insert", fail)
            self.assertIsNone(await service.binding(ctx))
            await service.execute(ctx, "bind", request)
            service.engine.dispose()
            with self.assertRaisesRegex(UserError, "already been used"):
                await service.execute(ctx, "bind", request)

    async def test_daily_uses_only_the_caller_and_one_utc_date(self):
        from datetime import date

        day = date(2026, 12, 31)
        ctx = RequestContext("discord", "owner")
        self.assertEqual([o.name for o in _application_command_storage["daily"].options], ["mode"])
        with (
            patch.object(service, "utc_today", side_effect=[day]),
            patch.object(service, "binding", return_value="76561198000000088") as binding,
            patch.object(service, "get_daily_maps", return_value={}) as daily,
        ):
            for target in (CommandInput(user="other"), CommandInput(steamid="76561198000000099")):
                with self.assertRaises(UserError):
                    await service.execute(ctx, "daily", target)
            daily.assert_not_called()
            result = await service.execute(ctx, "daily", CommandInput(mode="KZT"))
            binding.assert_awaited_once_with(ctx, None)
            daily.assert_awaited_once_with("discord:owner", "76561198000000088", "KZT", assignment_date=day)
            self.assertEqual(result.data["date"], day)
            self.assertEqual(result.description, str(day))

    async def test_info_uses_the_mentioned_account_and_its_saved_mode(self):
        from nonebot.adapters.qq import Message, MessageSegment
        from src.plugins.gokz.core.command_helper import CommandData

        with service.Session(service.engine) as session:
            session.add(service.User(qid="caller", name="Caller", steamid="76561198000000082", mode="KZT"))
            session.add(service.User(qid="target", name="Target", steamid="76561198000000083", mode="VNL"))
            session.add(service.PlatformPreference(account_key="discord:target", steamid="76561198000000083", mode="SKZ"))
            session.commit()
        mention = Message(MessageSegment.mention_user("target"))
        event = SimpleNamespace(get_user_id=lambda: "caller", get_message=lambda: mention)
        for args in (mention, Message("-q target")):
            cd = CommandData(event, args)
            self.assertEqual((cd.target_qid, cd.steamid), ("target", "76561198000000083"))
        for platform, mode in (("qq", "VNL"), ("discord", "SKZ")):
            ctx = RequestContext(platform, "caller")
            result = await service.execute(ctx, "info", CommandInput(user="target", mode="KZT"))
            self.assertEqual(result.data["scope"], mode)
            self.assertEqual(result.data["steamid"], "76561198000000083")
            if platform == "qq":
                self.assertEqual(result.data["account_name"], "Target")
            with self.assertRaises(UserError):
                await service.execute(ctx, "info", CommandInput(steamid="76561198000000083"))

    async def test_group_rank_filters_before_ranking_and_limits_after_sorting(self):
        from src.plugins.gokz.plugins.unified import execute_command

        with service.Session(service.engine) as session:
            for i in range(22):
                session.add(service.User(
                    qid=f"rank{i}", name=f"Member-{i}", steamid=str(76561198000001000 + i)
                ))
            session.commit()
        ctx = RequestContext("qq", "root", "here", frozenset({"root"}))
        members = [SimpleNamespace(member_openid=f"rank{i}", bot=i == 21) for i in range(22)]
        bot = SimpleNamespace(get_group_members=AsyncMock(side_effect=[
            SimpleNamespace(members=members[:10], next_cursor="next"),
            SimpleNamespace(members=members[10:], next_cursor=None),
        ]))
        async def leaderboard(path, **params):
            return {"rank": 21 - int(path[-2:])}

        with patch.object(service, "read", side_effect=leaderboard) as read:
            result = await execute_command(bot, ctx, "group_rank", CommandInput())
            self.assertEqual(bot.get_group_members.await_count, 2)
            self.assertEqual(read.await_count, 21)
            self.assertEqual(len(result.description.splitlines()), 20)
            self.assertEqual(result.description.splitlines()[0], "Member-20: 1")
            self.assertNotIn("Member-0:", result.description)
            self.assertNotIn("Member-21:", result.description)
            read.reset_mock()
            bot.get_group_members.side_effect = PermissionError()
            with self.assertRaisesRegex(UserError, "member list"):
                await execute_command(bot, ctx, "group_rank", CommandInput())
            with self.assertRaises(UserError):
                await execute_command(bot, RequestContext("qq", "user", "here"), "group_rank", CommandInput())
            read.assert_not_called()

    async def test_discord_group_rank_filters_by_guild(self):
        from src.plugins.gokz.plugins.unified import execute_command

        with service.Session(service.engine) as session:
            for i in (123, 456):
                session.add(service.PlatformPreference(
                    account_key=f"discord:{i}", steamid=str(76561198000000000 + i)
                ))
            session.commit()
        ctx = RequestContext("discord", "root", "1234", frozenset({"root"}))
        member = SimpleNamespace(user=SimpleNamespace(id=123, bot=False))
        bot = SimpleNamespace(list_guild_members=AsyncMock(return_value=[member]))
        with patch.object(service, "read", return_value={"rank": 2}) as read:
            await execute_command(bot, ctx, "group_rank", CommandInput())
            read.assert_awaited_once_with("/leaderboards/players/76561198000000123", scope="OVR")

    async def test_server_lookup_searches_past_the_first_page(self):
        ctx = RequestContext("qq", "caller", "group")
        with patch.object(service, "read", side_effect=[
            {"count": 201, "data": [{}] * 200},
            {"count": 201, "data": [{"group": {"custom_id": "last", "name": "Last"}}]},
        ]) as read:
            result = await service.execute(ctx, "server", CommandInput(arguments=("last",)))
            self.assertEqual(result.data["slug"], "last")
            read.assert_awaited_with("/servers", offset=200, limit=200)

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
            patch.object(service, "get_maps", AsyncMock(return_value=None)),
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

    def test_api_clients_share_the_configured_origin(self):
        from src.plugins.gokz.api import gokz_top
        from src.plugins.gokz.core import daily_map, pr_compliment

        for origin in (service.BASE, gokz_top.BASE_URL, daily_map.GOKZ_TOP_V1, pr_compliment.GOKZ_TOP_V1):
            self.assertEqual(origin, "https://api.example.test/v1")

    async def test_map_names_and_tiers_are_scoped_to_one_query(self):
        ctx = RequestContext("qq", "a")
        catalogs = {
            "KZT": [{"name": "kz_isolated", "tier": 2}],
            "VNL": [{"name": "kz_isolated", "tier": 7}],
            "SKZ": [],
        }
        with patch.object(service, "get_maps", side_effect=catalogs.get):
            for scope in ("KZT", "VNL", "KZT"):
                request = CommandInput(mode=scope, arguments=("isolated",))
                self.assertEqual(
                    await service.map_result(ctx, "wr", request),
                    ("kz_isolated", catalogs[scope][0]["tier"]),
                )
            with self.assertRaises(UserError):
                await service.map_result(ctx, "wr", CommandInput(mode="SKZ", arguments=("isolated",)))
        self.assertNotIn("kz_isolated", service.MAP_TIERS)

    async def test_failed_rank_refresh_cannot_look_successful(self):
        with patch.object(service, "put_json", new_callable=AsyncMock) as put, patch.object(
            service, "read", new_callable=AsyncMock
        ) as read:
            for response in (None, {}, {"detail": "Refresh unavailable"}):
                put.return_value = response
                with self.assertRaisesRegex(UserError, "refresh"):
                    await service.execute(
                        RequestContext("discord", "actor"), "rank",
                        CommandInput(steamid="76561197960278073", update=True),
                    )
            read.assert_not_awaited()

    async def test_pk_rejects_bad_ids_and_uses_real_rating_dimensions(self):
        ctx = RequestContext("qq", "a")
        with patch.object(service, "binding", AsyncMock(return_value="76561197960278073")), patch.object(
            service, "read", AsyncMock(side_effect=[
                {"rating_easy": 0, "rating_hard": None}, {"rating_easy": 3, "rating_hard": 2}
            ])
        ) as read:
            with self.assertRaises(UserError):
                await service.execute(ctx, "pk", CommandInput(arguments=("invalid",)))
            read.assert_not_awaited()
            result = await service.execute(ctx, "pk", CommandInput(arguments=("76561197960278074",)))
        self.assertIn(("简单图评分", "0 / 3"), result.fields)
        self.assertIn(("困难图评分", "— / 2"), result.fields)

    async def test_perfect_world_reports_network_and_payload_failures(self):
        import httpx

        http_request = httpx.Request("POST", "https://example.test")
        with patch.object(httpx.AsyncClient, "post", new_callable=AsyncMock) as post:
            post.side_effect = httpx.ReadTimeout("timeout")
            with self.assertRaisesRegex(UserError, "Perfect World"):
                await service.perfect_world("76561197960278073", "S20")
            post.side_effect = None
            for response in (
                httpx.Response(502, request=http_request),
                httpx.Response(200, request=http_request, text="bad json"),
                *(httpx.Response(200, request=http_request, json=body) for body in (
                    [], {"data": {}}, {"data": {"pvpScore": "1000"}},
                    {"data": {"pvpScore": 1200, "historyPwRatings": [None]}},
                    {"data": {"pvpScore": 1200, "winRate": "unknown"}},
                )),
            ):
                post.return_value = response
                with self.assertRaisesRegex(UserError, "Perfect World"):
                    await service.perfect_world("76561197960278073", "S20")

    def test_discord_records_keep_distinct_points_and_rankings(self):
        ctx = RequestContext("discord", "123")
        record = {"time": 15, "points": 900, "rank": 4, "total_count": 50}
        result = service.record_result(ctx, "kz_test", [("NUB", record)], "OVR")
        fields = {f.name: f.value for f in discord.render(result, "123")["embeds"][0].fields}
        self.assertEqual(fields["Points"], "900")
        self.assertEqual(fields["Rank"], "#4 / 50")
        self.assertNotIn("Rating", fields)
        recent = {**record, "rating": 9.5, "rankings": {
            "NUB": record, "PRO": {"rank": 2, "points": 950},
        }}
        result = service.record_result(ctx, "kz_test", [("PR", recent)], "OVR")
        fields = {f.name: f.value for f in discord.render(result, "123")["embeds"][0].fields}
        self.assertEqual(fields["NUB Rank"], "#4 / 50")
        self.assertEqual(fields["PRO Rank"], "#2")
        self.assertEqual(fields["PRO Points"], "950")
        self.assertEqual(fields["Rating"], "9.5")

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
                            "show_on_site": True,
                            "url": "https://youtube.com/@test",
                        },
                        {"platform": "Bilibili", "verified": True, "show_on_site": False,
                         "url": "https://space.bilibili.com/hidden"},
                        {"platform": "Bilibili", "verified": False, "show_on_site": True,
                         "url": "https://space.bilibili.com/unverified"},
                    ]
                },
                f"/players/{steam}/stats": {
                    "playtime": {"total_seconds": 7200},
                    "most_played_server": {"all_time": {"total_seconds": 1800}},
                },
                f"/leaderboards/players/{steam}": {"rank": 3, "rating": 100},
            }
            if path not in routes:
                raise UserError(
                    "GOKZ.TOP is temporarily unavailable. Please try again.", "API错误"
                )
            return routes[path]

        with patch.object(service, "read", side_effect=api):
            for platform in ("qq", "discord"):
                result = await service.execute(
                    RequestContext(platform, "a"), "profile", CommandInput(steamid=steam)
                )
                self.assertIn(("youtube", "https://youtube.com/@test"), result.links)
                self.assertEqual(len(result.data["links"]), 1)
                self.assertNotIn("bilibili", str(result.links))
        embed = discord.render(result, "a")["embeds"][0]
        self.assertEqual(next(f.value for f in embed.fields if f.name == "Playtime"), "2.0 hours")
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

    async def test_group_binding_replay_and_catalog_aliases_through_qq(self):
        from nonebot.adapters.qq import Bot
        from nonebot.adapters.qq.config import BotInfo
        from nonebot.adapters.qq.event import GroupMessageCreateEvent
        from src.qq_adapter import QQAdapter

        if QQAdapter.get_name() not in nonebot.get_adapters():
            nonebot.get_driver().register_adapter(QQAdapter)
        bot = Bot(nonebot.get_adapter(QQAdapter), "123", BotInfo(id="123", secret="fake"))

        async def send_command(qid, message_id, text):
            event = GroupMessageCreateEvent.model_validate({
                "id": message_id, "content": text,
                "timestamp": "2026-10-30T10:00:00Z",
                "group_id": "binding-group", "group_openid": "binding-group",
                "author": {"id": qid, "member_openid": qid, "member_role": "member", "bot": False},
            })
            with patch.object(Bot, "send", AsyncMock()) as send:
                await bot.handle_event(event)
                send.assert_awaited_once()
                args, kwargs = send.await_args
                return str(args[1] if len(args) > 1 else kwargs["message"])

        secret = "group-test-secret"
        code = make_code(91234, 2000000000, secret)
        with patch.object(service, "QQ_BOT_SECRET", secret), patch.object(
            service, "read", return_value={"name": "First"}
        ):
            self.assertIn("绑定成功", await send_command("first", "bind-1", f"/绑定 {code}"))
            self.assertIn("已使用", await send_command("second", "bind-2", f"/bind {code}"))
            self.assertIsNone(await service.binding(RequestContext("qq", "second")))
        for qid, text, name in (
            ("second", "/API", "api"),
            ("first", "/排行", "rank"),
            ("first", "/mapprogress kz_test", "mp"),
            ("second", "/wr kz_test", "wr"),
            ("first", "/群排名", "group_rank"),
        ):
            with self.subTest(text=text), patch.object(
                service, "execute", side_effect=UserError("Test", "测试")
            ) as execute:
                await send_command(qid, "alias-" + name, text)
                execute.assert_awaited_once()
                self.assertEqual(execute.await_args.args[1], name)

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
                self.assertEqual(kwargs, {
                    "map_id": "map-id", "steamid64": steam, "source": "website", "limit": 1
                })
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
            patch.object(service, "get_maps", AsyncMock(return_value=None)),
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
                    self.assertEqual(payload["content"]["overall"], 4 if name == "comment" else 5)
                    self.assertEqual(payload["content"]["visuals"], 3)
                    # Authoring accepts text only. The site owns language and translation.
                    self.assertEqual(set(payload["content"]["comment"]), {"text"})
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

    async def test_progress_uses_api_pb_flags_and_keeps_zero_tp_nub_runs(self):
        records = [
            {"time": t, "teleports": tp, "created_on": str(i), "is_pb": pb}
            for i, (t, tp, pb) in enumerate([
                (20, 1, True), (19.9999, 1, False), (15, 1, True), (10, 0, True),
            ])
        ]
        async def history(steamid, map_id, scope, kind):
            return {"data": records if kind == "NUB" else records[-1:]}

        with (
            patch.object(service, "get_maps", AsyncMock(return_value=None)),
            patch.object(
                service, "resolve_map_name", return_value=("bkz_cakewalk", [])
            ),
            patch.object(
                service,
                "read",
                AsyncMock(return_value=[{"id": "map", "name": "bkz_cakewalk"}]),
            ),
            patch.object(
                service, "fetch_run_history", side_effect=history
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
                [r["time"] for r, _ in results[0].data["progress"]["NUB"]], [10, 15, 20]
            )
            self.assertEqual(results[0].data["progress"]["NUB"][1][1], 1)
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
