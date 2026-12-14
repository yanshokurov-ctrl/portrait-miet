"""Тесты веб-интерфейса (portrait/web/app.py).

Сервер поднимается на свободном порту в отдельном потоке, учётные записи
и ответы — во временной папке, методики — тестовые (tests/fixtures/methods).
"""

import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import HTTPServer
from pathlib import Path

from portrait.core.auth import AuthManager
from portrait.web.app import PortraitWebHandler

FIXTURES = Path(__file__).parent / "fixtures" / "methods"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Не переходим по 303 сами — проверяем, куда сервер отправляет."""

    def redirect_request(self, *args, **kwargs):
        return None


class WebTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        temp = Path(self.temp_dir.name)
        self.auth = AuthManager(temp / "users.json", temp / "results")
        self.auth.create_user("ivan", "pass1")

        handler = type("Handler", (PortraitWebHandler,),
                       {"auth": self.auth, "methods_folder": FIXTURES, "sessions": {}})
        self.server = HTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.opener = urllib.request.build_opener(_NoRedirect, urllib.request.ProxyHandler({}))

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.temp_dir.cleanup()

    def request(self, path, form=None):
        """Возвращает (код, текст ответа или адрес перехода)."""
        data = urllib.parse.urlencode(form, doseq=True).encode() if form is not None else None
        try:
            with self.opener.open(self.base + path, data, timeout=5) as response:
                return response.status, response.read().decode("utf-8-sig")
        except urllib.error.HTTPError as error:
            if error.code == 303:
                return 303, error.headers["Location"]
            return error.code, error.read().decode("utf-8")

    def login(self, role, user_login, password):
        code, location = self.request("/login", {"role": role, "login": user_login, "password": password})
        self.assertEqual(code, 303, location)
        return location.split("sid=")[1]

    def test_login_page_offers_both_roles(self):
        code, page = self.request("/")
        self.assertEqual(code, 200)
        self.assertIn("Войти как Пользователь", page)
        self.assertIn("Войти как Администратор", page)

    def test_wrong_password_and_wrong_role(self):
        _, page = self.request("/login", {"role": "user", "login": "ivan", "password": "нет"})
        self.assertIn("Неверный логин или пароль", page)
        _, page = self.request("/login", {"role": "admin", "login": "ivan", "password": "pass1"})
        self.assertIn("не имеет прав администратора", page)

    def test_admin_panel(self):
        sid = self.login("admin", "admin", "admin")
        _, page = self.request(f"/admin?sid={sid}")
        self.assertIn("стандартный пароль", page)

        _, page = self.request("/admin_action", {"sid": sid, "action": "create_user",
                                                 "new_login": "petr", "new_pass": "x" * 13})
        self.assertIn("не более 12 символов", page)
        _, page = self.request("/admin_action", {"sid": sid, "action": "create_user",
                                                 "new_login": "petr", "new_pass": "x" * 12})
        self.assertIn("Пользователь «petr» создан.", page)
        _, page = self.request("/admin_action", {"sid": sid, "action": "change_pass", "admin_pass": "новый"})
        self.assertIn("Пароль администратора изменён.", page)
        _, page = self.request("/admin_action", {"sid": sid, "action": "что-то"})
        self.assertIn("Неизвестное действие", page)

        code, csv_text = self.request(f"/export_csv?sid={sid}")
        self.assertEqual(code, 200)
        self.assertIn("Пока нет данных", csv_text)

    def test_user_cannot_open_admin_pages(self):
        sid = self.login("user", "ivan", "pass1")
        _, page = self.request(f"/admin?sid={sid}")
        self.assertIn("Сессия не найдена", page)
        _, page = self.request(f"/export_csv?sid={sid}")
        self.assertIn("Сессия не найдена", page)

    def test_logout_ends_session(self):
        sid = self.login("user", "ivan", "pass1")
        self.request(f"/logout?sid={sid}")
        _, page = self.request(f"/select?sid={sid}")
        self.assertIn("Сессия не найдена", page)

    def test_exactly_two_different_methods(self):
        sid = self.login("user", "ivan", "pass1")
        for chosen in (["m01"], ["m01", "m01"], ["m01", "m02", "m03"], ["x", "y"], ["m01", "x"]):
            code, page = self.request("/start_survey", {"sid": sid, "method_id": chosen})
            self.assertEqual(code, 200, chosen)
            self.assertIn("Нужно выбрать ровно 2 разные методики", page)

    def test_survey_before_start_redirects(self):
        sid = self.login("user", "ivan", "pass1")
        self.assertEqual(self.request(f"/survey?sid={sid}"), (303, f"/select?sid={sid}"))
        self.assertEqual(self.request("/answer", {"sid": sid, "answer": "1"}), (303, f"/select?sid={sid}"))

    def test_full_survey(self):
        sid = self.login("user", "ivan", "pass1")
        self.assertEqual(self.request("/start_survey", {"sid": sid, "method_id": ["m02", "m01"]}),
                         (303, f"/survey?sid={sid}"))

        _, page = self.request("/answer", {"sid": sid, "answer": "abc"})
        self.assertIn("Введите номер варианта", page)

        # m01: три шкалы, m02: выбор, число, шкала
        for answer in ["1", "2", "3", "1", "4", "3"]:
            self.request("/answer", {"sid": sid, "answer": answer})
        _, page = self.request(f"/survey?sid={sid}")
        self.assertIn("Опрос завершён", page)
        self.assertIn("Методик: 2 — готово 2", page)
        self.assertNotIn("Нет данных:", page)

        # Повторная отправка формы после конца опроса ничего не ломает
        self.assertEqual(self.request("/answer", {"sid": sid, "answer": "1"}), (303, f"/survey?sid={sid}"))

        # Ответы видны администратору в таблице для Excel
        admin_sid = self.login("admin", "admin", "admin")
        _, csv_text = self.request(f"/export_csv?sid={admin_sid}")
        self.assertIn(";ivan;m01;", csv_text)
        self.assertIn(";ivan;m02;", csv_text)

        # Новое прохождение не показывает старый результат
        self.request("/start_survey", {"sid": sid, "method_id": ["m01", "m03"]})
        _, page = self.request(f"/survey?sid={sid}")
        self.assertIn("Вопрос 1 из 6", page)


if __name__ == "__main__":
    unittest.main()
