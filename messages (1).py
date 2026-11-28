"""
Пересилання повідомлень з чат1 у чат2 + збір статусів, які пишуть у чат2
"""

import logging
import random
import time

from aiogram import Dispatcher, Bot, F
from aiogram.enums import ChatType
from aiogram.types import Message, LinkPreviewOptions

from config import (
    FORWARD_ONLY_TEMPLATE,
    NUMBER_MATCH_DIGITS,
    STATUS_DELAY_MAX,
    STATUS_DELAY_MIN,
)
from database import Database
from parsing import extract_number_keys, parse_request, parse_status

logger = logging.getLogger(__name__)

GROUP_TYPES = {ChatType.GROUP, ChatType.SUPERGROUP}


async def register_status(message: Message, db: Database) -> bool:
    """
    Якщо повідомлення в чат2 містить «Статус: ...» — запам'ятовує його.
    Повертає True, якщо це повідомлення зі статусом.
    """
    text = message.text or message.caption
    kind = parse_status(text)
    if kind is None:
        return False

    numbers = extract_number_keys(text, NUMBER_MATCH_DIGITS)
    if not numbers:
        logger.debug(f"Статус без номера у чаті {message.chat.id} — пропущено")
        return True

    reply_to = message.reply_to_message.message_id if message.reply_to_message else None
    await db.upsert_status(
        chat_id=message.chat.id,
        message_id=message.message_id,
        reply_to=reply_to,
        text=text,
        numbers=numbers,
        kind=kind,
        received_at=time.time(),
    )
    logger.info(f"Статус збережено: чат {message.chat.id}, номери {numbers}, тип {kind}")
    return True


async def handle_group_message(message: Message, bot: Bot, db: Database) -> None:
    text = message.text
    chat_id = message.chat.id

    # 1) Це чат2? Тоді шукаємо в повідомленні статус (від іншого бота чи будь-кого)
    is_status = False
    if await db.is_destination(chat_id):
        try:
            is_status = await register_status(message, db)
        except Exception as e:
            logger.error(f"Помилка збереження статусу: {e}", exc_info=True)

    # 2) Це чат1? Тоді пересилаємо
    if not text or is_status:
        return

    destinations = await db.get_forwardings(chat_id)
    if not destinations:
        return

    request = parse_request(text, NUMBER_MATCH_DIGITS)
    if FORWARD_ONLY_TEMPLATE and request is None:
        logger.debug("Повідомлення не за шаблоном «+номер / текст» — не пересилаємо")
        return

    group_name = message.chat.title or message.chat.first_name or f"Chat {chat_id}"
    await db.save_group_info(chat_id, group_name)

    for destination_id in destinations:
        sent_at = time.time()
        try:
            sent = await bot.send_message(
                chat_id=destination_id,
                text=text,
                link_preview_options=LinkPreviewOptions(is_disabled=True),
            )
        except Exception as e:
            logger.error(f"Помилка пересилання в {destination_id}: {e}", exc_info=True)
            continue

        logger.info(f"Переслано: {chat_id} -> {destination_id}")

        if request is not None:
            display, key = request
            delay = random.uniform(STATUS_DELAY_MIN, STATUS_DELAY_MAX)
            await db.add_pending(
                source_chat_id=chat_id,
                dest_chat_id=destination_id,
                source_message_id=message.message_id,
                dest_message_id=sent.message_id,
                number_display=display,
                number_key=key,
                sent_at=sent_at,
                check_at=time.time() + delay,
            )
            logger.info(f"Очікуємо статус для {display} через {delay:.0f} с")
        else:
            logger.warning(
                "Переслано, але номер у повідомленні не розпізнано — статус НЕ відстежується. "
                f"Початок тексту: {text[:60]!r}"
            )


async def handle_edited_group_message(message: Message, db: Database) -> None:
    """Інший бот міг відредагувати своє повідомлення, змінивши статус."""
    if await db.is_destination(message.chat.id):
        try:
            await register_status(message, db)
        except Exception as e:
            logger.error(f"Помилка збереження відредагованого статусу: {e}", exc_info=True)


async def handle_private_message(message: Message) -> None:
    if message.text and message.text.startswith('/'):
        return
    logger.debug("Ignored private message")


def setup_message_handlers(dp: Dispatcher, db: Database) -> None:

    async def group_message_handler(message: Message, bot: Bot):
        await handle_group_message(message, bot, db)

    async def edited_group_message_handler(message: Message):
        await handle_edited_group_message(message, db)

    dp.message.register(group_message_handler, F.chat.type.in_(GROUP_TYPES))
    dp.edited_message.register(edited_group_message_handler, F.chat.type.in_(GROUP_TYPES))
    dp.message.register(handle_private_message, F.chat.type == ChatType.PRIVATE)

    logger.info("Message handlers registered")
