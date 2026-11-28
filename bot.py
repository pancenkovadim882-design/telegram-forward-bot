"""
Головний файл: бот пересилає повідомлення з чат1 у чат2
і повертає у чат1 статус доставки, який з'явився в чат2
"""

import asyncio
import contextlib
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

from config import ADMIN_ID, BOT_TOKEN, DROP_PENDING_UPDATES, LOG_LEVEL
from database import Database
from admin import setup_admin_handlers
from messages import setup_message_handlers
from tracker import StatusTracker

logging.basicConfig(
    level=LOG_LEVEL,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger(__name__)


async def main() -> None:
    db = Database()
    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher(storage=MemoryStorage())
    tracker_task = None

    try:
        await db.init()

        me = await bot.get_me()
        logger.info(f"Bot connected: @{me.username}")

        setup_admin_handlers(dp, db)
        setup_message_handlers(dp, db)

        try:
            await bot.send_message(ADMIN_ID, "🟢 Бот запущено. /help — список команд.")
        except Exception as e:
            logger.warning(f"Не вдалося написати адміну (натисніть Start у боті): {e}")

        tracker_task = asyncio.create_task(StatusTracker(bot, db).run())

        logger.info("Starting polling...")
        await dp.start_polling(
            bot,
            allowed_updates=dp.resolve_used_update_types(),
            drop_pending_updates=DROP_PENDING_UPDATES,
        )
    except (KeyboardInterrupt, asyncio.CancelledError):
        logger.info("Stopped")
    except Exception as e:
        logger.error(f"Critical error in main: {e}", exc_info=True)
        raise
    finally:
        if tracker_task:
            tracker_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await tracker_task
        await bot.session.close()
        await db.close()
        logger.info("Bot shutdown complete")


if __name__ == "__main__":
    asyncio.run(main())
