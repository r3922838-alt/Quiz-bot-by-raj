"""
Universal quiz pool + group auto-scheduler.

- Owner tags quizzes as universal with an exam name (CA Foundation, JEE, ...).
- Group admins pick an exam and an interval (5-60 min) with /schedule.
- A background loop posts one question per interval, reveals the answer
  after REVEAL_AFTER seconds and posts a group leaderboard.
- Each group moves through the exam pool by question id, so questions do not
  repeat until the pool wraps around.
"""
import asyncio
import html
import io
import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone

import aiofiles
from telegram import (
    BotCommand, ChatMemberAdministrator, ChatMemberOwner,
    InlineKeyboardButton, InlineKeyboardMarkup, Update,
)
from telegram.constants import ParseMode
from telegram.error import BadRequest, Forbidden, TelegramError
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes

from config import OWNER_ID, QUIZ_CODE_PREFIX
from database import db
from card import html_question, poll_question

log = logging.getLogger("universal")

IST = timezone(timedelta(hours=5, minutes=30))
INTERVALS = [5, 10, 15, 20, 30, 40, 60]
REVEAL_AFTER = 60          # seconds members get to answer
WINDOW_START, WINDOW_END = 8, 23   # posts only between these hours (IST)
TICK_SECONDS = 15
ANSWERS_KEY = "universal_open_questions"
POLLS_KEY = "universal_polls"
STYLE_BUTTONS = "buttons"
STYLE_POLL = "poll"
LETTERS = ("A", "B", "C", "D")
MEDALS = ("🥇", "🥈", "🥉")
GROUP_TYPES = ("group", "supergroup")


def h(value) -> str:
    return html.escape(str(value or ""), quote=False)


def _ist(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, IST)


def _day(ts: float) -> str:
    return _ist(ts).strftime("%Y-%m-%d")


def in_window(ts: float) -> bool:
    return WINDOW_START <= _ist(ts).hour < WINDOW_END


def next_window_start(ts: float) -> float:
    d = _ist(ts)
    start = d.replace(hour=WINDOW_START, minute=0, second=0, microsecond=0)
    if d.hour >= WINDOW_END:
        start += timedelta(days=1)
    return start.timestamp()


async def _is_group_admin(bot, chat_id: int, user_id: int) -> bool:
    if user_id == OWNER_ID:
        return True
    try:
        member = await bot.get_chat_member(chat_id, user_id)
        return isinstance(member, (ChatMemberAdministrator, ChatMemberOwner))
    except Exception:  # network or permission errors: treat as non-admin
        return False


# ═══════════════════════════════════════════════════════════════════
#  POSTING + REVEALING
# ═══════════════════════════════════════════════════════════════════

def _question_html(exam: str, row, question_text: str) -> str:
    footer = (f"⏳ <b>{REVEAL_AFTER} sec</b> mein jawab dein. Ek hi baar mauka milega.\n"
              f"🏷 {h(exam)}")
    return html_question(row["quiz_title"], row["quiz_topic"], row["quiz_category"],
                         0, question_text, footer=footer).replace("<b>0. ", "<b>")


async def _post_question(bot, chat_id: int, exam: str, row):
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton(
            f"{letter}  ·  {row['option_' + letter.lower()][:44]}",
            callback_data=f"uans_{row['id']}_{letter}")]
        for letter in LETTERS
    ])
    text = _question_html(exam, row, row["question_text"])
    if row["image_path"] and os.path.exists(row["image_path"]):
        async with aiofiles.open(row["image_path"], "rb") as f:
            data = await f.read()
        return await bot.send_photo(
            chat_id, photo=io.BytesIO(data), caption=text,
            parse_mode=ParseMode.HTML, reply_markup=keyboard)
    return await bot.send_message(
        chat_id, text, parse_mode=ParseMode.HTML, reply_markup=keyboard)


