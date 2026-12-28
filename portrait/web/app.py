"""Сайт модуля «Портрет личности» на стандартной библиотеке (http.server).

Запуск:
    python -m portrait.web.app                 # http://127.0.0.1:8000
    python -m portrait.web.app --port 8080

Сайт повторяет консольную программу:
- вход с выбором роли «Пользователь» / «Администратор»;
- администратор создаёт и удаляет пользователей, назначает каждому методики,
  меняет личный пароль (не более 12 символов), смотрит ответы пользователей
  и скачивает их для Excel;
- пользователь заполняет анкету (ФИО, группа, пол, возраст), проходит назначенные
  ему методики с кнопками «назад» / «дальше» и по желанию смотрит результаты.

Учётные записи и ответы общие с консольной программой (portrait/core/auth.py).
Разметка страниц — в pages.py, оформление — в static/.
Вошедший пользователь узнаётся по cookie «sid» (HttpOnly, SameSite=Strict).
"""

from __future__ import annotations

import argparse
import mimetypes
import urllib.parse
import uuid
from datetime import datetime
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock

from portrait.core.auth import AuthError, AuthManager, validate_profile
from portrait.core.collector import collect
from portrait.core.contracts import MethodBlock
from portrait.core.engine import SurveySession
from portrait.core.errors import InvalidAnswerError, SessionError, SourceError
from portrait.sources.json_source import JsonSource
from portrait.ui.console import assigned_methods, parse_answer
from portrait.web import pages

STATIC_DIR = Path(__file__).parent / "static"
COOKIE_NAME = "sid"
MAX_FORM_BYTES = 64 * 1024  # формы на сайте маленькие; больше — значит что-то не так

