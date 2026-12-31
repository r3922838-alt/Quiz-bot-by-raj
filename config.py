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
# Extra admin Telegram user IDs (comma separated). These skip the /admin password prompt.
ADMIN_IDS = {OWNER_ID} | {
    int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x.strip().lstrip("-").isdigit()
}

# ─── BACKUP CHANNEL (optional) ─────────────────────────────────────
# Private channel id, e.g. -1001234567890. Bot must be admin with post rights.
BACKUP_CHANNEL_ID = os.getenv("BACKUP_CHANNEL_ID", "").strip()

# ─── DATABASE ──────────────────────────────────────────────────────
DATABASE_PATH = os.getenv("DATABASE_PATH", "quiz_bot.db")

# ─── CATEGORIES ────────────────────────────────────────────────────
CATEGORIES = ["Science", "Arts", "Commerce", "General"]

# ─── AI QUESTION GENERATION (optional, owner only) ────────────────
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
AI_MODEL = os.getenv("AI_MODEL", "claude-haiku-5-5").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
AI_PROVIDER = os.getenv("AI_PROVIDER", "anthropic").strip().lower()

# ─── CREDITS / MONETIZATION ────────────────────────────────────────
FREE_TRIAL_CREDITS = 20
CREDIT_COST_PER_QUIZ = 1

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
