"""Capture the website's public player card with bounded browser concurrency."""

import asyncio
import base64
import hashlib
import os
import re
import secrets
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.wait import WebDriverWait

CARD_VERSION = "1"
CACHE_SECONDS = 15 * 60
MAX_PENDING_CARDS = 8
_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="player-card")
_inflight: dict[str, asyncio.Future[Any]] = {}
_cache_lock = threading.Lock()
_last_cleanup: tuple[Path, float] | None = None


def website_base_url() -> str:
    base = os.getenv("GOKZ_TOP_WEBSITE_URL", "https://gokz.top").rstrip("/")
    parsed = urlsplit(base)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.query or parsed.fragment:
        raise ValueError("GOKZ_TOP_WEBSITE_URL must be an HTTP(S) base URL")
    return base


def capture_player_card(url: str, cache_file: Path, width: int = 480, test_id: str = "player-card", timezone_id: str | None = None, light_theme: bool = False) -> str:
    options = webdriver.ChromeOptions()
    for argument in ("--headless=new", "--no-sandbox", "--disable-dev-shm-usage", f"--window-size={width},1200"):
        options.add_argument(argument)
    driver = webdriver.Chrome(options=options)
    try:
        driver.set_page_load_timeout(45)
        driver.execute_cdp_cmd("Emulation.setDeviceMetricsOverride", {
            "width": width, "height": 1200, "deviceScaleFactor": 2, "mobile": False,
        })
        if timezone_id:
            driver.execute_cdp_cmd("Emulation.setTimezoneOverride", {"timezoneId": timezone_id})
        if light_theme:
            driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {
                "source": "localStorage.setItem('vite-ui-theme', 'light');",
            })
        driver.get(url)

        def ready(current):
            elements = current.find_elements(By.CSS_SELECTOR, f'[data-testid="{test_id}"]')
            if not elements:
                return False
            card = elements[0]
            state = card.get_attribute("data-render-state")
            if state == "error":
                raise RuntimeError("Player card could not be rendered")
            return card if state == "ready" else False

        card = WebDriverWait(driver, 45).until(ready)
        bounds = driver.execute_script(
            "const r = arguments[0].getBoundingClientRect(); return {x:r.x + scrollX,y:r.y + scrollY,width:r.width,height:r.height};", card,
        )
        image = driver.execute_cdp_cmd("Page.captureScreenshot", {
            "format": "png", "captureBeyondViewport": True,
            "clip": {**bounds, "scale": 1},
        })
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        temporary = cache_file.with_suffix(".tmp")
        try:
            temporary.write_bytes(base64.b64decode(image["data"]))
            with _cache_lock:
                temporary.replace(cache_file)
        finally:
            temporary.unlink(missing_ok=True)
        return str(cache_file)
    finally:
        driver.quit()


async def _render_once[T](key: str, render: Callable[[], T]) -> T:
    """Share a render across callers and bound the executor's pending work."""
    if key in _inflight:
        return await asyncio.shield(_inflight[key])
    if len(_inflight) >= MAX_PENDING_CARDS:
        raise RuntimeError("Card render queue is full")
    future = asyncio.get_running_loop().run_in_executor(_executor, render)
    _inflight[key] = future

    def finished(completed: asyncio.Future[T]) -> None:
        del _inflight[key]
        # Retrieve errors even when all callers were cancelled.
        if not completed.cancelled():
            completed.exception()

    future.add_done_callback(finished)
    return await asyncio.shield(future)


async def render_temporary_card(url: str, cache_dir: Path, **options: Any) -> bytes:
    def capture() -> bytes:
        path = cache_dir / f"{secrets.token_hex(16)}.png"
        try:
            capture_player_card(url, path, width=1200, **options)
            return path.read_bytes()
        finally:
            path.unlink(missing_ok=True)

    return await _render_once(url, capture)


def _cleanup_player_cards(cache_dir: Path) -> None:
    """Sweep expired player cards off the event loop, at most once per TTL."""
    global _last_cleanup
    with _cache_lock:
        now = time.time()
        cutoff = now - CACHE_SECONDS
        if _last_cleanup and _last_cleanup[0] == cache_dir and _last_cleanup[1] > cutoff:
            return
        _last_cleanup = cache_dir, now
        for path in cache_dir.glob("player-card-v*.png"):
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink()
            except OSError:
                continue


async def player_card_screenshot_async(
    steamid64: str, scope: str, cache_dir: Path, force_update: bool = False, lang: str = "zh-CN",
) -> str:
    steamid64 = str(steamid64)
    scope = scope.upper()
    if not re.fullmatch(r"\d{17}", steamid64) or scope not in {"OVR", "KZT", "SKZ", "VNL"}:
        raise ValueError("Invalid player or scope")
    if lang not in {"en", "zh-CN", "ru"}:
        raise ValueError("Invalid card language")
    base = website_base_url()
    origin_key = hashlib.sha256(base.encode()).hexdigest()[:12]
    cache_file = cache_dir / f"player-card-v{CARD_VERSION}-{origin_key}-{steamid64}-{scope}-{lang}.png"
    key = str(cache_file.resolve())
    # Join an existing refresh before considering a previously cached image.
    if key not in _inflight and not force_update:
        try:
            if time.time() - cache_file.stat().st_mtime < CACHE_SECONDS:
                return str(cache_file)
        except FileNotFoundError:
            pass

    def render() -> str:
        _cleanup_player_cards(cache_dir)
        url = f"{base}/cards/player/{steamid64}?{urlencode({'scope': scope, 'lang': lang})}"
        return capture_player_card(url, cache_file)

    return await _render_once(key, render)
