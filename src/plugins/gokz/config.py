import os

from dotenv import load_dotenv
from nonebot.config import Env

load_dotenv()
environment = Env().environment
load_dotenv(f".env.{environment}", override=True)
load_dotenv(f".env.{environment}.local", override=True)

GOKZ_TOP_API_URL = os.getenv("GOKZ_TOP_API_URL", "https://api.gokz.top/v1").rstrip("/")
GOKZ_TOP_API_KEY = os.getenv("GOKZ_TOP_API_KEY", "")
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "")
DEEPSEEK_API_BASE = os.getenv("DEEPSEEK_API_BASE", "https://api.deepseek.com")
DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-v4-flash")
FISH_AUDIO_API_KEY = os.getenv("FISH_AUDIO_API_KEY", "")
FISH_AUDIO_REFERENCE_ID = os.getenv("FISH_AUDIO_REFERENCE_ID", "")
# Shared with gokz.top to verify signed, short-lived binding codes. The
# lowercase name remains as a deployment-migration fallback.
QQ_BOT_SECRET = os.getenv("QQ_BOT_SECRET") or os.getenv("qq_bot_secret", "")
