"""
Chapter-wise question generation through the owner's own AI API key (Anthropic Messages API).

The model is asked for the same numbered format the bot already parses, so the output goes
through parse_quiz_from_text() like any pasted quiz.
"""
from typing import Awaitable, Callable, Dict, List, Optional

API_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2023-06-01"
MAX_COUNT = 50


class AIError(Exception):
    """User-readable failure (bad key, network, empty reply)."""


def build_chapter_prompt(exam: str, level: str, subject: str, chapter: str, count: int) -> str:
    return (
        f"Generate {count} multiple-choice questions for the {exam} {level} exam.\n"
        f"Subject: {subject}\n"
        f"Chapter: {chapter}\n"
        "Difficulty must match the real exam at this level. Questions must be accurate and "
        "unambiguous, with exactly one correct option each.\n\n"
        "Use this exact format:\n\n"
        "1. Question text?\n"
        "A) Option one\n"
        "B) Option two\n"
        "C) Option three\n"
        "D) Option four\n"
        "Answer: A\n\n"
        "Rules: plain text only, no extra text, no markdown, no headings. "
        f"Write all {count} questions in one reply. Spread the correct answers across A, B, C and D."
    )


async def _default_post(payload: Dict, api_key: str, timeout: float = 180.0) -> Dict:
    import httpx  # installed with python-telegram-bot
    headers = {"x-api-key": api_key, "anthropic-version": API_VERSION,
               "content-type": "application/json"}
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(API_URL, json=payload, headers=headers)
    if resp.status_code != 200:
        raise AIError(f"API error {resp.status_code}: {resp.text[:200]}")
    return resp.json()


async def generate_chapter_questions(
    exam: str, level: str, subject: str, chapter: str, count: int,
    api_key: str, model: str,
    post: Optional[Callable[[Dict, str], Awaitable[Dict]]] = None,
) -> str:
    """Return the raw numbered-format text from the model."""
    if not api_key:
        raise AIError("ANTHROPIC_API_KEY set nahi hai. .env mein daal kar service restart karein.")
    count = max(1, min(count, MAX_COUNT))
    payload = {
        "model": model,
        "max_tokens": 8000,
        "messages": [{"role": "user",
                      "content": build_chapter_prompt(exam, level, subject, chapter, count)}],
    }
    data = await (post or _default_post)(payload, api_key)
    text = "".join(block.get("text", "") for block in data.get("content", [])
                   if block.get("type") == "text").strip()
    if not text:
        raise AIError("AI ne khaali reply diya. Dobara try karein.")
    return text