async def _pick_question(sched, exam: str):
    """Next question for the group. With rotate ON, subjects take turns; each subject keeps its own cursor."""
    cursors = json.loads(sched["cursors"] or "{}")
    subjects = await db.exam_subjects(exam) if sched["rotate"] else []
    if len(subjects) < 2:
        row = await db.next_universal_question(exam, sched["last_question_id"])
        return row, cursors, (row["subject"] if row is not None and "subject" in row.keys() else "")
    last = sched["last_subject"]
    start = subjects.index(last) + 1 if last in subjects else 0
    for subject in subjects[start:] + subjects[:start]:
        row = await db.next_universal_question_in_subject(exam, subject, int(cursors.get(subject, 0)))
        if row is not None:
            cursors[subject] = row["id"]
            return row, cursors, subject
    return None, cursors, last


async def _post_poll(bot, chat_id: int, exam: str, row):
    if row["image_path"] and os.path.exists(row["image_path"]):
        async with aiofiles.open(row["image_path"], "rb") as f:
            data = await f.read()
        await bot.send_photo(chat_id, photo=io.BytesIO(data), caption=f"🏷 {exam}")
    question = poll_question(row["quiz_title"], row["quiz_topic"], row["quiz_category"],
                             1, row["question_text"])
    options = [row["option_a"][:100], row["option_b"][:100],
               row["option_c"][:100], row["option_d"][:100]]
    return await bot.send_poll(
        chat_id, question=question, options=options, type="quiz",
        correct_option_id=LETTERS.index(row["correct"]), is_anonymous=False,
        open_period=REVEAL_AFTER)


async def _post_next(app: Application, sched) -> None:
    bot = app.bot
    now = time.time()
    chat_id = sched["chat_id"]

    if not in_window(now):
        await db.update_schedule(chat_id, next_run=next_window_start(now))
        return

    row, cursors, subject = await _pick_question(sched, sched["exam"])
    if row is None:
        # Pool is empty for this exam right now; check again in 30 min.
        await db.update_schedule(chat_id, next_run=now + 1800)
        return

    poll_style = sched["style"] == STYLE_POLL
    try:
        if poll_style:
            sent = await _post_poll(bot, chat_id, sched["exam"], row)
        else:
            sent = await _post_question(bot, chat_id, sched["exam"], row)
    except Forbidden:
        log.warning("Bot has no access to %s, disabling schedule", chat_id)
        await db.update_schedule(chat_id, enabled=0)
        return
    except TelegramError as exc:
        msg = str(exc).lower()
        if "chat not found" in msg or "kicked" in msg or "forbidden" in msg:
            await db.update_schedule(chat_id, enabled=0)
            return
        log.warning("Skipping question %s in %s: %s", row["id"], chat_id, exc)
    else:
        if poll_style:
            app.bot_data.setdefault(POLLS_KEY, {})[sent.poll.id] = {
                "chat_id": chat_id,
                "correct": LETTERS.index(row["correct"]),
                "users": set(),
            }
        else:
            app.bot_data.setdefault(ANSWERS_KEY, {})[row["id"]] = {
                "chat_id": chat_id,
                "message_id": sent.message_id,
                "reveal_at": now + REVEAL_AFTER,
                "users": set(),
                "correct": 0,
                "wrong": 0,
            }

    await db.update_schedule(
        chat_id,
        last_question_id=row["id"],
        last_subject=subject or sched["last_subject"],
        cursors=json.dumps(cursors),
        next_run=now + sched["interval_min"] * 60,
    )


async def universal_poll_answer(update, context) -> bool:
    """Score a vote on a scheduled group quiz poll. Returns True if the poll was ours."""
    answer = update.poll_answer
    info = context.bot_data.get(POLLS_KEY, {}).get(answer.poll_id)
    if info is None or not answer.option_ids:
        return info is not None
    uid = answer.user.id
    if uid in info["users"]:
        return True
    info["users"].add(uid)
    correct = answer.option_ids[0] == info["correct"]
    await db.record_universal_answer(
        info["chat_id"], uid, answer.user.first_name or "User", correct, _day(time.time()))
    return True


