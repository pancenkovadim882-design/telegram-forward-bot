"""
База даних (SQLite): зв'язки груп, очікування статусів, отримані статуси
"""

import logging
import os
import sqlite3
import time
from typing import List, Optional, Tuple

from config import DATABASE_PATH

logger = logging.getLogger(__name__)


class Database:
    def __init__(self, db_path: str = DATABASE_PATH):
        self.db_path = db_path
        self.connection: Optional[sqlite3.Connection] = None

    # ------------------------------------------------------------------ init
    async def init(self) -> None:
        directory = os.path.dirname(os.path.abspath(self.db_path))
        os.makedirs(directory, exist_ok=True)

        self.connection = sqlite3.connect(self.db_path, check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        try:
            self.connection.execute("PRAGMA journal_mode=WAL")
        except sqlite3.Error:
            pass

        c = self.connection
        c.execute('''
            CREATE TABLE IF NOT EXISTS forwarding_pairs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_group_id INTEGER NOT NULL,
                destination_group_id INTEGER NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                active BOOLEAN DEFAULT 1,
                UNIQUE(source_group_id, destination_group_id)
            )
        ''')
        c.execute('''
            CREATE TABLE IF NOT EXISTS group_info (
                group_id INTEGER PRIMARY KEY,
                group_name TEXT,
                group_username TEXT,
                added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        # Повідомлення, які бот переслав і для яких чекає статус
        c.execute('''
            CREATE TABLE IF NOT EXISTS pending_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_chat_id INTEGER NOT NULL,
                dest_chat_id INTEGER NOT NULL,
                source_message_id INTEGER NOT NULL,
                dest_message_id INTEGER,
                number_display TEXT NOT NULL,
                number_key TEXT NOT NULL,
                sent_at REAL NOT NULL,
                check_at REAL NOT NULL,
                state TEXT NOT NULL DEFAULT 'pending',
                attempts INTEGER NOT NULL DEFAULT 0,
                result TEXT,
                finished_at REAL
            )
        ''')
        c.execute('CREATE INDEX IF NOT EXISTS idx_pending_state ON pending_messages(state)')
        # Повідомлення зі «Статус: ...», які бот побачив у чат2
        c.execute('''
            CREATE TABLE IF NOT EXISTS status_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                reply_to INTEGER,
                text TEXT,
                numbers TEXT NOT NULL,
                kind TEXT NOT NULL,
                received_at REAL NOT NULL,
                consumed INTEGER NOT NULL DEFAULT 0,
                UNIQUE(chat_id, message_id)
            )
        ''')
        c.commit()
        logger.info(f"Database initialized at {self.db_path}")

    async def close(self) -> None:
        if self.connection:
            self.connection.close()
            self.connection = None
            logger.info("Database connection closed")

    # ----------------------------------------------------------- forwardings
    async def add_forwarding(self, source_id: int, destination_id: int) -> bool:
        try:
            self.connection.execute(
                'INSERT INTO forwarding_pairs (source_group_id, destination_group_id, active) VALUES (?, ?, 1)',
                (source_id, destination_id),
            )
            self.connection.commit()
            logger.info(f"Forwarding added: {source_id} -> {destination_id}")
            return True
        except sqlite3.IntegrityError:
            # пара вже є — якщо була вимкнена, вмикаємо
            cur = self.connection.execute(
                'UPDATE forwarding_pairs SET active = 1 WHERE source_group_id = ? AND destination_group_id = ? AND active = 0',
                (source_id, destination_id),
            )
            self.connection.commit()
            return cur.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error adding forwarding: {e}")
            return False

    async def remove_forwarding(self, source_id: int, destination_id: int) -> bool:
        try:
            cur = self.connection.execute(
                'DELETE FROM forwarding_pairs WHERE source_group_id = ? AND destination_group_id = ?',
                (source_id, destination_id),
            )
            self.connection.commit()
            return cur.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error removing forwarding: {e}")
            return False

    async def get_forwardings(self, source_id: int) -> List[int]:
        try:
            rows = self.connection.execute(
                'SELECT destination_group_id FROM forwarding_pairs WHERE source_group_id = ? AND active = 1',
                (source_id,),
            ).fetchall()
            return [r[0] for r in rows]
        except sqlite3.Error as e:
            logger.error(f"Error getting forwardings: {e}")
            return []

    async def is_destination(self, chat_id: int) -> bool:
        try:
            row = self.connection.execute(
                'SELECT 1 FROM forwarding_pairs WHERE destination_group_id = ? AND active = 1 LIMIT 1',
                (chat_id,),
            ).fetchone()
            return row is not None
        except sqlite3.Error as e:
            logger.error(f"Error checking destination: {e}")
            return False

    async def get_all_forwardings(self) -> List[Tuple[int, int]]:
        try:
            rows = self.connection.execute(
                'SELECT source_group_id, destination_group_id FROM forwarding_pairs WHERE active = 1'
            ).fetchall()
            return [(r[0], r[1]) for r in rows]
        except sqlite3.Error as e:
            logger.error(f"Error getting all forwardings: {e}")
            return []

    # ------------------------------------------------------------ group info
    async def save_group_info(self, group_id: int, group_name: str, group_username: Optional[str] = None) -> bool:
        try:
            self.connection.execute(
                'INSERT OR REPLACE INTO group_info (group_id, group_name, group_username) VALUES (?, ?, ?)',
                (group_id, group_name, group_username),
            )
            self.connection.commit()
            return True
        except sqlite3.Error as e:
            logger.error(f"Error saving group info: {e}")
            return False

    async def get_group_name(self, group_id: int) -> str:
        try:
            row = self.connection.execute(
                'SELECT group_name FROM group_info WHERE group_id = ?', (group_id,)
            ).fetchone()
            return row[0] if row and row[0] else f"Group {group_id}"
        except sqlite3.Error as e:
            logger.error(f"Error getting group name: {e}")
            return f"Group {group_id}"

    async def get_status(self) -> dict:
        try:
            c = self.connection
            return {
                'active_forwardings': c.execute('SELECT COUNT(*) FROM forwarding_pairs WHERE active = 1').fetchone()[0],
                'tracked_groups': c.execute('SELECT COUNT(*) FROM group_info').fetchone()[0],
                'pending': c.execute("SELECT COUNT(*) FROM pending_messages WHERE state = 'pending'").fetchone()[0],
            }
        except sqlite3.Error as e:
            logger.error(f"Error getting status: {e}")
            return {'active_forwardings': 0, 'tracked_groups': 0, 'pending': 0}

    # --------------------------------------------------------------- pending
    async def add_pending(
        self,
        source_chat_id: int,
        dest_chat_id: int,
        source_message_id: int,
        dest_message_id: Optional[int],
        number_display: str,
        number_key: str,
        sent_at: float,
        check_at: float,
    ) -> int:
        cur = self.connection.execute(
            '''INSERT INTO pending_messages
               (source_chat_id, dest_chat_id, source_message_id, dest_message_id,
                number_display, number_key, sent_at, check_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
            (source_chat_id, dest_chat_id, source_message_id, dest_message_id,
             number_display, number_key, sent_at, check_at),
        )
        self.connection.commit()
        return cur.lastrowid

    async def get_open_pendings(self) -> List[sqlite3.Row]:
        return self.connection.execute(
            "SELECT * FROM pending_messages WHERE state = 'pending' ORDER BY sent_at, id"
        ).fetchall()

    async def bump_attempt(self, pending_id: int) -> int:
        self.connection.execute(
            'UPDATE pending_messages SET attempts = attempts + 1 WHERE id = ?', (pending_id,)
        )
        self.connection.commit()
        return self.connection.execute(
            'SELECT attempts FROM pending_messages WHERE id = ?', (pending_id,)
        ).fetchone()[0]

    async def finish_pending(self, pending_id: int, result: str) -> None:
        self.connection.execute(
            "UPDATE pending_messages SET state = 'done', result = ?, finished_at = ? WHERE id = ?",
            (result, time.time(), pending_id),
        )
        self.connection.commit()

    # ---------------------------------------------------------------- status
    async def upsert_status(
        self,
        chat_id: int,
        message_id: int,
        reply_to: Optional[int],
        text: str,
        numbers: List[str],
        kind: str,
        received_at: float,
    ) -> None:
        """Зберігає статус. Якщо повідомлення відредаговане — оновлює (поки не використане)."""
        numbers_str = "," + ",".join(numbers) + ","
        self.connection.execute(
            '''INSERT INTO status_messages (chat_id, message_id, reply_to, text, numbers, kind, received_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(chat_id, message_id) DO UPDATE SET
                   text = excluded.text,
                   numbers = excluded.numbers,
                   kind = excluded.kind,
                   reply_to = excluded.reply_to
               WHERE status_messages.consumed = 0''',
            (chat_id, message_id, reply_to, text, numbers_str, kind, received_at),
        )
        self.connection.commit()

    async def get_candidate_statuses(self, chat_id: int, number_key: str, since: float) -> List[sqlite3.Row]:
        """Невикористані статуси з цим номером у цьому чаті, від старих до нових."""
        return self.connection.execute(
            '''SELECT * FROM status_messages
               WHERE chat_id = ? AND consumed = 0 AND received_at >= ? AND numbers LIKE ?
               ORDER BY received_at, id''',
            (chat_id, since, f"%,{number_key},%"),
        ).fetchall()

    async def consume_status(self, status_id: int) -> None:
        self.connection.execute('UPDATE status_messages SET consumed = 1 WHERE id = ?', (status_id,))
        self.connection.commit()

    async def cleanup(self, older_than: float) -> None:
        self.connection.execute(
            "DELETE FROM pending_messages WHERE state = 'done' AND finished_at < ?", (older_than,)
        )
        self.connection.execute('DELETE FROM status_messages WHERE received_at < ?', (older_than,))
        self.connection.commit()
