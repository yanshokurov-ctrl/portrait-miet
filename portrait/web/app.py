"""Локальный веб-интерфейс модуля «Портрет личности» на стандартной библиотеке.

Запуск:
    python -m portrait.web.app
"""

from __future__ import annotations

import html
from http.server import BaseHTTPRequestHandler, HTTPServer
import urllib.parse
import uuid
from pathlib import Path

from portrait.core.auth import MAX_PASSWORD_LENGTH, AuthError, AuthManager
from portrait.core.collector import collect, to_text
from portrait.core.contracts import MethodBlock
from portrait.core.engine import SurveySession
from portrait.core.errors import InvalidAnswerError, SessionError, SourceError
from portrait.sources.json_source import JsonSource
from portrait.ui.console import METHODS_TO_SELECT, parse_answer


def _page(title: str, body: str) -> bytes:
    """Оборачивает HTML-контент в базовый шаблон страницы."""
    doc = f"""<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <title>{html.escape(title)}</title>
  <style>
    body {{ font-family: sans-serif; max-width: 760px; margin: 40px auto; padding: 0 16px; line-height: 1.5; }}
    .card {{ border: 1px solid #ddd; border-radius: 8px; padding: 20px; margin-bottom: 20px; }}
    .err {{ color: #b00020; font-weight: bold; }}
    .ok {{ color: #0b6e4f; font-weight: bold; }}
    input[type=text], input[type=password] {{ padding: 8px; width: 260px; margin: 4px 0 12px; display: block; }}
    button {{ padding: 8px 16px; cursor: pointer; }}
    pre {{ background: #f6f8fa; padding: 14px; border-radius: 6px; white-space: pre-wrap; }}
  </style>
</head>
<body>
  <h1>Портрет личности</h1>
  {body}
</body>
</html>"""
    return doc.encode("utf-8")