async def _reveal(app: Application, question_id: int, entry: dict) -> None:
    bot = app.bot
    chat_id = entry["chat_id"]
    row = await db.get_question(question_id)
    if row is None:
        return

    letter = row["correct"]
    correct_text = row["option_" + letter.lower()]
    c, w = entry["correct"], entry["wrong"]

    if entry.get("message_id"):
        try:
            await bot.edit_message_reply_markup(chat_id, entry["message_id"], reply_markup=None)
        except TelegramError:
            pass

    text = (
        f"✅ <b>Sahi jawab: {letter}) {h(correct_text)}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"👥 Jawab diye: <b>{c + w}</b>  ·  🎯 Sahi: <b>{c}</b>  ·  ❌ Galat: <b>{w}</b>"
    )

    board = await db.universal_board(chat_id, 3)
    if board:
        lines = [
            f"{MEDALS[i]} {h(r['first_name'] or 'User')} — {r['correct']} sahi"
            for i, r in enumerate(board)
        ]
        text += "\n\n🏆 <b>Group Leaderboard</b>\n" + "\n".join(lines)

    try:
        await bot.send_message(chat_id, text, parse_mode=ParseMode.HTML)
    except TelegramError as exc:
        log.warning("Reveal failed in %s: %s", chat_id, exc)


async def _send_winner_reports(app: Application, now: float) -> None:
    """Daily top 3 at window end; weekly top 5 on Sunday window end."""
    local = _ist(now)
    if local.hour < WINDOW_END:
        return
    today = _day(now)
    week_key = f"{local.isocalendar().year}-W{local.isocalendar().week:02d}"
    is_sunday = local.weekday() == 6

    for chat_id in await db.groups_active_on(today):
        try:
            sched = await db.get_schedule(chat_id)
            if sched is None or sched["last_daily_report"] != today:
                rows = await db.daily_board(chat_id, today, 3)
                if rows:
                    lines = [f"{MEDALS[i]} {h(r['first_name'] or 'User')} — <b>{r['correct']}</b> sahi / {r['attempts']}"
                             for i, r in enumerate(rows)]
                    await app.bot.send_message(
                        chat_id,
                        f"🏆 <b>Aaj ke Top Scorers</b>\n📅 {today}\n━━━━━━━━━━━━━━━━━━━━\n"
                        + "\n".join(lines)
                        + "\n\n🔥 Kal phir milte hain!",
                        parse_mode=ParseMode.HTML)
                await db.update_schedule(chat_id, last_daily_report=today)

            if is_sunday and (sched is None or sched["last_weekly_report"] != week_key):
                since = _day(now - 6 * 86400)
                rows = await db.weekly_board(chat_id, since, 5)
                if rows:
                    lines = [f"{MEDALS[i] if i < 3 else str(i + 1) + '.'} {h(r['first_name'] or 'User')} — "
                             f"<b>{r['correct']}</b> sahi / {r['attempts']}"
                             for i, r in enumerate(rows)]
                    await app.bot.send_message(
                        chat_id,
                        f"👑 <b>Weekly Champions</b>\n📅 {since} se {today} tak\n━━━━━━━━━━━━━━━━━━━━\n"
                        + "\n".join(lines),
                        parse_mode=ParseMode.HTML)
                await db.update_schedule(chat_id, last_weekly_report=week_key)
        except TelegramError as exc:
            log.warning("Winner report failed in %s: %s", chat_id, exc)


async def _tick(app: Application) -> None:
    now = time.time()
    store = app.bot_data.setdefault(ANSWERS_KEY, {})

    for qid, entry in list(store.items()):
        if entry["reveal_at"] <= now:
            store.pop(qid, None)
            try:
                await _reveal(app, qid, entry)
            except Exception:
                log.exception("reveal failed for question %s", qid)

    for sched in await db.due_schedules(now):
        try:
            await _post_next(app, sched)
        except Exception:
            log.exception("post failed for chat %s", sched["chat_id"])

    try:
        await _send_winner_reports(app, now)
    except Exception:
        log.exception("winner reports failed")


async def _scheduler_loop(app: Application) -> None:
    while True:
        try:
            await _tick(app)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("scheduler tick failed")
        await asyncio.sleep(TICK_SECONDS)


