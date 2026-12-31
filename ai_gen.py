"""
Chapter-wise question generation through the owner's own AI API key.

Supported providers: anthropic, gemini, groq. The key, provider and model are read from the
admin panel (stored in the DB) with the .env values as fallback. All providers are asked for
the same numbered format the bot already parses, so the output goes through
parse_quiz_from_text() like any pasted quiz.
"""
from typing import Awaitable, Callable, Dict, List, Optional, Tuple

MAX_COUNT = 50
MAX_TOKENS = 8000

PROVIDERS = {
    "anthropic": {"label": "Anthropic (Claude)", "default_model": "claude-haiku-5-5"},
    "gemini": {"label": "Google Gemini", "default_model": "gemini-2.5-flash"},
    "groq": {"label": "Groq", "default_model": "llama-3.3-70b-versatile"},
}


class AIError(Exception):
    """User-readable failure (bad key, network, empty reply).
    retryable=True means another key may still work (quota, rate limit, bad key)."""

    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


def split_keys(raw: str) -> list:
    """Keys may be stored separated by commas or new lines."""
    parts = raw.replace("\n", ",").split(",")
    return [p.strip() for p in parts if p.strip()]


def default_model(provider: str) -> str:
    return PROVIDERS.get(provider, PROVIDERS["anthropic"])["default_model"]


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


def build_request(provider: str, model: str, prompt: str, api_key: str) -> Tuple[str, Dict, Dict]:
    """Return (url, headers, body) for the provider's chat endpoint."""
    if provider == "anthropic":
        return ("https://api.anthropic.com/v1/messages",
                {"x-api-key": api_key, "anthropic-version": "2023-06-01",
                 "content-type": "application/json"},
                {"model": model, "max_tokens": MAX_TOKENS,
                 "messages": [{"role": "user", "content": prompt}]})
    if provider == "gemini":
        return (f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                {"x-goog-api-key": api_key, "content-type": "application/json"},
                {"contents": [{"parts": [{"text": prompt}]}],
                 "generationConfig": {"maxOutputTokens": MAX_TOKENS}})
    if provider == "groq":
        return ("https://api.groq.com/openai/v1/chat/completions",
                {"Authorization": f"Bearer {api_key}", "content-type": "application/json"},
                {"model": model, "max_tokens": MAX_TOKENS,
                 "messages": [{"role": "user", "content": prompt}]})
    raise AIError(f"Unknown AI provider: {provider}")


def parse_reply(provider: str, data: Dict) -> str:
    try:
        if provider == "anthropic":
            return "".join(b.get("text", "") for b in data.get("content", [])
                           if b.get("type") == "text").strip()
        if provider == "gemini":
            parts = data["candidates"][0]["content"]["parts"]
            return "".join(p.get("text", "") for p in parts).strip()
        if provider == "groq":
            return (data["choices"][0]["message"]["content"] or "").strip()
    except (KeyError, IndexError, TypeError):
        pass
    return ""


async def _default_post(url: str, headers: Dict, body: Dict, timeout: float = 180.0) -> Dict:
    import httpx  # installed with python-telegram-bot
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(url, json=body, headers=headers)
    if resp.status_code != 200:
        retry = resp.status_code in (401, 403, 429) or resp.status_code >= 500
        raise AIError(f"API error {resp.status_code}: {resp.text[:200]}", retryable=retry)
    return resp.json()


async def generate_chapter_questions(
    exam: str, level: str, subject: str, chapter: str, count: int,
    provider: str, api_key: str, model: str = "",
    post: Optional[Callable[[str, Dict, Dict], Awaitable[Dict]]] = None,
) -> str:
    """Return the raw numbered-format text from the chosen provider."""
    label = PROVIDERS.get(provider, {}).get("label", provider)
    if not api_key:
        raise AIError(f"{label} ki key set nahi hai. Admin panel > AI Settings mein daalein.")
    count = max(1, min(count, MAX_COUNT))
    model = model or default_model(provider)
    prompt = build_chapter_prompt(exam, level, subject, chapter, count)
    url, headers, body = build_request(provider, model, prompt, api_key)
    data = await (post or _default_post)(url, headers, body)
    text = parse_reply(provider, data)
    if not text:
        raise AIError("AI ne khaali reply diya. Dobara try karein ya model badlein.")
    return text
