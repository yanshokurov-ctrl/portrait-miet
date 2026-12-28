# Программный интерфейс (API)

Функции и классы, через которые с модулем работают интерфейсы (консоль, сайт) и будущая обёртка для тестирования. Всё перечисленное считается внешним интерфейсом: менять его можно только с обновлением этого документа.

Модели данных и контракт методики описаны в [contract.md](contract.md), форматы файлов — в [portrait_format.md](portrait_format.md), исключения — в [errors.md](errors.md).

## Быстрый пример: опрос без интерфейса

```python
from portrait.core.collector import collect, to_text
from portrait.core.engine import SurveySession
from portrait.sources.json_source import JsonSource

methods = [m for m in JsonSource().load_methods() if m.id in ("m02", "m04")]
session = SurveySession(methods)

while not session.is_finished():
    question = session.current_question()
    # первый вариант ответа; для вопросов без вариантов — число или текст
    if question.options:
        value = question.options[0].value
    elif question.type == "number":
        value = 5
    else:
        value = "мой ответ"
    session.answer(value)

portrait = collect(session.finish(), respondent_id="student-01")
print(to_text(portrait, method_ids=["m02", "m04"]))  # отчёт только по двум методикам
print(portrait.to_json())                           # JSON: всегда 20 позиций
```

## Источник методик

### `JsonSource(methods_folder=DEFAULT_METHODS_FOLDER)`

`portrait/sources/json_source.py`. По умолчанию читает `portrait/methods/data`.

| Метод | Что возвращает |
|---|---|
| `load_methods() -> list[MethodBlock]` | все методики папки в порядке справочника `METHODS` |

Ошибки: `SourceError` — нет папки, битый JSON, неизвестный `method_id`, повтор методики, ошибка в вопросах или ключах. В тексте ошибки указан файл.

Новый источник (например, база данных) — наследник `QuestionSource` (`portrait/sources/base.py`) с тем же методом `load_methods()`.

## Движок опроса

### `SurveySession(methods: list[MethodBlock])`

`portrait/core/engine.py`. Один проход опроса одним пользователем. Методики упорядочиваются по справочнику, вопросы внутри методики — по `order`.

`SessionError` при создании: методик нет, методики нет в справочнике, методика передана дважды. Если методика не отдала вопросы, опрос не останавливается, а методика получит статус `error` в `finish()`.

| Метод | Что делает |
|---|---|
| `current_question() -> Question \| None` | текущий вопрос; `None`, когда вопросы закончились |
| `current_answer() -> Answer \| None` | уже данный ответ на текущий вопрос (после «назад»), иначе `None` |
| `current_method() -> MethodBlock \| None` | методика текущего вопроса |
| `answer(value)` | принять ответ и перейти дальше. Значение — `value` варианта (для вопросов с вариантами), число или непустой текст. Неподходящий ответ — `InvalidAnswerError`, ничего не меняется. Повторный ответ заменяет прежний |
| `skip()` | пропустить вопрос (`Answer.skip`) и перейти дальше. Интерфейсы модуля пропуск не предлагают, но движок его поддерживает |
| `back()` | к предыдущему вопросу, ответ сохраняется. На первом вопросе — `SessionError` |
| `next()` | вперёд без изменения ответа (после «назад»). Без ответа на текущий вопрос — `SessionError` |
| `is_finished() -> bool` | вопросы закончились |
| `progress() -> Progress` | `number` (с 1), `total`, `answered` (без пропусков) |
| `method_progress() -> MethodProgress \| None` | `number` / `total` по методикам, `question_number` / `question_total` внутри методики |
| `grouped_answers() -> dict[str, MethodAnswers]` | `{id методики: {id вопроса: Answer или None}}` |
| `finish() -> list[MethodResult]` | отдать ответы методикам и вернуть результаты, по одному на методику. Можно вызвать до конца вопросов: непройденные вопросы уйдут в методики как `None`. Упавшая методика получает статус `error` |

## Сборщик

`portrait/core/collector.py`.

| Функция | Что делает |
|---|---|
| `collect(results, respondent_id=None) -> Portrait` | проверить результаты (`validate_result`), неверные превратить в `error`, дубли и неизвестные методики отбросить с предупреждением, дополнить до 20 позиций (`no_data`) в порядке справочника. Без `respondent_id` создаётся анонимный `anon-xxxxxxxx` |
| `to_text(portrait, method_ids=None) -> str` | читаемый отчёт. `method_ids` — показать только эти методики (например, назначенные пользователю). В отчёт входят баллы, уровни, вывод и письменные ответы |
| `validate_result(result)` | проверка формата `MethodResult`; при проблемах — `InvalidResultError` со списком |
| `format_number(value) -> str` | `6.0` → `«6»`, `7.25` → `«7.25»` |
| `STATUS_TITLES` | подписи статусов: «готово», «частично», «ошибка», «нет данных» |

