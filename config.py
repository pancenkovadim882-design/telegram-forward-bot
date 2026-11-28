"""
Конфігурація бота. Усі налаштування беруться зі змінних оточення
(у Dokploy — вкладка Environment) або з локального файлу .env
"""

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(dotenv_path=Path(__file__).parent / ".env")


def _get_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw.strip())
    except ValueError:
        raise ValueError(f"{name} має бути цілим числом, а не '{raw}'")


def _get_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw.strip().replace(",", "."))
    except ValueError:
        raise ValueError(f"{name} має бути числом, а не '{raw}'")


def _get_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "y", "on", "так")


def _get_text(name: str, default: str) -> str:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    # дозволяє писати \n у змінній оточення
    return raw.strip().replace("\\n", "\n")


# ---------- Основні ----------
BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = os.getenv("ADMIN_ID")
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
DATABASE_PATH = os.getenv("DATABASE_PATH", "bot_database.db")

if not BOT_TOKEN:
    raise ValueError("BOT_TOKEN не заданий")
if not ADMIN_ID:
    raise ValueError("ADMIN_ID не заданий")
try:
    ADMIN_ID = int(ADMIN_ID)
except ValueError:
    raise ValueError("ADMIN_ID має бути цілим числом")

# ---------- Очікування статусу ----------
# Через скільки секунд після пересилання бот іде шукати статус (випадково між MIN і MAX)
STATUS_DELAY_MIN = _get_float("STATUS_DELAY_MIN", 30)
STATUS_DELAY_MAX = _get_float("STATUS_DELAY_MAX", 45)
if STATUS_DELAY_MAX < STATUS_DELAY_MIN:
    STATUS_DELAY_MAX = STATUS_DELAY_MIN

# Скільки секунд максимум чекати на статус (від моменту пересилання),
# після цього в чат1 піде TEXT_NO_RESPONSE
STATUS_TIMEOUT = _get_int("STATUS_TIMEOUT", 300)

# Як часто (сек) воркер перевіряє, чи настав час шукати статус
POLL_INTERVAL = _get_float("POLL_INTERVAL", 3)

# Скільки останніх цифр номера порівнювати (щоб +380501234567 == 0501234567).
# 0 = порівнювати номер повністю
NUMBER_MATCH_DIGITS = _get_int("NUMBER_MATCH_DIGITS", 9)

# ---------- Поведінка ----------
# true  = пересилати з чат1 тільки повідомлення, що починаються з номера (+380...)
# false = пересилати всі текстові повідомлення (але статус відстежується лише для тих, що з номером)
FORWARD_ONLY_TEMPLATE = _get_bool("FORWARD_ONLY_TEMPLATE", False)

# Відповідати на оригінальне повідомлення в чат1 (reply), а не просто писати нове
REPLY_TO_ORIGINAL = _get_bool("REPLY_TO_ORIGINAL", True)

# Скидати повідомлення, що накопичились, поки бот був вимкнений
DROP_PENDING_UPDATES = _get_bool("DROP_PENDING_UPDATES", True)

# Скільки днів зберігати історію в базі
KEEP_DAYS = _get_int("KEEP_DAYS", 7)

# ---------- Тексти статусів, які бот шле в чат1 (під номером) ----------
TEXT_DELIVERED = _get_text("TEXT_DELIVERED", "Доставлено")
TEXT_NOT_DELIVERED = _get_text("TEXT_NOT_DELIVERED", "Не доставлено")
TEXT_ERROR = _get_text("TEXT_ERROR", "Не доставлено – помилка")
TEXT_NO_RESPONSE = _get_text("TEXT_NO_RESPONSE", "Не доставлено – немає відповіді")
