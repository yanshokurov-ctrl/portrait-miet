"""Выгрузка ответов в Excel (.xlsx): по листу на методику, по строке на прохождение.

В строке — анкета пользователя (ФИО, группа, пол, возраст), баллы по шкалам
и выбранный вариант ответа на каждый вопрос (для письменных вопросов — сам текст).
Так результаты удобно сравнивать, фильтровать и считать в Excel.

Файл собирается без сторонних библиотек: .xlsx — это zip-архив с XML-файлами
(формат Office Open XML). Строки записываются прямо в ячейки (inlineStr),
поэтому общий словарь строк (sharedStrings) не нужен.
"""

from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from xml.sax.saxutils import escape

from portrait.core.collector import STATUS_TITLES
from portrait.core.contracts import METHODS, MethodBlock
from portrait.core.models import MethodResult, Status, question_label

# Столбцы анкеты в начале каждого листа
PROFILE_COLUMNS = ("Дата и время", "Логин", "ФИО", "Группа", "Пол", "Возраст")

# Excel не принимает в ячейке больше 32 767 символов и управляющие символы
MAX_CELL_LENGTH = 32767
_ILLEGAL_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
# Символы, запрещённые в названии листа
_ILLEGAL_SHEET = re.compile(r"[\[\]:*?/\\]")

# Стили ячеек (номера из styles.xml ниже)
STYLE_HEADER = 1  # заголовок: жирный, серый фон, перенос строк
STYLE_TEXT = 2    # обычная ячейка: перенос строк, выравнивание по верху


@dataclass
class SavedResult:
    """Одно сохранённое прохождение: кто проходил, когда и результаты методик."""

    user: dict
    created_at: str
    results: list[MethodResult] = field(default_factory=list)


def build_results_workbook(saved: Iterable[SavedResult], methods: Iterable[MethodBlock] = ()) -> bytes:
    """Собирает .xlsx: лист на каждую методику, у которой есть ответы, в порядке METHODS.

    methods — загруженные методики: из них берутся все вопросы для заголовков,
    даже если на какой-то вопрос никто не ответил. Без них заголовки
    строятся по сохранённым ответам.
    """
    questions_by_method = {method.id: method.get_questions() for method in methods}

    rows_by_method: dict[str, list[tuple[SavedResult, MethodResult]]] = {}
    for item in sorted(saved, key=lambda entry: entry.created_at):
        for result in item.results:
            if result.status != Status.NO_DATA:
                rows_by_method.setdefault(result.method_id, []).append((item, result))

    sheets = []
    for method_id in sorted(rows_by_method, key=_method_order):
        rows = rows_by_method[method_id]
        title = f"{method_id} {METHODS.get(method_id, rows[0][1].method_name)}"
        sheets.append((title, _method_sheet(rows, questions_by_method.get(method_id))))
    if not sheets:
        sheets.append(("Нет данных", _write_sheet([["Ответов пока нет: они появятся после первого прохождения."]],
                                                    widths=[60], header=False)))
    return _write_workbook(sheets)


def _method_order(method_id: str) -> tuple[int, str]:
    order = list(METHODS)
    return (order.index(method_id) if method_id in order else len(order), method_id)


def _method_sheet(rows: list[tuple[SavedResult, MethodResult]], questions: list | None) -> str:
    """Лист одной методики: заголовок и по строке на прохождение."""
    # Шкалы — в порядке появления; уровень — отдельным столбцом, если он у шкалы бывает
    scales: list[str] = []
    scales_with_level: set[str] = set()
    for _, result in rows:
        for score in result.scores:
            if score.scale not in scales:
                scales.append(score.scale)
            if score.level:
                scales_with_level.add(score.scale)

    # Вопросы: из методики, а если её нет — из сохранённых ответов
    if questions:
        question_columns = [(question.order, question.text, question.type == "text") for question in questions]
    else:
        seen: dict[int, tuple[int, str, bool]] = {}
        for _, result in rows:
            for answer in result.answers:
                seen.setdefault(answer.number, (answer.number, answer.question, answer.written))
        question_columns = [seen[number] for number in sorted(seen)]

    header = [*PROFILE_COLUMNS, "Статус", "Отвечено"]
    widths = [19, 14, 28, 12, 11, 9, 11, 10]
    for scale in scales:
        header.append(scale)
        widths.append(16)
        if scale in scales_with_level:
            header.append(f"{scale} — уровень")
            widths.append(14)
    header.append("Вывод")
    widths.append(40)
    for number, text, written in question_columns:
        header.append(f"{number}. {question_label(text, 70) or 'Вопрос'}")
        widths.append(45 if written else 24)

    table: list[list[object]] = [header]
    for item, result in rows:
        user = item.user
        scores = {score.scale: score for score in result.scores}
        answers = {answer.number: answer.answer for answer in result.answers}
        row: list[object] = [
            item.created_at.replace("T", " "),
            user.get("login", ""),
            user.get("full_name", ""),
            user.get("group", ""),
            user.get("gender", ""),
            user.get("age", ""),
            STATUS_TITLES.get(result.status, str(result.status)),
            f"{result.answered} из {result.total}" if result.total else "",
        ]
        for scale in scales:
            score = scores.get(scale)
            row.append(score.raw if score else "")
            if scale in scales_with_level:
                row.append((score.level or "") if score else "")
        row.append(result.interpretation)
        row += [answers.get(number, "") for number, _, _ in question_columns]
        table.append(row)

    return _write_sheet(table, widths=widths, freeze_columns=3)


