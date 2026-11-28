"""
Чисті функції для розбору повідомлень (без залежності від Telegram)
"""

import re
from typing import List, Optional, Tuple

# Номер на початку першого рядка: +380501234567 / 380 50 123 45 67 / 050-123-45-67
_REQUEST_RE = re.compile(r"^\s*(\+?\d[\d \t\-().]{4,}\d)")

# Номер будь-де в тексті (пробіли/дефіси всередині дозволені, переноси рядка — ні)
_ANY_NUMBER_RE = re.compile(r"\+?\d[\d \t\-().]{4,}\d")

_STATUS_LINE_RE = re.compile(r"(?:статус|status)\s*[:：]\s*(.+)", re.IGNORECASE)

_NOT_DELIVERED_RE = re.compile(r"^(не\s*доставлен|not\s+delivered|undelivered)", re.IGNORECASE)
_DELIVERED_RE = re.compile(r"^(доставлен|delivered)", re.IGNORECASE)

DELIVERED = "delivered"
NOT_DELIVERED = "not_delivered"
ERROR = "error"


def number_key(raw: str, match_digits: int) -> str:
    """Лишає тільки цифри; якщо match_digits > 0 — тільки останні N цифр."""
    digits = re.sub(r"\D", "", raw)
    if match_digits > 0 and len(digits) > match_digits:
        digits = digits[-match_digits:]
    return digits


def parse_request(text: Optional[str], match_digits: int) -> Optional[Tuple[str, str]]:
    """
    Розпізнає номер у повідомленні з чат1.
    1) шаблон «+номер \\n текст» (номер на початку першого рядка);
    2) інакше — перший номер у тексті (мінімум 9 цифр), навіть якщо перед ним
       емодзі, слово «Номер:» чи невидимі символи.
    Повертає (номер_як_написано, ключ_номера) або None.
    """
    if not text:
        return None
    first_line = text.strip().split("\n", 1)[0]
    m = _REQUEST_RE.match(first_line)
    if m:
        display = m.group(1).strip()
        key = number_key(display, match_digits)
        if len(key) >= 5:
            return display, key

    for m in _ANY_NUMBER_RE.finditer(text):
        display = m.group(0).strip()
        if len(re.sub(r"\D", "", display)) >= 9:
            return display, number_key(display, match_digits)
    return None


def extract_number_keys(text: Optional[str], match_digits: int) -> List[str]:
    """Усі номери з тексту у нормалізованому вигляді."""
    if not text:
        return []
    keys = []
    for m in _ANY_NUMBER_RE.finditer(text):
        key = number_key(m.group(0), match_digits)
        if len(key) >= 5 and key not in keys:
            keys.append(key)
    return keys


def parse_status(text: Optional[str]) -> Optional[str]:
    """
    Шукає «Статус: ...».
    None            — у тексті немає рядка «Статус:»
    'delivered'     — Статус: Доставлено
    'not_delivered' — Статус: Не доставлено
    'error'         — будь-що інше (failed, error, ...)
    """
    if not text:
        return None
    m = _STATUS_LINE_RE.search(text)
    if not m:
        return None
    value = re.sub(r"^[\W_]+", "", m.group(1).strip().lower())
    if _NOT_DELIVERED_RE.match(value):
        return NOT_DELIVERED
    if _DELIVERED_RE.match(value):
        return DELIVERED
    return ERROR
