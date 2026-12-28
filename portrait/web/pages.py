"""HTML-страницы сайта «Портрет личности».

Здесь только разметка: функции получают готовые данные и возвращают HTML-строку.
Что показывать и когда — решает обработчик запросов в app.py.
Оформление — в static/style.css (по макету МИЭТ), мелкие улучшения — в static/app.js.

Все строки, пришедшие от пользователя или из методик, экранируются через esc().
"""

from __future__ import annotations

import hashlib
import html
from functools import cache
from pathlib import Path

from portrait.core.auth import (GENDERS, MAX_AGE, MAX_FULL_NAME_LENGTH, MAX_GROUP_LENGTH,
                                 MAX_PASSWORD_LENGTH, MIN_AGE)
from portrait.core.collector import STATUS_TITLES, format_number
from portrait.core.contracts import METHODS
from portrait.core.models import Answer, MethodResult, Question, QuestionType, Status

# Вопрос длиннее этого числа символов показывается мелким шрифтом
LONG_QUESTION = 110
# Сколько последних строк таблицы ответов показывать администратору на странице
ADMIN_TABLE_ROWS = 300


STATIC_DIR = Path(__file__).parent / "static"


@cache
def static_url(name: str) -> str:
    """Адрес файла из static/ с версией по содержимому: «/static/style.css?v=1a2b3c4d».

    Когда файл меняется, меняется и адрес, поэтому браузер не покажет старые стили из кеша.
    """
    digest = hashlib.sha256((STATIC_DIR / name).read_bytes()).hexdigest()[:10]
    return f"/static/{name}?v={digest}"


def esc(value: object) -> str:
    """Экранирует текст для вставки в HTML."""
    return html.escape(str(value), quote=True)


# ---------------------------------------------------------------------------
# Каркас страницы
# ---------------------------------------------------------------------------


def layout(title: str, body: str, logged_in: bool = False) -> str:
    """Общий каркас: фон, логотип МИЭТ, переключатель темы, кнопка выхода."""
    logout = '<a class="ghost" href="/logout">Выйти</a>' if logged_in else ""
    return f"""<!doctype html>
<html lang="ru" data-theme="light">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{esc(title)} — Портрет личности</title>
  <script>try {{ document.documentElement.dataset.theme = localStorage.getItem("theme") || "light"; }} catch (e) {{}}</script>
  <link rel="preload" href="/static/unbounded-cyrillic.woff2" as="font" type="font/woff2" crossorigin>
  <link rel="stylesheet" href="{static_url('style.css')}">
</head>
<body>
  <header class="topbar">
    <div class="topbar-left">
      <button class="ghost" id="theme-toggle" type="button">Тёмные поля</button>
      {logout}
    </div>
    <img class="logo" src="{static_url('miet_logo.svg')}" alt="МИЭТ — Национальный исследовательский университет">
  </header>
  <main>
{body}
  </main>
  <script src="{static_url('app.js')}"></script>
</body>
</html>"""


def messages(message: str = "", error: str = "") -> str:
    """Плашки с сообщением об успехе и об ошибке."""
    parts = []
    if error:
        parts.append(f'<div class="msg err" role="alert">{esc(error)}</div>')
    if message:
        parts.append(f'<div class="msg ok" role="status">{esc(message)}</div>')
    return "".join(parts)


# ---------------------------------------------------------------------------
# Вход и анкета
# ---------------------------------------------------------------------------


def login_page(error: str = "", role: str = "user") -> str:
    """Вход: выбор роли, логин, пароль, «Продолжить»."""
    user_checked = "checked" if role != "admin" else ""
    admin_checked = "checked" if role == "admin" else ""
    body = f"""
    <form class="card" method="post" action="/login">
      <h1 class="card-title">Портрет личности</h1>
      <div class="segmented" role="radiogroup" aria-label="Роль">
        <input type="radio" id="role-user" name="role" value="user" {user_checked}>
        <label for="role-user">Пользователь</label>
        <input type="radio" id="role-admin" name="role" value="admin" {admin_checked}>
        <label for="role-admin">Администратор</label>
      </div>
      {messages(error=error)}
      <input class="pill w-xl" name="login" placeholder="Логин" aria-label="Логин" required autocomplete="username">
      <input class="pill w-l" name="password" type="password" placeholder="Пароль" aria-label="Пароль"
             maxlength="{MAX_PASSWORD_LENGTH}" required autocomplete="current-password">
      <button class="pill w-m" type="submit" style="margin-top: 30px">Продолжить</button>
      <p class="hint">Логин и пароль пользователю выдаёт администратор.<br>
        Первый вход администратора: <b>admin</b> / <b>admin</b>.</p>
    </form>"""
    return layout("Вход", body)