# Типы файлов, которых может не быть в системной таблице mimetypes
STATIC_TYPES = {".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                ".woff2": "font/woff2", ".png": "image/png", ".svg": "image/svg+xml", ".txt": "text/plain; charset=utf-8"}


class PortraitWebHandler(BaseHTTPRequestHandler):
    """Обработчик HTTP-запросов для ролей Администратора и Пользователя.

    Настройки — атрибуты класса, их задаёт run_server() (или тесты через подкласс):
    auth           — хранилище учётных записей и ответов;
    methods_folder — папка с JSON-методиками (None — стандартная);
    sessions       — вошедшие пользователи: sid → данные сеанса (см. _handle_login).
    """

    auth: AuthManager | None = None
    methods_folder: str | Path | None = None
    sessions: dict[str, dict] = {}
    lock = Lock()  # сервер многопоточный: запросы одного сеанса обрабатываем по очереди

    # -- служебное ----------------------------------------------------------

    def log_message(self, format: str, *args) -> None:
        """Не печатаем каждый запрос в консоль."""

    def _send(self, status: int, content: bytes, content_type: str, headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    def _html(self, page: str, status: int = 200) -> None:
        self._send(status, page.encode("utf-8"), "text/html; charset=utf-8",
                   {"Cache-Control": "no-store"})

    def _redirect(self, location: str, cookie: str | None = None) -> None:
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()

    def _read_form(self) -> dict[str, list[str]]:
        length = min(int(self.headers.get("Content-Length", 0) or 0), MAX_FORM_BYTES)
        raw = self.rfile.read(length).decode("utf-8", errors="replace")
        return urllib.parse.parse_qs(raw, keep_blank_values=True)

    def _sid(self) -> str:
        cookie = SimpleCookie(self.headers.get("Cookie", ""))
        return cookie[COOKIE_NAME].value if COOKIE_NAME in cookie else ""

    def _current(self, role: str) -> dict | None:
        """Данные вошедшего пользователя с нужной ролью или None."""
        data = self.sessions.get(self._sid())
        return data if data is not None and data["role"] == role else None

    def _load_methods(self) -> list[MethodBlock]:
        """Загружает все методики; SourceError уходит вызывающему."""
        source = JsonSource(self.methods_folder) if self.methods_folder is not None else JsonSource()
        return source.load_methods()

    # -- маршруты -----------------------------------------------------------

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path.startswith("/static/"):
            self._send_static(path.removeprefix("/static/"), versioned="v=" in parsed.query)
            return
        with self.lock:
            self._route_get(path)

    def do_POST(self) -> None:
        path = urllib.parse.urlparse(self.path).path
        form = self._read_form()
        with self.lock:
            self._route_post(path, form)

    def _route_get(self, path: str) -> None:
        admin = self._current("admin")
        user = self._current("user")

        if path == "/":
            if admin:
                self._redirect("/admin")
            elif user:
                self._redirect("/survey" if "survey" in user else "/profile")
            else:
                self._html(pages.login_page())
        elif path == "/logout":
            # Выход: сеанс удаляется, cookie стирается
            self.sessions.pop(self._sid(), None)
            self._redirect("/", cookie=f"{COOKIE_NAME}=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict")
        elif path == "/admin" and admin:
            self._render_admin(admin)
        elif path == "/export_csv" and admin:
            self._send_csv()
        elif path == "/export_xlsx" and admin:
            self._send_xlsx()
        elif path == "/profile" and user:
            profile = user.get("profile")
            if profile:
                self._html(pages.profile_page(profile.full_name, profile.group, profile.gender, str(profile.age)))
            else:
                self._html(pages.profile_page())
        elif path == "/select" and user:
            if not user.get("profile"):
                self._redirect("/profile")
            else:
                self._render_select(user)
        elif path == "/survey" and user:
            self._render_survey(user)
        elif path in ("/admin", "/export_csv", "/export_xlsx", "/profile", "/select", "/survey"):
            self._html(pages.login_page("Сессия не найдена. Войдите заново."))
        else:
            self._html(pages.error_page("Такой страницы нет."), status=404)

    def _route_post(self, path: str, form: dict[str, list[str]]) -> None:
        admin = self._current("admin")
        user = self._current("user")

        if path == "/login":
            self._handle_login(form)
        elif path == "/admin_action" and admin:
            self._handle_admin_action(admin, form)
        elif path == "/profile" and user:
            self._handle_profile(user, form)
        elif path == "/start_survey" and user:
            self._handle_start_survey(user, form)
        elif path == "/answer" and user:
            self._handle_answer(user, form)
        else:
            self._html(pages.login_page("Сессия не найдена. Войдите заново."))

    # -- вход ---------------------------------------------------------------

    def _handle_login(self, form: dict[str, list[str]]) -> None:
        role = form.get("role", ["user"])[0]
        if role not in ("admin", "user"):
            self._html(pages.login_page("Выберите роль: Пользователь или Администратор."))
            return
        try:
            account = self.auth.authenticate(form.get("login", [""])[0], form.get("password", [""])[0],
                                             expected_role=role)
        except AuthError as error:
            self._html(pages.login_page(str(error), role=role))
            return

        sid = uuid.uuid4().hex
        # Данные сеанса пользователя: profile — анкета (ФИО, группа, пол, возраст); survey — текущий опрос;
        # selected_ids — назначенные методики текущего опроса; intro_seen — методики, инструкцию к которым уже показали;
        # results — результаты завершённого опроса
        self.sessions[sid] = {"login": account.login, "role": account.role}
        cookie = f"{COOKIE_NAME}={sid}; Path=/; HttpOnly; SameSite=Strict"
        self._redirect("/admin" if account.role == "admin" else "/profile", cookie=cookie)

    # -- администратор ------------------------------------------------------

    def _render_admin(self, admin: dict, message: str = "", error: str = "", selected_login: str = "",
                      create_form: dict[str, list[str]] | None = None) -> None:
        """Панель администратора; create_form — данные формы создания, если создать не удалось
        (логин и отмеченные методики подставляются обратно, пароль — нет)."""
        if not error and self.auth.has_default_password(admin["login"]):
            error = "У администратора стандартный пароль. Смените его."
        users = [(login, self.auth.get_user_password(login), self.auth.get_user_methods(login))
                 for login in self.auth.list_users()]
        self._html(pages.admin_page(admin["login"], users, self.auth.read_results_table(),
                                    message, error, selected_login,
                                    create_login=(create_form or {}).get("new_login", [""])[0],
                                    create_methods=(create_form or {}).get("method_id", [])))

    def _handle_admin_action(self, admin: dict, form: dict[str, list[str]]) -> None:
        action = form.get("action", [""])[0]
        try:
            if action == "create_user":
                account = self.auth.create_user(form.get("new_login", [""])[0], form.get("new_pass", [""])[0],
                                                form.get("method_id", []))
                self._render_admin(admin, message=f"Пользователь «{account.login}» создан. "
                                                  f"Назначено методик: {len(account.methods)}.",
                                   selected_login=account.login)
            elif action == "assign_methods":
                login = form.get("login", [""])[0].strip()
                method_ids = self.auth.assign_methods(login, form.get("method_id", []))
                self._render_admin(admin, message=f"Пользователю «{login}» назначено методик: {len(method_ids)}.",
                                   selected_login=login)
            elif action == "delete_user":
                login = form.get("login", [""])[0]
                self.auth.delete_user(login)
                # Удалённый пользователь сразу выходит со всех устройств
                for sid in [sid for sid, data in self.sessions.items()
                            if data["role"] == "user" and data["login"] == login.strip()]:
                    del self.sessions[sid]
                self._render_admin(admin, message=f"Пользователь «{login.strip()}» удалён.")
            elif action == "change_pass":
                self.auth.change_admin_password(admin["login"], form.get("admin_pass", [""])[0])
                self._render_admin(admin, message="Пароль администратора изменён.")
            else:
                self._render_admin(admin, error="Неизвестное действие.")
        except AuthError as error:
            if action == "create_user":
                self._render_admin(admin, error=str(error), create_form=form)
            else:
                self._render_admin(admin, error=str(error), selected_login=form.get("login", [""])[0].strip())

    def _send_csv(self) -> None:
        self.auth.upgrade_results_table()  # таблица старого формата — на новые столбцы
        csv_path = self.auth.excel_path
        content = csv_path.read_bytes() if csv_path.exists() else "Пока нет данных\n".encode("utf-8-sig")
        self._send(200, content, "text/csv; charset=utf-8",
                   {"Content-Disposition": 'attachment; filename="all_results_excel.csv"'})

    def _send_xlsx(self) -> None:
        """Файл Excel: лист на методику, строка на прохождение — с баллами и вариантами ответов."""
        try:
            methods = self._load_methods()
        except SourceError:
            methods = []  # без методик заголовки вопросов строятся по сохранённым ответам
        content = self.auth.build_xlsx(methods)
        filename = f"portrait_results_{datetime.now():%Y-%m-%d}.xlsx"
        self._send(200, content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                   {"Content-Disposition": f'attachment; filename="{filename}"'})

    # -- пользователь: анкета и назначенные методики -----------------------

    def _handle_profile(self, user: dict, form: dict[str, list[str]]) -> None:
        values = {name: form.get(name, [""])[0] for name in ("full_name", "group", "gender", "age")}
        try:
            user["profile"] = validate_profile(**values)
        except AuthError as error:
            self._html(pages.profile_page(**values, error=str(error)))
            return
        self._redirect("/select")

    def _assigned(self, user: dict) -> list[MethodBlock] | None:
        """Назначенные пользователю методики (свежие: администратор мог их изменить).

        None — методики не загрузились (страница с ошибкой уже показана).
        """
        try:
            return assigned_methods(user["login"], self.auth, self._load_methods())
        except SourceError as error:
            self._html(pages.error_page(f"Не удалось загрузить методики: {error}"), status=500)
            return None

    def _render_select(self, user: dict, error: str = "") -> None:
        """Перед опросом: сколько методик назначено и кнопка «Начать» (названия методик не показываются)."""
        selected = self._assigned(user)
        if selected is not None:
            self._html(pages.assigned_page(len(selected), error))

    def _handle_start_survey(self, user: dict, form: dict[str, list[str]]) -> None:
        if not user.get("profile"):
            self._redirect("/profile")
            return
        # Методики берутся только из назначения администратора; присланный формой выбор не учитывается
        selected = self._assigned(user)
        if selected is None:
            return
        if not selected:
            self._render_select(user)
            return
        try:
            survey = SurveySession(selected)
        except SessionError as error:
            self._render_select(user, error=f"Не удалось начать опрос: {error}")
            return

        user["survey"] = survey
        user["selected_ids"] = [method.id for method in selected]
        user["intro_seen"] = set()
        user.pop("results", None)  # результат прошлого прохождения больше не показываем
        self._redirect("/survey")

    # -- пользователь: опрос -----------------------------------------------

    def _render_survey(self, user: dict, error: str = "") -> None:
        survey: SurveySession | None = user.get("survey")
        if survey is None:
            self._redirect("/select" if user.get("profile") else "/profile")
            return
        if "results" in user:
            self._html(pages.result_page(user["results"]))
            return

        progress = survey.progress()
        if survey.is_finished():
            self._html(pages.end_page(progress.total))
            return

        method = survey.current_method()
        method_progress = survey.method_progress()
        done = progress.number - 1
        if method.id not in user["intro_seen"]:
            self._html(pages.intro_page(method_progress.number, method_progress.total, method.instruction,
                                        can_go_back=progress.number > 1, done=done,
                                        all_questions=progress.total))
            return

        self._html(pages.question_page(
            survey.current_question(), survey.current_answer(),
            method_progress.number, method_progress.total,
            method_progress.question_number, method_progress.question_total,
            done=done, all_questions=progress.total, can_go_back=progress.number > 1, error=error))

    def _handle_answer(self, user: dict, form: dict[str, list[str]]) -> None:
        survey: SurveySession | None = user.get("survey")
        if survey is None or "results" in user:
            # Опрос не начат или уже завершён — повторная отправка формы ничего не меняет
            self._redirect("/survey" if survey else "/select")
            return

        action = form.get("action", ["next"])[0]
        try:
            if action == "back":
                survey.back()
            elif action == "start":
                method = survey.current_method()
                if method is not None:
                    user["intro_seen"].add(method.id)
            elif action == "finish":
                if not survey.is_finished():
                    raise SessionError("Завершить опрос можно только после того, как пройдены все методики")
                self._finish(user, survey)
                return
            elif survey.is_finished():
                pass  # «дальше» на экране завершения — просто показываем его снова
            else:
                # Браузер присылает переводы строк из многострочного поля как \r\n — приводим к \n
                text = form.get("answer", [""])[0].replace("\r\n", "\n").strip()[:pages.MAX_TEXT_ANSWER]
                if not text:
                    raise InvalidAnswerError("Выберите или введите ответ")
                survey.answer(parse_answer(survey.current_question(), text))
        except (InvalidAnswerError, SessionError) as error:
            self._render_survey(user, error=str(error))
            return
        self._redirect("/survey")

    def _finish(self, user: dict, survey: SurveySession) -> None:
        """Подсчёт и сохранение результата; на экране — только назначенные методики."""
        portrait = collect(survey.finish(), user["login"])
        try:
            self.auth.save_user_result(user["login"], portrait, user.get("profile"))
        except OSError as error:
            self._html(pages.error_page(f"Не удалось сохранить результат: {error}"), status=500)
            return
        user["results"] = [result for result in portrait.results if result.method_id in user["selected_ids"]]
        self._redirect("/survey")

    # -- статические файлы --------------------------------------------------

    def _send_static(self, name: str, versioned: bool = False) -> None:
        """Отдаёт файл из static/ — только по имени, без подпапок и «..».

        Адрес с версией (?v=…, см. pages.static_url) браузер кеширует надолго: при изменении
        файла меняется и адрес. Без версии браузер каждый раз сверяется с сервером.
        """
        if "/" in name or "\\" in name or name.startswith("."):
            self._html(pages.error_page("Такой страницы нет."), status=404)
            return
        file_path = STATIC_DIR / name
        if not file_path.is_file():
            self._html(pages.error_page("Такой страницы нет."), status=404)
            return
        content_type = STATIC_TYPES.get(file_path.suffix) or mimetypes.guess_type(name)[0] or "application/octet-stream"
        self._send(200, file_path.read_bytes(), content_type, {"Cache-Control": "max-age=31536000, immutable" if versioned else "no-cache"})


def run_server(host: str = "127.0.0.1", port: int = 8000,
               methods_folder: str | Path | None = None, auth: AuthManager | None = None) -> None:
    """Запускает локальный веб-сервер (учётные записи — data/users.json, ответы — results/)."""
    PortraitWebHandler.auth = auth or AuthManager()
    PortraitWebHandler.methods_folder = methods_folder
    server = ThreadingHTTPServer((host, port), PortraitWebHandler)
    print(f"Сайт запущен: http://{host}:{port}  (остановить — Ctrl+C)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Портрет личности — сайт")
    parser.add_argument("--host", default="127.0.0.1", help="адрес (по умолчанию 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="порт (по умолчанию 8000)")
    parser.add_argument("--data", help="папка с JSON-методиками (по умолчанию portrait/methods/data)")
    args = parser.parse_args(argv)
    run_server(args.host, args.port, args.data)


if __name__ == "__main__":
    main()
