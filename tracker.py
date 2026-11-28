"""
Фоновий воркер: через 30-45 сек після пересилання шукає в чат2 останній
статус із потрібним номером і надсилає результат у чат1 (звідки прийшов номер)
"""

import asyncio
import logging
import time
from typing import Dict, List, Optional, Tuple

from aiogram import Bot
from aiogram.types import ReplyParameters

from config import (
    KEEP_DAYS,
    POLL_INTERVAL,
    REPLY_TO_ORIGINAL,
    STATUS_TIMEOUT,
    TEXT_DELIVERED,
    TEXT_ERROR,
    TEXT_NO_RESPONSE,
    TEXT_NOT_DELIVERED,
)
from database import Database
from parsing import DELIVERED, ERROR, NOT_DELIVERED

logger = logging.getLogger(__name__)

NO_RESPONSE = "no_response"
MAX_SEND_ATTEMPTS = 10

RESULT_TEXTS = {
    DELIVERED: TEXT_DELIVERED,
    NOT_DELIVERED: TEXT_NOT_DELIVERED,
    ERROR: TEXT_ERROR,
    NO_RESPONSE: TEXT_NO_RESPONSE,
}


class StatusTracker:
    def __init__(self, bot: Bot, db: Database):
        self.bot = bot
        self.db = db

    async def run(self) -> None:
        last_cleanup = 0.0
        logger.info("Status tracker started")
        while True:
            try:
                await self.process_once()
                if time.time() - last_cleanup > 3600:
                    await self.db.cleanup(time.time() - KEEP_DAYS * 86400)
                    last_cleanup = time.time()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.error(f"Tracker error: {e}", exc_info=True)
            await asyncio.sleep(POLL_INTERVAL)

    async def process_once(self, now: Optional[float] = None) -> None:
        now = time.time() if now is None else now
        open_pendings = await self.db.get_open_pendings()

        # Групуємо за (чат2, номер): так бот розуміє, що кілька СМС з одним номером
        # чекають кілька статусів, а різні чати/номери не плутаються
        groups: Dict[Tuple[int, str], List] = {}
        for p in open_pendings:
            groups.setdefault((p["dest_chat_id"], p["number_key"]), []).append(p)

        for (dest_chat_id, key), plist in groups.items():
            if not any(p["check_at"] <= now for p in plist):
                continue  # ще рано — чекаємо 30-45 сек
            await self._process_group(dest_chat_id, key, plist, now)

    async def _process_group(self, dest_chat_id: int, key: str, plist: List, now: float) -> None:
        since = min(p["sent_at"] for p in plist) - 1.0
        statuses = list(await self.db.get_candidate_statuses(dest_chat_id, key, since))

        pairs: List[Tuple] = []
        used_status_ids = set()
        paired_pending_ids = set()

        # 1) Якщо статус — це reply на конкретне наше повідомлення, зв'язуємо напряму
        for p in plist:
            if p["dest_message_id"] is None:
                continue
            matches = [s for s in statuses
                       if s["reply_to"] == p["dest_message_id"] and s["id"] not in used_status_ids]
            if not matches:
                continue
            chosen = matches[-1]  # лише останній
            for old in matches[:-1]:
                await self.db.consume_status(old["id"])
                used_status_ids.add(old["id"])
            used_status_ids.add(chosen["id"])
            paired_pending_ids.add(p["id"])
            pairs.append((p, chosen))

        # 2) Решта — за часом: найстаріша СМС ↔ найстаріший статус.
        #    Якщо статусів більше, ніж СМС, беремо лише останні (старі відкидаємо).
        rest_p = [p for p in plist if p["id"] not in paired_pending_ids]
        rest_s = [s for s in statuses if s["id"] not in used_status_ids]
        if rest_p and len(rest_s) > len(rest_p):
            extra = len(rest_s) - len(rest_p)
            for old in rest_s[:extra]:
                await self.db.consume_status(old["id"])
            rest_s = rest_s[extra:]
        for p, s in zip(rest_p, rest_s):
            paired_pending_ids.add(p["id"])
            pairs.append((p, s))

        # 3) Відправляємо результати для тих, у кого настав час
        for p, s in pairs:
            if p["check_at"] <= now:
                await self._resolve(p, s["kind"], s["id"])

        # 4) Ті, для кого статусу так і нема: чекаємо до тайм-ауту
        for p in plist:
            if p["id"] in paired_pending_ids:
                continue
            if p["check_at"] <= now and now - p["sent_at"] >= STATUS_TIMEOUT:
                await self._resolve(p, NO_RESPONSE, None)

    async def _resolve(self, p, kind: str, status_id: Optional[int]) -> None:
        text = f"{p['number_display']}\n{RESULT_TEXTS[kind]}"
        reply = None
        if REPLY_TO_ORIGINAL:
            reply = ReplyParameters(
                message_id=p["source_message_id"],
                allow_sending_without_reply=True,
            )
        try:
            await self.bot.send_message(
                chat_id=p["source_chat_id"],
                text=text,
                reply_parameters=reply,
            )
        except Exception as e:
            attempts = await self.db.bump_attempt(p["id"])
            logger.error(
                f"Не вдалося надіслати статус у {p['source_chat_id']} "
                f"(спроба {attempts}/{MAX_SEND_ATTEMPTS}): {e}"
            )
            if attempts >= MAX_SEND_ATTEMPTS:
                await self.db.finish_pending(p["id"], "send_failed")
                if status_id is not None:
                    await self.db.consume_status(status_id)
            return

        await self.db.finish_pending(p["id"], kind)
        if status_id is not None:
            await self.db.consume_status(status_id)
        logger.info(
            f"Статус надіслано: {p['number_display']} -> {RESULT_TEXTS[kind]!r} "
            f"(чат {p['dest_chat_id']} -> чат {p['source_chat_id']})"
        )