def profile_page(full_name: str = "", group: str = "", gender: str = "", age: str = "",
                 error: str = "") -> str:
    """Анкета пользователя — ФИО и группа, как на макете, плюс пол и возраст."""
    gender_inputs = "".join(
        f'<input type="radio" id="gender-{number}" name="gender" value="{esc(name)}"'
        f'{" checked" if name == gender else ""} required>'
        f'<label for="gender-{number}">{esc(name)}</label>'
        for number, name in enumerate(GENDERS, start=1)
    )
    body = f"""
    <form class="card" method="post" action="/profile">
      {messages(error=error)}
      <input class="pill w-xl" name="full_name" placeholder="ФИО" aria-label="ФИО" value="{esc(full_name)}"
             maxlength="{MAX_FULL_NAME_LENGTH}" required autocomplete="name">
      <input class="pill w-l" name="group" placeholder="Группа" aria-label="Группа" value="{esc(group)}"
             maxlength="{MAX_GROUP_LENGTH}" required>
      <div class="profile-row">
        <div class="segmented" role="radiogroup" aria-label="Пол">{gender_inputs}</div>
        <input class="pill w-age" name="age" type="number" inputmode="numeric" min="{MIN_AGE}" max="{MAX_AGE}"
               step="1" placeholder="Возраст" aria-label="Возраст" value="{esc(age)}" required>
      </div>
      <button class="pill w-m" type="submit" style="margin-top: 40px">Продолжить</button>
    </form>"""
    return layout("Анкета", body, logged_in=True)


# ---------------------------------------------------------------------------
# Назначенные методики
# ---------------------------------------------------------------------------


def methods_word(count: int) -> str:
    """1 методика, 2 методики, 5 методик."""
    if count % 10 == 1 and count % 100 != 11:
        return "методика"
    if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        return "методики"
    return "методик"


def assigned_page(count: int, error: str = "") -> str:
    """Перед опросом: сколько методик назначил администратор (названия по ТЗ не показываются)."""
    if count:
        text = (f"Администратор назначил вам {count} {methods_word(count)}. "
                "Перед каждой методикой будет инструкция.")
        action = '<button class="pill w-m" type="submit">Начать</button>'
    else:
        text = "Администратор ещё не назначил вам методики. Обратитесь к администратору."
        action = '<a class="pill w-m small" href="/logout">выйти</a>'
    body = f"""
    <form class="card medium" method="post" action="/start_survey">
      <h1 class="card-title">Ваши методики</h1>
      {messages(error=error)}
      <p class="card-subtitle">{esc(text)}</p>
      {action}
    </form>"""
    return layout("Методики", body, logged_in=True)


def methods_checklist(checked: list[str] = ()) -> str:
    """Флажки всех 20 методик (для администратора — с номерами и названиями)."""
    return "\n".join(
        f'<label class="option"><input type="checkbox" name="method_id" value="{esc(method_id)}"'
        f'{" checked" if method_id in checked else ""}>'
        f'<span>{number}. {esc(name)}</span></label>'
        for number, (method_id, name) in enumerate(METHODS.items(), start=1)
    )


# ---------------------------------------------------------------------------
# Опрос
# ---------------------------------------------------------------------------


def _progress(text: str, done: int, total: int) -> str:
    percent = 0 if not total else round(100 * done / total)
    return f"""
      <div class="stack" style="gap: 10px">
        <div class="progress">{esc(text)}</div>
        <div class="bar" role="progressbar" aria-valuenow="{percent}" aria-valuemin="0" aria-valuemax="100">
          <span style="width: {percent}%"></span></div>
      </div>"""


def intro_page(number: int, total: int, instruction: str, can_go_back: bool, done: int, all_questions: int) -> str:
    """Перед каждой методикой — «Методика N из M» и инструкция (название по ТЗ не показывается)."""
    back = '<button class="pill w-s small" name="action" value="back" type="submit" formnovalidate>назад</button>' \
        if can_go_back else ""
    text = instruction or "Отвечайте на вопросы честно: правильных и неправильных ответов нет."
    body = f"""
    <form class="card wide" method="post" action="/answer">
      {_progress(f"Методика {number} из {total}", done, all_questions)}
      <div class="panel">
        <h2 class="card-title">Инструкция</h2>
        <div class="instruction">{esc(text)}</div>
      </div>
      <div class="row">
        {back}
        <button class="pill w-s small" name="action" value="start" type="submit">начать</button>
      </div>
    </form>"""
    return layout(f"Методика {number} из {total}", body, logged_in=True)


