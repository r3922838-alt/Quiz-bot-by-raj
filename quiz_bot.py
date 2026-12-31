"""
Quiz Bot - Main Application
============================
Dual-system: Advanced User Bot + Dynamic Admin Panel.
Built on python-telegram-bot v20+ with asyncio.

Author: HackerAI
"""
import html
import io
import os
import re
import random
import asyncio
import logging
from types import SimpleNamespace
from typing import List, Dict, Optional
from datetime import datetime

from PIL import Image
import aiofiles

from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup,
    ChatMemberAdministrator, ChatMemberOwner, BotCommand
)
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler,
    filters, ContextTypes, ConversationHandler
)
from telegram.constants import ParseMode

from config import (
    BOT_TOKEN, ADMIN_PASSWORD, CATEGORIES, FREE_TRIAL_CREDITS,
    CREDIT_COST_PER_QUIZ, QUIZ_CODE_PREFIX, QUIZ_TIME_LIMIT_SECONDS,
    IMAGE_MAX_WIDTH, IMAGE_QUALITY, UPLOAD_DIR, OWNER_ID
)
from database import db
from telegram.ext import PollAnswerHandler
from native_polls import (
    start_native_game, stop_native_game, poll_answer_handler, DEFAULT_OPEN
)
from export_html import build_quiz_html, safe_filename
from card import html_question
from backup import send_quiz_backup, get_backup_channel, is_valid_channel

log = logging.getLogger("quiz_bot")
import exams as EX
from ai_gen import generate_chapter_questions, AIError, PROVIDERS, default_model, split_keys
from config import ANTHROPIC_API_KEY, AI_MODEL, GEMINI_API_KEY, GROQ_API_KEY, AI_PROVIDER, ADMIN_IDS

def _row_get(row, key: str) -> str:
    """Read an optional column from a sqlite row (old DBs may lack it)."""
    try:
        return row[key] or ""
    except (KeyError, IndexError):
        return ""

from universal import (
    register_universal_handlers, start_scheduler, UNIVERSAL_BOT_COMMANDS
)

def h(value) -> str:
    """Escape text for Telegram HTML parse mode."""
    return html.escape(str(value or ""), quote=False)

# ─── Conversation States ────────────────────────────────────────────
(
    AWAIT_AI_PROMPT, AWAIT_AI_OPTIONS, AWAIT_IMAGE_QUIZ_QUESTION,
    AWAIT_IMAGE_QUIZ_OPTIONS, AWAIT_IMAGE_QUIZ_ANSWER,
    AWAIT_QUIZ_CATEGORY, AWAIT_ADMIN_PASSWORD, AWAIT_ADMIN_ACTION,
    AWAIT_ADMIN_CREDIT_USER, AWAIT_ADMIN_CREDIT_AMOUNT,
    AWAIT_ADMIN_CONFIG_FIELD, AWAIT_ADMIN_CONFIG_VALUE,
    AWAIT_IMAGE_CORRECT_ANSWER, AWAIT_AI_PASTE, AWAIT_QUIZ_NAME, AWAIT_QUIZ_DESC
) = range(16)

# ─── Temporary storage for in-progress creations ───────────────────
user_sessions: Dict[int, dict] = {}


# ═══════════════════════════════════════════════════════════════════
#  UTILITY HELPERS
# ═══════════════════════════════════════════════════════════════════

async def compress_image(image_bytes: bytes) -> bytes:
    """Downscale and compress image using Pillow. Returns compressed JPEG bytes."""
    img = Image.open(io.BytesIO(image_bytes))
    if img.mode in ("RGBA", "P"):
        img = img.convert("RGB")
    if img.width > IMAGE_MAX_WIDTH:
        ratio = IMAGE_MAX_WIDTH / img.width
        new_h = int(img.height * ratio)
        img = img.resize((IMAGE_MAX_WIDTH, new_h), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=IMAGE_QUALITY, optimize=True)
    return buf.getvalue()


_Q_START = re.compile(r'^(?:Q\s*\d*\s*[:.)]|Question\s*\d*\s*[:.)-]|\d{1,3}\s*[.)])\s*(.*)$', re.I)
_OPT_LINE = re.compile(r'^[\(\[]?([A-Da-d])[\)\].:]\s*(.*)$')
_ANS_LINE = re.compile(r'^(?:Answer|Ans|Correct\s*(?:Answer|Option)?)\s*[:\-.]?\s*\(?([A-Da-d])\b', re.I)


_INLINE_SPLIT = re.compile(r'\s+(?=(?:[\(\[]?[A-Da-d][\)\].:]\s)|(?:Answer|Ans|Correct\s*(?:Answer|Option)?)\s*[:\-.])', re.I)


def _split_inline(line: str) -> List[str]:
    """Split one-line formats like '1. Q? A) x B) y C) z D) w Answer: B' into separate lines."""
    parts = _INLINE_SPLIT.split(line)
    return [p.strip() for p in parts if p.strip()]


def parse_quiz_from_text(text: str) -> Optional[List[Dict]]:
    """
    Parse AI / manual quiz text. Accepts:
        1. Question?            (or Q: Question? / Question 1: ...)
        A) option  B) option  C) option  D) option
        Answer: A               (or Ans: A / Correct Answer: A)
    Questions may be separated by blank lines or not, and may use **bold** markers.
    """
    questions: List[Dict] = []
    cur: Optional[Dict] = None

    def flush():
        if cur and cur["q"] and len(cur["opts"]) == 4 and cur["ans"] in cur["opts"]:
            questions.append({
                "question": cur["q"].strip(),
                "a": cur["opts"]["A"], "b": cur["opts"]["B"],
                "c": cur["opts"]["C"], "d": cur["opts"]["D"],
                "correct": cur["ans"],
            })

    lines: List[str] = []
    for raw in text.splitlines():
        clean = raw.replace("**", "").replace("`", "").strip()
        clean = re.sub(r'\\([.)\]])', r'\1', clean)  # markdown-escaped "1\." -> "1."
        lines.extend(_split_inline(clean))

    for line in lines:
        if not line or line.startswith("```"):
            continue
        m = _Q_START.match(line)
        if m and m.group(1).strip():
            flush()
            cur = {"q": m.group(1).strip(), "opts": {}, "ans": None}
            continue
        if cur is None:
            continue
        m = _ANS_LINE.match(line)
        if m:
            cur["ans"] = m.group(1).upper()
            continue
        m = _OPT_LINE.match(line)
        if m and m.group(2).strip():
            cur["opts"][m.group(1).upper()] = m.group(2).strip()
            continue
        if not cur["opts"]:  # continuation of a multi-line question
            cur["q"] += " " + line
    flush()
    return questions or None


def norm_question(row) -> Dict:
    """Convert a DB row (question_text, option_a..d) into the dict shape used by the game."""
    return {
        "question": row["question_text"],
        "a": row["option_a"], "b": row["option_b"],
        "c": row["option_c"], "d": row["option_d"],
        "correct": row["correct"],
        "image_path": row["image_path"],
    }


def shuffle_quiz(questions: List[Dict]) -> List[Dict]:
    """
    Deep shuffle: randomize question order AND re-label options
    so A/B/C/D positions are shuffled per question.
    """
    shuffled = list(questions)
    random.shuffle(shuffled)
    result = []
    for q in shuffled:
        opts = [('A', q['a']), ('B', q['b']), ('C', q['c']), ('D', q['d'])]
        correct_text = q[q['correct'].lower()]
        random.shuffle(opts)
        new_labels = ['A', 'B', 'C', 'D']
        new_q = {
            "question": q["question"],
            "image_path": q.get("image_path")
        }
        new_correct = None
        for i, (old_label, text) in enumerate(opts):
            label = new_labels[i]
            new_q[label.lower()] = text
            if text == correct_text:
                new_correct = label
        new_q["correct"] = new_correct
        result.append(new_q)
    return result


def is_admin_or_owner(chat_member) -> bool:
    """Check if a ChatMember has admin or owner privileges."""
    return isinstance(chat_member, (ChatMemberAdministrator, ChatMemberOwner))


# ═══════════════════════════════════════════════════════════════════
#  USER AUTH HELPERS
# ═══════════════════════════════════════════════════════════════════

async def ensure_user(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Register user if new, return False if banned."""
    user = update.effective_user
    if not user:
        return False
    await db.get_or_create_user(user.id, user.username or "", user.first_name or "")
    if await db.is_banned(user.id):
        await update.effective_message.reply_text("⛔ You are banned from using this bot.")
        return False
    return True


async def require_credits(update: Update, user_id: int, cost: int = CREDIT_COST_PER_QUIZ) -> bool:
    """Check and deduct a credit. Warns user if insufficient."""
    if await db.deduct_credit(user_id, cost):
        return True
    config = await db.get_admin_config()
    msg = (
        "❌ *Insufficient Credits!*\n\n"
        f"You need {cost} credit(s) for this action.\n"
        f"Contact the owner: {config['owner_contact']}\n"
        f"Join: {config['channel_plans']}"
    )
    await update.effective_message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)
    return False


async def build_help_text() -> str:
    """Build comprehensive help message from dynamic config."""
    config = await db.get_admin_config()
    return f"""
🧠 *Quiz Bot - Complete Guide*

*📝 Creating Quizzes*
1. `/create` - Start quiz creation wizard
2. Choose method: AI Prompt Builder or Image quiz
3. Select category: {', '.join(CATEGORIES)}
4. Each quiz costs {CREDIT_COST_PER_QUIZ} credit(s)

*🎮 Playing Quizzes*
• In groups: Only admins can run `/play <QuizCode>`
• Private: Use `/play <QuizCode>` directly
• Questions & options are shuffled every time!

*💰 Credit System*
• New users get {FREE_TRIAL_CREDITS} free credits
• Each quiz creation = {CREDIT_COST_PER_QUIZ} credit
• Run out? Contact {config['owner_contact']}
• Plans: {config['channel_plans']}

*🏆 Leaderboard*
• `/leaderboard <code>` - Quiz-specific rankings
• `/mystats` - Your performance stats

*📋 Other Commands*
`/help` - This guide
`/myquizzes` - Your created quizzes
`/credits` - Check your balance
`/admin` - Owner panel (password protected)

*👥 Group Play*
• Admins only: `/play <QuizCode>` in groups
• Each question has {QUIZ_TIME_LIMIT_SECONDS}s timer
• Real-time scoreboard after quiz
"""


# ═══════════════════════════════════════════════════════════════════
#  BASIC COMMAND HANDLERS
# ═══════════════════════════════════════════════════════════════════

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Welcome message with main menu buttons."""
    if not await ensure_user(update, context):
        return
    user = update.effective_user
    config = await db.get_admin_config()
    balance = await db.get_user_credits(user.id)
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("📚 Create a Quiz", callback_data="menu_create")],
        [InlineKeyboardButton("🎮 My Quizzes", callback_data="menu_myquizzes"),
         InlineKeyboardButton("💳 Credits", callback_data="menu_credits")],
        [InlineKeyboardButton("❓ Help", callback_data="menu_help")],
        [InlineKeyboardButton("📢 Updates Channel", url=config["channel_updates"]),
         InlineKeyboardButton("🛒 Buy Credits", url=config["channel_plans"])],
    ])
    await update.message.reply_text(
        f"👋 Welcome *{user.first_name}*!\n\n"
        f"🎯 I'm an advanced Quiz Bot.\n"
        f"💳 Aapke paas abhi *{balance}* credits hain.\n\n"
        f"Use /help to see all commands.",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=keyboard,
    )


