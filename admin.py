"""
Команди адміна: /connect, /disconnect, /status, /chatid, /cancel, /help
"""

import html
import logging

from aiogram import Bot, Dispatcher, F
from aiogram.enums import ChatType
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message

from config import ADMIN_ID
from database import Database

logger = logging.getLogger(__name__)

PRIVATE = F.chat.type == ChatType.PRIVATE


class ConnectStates(StatesGroup):
    waiting_for_source = State()
    waiting_for_destination = State()


class DisconnectStates(StatesGroup):
    waiting_for_source = State()
    waiting_for_destination = State()


async def check_admin(message: Message) -> bool:
    """Адмін — так. Чужим відповідаємо лише в приваті (у групах мовчимо)."""
    user = message.from_user
    if user is not None and user.id == ADMIN_ID:
        return True
    if message.chat.type == ChatType.PRIVATE:
        await message.reply("❌ Доступ заборонено. Лише адмін може користуватись командами.")
    logger.warning(f"Unauthorized command from {user.id if user else 'unknown'}")
    return False


def parse_chat_id(text: str):
    try:
        return int(text.strip())
    except (ValueError, AttributeError):
        return None


async def chat_label(bot: Bot, db: Database, chat_id: int) -> str:
    try:
        chat = await bot.get_chat(chat_id)
        name = chat.title or chat.first_name or f"Group {chat_id}"
        await db.save_group_info(chat_id, name)
        return name
    except Exception as e:
        logger.warning(f"Не вдалося отримати чат {chat_id}: {e}")
        return await db.get_group_name(chat_id)


HELP_TEXT = """🤖 <b>Бот пересилання повідомлень + статуси доставки</b>

<b>Команди (лише адмін):</b>
/chatid — показати ID чату (напишіть її в потрібній групі)
/connect — створити зв'язок чат1 → чат2
   або одразу: <code>/connect -1001111111111 -1002222222222</code>
/disconnect — видалити зв'язок
   або одразу: <code>/disconnect -1001111111111 -1002222222222</code>
/status — всі зв'язки та кількість очікуваних статусів
/cancel — скасувати поточну дію
/help — ця довідка

<b>Як це працює:</b>
1. У чат1 пишете: <code>+380501234567</code> і з нового рядка текст.
2. Бот пересилає це в чат2.
3. Через 30–45 сек бот шукає в чат2 останнє повідомлення з цим номером і «Статус: …».
4. У чат1 приходить номер і знизу: Доставлено / Не доставлено / Не доставлено – помилка.

Чат1 → чат2 можна створити скільки завгодно: бот пам'ятає, з якого чату прийшов номер."""


async def cmd_help(message: Message) -> None:
    if not await check_admin(message):
        return
    await message.reply(HELP_TEXT, parse_mode="HTML")


async def cmd_chatid(message: Message) -> None:
    if not await check_admin(message):
        return
    await message.reply(f"ID цього чату: <code>{message.chat.id}</code>", parse_mode="HTML")


async def cmd_cancel(message: Message, state: FSMContext) -> None:
    if not await check_admin(message):
        return
    await state.clear()
    await message.reply("Скасовано.")


# ---------------------------------------------------------------- connect
async def create_connection(message: Message, db: Database, bot: Bot, source_id: int, dest_id: int) -> None:
    if source_id == dest_id:
        await message.reply("❌ Чат-джерело і чат-призначення не можуть збігатись!")
        return

    source_name = await chat_label(bot, db, source_id)
    dest_name = await chat_label(bot, db, dest_id)

    if await db.add_forwarding(source_id, dest_id):
        await message.reply(
            "✅ <b>Зв'язок створено!</b>\n\n"
            f"📤 Звідки: <code>{html.escape(source_name)}</code>\n"
            f"📥 Куди: <code>{html.escape(dest_name)}</code>",
            parse_mode="HTML",
        )
        logger.info(f"Forwarding created: {source_id} -> {dest_id}")
    else:
        await message.reply("⚠️ Такий зв'язок уже існує. Змін не внесено.")


async def cmd_connect(message: Message, command: CommandObject, state: FSMContext, db: Database, bot: Bot) -> None:
    if not await check_admin(message):
        return

    if command.args:
        parts = command.args.split()
        if len(parts) == 2 and parse_chat_id(parts[0]) is not None and parse_chat_id(parts[1]) is not None:
            await state.clear()
            await create_connection(message, db, bot, int(parts[0]), int(parts[1]))
            return
        await message.reply("❌ Формат: <code>/connect ID_чат1 ID_чат2</code>", parse_mode="HTML")
        return

    await state.clear()
    await message.reply(
        "🔗 Надішліть ID <b>чат1</b> (звідки пересилати):\n<i>Приклад: -1001234567890</i>",
        parse_mode="HTML",
    )
    await state.set_state(ConnectStates.waiting_for_source)


async def connect_source(message: Message, state: FSMContext) -> None:
    if not await check_admin(message):
        return
    source_id = parse_chat_id(message.text)
    if source_id is None:
        await message.reply("❌ Невірний формат. Надішліть число (ID чату).")
        return
    await state.update_data(source_id=source_id)
    await message.reply(
        f"✅ Чат1: <code>{source_id}</code>\n\nТепер надішліть ID <b>чат2</b> (куди пересилати):",
        parse_mode="HTML",
    )
    await state.set_state(ConnectStates.waiting_for_destination)