# Сколько символов можно ввести в письменном ответе
MAX_TEXT_ANSWER = 2000


def _answer_inputs(question: Question, previous: Answer | None) -> str:
    """Поле ответа: варианты-«таблетки», строка для числа или многострочное поле для текста.

    Прежний ответ подставлен.
    """
    old = None if previous is None or previous.skipped else previous.value
    if question.options:
        return "\n".join(
            f'<label class="option"><input type="radio" name="answer" value="{number}" required'
            f'{" checked" if old is not None and option.value == old else ""}>'
            f'<span>{esc(option.label)}</span></label>'
            for number, option in enumerate(question.options, start=1)
        )
    value = "" if old is None else esc(old)
    if question.type == QuestionType.NUMBER:
        return (f'<input class="answer-input" name="answer" inputmode="decimal" placeholder="Введите число" '
                f'value="{value}" required autofocus aria-label="Ответ">')
    # Письменный ответ — многострочное поле: в методике 15 нужно обосновать ответ своими словами
    return (f'<textarea class="answer-input answer-text" name="answer" rows="5" maxlength="{MAX_TEXT_ANSWER}" '
            f'placeholder="Введите ответ" required autofocus aria-label="Ответ">{value}</textarea>')


def question_page(question: Question, previous: Answer | None, method_number: int, method_total: int,
                  question_number: int, question_total: int, done: int, all_questions: int,
                  can_go_back: bool, error: str = "") -> str:
    """Вопрос, ответ и кнопки «назад» / «дальше» — как на макете."""
    long_class = " long" if len(question.text) > LONG_QUESTION else ""
    back = ('<button class="pill w-s small" name="action" value="back" type="submit" formnovalidate>назад</button>'
            if can_go_back else "")
    body = f"""
    <form class="card wide" method="post" action="/answer">
      {_progress(f"Методика {method_number} из {method_total} · вопрос {question_number} из {question_total}",
                 done, all_questions)}
      <div class="panel">
        <div class="pill question{long_class}">{esc(question.text)}</div>
        {messages(error=error)}
        <div class="answer-box">{_answer_inputs(question, previous)}</div>
      </div>
      <div class="row">
        {back}
        <button class="pill w-s small" name="action" value="next" type="submit">дальше</button>
      </div>
    </form>"""
    return layout("Опрос", body, logged_in=True)


def end_page(total_questions: int) -> str:
    """Все вопросы пройдены: можно вернуться назад или завершить опрос."""
    body = f"""
    <form class="card medium" method="post" action="/answer">
      {_progress("Все методики пройдены", total_questions, total_questions)}
      <div class="panel">
        <h2 class="card-title">Все методики пройдены</h2>
        <p class="instruction" style="text-align: center">Можно вернуться и изменить ответы
          или завершить опрос — после этого ответы сохранятся.</p>
      </div>
      <div class="row">
        <button class="pill w-s small" name="action" value="back" type="submit">назад</button>
        <button class="pill w-m small" name="action" value="finish" type="submit">завершить</button>
      </div>
    </form>"""
    return layout("Опрос пройден", body, logged_in=True)


# ---------------------------------------------------------------------------
# Результаты
# ---------------------------------------------------------------------------


def _result_card(result: MethodResult) -> str:
    rows = "".join(
        f'<tr><td>{esc(score.scale)}</td><td class="num">{esc(format_number(score.raw))}</td>'
        f'<td class="lvl">{esc(score.level or "")}</td></tr>'
        for score in result.scores
    )
    meta = STATUS_TITLES[result.status]
    if result.total:
        meta += f", отвечено {result.answered} из {result.total}"
    extra = ""
    if result.interpretation:
        extra += f"<p>{esc(result.interpretation)}</p>"
    if result.text_answers:
        items = "".join(f'<li><div class="ta-q">{esc(item.label)}</div><div class="ta-a">{esc(item.answer)}</div></li>'
                        for item in result.text_answers)
        extra += f'<h4>Письменные ответы</h4><ol class="text-answers">{items}</ol>'
    if result.status == Status.PARTIAL:
        extra += "<p>Часть вопросов пропущена — результат приблизительный.</p>"
    if result.status in (Status.ERROR, Status.NO_DATA):
        extra += "".join(f"<p>Причина: {esc(error)}</p>" for error in result.errors)
    table = f'<table class="scores">{rows}</table>' if rows else ""
    return f"""
        <div class="result">
          <h3>{esc(result.method_name)}</h3>
          <div class="meta">{esc(meta)}</div>
          {table}{extra}
        </div>"""


