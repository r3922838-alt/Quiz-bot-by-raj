"""
Database Module - SQLite abstraction with efficient indexing.
Manages Users, Quizzes, Questions, Admin Config, and Leaderboard.
"""
import sqlite3
import asyncio
from typing import Optional, List, Tuple, Dict, Any
from datetime import datetime, timedelta
import random
import string

from config import DATABASE_PATH, FREE_TRIAL_CREDITS, CATEGORIES, QUIZ_CODE_PREFIX


class DatabasePool:
    """
    Thread-safe SQLite connection pool using a single connection
    with write-lock serialization for SQLite's simplicity.
    """

    def __init__(self, db_path: str = DATABASE_PATH):
        self.db_path = db_path
        self._lock = asyncio.Lock()
        self._conn: Optional[sqlite3.Connection] = None

    async def connect(self):
        """Initialize database and create tables."""
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA synchronous=NORMAL;")
        self._conn.execute("PRAGMA foreign_keys=ON;")
        await self._create_tables()

    async def _create_tables(self):
        """Define and migrate the database schema."""
        cursor = self._conn.cursor()

        # ── Users Table ──────────────────────────────────────────────
        cursor.execute(f"""
            CREATE TABLE IF NOT EXISTS users (
                user_id       INTEGER PRIMARY KEY,
                username      TEXT,
                first_name    TEXT,
                credits       INTEGER NOT NULL DEFAULT {FREE_TRIAL_CREDITS},
                joined_at     TEXT NOT NULL DEFAULT (datetime('now')),
                is_banned     INTEGER NOT NULL DEFAULT 0,
                total_quizzes_played INTEGER NOT NULL DEFAULT 0,
                total_correct     INTEGER NOT NULL DEFAULT 0
            )
        """)

        # ── Admin Config Table (singleton row) ──────────────────────
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS admin_config (
                id               INTEGER PRIMARY KEY CHECK (id = 1),
                owner_contact    TEXT NOT NULL DEFAULT '@Owner',
                channel_plans    TEXT NOT NULL DEFAULT 'https://t.me/PlansChannel',
                channel_updates  TEXT NOT NULL DEFAULT 'https://t.me/UpdatesChannel',
                channel_support  TEXT NOT NULL DEFAULT 'https://t.me/SupportGroup',
                force_sub_channel TEXT NOT NULL DEFAULT 'https://t.me/ForceSubChannel'
            )
        """)
        # Ensure singleton row exists
        cursor.execute("""
            INSERT OR IGNORE INTO admin_config (id, owner_contact)
            VALUES (1, '@Owner')
        """)

        # ── Quizzes Table ───────────────────────────────────────────
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS quizzes (
                quiz_code     TEXT PRIMARY KEY,
                creator_id    INTEGER NOT NULL,
                category      TEXT NOT NULL CHECK (category IN ('Science','Arts','Commerce','General')),
                title         TEXT NOT NULL,
                created_at    TEXT NOT NULL DEFAULT (datetime('now')),
                is_active     INTEGER NOT NULL DEFAULT 1,
                play_count    INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (creator_id) REFERENCES users(user_id)
            )
        """)

        # ── Questions Table ─────────────────────────────────────────
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS questions (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                quiz_code   TEXT NOT NULL,
                question_text TEXT NOT NULL,
                option_a    TEXT NOT NULL,
                option_b    TEXT NOT NULL,
                option_c    TEXT NOT NULL,
                option_d    TEXT NOT NULL,
                correct     TEXT NOT NULL CHECK (correct IN ('A','B','C','D')),
                image_path  TEXT,
                FOREIGN KEY (quiz_code) REFERENCES quizzes(quiz_code)
            )
        """)

        # ── Leaderboard / Scores Table ─────────────────────────────
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS scores (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id     INTEGER NOT NULL,
                quiz_code   TEXT NOT NULL,
                score       INTEGER NOT NULL DEFAULT 0,
                total       INTEGER NOT NULL DEFAULT 0,
                played_at   TEXT NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY (user_id) REFERENCES users(user_id),
                FOREIGN KEY (quiz_code) REFERENCES quizzes(quiz_code)
            )
        """)

        # ── Universal pool + group scheduler (migrations are idempotent) ──
        for stmt in (
            "ALTER TABLE quizzes ADD COLUMN topic TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE quizzes ADD COLUMN exam TEXT",
            "ALTER TABLE quizzes ADD COLUMN description TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE quizzes ADD COLUMN is_universal INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE quizzes ADD COLUMN backup_ref TEXT",
            "ALTER TABLE admin_config ADD COLUMN backup_channel TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE admin_config ADD COLUMN ai_provider TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE admin_config ADD COLUMN ai_key_anthropic TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE admin_config ADD COLUMN ai_key_gemini TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE admin_config ADD COLUMN ai_key_groq TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE admin_config ADD COLUMN ai_model_anthropic TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE admin_config ADD COLUMN ai_model_gemini TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE admin_config ADD COLUMN ai_model_groq TEXT NOT NULL DEFAULT ''",
        ):
            try:
                cursor.execute(stmt)
            except sqlite3.OperationalError:
                pass  # column already exists

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS group_schedules (
                chat_id          INTEGER PRIMARY KEY,
                exam             TEXT,
                interval_min     INTEGER NOT NULL DEFAULT 30,
                enabled          INTEGER NOT NULL DEFAULT 0,
                next_run         REAL NOT NULL DEFAULT 0,
                last_question_id INTEGER NOT NULL DEFAULT 0,
                set_by           INTEGER,
                updated_at       TEXT NOT NULL DEFAULT (datetime('now'))
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS quiz_exports (
                user_id    INTEGER NOT NULL,
                quiz_code  TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                PRIMARY KEY (user_id, quiz_code)
            )
        """)
        for stmt in (
            "ALTER TABLE group_schedules ADD COLUMN last_daily_report TEXT",
            "ALTER TABLE group_schedules ADD COLUMN style TEXT NOT NULL DEFAULT 'buttons'",
            "ALTER TABLE group_schedules ADD COLUMN rotate INTEGER NOT NULL DEFAULT 1",
            "ALTER TABLE group_schedules ADD COLUMN last_subject TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE group_schedules ADD COLUMN cursors TEXT NOT NULL DEFAULT '{}'",
            "ALTER TABLE group_schedules ADD COLUMN last_weekly_report TEXT",
        ):
            try:
                cursor.execute(stmt)
            except sqlite3.OperationalError:
                pass  # column already exists (runs after the table is created)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS universal_scores (
                chat_id     INTEGER NOT NULL,
                user_id     INTEGER NOT NULL,
                first_name  TEXT,
                correct     INTEGER NOT NULL DEFAULT 0,
                attempts    INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (chat_id, user_id)
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS universal_daily (
                chat_id     INTEGER NOT NULL,
                day         TEXT NOT NULL,
                user_id     INTEGER NOT NULL,
                first_name  TEXT,
                correct     INTEGER NOT NULL DEFAULT 0,
                attempts    INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (chat_id, day, user_id)
            )
        """)

        # ── Indexes for performance ─────────────────────────────────
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_quizzes_creator ON quizzes(creator_id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_quizzes_category ON quizzes(category)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_questions_quiz ON questions(quiz_code)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_scores_user ON scores(user_id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_scores_quiz ON scores(quiz_code)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_scores_date ON scores(played_at)")

        self._conn.commit()

    # ── User Methods ────────────────────────────────────────────────

    async def get_or_create_user(self, user_id: int, username: str = "",
                                  first_name: str = "") -> sqlite3.Row:
        """Fetch existing user or register a new one with free credits."""
        async with self._lock:
            cursor = self._conn.cursor()
            cursor.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
            row = cursor.fetchone()
            if row is None:
                cursor.execute("""
                    INSERT INTO users (user_id, username, first_name, credits)
                    VALUES (?, ?, ?, ?)
                """, (user_id, username or "", first_name or "", FREE_TRIAL_CREDITS))
                self._conn.commit()
                cursor.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
                row = cursor.fetchone()
            else:
                # Update username/name if changed
                if username and row["username"] != username:
                    cursor.execute("UPDATE users SET username = ? WHERE user_id = ?",
                                   (username, user_id))
                    self._conn.commit()
            return row

    async def get_user(self, user_id: int) -> Optional[sqlite3.Row]:
        cursor = self._conn.cursor()
        cursor.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
        return cursor.fetchone()

    async def deduct_credit(self, user_id: int, amount: int = 1) -> bool:
        """Deduct credits. Returns True if successful, False if insufficient."""
        async with self._lock:
            cursor = self._conn.cursor()
            cursor.execute("SELECT credits FROM users WHERE user_id = ?", (user_id,))
            row = cursor.fetchone()
            if row is None or row["credits"] < amount:
                return False
            cursor.execute("UPDATE users SET credits = credits - ? WHERE user_id = ?",
                           (amount, user_id))
            self._conn.commit()
            return True

    async def add_credits(self, user_id: int, amount: int):
        async with self._lock:
            self._conn.execute("UPDATE users SET credits = credits + ? WHERE user_id = ?",
                               (amount, user_id))
            self._conn.commit()

    async def set_credits(self, user_id: int, amount: int):
        async with self._lock:
            self._conn.execute("UPDATE users SET credits = ? WHERE user_id = ?",
                               (amount, user_id))
            self._conn.commit()

    async def get_user_credits(self, user_id: int) -> int:
        cursor = self._conn.cursor()
        cursor.execute("SELECT credits FROM users WHERE user_id = ?", (user_id,))
        row = cursor.fetchone()
        return row["credits"] if row else 0

    # ── Quiz Methods ────────────────────────────────────────────────

    @staticmethod
    def generate_quiz_code() -> str:
        """Generate a short unique quiz code like #QZ7A3B."""
        chars = string.ascii_uppercase + string.digits
        suffix = ''.join(random.choices(chars, k=5))
        return f"{QUIZ_CODE_PREFIX}{suffix}"

    async def create_quiz(self, creator_id: int, category: str, title: str,
                          questions: List[Dict], description: str = "", topic: str = "") -> Optional[str]:
        """
        Create a quiz with questions.
        Returns the quiz code or None if category invalid.
        """
        if category not in CATEGORIES:
            return None

        quiz_code = self.generate_quiz_code()

        async with self._lock:
            cursor = self._conn.cursor()
            cursor.execute("""
                INSERT INTO quizzes (quiz_code, creator_id, category, title, description, topic)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (quiz_code, creator_id, category, title, description or "", topic or ""))

            for q in questions:
                cursor.execute("""
                    INSERT INTO questions (quiz_code, question_text,
                        option_a, option_b, option_c, option_d, correct, image_path)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    quiz_code,
                    q["question"],
                    q["a"], q["b"], q["c"], q["d"],
                    q["correct"].upper(),
                    q.get("image_path")
                ))

            self._conn.commit()
        return quiz_code

    async def set_backup_ref(self, quiz_code: str, ref: str) -> None:
        async with self._lock:
            self._conn.execute("UPDATE quizzes SET backup_ref = ? WHERE quiz_code = ?", (ref, quiz_code))
            self._conn.commit()

    async def get_quiz(self, quiz_code: str) -> Optional[sqlite3.Row]:
        cursor = self._conn.cursor()
        cursor.execute("SELECT * FROM quizzes WHERE quiz_code = ?", (quiz_code,))
        return cursor.fetchone()

    async def get_quiz_questions(self, quiz_code: str) -> List[sqlite3.Row]:
        cursor = self._conn.cursor()
        cursor.execute("SELECT * FROM questions WHERE quiz_code = ? ORDER BY id", (quiz_code,))
        return cursor.fetchall()

    async def increment_play_count(self, quiz_code: str):
        async with self._lock:
            self._conn.execute("UPDATE quizzes SET play_count = play_count + 1 WHERE quiz_code = ?",
                               (quiz_code,))
            self._conn.commit()

    async def get_user_quizzes(self, user_id: int) -> List[sqlite3.Row]:
        cursor = self._conn.cursor()
        cursor.execute("SELECT * FROM quizzes WHERE creator_id = ? ORDER BY created_at DESC",
                       (user_id,))
        return cursor.fetchall()

    # ── Score / Leaderboard Methods ─────────────────────────────────

    async def record_score(self, user_id: int, quiz_code: str, score: int, total: int):
        async with self._lock:
            self._conn.execute("""
                INSERT INTO scores (user_id, quiz_code, score, total) VALUES (?, ?, ?, ?)
            """, (user_id, quiz_code, score, total))
            self._conn.execute("""
                UPDATE users SET total_quizzes_played = total_quizzes_played + 1,
                                 total_correct = total_correct + ?
                WHERE user_id = ?
            """, (score, user_id))
            self._conn.commit()

    async def get_leaderboard(self, quiz_code: str, limit: int = 10) -> List[sqlite3.Row]:
        cursor = self._conn.cursor()
        cursor.execute("""
            SELECT s.user_id, u.username, u.first_name, s.score, s.total, s.played_at
            FROM scores s
            JOIN users u ON u.user_id = s.user_id
            WHERE s.quiz_code = ?
            ORDER BY s.score DESC, s.played_at ASC
            LIMIT ?
        """, (quiz_code, limit))
        return cursor.fetchall()

    async def get_global_leaderboard(self, limit: int = 10) -> List[sqlite3.Row]:
        cursor = self._conn.cursor()
        cursor.execute("""
            SELECT user_id, username, first_name,
                   total_quizzes_played, total_correct
            FROM users
            WHERE total_quizzes_played > 0
            ORDER BY total_correct DESC, total_quizzes_played ASC
            LIMIT ?
        """, (limit,))
        return cursor.fetchall()

    # ── Admin Config Methods ────────────────────────────────────────

    async def get_admin_config(self) -> sqlite3.Row:
        cursor = self._conn.cursor()
        cursor.execute("SELECT * FROM admin_config WHERE id = 1")
        return cursor.fetchone()

    async def update_admin_config(self, **kwargs):
        """Dynamically update admin config fields."""
        allowed = {"owner_contact", "channel_plans", "channel_updates",
                   "channel_support", "force_sub_channel",
                   "ai_provider", "ai_key_anthropic", "ai_key_gemini", "ai_key_groq",
                   "ai_model_anthropic", "ai_model_gemini", "ai_model_groq", "backup_channel"}
        updates = {k: v for k, v in kwargs.items() if k in allowed}
        if not updates:
            return
        set_clause = ", ".join(f"{k} = ?" for k in updates)
        values = list(updates.values())
        async with self._lock:
            self._conn.execute(f"UPDATE admin_config SET {set_clause} WHERE id = 1", values)
            self._conn.commit()

    # ── Universal pool ──────────────────────────────────────────────

    async def set_universal(self, quiz_code: str, exam: Optional[str]) -> bool:
        async with self._lock:
            cur = self._conn.execute(
                "UPDATE quizzes SET is_universal = ?, exam = ? WHERE quiz_code = ?",
                (1 if exam else 0, exam, quiz_code))
            self._conn.commit()
            return cur.rowcount > 0

    async def list_exams(self) -> List[sqlite3.Row]:
        cursor = self._conn.cursor()
        cursor.execute("""
            SELECT q.exam AS exam,
                   COUNT(DISTINCT q.quiz_code) AS quizzes,
                   COUNT(qs.id) AS questions
            FROM quizzes q
            LEFT JOIN questions qs ON qs.quiz_code = q.quiz_code
            WHERE q.is_universal = 1 AND q.exam IS NOT NULL AND q.is_active = 1
            GROUP BY q.exam COLLATE NOCASE
            ORDER BY q.exam COLLATE NOCASE
        """)
        return cursor.fetchall()

    async def next_universal_question(self, exam: str, after_id: int) -> Optional[sqlite3.Row]:
        """Next question of the exam pool after after_id; wraps to the start when exhausted."""
        sql = """
            SELECT qs.*, q.title AS quiz_title, q.topic AS quiz_topic, q.category AS quiz_category
            FROM questions qs
            JOIN quizzes q ON q.quiz_code = qs.quiz_code
            WHERE q.is_universal = 1 AND q.is_active = 1
              AND q.exam = ? COLLATE NOCASE AND qs.id > ?
            ORDER BY qs.id LIMIT 1
        """
        cursor = self._conn.cursor()
        cursor.execute(sql, (exam, after_id))
        row = cursor.fetchone()
        if row is None and after_id > 0:
            cursor.execute(sql, (exam, 0))
            row = cursor.fetchone()
        return row

    async def exam_subjects(self, exam: str) -> List[str]:
        """Distinct subjects (quiz description) of an exam's universal pool."""
        cursor = self._conn.cursor()
        cursor.execute("""
            SELECT DISTINCT q.description AS subject FROM quizzes q
            WHERE q.is_universal = 1 AND q.is_active = 1
              AND q.exam = ? COLLATE NOCASE AND TRIM(q.description) <> ''
            ORDER BY q.description
        """, (exam,))
        return [r["subject"] for r in cursor.fetchall()]

    async def next_universal_question_in_subject(self, exam: str, subject: str,
                                                 after_id: int) -> Optional[sqlite3.Row]:
        sql = """
            SELECT qs.*, q.title AS quiz_title, q.topic AS quiz_topic, q.category AS quiz_category,
                   q.description AS subject
            FROM questions qs
            JOIN quizzes q ON q.quiz_code = qs.quiz_code
            WHERE q.is_universal = 1 AND q.is_active = 1
              AND q.exam = ? COLLATE NOCASE AND q.description = ?
              AND qs.id > ?
            ORDER BY qs.id LIMIT 1
        """
        cursor = self._conn.cursor()
        cursor.execute(sql, (exam, subject, after_id))
        row = cursor.fetchone()
        if row is None and after_id > 0:
            cursor.execute(sql, (exam, subject, 0))
            row = cursor.fetchone()
        return row

    async def has_exported(self, user_id: int, quiz_code: str) -> bool:
        cursor = self._conn.cursor()
        cursor.execute("SELECT 1 FROM quiz_exports WHERE user_id = ? AND quiz_code = ?",
                       (user_id, quiz_code))
        return cursor.fetchone() is not None

    async def mark_exported(self, user_id: int, quiz_code: str) -> None:
        async with self._lock:
            self._conn.execute("INSERT OR IGNORE INTO quiz_exports (user_id, quiz_code) VALUES (?, ?)",
                               (user_id, quiz_code))
            self._conn.commit()

    async def get_question(self, question_id: int) -> Optional[sqlite3.Row]:
        cursor = self._conn.cursor()
        cursor.execute("""
            SELECT qs.*, q.title AS quiz_title, q.topic AS quiz_topic, q.category AS quiz_category
            FROM questions qs JOIN quizzes q ON q.quiz_code = qs.quiz_code
            WHERE qs.id = ?
        """, (question_id,))
        return cursor.fetchone()

    # ── Group schedules ─────────────────────────────────────────────

    async def get_schedule(self, chat_id: int) -> Optional[sqlite3.Row]:
        cursor = self._conn.cursor()
        cursor.execute("SELECT * FROM group_schedules WHERE chat_id = ?", (chat_id,))
        return cursor.fetchone()

    async def update_schedule(self, chat_id: int, **fields):
        allowed = {"exam", "interval_min", "enabled", "next_run",
                   "last_question_id", "set_by", "last_daily_report",
                   "last_weekly_report", "style", "rotate", "last_subject", "cursors"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        async with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO group_schedules (chat_id) VALUES (?)", (chat_id,))
            if updates:
                set_clause = ", ".join(f"{k} = ?" for k in updates)
                self._conn.execute(
                    f"UPDATE group_schedules SET {set_clause}, updated_at = datetime('now') "
                    f"WHERE chat_id = ?", [*updates.values(), chat_id])
            self._conn.commit()

    async def due_schedules(self, now: float) -> List[sqlite3.Row]:
        cursor = self._conn.cursor()
        cursor.execute(
            "SELECT * FROM group_schedules WHERE enabled = 1 AND next_run <= ?", (now,))
        return cursor.fetchall()

    # ── Universal leaderboard ───────────────────────────────────────

    async def record_universal_answer(self, chat_id: int, user_id: int,
                                      first_name: str, correct: bool, day: str):
        async with self._lock:
            self._conn.execute("""
                INSERT INTO universal_scores (chat_id, user_id, first_name, correct, attempts)
                VALUES (?, ?, ?, ?, 1)
                ON CONFLICT(chat_id, user_id) DO UPDATE SET
                    correct = correct + excluded.correct,
                    attempts = attempts + 1,
                    first_name = excluded.first_name
            """, (chat_id, user_id, first_name, 1 if correct else 0))
            self._conn.execute("""
                INSERT INTO universal_daily (chat_id, day, user_id, first_name, correct, attempts)
                VALUES (?, ?, ?, ?, ?, 1)
                ON CONFLICT(chat_id, day, user_id) DO UPDATE SET
                    correct = correct + excluded.correct,
                    attempts = attempts + 1,
                    first_name = excluded.first_name
            """, (chat_id, day, user_id, first_name, 1 if correct else 0))
            self._conn.commit()

    async def daily_board(self, chat_id: int, day: str, limit: int = 3) -> List[sqlite3.Row]:
        cursor = self._conn.cursor()
        cursor.execute("""
            SELECT first_name, correct, attempts FROM universal_daily
            WHERE chat_id = ? AND day = ? AND attempts > 0
            ORDER BY correct DESC, attempts ASC LIMIT ?
        """, (chat_id, day, limit))
        return cursor.fetchall()

    async def weekly_board(self, chat_id: int, since_day: str, limit: int = 5) -> List[sqlite3.Row]:
        cursor = self._conn.cursor()
        cursor.execute("""
            SELECT user_id, MAX(first_name) AS first_name,
                   SUM(correct) AS correct, SUM(attempts) AS attempts
            FROM universal_daily
            WHERE chat_id = ? AND day >= ?
            GROUP BY user_id
            HAVING SUM(attempts) > 0
            ORDER BY correct DESC, attempts ASC LIMIT ?
        """, (chat_id, since_day, limit))
        return cursor.fetchall()

    async def groups_active_on(self, day: str) -> List[int]:
        cursor = self._conn.cursor()
        cursor.execute("SELECT DISTINCT chat_id FROM universal_daily WHERE day = ?", (day,))
        return [r["chat_id"] for r in cursor.fetchall()]

    async def pool_stats(self, day: str) -> List[sqlite3.Row]:
        cursor = self._conn.cursor()
        cursor.execute("""
            SELECT q.exam AS exam,
                   COUNT(DISTINCT q.quiz_code) AS quizzes,
                   (SELECT COUNT(*) FROM questions x
                      JOIN quizzes y ON y.quiz_code = x.quiz_code
                      WHERE y.is_universal = 1 AND y.exam = q.exam COLLATE NOCASE) AS questions,
                   (SELECT COUNT(*) FROM group_schedules g
                      WHERE g.enabled = 1 AND g.exam = q.exam COLLATE NOCASE) AS active_groups,
                   (SELECT COALESCE(SUM(d.attempts), 0) FROM universal_daily d
                      JOIN group_schedules g ON g.chat_id = d.chat_id
                      WHERE d.day = ? AND g.exam = q.exam COLLATE NOCASE) AS answers_today
            FROM quizzes q
            WHERE q.is_universal = 1 AND q.exam IS NOT NULL AND q.is_active = 1
            GROUP BY q.exam COLLATE NOCASE
            ORDER BY q.exam COLLATE NOCASE
        """, (day,))
        return cursor.fetchall()

    async def universal_board(self, chat_id: int, limit: int = 10) -> List[sqlite3.Row]:
        cursor = self._conn.cursor()
        cursor.execute("""
            SELECT first_name, correct, attempts FROM universal_scores
            WHERE chat_id = ? AND attempts > 0
            ORDER BY correct DESC, attempts ASC LIMIT ?
        """, (chat_id, limit))
        return cursor.fetchall()

    # ── Ban / Utility ───────────────────────────────────────────────

    async def is_banned(self, user_id: int) -> bool:
        cursor = self._conn.cursor()
        cursor.execute("SELECT is_banned FROM users WHERE user_id = ?", (user_id,))
        row = cursor.fetchone()
        return row is not None and row["is_banned"] == 1

    async def set_ban(self, user_id: int, banned: bool):
        async with self._lock:
            self._conn.execute("UPDATE users SET is_banned = ? WHERE user_id = ?",
                               (1 if banned else 0, user_id))
            self._conn.commit()

    async def close(self):
        if self._conn:
            self._conn.close()


# Singleton instance
db = DatabasePool()