# ---------------------------------------------------------------------------
# Запись XML
# ---------------------------------------------------------------------------


def _column_letter(index: int) -> str:
    """0 → A, 25 → Z, 26 → AA."""
    letters = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        letters = chr(ord("A") + remainder) + letters
    return letters


def _cell(reference: str, value: object, style: int) -> str:
    if isinstance(value, bool):
        value = "да" if value else "нет"
    if isinstance(value, (int, float)):
        return f'<c r="{reference}" s="{style}"><v>{value}</v></c>'
    text = _ILLEGAL_XML.sub("", str(value))[:MAX_CELL_LENGTH]
    if not text:
        return ""
    return (f'<c r="{reference}" s="{style}" t="inlineStr"><is>'
            f'<t xml:space="preserve">{escape(text)}</t></is></c>')


def _write_sheet(table: list[list[object]], widths: list[int], header: bool = True, freeze_columns: int = 0) -> str:
    columns = max((len(row) for row in table), default=1)
    last = f"{_column_letter(columns - 1)}{max(len(table), 1)}"

    rows_xml = []
    for row_number, row in enumerate(table, start=1):
        style = STYLE_HEADER if header and row_number == 1 else STYLE_TEXT
        cells = "".join(_cell(f"{_column_letter(index)}{row_number}", value, style)
                        for index, value in enumerate(row))
        rows_xml.append(f'<row r="{row_number}">{cells}</row>')

    view = ""
    if header:
        # Закрепляем строку заголовка и первые столбцы (дата, логин, ФИО)
        top_left = f"{_column_letter(freeze_columns)}2"
        x_split = f' xSplit="{freeze_columns}"' if freeze_columns else ""
        view = (f'<pane{x_split} ySplit="1" topLeftCell="{top_left}" activePane="bottomRight" state="frozen"/>'
                f'<selection pane="bottomRight" activeCell="{top_left}" sqref="{top_left}"/>')
    cols = "".join(f'<col min="{index}" max="{index}" width="{width}" customWidth="1"/>'
                   for index, width in enumerate(widths, start=1))
    auto_filter = f'<autoFilter ref="A1:{last}"/>' if header and len(table) > 1 else ""

    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<dimension ref="A1:{last}"/>'
            f'<sheetViews><sheetView workbookViewId="0">{view}</sheetView></sheetViews>'
            '<sheetFormatPr defaultRowHeight="15"/>'
            f'<cols>{cols}</cols>'
            f'<sheetData>{"".join(rows_xml)}</sheetData>'
            f'{auto_filter}'
            '</worksheet>')


def _sheet_name(title: str, used: set[str]) -> str:
    """Название листа: не длиннее 31 символа, без запрещённых символов, без повторов."""
    name = _ILLEGAL_SHEET.sub(" ", title).strip().strip("'")[:31] or "Лист"
    base, number = name, 2
    while name.lower() in used:
        suffix = f" ({number})"
        name = base[:31 - len(suffix)] + suffix
        number += 1
    used.add(name.lower())
    return name


STYLES_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
    '<fonts count="2">'
    '<font><sz val="11"/><name val="Calibri"/><family val="2"/></font>'
    '<font><b/><sz val="11"/><name val="Calibri"/><family val="2"/></font>'
    '</fonts>'
    '<fills count="3">'
    '<fill><patternFill patternType="none"/></fill>'
    '<fill><patternFill patternType="gray125"/></fill>'
    '<fill><patternFill patternType="solid"><fgColor rgb="FFDDE4F7"/><bgColor indexed="64"/></patternFill></fill>'
    '</fills>'
    '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
    '<cellXfs count="3">'
    '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
    '<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1" applyAlignment="1">'
    '<alignment vertical="top" wrapText="1"/></xf>'
    '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1">'
    '<alignment vertical="top" wrapText="1"/></xf>'
    '</cellXfs>'
    '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
    '</styleSheet>'
)


def _write_workbook(sheets: list[tuple[str, str]]) -> bytes:
    used: set[str] = set()
    names = [_sheet_name(title, used) for title, _ in sheets]

    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/styles.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        + "".join(f'<Override PartName="/xl/worksheets/sheet{number}.xml" '
                  'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                  for number in range(1, len(sheets) + 1))
        + '</Types>'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/>'
        '</Relationships>'
    )
    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets>'
        + "".join(f'<sheet name="{escape(name, {chr(34): "&quot;"})}" sheetId="{number}" r:id="rId{number}"/>'
                  for number, name in enumerate(names, start=1))
        + '</sheets></workbook>'
    )
    workbook_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + "".join(f'<Relationship Id="rId{number}" '
                  'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                  f'Target="worksheets/sheet{number}.xml"/>'
                  for number in range(1, len(sheets) + 1))
        + f'<Relationship Id="rId{len(sheets) + 1}" '
          'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
          'Target="styles.xml"/>'
        + '</Relationships>'
    )

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", root_rels)
        archive.writestr("xl/workbook.xml", workbook)
        archive.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
        archive.writestr("xl/styles.xml", STYLES_XML)
        for number, (_, sheet_xml) in enumerate(sheets, start=1):
            archive.writestr(f"xl/worksheets/sheet{number}.xml", sheet_xml)
    return buffer.getvalue()