def result_page(results: list[MethodResult]) -> str:
    """Опрос завершён; результаты открываются по кнопке — если пользователь захочет."""
    cards = "".join(_result_card(result) for result in results)
    body = f"""
    <div class="card medium">
      <h1 class="card-title">Опрос завершён</h1>
      <div class="msg ok">Ваши ответы сохранены</div>
      <details class="results">
        <summary class="pill w-xl small">Посмотреть результаты</summary>
        {cards}
      </details>
      <div class="row">
        <a class="pill w-l small" href="/select">Пройти заново</a>
        <a class="pill w-s small" href="/logout">выйти</a>
      </div>
    </div>"""
    return layout("Результаты", body, logged_in=True)


# ---------------------------------------------------------------------------
# Администратор
# ---------------------------------------------------------------------------


# Иконка «глаз» для кнопки показа пароля
EYE_ICON = ('<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" fill="none" '
            'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
            '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>')


def _user_chip(login: str, password: str | None, methods: list[str]) -> str:
    """Пользователь в панели администратора: логин, пароль под точками, «глаз», удаление.

    Пароль только для просмотра: поле readonly и без name, на сервер оно не отправляется.
    """
    if password is None:
        secret = ('<span class="secret-missing" title="Пользователь создан до того, как пароли '
                  'начали сохраняться">пароль не сохранён</span>')
    else:
        secret = (f'<input class="secret" type="password" value="{esc(password)}" readonly '
                  f'size="{max(len(password), 4)}" aria-label="Пароль пользователя {esc(login)}">'
                  f'<button class="chip-icon reveal" type="button" title="Показать пароль" '
                  f'aria-label="Показать пароль пользователя {esc(login)}" aria-pressed="false">{EYE_ICON}</button>')
    names = "\n".join(f"{list(METHODS).index(m) + 1}. {METHODS[m]}" for m in methods)
    count = (f'<span class="chip-count" title="{esc(names)}">{len(methods)} {methods_word(len(methods))}</span>'
             if methods else '<span class="chip-count none" title="Методики не назначены">нет методик</span>')
    return (
        f'<div class="chip">'
        f'<span class="chip-login">{esc(login)}</span>{count}{secret}'
        f'<form class="chip-form" method="post" action="/admin_action" '
        f'data-confirm="Удалить пользователя «{esc(login)}»? Войти под этим логином будет нельзя.">'
        f'<input type="hidden" name="action" value="delete_user">'
        f'<input type="hidden" name="login" value="{esc(login)}">'
        f'<button class="chip-icon chip-delete" type="submit" title="Удалить пользователя" '
        f'aria-label="Удалить пользователя {esc(login)}">✕</button></form>'
        f'</div>'
    )


def _assign_panel(users: list[tuple[str, str | None, list[str]]], selected_login: str = "") -> str:
    """Назначение методик уже созданному пользователю: выбрать логин, отметить методики, сохранить.

    Без JavaScript отмечены методики выбранного пользователя; с JavaScript флажки
    переключаются сразу при выборе другого логина (методики берутся из data-methods).
    """
    if not users:
        return ""
    logins = [login for login, _, _ in users]
    current = selected_login if selected_login in logins else logins[0]
    options = "".join(
        f'<option value="{esc(login)}" data-methods="{esc(" ".join(methods))}"'
        f'{" selected" if login == current else ""}>{esc(login)}</option>'
        for login, _, methods in users
    )
    checked = next(methods for login, _, methods in users if login == current)
    return f"""
      <form class="panel" id="assign-form" method="post" action="/admin_action">
        <input type="hidden" name="action" value="assign_methods">
        <h2>Назначить методики</h2>
        <p class="hint">Пользователь проходит только те методики, которые назначил администратор.</p>
        <select class="pill w-l" name="login" id="assign-login" aria-label="Пользователь">{options}</select>
        <div class="methods">{methods_checklist(checked)}</div>
        <div class="counter" data-counter aria-live="polite"></div>
        <button class="pill w-m" type="submit">Сохранить</button>
      </form>"""


