"""Чтение документа с изменением условий: txt, md, docx и pdf → текст."""

from pathlib import Path
from zipfile import BadZipFile

from docx import Document

# Документ с изменением условий — письмо или служебная записка; больший файл считаем ошибкой выбора.
MAX_BYTES = 5 * 1024 * 1024
MAX_CHARS = 200_000
TEXT_SUFFIXES = {".txt", ".md"}
SUFFIXES = TEXT_SUFFIXES | {".docx", ".pdf"}


def docx_text(path: Path) -> str:
    """Абзацы и строки таблиц Word; ячейки строки соединяются « — », чтобы «Станок M02 | в ремонте» было одной фразой."""
    try:
        doc = Document(path)
    except (BadZipFile, KeyError, ValueError) as error:
        raise ValueError(f"{path.name}: файл не читается как Word ({type(error).__name__})") from None
    lines = [paragraph.text for paragraph in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            cells = []
            for item in row.cells:
                # Объединённая ячейка повторяется в row.cells: оставляем один раз
                text = " ".join(item.text.split())
                if text and (not cells or cells[-1] != text):
                    cells.append(text)
            lines.append(" — ".join(cells))
    return "\n".join(lines)


def unwrap(text: str) -> str:
    """Склеивает строки PDF, разорванные переносом: строка без точки в конце и продолжение со строчной буквы или цифры."""
    lines: list[str] = []
    for line in (part.strip() for part in text.splitlines()):
        if line and lines and lines[-1] and lines[-1][-1] not in ".!?;:" and not line[0].isupper():
            lines[-1] = f"{lines[-1]} {line}"
        else:
            lines.append(line)
    return "\n".join(lines)


def pdf_text(path: Path) -> str:
    """Текстовый слой PDF (pypdf); скан без текста или повреждённый файл — ошибка с понятным советом."""
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        text = "\n".join(page.extract_text() or "" for page in PdfReader(path).pages)
    except (PyPdfError, ValueError, KeyError, OSError) as error:
        raise ValueError(f"{path.name}: файл не читается как PDF ({type(error).__name__})") from None
    if not text.strip():
        raise ValueError(f"{path.name}: в PDF нет текстового слоя (скан); нужен docx или txt")
    return unwrap(text)


def read_document(path: Path) -> str:
    """Текст документа; пустой, слишком большой или неизвестного формата — ValueError."""
    suffix = path.suffix.lower()
    if suffix not in SUFFIXES:
        raise ValueError(f"{path.name}: формат не поддерживается (можно: {', '.join(sorted(SUFFIXES))})")
    if path.stat().st_size > MAX_BYTES:
        raise ValueError(f"{path.name}: файл больше {MAX_BYTES // 1024 // 1024} МБ")
    if suffix == ".docx":
        text = docx_text(path)
    elif suffix == ".pdf":
        text = pdf_text(path)
    else:
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1251", errors="replace")
    return checked_text(text, path.name)


def checked_text(text: str, name: str) -> str:
    """Проверяет размер и непустоту текста документа."""
    text = text.replace("\x00", " ").strip()
    if not text:
        raise ValueError(f"{name}: документ пустой")
    if len(text) > MAX_CHARS:
        raise ValueError(f"{name}: текст длиннее {MAX_CHARS} знаков; оставьте в документе только изменение условий")
    return text