class PortraitWebHandler(BaseHTTPRequestHandler):
    """Обработчик HTTP-запросов для ролей Администратора и Пользователя.

    Настройки — атрибуты класса, их задаёт run_server() (или тесты через подкласс):
    auth           — хранилище учётных записей и ответов;
    methods_folder — папка с JSON-методиками (None — стандартная);
    sessions       — вошедшие пользователи: sid → {"login", "role", ...}.
    """

    auth: AuthManager | None = None
    methods_folder: str | Path | None = None
    sessions: dict[str, dict] = {}

    # -- служебное ----------------------------------------------------------

    def _send_html(self, title: str, body: str, status: int = 200) -> None:
        data = _page(title, body)
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _redirect(self, location: str) -> None:
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _read_form(self) -> dict[str, list[str]]:
        length = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(length).decode("utf-8")
        return urllib.parse.parse_qs(raw, keep_blank_values=True)

    def _load_methods(self) -> list[MethodBlock]:
        """Загружает все методики; SourceError уходит вызывающему."""
        source = JsonSource(self.methods_folder) if self.methods_folder is not None else JsonSource()
        return source.load_methods()

    def _session(self, sid: str, role: str) -> dict | None:
        """Данные вошедшего пользователя с нужной ролью или None."""
        data = self.sessions.get(sid)
        return data if data is not None and data["role"] == role else None

    def log_message(self, format: str, *args) -> None:
        """Не печатаем каждый запрос в консоль."""

    # -- GET ----------------------------------------------------------------

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(parsed.query)
        sid = params.get("sid", [""])[0]

        if parsed.path == "/":
            self._render_login()
        elif parsed.path == "/logout":
            # Выход: сеанс удаляется, старая ссылка с sid больше не работает
            self.sessions.pop(sid, None)
            self._redirect("/")
        elif parsed.path == "/admin" and self._session(sid, "admin"):
            self._render_admin(sid)
        elif parsed.path == "/export_csv" and self._session(sid, "admin"):
            self._send_csv()
        elif parsed.path == "/select" and self._session(sid, "user"):
            self._render_select_methods(sid)
        elif parsed.path == "/survey" and self._session(sid, "user"):
            if "survey" in self.sessions[sid]:
                self._render_survey(sid)
            else:
                self._redirect(f"/select?sid={sid}")
        else:
            self._render_login("Сессия не найдена. Войдите заново.")

    # -- POST ---------------------------------------------------------------

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        form = self._read_form()
        sid = form.get("sid", [""])[0]

        if parsed.path == "/login":
            self._handle_login(form)
        elif parsed.path == "/admin_action" and self._session(sid, "admin"):
            self._handle_admin_action(sid, form)
        elif parsed.path == "/start_survey" and self._session(sid, "user"):
            self._handle_start_survey(sid, form)
        elif parsed.path == "/answer" and self._session(sid, "user"):
            self._handle_answer(sid, form)
        else:
            self._render_login("Сессия не найдена. Войдите заново.")

    def _handle_login(self, form: dict[str, list[str]]) -> None:
        role = form.get("role", ["user"])[0]
        if role not in ("admin", "user"):
            self._render_login("Выберите роль: Администратор или Пользователь.")
            return
        try:
            account = self.auth.authenticate(form.get("login", [""])[0], form.get("password", [""])[0],
                                             expected_role=role)
        except AuthError as error:
            self._render_login(str(error))
            return

        new_sid = uuid.uuid4().hex
        self.sessions[new_sid] = {"login": account.login, "role": account.role}
        self._redirect(f"/admin?sid={new_sid}" if account.role == "admin" else f"/select?sid={new_sid}")

    def _handle_admin_action(self, sid: str, form: dict[str, list[str]]) -> None:
        action = form.get("action", [""])[0]
        admin_login = self.sessions[sid]["login"]
        try:
            if action == "create_user":
                account = self.auth.create_user(form.get("new_login", [""])[0], form.get("new_pass", [""])[0])
                self._render_admin(sid, message=f"Пользователь «{account.login}» создан.")
            elif action == "change_pass":
                self.auth.change_admin_password(admin_login, form.get("admin_pass", [""])[0])
                self._render_admin(sid, message="Пароль администратора изменён.")
            else:
                self._render_admin(sid, error="Неизвестное действие.")
        except AuthError as error:
            self._render_admin(sid, error=str(error))

    def _handle_start_survey(self, sid: str, form: dict[str, list[str]]) -> None:
        # Повторы убираем: «m01, m01» — это одна методика, а не две
        chosen_ids = set(form.get("method_id", []))
        try:
            all_methods = self._load_methods()
        except SourceError as error:
            self._render_error(f"Не удалось загрузить методики: {error}")
            return
        selected = [method for method in all_methods if method.id in chosen_ids]
        if len(chosen_ids) != METHODS_TO_SELECT or len(selected) != METHODS_TO_SELECT:
            self._render_select_methods(sid, error=f"Нужно выбрать ровно {METHODS_TO_SELECT} разные методики.")
            return
        try:
            survey = SurveySession(selected)
        except SessionError as error:
            self._render_select_methods(sid, error=f"Не удалось начать опрос: {error}")
            return

        data = self.sessions[sid]
        data["survey"] = survey
        data["selected_ids"] = [method.id for method in selected]
        data.pop("portrait_text", None)  # результат прошлого прохождения больше не показываем
        self._redirect(f"/survey?sid={sid}")

    def _handle_answer(self, sid: str, form: dict[str, list[str]]) -> None:
        data = self.sessions[sid]
        survey: SurveySession | None = data.get("survey")
        if survey is None or "portrait_text" in data:
            # Опрос не начат или уже завершён — повторная отправка формы ничего не меняет
            self._redirect(f"/survey?sid={sid}" if survey else f"/select?sid={sid}")
            return

        question = survey.current_question()
        text = form.get("answer", [""])[0].strip()
        try:
            if not text:
                raise InvalidAnswerError("Введите ответ")
            survey.answer(parse_answer(question, text))
        except (InvalidAnswerError, SessionError) as error:
            self._render_survey(sid, error=str(error))
            return

        if survey.is_finished():
            user_login = data["login"]
            portrait = collect(survey.finish(), user_login)
            try:
                self.auth.save_user_result(user_login, portrait)
            except OSError as error:
                self._render_error(f"Не удалось сохранить результат: {error}")
                return
            data["portrait_text"] = to_text(portrait, data["selected_ids"])

        self._redirect(f"/survey?sid={sid}")

    def _send_csv(self) -> None:
        csv_path = self.auth.excel_path
        content = csv_path.read_bytes() if csv_path.exists() else "Пока нет данных\n".encode("utf-8-sig")
        self.send_response(200)
        self.send_header("Content-Type", "text/csv; charset=utf-8")
        self.send_header("Content-Disposition", 'attachment; filename="all_results_excel.csv"')
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    # -- страницы -----------------------------------------------------------

    def _render_error(self, error: str) -> None:
        body = f'<div class="card"><p class="err">{html.escape(error)}</p><a href="/">На главную</a></div>'
        self._send_html("Ошибка", body, status=500)

    def _render_login(self, error: str = "") -> None:
        err_html = f'<p class="err">{html.escape(error)}</p>' if error else ""
        body = f"""
        <div class="card">
          <h2>Вход в систему</h2>
          {err_html}
          <form method="post" action="/login">
            <label><input type="radio" name="role" value="user" checked> Войти как Пользователь</label><br>
            <label><input type="radio" name="role" value="admin"> Войти как Администратор</label><br><br>
            <label>Логин: <input type="text" name="login" required></label>
            <label>Пароль: <input type="password" name="password" maxlength="{MAX_PASSWORD_LENGTH}" required></label>
            <button type="submit">Войти</button>
          </form>
          <p><small>Первый вход администратора: логин <b>admin</b>, пароль <b>admin</b> — после входа смените пароль.</small></p>
        </div>"""
        self._send_html("Вход — Портрет личности", body)

    def _render_admin(self, sid: str, message: str = "", error: str = "") -> None:
        admin_login = self.sessions[sid]["login"]
        if not error and self.auth.has_default_password(admin_login):
            error = "У администратора стандартный пароль. Смените его ниже."
        msg_html = f'<p class="ok">{html.escape(message)}</p>' if message else ""
        err_html = f'<p class="err">{html.escape(error)}</p>' if error else ""
        users_list = ", ".join(self.auth.list_users()) or "пока нет"
        body = f"""
        <p><a href="/logout?sid={sid}">← Выйти</a></p>
        <h2>Панель администратора ({html.escape(admin_login)})</h2>
        {msg_html}{err_html}
        <div class="card">
          <h3>Создать пользователя</h3>
          <form method="post" action="/admin_action">
            <input type="hidden" name="sid" value="{sid}">
            <input type="hidden" name="action" value="create_user">
            <label>Логин пользователя: <input type="text" name="new_login" required></label>
            <label>Пароль (до {MAX_PASSWORD_LENGTH} символов): <input type="text" name="new_pass" maxlength="{MAX_PASSWORD_LENGTH}" required></label>
            <button type="submit">Создать пользователя</button>
          </form>
          <p>Созданные пользователи: <b>{html.escape(users_list)}</b></p>
        </div>
        <div class="card">
          <h3>Изменить личный пароль администратора</h3>
          <form method="post" action="/admin_action">
            <input type="hidden" name="sid" value="{sid}">
            <input type="hidden" name="action" value="change_pass">
            <label>Новый пароль (до {MAX_PASSWORD_LENGTH} символов): <input type="password" name="admin_pass" maxlength="{MAX_PASSWORD_LENGTH}" required></label>
            <button type="submit">Сохранить новый пароль</button>
          </form>
        </div>
        <div class="card">
          <h3>Ответы пользователей (Excel)</h3>
          <p><a href="/export_csv?sid={sid}">Скачать таблицу ответов для Excel (.csv)</a></p>
        </div>"""
        self._send_html("Панель администратора", body)

    def _render_select_methods(self, sid: str, error: str = "") -> None:
        try:
            methods = self._load_methods()
        except SourceError as load_error:
            self._render_error(f"Не удалось загрузить методики: {load_error}")
            return
        err_html = f'<p class="err">{html.escape(error)}</p>' if error else ""
        items = "\n".join(
            f'<label style="display:block; margin:6px 0;">'
            f'<input type="checkbox" name="method_id" value="{html.escape(m.id)}"> '
            f'{html.escape(m.name)}</label>'
            for m in methods
        )
        body = f"""
        <p><a href="/logout?sid={sid}">← Выйти</a></p>
        <div class="card">
          <h2>Выберите ровно {METHODS_TO_SELECT} методики для прохождения</h2>
          {err_html}
          <form method="post" action="/start_survey">
            <input type="hidden" name="sid" value="{sid}">
            {items}
            <br>
            <button type="submit">Начать опрос</button>
          </form>
        </div>"""
        self._send_html("Выбор методик", body)

    def _render_survey(self, sid: str, error: str = "") -> None:
        data = self.sessions[sid]
        if "portrait_text" in data:
            body = f"""
            <div class="card">
              <p class="ok">Опрос завершён! Ваши ответы сохранены.</p>
              <details>
                <summary style="cursor:pointer; font-weight:bold;">Посмотреть свои результаты</summary>
                <pre>{html.escape(data["portrait_text"])}</pre>
              </details>
              <br>
              <a href="/select?sid={sid}">Пройти ещё {METHODS_TO_SELECT} методики</a> | <a href="/logout?sid={sid}">Выйти</a>
            </div>"""
            self._send_html("Результаты опроса", body)
            return

        survey: SurveySession = data["survey"]
        question = survey.current_question()
        progress = survey.progress()
        err_html = f'<p class="err">{html.escape(error)}</p>' if error else ""
        if question.options:
            inputs = "\n".join(
                f'<label style="display:block; margin:6px 0;">'
                f'<input type="radio" name="answer" value="{number}" required> '
                f'{html.escape(option.label)}</label>'
                for number, option in enumerate(question.options, start=1)
            )
        else:
            inputs = '<input type="text" name="answer" required>'

        body = f"""
        <div class="card">
          <p><small>Вопрос {progress.number} из {progress.total}</small></p>
          <h3>{html.escape(question.text)}</h3>
          {err_html}
          <form method="post" action="/answer">
            <input type="hidden" name="sid" value="{sid}">
            {inputs}
            <br>
            <button type="submit">Ответить</button>
          </form>
        </div>"""
        self._send_html("Прохождение опроса", body)


def run_server(host: str = "127.0.0.1", port: int = 8000,
               methods_folder: str | Path | None = None, auth: AuthManager | None = None) -> None:
    """Запускает локальный веб-сервер (учётные записи — data/users.json, ответы — results/)."""
    PortraitWebHandler.auth = auth or AuthManager()
    PortraitWebHandler.methods_folder = methods_folder
    server = HTTPServer((host, port), PortraitWebHandler)
    print(f"Сайт запущен: http://{host}:{port}  (остановить — Ctrl+C)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    run_server()
