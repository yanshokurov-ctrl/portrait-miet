"""Тесты учётных записей и ролей (portrait/core/auth.py).

Все файлы создаются во временной папке, рабочая папка проекта не меняется.
"""

import json
import tempfile
import unittest
from pathlib import Path

from portrait.core.auth import CSV_HEADER, AuthError, AuthManager, Profile, validate_password, validate_profile
from portrait.core.collector import collect
from portrait.core.models import MethodResult, ScaleScore, Status, AnswerRecord


class AuthManagerTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp = Path(self.temp_dir.name)
        self.users_path = self.temp / "data" / "users.json"
        self.auth = AuthManager(self.users_path, self.temp / "results")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_default_admin_created(self):
        self.assertTrue(self.users_path.exists())
        account = self.auth.authenticate("admin", "admin", expected_role="admin")
        self.assertEqual(account.role, "admin")
        self.assertTrue(self.auth.has_default_password("admin"))

    def test_admin_password_is_not_stored_in_plain_text(self):
        self.auth.change_admin_password("admin", "секрет")
        self.assertNotIn("секрет", self.users_path.read_text(encoding="utf-8"))
        self.assertIsNone(self.auth.get_user_password("admin"))

    def test_admin_can_see_user_password(self):
        self.auth.create_user("ivan", "pass1", ["m01", "m02"])
        self.assertEqual(self.auth.get_user_password("ivan"), "pass1")
        self.assertIsNone(self.auth.get_user_password("нет такого"))
        # Пароль сохраняется между запусками
        reloaded = AuthManager(self.users_path, self.temp / "results")
        self.assertEqual(reloaded.get_user_password("ivan"), "pass1")

    def test_old_user_without_saved_password(self):
        # Пользователь из старого users.json: есть только хеш
        data = json.loads(self.users_path.read_text(encoding="utf-8"))
        data["users"].append({"login": "old", "password_hash": "x", "role": "user"})
        self.users_path.write_text(json.dumps(data), encoding="utf-8")
        reloaded = AuthManager(self.users_path, self.temp / "results")
        self.assertIn("old", reloaded.list_users())
        self.assertIsNone(reloaded.get_user_password("old"))

    def test_password_length(self):
        validate_password("x" * 12)
        with self.assertRaises(AuthError):
            validate_password("x" * 13)
        with self.assertRaises(AuthError):
            validate_password("")

    def test_change_admin_password(self):
        self.auth.change_admin_password("admin", "новый")
        self.assertFalse(self.auth.has_default_password("admin"))
        with self.assertRaises(AuthError):
            self.auth.authenticate("admin", "admin")
        with self.assertRaises(AuthError):
            self.auth.change_admin_password("admin", "x" * 13)
        # Новый пароль сохраняется между запусками
        reloaded = AuthManager(self.users_path, self.temp / "results")
        reloaded.authenticate("admin", "новый", expected_role="admin")

    def test_only_admin_password_changed_here(self):
        self.auth.create_user("ivan", "pass1", ["m01", "m02"])
        with self.assertRaises(AuthError):
            self.auth.change_admin_password("ivan", "другой")

    def test_create_user(self):
        self.auth.create_user(" ivan ", "pass1", ["m01", "m02"])
        self.assertEqual(self.auth.list_users(), ["ivan"])
        self.auth.authenticate("ivan", "pass1", expected_role="user")
        with self.assertRaises(AuthError):
            self.auth.create_user("ivan", "другой", ["m01", "m02"])
        with self.assertRaises(AuthError):
            self.auth.create_user("", "pass1", ["m01", "m02"])
        with self.assertRaises(AuthError):
            self.auth.create_user("petr", "x" * 13, ["m01", "m02"])

    def test_assigned_methods(self):
        # Повторы убираются, порядок — как в справочнике методик
        account = self.auth.create_user("ivan", "pass1", ["m15", " m02 ", "m15"])
        self.assertEqual(account.methods, ["m02", "m15"])
        self.assertEqual(self.auth.get_user_methods("ivan"), ["m02", "m15"])
        with self.assertRaisesRegex(AuthError, "хотя бы одну методику"):
            self.auth.create_user("petr", "pass2", [])
        with self.assertRaisesRegex(AuthError, "Неизвестные методики: m99"):
            self.auth.create_user("petr", "pass2", ["m01", "m99"])
        self.assertEqual(self.auth.list_users(), ["ivan"])  # с ошибкой пользователь не создаётся

        self.assertEqual(self.auth.assign_methods(" ivan ", ["m20", "m01", "m03"]), ["m01", "m03", "m20"])
        with self.assertRaisesRegex(AuthError, "хотя бы одну"):
            self.auth.assign_methods("ivan", [""])
        with self.assertRaisesRegex(AuthError, "не найден"):
            self.auth.assign_methods("admin", ["m01"])
        with self.assertRaisesRegex(AuthError, "не найден"):
            self.auth.assign_methods("нет такого", ["m01"])
        self.assertEqual(self.auth.get_user_methods("admin"), [])

        # Назначение сохраняется между запусками
        reloaded = AuthManager(self.users_path, self.temp / "results")
        self.assertEqual(reloaded.get_user_methods("ivan"), ["m01", "m03", "m20"])

    def test_old_users_file_without_methods(self):
        # Пользователи, созданные до назначения методик, загружаются с пустым списком
        self.users_path.write_text(
            '{"users": [{"login": "old", "password_hash": "x", "role": "user"},'
            ' {"login": "bad", "password_hash": "x", "role": "user", "methods": ["m99", "m05"]}]}',
            encoding="utf-8")
        reloaded = AuthManager(self.users_path, self.temp / "results")
        self.assertEqual(reloaded.get_user_methods("old"), [])
        self.assertEqual(reloaded.get_user_methods("bad"), ["m05"])

    def test_delete_user(self):
        self.auth.create_user("ivan", "pass1", ["m01", "m02"])
        self.auth.create_user("petr", "pass2", ["m01", "m02"])
        self.auth.delete_user(" ivan ")
        self.assertEqual(self.auth.list_users(), ["petr"])
        with self.assertRaisesRegex(AuthError, "Неверный логин или пароль"):
            self.auth.authenticate("ivan", "pass1")
        # Удаление сохраняется между запусками, логин можно занять снова
        reloaded = AuthManager(self.users_path, self.temp / "results")
        self.assertEqual(reloaded.list_users(), ["petr"])
        reloaded.create_user("ivan", "новый", ["m01", "m02"])

    def test_delete_user_errors(self):
        with self.assertRaisesRegex(AuthError, "не найден"):
            self.auth.delete_user("нет такого")
        with self.assertRaisesRegex(AuthError, "Администратора удалить нельзя"):
            self.auth.delete_user("admin")
        self.auth.authenticate("admin", "admin", expected_role="admin")

    def test_roles_do_not_mix(self):
        self.auth.create_user("ivan", "pass1", ["m01", "m02"])
        with self.assertRaisesRegex(AuthError, "администратора"):
            self.auth.authenticate("ivan", "pass1", expected_role="admin")
        with self.assertRaisesRegex(AuthError, "пользователя"):
            self.auth.authenticate("admin", "admin", expected_role="user")

    def test_wrong_password(self):
        with self.assertRaisesRegex(AuthError, "Неверный логин или пароль"):
            self.auth.authenticate("admin", "не тот")
        with self.assertRaisesRegex(AuthError, "Неверный логин или пароль"):
            self.auth.authenticate("нет такого", "admin")

    def test_save_user_result(self):
        result = MethodResult("m01", "Оценка особенностей личности", Status.OK,
                              scores=[ScaleScore("Шкала", 5)], answered=3, total=3)
        portrait = collect([result], "ivan")
        profile = Profile("Иванов Иван", "ПИ-21", "Мужской", 17)
        json_path = self.auth.save_user_result("ivan", portrait, profile)
        data = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(data["respondent_id"], "ivan")
        self.assertEqual(data["user"], {"login": "ivan", "full_name": "Иванов Иван", "group": "ПИ-21",
                                        "gender": "Мужской", "age": 17})

        self.auth.save_user_result("ivan", portrait, profile)
        rows = self.auth.excel_path.read_text(encoding="utf-8-sig").splitlines()
        # Заголовок один, по строке на каждую пройденную методику (методики без данных не пишутся)
        self.assertEqual(len(rows), 3)
        self.assertTrue(rows[0].startswith("Дата и время;Логин пользователя"))
        self.assertIn(";ivan;Иванов Иван;ПИ-21;Мужской;17;m01;", rows[1])

        header, table_rows = self.auth.read_results_table()
        self.assertEqual(header[2:6], ["ФИО", "Группа", "Пол", "Возраст"])
        self.assertEqual(len(table_rows), 2)

    def test_text_answers_in_table(self):
        result = MethodResult("m15", "Тест", Status.OK, scores=[ScaleScore("Шкала", 1)], answered=2, total=2,
                              answers=[AnswerRecord("m15_q01", 1, "Задание 1. Условие\nа) Можно ли?", "Нет"),
                                       AnswerRecord("m15_q02", 2, "Задание 1. Условие\nб) Что сделать?",
                                                    "Проверить; на свету", written=True),
                                       AnswerRecord("m15_q05", 5, "Обоснуй свой выбор.", "Так логично", written=True)])
        self.auth.save_user_result("ivan", collect([result], "ivan"), Profile("Иванов Иван", "ПИ-21", "Мужской", 17))
        header, rows = self.auth.read_results_table()
        self.assertEqual(header[-1], "Письменные ответы")
        self.assertEqual(rows[0][-1], "Задание 1. б) Что сделать?\nОтвет: Проверить; на свету\n\n"
                                       "Обоснуй свой выбор.\nОтвет: Так логично")

    def test_old_table_gets_new_columns(self):
        # Таблица прежнего формата (без пола и возраста): старые строки сохраняются
        self.auth.results_dir.mkdir(parents=True)
        self.auth.excel_path.write_text(
            "Дата и время;Логин пользователя;ФИО;Группа;ID методики;Название методики;Статус;Баллы по шкалам\n"
            "2026-12-01 10:00:00;petr;Петров Пётр;ПИ-22;m03;Критическое мышление;готово;Шкала: 3\n",
            encoding="utf-8-sig")
        result = MethodResult("m01", "Оценка особенностей личности", Status.OK,
                              scores=[ScaleScore("Шкала", 5)], answered=3, total=3)
        self.auth.save_user_result("ivan", collect([result], "ivan"), Profile("Иванов Иван", "ПИ-21", "Мужской", 17))
        header, rows = self.auth.read_results_table()
        self.assertEqual(tuple(header), CSV_HEADER)
        self.assertEqual(rows[0], ["2026-12-01 10:00:00", "petr", "Петров Пётр", "ПИ-22", "", "",
                                   "m03", "Критическое мышление", "готово", "Шкала: 3", ""])
        self.assertEqual(rows[1][1:6], ["ivan", "Иванов Иван", "ПИ-21", "Мужской", "17"])

    def test_read_results_table_without_file(self):
        header, rows = self.auth.read_results_table()
        self.assertEqual(rows, [])
        self.assertIn("ФИО", header)


