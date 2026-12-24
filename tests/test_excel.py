"""Выгрузка в Excel (.xlsx): лист на методику, строка на прохождение."""

import io
import re
import unittest
import xml.etree.ElementTree as ET
import zipfile

from portrait.core.excel import SavedResult, build_results_workbook
from portrait.core.models import AnswerRecord, MethodResult, ScaleScore, Status
from portrait.sources.json_source import JsonSource

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
REL_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def read_workbook(content: bytes) -> dict[str, list[list[object]]]:
    """Читает .xlsx обратно: {название листа: строки}. Пустые ячейки — пустые строки."""
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        assert archive.testzip() is None
        names = archive.namelist()
        for required in ("[Content_Types].xml", "_rels/.rels", "xl/workbook.xml", "xl/styles.xml"):
            assert required in names, required
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        sheets = {}
        for number, sheet in enumerate(workbook.find("m:sheets", NS), start=1):
            assert sheet.get(REL_NS) == f"rId{number}"
            root = ET.fromstring(archive.read(f"xl/worksheets/sheet{number}.xml"))
            rows = []
            for row in root.find("m:sheetData", NS):
                values = {}
                for cell in row:
                    column = re.match(r"[A-Z]+", cell.get("r")).group()
                    index = 0
                    for letter in column:
                        index = index * 26 + ord(letter) - ord("A") + 1
                    if cell.get("t") == "inlineStr":
                        values[index - 1] = cell.find("m:is/m:t", NS).text or ""
                    else:
                        text = cell.find("m:v", NS).text
                        values[index - 1] = float(text) if "." in text else int(text)
                rows.append([values.get(i, "") for i in range(max(values, default=-1) + 1)])
            sheets[sheet.get("name")] = rows
        return sheets


def saved(login, created_at, results, **user):
    return SavedResult(user={"login": login, **user}, created_at=created_at, results=results)


def m15_result(answers):
    return MethodResult("m15", "КМ", Status.OK, scores=[ScaleScore("Закрытые вопросы", 2)],
                        interpretation="Обоснования оценивает эксперт", answered=len(answers), total=23,
                        answers=answers)


class WorkbookTests(unittest.TestCase):

    def setUp(self):
        self.methods = JsonSource().load_methods()
        anna = saved("anna", "2026-12-24T10:00:00", [
            MethodResult("m02", "Идентичность", Status.PARTIAL,
                         scores=[ScaleScore("Самооценка", 12, "средний"), ScaleScore("Целостность", 7.5)],
                         answered=2, total=16,
                         answers=[AnswerRecord("m02_q01", 1, "Вопрос 1", "Согласен"),
                                  AnswerRecord("m02_q03", 3, "Вопрос 3", "Не согласен")]),
            m15_result([AnswerRecord("m15_q01", 1, "Задание 1. Условие\nа) Можно ли?", "Нет"),
                        AnswerRecord("m15_q02", 2, "Задание 1. Условие\nб) Что сделать?", "Строка 1\nстрока 2 <&>",
                                     written=True)]),
            MethodResult.no_data("m20", "ЭИ", "Нет ни одного ответа", total=8),
        ], full_name="Иванова Анна", group="ПИ-21", gender="Женский", age=17)
        # Старый файл: без пола и возраста; сохранён раньше, но передан вторым
        petr = saved("petr", "2026-12-01T09:30:00", [m15_result([AnswerRecord("m15_q01", 1, "?", "Да")])],
                     full_name="Петров Пётр", group="ПИ-22")
        self.book = read_workbook(build_results_workbook([anna, petr], self.methods))

    def test_sheet_per_method_in_order(self):
        # Лист — на методику с ответами, по порядку методик; m20 без данных листа не получает
        self.assertEqual([name[:3] for name in self.book], ["m02", "m15"])
        self.assertTrue(all(len(name) <= 31 for name in self.book))

    def test_row_per_attempt_with_profile_scores_and_answers(self):
        header, *rows = self.book[next(name for name in self.book if name.startswith("m02"))]
        self.assertEqual(header[:8], ["Дата и время", "Логин", "ФИО", "Группа", "Пол", "Возраст", "Статус", "Отвечено"])
        self.assertEqual(header[8:12], ["Самооценка", "Самооценка — уровень", "Целостность", "Вывод"])
        # Все 16 вопросов методики — в заголовке, даже без ответов
        self.assertEqual(len(header), 12 + 16)
        self.assertTrue(header[12].startswith("1. "))
        self.assertTrue(header[27].startswith("16. "))

        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row[:8], ["2026-12-24 10:00:00", "anna", "Иванова Анна", "ПИ-21", "Женский", 17,
                                   "частично", "2 из 16"])
        self.assertEqual(row[8:11], [12, "средний", 7.5])  # баллы — числами
        self.assertEqual(row[12:15], ["Согласен", "", "Не согласен"])  # пропуск — пустая ячейка

    def test_rows_sorted_by_date_and_written_answers_kept(self):
        header, *rows = self.book[next(name for name in self.book if name.startswith("m15"))]
        self.assertEqual([row[1] for row in rows], ["petr", "anna"])
        self.assertEqual(rows[0][4:6], ["", ""])  # у старой записи нет пола и возраста
        self.assertEqual(header[10], "1. Задание 1. а) Можно ли на основании этого сделать вывод, что белые листья…")
        self.assertEqual(rows[1][10:12], ["Нет", "Строка 1\nстрока 2 <&>"])
        self.assertEqual(rows[1][9], "Обоснования оценивает эксперт")

    def test_without_methods_headers_from_answers(self):
        anna = saved("anna", "2026-12-24T10:00:00",
                     [m15_result([AnswerRecord("m15_q02", 2, "Задание 1. Условие\nб) Что сделать?", "Так",
                                               written=True)])])
        book = read_workbook(build_results_workbook([anna]))
        header, row = next(iter(book.values()))
        self.assertEqual(header[-1], "2. Задание 1. б) Что сделать?")
        self.assertEqual(row[-1], "Так")

    def test_empty_workbook(self):
        book = read_workbook(build_results_workbook([]))
        self.assertEqual(list(book), ["Нет данных"])

    def test_illegal_characters_removed(self):
        anna = saved("anna\x01", "2026-12-24T10:00:00",
                     [m15_result([AnswerRecord("m15_q01", 1, "?", "Да\x0b")])], full_name="x" * 40000)
        _, row = next(iter(read_workbook(build_results_workbook([anna])).values()))
        self.assertEqual(row[1], "anna")
        self.assertEqual(len(row[2]), 32767)
        self.assertEqual(row[-1], "Да")


if __name__ == "__main__":
    unittest.main()
