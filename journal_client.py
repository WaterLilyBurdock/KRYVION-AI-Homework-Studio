from concurrent.futures import ThreadPoolExecutor, as_completed
import io
import mimetypes
import os
import re
from typing import Any
from urllib.parse import unquote
import zipfile
import requests


BASE_API = "https://msapi.top-academy.ru/api/v2"
DEFAULT_APP_KEY = "6a56a5df2667e65aab73ce76d1dd737f7d1faef9c52e8b8c55ac75f565d8e8a6"


class JournalError(Exception):
    """Ошибка взаимодействия с API Journal."""


class JournalClient:
    """Клиент для работы с journal.top-academy.ru через msapi.top-academy.ru/api/v2."""

    def __init__(self, app_key: str = DEFAULT_APP_KEY, timeout: int = 20):
        self.app_key = app_key or DEFAULT_APP_KEY
        self.timeout = timeout
        self.token: str | None = None
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Accept": "application/json, text/plain, */*",
                "Origin": "https://journal.top-academy.ru",
                "Referer": "https://journal.top-academy.ru/",
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            }
        )

    def login(self, username: str, password: str) -> dict[str, Any]:
        """Авторизация по логину и паролю с получением Bearer-токена."""
        payload = {
            "application_key": self.app_key,
            "id_city": None,
            "username": username.strip(),
            "password": password,
        }
        try:
            resp = self.session.post(f"{BASE_API}/auth/login", json=payload, timeout=self.timeout)
        except requests.RequestException as err:
            raise JournalError(f"Сетевая ошибка при входе: {err}") from err

        if resp.status_code != 200:
            raise JournalError(f"Ошибка входа ({resp.status_code}): {resp.text[:300]}")

        data = resp.json()
        token = data.get("access_token")
        if not token:
            raise JournalError(f"Токен не получен (возможно, неверный логин/пароль или требуется капча): {data}")

        self.token = token
        self.session.headers["Authorization"] = f"Bearer {token}"
        return data

    def get_user_info(self) -> dict[str, Any]:
        """Пытается получить профиль студента (имя, группа) из Journal API."""
        if not self.token:
            return {}
        try:
            resp = self.session.get(f"{BASE_API}/settings/user-info", timeout=10)
            if resp.status_code == 200:
                data = resp.json()
                return data if isinstance(data, dict) else {}
        except requests.RequestException:
            pass
        return {}

    def get_homeworks(self, status: int | None = None, page: int = 1) -> list[dict[str, Any]]:
        """
        Получает список домашних заданий.
        status (опционально): фильтр статуса на стороне MyStat (например, 3 — текущие/активные).
        """
        if not self.token:
            raise JournalError("Сначала выполните login().")

        params: dict[str, Any] = {"page": page}
        if status is not None:
            params["status"] = status

        try:
            resp = self.session.get(f"{BASE_API}/homework/operations/list", params=params, timeout=self.timeout)
        except requests.RequestException as err:
            raise JournalError(f"Ошибка получения списка ДЗ: {err}") from err

        if resp.status_code != 200:
            raise JournalError(f"API вернул {resp.status_code}: {resp.text[:300]}")

        raw = resp.json()
        if isinstance(raw, list):
            return raw
        if isinstance(raw, dict):
            for key in ("items", "data", "results"):
                if isinstance(raw.get(key), list):
                    return raw[key]
        return []

    def _fetch_single_page(self, sess: requests.Session, status_code: int, page: int) -> list[dict[str, Any]]:
        try:
            resp = sess.get(
                f"{BASE_API}/homework/operations/list",
                params={"status": status_code, "page": page},
                timeout=self.timeout,
            )
            if resp.status_code != 200:
                return []
            raw = resp.json()
            if isinstance(raw, list):
                return raw
            if isinstance(raw, dict):
                return next((raw[k] for k in ("items", "data", "results") if isinstance(raw.get(k), list)), [])
        except (requests.RequestException, ValueError):
            return []
        return []

    def _fetch_category_pages(self, status_code: int, label: str, max_pages: int = 200) -> list[dict[str, Any]]:
        """Загружает ВСЕ страницы одной категории батчами по 8 параллельных запросов."""
        sess = requests.Session()
        sess.headers.update(self.session.headers)
        collected: list[dict[str, Any]] = []
        seen: set[int] = set()

        first_items = self._fetch_single_page(sess, status_code, 1)
        if not first_items:
            return []
        for hw in first_items:
            hw_id = int(hw.get("id", 0))
            if hw_id not in seen:
                seen.add(hw_id)
                hw_copy = dict(hw)
                hw_copy["_category_code"] = status_code
                hw_copy["_category_label"] = label
                collected.append(hw_copy)

        batch_size = 8
        page = 2
        with ThreadPoolExecutor(max_workers=batch_size) as page_pool:
            while page <= max_pages:
                end_page = min(page + batch_size - 1, max_pages)
                pages_range = list(range(page, end_page + 1))
                results_map: dict[int, list[dict[str, Any]]] = {}
                futs = {page_pool.submit(self._fetch_single_page, sess, status_code, p): p for p in pages_range}
                for fut in as_completed(futs):
                    results_map[futs[fut]] = fut.result()

                stop = False
                for p in pages_range:
                    items = results_map.get(p, [])
                    if not items:
                        stop = True
                        break
                    added = 0
                    for hw in items:
                        hw_id = int(hw.get("id", 0))
                        if hw_id not in seen:
                            seen.add(hw_id)
                            hw_copy = dict(hw)
                            hw_copy["_category_code"] = status_code
                            hw_copy["_category_label"] = label
                            collected.append(hw_copy)
                            added += 1
                    if added == 0:
                        stop = True
                        break
                if stop:
                    break
                page = end_page + 1

        return collected

    def get_all_categorized_homeworks(self, max_pages: int = 200) -> list[dict[str, Any]]:
        """
        Параллельно загружает все 4 категории Journal:
        3 = Текущее, 2 = На проверке, 1 = Проверено, 0 = Просрочено.
        """
        if not self.token:
            raise JournalError("Сначала выполните login().")

        categories: list[tuple[int, str]] = [
            (3, "Текущее"),
            (2, "На проверке"),
            (1, "Проверено"),
            (0, "Просрочено"),
        ]
        by_id: dict[int, dict[str, Any]] = {}

        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(self._fetch_category_pages, code, lbl, max_pages) for code, lbl in categories]
            for fut in as_completed(futures):
                for hw in fut.result():
                    hw_id = int(hw.get("id", 0))
                    if hw_id not in by_id:
                        by_id[hw_id] = hw

        return list(by_id.values())

    def download_file(self, file_url: str, dest_dir: str, fallback_name: str = "homework_file") -> str | None:
        """Скачивает прикреплённый файл задания (поддерживает fs.top-academy.ru без расширения в URL)."""
        if not file_url or not file_url.strip():
            return None

        raw_url = file_url.strip()
        if raw_url.startswith("http://") or raw_url.startswith("https://"):
            candidates = [raw_url]
        else:
            rel = raw_url.lstrip("/")
            candidates = [
                f"https://msapi.top-academy.ru/{rel}",
                f"https://journal.top-academy.ru/{rel}",
            ]

        os.makedirs(dest_dir, exist_ok=True)
        ext_map = {
            "application/pdf": ".pdf",
            "application/zip": ".zip",
            "application/x-zip-compressed": ".zip",
            "application/x-rar-compressed": ".rar",
            "application/vnd.rar": ".rar",
            "application/x-7z-compressed": ".7z",
            "application/msword": ".doc",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
            "application/vnd.ms-excel": ".xls",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
            "application/vnd.ms-powerpoint": ".ppt",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
            "text/plain": ".txt",
            "text/html": ".html",
            "image/png": ".png",
            "image/jpeg": ".jpg",
        }

        for url in candidates:
            for use_session in (True, False):
                try:
                    resp = (
                        self.session.get(url, allow_redirects=True, timeout=self.timeout)
                        if use_session
                        else requests.get(
                            url,
                            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
                            allow_redirects=True,
                            timeout=self.timeout,
                        )
                    )
                    if resp.status_code != 200 or not resp.content:
                        continue

                    cd = resp.headers.get("Content-Disposition", "")
                    filename = ""
                    utf_m = re.search(r"filename\*\s*=\s*UTF-8''([^;]+)", cd, re.IGNORECASE)
                    plain_m = re.search(r'filename\s*=\s*"?([^";]+)"?', cd, re.IGNORECASE)
                    if utf_m:
                        filename = os.path.basename(unquote(utf_m.group(1).strip()))
                    elif plain_m:
                        filename = os.path.basename(unquote(plain_m.group(1).strip()))

                    if not filename:
                        url_base = os.path.basename(url.split("?")[0])
                        if "." in url_base:
                            filename = url_base
                        else:
                            ctype = resp.headers.get("Content-Type", "").split(";")[0].strip().lower()
                            ext = ext_map.get(ctype) or mimetypes.guess_extension(ctype) or ""
                            if not ext or ext == ".bin":
                                head = resp.content[:16]
                                if head.startswith(b"\x89PNG"):
                                    ext = ".png"
                                elif head.startswith(b"\xff\xd8\xff"):
                                    ext = ".jpg"
                                elif head.startswith(b"GIF8"):
                                    ext = ".gif"
                                elif head.startswith(b"RIFF") and b"WEBP" in head:
                                    ext = ".webp"
                                elif head.startswith(b"%PDF"):
                                    ext = ".pdf"
                                elif head.startswith(b"PK\x03\x04"):
                                    ext = ".zip"
                                    try:
                                        with zipfile.ZipFile(io.BytesIO(resp.content), "r") as zf:
                                            if "word/document.xml" in zf.namelist():
                                                ext = ".docx"
                                    except Exception:
                                        pass
                                else:
                                    ext = ".bin"
                            filename = f"{fallback_name}{ext}"

                    dest_path = os.path.join(dest_dir, filename)
                    with open(dest_path, "wb") as f:
                        f.write(resp.content)
                    return dest_path
                except requests.RequestException:
                    continue
        return None

    def submit_homework(self, homework_id: int, answer_text: str, file_path: str | None = None) -> dict[str, Any]:
        """Отправляет выполненное ДЗ (текст ответа и/или файл) на проверку."""
        if not self.token:
            raise JournalError("Сначала выполните login().")

        url = f"{BASE_API}/homework/operations/create"
        try:
            if file_path and os.path.isfile(file_path):
                with open(file_path, "rb") as f:
                    files = {"file": (os.path.basename(file_path), f)}
                    data = {"id": str(homework_id), "answer_text": answer_text}
                    resp = self.session.post(url, data=data, files=files, timeout=self.timeout)
            else:
                payload = {"id": homework_id, "answer_text": answer_text}
                resp = self.session.post(url, json=payload, timeout=self.timeout)
        except requests.RequestException as err:
            raise JournalError(f"Ошибка отправки ДЗ: {err}") from err

        if resp.status_code not in (200, 201):
            raise JournalError(f"Не удалось загрузить ДЗ ({resp.status_code}): {resp.text[:300]}")

        try:
            return resp.json()
        except ValueError:
            return {"status": "ok", "raw": resp.text}