def admin_page(admin_login: str, users: list[tuple[str, str | None, list[str]]],
               table: tuple[list[str], list[list[str]]], message: str = "", error: str = "",
               selected_login: str = "", create_login: str = "", create_methods: list[str] = ()) -> str:
    """Панель администратора: пользователи и их методики, пароль, ответы и выгрузка для Excel.

    users — (логин, пароль, назначенные методики); пароль None, если он не сохранён.
    selected_login — чьи методики открыть в блоке «Назначить методики»;
    create_login, create_methods — что было введено в форме создания (если создать не удалось).
    """
    chips = "".join(_user_chip(login, password, methods) for login, password, methods in users) \
        or '<span class="hint">пока нет</span>'

    header, rows = table
    if rows:
        shown = rows[-ADMIN_TABLE_ROWS:]
        head_html = "".join(f"<th>{esc(cell)}</th>" for cell in header)
        rows_html = "".join("<tr>" + "".join(f"<td>{esc(cell)}</td>" for cell in row) + "</tr>"
                            for row in reversed(shown))
        note = (f'<p class="hint">Показаны последние {len(shown)} строк из {len(rows)}.</p>'
                if len(rows) > len(shown) else "")
        answers = f"""<div class="table-wrap"><table class="table"><thead><tr>{head_html}</tr></thead>
          <tbody>{rows_html}</tbody></table></div>{note}"""
    else:
        answers = '<p class="hint">Ответов пока нет: они появятся после первого прохождения.</p>'

    body = f"""
    <div class="card wide">
      <h1 class="card-title">Панель администратора</h1>
      <p class="card-subtitle">Вы вошли как {esc(admin_login)}</p>
      {messages(message, error)}
      <div class="grid2">
        <form class="panel" method="post" action="/admin_action">
          <input type="hidden" name="action" value="create_user">
          <h2>Создать пользователя</h2>
          <input class="pill w-xl" name="new_login" placeholder="Логин" aria-label="Логин пользователя"
                 value="{esc(create_login)}" required>
          <input class="pill w-xl" name="new_pass" placeholder="Пароль" aria-label="Пароль пользователя"
                 maxlength="{MAX_PASSWORD_LENGTH}" required autocomplete="off">
          <details class="method-picker"{" open" if create_methods else ""}>
            <summary class="pill w-xl">Методики <span data-counter></span></summary>
            <div class="methods">{methods_checklist(create_methods)}</div>
          </details>
          <button class="pill w-m" type="submit">Создать</button>
        </form>
        <form class="panel" method="post" action="/admin_action">
          <input type="hidden" name="action" value="change_pass">
          <h2>Сменить личный пароль</h2>
          <input class="pill w-xl" name="admin_pass" type="password" placeholder="Новый пароль"
                 aria-label="Новый пароль администратора" maxlength="{MAX_PASSWORD_LENGTH}" required
                 autocomplete="new-password">
          <p class="hint">Не более {MAX_PASSWORD_LENGTH} символов</p>
          <button class="pill w-m" type="submit">Сохранить</button>
        </form>
      </div>
      <div class="panel">
        <h2>Пользователи ({len(users)})</h2>
        <div class="chips">{chips}</div>
        <p class="hint">Рядом с логином — сколько методик назначено (наведите, чтобы увидеть названия).<br>Пароль скрыт точками — нажмите на «глаз», чтобы его увидеть. Изменить пароль пользователя нельзя.<br>Удалённый пользователь больше не сможет войти. Его сохранённые ответы остаются в таблице.</p>
      </div>
      {_assign_panel(users, selected_login)}
      <div class="panel">
        <h2>Ответы пользователей</h2>
        {answers}
        <div class="row">
          <a class="pill w-l small" href="/export_xlsx">Скачать для Excel</a>
          <a class="pill w-m small" href="/export_csv">CSV</a>
        </div>
        <p class="hint">В файле Excel — лист на каждую методику и строка на каждое прохождение:
          анкета, баллы по шкалам и выбранные варианты ответов. CSV — прежняя таблица, строка на методику.</p>
      </div>
    </div>"""
    return layout("Панель администратора", body, logged_in=True)


def error_page(error: str) -> str:
    """Страница ошибки сервера (например, не найдена папка с методиками)."""
    body = f"""
    <div class="card">
      <h1 class="card-title">Что-то пошло не так</h1>
      {messages(error=error)}
      <a class="pill w-m small" href="/">На главную</a>
    </div>"""
    return layout("Ошибка", body)
