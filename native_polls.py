"""
Group quizzes sent as native Telegram quiz polls.

Telegram shows the correct answer and marks it after each poll closes.
Each question is one poll that stays open for `interval` seconds; the next
question is sent when it closes. Scores come from poll_answer updates.
"""
import asyncio
import html
import io
import logging
import os
import uuid

import aiofiles
from telegram import Update
from telegram.constants import ParseMode
from card import poll_question, html_question
from database import db
from universal import universal_poll_answer
from telegram.ext import ContextTypes

log = logging.getLogger("native_polls")

NATIVE_POLLS = "native_polls"   # bot_data: poll_id -> {"game", "correct", "answered"}
NATIVE_GAMES = "native_games"   # bot_data: game_id -> game state
MIN_OPEN, MAX_OPEN = 10, 120    # seconds a poll stays open
DEFAULT_OPEN = 30
SLEEP = asyncio.sleep           # replaced in tests


def h(value) -> str:
    return html.escape(str(value or ""), quote=False)


def _cut(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def clamp_interval(seconds: int) -> int:
    return max(MIN_OPEN, min(seconds, MAX_OPEN))


async def start_native_game(app, chat_id: int, quiz_code: str, title: str,
                            questions: list, interval: int, chat_data: dict,
                            topic: str = "", category: str = "") -> str:
    gid = uuid.uuid4().hex[:8]
    game = {
        "chat_id": chat_id,
        "quiz_code": quiz_code,
        "title": title,
        "topic": topic,
        "category": category,
        "questions": questions,
        "total": len(questions),
        "interval": clamp_interval(interval),
        "scores": {},
        "stop": False,
        "chat_data": chat_data,
        "task": None,
    }
    app.bot_data.setdefault(NATIVE_GAMES, {})[gid] = game
    app.bot_data.setdefault(NATIVE_POLLS, {})
    chat_data["native_running"] = gid
    game["task"] = asyncio.create_task(_run(app, gid))
    return gid


def _bar(done: int, total: int, width: int = 10) -> str:
    """Progress bar like ▰▰▰▱▱▱▱▱▱▱."""
    total = max(total, 1)
    filled = min(width, round(done / total * width))
    return "▰" * filled + "▱" * (width - filled)


async def _run(app, gid: str) -> None:
    game = app.bot_data[NATIVE_GAMES][gid]
    bot, chat_id, total = app.bot, game["chat_id"], game["total"]
    try:
        await bot.send_message(
            chat_id,
            "🎯 <b>QUIZ TIME</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"📘 <b>{h(game['title'])}</b>\n"
            f"❓ {total} questions  ·  ⏱ {game['interval']} sec each\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "🔥 Taiyar ho jaiye! Har poll par <b>apna jawab</b> chunein.",
            parse_mode=ParseMode.HTML)
        await SLEEP(2)

        for i, q in enumerate(game["questions"]):
            if game["stop"]:
                return
            question = poll_question(game["title"], game["topic"], game["category"], i + 1, q["question"])
            if len(question) > 300 or "upar message" in question:  # poll limit: full card as a message
                await bot.send_message(
                    chat_id,
                    html_question(game["title"], game["topic"], game["category"], i + 1, q["question"]),
                    parse_mode=ParseMode.HTML)

            if q.get("image_path") and os.path.exists(q["image_path"]):
                async with aiofiles.open(q["image_path"], "rb") as f:
                    data = await f.read()
                await bot.send_photo(chat_id, photo=io.BytesIO(data))

            options = [_cut(q[k], 100) for k in ("a", "b", "c", "d")]
            correct = "ABCD".index(q["correct"])
            msg = await bot.send_poll(
                chat_id,
                question=question,
                options=options,
                type="quiz",
                correct_option_id=correct,
                is_anonymous=False,
                open_period=game["interval"],
            )
            app.bot_data[NATIVE_POLLS][msg.poll.id] = {
                "game": gid, "correct": correct, "answered": set()}
            await SLEEP(game["interval"] + 2)  # poll closes by itself, then next one

        await _finish(app, gid, stopped=False)
    except asyncio.CancelledError:
        raise
    except Exception:
        log.exception("native game %s failed", gid)
        await _finish(app, gid, stopped=False)


async def _finish(app, gid: str, stopped: bool) -> None:
    game = app.bot_data.get(NATIVE_GAMES, {}).pop(gid, None)
    if game is None:
        return
    polls = app.bot_data.get(NATIVE_POLLS, {})
    for pid in [pid for pid, info in polls.items() if info["game"] == gid]:
        polls.pop(pid, None)
    game["chat_data"].pop("native_running", None)

    # Save every player's score so /leaderboard and /mystats count native games too.
    for uid, rec in game["scores"].items():
        try:
            await db.get_or_create_user(uid, "", rec["name"])  # answered without /start: register first
            await db.record_score(uid, game["quiz_code"], rec["correct"], game["total"])
        except Exception:
            log.exception("could not record score for %s", uid)

    ranking = sorted(game["scores"].values(), key=lambda r: (-r["correct"], r["attempts"]))
    total = max(game["total"], 1)
    medals = ["🥇", "🥈", "🥉"]
    if stopped:
        head = "🛑 <b>Quiz rok diya gaya</b>"
    else:
        head = "🏁 <b>Quiz Over!</b>"
    lines = [head, f"📘 <i>{h(game['title'])}</i>", "━━━━━━━━━━━━━━━━━━━━"]
    if not ranking:
        lines.append("😶 Kisi ne bhi jawab nahi diya. Agli baar try karein!")
    else:
        top = ranking[0]
        lines.append(f"👑 Winner: <b>{h(top['name'])}</b> — {top['correct']}/{total} sahi")
        lines.append("")
        for i, r in enumerate(ranking[:10]):
            medal = medals[i] if i < 3 else f"<b>{i + 1}.</b>"
            acc = round(r["correct"] / total * 100)
            lines.append(f"{medal} {h(r['name'])}")
            lines.append(f"    {_bar(r['correct'], total)}  {r['correct']}/{total} · {acc}%")
    lines += ["", "━━━━━━━━━━━━━━━━━━━━",
              f"🔁 Phir khelna hai? <code>/play {h(game['quiz_code'])}</code>"]
    try:
        await app.bot.send_message(game["chat_id"], "\n".join(lines), parse_mode=ParseMode.HTML)
    except Exception:
        log.exception("could not post final scores for %s", gid)


async def stop_native_game(app, chat_id: int, chat_data: dict) -> bool:
    gid = chat_data.get("native_running")
    if not gid:
        return False
    game = app.bot_data.get(NATIVE_GAMES, {}).get(gid)
    if game:
        game["stop"] = True
        task = game.get("task")
        if task and not task.done():
            task.cancel()
    await _finish(app, gid, stopped=True)
    chat_data.pop("native_running", None)
    return True


async def poll_answer_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    answer = update.poll_answer
    info = context.bot_data.get(NATIVE_POLLS, {}).get(answer.poll_id)
    if info is None:
        await universal_poll_answer(update, context)  # scheduled group quiz poll, if any
        return
    if not answer.option_ids:  # vote retracted
        return
    uid = answer.user.id
    if uid in info["answered"]:
        return
    info["answered"].add(uid)

    game = context.bot_data.get(NATIVE_GAMES, {}).get(info["game"])
    if game is None:
        return
    rec = game["scores"].setdefault(uid, {"name": answer.user.first_name or "User",
                                          "correct": 0, "attempts": 0})
    rec["attempts"] += 1
    if answer.option_ids[0] == info["correct"]:
        rec["correct"] += 1
