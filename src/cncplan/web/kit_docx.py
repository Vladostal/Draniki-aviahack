"""Комплект ТД одним файлом .docx: склейка готовых карт прогона (out/*.docx) по запросу.

Порядок тот же, что в HTML-комплекте агента 5: МК, операционные карты по номеру (и заглушки
заблокированных), ОК технического контроля, сводка прогноза A07_02, вопросы технологу,
сводка исходных данных. Каждая карта начинается с новой страницы и сохраняет свою ориентацию,
поля и колонтитулы (свой раздел документа). Файлы агента 5 не меняются: склейка идёт в памяти.
"""

import io
import re
from copy import deepcopy
from pathlib import Path

from docx import Document
from docx.document import Document as DocxDocument
from docx.opc.packuri import PackURI
from docx.opc.part import Part, XmlPart
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.oxml.xmlchemy import BaseOxmlElement

KIT_NAME = "Комплект_ТД.docx"

# Атрибуты-ссылки на связи части (r:id, r:embed, r:link и т. п.)
R_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def rank(path: Path) -> tuple[int, str]:
    """Место файла в комплекте: вид документа, затем имя (номер карты)."""
    name = path.stem
    if name == "МК":
        return 0, name
    if name.startswith("ОК-ТК"):
        return 2, name
    if name.startswith("ОК-"):
        return 1, name
    if name.startswith("Сводка_прогноза"):
        return 3, name
    if name.startswith("Вопросы"):
        return 4, name
    if name.startswith("Сводка_исходных"):
        return 5, name
    return 6, name


def kit_files(out: Path) -> list[Path]:
    """Карты прогона для комплекта: .docx из out/ (без выгрузок помощника и самого комплекта)."""
    files = [p for p in out.glob("*.docx") if p.name != KIT_NAME and not p.name.startswith("~$")]
    return sorted(files, key=rank)


def copy_part(part: Part, target: DocxDocument) -> Part:
    """Копия части (колонтитул, рисунок) в пакет итогового документа под свободным именем."""
    package = target.part.package
    template = re.sub(r"\d*(\.\w+)$", r"%d\1", str(part.partname))
    partname = package.next_partname(template)
    if isinstance(part, XmlPart):
        copy = type(part)(PackURI(partname), part.content_type, deepcopy(part.element), package)
        # Связи самой части (например, рисунок в колонтитуле) переносим тем же способом
        remap(copy.element, part, copy, target)
        return copy
    return Part(PackURI(partname), part.content_type, part.blob, package)


def remap(element: BaseOxmlElement, source: Part, dest: Part, target: DocxDocument) -> None:
    """Переписывает r:id внутри element со связей source на новые связи dest."""
    cache: dict[str, str] = {}
    for node in element.iter():
        for attr, value in list(node.attrib.items()):
            if not attr.startswith(R_NS) or value not in source.rels:
                continue
            if value not in cache:
                rel = source.rels[value]
                if rel.is_external:
                    cache[value] = dest.relate_to(rel.target_ref, rel.reltype, is_external=True)
                else:
                    cache[value] = dest.relate_to(copy_part(rel.target_part, target), rel.reltype)
            node.set(attr, cache[value])


def copy_styles(source: DocxDocument, target: DocxDocument) -> None:
    """Стили, которых нет в итоговом документе, переносятся из карты (по styleId)."""
    have = {s.get(qn("w:styleId")) for s in target.styles.element.findall(qn("w:style"))}
    for style in source.styles.element.findall(qn("w:style")):
        if style.get(qn("w:styleId")) not in have:
            target.styles.element.append(deepcopy(style))


def append(target: DocxDocument, source: DocxDocument) -> None:
    """Дописывает карту source в конец target отдельным разделом с новой страницы."""
    body = target.element.body
    last = body.find(qn("w:sectPr"))
    # Раздел предыдущей карты закрываем абзацем с её параметрами страницы
    brk = OxmlElement("w:p")
    ppr = OxmlElement("w:pPr")
    ppr.append(deepcopy(last))
    brk.append(ppr)
    last.addprevious(brk)
    copy_styles(source, target)
    for child in source.element.body:
        if child.tag == qn("w:sectPr"):
            continue
        item = deepcopy(child)
        remap(item, source.part, target.part, target)
        last.addprevious(item)
    # Параметры страницы последнего раздела — от дописанной карты
    sect = source.element.body.find(qn("w:sectPr"))
    if sect is not None:
        new = deepcopy(sect)
        remap(new, source.part, target.part, target)
        body.replace(last, new)


def build(out: Path, title: str = "Комплект ТД") -> bytes:
    """Комплект ТД из карт прогона одним .docx; FileNotFoundError — карт нет."""
    files = kit_files(out)
    if not files:
        raise FileNotFoundError("В прогоне нет карт .docx")
    kit = Document(str(files[0]))
    for path in files[1:]:
        append(kit, Document(str(path)))
    kit.core_properties.title = title
    buffer = io.BytesIO()
    kit.save(buffer)
    return buffer.getvalue()