async def start_scheduler(app: Application) -> None:
    """Call from post_init, after the database is connected."""
    app.bot_data[ANSWERS_KEY] = {}
    app.bot_data["universal_task"] = asyncio.create_task(_scheduler_loop(app))


# ═══════════════════════════════════════════════════════════════════
#  MEMBER ANSWERS
# ═══════════════════════════════════════════════════════════════════

async def universal_answer(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    try:
        _, qid_s, letter = query.data.split("_")
        qid = int(qid_s)
    except ValueError:
        await query.answer()
        return

    entry = context.bot_data.get(ANSWERS_KEY, {}).get(qid)
    if entry is None:
        await query.answer("⏰ Ye question khatam ho chuka hai.", show_alert=True)
        return

    uid = query.from_user.id
    if uid in entry["users"]:
        await query.answer("Aap ne pehle hi jawab de diya hai ✅")
        return
    entry["users"].add(uid)

    row = await db.get_question(qid)
    correct = row is not None and letter == row["correct"]
    entry["correct" if correct else "wrong"] += 1
    await db.record_universal_answer(
        entry["chat_id"], uid, query.from_user.first_name or "User", correct,
        _day(time.time()))

    await query.answer(
        "🎉 Sahi jawab!" if correct else "❌ Galat jawab. Agle question par wapas aayein.",
        show_alert=False)


# ═══════════════════════════════════════════════════════════════════
#  GROUP SCHEDULER UI  (/schedule)
# ═══════════════════════════════════════════════════════════════════

async def _render_schedule(chat_id: int):
    sched = await db.get_schedule(chat_id)
    exams = await db.list_exams()
    exam = sched["exam"] if sched else None
    interval = sched["interval_min"] if sched else 30
    enabled = bool(sched and sched["enabled"])
    style = sched["style"] if sched else STYLE_BUTTONS
    rotate = bool(sched["rotate"]) if sched else True

    status = "🟢 Chal raha hai" if enabled else "⚪ Band hai"
    nxt = _ist(sched["next_run"]).strftime("%d %b, %I:%M %p") if enabled else "—"
    text = (
        f"⚙️ <b>Group Quiz Scheduler</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🎯 Exam: <b>{h(exam or 'Abhi set nahi')}</b>\n"
        f"⏱ Interval: <b>{interval} min</b>\n"
        f"🎨 Style: <b>{'Quiz Poll' if style == STYLE_POLL else 'Buttons'}</b>\n"
        f"🔁 Subject rotate: <b>{'ON' if rotate else 'OFF'}</b>\n"
        f"📡 Status: <b>{status}</b>\n"
        f"🕘 Active: {WINDOW_START}:00 – {WINDOW_END}:00 IST\n"
        f"⏭ Next post: {nxt}"
    )

    rows = []
    if exams:
        exam_buttons = [
            InlineKeyboardButton(
                ("✅ " if e["exam"] == exam else "") + e["exam"],
                callback_data=f"sch|exam|{chat_id}|{i}")
            for i, e in enumerate(exams[:10])
        ]
        rows += [exam_buttons[i:i + 2] for i in range(0, len(exam_buttons), 2)]
    else:
        text += "\n\n<i>Owner ne abhi koi universal quiz pool add nahi kiya.</i>"

    interval_buttons = [
        InlineKeyboardButton(("✅ " if m == interval else "") + f"{m}m",
                             callback_data=f"sch|int|{chat_id}|{m}")
        for m in INTERVALS
    ]
    rows.append(interval_buttons[:4])
    rows.append(interval_buttons[4:])
    rows.append([
        InlineKeyboardButton(("✅ " if style != STYLE_POLL else "") + "🔘 Buttons",
                             callback_data=f"sch|style|{chat_id}|{STYLE_BUTTONS}"),
        InlineKeyboardButton(("✅ " if style == STYLE_POLL else "") + "📊 Quiz Poll",
                             callback_data=f"sch|style|{chat_id}|{STYLE_POLL}"),
    ])
    rows.append([
        InlineKeyboardButton(("🔁 Subject rotate: ON" if rotate else "➡️ Subject rotate: OFF"),
                             callback_data=f"sch|rot|{chat_id}|{0 if rotate else 1}"),
    ])
    rows.append([
        InlineKeyboardButton("⏹ Stop" if enabled else "▶️ Start",
                             callback_data=f"sch|{'off' if enabled else 'on'}|{chat_id}"),
        InlineKeyboardButton("🏆 Board", callback_data=f"sch|board|{chat_id}"),
    ])
    return text, InlineKeyboardMarkup(rows)


async def schedule_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat.type not in GROUP_TYPES:
        await update.message.reply_text("Ye command group mein use karein.")
        return
    if not await _is_group_admin(context.bot, chat.id, update.effective_user.id):
        await update.message.reply_text("⛔ Sirf group admins scheduler set kar sakte hain.")
        return
    text, keyboard = await _render_schedule(chat.id)
    await update.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard)


