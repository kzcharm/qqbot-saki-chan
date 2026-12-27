"""Use the same isolated NoneBot app as the cross-platform command tests."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from unified_application import CommandInput, RequestContext, UserError, service
from nonebot.adapters.discord.api import MessageFlag
from nonebot.adapters.qq import Message
from src.plugins.gokz.plugins import gokz_top, kzglobal, unified

STEAM = "76561197960278073"
MAP = {"id": 42, "name": "bkz_cakewalk", "tiers": {"VNL": 7, "KZT": 4}}
WEBSITE = {"overall": 4, "gameplay": 3, "visuals": 2, "comment": {"text": "old"}}
EVENT = SimpleNamespace(get_user_id=lambda: "actor", group_id="group")


class ReviewTests(unittest.IsolatedAsyncioTestCase):
    async def test_qq_reviews_preserve_literal_text_and_omitted_fields(self):
        literal = "it's  fun -m s 1 --help"
        for command, args, expected in (
            ("rate", "1", {"overall": 1}),
            ("rate", "1 fun", {"overall": 1, "comment": {"text": "fun"}}),
            ("rate", "2 3 4", {"overall": 2, "gameplay": 3, "visuals": 4}),
            (
                "rate",
                f"2 1 4 {literal}",
                {
                    "overall": 2,
                    "gameplay": 1,
                    "visuals": 4,
                    "comment": {"text": literal},
                },
            ),
            ("comment", literal, {"comment": {"text": literal}}),
        ):
            matcher = getattr(kzglobal, command)
            with (
                self.subTest(command=command, args=args),
                patch.object(
                    service, "get_maps", return_value=[{"name": MAP["name"], "tier": 4}]
                ),
                patch.object(service, "preference", return_value="KZT"),
                patch.object(service, "binding", return_value=STEAM),
                patch.object(
                    service,
                    "read",
                    side_effect=[[MAP], {"data": [{"content": WEBSITE}]}],
                ),
                patch.object(service, "put_json", return_value={}) as write,
                patch.object(matcher, "finish", AsyncMock()),
            ):
                message = Message(f"cakewalk {args}")
                if command == "rate":
                    await kzglobal.handle_rate(None, EVENT, message)
                else:
                    await kzglobal.handle_comment(EVENT, message)
                write.assert_awaited_once()
                self.assertEqual(
                    write.call_args.kwargs["json_data"],
                    {"steamid64": STEAM, "map_id": 42, "content": WEBSITE | expected},
                )

    async def test_first_website_comment_prefills_the_players_latest_rating(self):
        with (
            patch.object(
                service,
                "read",
                side_effect=[
                    {"data": []},
                    {"data": [{"content": {"overall": 5, "visuals": 3}}]},
                ],
            ) as read,
            patch.object(service, "put_json", return_value={}) as write,
        ):
            await service.reviews(
                RequestContext("discord", "actor"),
                "comment",
                CommandInput(comment="hello"),
                MAP,
                STEAM,
            )
        self.assertEqual(
            [call.kwargs["source"] for call in read.await_args_list],
            ["website", "latest"],
        )
        self.assertEqual(
            write.call_args.kwargs["json_data"]["content"],
            {"overall": 5, "visuals": 3, "comment": {"text": "hello"}},
        )

    async def test_partial_discord_rating_preserves_other_fields(self):
        with (
            patch.object(
                service, "read", return_value={"data": [{"content": WEBSITE}]}
            ),
            patch.object(service, "put_json", return_value={}) as write,
        ):
            await service.reviews(
                RequestContext("discord", "actor"),
                "rate",
                CommandInput(overall=5, visuals=1),
                MAP,
                STEAM,
            )
        self.assertEqual(
            write.call_args.kwargs["json_data"]["content"],
            WEBSITE | {"overall": 5, "visuals": 1},
        )

    async def test_invalid_ratings_and_comments_do_not_write(self):
        with (
            patch.object(service, "read", return_value={"data": []}),
            patch.object(service, "put_json") as write,
        ):
            for name, request in (
                ("rate", CommandInput(arguments=("cakewalk", "5", "-1 2"))),
                ("rate", CommandInput(arguments=("cakewalk", "5", "2 6"))),
                ("comment", CommandInput(comment="not rated yet")),
            ):
                with self.assertRaises(UserError):
                    await service.reviews(
                        RequestContext("qq", "actor"), name, request, MAP, STEAM
                    )
            write.assert_not_awaited()

    async def test_review_summary_covers_the_whole_map_with_five_comments(self):
        summary = {
            "overall_avg": 4.3,
            "reviews_count": 250,
            "gameplay_avg": 3.2,
            "gameplay_count": 125,
            "visuals_avg": None,
            "visuals_count": 0,
            "comments_count": 117,
        }
        comments = [
            {"player": {"display_name": f"Author {i}"}, "content": WEBSITE}
            for i in range(5)
        ]
        with patch.object(service, "read", return_value={"data": comments}) as read:
            result = await service.reviews(
                RequestContext("discord", "actor"),
                "review",
                CommandInput(mode="VNL"),
                MAP | {"review_summary": summary},
                None,
            )
        read.assert_awaited_once_with(
            "/maps/reviews", map_id=42, limit=5, with_comments_only="true"
        )
        self.assertIn("4.3 ★ (250)", result.description)
        self.assertEqual(len(result.fields), 5)
        with (
            patch.object(kzglobal, "query", return_value=result),
            patch.object(kzglobal.review, "finish", AsyncMock()) as finish,
        ):
            await kzglobal.handle_review(None, EVENT, Message("cakewalk"))
        message = finish.call_args.args[0]
        for fragment in ("T7", "250人评价", "125人评价", "117", "还有 112 条评论"):
            self.assertIn(fragment, message)

    async def test_discord_defers_review_writes_privately_before_moderation(self):
        bot = SimpleNamespace(
            create_interaction_response=AsyncMock(),
            edit_origin_interaction_response=AsyncMock(),
        )
        event = SimpleNamespace(
            id="1", token="test", application_id="2", get_user_id=lambda: "actor"
        )
        for name in ("rate", "comment"):
            with (
                patch.object(
                    unified, "context", return_value=RequestContext("discord", "actor")
                ),
                patch.object(service, "player", return_value=STEAM),
                patch.object(
                    service,
                    "execute",
                    side_effect=UserError("Pending moderation", "审核中"),
                ),
            ):
                await unified.dispatch(bot, event, name, CommandInput())
            response = bot.create_interaction_response.call_args.kwargs["response"]
            self.assertEqual(response.data.flags, MessageFlag.EPHEMERAL)
            embed = bot.edit_origin_interaction_response.call_args.kwargs["embeds"][0]
            self.assertEqual(embed.description, "Pending moderation")

    async def test_qq_names_and_group_identifiers_are_not_mode_options(self):
        for handler, literal, expected in (
            (gokz_top.find_handle, "s", ("s",)),
            (gokz_top.find_handle, "V's --help", ("V's --help",)),
            (gokz_top.server_handle, "k", ("k",)),
            (gokz_top.set_server_handle, "v", ("group", "v")),
            (gokz_top.set_server_handle, '1 "AXE KZ"', ("1", "AXE KZ")),
        ):
            with patch.object(
                gokz_top, "query", side_effect=StopAsyncIteration
            ) as query:
                with self.assertRaises(StopAsyncIteration):
                    await handler(EVENT, Message(literal))
                self.assertEqual(query.call_args.args[-1].arguments, expected)


if __name__ == "__main__":
    unittest.main()
