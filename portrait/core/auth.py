"""Управление ролями (администратор и пользователь) и авторизацией.

Модуль использует только стандартную библиотеку Python 3.11+ и обеспечивает
единую логику входа и хранения данных для консольной программы и веб-сайта.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime
import hashlib
import hmac
import json
from pathlib import Path

from portrait.core.collector import STATUS_TITLES
from portrait.core.models import Portrait, Status

MAX_PASSWORD_LENGTH = 12
DEFAULT_ADMIN_LOGIN = "admin"
DEFAULT_ADMIN_PASSWORD = "admin"

# Столбцы общей таблицы ответов для Excel
CSV_HEADER = ("Дата и время", "Логин пользователя", "ФИО", "Группа", "ID методики",
              "Название методики", "Статус", "Баллы по шкалам")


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


def hash_password(password: str) -> str:
    """Возвращает SHA-256 хеш пароля."""
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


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

    def create_user(self, login: str, password: str) -> UserAccount:
        """Создаёт нового обычного пользователя (вызывается администратором)."""
        clean_login = login.strip()
        if not clean_login:
            raise AuthError("Логин не может быть пустым.")
        if clean_login in self._users:
            raise AuthError(f"Пользователь с логином «{clean_login}» уже существует.")
        validate_password(password)

        account = UserAccount(
            login=clean_login,
            password_hash=hash_password(password),
            role="user",
            password=password,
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

    def save_user_result(self, user_login: str, portrait: Portrait,
                         full_name: str = "", group: str = "") -> Path:
        """Сохраняет результат прохождения в JSON и дописывает строки в общую таблицу для Excel.

        full_name, group — ФИО и группа из анкеты пользователя (на сайте и в консоли).
        В JSON это блок "user" рядом с полями «Портрета личности».
        """
        self.results_dir.mkdir(parents=True, exist_ok=True)
        now = datetime.now()
        json_path = self.results_dir / f"{user_login}_{now.strftime('%Y%m%d_%H%M%S')}.json"
        data = portrait.to_dict()
        data["user"] = {"login": user_login, "full_name": full_name, "group": group}
        json_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        self._append_to_csv_summary(user_login, full_name, group, now.strftime("%Y-%m-%d %H:%M:%S"), portrait)
        return json_path

    def _append_to_csv_summary(self, user_login: str, full_name: str, group: str,
                               timestamp: str, portrait: Portrait) -> None:
        """Дописывает по строке на каждую пройденную методику в CSV (разделитель «;», открывается в Excel)."""
        csv_path = self.excel_path
        file_exists = csv_path.exists()
        passed = [result for result in portrait.results if result.status != Status.NO_DATA]

        with csv_path.open("a", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file, delimiter=";")
            if not file_exists:
                writer.writerow(CSV_HEADER)
            for result in passed:
                scores_text = ", ".join(f"{score.scale}: {score.raw}" for score in result.scores)
                writer.writerow([timestamp, user_login, full_name, group, result.method_id,
                                 result.method_name, STATUS_TITLES[result.status], scores_text or "без шкал"])

    def read_results_table(self) -> tuple[list[str], list[list[str]]]:
        """Читает таблицу ответов для показа администратору: (заголовок, строки)."""
        if not self.excel_path.exists():
            return list(CSV_HEADER), []
        with self.excel_path.open(encoding="utf-8-sig", newline="") as file:
            rows = list(csv.reader(file, delimiter=";"))
        if not rows:
            return list(CSV_HEADER), []
        return rows[0], rows[1:]