async def schedule_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    parts = query.data.split("|")
    try:
        action, chat_id = parts[1], int(parts[2])
        arg = parts[3] if len(parts) > 3 else None
    except (IndexError, ValueError):
        await query.answer()
        return

    if not await _is_group_admin(context.bot, chat_id, query.from_user.id):
        await query.answer("⛔ Sirf group admin ye kar sakta hai.", show_alert=True)
        return

    if action == "exam":
        exams = await db.list_exams()
        idx = int(arg or -1)
        if not 0 <= idx < len(exams):
            await query.answer("Ye exam ab available nahi hai.", show_alert=True)
            return
        await db.update_schedule(chat_id, exam=exams[idx]["exam"],
                                 last_question_id=0, last_subject="", cursors="{}",
                                 set_by=query.from_user.id)

    elif action == "style":
        if arg not in (STYLE_BUTTONS, STYLE_POLL):
            await query.answer("Invalid style.", show_alert=True)
            return
        await db.update_schedule(chat_id, style=arg)

    elif action == "rot":
        await db.update_schedule(chat_id, rotate=1 if arg == "1" else 0)

    elif action == "int":
        minutes = int(arg or 0)
        if minutes not in INTERVALS:
            await query.answer("Invalid interval.", show_alert=True)
            return
        await db.update_schedule(chat_id, interval_min=minutes)

    elif action == "on":
        sched = await db.get_schedule(chat_id)
        if not sched or not sched["exam"]:
            await query.answer("Pehle exam chuniye.", show_alert=True)
            return
        await db.update_schedule(chat_id, enabled=1, next_run=time.time(),
                                 set_by=query.from_user.id)

    elif action == "off":
        await db.update_schedule(chat_id, enabled=0)

    elif action == "board":
        await query.answer()
        await _send_board(context.bot, chat_id)
        return

    await query.answer()
    text, keyboard = await _render_schedule(chat_id)
    try:
        await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard)
    except BadRequest:
        pass  # message unchanged


async def _send_board(bot, chat_id: int) -> None:
    board = await db.universal_board(chat_id, 10)
    if not board:
        await bot.send_message(chat_id, "Abhi tak koi score nahi hai.")
        return
    lines = []
    for i, r in enumerate(board):
        medal = MEDALS[i] if i < 3 else f"{i + 1}."
        lines.append(f"{medal} {h(r['first_name'] or 'User')} — <b>{r['correct']}</b> sahi / {r['attempts']}")
    await bot.send_message(
        chat_id,
        "🏆 <b>Group Leaderboard</b>\n━━━━━━━━━━━━━━━━━━━━\n" + "\n".join(lines),
        parse_mode=ParseMode.HTML)


async def universal_board_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type not in GROUP_TYPES:
        await update.message.reply_text("Ye command group mein use karein.")
        return
    await _send_board(context.bot, update.effective_chat.id)


# ═══════════════════════════════════════════════════════════════════
#  OWNER COMMANDS + EXAM LIST
# ═══════════════════════════════════════════════════════════════════

async def exams_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    exams = await db.list_exams()
    if not exams:
        await update.message.reply_text("Abhi koi exam pool available nahi hai.")
        return
    lines = [
        f"🎓 <b>{h(e['exam'])}</b> — {e['quizzes']} quiz · {e['questions']} questions"
        for e in exams
    ]
    await update.message.reply_text(
        "📚 <b>Available Exam Pools</b>\n━━━━━━━━━━━━━━━━━━━━\n" + "\n".join(lines),
        parse_mode=ParseMode.HTML)


