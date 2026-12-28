"""Тесты сайта (portrait/web/app.py и pages.py).

Сервер поднимается на свободном порту в отдельном потоке, учётные записи
и ответы — во временной папке, методики — тестовые (tests/fixtures/methods:
m01 — три шкалы, m02 — выбор, число, шкала, m03 — шкала, выбор, текст).
У каждого «браузера» свои cookie, поэтому можно войти сразу админом и пользователем.
"""

import http.cookiejar
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from portrait.core.auth import AuthManager, hash_password
from portrait.web.app import PortraitWebHandler
from tests.test_excel import read_workbook

REAL_METHODS = Path(__file__).resolve().parent.parent / "portrait" / "methods" / "data"
FIXTURES = Path(__file__).parent / "fixtures" / "methods"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Не переходим по 303 сами — проверяем, куда сервер отправляет."""

    def redirect_request(self, *args, **kwargs):
        return None


class Browser:
    """Простейший браузер: хранит cookie, отправляет формы, не ходит по редиректам."""

    def __init__(self, base):
        self.base = base
        self.opener = urllib.request.build_opener(
            _NoRedirect, urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def get(self, path):
        return self._open(path, None)

    def get_file(self, path):
        """Скачивает файл: (код, заголовки, байты)."""
        with self.opener.open(self.base + path, None, timeout=5) as response:
            return response.status, response.headers, response.read()

    def post(self, path, form):
        return self._open(path, urllib.parse.urlencode(form, doseq=True).encode())

    def _open(self, path, data):
        """Возвращает (код, текст страницы или адрес перехода)."""
        try:
            with self.opener.open(self.base + path, data, timeout=5) as response:
                return response.status, response.read().decode("utf-8-sig")
        except urllib.error.HTTPError as error:
            if error.code == 303:
                return 303, error.headers["Location"]
            return error.code, error.read().decode("utf-8")


class WebTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        temp = Path(self.temp_dir.name)
        self.auth = AuthManager(temp / "users.json", temp / "results")
        self.auth.create_user("ivan", "pass1", ["m01", "m02"])

        handler = type("Handler", (PortraitWebHandler,),
                       {"auth": self.auth, "methods_folder": FIXTURES, "sessions": {}})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.temp_dir.cleanup()

    def login(self, role, user_login, password):
        browser = Browser(self.base)
        code, location = browser.post("/login", {"role": role, "login": user_login, "password": password})
        self.assertEqual(code, 303, location)
        return browser, location

    def user_ready(self):
        """Пользователь вошёл и заполнил анкету."""
        browser, location = self.login("user", "ivan", "pass1")
        self.assertEqual(location, "/profile")
        self.assertEqual(browser.post("/profile", {"full_name": "Иванов  Иван", "group": "ПИ-21",
                                                   "gender": "Женский", "age": "17"}),
                         (303, "/select"))
        return browser

    # -- вход ---------------------------------------------------------------

    def test_login_page_in_miet_style(self):
        code, page = Browser(self.base).get("/")
        self.assertEqual(code, 200)
        self.assertIn("Пользователь", page)
        self.assertIn("Администратор", page)
        self.assertIn("Продолжить", page)
        self.assertIn("/static/miet_logo.svg", page)

    def test_static_files(self):
        browser = Browser(self.base)
        for name, content_type in (("style.css", "text/css"), ("app.js", "text/javascript"),
                                   ("miet_logo.svg", "image/svg+xml"), ("unbounded-cyrillic.woff2", "font/woff2")):
            with browser.opener.open(f"{self.base}/static/{name}", timeout=5) as response:
                self.assertEqual(response.status, 200, name)
                self.assertTrue(response.headers["Content-Type"].startswith(content_type), name)
        self.assertEqual(browser.get("/static/../app.py")[0], 404)
        self.assertEqual(browser.get("/static/missing.css")[0], 404)
        self.assertEqual(browser.get("/no-such-page")[0], 404)

    def test_wrong_password_and_wrong_role(self):
        browser = Browser(self.base)
        _, page = browser.post("/login", {"role": "user", "login": "ivan", "password": "нет"})
        self.assertIn("Неверный логин или пароль", page)
        _, page = browser.post("/login", {"role": "admin", "login": "ivan", "password": "pass1"})
        self.assertIn("не имеет прав администратора", page)

    def test_logout_ends_session(self):
        browser = self.user_ready()
        self.assertEqual(browser.get("/logout"), (303, "/"))
        _, page = browser.get("/select")
        self.assertIn("Сессия не найдена", page)

    # -- администратор ------------------------------------------------------

    def test_admin_panel(self):
        admin, location = self.login("admin", "admin", "admin")
        self.assertEqual(location, "/admin")
        _, page = admin.get("/admin")
        self.assertIn("стандартный пароль", page)
        self.assertIn("Ответов пока нет", page)

        _, page = admin.post("/admin_action", {"action": "create_user", "new_login": "petr", "new_pass": "x" * 13})
        self.assertIn("не более 12 символов", page)
        # Без методик пользователя создать нельзя; введённый логин и отмеченные методики остаются в форме
        _, page = admin.post("/admin_action", {"action": "create_user", "new_login": "petr", "new_pass": "x" * 12})
        self.assertIn("Назначьте пользователю хотя бы одну методику", page)
        self.assertIn('value="petr"', page)
        _, page = admin.post("/admin_action", {"action": "create_user", "new_login": "petr", "new_pass": "x" * 12,
                                               "method_id": ["m01", "m99"]})
        self.assertIn("Неизвестные методики: m99", page)
        self.assertIn('value="m01" checked', page)
        self.assertEqual(self.auth.list_users(), ["ivan"])

        _, page = admin.post("/admin_action", {"action": "create_user", "new_login": "petr", "new_pass": "x" * 12,
                                               "method_id": ["m15", "m01"]})
        self.assertIn("Пользователь «petr» создан. Назначено методик: 2.", page)
        self.assertIn('<span class="chip-login">petr</span>', page)
        self.assertEqual(self.auth.get_user_methods("petr"), ["m01", "m15"])
        # В форме создания — все 20 методик с номерами и названиями
        self.assertIn("15. Тест-опросник критического мышления (КМ)</span>", page)
        _, page = admin.post("/admin_action", {"action": "change_pass", "admin_pass": "новый"})
        self.assertIn("Пароль администратора изменён.", page)
        _, page = admin.post("/admin_action", {"action": "что-то"})
        self.assertIn("Неизвестное действие", page)

        code, csv_text = admin.get("/export_csv")
        self.assertEqual(code, 200)
        self.assertIn("Пока нет данных", csv_text)
        code, headers, content = admin.get_file("/export_xlsx")
        self.assertEqual(code, 200)
        self.assertEqual(list(read_workbook(content)), ["Нет данных"])

    def test_admin_assigns_methods(self):
        self.auth.create_user("petr", "pass2", ["m03"])
        admin, _ = self.login("admin", "admin", "admin")
        _, page = admin.get("/admin")
        # Рядом с логином — сколько методик назначено
        self.assertIn('<span class="chip-count" title="1. Оценка особенностей личности\n'
                      '2. Индекс устойчивости идентичности">2 методики</span>', page)
        # Блок назначения: выбран первый пользователь, отмечены его методики; у каждого логина — его методики
        self.assertIn('<option value="ivan" data-methods="m01 m02" selected>ivan</option>', page)
        self.assertIn('<option value="petr" data-methods="m03">petr</option>', page)
        assign_form = page[page.index('id="assign-form"'):]
        self.assertIn('value="m02" checked', assign_form)
        self.assertNotIn('value="m03" checked', assign_form)

        _, page = admin.post("/admin_action", {"action": "assign_methods", "login": "petr",
                                               "method_id": ["m20", "m05"]})
        self.assertIn("Пользователю «petr» назначено методик: 2.", page)
        self.assertEqual(self.auth.get_user_methods("petr"), ["m05", "m20"])
        self.assertIn('<option value="petr" data-methods="m05 m20" selected>petr</option>', page)

        _, page = admin.post("/admin_action", {"action": "assign_methods", "login": "petr"})
        self.assertIn("Назначьте пользователю хотя бы одну методику", page)
        self.assertEqual(self.auth.get_user_methods("petr"), ["m05", "m20"])
        _, page = admin.post("/admin_action", {"action": "assign_methods", "login": "admin", "method_id": ["m01"]})
        self.assertIn("не найден", page)

        # Пользователь не может назначить методики себе
        user = self.user_ready()
        _, page = user.post("/admin_action", {"action": "assign_methods", "login": "ivan", "method_id": ["m03"]})
        self.assertIn("Сессия не найдена", page)
        self.assertEqual(self.auth.get_user_methods("ivan"), ["m01", "m02"])

    def test_admin_deletes_user(self):
        user = self.user_ready()  # ivan сейчас на сайте
        admin, _ = self.login("admin", "admin", "admin")
        _, page = admin.get("/admin")
        self.assertIn('name="action" value="delete_user"', page)
        self.assertIn("Удалить пользователя «ivan»?", page)

        _, page = admin.post("/admin_action", {"action": "delete_user", "login": "ivan"})
        self.assertIn("Пользователь «ivan» удалён.", page)
        self.assertIn("Пользователи (0)", page)
        self.assertEqual(self.auth.list_users(), [])

        # Удалённый пользователь сразу выходит и больше не может войти
        _, page = user.get("/select")
        self.assertIn("Сессия не найдена", page)
        _, page = Browser(self.base).post("/login", {"role": "user", "login": "ivan", "password": "pass1"})
        self.assertIn("Неверный логин или пароль", page)

        _, page = admin.post("/admin_action", {"action": "delete_user", "login": "ivan"})
        self.assertIn("не найден", page)
        _, page = admin.post("/admin_action", {"action": "delete_user", "login": "admin"})
        self.assertIn("Администратора удалить нельзя", page)

    def test_admin_sees_user_password_hidden(self):
        admin, _ = self.login("admin", "admin", "admin")
        _, page = admin.get("/admin")
        # Пароль скрыт точками (type="password"), только для чтения и не отправляется формой
        self.assertIn('class="secret" type="password" value="pass1" readonly', page)
        self.assertNotIn('name="password" value="pass1"', page)
        self.assertIn("Показать пароль пользователя ivan", page)
        # Изменить пароль пользователя через сайт нельзя
        _, page = admin.post("/admin_action", {"action": "change_user_pass", "login": "ivan", "new_pass": "x"})
        self.assertIn("Неизвестное действие", page)
        self.auth.authenticate("ivan", "pass1", expected_role="user")

    def test_static_urls_have_version(self):
        _, page = Browser(self.base).get("/")
        self.assertRegex(page, r'href="/static/style\.css\?v=[0-9a-f]{10}"')
        self.assertRegex(page, r'src="/static/app\.js\?v=[0-9a-f]{10}"')

    def test_user_cannot_delete_users(self):
        browser = self.user_ready()
        _, page = browser.post("/admin_action", {"action": "delete_user", "login": "ivan"})
        self.assertIn("Сессия не найдена", page)
        self.assertEqual(self.auth.list_users(), ["ivan"])

    def test_user_cannot_open_admin_pages(self):
        browser = self.user_ready()
        _, page = browser.get("/admin")
        self.assertIn("Сессия не найдена", page)
        for path in ("/export_csv", "/export_xlsx"):
            _, page = browser.get(path)
            self.assertIn("Сессия не найдена", page)
        _, page = browser.post("/admin_action", {"action": "create_user", "new_login": "x", "new_pass": "x"})
        self.assertIn("Сессия не найдена", page)

    # -- пользователь -------------------------------------------------------

    def test_profile_required(self):
        browser, _ = self.login("user", "ivan", "pass1")
        self.assertEqual(browser.get("/select"), (303, "/profile"))
        _, page = browser.post("/profile", {"full_name": "  ", "group": "ПИ-21", "gender": "Женский", "age": "17"})
        self.assertIn("Укажите ФИО", page)
        for placeholder in ("ФИО", "Группа", "Возраст"):
            self.assertIn(f'placeholder="{placeholder}"', page)
        self.assertIn('value="Мужской"', page)
        self.assertIn('value="Женский"', page)

        # Ошибка в одном поле — остальные введённые значения сохраняются в форме
        _, page = browser.post("/profile", {"full_name": "Иванов Иван", "group": "ПИ-21", "age": "17"})
        self.assertIn("Укажите пол", page)
        self.assertIn('value="Иванов Иван"', page)
        _, page = browser.post("/profile", {"full_name": "Иванов Иван", "group": "ПИ-21",
                                            "gender": "Мужской", "age": "7"})
        self.assertIn("Возраст — целое число от 10 до 99", page)
        self.assertIn('value="Мужской" checked', page)
        self.assertEqual(browser.get("/select"), (303, "/profile"))

        # Вернуться к анкете можно — поля заполнены прежними значениями
        browser.post("/profile", {"full_name": "Иванов Иван", "group": "ПИ-21", "gender": "Мужской", "age": "18"})
        _, page = browser.get("/profile")
        self.assertIn('value="18"', page)
        self.assertIn('value="Мужской" checked', page)

    def test_user_gets_assigned_methods(self):
        browser = self.user_ready()
        _, page = browser.get("/select")
        self.assertIn("Администратор назначил вам 2 методики", page)
        self.assertNotIn('type="checkbox"', page)  # сам выбрать методики пользователь не может
        self.assertNotIn("Оценка особенностей личности", page)  # названия методик не показываются

        # Присланный формой выбор не учитывается: опрос идёт по назначению администратора
        self.auth.assign_methods("ivan", ["m03"])
        self.assertEqual(browser.post("/start_survey", {"method_id": ["m01", "m02"]}), (303, "/survey"))
        _, page = browser.get("/survey")
        self.assertIn("Методика 1 из 1", page)

    def test_user_without_methods(self):
        self.auth.users_path.write_text(
            '{"users": [{"login": "old", "password_hash": "' + hash_password("pass") + '", "role": "user"}]}',
            encoding="utf-8")
        self.auth._load()
        browser, _ = self.login("user", "old", "pass")
        browser.post("/profile", {"full_name": "Старый", "group": "ПИ-20", "gender": "Мужской", "age": "20"})
        _, page = browser.get("/select")
        self.assertIn("Администратор ещё не назначил вам методики", page)
        self.assertNotIn("Начать", page)
        _, page = browser.post("/start_survey", {})
        self.assertIn("Администратор ещё не назначил вам методики", page)
        self.assertEqual(browser.get("/survey"), (303, "/select"))

    def test_survey_before_start_redirects(self):
        browser = self.user_ready()
        self.assertEqual(browser.get("/survey"), (303, "/select"))
        self.assertEqual(browser.post("/answer", {"action": "next", "answer": "1"}), (303, "/select"))

    def answer(self, browser, value):
        self.assertEqual(browser.post("/answer", {"action": "next", "answer": value}), (303, "/survey"))

    def test_written_answers_of_method_15(self):
        # Настоящие методики: в 15-й ответы набираются с клавиатуры — они должны
        # быть видны в результатах пользователя и в таблице для Excel
        self.server.RequestHandlerClass.methods_folder = REAL_METHODS
        browser = self.user_ready()
        self.auth.assign_methods("ivan", ["m14", "m15"])
        self.assertEqual(browser.post("/start_survey", {}), (303, "/survey"))
        written = 0
        for _ in range(60):
            _, page = browser.get("/survey")
            if "Все методики пройдены" in page:
                break
            if 'value="start"' in page:
                browser.post("/answer", {"action": "start"})
            elif "<textarea" in page:
                written += 1
                # Браузер присылает перевод строки как \r\n
                self.answer(browser, f"Обоснование {written}\r\nвторая строка <b>")
            else:
                self.answer(browser, "1")
        self.assertEqual(written, 15)
        browser.post("/answer", {"action": "finish"})

        _, page = browser.get("/survey")
        self.assertIn("Письменные ответы", page)
        self.assertEqual(page.count('<div class="ta-a">'), 15)
        self.assertIn("Обоснование 1\nвторая строка &lt;b&gt;", page)  # текст экранирован
        self.assertIn("Задание 1. б) Что нужно сделать, чтобы этот вывод стал обоснованным?", page)

        admin, _ = self.login("admin", "admin", "admin")
        header, rows = self.auth.read_results_table()
        m15_row = next(row for row in rows if row[6] == "m15")
        self.assertTrue(m15_row[-1].startswith("Задание 1. б) Что нужно сделать, чтобы этот вывод стал обоснованным?\n"
                                               "Ответ: Обоснование 1\nвторая строка <b>\n\n"))
        self.assertEqual(m15_row[-1].count("Ответ: "), 15)
        _, page = admin.get("/admin")
        self.assertIn("Ответ: Обоснование 15", page)
        self.assertIn('href="/export_xlsx"', page)

        # Файл Excel: лист на методику, в строке — анкета, баллы и варианты ответов
        code, headers, content = admin.get_file("/export_xlsx")
        self.assertEqual(code, 200)
        self.assertEqual(headers["Content-Type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertIn('attachment; filename="portrait_results_', headers["Content-Disposition"])
        book = read_workbook(content)
        self.assertEqual([name[:3] for name in book], ["m14", "m15"])
        header, row = book[next(name for name in book if name.startswith("m15"))]
        self.assertEqual(row[1:6], ["ivan", "Иванов Иван", "ПИ-21", "Женский", 17])
        first_question = header.index(next(cell for cell in header if str(cell).startswith("1. ")))
        self.assertEqual(len(header) - first_question, 23)
        self.assertEqual(row[first_question], "Да")  # выбран первый вариант
        self.assertEqual(row[first_question + 1], "Обоснование 1\nвторая строка <b>")

    def test_full_survey_with_back(self):
        browser = self.user_ready()
        self.assertEqual(browser.post("/start_survey", {}), (303, "/survey"))

        # Перед методикой — «Методика 1 из 2» и инструкция; назад с первого экрана нельзя
        _, page = browser.get("/survey")
        self.assertIn("Методика 1 из 2", page)
        self.assertIn("Инструкция", page)
        self.assertNotIn('value="back"', page)
        browser.post("/answer", {"action": "start"})

        _, page = browser.get("/survey")
        self.assertIn("вопрос 1 из 3", page)
        _, page = browser.post("/answer", {"action": "next", "answer": "abc"})
        self.assertIn("Введите номер варианта", page)
        _, page = browser.post("/answer", {"action": "next", "answer": ""})
        self.assertIn("Выберите или введите ответ", page)

        self.answer(browser, "1")
        # «назад» показывает вопрос с прежним ответом
        self.assertEqual(browser.post("/answer", {"action": "back"}), (303, "/survey"))
        _, page = browser.get("/survey")
        self.assertIn("вопрос 1 из 3", page)
        self.assertIn('value="1" required checked', page)
        for value in ["1", "2", "3"]:
            self.answer(browser, value)

        # Вторая методика — снова инструкция, с неё можно вернуться назад
        _, page = browser.get("/survey")
        self.assertIn("Методика 2 из 2", page)
        self.assertIn('value="back"', page)
        browser.post("/answer", {"action": "start"})
        for value in ["1", "4", "3"]:
            self.answer(browser, value)

        _, page = browser.get("/survey")
        self.assertIn("Все методики пройдены", page)
        self.assertEqual(browser.post("/answer", {"action": "finish"}), (303, "/survey"))

        _, page = browser.get("/survey")
        self.assertIn("Опрос завершён", page)
        self.assertIn("Посмотреть результаты", page)
        self.assertEqual(page.count('class="result"'), 2)  # только 2 назначенные методики
        page_after_finish = page

        # Повторная отправка формы после конца опроса ничего не ломает
        self.assertEqual(browser.post("/answer", {"action": "finish"}), (303, "/survey"))

        # Ответы видны администратору: в таблице на странице и в файле для Excel, с ФИО и группой
        admin, _ = self.login("admin", "admin", "admin")
        _, page = admin.get("/admin")
        self.assertIn("Иванов Иван", page)
        self.assertIn("ПИ-21", page)
        _, csv_text = admin.get("/export_csv")
        self.assertIn(";ivan;Иванов Иван;ПИ-21;Женский;17;m01;", csv_text)
        self.assertIn(";ivan;Иванов Иван;ПИ-21;Женский;17;m02;", csv_text)

        # «Пройти заново» — новое прохождение назначенных методик, старый результат не показывается
        self.assertIn('href="/select">Пройти заново</a>', page_after_finish)
        browser.post("/start_survey", {})
        _, page = browser.get("/survey")
        self.assertIn("Методика 1 из 2", page)

    def test_finish_before_end_is_refused(self):
        browser = self.user_ready()
        browser.post("/start_survey", {})
        browser.post("/answer", {"action": "start"})
        _, page = browser.post("/answer", {"action": "finish"})
        self.assertIn("Завершить опрос можно только после того", page)


if __name__ == "__main__":
    unittest.main()