class ValidateProfileTests(unittest.TestCase):

    def test_valid(self):
        profile = validate_profile("  Иванов   Иван ", " ПИ-21 ", "Женский", " 17 ")
        self.assertEqual(profile, Profile("Иванов Иван", "ПИ-21", "Женский", 17))
        for alias, gender in (("м", "Мужской"), ("1", "Мужской"), ("Ж", "Женский"), ("2", "Женский")):
            self.assertEqual(validate_profile("А", "Б", alias, 18).gender, gender)
        self.assertEqual(validate_profile("А", "Б", "м", "10").age, 10)
        self.assertEqual(validate_profile("А", "Б", "м", "99").age, 99)

    def test_invalid(self):
        cases = [
            (("", "ПИ-21", "м", "17"), "Укажите ФИО"),
            (("А" * 121, "ПИ-21", "м", "17"), "ФИО должно быть"),
            (("Иванов", " ", "м", "17"), "Укажите группу"),
            (("Иванов", "Г" * 41, "м", "17"), "Название группы"),
            (("Иванов", "ПИ-21", "", "17"), "Укажите пол"),
            (("Иванов", "ПИ-21", "другое", "17"), "Укажите пол"),
            (("Иванов", "ПИ-21", "м", ""), "Возраст"),
            (("Иванов", "ПИ-21", "м", "9"), "Возраст"),
            (("Иванов", "ПИ-21", "м", "100"), "Возраст"),
            (("Иванов", "ПИ-21", "м", "17.5"), "Возраст"),
            (("Иванов", "ПИ-21", "м", "-17"), "Возраст"),
        ]
        for args, message in cases:
            with self.subTest(args=args), self.assertRaisesRegex(AuthError, message):
                validate_profile(*args)


if __name__ == "__main__":
    unittest.main()
