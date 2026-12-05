"""Verify N's FastDL assets before embedding them in QQ record cards."""

import asyncio
import re
from io import BytesIO

import httpx
from PIL import Image

IMAGE_BASE = "https://fastdl.axekz.cn/qq-record-images"
_EMBED = re.compile(
    r"(!\[(?:头像 #24px #24px|地图预览 #640px #360px)\]\()"
    + re.escape(IMAGE_BASE)
    + r"/(avatars/[a-f0-9]{40}_full\.jpg\?v=2|maps/[A-Za-z0-9%._~\-]+\.webp)\)"
)


def _decode(data: bytearray, expected: str) -> None:
    with Image.open(BytesIO(data)) as image:
        if image.format != expected or image.width * image.height > 8_000_000:
            raise ValueError("Unexpected image format or dimensions")
        image.load()


async def _image_url(client: httpx.AsyncClient, asset: str) -> str:
    folder, filename = asset.split("/", 1)
    avatar = folder == "avatars"
    url = f"{IMAGE_BASE}/{asset}"
    try:
        async with asyncio.timeout(15), client.stream("GET", url) as response:
            mime = response.headers.get("content-type", "").partition(";")[0].strip().lower()
            if response.status_code != 200 or mime != ("image/jpeg" if avatar else "image/webp"):
                raise ValueError("Unexpected image response")
            data = bytearray()
            async for chunk in response.aiter_bytes():
                data.extend(chunk)
                if len(data) > 8 * 1024 * 1024:
                    raise ValueError("Image too large")
            await asyncio.to_thread(_decode, data, "JPEG" if avatar else "WEBP")
        return url
    except (TimeoutError, httpx.HTTPError, OSError, ValueError, Image.DecompressionBombError):
        if avatar:
            return "https://avatars.steamstatic.com/" + filename.partition("?")[0]
        return "https://gokztop-1312466598.cos.ap-guangzhou.myqcloud.com/map-images/" + filename


async def verified_card(content: str) -> str:
    assets = list(dict.fromkeys(match[2] for match in _EMBED.finditer(content)))
    async with httpx.AsyncClient(timeout=15) as client:
        urls = dict(zip(assets, await asyncio.gather(*(_image_url(client, asset) for asset in assets))))
    return _EMBED.sub(lambda m: f"{m[1]}{urls[m[2]]})", content)
