"""
One shared look for quiz questions: quiz name on top, [topic] below, then the numbered question.
Used by group polls, DM questions and universal /schedule posts.
"""
from typing import Optional
from html import escape

POLL_LIMIT = 300  # Telegram poll question limit


def h(value) -> str:
    return escape(str(value or ""), quote=False)


def _name(title: Optional[str]) -> str:
    return (title or "Quiz").strip().upper()


def _topic(topic: Optional[str], category: Optional[str]) -> str:
    return f"[{(topic or category or 'General').strip()}]"


def html_question(title: str, topic: str, category: str, number: int, question: str,
                  footer: str = "") -> str:
    """HTML card for DM, long group questions and universal posts."""
    lines = [
        f"🎓 <b>{h(_name(title))}</b>",
        f"📚 <i>{h(_topic(topic, category))}</i>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"<b>{number}. {h(question)}</b>",
    ]
    if footer:
        lines += ["", footer]
    return "\n".join(lines)


def poll_question(title: str, topic: str, category: str, number: int, question: str) -> str:
    """Plain-text poll question (Telegram polls cannot hold HTML).

    Returns the full card if it fits in POLL_LIMIT; otherwise a short header that points up
    to the full question message.
    """
    head = f"{_name(title)}\n{_topic(topic, category)}"
    full = f"{head}\n\n{number}. {question}"
    if len(full) <= POLL_LIMIT:
        return full
    return f"{head}\n\n{number}. (question upar message mein dekhein)"
