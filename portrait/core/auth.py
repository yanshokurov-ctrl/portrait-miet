"""Управление ролями (администратор и пользователь) и авторизацией.

Модуль использует только стандартную библиотеку Python 3.11+ и обеспечивает
единую логику входа и хранения данных для консольной программы и веб-сайта.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from collections.abc import Iterable
from datetime import datetime
import hashlib
import hmac
import json
from pathlib import Path

from portrait.core.collector import STATUS_TITLES
from portrait.core.contracts import METHODS, MethodBlock
from portrait.core.excel import SavedResult, build_results_workbook
from portrait.core.models import MethodResult, Portrait, Status

MAX_PASSWORD_LENGTH = 12
DEFAULT_ADMIN_LOGIN = "admin"
DEFAULT_ADMIN_PASSWORD = "admin"

# Столбцы общей таблицы ответов для Excel
CSV_HEADER = ("Дата и время", "Логин пользователя", "ФИО", "Группа", "Пол", "Возраст", "ID методики",
              "Название методики", "Статус", "Баллы по шкалам", "Письменные ответы")

# Анкета пользователя: варианты пола и допустимый возраст
GENDERS = ("Мужской", "Женский")
MIN_AGE = 10
MAX_AGE = 99
MAX_FULL_NAME_LENGTH = 120
MAX_GROUP_LENGTH = 40


@dataclass(frozen=True)
class Profile:
    """Анкета пользователя перед опросом: ФИО, группа, пол, возраст."""

    full_name: str
    group: str
    gender: str  # один из GENDERS
    age: int

    def to_dict(self) -> dict:
        return {"full_name": self.full_name, "group": self.group, "gender": self.gender, "age": self.age}


def validate_profile(full_name: str, group: str, gender: str, age: str | int) -> Profile:
    """Проверяет анкету и возвращает Profile; при ошибке — AuthError с понятным текстом.

    Лишние пробелы в ФИО и группе убираются. Пол — «Мужской» или «Женский»
    (можно передать и «м» / «ж», «1» / «2»). Возраст — целое число от MIN_AGE до MAX_AGE.
    """
    full_name = " ".join(str(full_name).split())
    group = " ".join(str(group).split())
    if not full_name:
        raise AuthError("Укажите ФИО.")
    if len(full_name) > MAX_FULL_NAME_LENGTH:
        raise AuthError(f"ФИО должно быть не длиннее {MAX_FULL_NAME_LENGTH} символов.")
    if not group:
        raise AuthError("Укажите группу.")
    if len(group) > MAX_GROUP_LENGTH:
        raise AuthError(f"Название группы должно быть не длиннее {MAX_GROUP_LENGTH} символов.")

    gender_text = str(gender).strip().lower()
    aliases = {"м": GENDERS[0], "1": GENDERS[0], "мужской": GENDERS[0],
               "ж": GENDERS[1], "2": GENDERS[1], "женский": GENDERS[1]}
    if gender_text not in aliases:
        raise AuthError("Укажите пол: мужской или женский.")

    age_text = str(age).strip()
    if not age_text.isdigit() or not MIN_AGE <= int(age_text) <= MAX_AGE:
        raise AuthError(f"Возраст — целое число от {MIN_AGE} до {MAX_AGE}.")

    return Profile(full_name, group, aliases[gender_text], int(age_text))


class AuthError(Exception):
    """Ошибка авторизации или управления учётными записями."""


@dataclass
class UserAccount:
    """Учётная запись в системе."""

    login: str
    password_hash: str
    role: str  # "admin" или "user"
    # Пароль пользователя открытым текстом — чтобы администратор мог его посмотреть.
    # Хранится только у пользователей; у администратора — только хеш.
    password: str = ""
    # Методики, которые администратор назначил пользователю (id из METHODS, в порядке справочника).
    # Пустой список — методики ещё не назначены, пройти опрос нельзя.
    methods: list[str] = field(default_factory=list)


def hash_password(password: str) -> str:
    """Возвращает SHA-256 хеш пароля."""
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


def normalize_methods(method_ids: Iterable[str]) -> list[str]:
    """Проверяет набор методик, назначаемых пользователю; возвращает id без повторов, по порядку METHODS.

    Нужна хотя бы одна методика; неизвестный id — AuthError.
    """
    chosen = {str(method_id).strip() for method_id in method_ids if str(method_id).strip()}
    unknown = sorted(chosen - set(METHODS))
    if unknown:
        raise AuthError(f"Неизвестные методики: {', '.join(unknown)}.")
    if not chosen:
        raise AuthError("Назначьте пользователю хотя бы одну методику.")
    return [method_id for method_id in METHODS if method_id in chosen]


def validate_password(password: str) -> None:
    """Проверяет, что пароль не пустой и содержит не более 12 символов."""
    if not password:
        raise AuthError("Пароль не может быть пустым.")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise AuthError(f"Пароль должен содержать не более {MAX_PASSWORD_LENGTH} символов.")


class AuthManager:
    """Менеджер пользователей, ролей и сохранения результатов."""

    def __init__(self, users_path: str | Path = "data/users.json",
                 results_dir: str | Path = "results") -> None:
        """Инициализирует хранилище пользователей и создаёт админа по умолчанию."""
        self.users_path = Path(users_path)
        self.results_dir = Path(results_dir)
        self._users: dict[str, UserAccount] = {}
        self._load()

    def _load(self) -> None:
        """Загружает пользователей из JSON или создаёт стандартного администратора."""
        if self.users_path.exists():
            raw_data = json.loads(self.users_path.read_text(encoding="utf-8"))
            for item in raw_data.get("users", []):
                account = UserAccount(
                    login=item["login"],
                    password_hash=item["password_hash"],
                    role=item["role"],
                    password=item.get("password", "") if item["role"] == "user" else "",
                    # Неизвестные id (например, после правки справочника) просто отбрасываются
                    methods=[method_id for method_id in METHODS if method_id in item.get("methods", [])]
                    if item["role"] == "user" else [],
                )
                self._users[account.login] = account

        if DEFAULT_ADMIN_LOGIN not in self._users:
            self._users[DEFAULT_ADMIN_LOGIN] = UserAccount(
                login=DEFAULT_ADMIN_LOGIN,
                password_hash=hash_password(DEFAULT_ADMIN_PASSWORD),
                role="admin",
            )
            self._save()

    def _save(self) -> None:
        """Сохраняет список пользователей в JSON-файл."""
        self.users_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "users": [
                {
                    "login": acc.login,
                    "password_hash": acc.password_hash,
                    "role": acc.role,
                    **({"password": acc.password} if acc.role == "user" and acc.password else {}),
                    **({"methods": list(acc.methods)} if acc.role == "user" else {}),
                }
                for acc in self._users.values()
            ]
        }
        self.users_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def authenticate(self, login: str, password: str, expected_role: str | None = None) -> UserAccount:
        """Проверяет логин, пароль и (опционально) выбранную роль при входе."""
        clean_login = login.strip()
        account = self._users.get(clean_login)
        if account is None or not hmac.compare_digest(account.password_hash, hash_password(password)):
            raise AuthError("Неверный логин или пароль.")
        if expected_role is not None and account.role != expected_role:
            role_name = "администратора" if expected_role == "admin" else "пользователя"
            raise AuthError(f"Эта учётная запись не имеет прав {role_name}.")
        return account

    def has_default_password(self, login: str) -> bool:
        """True, если у администратора всё ещё стандартный пароль «admin» — его стоит сменить."""
        account = self._users.get(login)
        return (account is not None and account.role == "admin"
                and hmac.compare_digest(account.password_hash, hash_password(DEFAULT_ADMIN_PASSWORD)))

    def change_admin_password(self, admin_login: str, new_password: str) -> None:
        """Меняет личный пароль администратора (не более 12 символов)."""
        account = self._users.get(admin_login)
        if account is None or account.role != "admin":
            raise AuthError("Учётная запись администратора не найдена.")
        validate_password(new_password)
        account.password_hash = hash_password(new_password)
        self._save()

    def create_user(self, login: str, password: str, methods: Iterable[str]) -> UserAccount:
        """Создаёт нового обычного пользователя (вызывается администратором).

        methods — методики, которые пользователь будет проходить (хотя бы одна).
        """
        clean_login = login.strip()
        if not clean_login:
            raise AuthError("Логин не может быть пустым.")
        if clean_login in self._users:
            raise AuthError(f"Пользователь с логином «{clean_login}» уже существует.")
        validate_password(password)
        method_ids = normalize_methods(methods)

        account = UserAccount(
            login=clean_login,
            password_hash=hash_password(password),
            role="user",
            password=password,
            methods=method_ids,
        )
        self._users[clean_login] = account
        self._save()
        return account

    def delete_user(self, login: str) -> None:
        """Удаляет пользователя (вызывается администратором).

        Удалить можно только обычного пользователя: администратора этим методом
        удалить нельзя. Уже сохранённые ответы пользователя остаются в results/
        и в таблице для Excel — удаляется только возможность входа.
        """
        clean_login = login.strip()
        account = self._users.get(clean_login)
        if account is None:
            raise AuthError(f"Пользователь «{clean_login}» не найден.")
        if account.role != "user":
            raise AuthError("Администратора удалить нельзя.")
        del self._users[clean_login]
        self._save()

    def assign_methods(self, login: str, methods: Iterable[str]) -> list[str]:
        """Назначает пользователю методики (заменяет прежний набор). Возвращает назначенные id."""
        account = self._users.get(login.strip())
        if account is None or account.role != "user":
            raise AuthError(f"Пользователь «{login.strip()}» не найден.")
        account.methods = normalize_methods(methods)
        self._save()
        return list(account.methods)

    def get_user_methods(self, login: str) -> list[str]:
        """Методики, назначенные пользователю; пустой список — не назначены или пользователя нет."""
        account = self._users.get(login.strip())
        return list(account.methods) if account is not None and account.role == "user" else []

    def get_user_password(self, login: str) -> str | None:
        """Пароль пользователя для просмотра администратором (изменить его нельзя).

        None — пользователя нет или пароль неизвестен: пользователь создан
        до того, как пароли начали сохраняться (раньше хранился только хеш).
        Пароль администратора этим методом не получить.
        """
        account = self._users.get(login.strip())
        if account is None or account.role != "user" or not account.password:
            return None
        return account.password

    def list_users(self) -> list[str]:
        """Возвращает список логинов всех созданных пользователей."""
        return [acc.login for acc in self._users.values() if acc.role == "user"]

    @property
    def excel_path(self) -> Path:
        """Общая таблица ответов всех пользователей (CSV с разделителем «;», открывается в Excel)."""
        return self.results_dir / "all_results_excel.csv"

    @property
    def xlsx_path(self) -> Path:
        """Файл Excel: лист на методику, строка на прохождение (собирается заново по запросу)."""
        return self.results_dir / "portrait_results.xlsx"

    def load_saved_results(self) -> list[SavedResult]:
        """Читает все сохранённые прохождения (JSON в results_dir), от старых к новым.

        Повреждённые или чужие файлы пропускаются: из-за одного файла выгрузка не должна ломаться.
        """
        saved = []
        if not self.results_dir.is_dir():
            return saved
        for path in sorted(self.results_dir.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                results = [MethodResult.from_dict(item) for item in data["results"]]
                saved.append(SavedResult(user=dict(data.get("user") or {}),
                                         created_at=str(data.get("created_at", "")), results=results))
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                continue
        saved.sort(key=lambda item: item.created_at)
        return saved

    def build_xlsx(self, methods: Iterable[MethodBlock] = ()) -> bytes:
        """Собирает файл Excel по всем сохранённым прохождениям (см. portrait.core.excel)."""
        return build_results_workbook(self.load_saved_results(), methods)

    def save_user_result(self, user_login: str, portrait: Portrait, profile: Profile | None = None) -> Path:
        """Сохраняет результат прохождения в JSON и дописывает строки в общую таблицу для Excel.

        profile — анкета пользователя (ФИО, группа, пол, возраст) с сайта или из консоли.
        В JSON это блок "user" рядом с полями «Портрета личности».
        """
        self.results_dir.mkdir(parents=True, exist_ok=True)
        now = datetime.now()
        json_path = self.results_dir / f"{user_login}_{now.strftime('%Y%m%d_%H%M%S')}.json"
        data = portrait.to_dict()
        data["user"] = {"login": user_login, **(profile.to_dict() if profile else {})}
        json_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        self._append_to_csv_summary(user_login, profile, now.strftime("%Y-%m-%d %H:%M:%S"), portrait)
        return json_path

    def _append_to_csv_summary(self, user_login: str, profile: Profile | None,
                               timestamp: str, portrait: Portrait) -> None:
        """Дописывает по строке на каждую пройденную методику в CSV (разделитель «;», открывается в Excel)."""
        csv_path = self.excel_path
        self.upgrade_results_table()
        file_exists = csv_path.exists()
        passed = [result for result in portrait.results if result.status != Status.NO_DATA]
        person = ([profile.full_name, profile.group, profile.gender, str(profile.age)]
                  if profile else ["", "", "", ""])

        with csv_path.open("a", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file, delimiter=";")
            if not file_exists:
                writer.writerow(CSV_HEADER)
            for result in passed:
                scores_text = ", ".join(f"{score.scale}: {score.raw}" for score in result.scores)
                # Письменные ответы — в одной ячейке: вопрос, на следующей строке «Ответ: …»,
                # между ответами пустая строка (в Excel перенос строки внутри ячейки сохраняется)
                text_answers = "\n\n".join(f"{item.label}\nОтвет: {item.answer}" for item in result.text_answers)
                writer.writerow([timestamp, user_login, *person, result.method_id,
                                 result.method_name, STATUS_TITLES[result.status], scores_text or "без шкал",
                                 text_answers])

    def upgrade_results_table(self) -> None:
        """Переводит таблицу старого формата (без столбцов «Пол», «Возраст», «Письменные ответы») на новые.

        Старые строки сохраняются, значения раскладываются по названиям столбцов,
        для новых столбцов — пустые ячейки.
        """
        if not self.excel_path.exists():
            return
        with self.excel_path.open(encoding="utf-8-sig", newline="") as file:
            rows = list(csv.reader(file, delimiter=";"))
        if not rows or tuple(rows[0]) == CSV_HEADER:
            return
        old_header = rows[0]
        index = {name: position for position, name in enumerate(old_header)}
        upgraded = [list(CSV_HEADER)]
        for row in rows[1:]:
            upgraded.append([row[index[name]] if name in index and index[name] < len(row) else ""
                             for name in CSV_HEADER])
        with self.excel_path.open("w", encoding="utf-8-sig", newline="") as file:
            csv.writer(file, delimiter=";").writerows(upgraded)

    def read_results_table(self) -> tuple[list[str], list[list[str]]]:
        """Читает таблицу ответов для показа администратору: (заголовок, строки)."""
        self.upgrade_results_table()
        if not self.excel_path.exists():
            return list(CSV_HEADER), []
        with self.excel_path.open(encoding="utf-8-sig", newline="") as file:
            rows = list(csv.reader(file, delimiter=";"))
        if not rows:
            return list(CSV_HEADER), []
        return rows[0], rows[1:]