async def universal_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/universal <QuizCode> <Exam name>  (owner only)"""
    if update.effective_user.id != OWNER_ID:
        await update.message.reply_text("⛔ Ye command sirf owner ke liye hai.")
        return
    args = context.args
    if len(args) < 2:
        await update.message.reply_text(
            "Usage: <code>/universal QZ7A3B CA Foundation</code>", parse_mode=ParseMode.HTML)
        return

    code = args[0].strip().upper()
    if not code.startswith(QUIZ_CODE_PREFIX):
        code = f"{QUIZ_CODE_PREFIX}{code}"
    exam = " ".join(" ".join(args[1:]).split())

    if not await db.get_quiz(code):
        await update.message.reply_text(f"❌ Quiz {code} nahi mila.")
        return
    await db.set_universal(code, exam)
    count = len(await db.get_quiz_questions(code))
    await update.message.reply_text(
        f"✅ <b>{h(code)}</b> ab <b>{h(exam)}</b> pool mein hai · {count} questions",
        parse_mode=ParseMode.HTML)


async def poolstats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/poolstats  (owner only)"""
    if update.effective_user.id != OWNER_ID:
        await update.message.reply_text("⛔ Ye command sirf owner ke liye hai.")
        return
    rows = await db.pool_stats(_day(time.time()))
    if not rows:
        await update.message.reply_text("Abhi koi universal pool nahi hai.")
        return
    lines = []
    total_groups = total_answers = 0
    for r in rows:
        total_groups += r["active_groups"]
        total_answers += r["answers_today"]
        lines.append(
            f"🎓 <b>{h(r['exam'])}</b>\n"
            f"   📚 {r['quizzes']} quiz · ❓ {r['questions']} questions\n"
            f"   👥 {r['active_groups']} groups active · 📝 {r['answers_today']} answers aaj"
        )
    await update.message.reply_text(
        "📊 <b>Pool Stats</b>\n━━━━━━━━━━━━━━━━━━━━\n" + "\n\n".join(lines)
        + f"\n\n<b>Total:</b> {total_groups} active groups · {total_answers} answers aaj",
        parse_mode=ParseMode.HTML)


async def ununiversal_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/ununiversal <QuizCode>  (owner only)"""
    if update.effective_user.id != OWNER_ID:
        await update.message.reply_text("⛔ Ye command sirf owner ke liye hai.")
        return
    if not context.args:
        await update.message.reply_text("Usage: /ununiversal QZ7A3B")
        return
    code = context.args[0].strip().upper()
    if not code.startswith(QUIZ_CODE_PREFIX):
        code = f"{QUIZ_CODE_PREFIX}{code}"
    ok = await db.set_universal(code, None)
    await update.message.reply_text("✅ Pool se hata diya." if ok else "❌ Quiz nahi mila.")


# ═══════════════════════════════════════════════════════════════════
#  REGISTRATION
# ═══════════════════════════════════════════════════════════════════

def register_universal_handlers(app: Application) -> None:
    app.add_handler(CommandHandler("schedule", schedule_command))
    app.add_handler(CommandHandler("exams", exams_command))
    app.add_handler(CommandHandler("ulb", universal_board_command))
    app.add_handler(CommandHandler("universal", universal_command))
    app.add_handler(CommandHandler("ununiversal", ununiversal_command))
    app.add_handler(CommandHandler("poolstats", poolstats_command))
    app.add_handler(CallbackQueryHandler(universal_answer, pattern=r"^uans_"))
    app.add_handler(CallbackQueryHandler(schedule_callback, pattern=r"^sch\|"))


UNIVERSAL_BOT_COMMANDS = [
    BotCommand("schedule", "Group auto quiz scheduler (admins)"),
    BotCommand("exams", "Available exam quiz pools"),
    BotCommand("ulb", "Group leaderboard for scheduled quizzes"),
]
