from nonebot.adapters.qq import Adapter
from nonebot.adapters.qq.event import Event
from nonebot.adapters.qq.models import Dispatch


class QQAdapter(Adapter):
    @staticmethod
    def payload_to_event(payload: Dispatch) -> Event:
        data = payload.data
        if payload.type in {"GROUP_MESSAGE_CREATE", "GROUP_AT_MESSAGE_CREATE"} and isinstance(data, dict):
            author = data.get("author")
            if isinstance(author, dict) and "member_role" not in author:
                # Older group events omit the role. Give those senders ordinary member privileges.
                data = {**data, "author": {**author, "member_role": "member"}}
                payload = payload.model_copy(update={"data": data})
        return Adapter.payload_to_event(payload)
