from nonebot.adapters.qq import Message, MessageEvent
from nonebot.params import CommandArg
from src.plugins.gokz.core.command_helper import CommandData

from ..presentation.qq_bridge import command_input, query
from ..presentation.qq_legacy import on_command

pw = on_command("pw")


@pw.handle()
async def _(event: MessageEvent, args: Message = CommandArg()):
    cd = CommandData(event, args)
    if cd.error:
        return await pw.finish(cd.error)

    result = await query(pw, event, "pw", command_input(cd))
    d = result.data["stats"]
    summary = result.data["summary"]
    lines = ["完美平台数据", f"SteamID64：{result.data['steamid']}"]
    for key, label in (("name", "昵称"), ("seasonId", "赛季")):
        if d.get(key):
            lines.append(f"{label}：{d[key]}")
    lines.append(f"当前分数：{summary['score']}（段位：{summary['rank']}）")
    if summary["match_count"] is not None:
        lines.append(f"总场次：{summary['match_count']}")
    for key, label in (
        ("pwRating", "Rating"), ("avgWe", "平均 WE"), ("kd", "KD"),
        ("winRate", "胜率"), ("rws", "RWS"), ("adr", "ADR"), ("headShotRatio", "爆头率"),
    ):
        value = d.get(key)
        if value is not None:
            if key in {"winRate", "headShotRatio"}:
                value = f"{value:.1%}"
            lines.append(f"{label}：{value}")
    if ratings := summary["ratings"]:
        lines.append(f"最近 {len(ratings)} 场平均 Rating：{summary['ratings_avg']:.2f}")
        lines.append(", ".join(f"{r:.2f}" for r in ratings))
    await pw.finish("\n".join(lines))
