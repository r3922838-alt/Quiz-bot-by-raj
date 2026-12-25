"""
Configuration Module - Centralized settings for the Telegram Quiz Bot.
All tunable parameters, tokens, and constants live here.
"""
import os


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Environment variable {name} is required (see .env.example)")
    return value


# ─── BOT CREDENTIALS (from environment only, never hardcode) ─────
BOT_TOKEN = _required("QUIZ_BOT_TOKEN")

# ─── ADMIN AUTH ────────────────────────────────────────────────────
ADMIN_PASSWORD = _required("ADMIN_PASSWORD")
OWNER_ID = int(_required("OWNER_ID"))

# ─── DATABASE ──────────────────────────────────────────────────────
DATABASE_PATH = os.getenv("DATABASE_PATH", "quiz_bot.db")

# ─── CATEGORIES ────────────────────────────────────────────────────
CATEGORIES = ["Science", "Arts", "Commerce", "General"]

# ─── CREDITS / MONETIZATION ────────────────────────────────────────
FREE_TRIAL_CREDITS = 20
CREDIT_COST_PER_QUIZ = 1

# ─── TELEGRAM PREMIUM PERKS ────────────────────────────────────────
# The bot reads user.is_premium from Telegram on every interaction.
# Users buy Telegram Premium in the Telegram app; the bot cannot sell it.
PREMIUM_BONUS_CREDITS = 50             # one-time bonus when Premium is first detected
PREMIUM_AI_MAX_QUESTIONS = 500         # AI paste cap per quiz (free: 200)
FREE_EXPORT_SKINS = ["violet", "ocean"]
PREMIUM_EXPORT_SKINS = ["violet", "ocean", "sunset", "forest"]

# ─── QUIZ SETTINGS ─────────────────────────────────────────────────
QUIZ_CODE_PREFIX = "#QZ"
QUIZ_TIME_LIMIT_SECONDS = 30          # Seconds per question in group play
QUESTIONS_PER_QUIZ_DEFAULT = 5

# ─── IMAGE PROCESSING ──────────────────────────────────────────────
IMAGE_MAX_WIDTH = 800
IMAGE_QUALITY = 55  # 0-100, lower = smaller file

# ─── FILE PATHS ────────────────────────────────────────────────────
UPLOAD_DIR = os.getenv("UPLOAD_DIR", "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)
