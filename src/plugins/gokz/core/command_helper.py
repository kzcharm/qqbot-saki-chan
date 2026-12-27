import argparse
import shlex
import re
from dataclasses import dataclass, field, asdict
from typing import Optional, Tuple, Union

from nonebot.adapters.qq import Message
from sqlmodel import Session

from src.plugins.gokz.db.db import engine
from src.plugins.gokz.db.models import User
from src.plugins.gokz.core.kreedz import format_kzmode
from src.plugins.gokz.core.steam_user import validate_steamid64
from src.plugins.gokz.core.binding_message import binding_help_message


@dataclass
class CommandData:
    mode: str
    qid: str
    map_name: str
    steamid: str | None
    target_qid: str | None = None
    steamid2: Optional[str] = None
    args: Tuple = field(default_factory=tuple)
    update: bool = False
    error: Optional[Union[str, Message]] = None

    def __init__(self, event, args, *, require_binding: bool = True):
        self.qid = event.get_user_id()
        parsed_args = parse_args(args.extract_plain_text())
        if 'error' in parsed_args:
            self.error = parsed_args['error']
            return

        with Session(engine) as session:
            user = session.get(User, self.qid)  # NOQA

            if require_binding and not user:
                self.error = binding_help_message()
                return

            qid = parsed_args.get("qid")
            if not qid:
                for segment in event.get_message():
                    if segment.type == "mention_user" and not segment.data.get("is_bot"):
                        qid = segment.data.get("user_id")
                    elif segment.type == "at":
                        qid = segment.data.get("qq")
                    if qid:
                        break
            self.target_qid = str(qid) if qid else None
            requested = parsed_args.get("steamid")
            if self.target_qid:
                target = session.get(User, self.target_qid)
                if not target:
                    self.error = "指定的用户还未绑定 Steam 账号。"
                    return
                requested = target.steamid
            self.steamid2 = user.steamid if user and requested else None
            self.steamid = requested or (user.steamid if user else None)

        try:
            # Preserve the aggregate OVR scope for downstream handlers.
            self.mode = format_kzmode(parsed_args.get('mode') or (user.mode if user else "OVR"), "m")
        except ValueError:
            self.error = "模式格式不正确"
            return
        self.map_name = parsed_args.get('map_name', "")
        self.update = parsed_args.get('update', False)
        self.args = parsed_args.get('args', ())

    def to_dict(self):
        return asdict(self)


def parse_args(text: str) -> dict:
    parser = argparse.ArgumentParser(description='Parse arguments from a text string.')
    parser.add_argument('args', nargs='*', help='Positional arguments before the flags')
    parser.add_argument('-M', '--map_name', type=str, help='Name of the map')
    parser.add_argument('-m', '--mode', type=str, help='KZ模式')
    parser.add_argument('-s', '--steamid', type=str, help='SteamID64')
    parser.add_argument('-q', '--qid', type=str, help='QQ ID')
    parser.add_argument('-u', '--update', action='store_true', help='Update flag')
    try:
        args = shlex.split(text)
        # argparse otherwise treats the removed numeric flag as a positional value.
        if "-2" in args:
            return {"error": "不支持的参数: -2"}
        
        # Preprocess: find mode flags in positional arguments and convert them to -m <mode>
        # Only do this if -m or --mode is not already present
        has_mode_flag = any(
            arg in ['-m', '--mode'] or arg.startswith('--mode=')
            for arg in args
        )
        if not has_mode_flag:
            new_args = []
            mode_found = None
            for arg in args:
                try:
                    format_kzmode(arg)
                except (TypeError, ValueError):
                    new_args.append(arg)
                else:
                    # Found a mode flag, convert it to -m <mode>
                    mode_found = arg
                    new_args.extend(['-m', arg])
            if mode_found is not None:
                args = new_args
        
        parsed_args = parser.parse_args(args)

        positional = []
        for arg in parsed_args.args:
            if re.fullmatch(r"[0-9]{17}", arg):
                parsed_args.steamid = arg
            elif arg.startswith(("STEAM_", "[U:")):
                return {"error": "请使用 17 位 SteamID64。"}
            else:
                positional.append(arg)
        if parsed_args.steamid:
            try:
                validate_steamid64(parsed_args.steamid)
            except ValueError:
                return {"error": "请输入正确的 17 位 SteamID64。"}
        result = vars(parsed_args)
        result['args'] = tuple(positional)
        return result

    except (ValueError, argparse.ArgumentError, SystemExit):
        return {'error': '参数格式不正确，请使用 /help 查看用法。'}