async def menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle main menu buttons by sending the matching command hint or info."""
    query = update.callback_query
    await query.answer()
    action = query.data
    if action == "menu_create":
        await query.message.reply_text("Quiz banane ke liye /create bhejein.")
    elif action == "menu_myquizzes":
        await query.message.reply_text("Apne quizzes dekhne ke liye /myquizzes bhejein.")
    elif action == "menu_credits":
        await query.message.reply_text("Apne credits dekhne ke liye /credits bhejein.")
    elif action == "menu_help":
        await query.message.reply_text("Poori guide ke liye /help bhejein.")


async def set_bot_commands(application: Application):
    """Register the slash-command list shown in Telegram's Menu button."""
    await application.bot.set_my_commands([
        BotCommand("start", "Start the bot"),
        BotCommand("create", "Create a new quiz"),
        BotCommand("play", "Play a quiz by code"),
        BotCommand("export", "Export a quiz as HTML file"),
        BotCommand("autoplay", "Timed auto quiz in group (admins)"),
        BotCommand("stopquiz", "Stop running auto quiz (admins)"),
        BotCommand("myquizzes", "Your created quizzes"),
        BotCommand("credits", "Check your credits"),
        BotCommand("mystats", "Your performance stats"),
        BotCommand("leaderboard", "Global leaderboard"),
        BotCommand("help", "Full guide"),
    ] + UNIVERSAL_BOT_COMMANDS)


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show comprehensive help guide."""
    if not await ensure_user(update, context):
        return
    text = await build_help_text()
    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)


async def credits_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Check user's credit balance."""
    if not await ensure_user(update, context):
        return
    user_id = update.effective_user.id
    bal = await db.get_user_credits(user_id)
    await update.message.reply_text(
        f"💰 *Your Credit Balance:* `{bal}`\n\n"
        f"Each quiz creation costs {CREDIT_COST_PER_QUIZ} credit(s).",
        parse_mode=ParseMode.MARKDOWN
    )