async def connect_destination(message: Message, state: FSMContext, db: Database, bot: Bot) -> None:
    if not await check_admin(message):
        return
    dest_id = parse_chat_id(message.text)
    if dest_id is None:
        await message.reply("❌ Невірний формат. Надішліть число (ID чату).")
        return
    data = await state.get_data()
    await state.clear()
    await create_connection(message, db, bot, data["source_id"], dest_id)


# ------------------------------------------------------------- disconnect
async def remove_connection(message: Message, db: Database, source_id: int, dest_id: int) -> None:
    source_name = await db.get_group_name(source_id)
    dest_name = await db.get_group_name(dest_id)
    if await db.remove_forwarding(source_id, dest_id):
        await message.reply(
            "✅ <b>Зв'язок видалено!</b>\n\n"
            f"📤 Звідки: <code>{html.escape(source_name)}</code>\n"
            f"📥 Куди: <code>{html.escape(dest_name)}</code>",
            parse_mode="HTML",
        )
        logger.info(f"Forwarding removed: {source_id} -> {dest_id}")
    else:
        await message.reply("❌ Такого зв'язку не знайдено. Перевірте ID.")


async def cmd_disconnect(message: Message, command: CommandObject, state: FSMContext, db: Database) -> None:
    if not await check_admin(message):
        return

    if command.args:
        parts = command.args.split()
        if len(parts) == 2 and parse_chat_id(parts[0]) is not None and parse_chat_id(parts[1]) is not None:
            await state.clear()
            await remove_connection(message, db, int(parts[0]), int(parts[1]))
            return
        await message.reply("❌ Формат: <code>/disconnect ID_чат1 ID_чат2</code>", parse_mode="HTML")
        return

    await state.clear()
    await message.reply("🔌 Надішліть ID <b>чат1</b> (джерело):", parse_mode="HTML")
    await state.set_state(DisconnectStates.waiting_for_source)


async def disconnect_source(message: Message, state: FSMContext) -> None:
    if not await check_admin(message):
        return
    source_id = parse_chat_id(message.text)
    if source_id is None:
        await message.reply("❌ Невірний формат. Надішліть число (ID чату).")
        return
    await state.update_data(source_id=source_id)
    await message.reply("Тепер надішліть ID <b>чат2</b> (призначення):", parse_mode="HTML")
    await state.set_state(DisconnectStates.waiting_for_destination)


async def disconnect_destination(message: Message, state: FSMContext, db: Database) -> None:
    if not await check_admin(message):
        return
    dest_id = parse_chat_id(message.text)
    if dest_id is None:
        await message.reply("❌ Невірний формат. Надішліть число (ID чату).")
        return
    data = await state.get_data()
    await state.clear()
    await remove_connection(message, db, data["source_id"], dest_id)


# ----------------------------------------------------------------- status
async def cmd_status(message: Message, db: Database) -> None:
    if not await check_admin(message):
        return
    try:
        status = await db.get_status()
        pairs = await db.get_all_forwardings()

        text = (
            "📊 <b>Статус бота</b>\n\n"
            f"🔗 Активних зв'язків: <b>{status['active_forwardings']}</b>\n"
            f"⏳ Очікують статусу: <b>{status['pending']}</b>\n\n"
        )
        if pairs:
            text += "<b>Зв'язки:</b>\n"
            for source_id, dest_id in pairs:
                s = html.escape(await db.get_group_name(source_id))
                d = html.escape(await db.get_group_name(dest_id))
                text += f"• <code>{s}</code> ({source_id}) → <code>{d}</code> ({dest_id})\n"
        else:
            text += "<i>Зв'язків ще немає.</i>"
        text += "\n✅ Бот працює"
        await message.reply(text, parse_mode="HTML")
    except Exception as e:
        logger.error(f"Error getting status: {e}", exc_info=True)
        await message.reply("❌ Помилка отримання статусу. Дивіться логи.")


def setup_admin_handlers(dp: Dispatcher, db: Database) -> None:
    """Команди реєструються першими, щоб мати пріоритет над станами."""

    async def connect_handler(message: Message, command: CommandObject, state: FSMContext, bot: Bot):
        await cmd_connect(message, command, state, db, bot)

    async def connect_destination_handler(message: Message, state: FSMContext, bot: Bot):
        await connect_destination(message, state, db, bot)

    async def disconnect_handler(message: Message, command: CommandObject, state: FSMContext):
        await cmd_disconnect(message, command, state, db)

    async def disconnect_destination_handler(message: Message, state: FSMContext):
        await disconnect_destination(message, state, db)

    async def status_handler(message: Message):
        await cmd_status(message, db)

    dp.message.register(cmd_help, Command("help", "start"))
    dp.message.register(cmd_chatid, Command("chatid"))
    dp.message.register(cmd_cancel, Command("cancel"))
    dp.message.register(connect_handler, Command("connect"), PRIVATE)
    dp.message.register(disconnect_handler, Command("disconnect"), PRIVATE)
    dp.message.register(status_handler, Command("status"), PRIVATE)

    dp.message.register(connect_source, ConnectStates.waiting_for_source, PRIVATE, F.text)
    dp.message.register(connect_destination_handler, ConnectStates.waiting_for_destination, PRIVATE, F.text)
    dp.message.register(disconnect_source, DisconnectStates.waiting_for_source, PRIVATE, F.text)
    dp.message.register(disconnect_destination_handler, DisconnectStates.waiting_for_destination, PRIVATE, F.text)

    logger.info("Admin handlers registered")