## Учётные записи и результаты

`portrait/core/auth.py`.

### `AuthManager(users_path="data/users.json", results_dir="results")`

При создании читает `users.json`; если администратора `admin` нет, создаёт его с паролем `admin`.

| Метод | Что делает |
|---|---|
| `authenticate(login, password, expected_role=None) -> UserAccount` | вход; неверные данные или не та роль — `AuthError` |
| `has_default_password(login) -> bool` | у администратора стандартный пароль |
| `change_admin_password(admin_login, new_password)` | сменить пароль администратора (1–12 символов) |
| `create_user(login, password, methods) -> UserAccount` | создать пользователя с назначенными методиками (хотя бы одна) |
| `assign_methods(login, methods) -> list[str]` | заменить набор методик пользователя; возвращает назначенные id |
| `get_user_methods(login) -> list[str]` | назначенные id в порядке справочника; `[]` — не назначены или пользователя нет |
| `delete_user(login)` | удалить пользователя (администратора нельзя); ответы остаются |
| `get_user_password(login) -> str \| None` | пароль пользователя для просмотра; `None`, если не сохранён |
| `list_users() -> list[str]` | логины пользователей (без администратора) |
| `save_user_result(login, portrait, profile=None) -> Path` | записать JSON прохождения и строки CSV; возвращает путь к JSON |
| `load_saved_results() -> list[SavedResult]` | все сохранённые прохождения, от старых к новым; повреждённые файлы пропускаются |
| `build_xlsx(methods=()) -> bytes` | файл Excel по всем прохождениям; `methods` — загруженные методики для заголовков вопросов |
| `read_results_table() -> (заголовок, строки)` | таблица CSV для показа |
| `upgrade_results_table()` | перевести CSV старого формата на новые столбцы |
| `excel_path`, `xlsx_path` | пути к CSV и к файлу Excel |

Все ошибки учётных записей — `AuthError` с текстом для пользователя.

### Функции

| Функция | Что делает |
|---|---|
| `validate_profile(full_name, group, gender, age) -> Profile` | проверить анкету. Пол принимается как «Мужской» / «Женский», `м` / `ж`, `1` / `2`. Возраст — целое от 10 до 99. Ошибка — `AuthError` |
| `normalize_methods(ids) -> list[str]` | проверить набор методик: убрать повторы, упорядочить по справочнику; пустой набор или неизвестный id — `AuthError` |
| `validate_password(password)` | 1–12 символов, иначе `AuthError` |
| `hash_password(password) -> str` | SHA-256 |

Константы: `MAX_PASSWORD_LENGTH = 12`, `GENDERS = ("Мужской", "Женский")`, `MIN_AGE = 10`, `MAX_AGE = 99`, `CSV_HEADER` — столбцы CSV.

## Выгрузка в Excel

`portrait/core/excel.py`.

| Имя | Что это |
|---|---|
| `SavedResult(user, created_at, results)` | одно прохождение: `user` — словарь с логином и анкетой, `results` — `list[MethodResult]` |
| `build_results_workbook(saved, methods=()) -> bytes` | содержимое файла `.xlsx`: лист на методику (в порядке справочника), строка на прохождение. Описание столбцов — [admin_guide.md](admin_guide.md#файл-excel-xlsx) |

## Консоль

`portrait/ui/console.py`. Ввод и вывод передаются функциями `input_fn` / `print_fn`, поэтому сценарии можно проверять автотестами.

| Функция | Что делает |
|---|---|
| `run(methods_folder=None, out_path="portrait.json", respondent_id=None, input_fn=input, print_fn=print, auth=None) -> int` | полный сценарий; код возврата 0 — успех, 1 — ошибка или прерывание |
| `run_survey(session, input_fn, print_fn) -> bool` | провести опрос; `True` — пройден и завершён |
| `parse_answer(question, text)` | строка ввода → значение ответа (номер варианта → его `value`, число с запятой или точкой, текст) |
| `assigned_methods(login, auth, all_methods) -> list[MethodBlock]` | назначенные пользователю методики из загруженных |
| `ask_methods(input_fn, print_fn, current=None) -> list[str]` | спросить у администратора номера методик |

## Сайт

`portrait/web/app.py`.

| Имя | Что это |
|---|---|
| `run_server(host="127.0.0.1", port=8000, methods_folder=None, auth=None)` | запустить сайт |
| `main(argv=None)` | разбор параметров `--host`, `--port`, `--data` и запуск |
| `PortraitWebHandler` | обработчик запросов. Атрибуты класса `auth`, `methods_folder`, `sessions` можно подменить в наследнике (так делают тесты) |

Маршруты сайта — [architecture.md](architecture.md#маршруты).
