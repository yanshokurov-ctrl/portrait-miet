"""Консольный интерфейс опроса с ролями «Администратор» и «Пользователь».

Только показывает вопросы и передаёт действия пользователя в движок.
Подсчёт баллов, порядок вопросов и проверка ответов — в ядре,
учётные записи и сохранение ответов — в portrait/core/auth.py.

Роли:
- администратор входит под личным паролем (не более 12 символов, можно сменить),
  создаёт пользователей (придумывает логин и пароль) и назначает каждому методики,
  удаляет пользователей и получает таблицу ответов для Excel;
- пользователь входит под логином, который создал администратор, заполняет анкету
  (ФИО, группа, пол, возраст), проходит назначенные ему методики и по желанию
  смотрит свои результаты. Выбирать методики сам пользователь не может.

Правила прохождения:
- каждая методика — отдельный тест: перед её вопросами показываются
  «Методика N из M» и инструкция (название методики по ТЗ не показывается);
- завершить опрос и получить результат можно только после того,
  как пройдены все методики;
- если опрос прерван (Ctrl+C, закрыт ввод), результат не сохраняется.

Ввод и вывод передаются параметрами (input_fn, print_fn), чтобы
интерфейс можно было проверять автотестами без настоящей консоли.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from portrait.core.auth import (GENDERS, MAX_AGE, MAX_PASSWORD_LENGTH, MIN_AGE, AuthError, AuthManager,
                                 Profile, UserAccount, normalize_methods, validate_password,
                                 validate_profile)
from portrait.core.collector import collect, to_text
from portrait.core.engine import SurveySession
from portrait.core.errors import InvalidAnswerError, SessionError, SourceError
from portrait.core.contracts import METHODS, MethodBlock
from portrait.core.models import Answer, Question, QuestionType
from portrait.sources.json_source import JsonSource

InputFn = Callable[[str], str]
PrintFn = Callable[..., None]

# Сколько раз можно ошибиться при входе, прежде чем программа закроется
MAX_LOGIN_ATTEMPTS = 3
# Команды пользователя. Пропуска вопросов нет: на каждый вопрос нужно ответить.
CMD_BACK = "н"
CMD_FINISH = "з"
CMD_HELP = "?"

HELP_TEXT = (
    "Как отвечать: введите номер варианта, число или текст — в зависимости от вопроса.\n"
    f"Команды: {CMD_BACK} — назад к предыдущему вопросу, {CMD_HELP} — помощь.\n"
    f"Команда {CMD_FINISH} — завершить опрос — станет доступна, когда будут пройдены все методики."
)

SEPARATOR = "=" * 60


# ---------------------------------------------------------------------------
# Показ вопроса и разбор ответа
# ---------------------------------------------------------------------------


def format_answer(question: Question, answer: Answer) -> str:
    """Как показать уже данный ответ: «2 — Затрудняюсь ответить», «пропущен», «5»."""
    if answer.skipped:
        return "пропущен"
    for number, option in enumerate(question.options, start=1):
        if option.value == answer.value:
            return f"{number} — {option.label}"
    return str(answer.value)


def show_method_header(number: int, total: int, instruction: str, print_fn: PrintFn) -> None:
    """Печатает заголовок методики: номер и инструкцию (без названия методики — по ТЗ)."""
    print_fn("")
    print_fn(SEPARATOR)
    print_fn(f"Методика {number} из {total}")
    if instruction:
        print_fn("")
        print_fn("Инструкция:")
        print_fn(instruction)
    print_fn(SEPARATOR)


def show_question(question: Question, number: int, total: int,
                  previous: Answer | None, print_fn: PrintFn, overall: str = "") -> None:
    """Печатает вопрос: номер, текст, варианты и подсказку, как отвечать."""
    print_fn("")
    print_fn(f"Вопрос {number} из {total}{overall}")
    print_fn(question.text)
    if question.options:
        for option_number, option in enumerate(question.options, start=1):
            print_fn(f"  {option_number}) {option.label}")
    elif question.type == QuestionType.NUMBER:
        print_fn("  (введите число)")
    else:
        print_fn("  (введите ответ текстом)")
    if previous is not None:
        print_fn(f"  Ваш прежний ответ: {format_answer(question, previous)} — введите ответ заново")


def parse_answer(question: Question, text: str) -> int | float | str:
    """Переводит введённую строку в значение ответа.

    Для вопросов с вариантами пользователь вводит номер варианта (1, 2, 3...),
    а в движок уходит значение этого варианта. Если строка не подходит —
    InvalidAnswerError с подсказкой.
    """
    if question.options:
        if not text.isdigit() or not 1 <= int(text) <= len(question.options):
            raise InvalidAnswerError(f"Введите номер варианта от 1 до {len(question.options)}")
        return question.options[int(text) - 1].value

    if question.type == QuestionType.NUMBER:
        try:
            number = float(text.replace(",", "."))
        except ValueError:
            raise InvalidAnswerError("Нужно ввести число, например 5 или 2,5") from None
        return int(number) if number.is_integer() else number

    return text


# ---------------------------------------------------------------------------
# Прохождение опроса
# ---------------------------------------------------------------------------


def run_survey(session: SurveySession, input_fn: InputFn = input, print_fn: PrintFn = print) -> bool:
    """Проводит пользователя по всем методикам.

    Возвращает True, если пользователь прошёл все методики и завершил опрос
    командой «з», и False, если опрос прерван (Ctrl+C или конец ввода).
    """
    print_fn(HELP_TEXT)
    shown_method = None

    while True:
        if session.is_finished():
            print_fn("")
            print_fn(SEPARATOR)
            print_fn("Все методики пройдены.")
            print_fn(f"{CMD_FINISH} — завершить опрос и получить результат, "
                     f"{CMD_BACK} — вернуться к последнему вопросу")
            print_fn(SEPARATOR)
            shown_method = None  # после возврата назад снова покажем заголовок методики
        else:
            question = session.current_question()
            method_progress = session.method_progress()
            if question.method_id != shown_method:
                shown_method = question.method_id
                show_method_header(method_progress.number, method_progress.total,
                                   session.current_method().instruction, print_fn)
            progress = session.progress()
            show_question(question, method_progress.question_number, method_progress.question_total,
                          session.current_answer(), print_fn,
                          overall=f"   (всего: {progress.number} из {progress.total})")

        try:
            text = input_fn("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print_fn("")
            print_fn("Опрос прерван.")
            return False

        command = text.lower()
        try:
            if command == CMD_FINISH:
                if not session.is_finished():
                    raise SessionError("Завершить опрос можно только после того, как пройдены все методики")
                return True
            elif command == CMD_BACK:
                session.back()
            elif command == CMD_HELP:
                print_fn(HELP_TEXT)
            elif session.is_finished():
                print_fn(f"! Введите {CMD_FINISH}, чтобы завершить опрос, или {CMD_BACK}, чтобы вернуться назад")
            elif not text:
                print_fn(f"! Введите ответ или команду ({CMD_HELP} — помощь)")
            else:
                session.answer(parse_answer(session.current_question(), text))
        except (InvalidAnswerError, SessionError) as error:
            # Недопустимый ответ или действие — сообщаем и задаём тот же вопрос снова
            print_fn(f"! {error}")


# ---------------------------------------------------------------------------
# Вход в систему
# ---------------------------------------------------------------------------


def ask_role(input_fn: InputFn, print_fn: PrintFn) -> str:
    """Спрашивает роль, пока не введут 1 или 2. Возвращает "admin" или "user".

    Если ввод закрыт (Ctrl+C, конец ввода) — EOFError уходит вызывающему.
    """
    print_fn(SEPARATOR)
    print_fn("ПОРТРЕТ ЛИЧНОСТИ — Вход в систему")
    print_fn("  1 — Войти как Администратор")
    print_fn("  2 — Войти как Пользователь")
    print_fn(SEPARATOR)
    while True:
        choice = input_fn("Выберите роль (1 или 2): ").strip()
        if choice == "1":
            return "admin"
        if choice == "2":
            return "user"
        print_fn("! Нужно ввести 1 (Администратор) или 2 (Пользователь).")


def login(auth: AuthManager, role: str, input_fn: InputFn, print_fn: PrintFn) -> UserAccount | None:
    """Спрашивает логин и пароль. Даёт MAX_LOGIN_ATTEMPTS попыток, иначе None.

    Пароль не обрезается: пробелы в нём — часть пароля.
    """
    if role == "admin":
        print_fn("(Первый запуск: логин admin, пароль admin — после входа смените пароль)")
    for attempt in range(1, MAX_LOGIN_ATTEMPTS + 1):
        user_login = input_fn("Логин: ").strip()
        password = input_fn("Пароль: ")
        try:
            return auth.authenticate(user_login, password, expected_role=role)
        except AuthError as error:
            left = MAX_LOGIN_ATTEMPTS - attempt
            print_fn(f"! Ошибка входа: {error}" + (f" Осталось попыток: {left}." if left else ""))
    return None


# ---------------------------------------------------------------------------
# Администратор
# ---------------------------------------------------------------------------


def run_admin_menu(admin: UserAccount, auth: AuthManager,
                   input_fn: InputFn, print_fn: PrintFn, all_methods: list[MethodBlock] | None = None) -> int:
    """Меню администратора: создание и удаление пользователей, просмотр их паролей,
    смена своего пароля, файл ответов для Excel.

    all_methods — загруженные методики: по ним в файле Excel подписываются все вопросы.
    """
    if auth.has_default_password(admin.login):
        print_fn("! У администратора стандартный пароль. Смените его (пункт 2).")

    while True:
        print_fn("")
        print_fn(SEPARATOR)
        print_fn(f"ПАНЕЛЬ АДМИНИСТРАТОРА ({admin.login})")
        print_fn("  1 — Создать нового пользователя (логин, пароль, методики)")
        print_fn(f"  2 — Изменить пароль администратора (не более {MAX_PASSWORD_LENGTH} символов)")
        print_fn("  3 — Список пользователей и файл ответов для Excel (.xlsx)")
        print_fn("  4 — Удалить пользователя")
        print_fn("  5 — Показать пароль пользователя")
        print_fn("  6 — Назначить методики пользователю")
        print_fn("  0 — Выйти из программы")
        print_fn(SEPARATOR)

        try:
            choice = input_fn("Выберите действие: ").strip()
            if choice == "1":
                new_login = input_fn("Придумайте логин для пользователя: ").strip()
                new_password = input_fn(f"Придумайте пароль (до {MAX_PASSWORD_LENGTH} символов): ")
                # Логин и пароль проверяем до выбора методик, чтобы не выбирать их зря
                if new_login in auth.list_users():
                    raise AuthError(f"Пользователь с логином «{new_login}» уже существует.")
                validate_password(new_password)
                method_ids = ask_methods(input_fn, print_fn)
                auth.create_user(new_login, new_password, method_ids)
                print_fn(f"Пользователь «{new_login}» создан. Методики: {methods_text(method_ids)}")
            elif choice == "2":
                new_password = input_fn(f"Новый пароль администратора (до {MAX_PASSWORD_LENGTH} символов): ")
                auth.change_admin_password(admin.login, new_password)
                print_fn("Пароль администратора изменён.")
            elif choice == "3":
                users = auth.list_users()
                print_fn(f"Созданные пользователи ({len(users)}): {', '.join(users) if users else 'пока нет'}")
                for user_login in users:
                    print_fn(f"  {user_login}: {methods_text(auth.get_user_methods(user_login))}")
                if not auth.load_saved_results():
                    print_fn("Ответов пока нет: файл для Excel появится после первого прохождения.")
                    continue
                # Файл Excel собирается заново, чтобы в нём были все прохождения на этот момент
                auth.results_dir.mkdir(parents=True, exist_ok=True)
                auth.xlsx_path.write_bytes(auth.build_xlsx(all_methods or []))
                print_fn(f"Файл для Excel (лист на методику, строка на прохождение): {auth.xlsx_path.resolve()}")
                if auth.excel_path.exists():
                    print_fn(f"Общая таблица CSV (строка на методику): {auth.excel_path.resolve()}")
            elif choice == "4":
                users = auth.list_users()
                if not users:
                    print_fn("Пользователей пока нет.")
                    continue
                print_fn(f"Пользователи: {', '.join(users)}")
                login_to_delete = input_fn("Логин пользователя, которого нужно удалить: ").strip()
                answer = input_fn(f"Удалить «{login_to_delete}»? Войти под ним будет нельзя (д/н): ")
                if answer.strip().lower() in ("д", "да", "y", "yes"):
                    auth.delete_user(login_to_delete)
                    print_fn(f"Пользователь «{login_to_delete}» удалён. Его сохранённые ответы остались в таблице.")
                else:
                    print_fn("Удаление отменено.")
            elif choice == "5":
                login_to_show = input_fn("Логин пользователя: ").strip()
                if login_to_show not in auth.list_users():
                    print_fn(f"! Пользователь «{login_to_show}» не найден.")
                    continue
                password = auth.get_user_password(login_to_show)
                if password is None:
                    print_fn("Пароль не сохранён: пользователь создан до того, как пароли начали сохраняться.")
                else:
                    print_fn(f"Пароль пользователя «{login_to_show}»: {password}")
            elif choice == "6":
                login_to_assign = input_fn("Логин пользователя: ").strip()
                if login_to_assign not in auth.list_users():
                    print_fn(f"! Пользователь «{login_to_assign}» не найден.")
                    continue
                method_ids = ask_methods(input_fn, print_fn, auth.get_user_methods(login_to_assign))
                auth.assign_methods(login_to_assign, method_ids)
                print_fn(f"Пользователю «{login_to_assign}» назначены методики: {methods_text(method_ids)}")
            elif choice == "0":
                return 0
            else:
                print_fn("! Неизвестная команда. Введите 1, 2, 3, 4, 5, 6 или 0.")
        except AuthError as error:
            print_fn(f"! Ошибка: {error}")
        except OSError as error:
            print_fn(f"! Не удалось записать файл: {error}")
        except (EOFError, KeyboardInterrupt):
            print_fn("")
            return 0


# ---------------------------------------------------------------------------
# Пользователь
# ---------------------------------------------------------------------------


def ask_methods(input_fn: InputFn, print_fn: PrintFn, current: list[str] | None = None) -> list[str]:
    """Администратор отмечает методики для пользователя: номера из справочника через пробел или запятую.

    Можно выбрать любое количество, но хотя бы одну. Возвращает id методик по порядку справочника.
    Если ввод закрыт (Ctrl+C, конец ввода) — EOFError уходит вызывающему.
    """
    method_ids = list(METHODS)
    print_fn("Методики (номер — название):")
    for number, method_id in enumerate(method_ids, start=1):
        mark = " *" if current and method_id in current else ""
        print_fn(f"  {number:>2}. {METHODS[method_id]}{mark}")
    if current:
        print_fn("  * — назначены сейчас")

    while True:
        parts = input_fn("Номера методик для пользователя (например, 1 15): ").replace(",", " ").split()
        if not parts:
            print_fn("! Назначьте пользователю хотя бы одну методику.")
            continue
        if not all(part.isdigit() and 1 <= int(part) <= len(method_ids) for part in parts):
            print_fn(f"! Номера должны быть от 1 до {len(method_ids)}.")
            continue
        return normalize_methods(method_ids[int(part) - 1] for part in parts)


def methods_text(method_ids: list[str]) -> str:
    """«m01, m15» → «1. Оценка особенностей личности; 15. Тест-опросник…» для админа."""
    numbers = {method_id: number for number, method_id in enumerate(METHODS, start=1)}
    return "; ".join(f"{numbers[method_id]}. {METHODS[method_id]}" for method_id in method_ids) or "не назначены"


def ask_profile(input_fn: InputFn, print_fn: PrintFn) -> Profile:
    """Анкета пользователя: ФИО, группа, пол, возраст (все обязательны). Они попадают в таблицу для Excel.

    Каждое поле проверяется сразу; при ошибке тот же вопрос задаётся снова.
    Если ввод закрыт (Ctrl+C, конец ввода) — EOFError уходит вызывающему.
    """
    # Заготовка с допустимыми значениями: проверяем по одному полю, подставляя остальные
    sample = {"full_name": "-", "group": "-", "gender": GENDERS[0], "age": MIN_AGE}

    def ask(field: str, prompt: str) -> str:
        while True:
            value = input_fn(prompt)
            try:
                checked = validate_profile(**{**sample, field: value})
            except AuthError as error:
                print_fn(f"! {error}")
                continue
            return getattr(checked, field)

    full_name = ask("full_name", "ФИО: ")
    group = ask("group", "Группа: ")
    gender = ask("gender", "Пол (1 — мужской, 2 — женский): ")
    age = ask("age", f"Возраст (от {MIN_AGE} до {MAX_AGE}): ")
    return Profile(full_name, group, gender, age)


def assigned_methods(login: str, auth: AuthManager, all_methods: list[MethodBlock]) -> list[MethodBlock]:
    """Методики, которые администратор назначил пользователю, — из загруженных, по порядку справочника."""
    assigned = set(auth.get_user_methods(login))
    return [method for method in all_methods if method.id in assigned]


def run_user(account: UserAccount, auth: AuthManager, all_methods: list[MethodBlock],
             out_path: str | Path, respondent_id: str | None,
             input_fn: InputFn, print_fn: PrintFn) -> int:
    """Сценарий пользователя: анкета → опрос по назначенным методикам → сохранение → результаты по желанию."""
    selected = assigned_methods(account.login, auth, all_methods)
    if not selected:
        print_fn("Администратор ещё не назначил вам методики. Обратитесь к администратору.")
        return 1
    try:
        profile = ask_profile(input_fn, print_fn)
    except (EOFError, KeyboardInterrupt):
        print_fn("")
        print_fn("Опрос прерван.")
        print_fn("Результат не сохранён: опрос нужно пройти до конца.")
        return 1

    try:
        session = SurveySession(selected)
    except SessionError as error:
        print_fn(f"Не удалось начать опрос: {error}")
        return 1

    print_fn("")
    print_fn(f"Здравствуйте, {account.login}! Методик: {len(selected)}, вопросов: {session.progress().total}")

    if not run_survey(session, input_fn, print_fn):
        print_fn("Результат не сохранён: опрос нужно пройти до конца.")
        return 1

    portrait = collect(session.finish(), respondent_id or account.login)
    selected_ids = [method.id for method in selected]

    try:
        auth.save_user_result(account.login, portrait, profile)
        Path(out_path).write_text(portrait.to_json() + "\n", encoding="utf-8")
    except OSError as error:
        print_fn("")
        print_fn(f"Не удалось сохранить результат в {out_path}: {error}")
        return 1

    print_fn("")
    print_fn(f"Опрос завершён. Результат сохранён в файл {out_path}")

    try:
        answer = input_fn("Хотите посмотреть свои результаты? (д/н): ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        answer = "н"
    if answer in ("д", "да", "y", "yes"):
        print_fn("")
        print_fn(to_text(portrait, selected_ids))
    return 0


# ---------------------------------------------------------------------------
# Полный сценарий
# ---------------------------------------------------------------------------


def run(methods_folder: str | Path | None = None, out_path: str | Path = "portrait.json",
        respondent_id: str | None = None,
        input_fn: InputFn = input, print_fn: PrintFn = print,
        auth: AuthManager | None = None) -> int:
    """Полный сценарий: загрузка методик → выбор роли и вход → меню админа или опрос по назначенным методикам.

    auth — хранилище учётных записей; по умолчанию data/users.json и папка results/
    (тесты передают своё во временной папке).

    Возвращает код завершения программы: 0 — успешно, 1 — ошибка, неудачный вход или опрос прерван.
    """
    try:
        source = JsonSource(methods_folder) if methods_folder is not None else JsonSource()
        all_methods = source.load_methods()
        if not all_methods:
            raise SessionError("Нет ни одной методики для опроса")
    except (SourceError, SessionError) as error:
        # Источник вопросов недоступен — понятное сообщение и остановка
        print_fn(f"Не удалось загрузить методики: {error}")
        return 1

    if auth is None:
        auth = AuthManager()

    try:
        role = ask_role(input_fn, print_fn)
        account = login(auth, role, input_fn, print_fn)
    except (EOFError, KeyboardInterrupt):
        print_fn("")
        print_fn("Вход прерван.")
        return 1
    if account is None:
        print_fn("Вход не выполнен: превышено число попыток.")
        return 1

    if account.role == "admin":
        return run_admin_menu(account, auth, input_fn, print_fn, all_methods)
    return run_user(account, auth, all_methods, out_path, respondent_id, input_fn, print_fn)
