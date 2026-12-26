"""
Telegram channel backup for quizzes.

Every saved quiz is also posted as a JSON file to a private backup channel
(BACKUP_CHANNEL_ID). The database keeps only a small reference
("<channel_id>:<message_id>") plus a t.me link, so the channel acts as the
long-term copy of the quiz data.
"""
import io
import json
import logging
from typing import Optional, Tuple, List, Dict

from config import BACKUP_CHANNEL_ID
from database import db

log = logging.getLogger("quiz_bot.backup")


def build_payload(quiz_code: str, title: str, description: str, topic: str,
                  category: str, questions: List[Dict]) -> bytes:
    data = {
        "quiz_code": quiz_code,
        "title": title,
        "description": description or "",
        "topic": topic or "",
        "category": category,
        "questions": [
            {
                "question": q["question"],
                "a": q["a"], "b": q["b"], "c": q["c"], "d": q["d"],
                "correct": str(q["correct"]).upper(),
            }
            for q in questions
        ],
    }
    return json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")


def make_ref(channel_id: str, message_id: int) -> str:
    return f"{channel_id}:{message_id}"


def parse_ref(ref: str) -> Optional[Tuple[str, int]]:
    try:
        channel_id, message_id = ref.rsplit(":", 1)
        return channel_id, int(message_id)
    except (ValueError, AttributeError):
        return None


def ref_link(ref: str) -> Optional[str]:
    parsed = parse_ref(ref)
    if not parsed:
        return None
    channel_id, message_id = parsed
    if channel_id.startswith("-100"):
        return f"https://t.me/c/{channel_id[4:]}/{message_id}"
    if channel_id.startswith("@"):
        return f"https://t.me/{channel_id[1:]}/{message_id}"
    return None


async def send_quiz_backup(bot, quiz_code: str, title: str, description: str,
                           topic: str, category: str, questions: List[Dict]) -> Optional[str]:
    """Post the quiz JSON to the backup channel and save the ref in the DB.
    Returns the ref, or None if backup is off or failed. Never raises."""
    if not BACKUP_CHANNEL_ID or bot is None:
        return None
    try:
        data = build_payload(quiz_code, title, description, topic, category, questions)
        bio = io.BytesIO(data)
        bio.name = f"{quiz_code}.json"
        msg = await bot.send_document(
            chat_id=BACKUP_CHANNEL_ID,
            document=bio,
            caption=f"{quiz_code} · {title}"[:1000],
        )
        ref = make_ref(BACKUP_CHANNEL_ID, msg.message_id)
        await db.set_backup_ref(quiz_code, ref)
        return ref
    except Exception:
        log.exception("Backup failed for quiz %s", quiz_code)
        return None
