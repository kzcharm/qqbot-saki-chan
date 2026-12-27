"""One command catalog for Alconna, Discord registration, help, and QQ panels."""

from dataclasses import dataclass


@dataclass(frozen=True)
class CommandSpec:
    name: str
    en: str
    zh: str
    aliases: tuple[str, ...] = ()
    argument: str | None = None
    admin: bool = False


COMMANDS = (
    CommandSpec("help", "Show commands and usage help", "查看指令与使用说明", ("帮助",)),
    CommandSpec(
        "bind",
        "Connect your Steam account on GOKZ.TOP",
        "绑定 Steam 账号",
        ("绑定",),
        "code",
    ),
    CommandSpec(
        "mode", "Show or change your default KZ mode", "查看或切换默认 KZ 模式", ("模式",), "mode"
    ),
    CommandSpec("info", "Show a linked account and its default mode", "查看绑定账号与默认模式"),
    CommandSpec(
        "profile", "Show a player profile and social links", "查看玩家资料与社交链接", ("资料",)
    ),
    CommandSpec("api", "Check GlobalAPI service status", "查看 GlobalAPI 服务状态", ("API",)),
    CommandSpec("kz", "Generate a player profile card", "生成玩家资料卡片", ("kzgo",)),
    CommandSpec(
        "pb", "Show map personal bests and ranks", "查看地图个人最佳与排名", ("personal-best",), "map"
    ),
    CommandSpec("pr", "Show the most recent result and rank", "查看最近成绩与排名"),
    CommandSpec("wr", "Show world records on a map", "查看地图世界纪录", (), "map"),
    CommandSpec("ban", "Show player ban history", "查看玩家封禁记录"),
    CommandSpec("rank", "Show player rankings and ratings", "查看玩家排名与评分", ("排行",)),
    CommandSpec(
        "pk", "Compare two players' rankings and ratings", "对比两位玩家的排名与评分", (), "opponent"
    ),
    CommandSpec(
        "mp",
        "Generate a map personal-best progress chart",
        "生成地图 PB 进步曲线",
        ("progress", "mapprogress", "进度"),
        "map",
    ),
    CommandSpec(
        "daily",
        "Get your daily new and improvement maps",
        "获取今日开荒与挑战地图",
        ("每日地图",),
    ),
    CommandSpec(
        "server",
        "Show live servers or available groups",
        "查看服务器列表与实时状态",
        ("s", "servers", "serv"),
        "group",
    ),
    CommandSpec(
        "group_info", "Show this conversation ID and default server", "查看会话 ID 与默认服务器"
    ),
    CommandSpec(
        "set_server",
        "Set the default server group (root only)",
        "设置群组默认服务器",
        (),
        "group",
        True,
    ),
    CommandSpec("find", "Find players by nickname", "按昵称搜索玩家", ("查找",), "name"),
    CommandSpec(
        "ccf", "Generate a server playtime distribution card", "生成常玩服务器时长分布图", ("查成分",), "period"
    ),
    CommandSpec("activity", "Generate a 365-day activity calendar", "生成最近365天活跃日历", ("活跃",)),
    CommandSpec(
        "review",
        "Show map reviews and comments",
        "查看地图评价与评论",
        ("评价", "评论"),
        "map",
    ),
    CommandSpec(
        "rate",
        "Rate a map from one to five stars",
        "为地图评分（1至5星）",
        ("评分", "评价地图"),
        "map",
    ),
    CommandSpec(
        "comment",
        "Update your comment on a rated map",
        "修改已评分地图的留言",
        ("地图评论",),
        "map",
    ),
    CommandSpec(
        "pw",
        "Show Perfect World player statistics",
        "查看完美平台数据",
        ("完美", "perfectworld"),
        "season",
    ),
    CommandSpec("feedback", "Show feedback and community support links", "查看反馈与交流群入口"),
    CommandSpec(
        "group_rank",
        "Show the top 20 linked players in this server (root only)",
        "查看群内已绑定玩家排名",
        ("群排名",),
        None,
        True,
    ),
)
BY_NAME = {name: spec for spec in COMMANDS for name in (spec.name, *spec.aliases)}