async def my_quizzes(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """List quizzes created by the user, with Play and HTML buttons."""
    if not await ensure_user(update, context):
        return
    user_id = update.effective_user.id
    quizzes = await db.get_user_quizzes(user_id)
    if not quizzes:
        await update.message.reply_text("You haven't created any quizzes yet. Use /create to start!")
        return
    lines = ["📚 <b>Your Quizzes</b>\n"]
    keyboard = []
    for q in quizzes[:10]:
        lines.append(f"<code>{h(q['quiz_code'])}</code> · {h(q['title'])} "
                     f"({h(q['category'])}) · {q['play_count']} plays")
        keyboard.append([
            InlineKeyboardButton("▶ Play", callback_data=f"qz_play_{q['quiz_code']}"),
            InlineKeyboardButton("📄 HTML", callback_data=f"qz_exp_{q['quiz_code']}"),
        ])
    await update.message.reply_text(
        "\n".join(lines), parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(keyboard))


async def quiz_picker(update: Update, context: ContextTypes.DEFAULT_TYPE, action: str, title: str) -> None:
    """Show the user's quizzes as buttons, for commands that were sent without a code."""
    quizzes = await db.get_user_quizzes(update.effective_user.id)
    if not quizzes:
        await update.message.reply_text("Aapka koi quiz nahi hai. Pehle /create se banayein.")
        return
    keyboard = [[InlineKeyboardButton(f"{q['title'][:40]} · {q['quiz_code']}",
                                      callback_data=f"qz_{action}_{q['quiz_code']}")]
                for q in quizzes[:10]]
    await update.message.reply_text(title, parse_mode=ParseMode.HTML,
                                    reply_markup=InlineKeyboardMarkup(keyboard))


async def my_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show user's overall statistics."""
    if not await ensure_user(update, context):
        return
    user = await db.get_user(update.effective_user.id)
    total_q = user['total_quizzes_played']
    total_c = user['total_correct']
    accuracy = (total_c / max(total_q * 5, 1)) * 100
    await update.message.reply_text(
        f"📊 *Your Stats*\n\n"
        f"Quizzes Played: {total_q}\n"
        f"Correct Answers: {total_c}\n"
        f"Accuracy: {accuracy:.1f}%\n"
        f"Credits: {user['credits']}",
        parse_mode=ParseMode.MARKDOWN
    )


# ═══════════════════════════════════════════════════════════════════
#  GLOBAL LEADERBOARD
# ═══════════════════════════════════════════════════════════════════

async def global_leaderboard(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show global top performers."""
    if not await ensure_user(update, context):
        return
    top = await db.get_global_leaderboard(10)
    if not top:
        await update.message.reply_text("No one has played any quizzes yet!")
        return
    lines = ["🌍 *Global Leaderboard*\n"]
    for i, row in enumerate(top, 1):
        name = row['first_name'] or row['username'] or f"User{row['user_id']}"
        lines.append(f"{i}. {name} — {row['total_correct']} correct ({row['total_quizzes_played']} quizzes)")
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.MARKDOWN)


# ═══════════════════════════════════════════════════════════════════
#  /CREATE - QUIZ CREATION WIZARD
# ═══════════════════════════════════════════════════════════════════

AI_BATCH_SIZE = 10
AI_MAX_QUESTIONS = 200
AI_COUNTS = [10, 20, 30, 50, 100]
AI_LANGS = {
    "en": "English",
    "hi": "Hindi (Devanagari script)",
    "hg": "Hinglish (Hindi written in Roman letters)",
}


def build_ai_prompt(count: int, topic: Optional[str] = None, lang_label: str = "English") -> str:
    """Prompt in the same wording as the original one. Asks for the full count in one go."""
    topic_text = topic if topic else "[YOUR TOPIC]"
    lang_note = "" if lang_label == "English" else f"\nWrite the questions and options in {lang_label}.\n"
    return (
        f"Generate {count} multiple-choice questions about {topic_text} in this exact format:\n\n"
        "1. Question text?\n"
        "A) Option one\n"
        "B) Option two\n"
        "C) Option three\n"
        "D) Option four\n"
        "Answer: A\n\n"
        "2. Next question?\n"
        "A) Option one\n"
        "B) Option two\n"
        "C) Option three\n"
        "D) Option four\n"
        "Answer: C\n\n"
        f"Write all {count} questions in one reply, do not stop early. "
        "Rules: give plain text only, no extra text, no markdown. Spread the correct answers across A, B, C and D. "
        "Use only one correct option per question."
        + lang_note
    )


def _paste_intro(prompt: str, manual: bool) -> str:
    head = ("✏️ <b>Manual / AI Paste</b>\n"
            "Prompt mein <b>[YOUR TOPIC]</b> ki jagah apna topic likhkar copy karein.\n\n"
            if manual else
            "✅ <b>Prompt ready</b>\n"
            "Neeche wala prompt copy karke ChatGPT, Gemini ya Claude mein bhejein.\n\n")
    return (head + f"<pre>{h(prompt)}</pre>\n"
            "📥 AI ka jawab yahan paste karein (numbered format mein).\n"
            "Pura jawab ek saath paste karein. Lambi list ho to alag-alag messages mein bhi bhej sakte hain, bot sab jod dega.\n\n"
            "Target poora hone par <b>Done</b> dabayein.")


def _ai_session(user_id: int) -> dict:
    return user_sessions.setdefault(user_id, {})


def _ai_status_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Done - category chunein", callback_data="aidone")],
        [InlineKeyboardButton("🗑 Reset", callback_data="aireset"),
         InlineKeyboardButton("❌ Cancel", callback_data="aicancel")],
    ])


async def create_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Start the quiz creation wizard."""
    if not await ensure_user(update, context):
        return ConversationHandler.END
    user_id = update.effective_user.id
    credits = await db.get_user_credits(user_id)
    if credits < CREDIT_COST_PER_QUIZ:
        config = await db.get_admin_config()
        await update.message.reply_text(
            f"❌ You need at least {CREDIT_COST_PER_QUIZ} credit(s).\n"
            f"Contact: {config['owner_contact']}",
        )
        return ConversationHandler.END

    keyboard = [
        [InlineKeyboardButton("🧠 AI Prompt Builder (topic bot lega)", callback_data="create_ai")],
        [InlineKeyboardButton("✏️ Manual / AI Paste (topic aap likhenge)", callback_data="create_manual")],
        [InlineKeyboardButton("🖼 Image Quiz", callback_data="create_image")],
        [InlineKeyboardButton("❌ Cancel", callback_data="create_cancel")],
    ]
    await update.message.reply_text(
        "📝 <b>Quiz kaise banayein?</b>\n\n"
        f"💳 Cost: {CREDIT_COST_PER_QUIZ} credit\n"
        f"👛 Balance: <b>{credits}</b> credits",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode=ParseMode.HTML,
    )
    return AWAIT_AI_PROMPT


async def create_method_choice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle creation method selection from the create menu."""
    query = update.callback_query
    await query.answer()
    if query.data == "create_cancel":
        await query.edit_message_text("❌ Creation cancelled.")
        return ConversationHandler.END

    user_id = query.from_user.id
    if query.data == "create_ai":
        user_sessions[user_id] = {"method": "ai", "questions": [], "seen": set()}
        await query.edit_message_text(
            "🧠 <b>AI Prompt Builder</b>\n\n"
            "Topic type karein.\n"
            "<i>Example: Indian Constitution, Photosynthesis, Indian Contract Act</i>\n\n"
            "Cancel karne ke liye /cancel",
            parse_mode=ParseMode.HTML,
        )
        return AWAIT_AI_PROMPT

    if query.data == "create_manual":
        user_sessions[user_id] = {"method": "manual", "questions": [], "seen": set(), "topic": ""}
        keyboard = [[InlineKeyboardButton(f"{n} questions", callback_data=f"mancnt_{n}")] for n in AI_COUNTS]
        keyboard.append([InlineKeyboardButton("❌ Cancel", callback_data="aicancel")])
        await query.edit_message_text(
            "✏️ <b>Manual / AI Paste</b>\n\nKitne questions chahiye?",
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=ParseMode.HTML,
        )
        return AWAIT_AI_OPTIONS

    if query.data == "create_image":
        user_sessions[user_id] = {"method": "image"}
        await query.edit_message_text(
            "🖼 <b>Image Quiz</b>\n\n"
            "Pehle wo <b>image</b> bhejein jisme question hai.\n"
            "Phir 4 options aur correct answer poochunga.",
            parse_mode=ParseMode.HTML,
        )
        return AWAIT_IMAGE_QUIZ_QUESTION

    return AWAIT_AI_PROMPT


async def handle_ai_topic(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Step 1: receive topic, then ask how many questions."""
    if not await ensure_user(update, context):
        return ConversationHandler.END
    user_id = update.effective_user.id
    topic = " ".join(update.message.text.split())
    if len(topic) < 3 or len(topic) > 200:
        await update.message.reply_text("Topic 3 se 200 characters ke beech hona chahiye. Phir se likhein.")
        return AWAIT_AI_PROMPT

    session = _ai_session(user_id)
    session.update({"method": "ai", "topic": topic, "questions": [], "seen": set()})

    keyboard = [
        [InlineKeyboardButton(f"{n} questions", callback_data=f"aicnt_{n}")]
        for n in AI_COUNTS
    ]
    keyboard.append([InlineKeyboardButton("❌ Cancel", callback_data="aicancel")])
    await update.message.reply_text(
        f"🎯 Topic: <b>{h(topic)}</b>\n\nKitne questions chahiye?",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode=ParseMode.HTML,
    )
    return AWAIT_AI_OPTIONS


async def ai_option_choice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Step 2 + 3: count, then language. Then show the ready prompt."""
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    session = _ai_session(user_id)
    if query.data == "aicancel":
        user_sessions.pop(user_id, None)
        await query.edit_message_text("❌ Quiz creation cancelled.")
        return ConversationHandler.END

    if query.data.startswith("mancnt_"):
        count = int(query.data.split("_")[1])
        session.update({"method": "manual", "topic": "", "count": count,
                        "questions": session.get("questions", []), "seen": session.get("seen", set())})
        prompt = build_ai_prompt(count)
        await query.edit_message_text(_paste_intro(prompt, manual=True), parse_mode=ParseMode.HTML)
        return AWAIT_AI_PASTE

    if "topic" not in session:
        await query.edit_message_text("Session khatam ho gaya. /create se dobara shuru karein.")
        return ConversationHandler.END

    if query.data.startswith("aicnt_"):
        session["count"] = int(query.data.split("_")[1])
        keyboard = [
            [InlineKeyboardButton(label, callback_data=f"ailang_{code}")]
            for code, label in AI_LANGS.items()
        ]
        keyboard.append([InlineKeyboardButton("❌ Cancel", callback_data="aicancel")])
        await query.edit_message_text(
            f"🎯 Topic: <b>{h(session['topic'])}</b>\n"
            f"🔢 Questions: <b>{session['count']}</b>\n\nLanguage chunein:",
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=ParseMode.HTML,
        )
        return AWAIT_AI_OPTIONS

    if query.data.startswith("ailang_"):
        lang_label = AI_LANGS.get(query.data.split("_", 1)[1], "English")
        prompt = build_ai_prompt(session["count"], session["topic"], lang_label)
        session["lang_label"] = lang_label
        await query.edit_message_text(_paste_intro(prompt, manual=False), parse_mode=ParseMode.HTML)
        return AWAIT_AI_PASTE

    return AWAIT_AI_OPTIONS


async def ai_paste_received(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Step 4: parse a pasted batch, add to session, keep collecting until Done."""
    user_id = update.effective_user.id
    session = _ai_session(user_id)
    if "topic" not in session:
        await update.message.reply_text("Session khatam ho gaya. /create se dobara shuru karein.")
        return ConversationHandler.END

    parsed = parse_quiz_from_text(update.message.text or "")
    if not parsed:
        await update.message.reply_text(
            "❌ Ye format samajh nahi aaya. AI ka jawab is format mein hona chahiye:\n\n"
            "<pre>Q: question text\nA) option\nB) option\nC) option\nD) option\nAnswer: A</pre>\n"
            "Ek question ke baad ek blank line honi chahiye.",
            parse_mode=ParseMode.HTML,
        )
        return AWAIT_AI_PASTE

    questions = session["questions"]
    seen = session["seen"]
    added = dupes = 0
    for q in parsed:
        if len(questions) >= AI_MAX_QUESTIONS:
            break
        key = " ".join(q["question"].lower().split())
        if key in seen:
            dupes += 1
            continue
        seen.add(key)
        questions.append(q)
        added += 1

    total = len(questions)
    target = session["count"]
    lines = [f"✅ <b>+{added}</b> questions add hue  ·  Total: <b>{total}/{target}</b>"]
    if dupes:
        lines.append(f"♻️ {dupes} duplicate skip kiye")
    if total >= AI_MAX_QUESTIONS:
        lines.append(f"⚠️ Maximum {AI_MAX_QUESTIONS} questions ho gaye.")
    elif total >= target:
        lines.append("🎯 Target poora ho gaya!")
    else:
        lines.append("➕ Aur batch paste karein, ya AI ko <b>next</b> likhein.")

    await update.message.reply_text(
        "\n".join(lines), reply_markup=_ai_status_keyboard(), parse_mode=ParseMode.HTML)
    return AWAIT_AI_PASTE


async def ai_paste_buttons(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    session = _ai_session(user_id)

    if query.data == "aicancel":
        user_sessions.pop(user_id, None)
        await query.edit_message_text("❌ Quiz creation cancelled.")
        return ConversationHandler.END

    if query.data == "aireset":
        session["questions"] = []
        session["seen"] = set()
        await query.edit_message_text(
            "🗑 Reset ho gaya. Naya AI jawab paste karein.\n"
            f"Topic: <b>{h(session.get('topic', ''))}</b>",
            parse_mode=ParseMode.HTML)
        return AWAIT_AI_PASTE

    if query.data == "aidone":
        if not session.get("questions"):
            await query.answer("Abhi koi question nahi hai. Pehle AI ka jawab paste karein.", show_alert=True)
            return AWAIT_AI_PASTE
        await query.edit_message_text(
            f"🎉 <b>{len(session['questions'])}</b> questions ready!", parse_mode=ParseMode.HTML)
        return await ask_category(update, context)

    return AWAIT_AI_PASTE


async def ai_done_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/done works the same as the Done button."""
    user_id = update.effective_user.id
    session = _ai_session(user_id)
    if not session.get("questions"):
        await update.message.reply_text("Abhi koi question nahi hai. Pehle AI ka jawab paste karein.")
        return AWAIT_AI_PASTE
    return await ask_category(update, context)


async def handle_image_question(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Receive image for image quiz."""
    if not await ensure_user(update, context):
        return ConversationHandler.END
    user_id = update.effective_user.id

    if not update.message.photo:
        await update.message.reply_text("Please send a photo.")
        return AWAIT_IMAGE_QUIZ_QUESTION

    photo = update.message.photo[-1]
    file_obj = await context.bot.get_file(photo.file_id)
    file_bytes = io.BytesIO()
    await file_obj.download_to_memory(file_bytes)
    file_bytes.seek(0)

    # Compress the image
    compressed = await compress_image(file_bytes.read())

    # Save to disk
    filename = f"quiz_img_{user_id}_{int(datetime.utcnow().timestamp())}.jpg"
    filepath = os.path.join(UPLOAD_DIR, filename)
    async with aiofiles.open(filepath, 'wb') as f:
        await f.write(compressed)

    user_sessions[user_id] = {
        "image_path": filepath,
        "method": "create_image"
    }

    await update.message.reply_text(
        "✅ Image saved! Now send the *question text* for this image.",
        parse_mode=ParseMode.MARKDOWN
    )
    return AWAIT_IMAGE_QUIZ_OPTIONS


async def handle_image_options(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Receive question text, then ask for 4 options."""
    if not await ensure_user(update, context):
        return ConversationHandler.END
    user_id = update.effective_user.id
    user_sessions.setdefault(user_id, {})["question_text"] = update.message.text

    await update.message.reply_text(
        "Now send the 4 options in this exact format:\n\n"
        "A) First option\n"
        "B) Second option\n"
        "C) Third option\n"
        "D) Fourth option"
    )
    return AWAIT_IMAGE_QUIZ_ANSWER


async def handle_image_answer(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Parse options and ask for correct answer."""
    if not await ensure_user(update, context):
        return ConversationHandler.END
    user_id = update.effective_user.id
    text = update.message.text

    opts = {}
    for line in text.strip().split('\n'):
        line = line.strip()
        m = re.match(r'^([A-Da-d])[:.)]\s*(.*)', line)
        if m:
            opts[m.group(1).upper()] = m.group(2).strip()

    if len(opts) != 4:
        await update.message.reply_text(
            "❌ Need exactly 4 options (A, B, C, D). Try again:\n"
            "A) ...\nB) ...\nC) ...\nD) ..."
        )
        return AWAIT_IMAGE_QUIZ_ANSWER

    user_sessions.setdefault(user_id, {})["options"] = opts

    await update.message.reply_text(
        "Which is the correct answer? Reply with just: A, B, C, or D"
    )
    return AWAIT_IMAGE_CORRECT_ANSWER


async def handle_image_correct_answer(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Receive correct answer letter, build question, ask for category."""
    if not await ensure_user(update, context):
        return ConversationHandler.END
    user_id = update.effective_user.id
    answer = update.message.text.strip().upper()

    if answer not in ('A', 'B', 'C', 'D'):
        await update.message.reply_text("❌ Must be A, B, C, or D. Try again.")
        return AWAIT_IMAGE_CORRECT_ANSWER

    session = user_sessions[user_id]
    opts = session["options"]
    questions = [{
        "question": session.get("question_text", "Image Question"),
        "a": opts['A'], "b": opts['B'], "c": opts['C'], "d": opts['D'],
        "correct": answer,
        "image_path": session.get("image_path")
    }]
    user_sessions.setdefault(user_id, {})["questions"] = questions

    await update.message.reply_text("✅ Question built! Now choose a category.")
    return await ask_category(update, context)


async def ask_category(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Step 1 of finishing: ask the quiz name (then description, then category)."""
    user_id = update.effective_user.id
    session = user_sessions.get(user_id, {})
    if "questions" not in session:
        return ConversationHandler.END
    session["stage"] = "name"
    await update.effective_message.reply_text(
        f"✅ <b>{len(session['questions'])} question(s)</b> ready!\n\n"
        "📝 Quiz ka <b>naam</b> likhein (jaise: <i>CA Foundation Cash Flow Test 1</i>).\n"
        "Default naam chahiye to /skip bhejein.",
        parse_mode=ParseMode.HTML)
    return AWAIT_QUIZ_NAME


async def handle_quiz_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Store the quiz name, then ask for a description."""
    user_id = update.effective_user.id
    session = user_sessions.get(user_id)
    if session is None or "questions" not in session:
        await update.message.reply_text("Session khatam ho gaya. /create se dobara shuru karein.")
        return ConversationHandler.END
    name = (update.message.text or "").strip()[:80]
    if name:
        session["title"] = name
    session["stage"] = "desc"
    await update.message.reply_text(
        "🗒 Ab <b>description</b> likhein (kaunsa chapter, kitna time, kis ke liye).\n"
        "Nahi chahiye to /skip bhejein.",
        parse_mode=ParseMode.HTML)
    return AWAIT_QUIZ_DESC


async def handle_quiz_desc(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Store the description, then show the category menu."""
    user_id = update.effective_user.id
    session = user_sessions.get(user_id)
    if session is None or "questions" not in session:
        await update.message.reply_text("Session khatam ho gaya. /create se dobara shuru karein.")
        return ConversationHandler.END
    session["description"] = (update.message.text or "").strip()[:300]
    session["stage"] = "done"
    return await show_category_menu(update, context)


async def skip_quiz_step(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/skip while asked for the name or the description: keep the default and move on."""
    user_id = update.effective_user.id
    session = user_sessions.get(user_id)
    if session is None or "questions" not in session:
        await update.message.reply_text("Session khatam ho gaya. /create se dobara shuru karein.")
        return ConversationHandler.END
    if session.get("stage") == "name":
        session["stage"] = "desc"
        await update.message.reply_text(
            "🗒 Ab <b>description</b> likhein, ya /skip bhejein.", parse_mode=ParseMode.HTML)
        return AWAIT_QUIZ_DESC
    return await show_category_menu(update, context)


async def show_category_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Step 2: category buttons."""
    user_id = update.effective_user.id
    session = user_sessions.get(user_id, {})
    if "questions" not in session:
        return ConversationHandler.END

    keyboard = [
        [InlineKeyboardButton(cat, callback_data=f"cat_{cat}")]
        for cat in CATEGORIES
    ]
    keyboard.append([InlineKeyboardButton("❌ Cancel", callback_data="cat_cancel")])

    await update.effective_message.reply_text(
        f"✅ *{len(session['questions'])} question(s)* ready!\n\n"
        "Now choose a *category*:",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode=ParseMode.MARKDOWN
    )
    return AWAIT_QUIZ_CATEGORY


async def handle_category_choice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Receive category selection, finalize quiz creation."""
    query = update.callback_query
    await query.answer()
    
    if query.data == "cat_cancel":
        await query.edit_message_text("❌ Quiz creation cancelled.")
        return ConversationHandler.END

    category = query.data.replace("cat_", "")
    user_id = query.from_user.id
    session = user_sessions.get(user_id, {})
    questions = session.get("questions", [])
    title = session.get("title") or session.get("topic") or f"Quiz by {query.from_user.first_name}"
    description = session.get("description", "")

    # Deduct credit
    if not await require_credits(query, user_id):
        return ConversationHandler.END

    # Save to database
    topic = session.get("topic") or ""
    quiz_code = await db.create_quiz(user_id, category, title, questions, description, topic)
    if quiz_code:
        await send_quiz_backup(getattr(context, "bot", None), quiz_code, title, description, topic, category, questions)

    if quiz_code:
        await query.edit_message_text(
            f"✅ <b>Quiz Created Successfully!</b>\n\n"
            f"📝 Name: {h(title)}\n"
            f"📌 Code: <code>{h(quiz_code)}</code>\n"
            f"📂 Category: {h(category)}\n"
            f"❓ Questions: {len(questions)}\n\n"
            f"Share this code with others to play!\n"
            f"Group admins: <code>/play {h(quiz_code)}</code>\n"
            f"HTML file ke liye: <code>/export {h(quiz_code)}</code>",
            parse_mode=ParseMode.HTML
        )
    else:
        await query.edit_message_text("❌ Failed to create quiz. Invalid category?")

    # Cleanup session
    user_sessions.pop(user_id, None)
    return ConversationHandler.END


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Cancel any ongoing conversation."""
    user_id = update.effective_user.id
    user_sessions.pop(user_id, None)
    await update.message.reply_text("❌ Operation cancelled.")
    return ConversationHandler.END


# ═══════════════════════════════════════════════════════════════════
#  /PLAY - QUIZ PLAYBACK SYSTEM
# ═══════════════════════════════════════════════════════════════════

async def play_quiz(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Play a quiz.
    
    In groups: Only admins/owner can trigger.
    In private: Any user can play their own quizzes.
    """
    if not await ensure_user(update, context):
        return

    user_id = update.effective_user.id
    chat = update.effective_chat
    args = context.args

    if not args:
        if chat.type == "private":
            await quiz_picker(update, context, "play", "🎮 Kaunsa quiz khelna hai?")
            return
        await update.message.reply_text("Usage: `/play <QuizCode>`\nExample: `/play #QZ7A3B`", parse_mode=ParseMode.MARKDOWN)
        return

    quiz_code = args[0].strip().upper()
    if not quiz_code.startswith(QUIZ_CODE_PREFIX):
        quiz_code = f"{QUIZ_CODE_PREFIX}{quiz_code}"

    # Fetch quiz
    quiz = await db.get_quiz(quiz_code)
    if not quiz:
        await update.message.reply_text(f"❌ Quiz `{quiz_code}` not found.", parse_mode=ParseMode.MARKDOWN)
        return

    # Group admin check
    if chat.type in ("group", "supergroup"):
        try:
            member = await chat.get_member(user_id)
            if not (is_admin_or_owner(member) or user_id == OWNER_ID):
                await update.message.reply_text(
                    "⛔ Only group *administrators* or the *bot owner* can start quizzes in groups.\n"
                    "Ask an admin to run `/play`.",
                    parse_mode=ParseMode.MARKDOWN
                )
                return
        except Exception:
            await update.message.reply_text("⛔ Permission check failed. Are you an admin?")
            return

    # Fetch and shuffle questions
    questions = await db.get_quiz_questions(quiz_code)
    if not questions:
        await update.message.reply_text("❌ This quiz has no questions.")
        return

    shuffled = shuffle_quiz([norm_question(q) for q in questions])
    await db.increment_play_count(quiz_code)

    # Every chat (group or private): native Telegram quiz polls
    if context.chat_data.get("native_running"):
        await update.message.reply_text(
            "⚠️ Is group mein ek quiz pehle se chal raha hai. /stopquiz se rokein.")
        return
    interval = DEFAULT_OPEN
    if len(args) > 1 and args[1].isdigit():
        interval = int(args[1])
    await start_native_game(context.application, chat.id, quiz_code,
                            quiz["title"], shuffled, interval, context.chat_data,
                            topic=_row_get(quiz, "topic"), category=quiz["category"])
    return

    # Initialize game state
    game_key = f"game_{chat.id}_{quiz_code}"
    context.chat_data[game_key] = {
        "questions": shuffled,
        "current": 0,
        "scores": {},
        "quiz_code": quiz_code,
        "title": quiz["title"],
        "total": len(shuffled)
    }

    # Send first question
    await send_question(update, context, chat.id, quiz_code, shuffled, 0)


async def send_question(update: Update, context: ContextTypes.DEFAULT_TYPE,
                        chat_id: int, quiz_code: str, questions: List[Dict],
                        index: int):
    """Send a quiz question with inline answer buttons (HTML styled)."""
    if index >= len(questions):
        await end_quiz(update, context, chat_id, quiz_code)
        return

    q = questions[index]
    total = len(questions)
    filled = round(((index + 1) / total) * 10)
    progress = "▰" * filled + "▱" * (10 - filled)
    quiz = await db.get_quiz(quiz_code)
    card_head = html_question(
        quiz["title"] if quiz else "Quiz",
        _row_get(quiz, "topic") if quiz else "",
        quiz["category"] if quiz else "",
        index + 1, q["question"])

    keyboard = [
        [InlineKeyboardButton(f"{letter}  ·  {q[letter.lower()][:40]}",
                              callback_data=f"ans_{quiz_code}_{index}_{letter}")]
        for letter in ("A", "B", "C", "D")
    ]
    text = (
        f"{card_head}\n\n"
        f"🧠 Question {index + 1} of {total}  {progress}\n"
        f"⏳ Ek option chuniye"
    )

    if q.get("image_path") and os.path.exists(q["image_path"]):
        async with aiofiles.open(q["image_path"], 'rb') as f:
            img_bytes = await f.read()
        await context.bot.send_photo(
            chat_id=chat_id,
            photo=io.BytesIO(img_bytes),
            caption=text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=ParseMode.HTML
        )
    else:
        await context.bot.send_message(
            chat_id=chat_id,
            text=text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=ParseMode.HTML
        )


async def handle_answer(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Process answer callback and advance to next question."""
    query = update.callback_query
    await query.answer()

    data = query.data.split("_")
    # Format: ans_{quiz_code}_{index}_{chosen_letter}
    if len(data) < 4:
        await query.edit_message_text("❌ Invalid response.")
        return

    prefix = data[0]
    quiz_code = data[1]
    q_index = int(data[2])
    chosen = data[3]

    chat_id = query.message.chat_id
    user_id = query.from_user.id
    game_key = f"game_{chat_id}_{quiz_code}"
    game = context.chat_data.get(game_key)

    # Auto-timed game: answers are ephemeral toasts, the question message stays as is
    if game and game.get("auto"):
        if q_index != game["current"]:
            await query.answer("⏰ Time up for this question!", show_alert=False)
            return
        if user_id in game["answered"]:
            await query.answer("Aap is question ka jawab de chuke hain.", show_alert=False)
            return
        game["answered"].add(user_id)
        q = game["questions"][q_index]
        if chosen == q["correct"]:
            game["scores"][user_id] = game["scores"].get(user_id, 0) + 1
            await query.answer("✅ Sahi jawab!", show_alert=False)
        else:
            game["scores"].setdefault(user_id, 0)
            await query.answer("❌ Galat jawab!", show_alert=False)
        return

    if not game or q_index != game["current"]:
        await query.edit_message_text("⏳ This question has expired or already been answered!")
        return

    # Check answer
    q = game["questions"][q_index]
    is_correct = chosen == q["correct"]

    # Track score
    if user_id not in game["scores"]:
        game["scores"][user_id] = 0
    if is_correct:
        game["scores"][user_id] += 1

    # Update message to show result
    correct_text = q[q["correct"].lower()]
    chosen_text = q[chosen.lower()] if chosen in ('A','B','C','D') else "?"

    if is_correct:
        reply = f"🎉 <b>Sahi jawab!</b>  ({h(chosen)}) {h(chosen_text)}"
    else:
        reply = (
            f"❌ <b>Galat jawab</b>  (you: {h(chosen)}) {h(chosen_text)}\n"
            f"✅ <b>Sahi: {h(q['correct'])}) {h(correct_text)}</b>"
        )

    await query.edit_message_text(reply, parse_mode=ParseMode.HTML)

    # Advance to next question
    game["current"] += 1
    await asyncio.sleep(0.8)
    await send_question(update, context, chat_id, quiz_code,
                        game["questions"], game["current"])


async def end_quiz(update: Update, context: ContextTypes.DEFAULT_TYPE,
                   chat_id: int, quiz_code: str):
    """Show final scores and leaderboard."""

    game_key = f"game_{chat_id}_{quiz_code}"
    game = context.chat_data.pop(game_key, None)
    context.chat_data.pop(f"auto_running_{chat_id}", None)

    if not game:
        return

    scores = game["scores"]
    total = game["total"]

    # Save scores in database
    for uid, score in scores.items():
        await db.record_score(uid, quiz_code, score, total)

    # No answers
    if not scores:
        await context.bot.send_message(chat_id, "😴 Kisi ne bhi jawab nahi diya!")
        return

    # Sort scores
    sorted_scores = sorted(scores.items(), key=lambda x: -x[1])
    medals = ["🥇", "🥈", "🥉"]

    lines = [
        "🏁 <b>Quiz Over!</b>",
        f"📘 <i>{h(game['title'])}</i>",
        "━━━━━━━━━━━━━━━━━━━━",
    ]
    for i, (uid, score) in enumerate(sorted_scores):
        try:
            member = await context.bot.get_chat_member(chat_id, uid)
            name = member.user.first_name or f"User{uid}"
        except Exception:
            name = f"User{uid}"
        medal = medals[i] if i < 3 else f"{i+1}."
        lines.append(f"{medal} {h(name)} — <b>{score}/{total}</b>")

    db_top = await db.get_leaderboard(quiz_code, 5)
    if len(db_top) > len(sorted_scores):
        lines.append("\n📊 <b>All-Time Leaderboard</b>")
        for i, row in enumerate(db_top[:5], 1):
            name = row['first_name'] or row['username'] or f"User{row['user_id']}"
            lines.append(f"{i}. {h(name)} — {row['score']}/{row['total']}")

    await context.bot.send_message(
        chat_id,
        "\n".join(lines),
        parse_mode=ParseMode.HTML
    )

async def auto_send_question(bot, chat_id: int, quiz_code: str,
                             questions: List[Dict], index: int):
    """Send one question for an auto-timed game (no Update object needed)."""
    q = questions[index]
    keyboard = [
        [InlineKeyboardButton(f"{L}) {q[L.lower()][:40]}", callback_data=f"ans_{quiz_code}_{index}_{L}")]
        for L in ("A", "B", "C", "D")
    ]
    text = f"⏱ <b>Q{index+1}/{len(questions)}:</b> {h(q['question'])}"
    if q.get("image_path") and os.path.exists(q["image_path"]):
        async with aiofiles.open(q["image_path"], 'rb') as f:
            img_bytes = await f.read()
        await bot.send_photo(chat_id=chat_id, photo=io.BytesIO(img_bytes), caption=text,
                             reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.HTML)
    else:
        await bot.send_message(chat_id=chat_id, text=text,
                               reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.HTML)


async def auto_game_runner(context: ContextTypes.DEFAULT_TYPE, chat_id: int,
                           quiz_code: str, game_key: str, game: dict):
    """Background loop: send a question, wait, reveal answer, next. Ends with leaderboard."""
    interval = game["interval"]
    while context.chat_data.get(game_key) is game:
        idx = game["current"]
        if idx >= game["total"]:
            break
        game["answered"] = set()
        await auto_send_question(context.bot, chat_id, quiz_code, game["questions"], idx)
        await asyncio.sleep(interval)
        if context.chat_data.get(game_key) is not game:
            return  # stopped by /stopquiz
        q = game["questions"][idx]
        correct_text = q[q["correct"].lower()]
        await context.bot.send_message(
            chat_id,
            f"⏰ <b>Time up!</b> Sahi jawab: <b>{q['correct']}) {h(correct_text)}</b>",
            parse_mode=ParseMode.HTML
        )
        game["current"] += 1
        await asyncio.sleep(3)

    if context.chat_data.get(game_key) is game:
        await end_quiz(None, context, chat_id, quiz_code)


async def autoplay_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/autoplay <QuizCode> [seconds] - group admins start a timed auto quiz."""
    if not await ensure_user(update, context):
        return
    chat = update.effective_chat
    user_id = update.effective_user.id

    if chat.type not in ("group", "supergroup"):
        await update.message.reply_text("Ye command group mein use karein.")
        return

    args = context.args
    if not args:
        await update.message.reply_text(
            "Usage: `/autoplay <QuizCode> [seconds]`\nExample: `/autoplay QZ7A3B 30`",
            parse_mode=ParseMode.MARKDOWN)
        return

    try:
        member = await chat.get_member(user_id)
        if not (is_admin_or_owner(member) or user_id == OWNER_ID):
            await update.message.reply_text("⛔ Sirf group admins auto quiz chala sakte hain.")
            return
    except Exception:
        await update.message.reply_text("⛔ Permission check failed.")
        return

    quiz_code = args[0].strip().upper()
    if not quiz_code.startswith(QUIZ_CODE_PREFIX):
        quiz_code = f"{QUIZ_CODE_PREFIX}{quiz_code}"

    try:
        interval = int(args[1]) if len(args) > 1 else 30
    except ValueError:
        interval = 30
    interval = max(10, min(interval, 300))

    quiz = await db.get_quiz(quiz_code)
    if not quiz:
        await update.message.reply_text(f"❌ Quiz `{quiz_code}` nahi mila.", parse_mode=ParseMode.MARKDOWN)
        return

    game_key = f"game_{chat.id}_{quiz_code}"
    running_key = f"auto_running_{chat.id}"
    if context.chat_data.get(running_key):
        await update.message.reply_text("⚠️ Is group mein ek quiz pehle se chal raha hai. /stopquiz se rokein.")
        return

    questions = await db.get_quiz_questions(quiz_code)
    if not questions:
        await update.message.reply_text("❌ Is quiz mein koi question nahi hai.")
        return

    shuffled = shuffle_quiz([norm_question(q) for q in questions])
    await db.increment_play_count(quiz_code)

    game = {
        "auto": True,
        "questions": shuffled,
        "current": 0,
        "scores": {},
        "answered": set(),
        "quiz_code": quiz_code,
        "title": quiz["title"],
        "total": len(shuffled),
        "interval": interval,
    }
    context.chat_data[game_key] = game
    context.chat_data[running_key] = game_key

    await update.message.reply_text(
        f"🤖 *{quiz['title']}* shuru! {len(shuffled)} questions, har {interval} second mein ek.\n"
        f"Button dabakar jawab dein. Rokne ke liye /stopquiz",
        parse_mode=ParseMode.MARKDOWN)

    game["task"] = asyncio.create_task(
        auto_game_runner(context, chat.id, quiz_code, game_key, game))


async def prepare_quiz_export(quiz_code: str, user_id: int):
    """Return (error_html, None) or (None, (html_bytes, filename, caption))."""
    quiz = await db.get_quiz(quiz_code)
    if not quiz:
        return f"❌ Quiz {h(quiz_code)} nahi mila.", None
    privileged = user_id == OWNER_ID or user_id in ADMIN_IDS or quiz["creator_id"] == user_id
    if not privileged and await db.has_exported(user_id, quiz_code):
        return ("⛔ Is quiz ki export aap pehle hi le chuke hain. "
                "Normal users ko har quiz ek hi baar export milti hai."), None
    rows = await db.get_quiz_questions(quiz_code)
    if not rows:
        return "❌ Is quiz mein koi question nahi hai.", None
    questions = [norm_question(r) for r in rows]
    desc = quiz["description"] if "description" in quiz.keys() else ""
    page = build_quiz_html(quiz["title"], quiz["category"], quiz_code, questions, desc or "")
    caption = (f"📄 <b>{h(quiz['title'])}</b>\n"
               f"❓ {len(questions)} questions · {h(quiz_code)}\n"
               "File browser mein kholen aur khud quiz karein.")
    if not privileged:
        await db.mark_exported(user_id, quiz_code)
    return None, (page.encode("utf-8"), safe_filename(quiz_code), caption)


async def export_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/export <QuizCode> sends the playable HTML file. Without a code, shows buttons."""
    if not await ensure_user(update, context):
        return
    if not context.args:
        await quiz_picker(update, context, "exp", "📄 Kis quiz ki HTML file chahiye?")
        return
    quiz_code = context.args[0].strip().upper()
    if not quiz_code.startswith(QUIZ_CODE_PREFIX):
        quiz_code = f"{QUIZ_CODE_PREFIX}{quiz_code}"
    err, payload = await prepare_quiz_export(quiz_code, update.effective_user.id)
    if err:
        await update.message.reply_text(err, parse_mode=ParseMode.HTML)
        return
    data, filename, caption = payload
    await update.message.reply_document(
        document=io.BytesIO(data), filename=filename,
        caption=caption, parse_mode=ParseMode.HTML)


async def quiz_action_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Buttons from /myquizzes, /play and /export: qz_play_<code> or qz_exp_<code>."""
    query = update.callback_query
    await query.answer()
    _, action, quiz_code = query.data.split("_", 2)
    user = query.from_user
    if action == "exp":
        err, payload = await prepare_quiz_export(quiz_code, user.id)
        if err:
            await query.message.reply_text(err, parse_mode=ParseMode.HTML)
            return
        data, filename, caption = payload
        await context.bot.send_document(
            chat_id=query.message.chat_id, document=io.BytesIO(data),
            filename=filename, caption=caption, parse_mode=ParseMode.HTML)
    elif action == "play":
        fake_update = SimpleNamespace(
            effective_user=user, effective_chat=query.message.chat,
            effective_message=query.message, message=query.message)
        fake_context = SimpleNamespace(
            args=[quiz_code], bot=context.bot, bot_data=context.bot_data,
            chat_data=context.chat_data, user_data=context.user_data,
            application=context.application)
        await play_quiz(fake_update, fake_context)


async def stopquiz_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/stopquiz - group admins stop the running auto quiz and show scores."""
    chat = update.effective_chat
    user_id = update.effective_user.id
    if context.chat_data.get("native_running"):
        try:
            member = await chat.get_member(user_id)
            if not (is_admin_or_owner(member) or user_id == OWNER_ID):
                await update.message.reply_text("⛔ Sirf group admins ise rok sakte hain.")
                return
        except Exception:
            await update.message.reply_text("⛔ Permission check failed.")
            return
        await stop_native_game(context.application, chat.id, context.chat_data)
        return
    running_key = f"auto_running_{chat.id}"
    game_key = context.chat_data.get(running_key)
    if not game_key:
        await update.message.reply_text("Is group mein koi auto quiz nahi chal raha.")
        return

    try:
        member = await chat.get_member(user_id)
        if not (is_admin_or_owner(member) or user_id == OWNER_ID):
            await update.message.reply_text("⛔ Sirf group admins ise rok sakte hain.")
            return
    except Exception:
        await update.message.reply_text("⛔ Permission check failed.")
        return

    game = context.chat_data.get(game_key)
    context.chat_data.pop(running_key, None)
    if game:
        task = game.get("task")
        if task and not task.done():
            task.cancel()
        quiz_code = game["quiz_code"]
        await update.message.reply_text("🛑 Quiz rok diya gaya. Final scores:")
        await end_quiz(None, context, chat.id, quiz_code)


async def quiz_leaderboard_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show leaderboard for a specific quiz via /leaderboard <code>."""
    if not await ensure_user(update, context):
        return
    args = context.args
    if not args:
        await update.message.reply_text("Usage: `/leaderboard <QuizCode>`", parse_mode=ParseMode.MARKDOWN)
        return

    quiz_code = args[0].strip().upper()
    if not quiz_code.startswith(QUIZ_CODE_PREFIX):
        quiz_code = f"{QUIZ_CODE_PREFIX}{quiz_code}"

    top = await db.get_leaderboard(quiz_code, 10)
    if not top:
        await update.message.reply_text(f"No scores recorded for `{quiz_code}` yet.", parse_mode=ParseMode.MARKDOWN)
        return

    lines = [f"🏆 *Leaderboard: `{quiz_code}`*\n"]
    for i, row in enumerate(top, 1):
        name = row['first_name'] or row['username'] or f"User{row['user_id']}"
        lines.append(f"{i}. {name} — {row['score']}/{row['total']}")
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.MARKDOWN)


# ═══════════════════════════════════════════════════════════════════
#  /ADMIN - DYNAMIC ADMIN PANEL
# ═══════════════════════════════════════════════════════════════════

async def admin_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Enter admin panel with password authentication."""
    if not await ensure_user(update, context):
        return ConversationHandler.END

    # Trusted admin IDs (OWNER_ID + ADMIN_IDS in .env) open the panel directly, no password.
    if update.effective_user.id in ADMIN_IDS:
        context.user_data["admin_authenticated"] = True
        await update.message.reply_text(
            "✅ <b>Admin Panel</b>\nChoose an action below:",
            reply_markup=admin_main_keyboard(),
            parse_mode=ParseMode.HTML
        )
        return AWAIT_ADMIN_ACTION

    await update.message.reply_text(
        "🔐 *Admin Authentication Required*\n\nPlease enter the admin password:",
        parse_mode=ParseMode.MARKDOWN
    )
    return AWAIT_ADMIN_PASSWORD


async def admin_auth(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Verify admin password."""
    password = update.message.text.strip()
    if password != ADMIN_PASSWORD:
        await update.message.reply_text("❌ *Incorrect password!* Access denied.", parse_mode=ParseMode.MARKDOWN)
        return ConversationHandler.END

    # Authenticate - store in context
    context.user_data["admin_authenticated"] = True

    await update.message.reply_text(
        "✅ *Access Granted!* Welcome to the Admin Panel.\n\n"
        "Choose an action below:",
        reply_markup=admin_main_keyboard(),
        parse_mode=ParseMode.MARKDOWN
    )
    return AWAIT_ADMIN_ACTION


def admin_main_keyboard() -> InlineKeyboardMarkup:
    """Build the main admin panel inline keyboard."""
    keyboard = [
        [InlineKeyboardButton("👤 Change Owner Contact", callback_data="admin_contact")],
        [InlineKeyboardButton("📢 Update Channel Links", callback_data="admin_channels")],
        [InlineKeyboardButton("🤖 AI Settings", callback_data="admin_ai")],
        [InlineKeyboardButton("💾 Backup Channel", callback_data="admin_backup")],
        [InlineKeyboardButton("💰 Manage User Credits", callback_data="admin_credits")],
        [InlineKeyboardButton("🚫 Ban/Unban User", callback_data="admin_ban")],
        [InlineKeyboardButton("📊 View Admin Config", callback_data="admin_view")],
        [InlineKeyboardButton("🚪 Logout", callback_data="admin_logout")]
    ]
    return InlineKeyboardMarkup(keyboard)



async def resolve_ai():
    """Current AI provider, key and model: admin panel (DB) first, .env as fallback."""
    cfg = await db.get_admin_config()
    provider = (cfg["ai_provider"] or AI_PROVIDER or "anthropic").lower()
    if provider not in PROVIDERS:
        provider = "anthropic"
    env_keys = {"anthropic": ANTHROPIC_API_KEY, "gemini": GEMINI_API_KEY, "groq": GROQ_API_KEY}
    keys = split_keys(cfg[f"ai_key_{provider}"] or "") or split_keys(env_keys[provider] or "")
    model = (cfg[f"ai_model_{provider}"] or "").strip()
    if not model and provider == "anthropic":
        model = AI_MODEL
    return provider, keys, (model or default_model(provider))


def _mask(key: str) -> str:
    keys = split_keys(key or "")
    if not keys:
        return "❌ not set"
    tails = ", ".join(f"…{k[-4:]}" if len(k) > 4 else "set" for k in keys)
    return f"✅ {len(keys)} key(s): {tails}"


async def ai_settings_view(query_or_message, edit: bool = True):
    cfg = await db.get_admin_config()
    provider, _keys, model = await resolve_ai()
    lines = [f"🤖 <b>AI Settings</b>", f"Active provider: <b>{h(PROVIDERS[provider]['label'])}</b>",
             f"Model: <code>{h(model)}</code>", ""]
    for p, meta in PROVIDERS.items():
        k = cfg[f"ai_key_{p}"] or {"anthropic": ANTHROPIC_API_KEY, "gemini": GEMINI_API_KEY, "groq": GROQ_API_KEY}[p]
        lines.append(f"• {h(meta['label'])}: {_mask(k)}")
    lines.append("\nKey ya model badalne ke liye buttons dabayein. Ek se zyada key ho to comma ya nayi line "
                 "se alag karke bhejein, ek key khatam hone par bot agli key use karega. Key message delete kar dein.")
    kb = [
        [InlineKeyboardButton(("✅ " if p == provider else "") + f"Use {meta['label']}", callback_data=f"aiuse_{p}")]
        for p, meta in PROVIDERS.items()
    ]
    kb += [[InlineKeyboardButton(f"🔑 Set {meta['label']} key", callback_data=f"aikey_{p}")]
           for p, meta in PROVIDERS.items()]
    kb.append([InlineKeyboardButton("🧠 Set model (active provider)", callback_data="aimodel")])
    kb.append([InlineKeyboardButton("🔙 Back", callback_data="admin_back")])
    text = "\n".join(lines)
    markup = InlineKeyboardMarkup(kb)
    if edit:
        await query_or_message.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.HTML)
    else:
        await query_or_message.reply_text(text, reply_markup=markup, parse_mode=ParseMode.HTML)


async def admin_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle all admin panel callback queries."""
    query = update.callback_query
    await query.answer()

    if not context.user_data.get("admin_authenticated"):
        await query.edit_message_text("⛔ Session expired. Use /admin again.")
        return ConversationHandler.END

    action = query.data

    if action == "admin_logout":
        context.user_data["admin_authenticated"] = False
        await query.edit_message_text("🚪 Logged out of admin panel.")
        return ConversationHandler.END

    elif action == "admin_view":
        config = await db.get_admin_config()
        text = (
            "📋 *Current Admin Configuration*\n\n"
            f"👤 Owner Contact: `{config['owner_contact']}`\n"
            f"📢 Plans Channel: {config['channel_plans']}\n"
            f"📢 Updates Channel: {config['channel_updates']}\n"
            f"💬 Support Group: {config['channel_support']}\n"
            f"🔐 Force Sub Channel: {config['force_sub_channel']}"
        )
        await query.edit_message_text(text, reply_markup=admin_main_keyboard(), parse_mode=ParseMode.MARKDOWN)
        return AWAIT_ADMIN_ACTION

    elif action == "admin_contact":
        await query.edit_message_text(
            "👤 Send the new owner contact (e.g., `@username` or user ID):",
            parse_mode=ParseMode.MARKDOWN
        )
        context.user_data["admin_field"] = "owner_contact"
        return AWAIT_ADMIN_CONFIG_VALUE

    elif action == "admin_channels":
        keyboard = [
            [InlineKeyboardButton("📢 Plans Channel", callback_data="cfg_channel_plans")],
            [InlineKeyboardButton("📢 Updates Channel", callback_data="cfg_channel_updates")],
            [InlineKeyboardButton("💬 Support Group", callback_data="cfg_channel_support")],
            [InlineKeyboardButton("🔐 Force Subscribe", callback_data="cfg_force_sub_channel")],
            [InlineKeyboardButton("🔙 Back", callback_data="admin_back")]
        ]
        await query.edit_message_text(
            "📢 *Select which channel to update:*",
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=ParseMode.MARKDOWN
        )
        return AWAIT_ADMIN_ACTION

    elif action.startswith("cfg_"):
        field = action.replace("cfg_", "")
        field_map = {
            "channel_plans": "📢 Plans Channel URL",
            "channel_updates": "📢 Updates Channel URL",
            "channel_support": "💬 Support Group URL",
            "force_sub_channel": "🔐 Force Subscribe Channel URL"
        }
        await query.edit_message_text(
            f"{field_map.get(field, 'URL')}\n\nSend the new URL/link:",
            parse_mode=ParseMode.MARKDOWN
        )
        context.user_data["admin_field"] = field
        return AWAIT_ADMIN_CONFIG_VALUE

    elif action == "admin_backup":
        current = await get_backup_channel()
        await query.edit_message_text(
            "💾 <b>Backup Channel</b>\n"
            f"Abhi: <code>{h(current or 'not set')}</code>\n\n"
            "Channel ka ID bhejein (<code>-100...</code>) ya username (<code>@name</code>).\n"
            "Band karne ke liye <code>off</code> bhejein.\n\n"
            "Bot ko us channel mein admin banana zaroori hai.",
            parse_mode=ParseMode.HTML)
        context.user_data["admin_field"] = "backup_channel"
        return AWAIT_ADMIN_CONFIG_VALUE

    elif action == "admin_ai":
        await ai_settings_view(query)
        return AWAIT_ADMIN_ACTION

    elif action.startswith("aiuse_"):
        prov = action.replace("aiuse_", "", 1)
        if prov in PROVIDERS:
            await db.update_admin_config(ai_provider=prov)
        await ai_settings_view(query)
        return AWAIT_ADMIN_ACTION

    elif action.startswith("aikey_"):
        prov = action.replace("aikey_", "", 1)
        if prov not in PROVIDERS:
            return AWAIT_ADMIN_ACTION
        await query.edit_message_text(
            f"🔑 {PROVIDERS[prov]['label']} ki API key bhejein.\n"
            "Bhejne ke baad message turant delete kar dein.")
        context.user_data["admin_field"] = f"ai_key_{prov}"
        return AWAIT_ADMIN_CONFIG_VALUE

    elif action == "aimodel":
        prov, _, _ = await resolve_ai()
        await query.edit_message_text(
            f"🧠 {PROVIDERS[prov]['label']} ka model name bhejein.\n"
            f"Default: <code>{PROVIDERS[prov]['default_model']}</code>",
            parse_mode=ParseMode.HTML)
        context.user_data["admin_field"] = f"ai_model_{prov}"
        return AWAIT_ADMIN_CONFIG_VALUE

    elif action == "admin_back":
        await query.edit_message_text(
            "✅ Admin Panel:",
            reply_markup=admin_main_keyboard(),
            parse_mode=ParseMode.MARKDOWN
        )
        return AWAIT_ADMIN_ACTION

    elif action == "admin_credits":
        await query.edit_message_text(
            "💰 *Credit Management*\n\n"
            "Send the user ID of the target user:",
            parse_mode=ParseMode.MARKDOWN
        )
        return AWAIT_ADMIN_CREDIT_USER

    elif action == "admin_ban":
        await query.edit_message_text(
            "🚫 *Ban/Unban User*\n\n"
            "Send the user ID to ban/unban:",
            parse_mode=ParseMode.MARKDOWN
        )
        context.user_data["admin_ban_action"] = True
        return AWAIT_ADMIN_CREDIT_USER

    return AWAIT_ADMIN_ACTION


async def admin_config_value(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Receive new config value and update."""
    field = context.user_data.get("admin_field")
    if not field:
        await update.message.reply_text("❌ Session error. Use /admin again.")
        return ConversationHandler.END

    value = update.message.text.strip()
    if field == "backup_channel" and value.lower() != "off" and not is_valid_channel(value):
        await update.message.reply_text(
            "❌ Ye valid channel nahin lagta. ID <code>-100...</code> ya <code>@username</code> bhejein, "
            "ya <code>off</code>.", parse_mode=ParseMode.HTML)
        return AWAIT_ADMIN_CONFIG_VALUE
    await db.update_admin_config(**{field: value})

    if field.startswith("ai_key_"):
        try:
            await update.message.delete()
        except Exception:
            pass
        context.user_data.pop("admin_field", None)
        await update.message.reply_text(
            f"✅ Key save ho gayi: {_mask(value)}\n\nAdmin panel:",
            reply_markup=admin_main_keyboard())
        return AWAIT_ADMIN_ACTION

    config = await db.get_admin_config()
    await update.message.reply_text(
        f"✅ *Updated!*\n\n`{field}` = `{config[field]}`\n\nReturning to admin panel...",
        reply_markup=admin_main_keyboard(),
        parse_mode=ParseMode.MARKDOWN
    )
    return AWAIT_ADMIN_ACTION


async def admin_credit_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Receive target user ID for credit/ban management."""
    try:
        target_id = int(update.message.text.strip())
    except ValueError:
        await update.message.reply_text("❌ Invalid user ID. Must be a number.")
        return AWAIT_ADMIN_CREDIT_USER

    context.user_data["admin_target_user"] = target_id

    if context.user_data.get("admin_ban_action"):
        user = await db.get_user(target_id)
        if user and user["is_banned"]:
            await db.set_ban(target_id, False)
            await update.message.reply_text(f"✅ Unbanned user `{target_id}`.", reply_markup=admin_main_keyboard(), parse_mode=ParseMode.MARKDOWN)
        else:
            await db.set_ban(target_id, True)
            await update.message.reply_text(f"✅ Banned user `{target_id}`.", reply_markup=admin_main_keyboard(), parse_mode=ParseMode.MARKDOWN)
        context.user_data.pop("admin_ban_action", None)
        return AWAIT_ADMIN_ACTION

    await update.message.reply_text(
        f"Target user: `{target_id}`\n\n"
        "Enter amount to *add* (positive) or *remove* (negative), "
        "or type `reset` to set to 0:",
        parse_mode=ParseMode.MARKDOWN
    )
    return AWAIT_ADMIN_CREDIT_AMOUNT


async def admin_credit_amount(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Apply credit adjustment."""
    target_id = context.user_data.get("admin_target_user")
    text = update.message.text.strip().lower()

    if text == "reset":
        await db.set_credits(target_id, 0)
        msg = f"✅ Reset credits for `{target_id}` to 0."
    else:
        try:
            amount = int(text)
        except ValueError:
            await update.message.reply_text("❌ Enter a number (positive/negative) or `reset`.")
            return AWAIT_ADMIN_CREDIT_AMOUNT

        if amount >= 0:
            await db.add_credits(target_id, amount)
            msg = f"✅ Added {amount} credits to `{target_id}`."
        else:
            # Remove credits by deducting the absolute value
            await db.add_credits(target_id, amount)  # amount is negative
            msg = f"✅ Removed {abs(amount)} credits from `{target_id}`."

    new_bal = await db.get_user_credits(target_id)
    msg += f"\nNew balance: `{new_bal}`"
    await update.message.reply_text(msg, reply_markup=admin_main_keyboard(), parse_mode=ParseMode.MARKDOWN)
    return AWAIT_ADMIN_ACTION


async def admin_fallback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Fallback handler for admin text input."""
    await update.message.reply_text("Please use the admin panel buttons.", reply_markup=admin_main_keyboard())
    return AWAIT_ADMIN_ACTION


# ═══════════════════════════════════════════════════════════════════
#  MAIN APPLICATION SETUP
# ═══════════════════════════════════════════════════════════════════

def build_create_conversation_handler() -> ConversationHandler:
    """Build the quiz creation conversation handler."""
    return ConversationHandler(
        entry_points=[CommandHandler("create", create_start)],
        states={
            AWAIT_AI_PROMPT: [
                CallbackQueryHandler(create_method_choice, pattern=r"^create_"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_ai_topic),
            ],
            AWAIT_AI_OPTIONS: [
                CallbackQueryHandler(ai_option_choice, pattern=r"^(ai|man)cnt_|^ailang_|^aicancel$"),
            ],
            AWAIT_AI_PASTE: [
                CallbackQueryHandler(ai_paste_buttons, pattern=r"^ai(done|reset|cancel)$"),
                CommandHandler("done", ai_done_command),
                MessageHandler(filters.TEXT & ~filters.COMMAND, ai_paste_received),
            ],
            AWAIT_IMAGE_QUIZ_QUESTION: [
                MessageHandler(filters.PHOTO, handle_image_question),
            ],
            AWAIT_IMAGE_QUIZ_OPTIONS: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_image_options),
            ],
            AWAIT_IMAGE_QUIZ_ANSWER: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_image_answer),
            ],
            AWAIT_IMAGE_CORRECT_ANSWER: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_image_correct_answer),
            ],
            AWAIT_QUIZ_NAME: [
                CommandHandler("skip", skip_quiz_step),
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_quiz_name),
            ],
            AWAIT_QUIZ_DESC: [
                CommandHandler("skip", skip_quiz_step),
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_quiz_desc),
            ],
            AWAIT_QUIZ_CATEGORY: [
                CallbackQueryHandler(handle_category_choice, pattern=r"^cat_"),
            ],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
        name="quiz_creation",
        persistent=False,
    )



# ═══════════════════════════════════════════════════════════════════
#  /GENERATE - OWNER: CHAPTER-WISE QUESTIONS WITH AI (button driven)
# ═══════════════════════════════════════════════════════════════════

GEN_EXAM, GEN_LEVEL, GEN_SUBJECT, GEN_CUSTOM_SUBJECT, GEN_CHAPTER, GEN_COUNT = range(100, 106)
GEN_COUNTS = [10, 20, 30, 50]


async def generate_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("⛔ Ye command sirf admins ke liye hai.")
        return ConversationHandler.END
    _prov, _keys, _model = await resolve_ai()
    if not _keys:
        await update.message.reply_text(
            f"⚠️ {PROVIDERS[_prov]['label']} ki key set nahi hai. Admin panel > AI Settings mein daalein "
            "ya server .env mein key daal kar restart karein.",
            parse_mode=ParseMode.HTML)
        return ConversationHandler.END
    context.user_data.clear()
    keyboard = [[InlineKeyboardButton(EX.EXAMS[k]["name"], callback_data=f"gen_ex_{k}")]
                for k in EX.exam_keys()]
    keyboard.append([InlineKeyboardButton("❌ Cancel", callback_data="gen_cancel")])
    await update.message.reply_text(
        "🤖 <b>Chapter-wise quiz generator</b>\nPehle exam chuniye:",
        parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(keyboard))
    return GEN_EXAM


async def gen_cancel_cb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.callback_query.answer()
    context.user_data.clear()
    await update.callback_query.edit_message_text("❌ Generator band kar diya.")
    return ConversationHandler.END


async def gen_pick_exam(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    key = query.data.replace("gen_ex_", "", 1)
    context.user_data["gen_exam"] = key
    lvls = EX.levels(key)
    keyboard = [[InlineKeyboardButton(lv, callback_data=f"gen_lv_{i}")] for i, lv in enumerate(lvls)]
    await query.edit_message_text(
        f"📘 <b>{h(EX.EXAMS[key]['name'])}</b>\nLevel chuniye:",
        parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(keyboard))
    return GEN_LEVEL


async def gen_pick_level(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    key = context.user_data["gen_exam"]
    level = EX.levels(key)[int(query.data.replace("gen_lv_", "", 1))]
    context.user_data["gen_level"] = level
    subs = EX.subjects(key, level)
    if not subs:
        await query.edit_message_text(
            f"📗 <b>{h(EX.label(key, level))}</b>\nSubject type karein (jaise: Auditing):",
            parse_mode=ParseMode.HTML)
        return GEN_CUSTOM_SUBJECT
    keyboard = [[InlineKeyboardButton(sb[:60], callback_data=f"gen_sb_{i}")] for i, sb in enumerate(subs)]
    keyboard.append([InlineKeyboardButton("✏️ Custom subject", callback_data="gen_sbc")])
    await query.edit_message_text(
        f"📗 <b>{h(EX.label(key, level))}</b>\nSubject chuniye:",
        parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(keyboard))
    return GEN_SUBJECT


async def gen_pick_subject(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if query.data == "gen_sbc":
        await query.edit_message_text("✏️ Subject type karein:")
        return GEN_CUSTOM_SUBJECT
    key, level = context.user_data["gen_exam"], context.user_data["gen_level"]
    subject = EX.subjects(key, level)[int(query.data.replace("gen_sb_", "", 1))]
    context.user_data["gen_subject"] = subject
    await query.edit_message_text(
        f"📙 <b>{h(subject)}</b>\nAb <b>chapter ka naam</b> type karein "
        "(jaise: Business Cycles):", parse_mode=ParseMode.HTML)
    return GEN_CHAPTER


async def gen_custom_subject(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["gen_subject"] = (update.message.text or "").strip()[:80]
    await update.message.reply_text(
        "Ab <b>chapter ka naam</b> type karein (jaise: Business Cycles):", parse_mode=ParseMode.HTML)
    return GEN_CHAPTER


async def gen_chapter(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chapter = (update.message.text or "").strip()[:80]
    if not chapter:
        await update.message.reply_text("Chapter ka naam type karein.")
        return GEN_CHAPTER
    context.user_data["gen_chapter"] = chapter
    keyboard = [[InlineKeyboardButton(f"{n} questions", callback_data=f"gen_n_{n}")] for n in GEN_COUNTS]
    keyboard.append([InlineKeyboardButton("❌ Cancel", callback_data="gen_cancel")])
    await update.message.reply_text(
        f"📝 Chapter: <b>{h(chapter)}</b>\nKitne questions banayein?",
        parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(keyboard))
    return GEN_COUNT


async def gen_count(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    count = int(query.data.replace("gen_n_", "", 1))
    ud = context.user_data
    key, level = ud["gen_exam"], ud["gen_level"]
    subject, chapter = ud["gen_subject"], ud["gen_chapter"]
    exam_name = EX.EXAMS[key]["name"]
    await query.edit_message_text(f"⏳ {count} questions bana raha hoon… ({h(chapter)})", parse_mode=ParseMode.HTML)

    try:
        _prov, _keys, _model = await resolve_ai()
        raw = None
        last_err = None
        for idx, _key in enumerate(_keys, 1):
            try:
                raw = await generate_chapter_questions(exam_name, level, subject, chapter, count,
                                                       _prov, _key, _model)
                break
            except AIError as e:
                last_err = e
                if not e.retryable:
                    raise
                log.warning("AI key %d/%d failed (%s), trying next", idx, len(_keys), e)
        if raw is None:
            raise last_err or AIError("Koi AI key kaam nahin kar rahi.")
    except AIError as e:
        await query.message.reply_text(f"❌ {h(str(e))}", parse_mode=ParseMode.HTML)
        ud.clear()
        return ConversationHandler.END
    except Exception:
        log.exception("generation failed")
        await query.message.reply_text("❌ AI call fail ho gaya. Thodi der baad dobara try karein.")
        ud.clear()
        return ConversationHandler.END

    questions = parse_quiz_from_text(raw) or []
    if not questions:
        await query.message.reply_text("❌ AI ka jawab samajh nahi aaya. Dobara try karein.")
        ud.clear()
        return ConversationHandler.END

    pool = EX.label(key, level)
    title = pool
    quiz_code = await db.create_quiz(
        query.from_user.id, EX.category_for(key), title, questions[:count],
        description=subject, topic=chapter)
    if not quiz_code:
        await query.message.reply_text("❌ Quiz save nahi hua.")
        ud.clear()
        return ConversationHandler.END
    await send_quiz_backup(getattr(context, "bot", None), quiz_code, title, subject, chapter, EX.category_for(key), questions[:count])
    await db.set_universal(quiz_code, pool)
    ud.clear()
    await query.message.reply_text(
        f"✅ <b>Ho gaya!</b>\n"
        f"📌 Code: <code>{h(quiz_code)}</code>\n"
        f"🎓 Pool: <b>{h(pool)}</b>\n"
        f"📙 {h(subject)} → <i>{h(chapter)}</i>\n"
        f"❓ {min(len(questions), count)} questions\n\n"
        "Group ke /schedule mein ye pool chun kar auto quiz chala sakte hain.",
        parse_mode=ParseMode.HTML)
    return ConversationHandler.END


def build_generate_conversation_handler() -> ConversationHandler:
    return ConversationHandler(
        entry_points=[CommandHandler("generate", generate_start)],
        states={
            GEN_EXAM: [CallbackQueryHandler(gen_pick_exam, pattern=r"^gen_ex_"),
                       CallbackQueryHandler(gen_cancel_cb, pattern=r"^gen_cancel$")],
            GEN_LEVEL: [CallbackQueryHandler(gen_pick_level, pattern=r"^gen_lv_")],
            GEN_SUBJECT: [CallbackQueryHandler(gen_pick_subject, pattern=r"^gen_(sb_|sbc)")],
            GEN_CUSTOM_SUBJECT: [MessageHandler(filters.TEXT & ~filters.COMMAND, gen_custom_subject),
                                 CallbackQueryHandler(gen_pick_subject, pattern=r"^gen_(sb_|sbc)")],
            GEN_CHAPTER: [MessageHandler(filters.TEXT & ~filters.COMMAND, gen_chapter)],
            GEN_COUNT: [CallbackQueryHandler(gen_count, pattern=r"^gen_n_"),
                        CallbackQueryHandler(gen_cancel_cb, pattern=r"^gen_cancel$")],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
        name="generate_quiz",
        persistent=False,
    )


def build_admin_conversation_handler() -> ConversationHandler:
    """Build the admin panel conversation handler."""
    return ConversationHandler(
        entry_points=[CommandHandler("admin", admin_panel)],
        states={
            AWAIT_ADMIN_PASSWORD: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, admin_auth),
            ],
            AWAIT_ADMIN_ACTION: [
                CallbackQueryHandler(admin_callback_handler, pattern=r"^admin_"),
                CallbackQueryHandler(admin_callback_handler, pattern=r"^cfg_"),
                CallbackQueryHandler(admin_callback_handler, pattern=r"^(aiuse_|aikey_|aimodel$)"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, admin_fallback),
            ],
            AWAIT_ADMIN_CONFIG_VALUE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, admin_config_value),
            ],
            AWAIT_ADMIN_CREDIT_USER: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, admin_credit_user),
            ],
            AWAIT_ADMIN_CREDIT_AMOUNT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, admin_credit_amount),
            ],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
        name="admin_panel",
        persistent=False,
    )


async def post_init(application: Application):
    """Initialize database on startup."""
    await db.connect()
    await set_bot_commands(application)
    await start_scheduler(application)
    print("✅ Database initialized. Bot is ready.")


if __name__ == "__main__":
    app = Application.builder() \
        .token(BOT_TOKEN) \
        .post_init(post_init) \
        .connect_timeout(20) \
        .read_timeout(30) \
        .write_timeout(30) \
        .pool_timeout(20) \
        .concurrent_updates(True) \
        .build()

    # Basic commands
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(menu_callback, pattern=r"^menu_"))
    app.add_handler(CallbackQueryHandler(quiz_action_callback, pattern=r"^qz_(play|exp)_"))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("credits", credits_command))
    app.add_handler(CommandHandler("myquizzes", my_quizzes))
    app.add_handler(CommandHandler("mystats", my_stats))
    app.add_handler(CommandHandler("leaderboard", global_leaderboard))
    app.add_handler(CommandHandler("lb", quiz_leaderboard_command))
    app.add_handler(CommandHandler("leaderboard_code", quiz_leaderboard_command))

    # Play command
    app.add_handler(CommandHandler("play", play_quiz))
    app.add_handler(PollAnswerHandler(poll_answer_handler))
    app.add_handler(CommandHandler("autoplay", autoplay_command))
    app.add_handler(CommandHandler("stopquiz", stopquiz_command))
    app.add_handler(CommandHandler("export", export_command))

    # Answer callback handler
    app.add_handler(
        CallbackQueryHandler(handle_answer, pattern=r"^ans_")
    )

    # Universal pool + group scheduler
    register_universal_handlers(app)

    # Conversation handlers
    app.add_handler(build_create_conversation_handler())
    app.add_handler(build_admin_conversation_handler())
    app.add_handler(build_generate_conversation_handler())

    print("🚀 Quiz Bot is running...")
    app.run_polling(drop_pending_updates=True)
