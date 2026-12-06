"""Запрос к базе прогона только на чтение: помощник видит данные, но ничего не может изменить.

Защита в несколько слоёв:
- файл открывается в режиме mode=ro, плюс PRAGMA query_only;
- authorizer SQLite разрешает только чтение (SELECT, READ, функции) — INSERT/UPDATE/DELETE, ATTACH, PRAGMA,
  CREATE, временные таблицы запрещены на уровне движка, а не по тексту запроса;
- одна инструкция за запрос, длина текста ограничена;
- обработчик прогресса прерывает долгий запрос, строк в ответе — не больше MAX_ROWS.
"""

import sqlite3
import time
from pathlib import Path

MAX_ROWS = 200
MAX_SQL = 2000
TIME_LIMIT_S = 2.0

ALLOWED = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}
# Функции, которые могут что-то менять или читать вне базы, — запрещены даже в SELECT.
FORBIDDEN_FUNCTIONS = {"load_extension", "readfile", "writefile", "edit", "fts3_tokenizer"}


class QueryError(ValueError):
    """Запрос отклонён: текст для модели или оператора."""


def authorizer(action: int, arg1: str | None, arg2: str | None, db_name: str | None, trigger: str | None) -> int:
    """Только чтение: всё, кроме SELECT, чтения столбцов и безопасных функций, — запрет."""
    if action not in ALLOWED:
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_FUNCTION and (arg2 or "").lower() in FORBIDDEN_FUNCTIONS:
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def query(db: Path, sql: str, max_rows: int = MAX_ROWS) -> dict:
    """Выполняет один SELECT и возвращает {columns, rows, row_count, truncated}."""
    text = (sql or "").strip().rstrip(";").strip()
    if not text:
        raise QueryError("Пустой запрос")
    if len(text) > MAX_SQL:
        raise QueryError(f"Запрос длиннее {MAX_SQL} символов")
    if ";" in text:
        raise QueryError("Только одна инструкция SELECT без «;» внутри")
    if text[:6].lower() != "select" and text[:4].lower() != "with":
        raise QueryError("Разрешён только SELECT (или WITH … SELECT)")
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=1.0)
    try:
        conn.execute("PRAGMA query_only = ON")
        conn.set_authorizer(authorizer)
        started = time.monotonic()
        conn.set_progress_handler(lambda: int(time.monotonic() - started > TIME_LIMIT_S), 10_000)
        try:
            cursor = conn.execute(text)
            fetched = cursor.fetchmany(max_rows + 1)
        except sqlite3.DatabaseError as error:
            raise QueryError(f"Ошибка SQL: {error}") from None
        columns = [column[0] for column in cursor.description or []]
    finally:
        conn.close()
    truncated = len(fetched) > max_rows
    data = [list(row) for row in fetched[:max_rows]]
    return {"columns": columns, "rows": data, "row_count": len(data), "truncated": truncated}
