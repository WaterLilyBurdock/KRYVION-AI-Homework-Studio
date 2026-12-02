import json
import os
import re
import secrets
import shutil
import sqlite3
import zipfile
from datetime import datetime
from typing import Any

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request, send_file, session, has_request_context

from ai_solver import extract_attachment_content, is_image_file, read_attachment_preview, solve_homework_with_ai
from journal_client import DEFAULT_APP_KEY, JournalClient, JournalError
from report_generator import TYCHININ_DEMO_TASKS, build_practich_docx, parse_solution_into_tasks, validate_code_syntax

load_dotenv()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "journal_app.db")
USER_DBS_DIR = os.path.join(BASE_DIR, "user_dbs")
DOWNLOADS_DIR = os.path.join(BASE_DIR, "downloads")
SOLUTIONS_DIR = os.path.join(BASE_DIR, "solutions")
_INITIALIZED_DBS: set[str] = set()

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY") or secrets.token_hex(32)


DEMO_HOMEWORKS: list[dict[str, Any]] = [
    {
        "id": 10430,
        "name_spec": "Основы программирования на языке С++",
        "theme": "Практическая работа №1. Ветвления, switch, enum и math.h",
        "comment": (
            "Вариант: Тычинин Владислав\n"
            "1. Сумма в рублях и код валюты (1 — USD, 2 — EUR, 3 — CNY). Курсы заданы константами. Вывести результат. Пример: 9250 1 → 100 $\n"
            "2. Номер дня (1–7). Используя enum, вывести название дня недели. Пример: 3 → Wednesday\n"
            "3. Вводятся два катета. Вывести гипотенузу (используйте math.h). Пример: 3 4 → 5"
        ),
        "completion_time": "2026-12-07",
        "status": 3,
        "_category_code": 3,
        "file_path": "",
    },
    {
        "id": 10421,
        "name_spec": "Python и ООП",
        "theme": "Паттерны проектирования: Фабрика и Наблюдатель",
        "comment": "Реализуйте систему уведомлений о заказах с использованием паттерна Observer на Python 3.11+ и приложите краткие unit-тесты.",
        "completion_time": "2026-12-06",
        "status": 3,
        "_category_code": 3,
        "file_path": "",
    },
    {
        "id": 10422,
        "name_spec": "Базы данных и SQL",
        "theme": "Оконные функции и агрегация выручки",
        "comment": "Напишите SQL-запрос с использованием RANK() OVER (PARTITION BY category ORDER BY revenue DESC) для отчёта по топ-3 товарам в каждой категории.",
        "completion_time": "2026-12-08",
        "status": 2,
        "_category_code": 2,
        "file_path": "",
    },
    {
        "id": 10423,
        "name_spec": "Веб-разработка на Flask",
        "theme": "REST API с валидацией и SQLite",
        "comment": "Создайте мини-API для трекера задач: эндпоинты GET/POST/DELETE, обработка ошибок 400/404 и сохранение в SQLite.",
        "completion_time": "2026-11-25",
        "status": 0,
        "_category_code": 0,
        "file_path": "",
    },
    {
        "id": 10415,
        "name_spec": "Алгоритмы и структуры данных",
        "theme": "Поиск кратчайшего пути (Дейкстра)",
        "comment": "Реализуйте алгоритм Дейкстры через heapq для взвешенного графа и выведите восстановленный путь.",
        "completion_time": "2026-12-01",
        "status": 1,
        "_category_code": 1,
        "mark": 12,
        "comment_teach": "Отличная реализация, аккуратный код.",
        "file_path": "",
    },
]


def _get_user_db_path(username: str | None = None) -> str:
    """Возвращает отдельный SQLite-файл для каждого пользователя (user_dbs/<user>.db)."""
    target_user = username
    if not target_user and has_request_context():
        target_user = session.get("username")
    if target_user:
        clean = "".join(c for c in str(target_user) if c.isalnum() or c in ("-", "_")) or "guest"
        os.makedirs(USER_DBS_DIR, exist_ok=True)
        return os.path.join(USER_DBS_DIR, f"{clean}.db")
    return DB_PATH


def _ensure_db_schema(db_path: str) -> None:
    if db_path in _INITIALIZED_DBS:
        return
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS user_ai_settings (
                username TEXT PRIMARY KEY,
                base_url TEXT NOT NULL,
                model TEXT NOT NULL,
                api_key TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS hw_drafts (
                username TEXT NOT NULL,
                hw_id INTEGER NOT NULL,
                subject TEXT NOT NULL DEFAULT '',
                theme TEXT NOT NULL DEFAULT '',
                solution_text TEXT NOT NULL DEFAULT '',
                filename TEXT NOT NULL DEFAULT 'solution.txt',
                submitted INTEGER NOT NULL DEFAULT 0,
                submitted_at TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL,
                PRIMARY KEY (username, hw_id)
            );

            CREATE TABLE IF NOT EXISTS activity_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL,
                hw_id INTEGER,
                action TEXT NOT NULL,
                details TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS hw_cache (
                username TEXT NOT NULL,
                hw_id INTEGER NOT NULL,
                subject TEXT NOT NULL DEFAULT '',
                theme TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                deadline TEXT NOT NULL DEFAULT '',
                file_url TEXT NOT NULL DEFAULT '',
                status_label TEXT NOT NULL DEFAULT '',
                raw_json TEXT NOT NULL DEFAULT '',
                local_file TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (username, hw_id)
            );
            """
        )
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(hw_cache)").fetchall()]
        if "raw_json" not in cols:
            conn.execute("ALTER TABLE hw_cache ADD COLUMN raw_json TEXT NOT NULL DEFAULT ''")
        if "local_file" not in cols:
            conn.execute("ALTER TABLE hw_cache ADD COLUMN local_file TEXT NOT NULL DEFAULT ''")
        conn.commit()
        _INITIALIZED_DBS.add(db_path)
    finally:
        conn.close()


def _db(username: str | None = None) -> sqlite3.Connection:
    db_path = _get_user_db_path(username)
    _ensure_db_schema(db_path)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    os.makedirs(USER_DBS_DIR, exist_ok=True)
    os.makedirs(DOWNLOADS_DIR, exist_ok=True)
    os.makedirs(SOLUTIONS_DIR, exist_ok=True)
    _ensure_db_schema(DB_PATH)


init_db()


def _safe_user_dir(base: str, username: str) -> str:
    clean = "".join(c for c in username if c.isalnum() or c in ("-", "_")) or "guest"
    path = os.path.join(base, clean)
    os.makedirs(path, exist_ok=True)
    return path


def _extract_field(hw: dict[str, Any], *keys: str, default: str = "") -> str:
    for k in keys:
        val = hw.get(k)
        if val is not None and str(val).strip():
            return str(val).strip()
    return default


def _extract_file_url(hw: dict[str, Any], stud: dict[str, Any]) -> str:
    url = _extract_field(
        hw, "file_path", "homework_file", "file", "common_file", "stud_file_path"
    ) or _extract_field(stud, "file_path", "homework_file", "stud_file_path")
    if url:
        return url
    for container in (hw, stud):
        files = container.get("files")
        if isinstance(files, list) and files:
            first = files[0]
            if isinstance(first, str) and first.strip():
                return first.strip()
            if isinstance(first, dict):
                nested = _extract_field(first, "file_path", "url", "path", "link")
                if nested:
                    return nested
    return ""


def _normalize_homework(hw: dict[str, Any], draft: sqlite3.Row | None) -> dict[str, Any]:
    hw_id = int(hw.get("id", 0))
    stud = hw.get("homework_stud") if isinstance(hw.get("homework_stud"), dict) else {}
    cat_code = hw.get("_category_code", hw.get("status"))
    mark = hw.get("mark") if hw.get("mark") not in (None, "") else stud.get("mark")
    if mark == "":
        mark = None

    teacher_comment = _extract_field(hw, "comment_teach", "teacher_comment") or _extract_field(
        stud, "comment_teach", "teacher_comment"
    )
    deadline = _extract_field(hw, "completion_time", "dead_line", "date", default="—")

    # Определяем точный статус из 4 категорий Journal: приоритет у реального статуса Journal!
    if cat_code in (1, "1") or mark is not None:
        status_label = "Проверено"
        status_badge = "success"
    elif cat_code in (2, "2") or stud:
        status_label = "На проверке"
        status_badge = "info"
    elif cat_code in (0, "0", 5, "5"):
        status_label = "Просрочено"
        status_badge = "danger"
    elif cat_code in (3, "3"):
        status_label = "Текущее"
        status_badge = "primary"
    elif draft and draft["submitted"]:
        status_label = "На проверке"
        status_badge = "info"
    else:
        status_label = "Текущее"
        status_badge = "primary"

    file_url = _extract_file_url(hw, stud)
    cover_image = _extract_field(hw, "cover_image")

    return {
        "id": hw_id,
        "subject": _extract_field(hw, "name_spec", "subject", "spec_name", default="Предмет"),
        "theme": _extract_field(hw, "theme", "title", default="Домашнее задание"),
        "description": _extract_field(hw, "comment", "description", "homework_text", default="Описание отсутствует."),
        "deadline": deadline,
        "file_url": file_url,
        "cover_image": cover_image,
        "mark": mark,
        "teacher_comment": teacher_comment,
        "status_code": cat_code,
        "status_label": status_label,
        "status_badge": status_badge,
        "has_draft": bool(draft and draft["solution_text"].strip()),
        "draft_solution": draft["solution_text"] if draft else "",
        "draft_filename": draft["filename"] if draft else f"hw_{hw_id}.txt",
        "submitted_local": bool(draft["submitted"]) if draft else False,
        "submitted_at": draft["submitted_at"] if draft else "",
    }


def _get_ai_config(username: str) -> dict[str, str]:
    load_dotenv(override=True)
    default_url = os.getenv(
        "AI_BASE_URL",
        "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
    ).strip()
    default_model = os.getenv("AI_MODEL", "gemini-2.5-flash-lite").strip()
    default_key = os.getenv("AI_API_KEY", "").strip()
    with _db() as conn:
        row = conn.execute("SELECT * FROM user_ai_settings WHERE username = ?", (username,)).fetchone()
    if row:
        b_url = row["base_url"] or default_url
        mdl = row["model"] or default_model
        key = (row["api_key"] or "").strip() or default_key
        if key.startswith("AIza") and "generativelanguage.googleapis.com" not in b_url:
            b_url = default_url
            mdl = default_model
        if "generativelanguage.googleapis.com" in b_url and mdl == "gemini-2.5-flash":
            mdl = "gemini-2.5-flash-lite"
        return {"base_url": b_url, "model": mdl, "api_key": key}
    return {"base_url": default_url, "model": default_model, "api_key": default_key}


def _log_action(username: str, hw_id: int | None, action: str, details: str) -> None:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _db() as conn:
        conn.execute(
            "INSERT INTO activity_log (username, hw_id, action, details, created_at) VALUES (?, ?, ?, ?, ?)",
            (username, hw_id, action, details, now),
        )


def _get_client_from_session() -> tuple[JournalClient | None, bool, str]:
    username = session.get("username", "")
    is_demo = bool(session.get("demo_mode", False))
    token = session.get("journal_token")
    if not username:
        return None, False, ""
    if is_demo:
        return None, True, username
    if not token:
        return None, False, ""
    client = JournalClient(app_key=os.getenv("JOURNAL_APP_KEY", DEFAULT_APP_KEY))
    client.token = token
    client.session.headers["Authorization"] = f"Bearer {token}"
    return client, False, username


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/me", methods=["GET"])
def api_me():
    client, is_demo, username = _get_client_from_session()
    if not username:
        return jsonify({"authenticated": False})
    ai_cfg = _get_ai_config(username)
    return jsonify(
        {
            "authenticated": True,
            "username": username,
            "full_name": session.get("full_name", username),
            "group_name": session.get("group_name", ""),
            "demo_mode": is_demo,
            "ai": {
                "base_url": ai_cfg["base_url"],
                "model": ai_cfg["model"],
                "has_api_key": bool(ai_cfg["api_key"].strip()),
            },
        }
    )


@app.route("/api/login", methods=["POST"])
def api_login():
    data = request.get_json(silent=True) or {}
    if data.get("demo"):
        session.clear()
        session["username"] = "demo_student"
        session["full_name"] = "Демо Студент"
        session["group_name"] = "П-22 (Демо)"
        session["demo_mode"] = True
        _log_action("demo_student", None, "Вход", "Активирован демонстрационный режим")
        return jsonify({"ok": True, "demo_mode": True, "username": "demo_student"})

    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    if not username or not password:
        return jsonify({"ok": False, "error": "Введите логин и пароль Journal."}), 400

    client = JournalClient(app_key=os.getenv("JOURNAL_APP_KEY", DEFAULT_APP_KEY))
    try:
        login_res = client.login(username, password)
        info = client.get_user_info()
    except JournalError as err:
        return jsonify({"ok": False, "error": str(err)}), 401

    full_name = (
        info.get("full_name")
        or info.get("fio")
        or login_res.get("user_data", {}).get("fio")
        or username
    )
    group_name = info.get("group_name") or info.get("group") or ""

    session.clear()
    session["username"] = username
    session["full_name"] = str(full_name)
    session["group_name"] = str(group_name)
    session["journal_token"] = client.token
    session["demo_mode"] = False
    _log_action(username, None, "Вход", "Успешная авторизация в Journal API")
    return jsonify({"ok": True, "demo_mode": False, "username": username, "full_name": full_name})


@app.route("/api/logout", methods=["POST"])
def api_logout():
    session.clear()
    return jsonify({"ok": True})


@app.route("/api/settings/ai", methods=["POST"])
def api_save_ai_settings():
    _, _, username = _get_client_from_session()
    if not username:
        return jsonify({"ok": False, "error": "Требуется авторизация"}), 401

    data = request.get_json(silent=True) or {}
    current = _get_ai_config(username)
    base_url = (data.get("base_url") or current["base_url"]).strip()
    model = (data.get("model") or current["model"]).strip()
    new_key = (data.get("api_key") or "").strip()
    api_key = new_key if new_key else current["api_key"]
    if data.get("clear_key"):
        api_key = ""
    if api_key.startswith("AIza"):
        base_url = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
        if not model or model in ("openai", "qwen2.5:7b", "gemini-2.5-flash"):
            model = "gemini-2.5-flash-lite"

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _db() as conn:
        conn.execute(
            """
            INSERT INTO user_ai_settings (username, base_url, model, api_key, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(username) DO UPDATE SET
                base_url = excluded.base_url,
                model = excluded.model,
                api_key = excluded.api_key,
                updated_at = excluded.updated_at
            """,
            (username, base_url, model, api_key, now),
        )
    _log_action(username, None, "Настройки AI", f"Модель: {model}")
    return jsonify({"ok": True, "base_url": base_url, "model": model, "has_api_key": bool(api_key)})


@app.route("/api/homeworks", methods=["GET"])
def api_homeworks():
    client, is_demo, username = _get_client_from_session()
    if not username:
        return jsonify({"ok": False, "error": "Требуется авторизация"}), 401

    status_raw = request.args.get("status", "").strip()
    status_filter = int(status_raw) if status_raw.isdigit() else None
    force_refresh = request.args.get("force", "0") == "1"

    with _db() as conn:
        draft_rows = conn.execute("SELECT * FROM hw_drafts WHERE username = ?", (username,)).fetchall()
        drafts_map = {int(r["hw_id"]): r for r in draft_rows}

        if not is_demo and not force_refresh and status_filter is None:
            cached_rows = conn.execute(
                "SELECT raw_json FROM hw_cache WHERE username = ? AND raw_json != ''",
                (username,),
            ).fetchall()
            if cached_rows:
                raw_cached = [json.loads(r["raw_json"]) for r in cached_rows]
                items = [_normalize_homework(hw, drafts_map.get(int(hw.get("id", 0)))) for hw in raw_cached]
                return jsonify({"ok": True, "items": items, "cached": True})

    if is_demo:
        raw_list = [h for h in DEMO_HOMEWORKS if status_filter is None or h.get("_category_code", h.get("status")) == status_filter]
    else:
        assert client is not None
        try:
            if status_filter is None:
                raw_list = client.get_all_categorized_homeworks(max_pages=200)
            else:
                raw_list = client._fetch_category_pages(status_filter, "", max_pages=200)
        except JournalError as err:
            return jsonify({"ok": False, "error": str(err)}), 502

    with _db() as conn:
        if not is_demo and status_filter is None:
            conn.execute("DELETE FROM hw_cache WHERE username = ?", (username,))

        items = [_normalize_homework(hw, drafts_map.get(int(hw.get("id", 0)))) for hw in raw_list]
        for hw_raw, item in zip(raw_list, items):
            if not is_demo and item["status_label"] in ("Текущее", "Просрочено"):
                conn.execute(
                    "UPDATE hw_drafts SET submitted = 0, submitted_at = '' WHERE username = ? AND hw_id = ? AND submitted = 1",
                    (username, item["id"]),
                )
            conn.execute(
                """
                INSERT INTO hw_cache (username, hw_id, subject, theme, description, deadline, file_url, status_label, raw_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(username, hw_id) DO UPDATE SET
                    subject = excluded.subject,
                    theme = excluded.theme,
                    description = excluded.description,
                    deadline = excluded.deadline,
                    file_url = excluded.file_url,
                    status_label = excluded.status_label,
                    raw_json = excluded.raw_json
                """,
                (
                    username,
                    item["id"],
                    item["subject"],
                    item["theme"],
                    item["description"],
                    item["deadline"],
                    item["file_url"],
                    item["status_label"],
                    json.dumps(hw_raw, ensure_ascii=False),
                ),
            )

    return jsonify({"ok": True, "items": items, "cached": False})


def _get_or_download_task_file(client: JournalClient, username: str, hw_id: int, file_url: str) -> str | None:
    """Возвращает локально закэшированный файл задания или скачивает его один раз с Journal."""
    with _db() as conn:
        row = conn.execute(
            "SELECT local_file, file_url FROM hw_cache WHERE username = ? AND hw_id = ?",
            (username, hw_id),
        ).fetchone()
    if row and row["local_file"] and os.path.isfile(row["local_file"]) and (not file_url or row["file_url"] == file_url):
        return row["local_file"]

    dest_dir = _safe_user_dir(DOWNLOADS_DIR, username)
    downloaded_path = client.download_file(file_url, dest_dir, fallback_name=f"homework_{hw_id}")
    if downloaded_path and os.path.isfile(downloaded_path):
        with _db() as conn:
            conn.execute(
                "UPDATE hw_cache SET local_file = ? WHERE username = ? AND hw_id = ?",
                (downloaded_path, username, hw_id),
            )
        return downloaded_path
    return None


@app.route("/api/homeworks/<int:hw_id>/download-task", methods=["GET"])
def api_download_task(hw_id: int):
    """Скачивает прикреплённый файл ДЗ из Journal или формирует текстовый файл с условием."""
    client, is_demo, username = _get_client_from_session()
    if not username:
        return jsonify({"ok": False, "error": "Требуется авторизация"}), 401

    with _db() as conn:
        row = conn.execute(
            "SELECT * FROM hw_cache WHERE username = ? AND hw_id = ?",
            (username, hw_id),
        ).fetchone()

    if not row:
        return jsonify({"ok": False, "error": "Задание не найдено в кэше. Обновите список ДЗ."}), 404

    file_url = (row["file_url"] or "").strip()
    dest_dir = _safe_user_dir(DOWNLOADS_DIR, username)

    if not is_demo and client and file_url:
        downloaded_path = _get_or_download_task_file(client, username, hw_id, file_url)
        if downloaded_path and os.path.isfile(downloaded_path):
            _log_action(username, hw_id, "Скачивание ДЗ", os.path.basename(downloaded_path))
            return send_file(downloaded_path, as_attachment=True, download_name=os.path.basename(downloaded_path))
        return jsonify({"ok": False, "error": f"Не удалось скачать файл с Journal ({file_url})"}), 502

    # Если у задания нет вложения — отдаём оформленный текстовый файл с условием
    task_filename = f"homework_{hw_id}.txt"
    task_path = os.path.join(dest_dir, task_filename)
    content = (
        f"Домашнее задание #{hw_id}\n"
        f"Предмет: {row['subject']}\n"
        f"Тема: {row['theme']}\n"
        f"Статус: {row['status_label']}\n"
        f"Срок сдачи: {row['deadline']}\n"
        + ("=" * 50)
        + f"\n\n{row['description']}\n"
    )
    with open(task_path, "w", encoding="utf-8") as f:
        f.write(content)
    _log_action(username, hw_id, "Скачивание ДЗ", task_filename)
    return send_file(task_path, as_attachment=True, download_name=task_filename)


@app.route("/api/homeworks/<int:hw_id>/download", methods=["POST"])
def api_download_attachment(hw_id: int):
    client, is_demo, username = _get_client_from_session()
    if not username:
        return jsonify({"ok": False, "error": "Требуется авторизация"}), 401

    data = request.get_json(silent=True) or {}
    file_url = (data.get("file_url") or "").strip()
    if is_demo or not file_url:
        return jsonify({"ok": True, "downloaded": False, "preview": "", "filename": ""})

    assert client is not None
    path = _get_or_download_task_file(client, username, hw_id, file_url)
    if not path:
        return jsonify({"ok": False, "error": "Не удалось скачать прикреплённый файл"}), 400

    preview, imgs = extract_attachment_content(path)
    return jsonify(
        {
            "ok": True,
            "downloaded": True,
            "filename": os.path.basename(path),
            "preview": preview,
            "images_count": len(imgs),
        }
    )


@app.route("/api/homeworks/<int:hw_id>/solve", methods=["POST"])
def api_solve_homework(hw_id: int):
    client, is_demo, username = _get_client_from_session()
    if not username:
        return jsonify({"ok": False, "error": "Требуется авторизация"}), 401

    if request.content_type and "multipart/form-data" in request.content_type:
        data = request.form
        uploaded_images = request.files.getlist("images")
    else:
        data = request.get_json(silent=True) or {}
        uploaded_images = []

    subject = (data.get("subject") or "Предмет").strip()
    theme = (data.get("theme") or "Домашнее задание").strip()
    description = (data.get("description") or theme).strip()
    file_url = (data.get("file_url") or "").strip()
    cover_image = (data.get("cover_image") or "").strip()
    mode = (data.get("mode") or "standard").strip()
    extra_instructions = (data.get("extra_instructions") or "").strip()
    filename = (data.get("filename") or f"hw_{hw_id}.txt").strip()

    attachment_parts: list[str] = []
    image_paths: list[str] = []
    dest_dir = _safe_user_dir(DOWNLOADS_DIR, username)

    for idx, up_file in enumerate(uploaded_images):
        if up_file and up_file.filename:
            up_path = os.path.join(dest_dir, f"hw_{hw_id}_upload_{idx}_{os.path.basename(up_file.filename)}")
            up_file.save(up_path)
            if is_image_file(up_path):
                image_paths.append(up_path)
            else:
                txt, imgs = extract_attachment_content(up_path)
                if txt:
                    attachment_parts.append(f"[Загруженный файл {os.path.basename(up_path)}]\n{txt}")
                image_paths.extend(imgs)

    if not is_demo and client:
        if file_url:
            att_path = _get_or_download_task_file(client, username, hw_id, file_url)
            if att_path:
                txt, imgs = extract_attachment_content(att_path)
                if txt:
                    attachment_parts.append(f"[Файл задания {os.path.basename(att_path)}]\n{txt}")
                image_paths.extend(imgs)
        if cover_image and cover_image != file_url:
            cov_path = client.download_file(cover_image, dest_dir, fallback_name=f"homework_{hw_id}_cover")
            if cov_path and is_image_file(cov_path):
                image_paths.append(cov_path)

    attachment_text = "\n\n".join(attachment_parts)

    ai_cfg = _get_ai_config(username)
    try:
        solution = solve_homework_with_ai(
            subject=subject,
            theme=theme,
            description=description,
            attachment_text=attachment_text,
            base_url=ai_cfg["base_url"],
            model=ai_cfg["model"],
            api_key=ai_cfg["api_key"],
            mode=mode,
            extra_instructions=extra_instructions,
            image_paths=image_paths,
        )
        # Автопроверка сгенерированного кода и 1 попытка самоисправления при ошибке
        code_blocks = list(re.finditer(r"```([A-Za-z0-9_+-]*)\n([\s\S]*?)```", solution))
        syntax_errors: list[str] = []
        for idx_cb, m_cb in enumerate(code_blocks, start=1):
            lang_cb = (m_cb.group(1) or "cpp").lower()
            ext_cb = "py" if "py" in lang_cb else ("cpp" if any(k in lang_cb for k in ("c", "cpp", "c++")) else "")
            if ext_cb:
                err_msg = validate_code_syntax(m_cb.group(2), ext_cb)
                if err_msg:
                    syntax_errors.append(f"Блок {idx_cb}: {err_msg}")
        if syntax_errors:
            fix_prompt = (
                f"Исправь найденные ошибки в предыдущем решении ({'; '.join(syntax_errors)}) "
                "и верни полностью исправленное решение без лишних комментариев:\n\n"
                f"{solution}"
            )
            solution = solve_homework_with_ai(
                subject=subject,
                theme=theme,
                description=fix_prompt,
                attachment_text="",
                base_url=ai_cfg["base_url"],
                model=ai_cfg["model"],
                api_key=ai_cfg["api_key"],
                mode=mode,
            )
    except Exception as err:
        return jsonify({"ok": False, "error": str(err)}), 400

    sol_dir = _safe_user_dir(SOLUTIONS_DIR, username)
    sol_path = os.path.join(sol_dir, os.path.basename(filename))
    with open(sol_path, "w", encoding="utf-8") as f:
        f.write(solution)

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _db() as conn:
        conn.execute(
            """
            INSERT INTO hw_drafts (username, hw_id, subject, theme, solution_text, filename, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(username, hw_id) DO UPDATE SET
                subject = excluded.subject,
                theme = excluded.theme,
                solution_text = excluded.solution_text,
                filename = excluded.filename,
                updated_at = excluded.updated_at
            """,
            (username, hw_id, subject, theme, solution, os.path.basename(filename), now),
        )
    _log_action(username, hw_id, "AI-решение", f"{subject}: {theme} ({mode})")
    return jsonify({"ok": True, "solution": solution, "filename": os.path.basename(filename)})


@app.route("/api/homeworks/<int:hw_id>/save-draft", methods=["POST"])
def api_save_draft(hw_id: int):
    _, _, username = _get_client_from_session()
    if not username:
        return jsonify({"ok": False, "error": "Требуется авторизация"}), 401

    data = request.get_json(silent=True) or {}
    solution = data.get("solution") or ""
    filename = os.path.basename((data.get("filename") or f"hw_{hw_id}.txt").strip()) or f"hw_{hw_id}.txt"
    subject = (data.get("subject") or "").strip()
    theme = (data.get("theme") or "").strip()

    sol_dir = _safe_user_dir(SOLUTIONS_DIR, username)
    with open(os.path.join(sol_dir, filename), "w", encoding="utf-8") as f:
        f.write(solution)

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _db() as conn:
        conn.execute(
            """
            INSERT INTO hw_drafts (username, hw_id, subject, theme, solution_text, filename, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(username, hw_id) DO UPDATE SET
                solution_text = excluded.solution_text,
                filename = excluded.filename,
                updated_at = excluded.updated_at
            """,
            (username, hw_id, subject, theme, solution, filename, now),
        )
    return jsonify({"ok": True, "filename": filename})


@app.route("/api/homeworks/<int:hw_id>/draft", methods=["DELETE"])
def api_delete_draft(hw_id: int):
    _, _, username = _get_client_from_session()
    if not username:
        return jsonify({"ok": False, "error": "Требуется авторизация"}), 401

    with _db() as conn:
        row = conn.execute(
            "SELECT filename FROM hw_drafts WHERE username = ? AND hw_id = ?",
            (username, hw_id),
        ).fetchone()
        conn.execute(
            "DELETE FROM hw_drafts WHERE username = ? AND hw_id = ?",
            (username, hw_id),
        )
        conn.execute(
            "DELETE FROM activity_log WHERE username = ? AND hw_id = ?",
            (username, hw_id),
        )
        conn.execute(
            "DELETE FROM hw_cache WHERE username = ? AND hw_id = ?",
            (username, hw_id),
        )

    sol_dir = _safe_user_dir(SOLUTIONS_DIR, username)
    if row and row["filename"]:
        sol_path = os.path.join(sol_dir, os.path.basename(row["filename"]))
        if os.path.isfile(sol_path):
            try:
                os.remove(sol_path)
            except OSError:
                pass

    # Удаляем все сгенерированные файлы и папки для этой домашки
    hw_marker = str(hw_id)
    for entry in os.listdir(sol_dir):
        if hw_marker in entry and (
            entry.startswith(("assets_", "practich_", "hw_", "upload_"))
        ):
            target = os.path.join(sol_dir, entry)
            try:
                if os.path.isdir(target):
                    shutil.rmtree(target, ignore_errors=True)
                elif os.path.isfile(target):
                    os.remove(target)
            except OSError:
                pass

    return jsonify({"ok": True})


@app.route("/api/homeworks/<int:hw_id>/generate-docx", methods=["POST"])
def api_generate_docx(hw_id: int):
    """Генерирует отчёт .docx по стандарту Practich2 со скриншотами кода, вывода и блок-схемами."""
    client, is_demo, username = _get_client_from_session()
    if not username:
        return jsonify({"ok": False, "error": "Требуется авторизация"}), 401

    data = request.get_json(silent=True) or {}
    subject = (data.get("subject") or "Основы программирования на языке С++").strip()
    theme = (data.get("theme") or "Практическая работа").strip()
    description = (data.get("description") or theme).strip()
    student_name = (data.get("student_name") or "Тычинин В.А.").strip()
    work_number = (data.get("work_number") or "1").strip()
    file_url = (data.get("file_url") or "").strip()
    solution_text = (data.get("solution_text") or "").strip()

    if not solution_text:
        with _db() as conn:
            drow = conn.execute(
                "SELECT solution_text FROM hw_drafts WHERE username = ? AND hw_id = ?",
                (username, hw_id),
            ).fetchone()
            if drow and drow["solution_text"]:
                solution_text = drow["solution_text"].strip()

    clean_theme = re.sub(r'^Тема[\s:№"\'«»]*', "", theme, flags=re.IGNORECASE).strip(' «»"')
    tasks_list: list[dict[str, Any]] = []
    goal = f"Выполнить практические задания по теме «{clean_theme}» ({subject})."
    conclusion = f"Задания по теме «{clean_theme}» выполнены и оформлены в соответствии с требованиями."

    if hw_id == 10430 and not solution_text:
        tasks_list = TYCHININ_DEMO_TASKS
        goal = "Освоить использование констант, оператора switch, перечислений enum и библиотеки math.h в C++."
        conclusion = "Освоено использование оператора switch, enum, констант и математических функций math.h в C++."
    else:
        if not solution_text:
            attachment_text = ""
            image_paths: list[str] = []
            if not is_demo and client and file_url:
                att_path = _get_or_download_task_file(client, username, hw_id, file_url)
                if att_path:
                    attachment_text, image_paths = extract_attachment_content(att_path)

            ai_cfg = _get_ai_config(username)
            solution_text = solve_homework_with_ai(
                subject=subject,
                theme=theme,
                description=description,
                attachment_text=attachment_text,
                base_url=ai_cfg["base_url"],
                model=ai_cfg["model"],
                api_key=ai_cfg["api_key"],
                mode="standard",
                image_paths=image_paths,
            )

        tasks_list = parse_solution_into_tasks(solution_text, theme, description)

    sol_dir = _safe_user_dir(SOLUTIONS_DIR, username)
    assets_dir = os.path.join(sol_dir, f"assets_{hw_id}")
    if os.path.isdir(assets_dir):
        shutil.rmtree(assets_dir, ignore_errors=True)
    os.makedirs(assets_dir, exist_ok=True)
    docx_name = f"practich_{hw_id}.docx"
    docx_path = os.path.join(sol_dir, docx_name)

    build_practich_docx(
        out_docx_path=docx_path,
        assets_dir=assets_dir,
        work_number=work_number,
        theme=theme,
        goal=goal,
        tasks=tasks_list,
        conclusion=conclusion,
        student_name=student_name,
    )
    images_count = sum(3 for t in tasks_list if (t.get("code") or "").strip())
    _log_action(username, hw_id, "Отчёт .docx", f"{docx_name} ({len(tasks_list)} разд., {images_count} картинок)")
    return jsonify(
        {
            "ok": True,
            "filename": docx_name,
            "tasks_count": len(tasks_list),
            "images_count": images_count,
        }
    )


@app.route("/api/homeworks/<int:hw_id>/download-docx", methods=["GET"])
def api_download_docx(hw_id: int):
    _, _, username = _get_client_from_session()
    if not username:
        return jsonify({"ok": False, "error": "Требуется авторизация"}), 401

    sol_dir = _safe_user_dir(SOLUTIONS_DIR, username)
    docx_name = f"practich_{hw_id}.docx"
    docx_path = os.path.join(sol_dir, docx_name)
    if not os.path.isfile(docx_path):
        return jsonify({"ok": False, "error": "Отчёт .docx ещё не сгенерирован."}), 404
    return send_file(docx_path, as_attachment=True, download_name=docx_name, max_age=0)


@app.route("/api/homeworks/<int:hw_id>/download-solution", methods=["GET"])
def api_download_solution(hw_id: int):
    _, _, username = _get_client_from_session()
    if not username:
        return jsonify({"ok": False, "error": "Требуется авторизация"}), 401

    with _db() as conn:
        row = conn.execute(
            "SELECT filename, solution_text FROM hw_drafts WHERE username = ? AND hw_id = ?",
            (username, hw_id),
        ).fetchone()
    if not row or not row["solution_text"]:
        return jsonify({"ok": False, "error": "Черновик не найден"}), 404

    sol_dir = _safe_user_dir(SOLUTIONS_DIR, username)
    file_path = os.path.join(sol_dir, os.path.basename(row["filename"]))
    with open(file_path, "w", encoding="utf-8") as f:
        f.write(row["solution_text"])
    return send_file(file_path, as_attachment=True, download_name=os.path.basename(row["filename"]))


@app.route("/api/homeworks/<int:hw_id>/inspect-zip", methods=["POST"])
def api_inspect_zip(hw_id: int):
    """Возвращает список файлов внутри ZIP-архива (загруженного или из Journal)."""
    client, is_demo, username = _get_client_from_session()
    if not username:
        return jsonify({"ok": False, "error": "Требуется авторизация"}), 401

    sol_dir = _safe_user_dir(SOLUTIONS_DIR, username)
    zip_path: str | None = None

    uploaded = request.files.get("file") if request.files else None
    if uploaded and uploaded.filename and uploaded.filename.lower().endswith(".zip"):
        zip_path = os.path.join(sol_dir, f"upload_{hw_id}.zip")
        uploaded.save(zip_path)
    else:
        with _db() as conn:
            row = conn.execute(
                "SELECT local_file, file_url FROM hw_cache WHERE username = ? AND hw_id = ?",
                (username, hw_id),
            ).fetchone()
        if row and row["local_file"] and os.path.isfile(row["local_file"]) and zipfile.is_zipfile(row["local_file"]):
            zip_path = row["local_file"]

    if not zip_path or not os.path.isfile(zip_path) or not zipfile.is_zipfile(zip_path):
        return jsonify({"ok": True, "is_zip": False, "entries": []})

    with zipfile.ZipFile(zip_path, "r") as zf:
        entries = [
            info.filename
            for info in zf.infolist()
            if not info.is_dir() and not info.filename.startswith("__MACOSX/")
        ]
    return jsonify({"ok": True, "is_zip": True, "entries": entries})


@app.route("/api/homeworks/<int:hw_id>/submit", methods=["POST"])
def api_submit_homework(hw_id: int):
    client, is_demo, username = _get_client_from_session()
    if not username:
        return jsonify({"ok": False, "error": "Требуется авторизация"}), 401

    sol_dir = _safe_user_dir(SOLUTIONS_DIR, username)
    answer_text = ""
    submit_mode = "text"
    filename = f"hw_{hw_id}.txt"
    zip_entry = ""
    upload_path: str | None = None

    if request.content_type and "multipart/form-data" in request.content_type:
        answer_text = (request.form.get("answer_text") or "").strip()
        submit_mode = (request.form.get("submit_mode") or "file").strip()
        zip_entry = (request.form.get("zip_entry") or "").strip()
        uploaded_file = request.files.get("file")
        if uploaded_file and uploaded_file.filename:
            filename = os.path.basename(uploaded_file.filename)
            upload_path = os.path.join(sol_dir, filename)
            uploaded_file.save(upload_path)
    else:
        data = request.get_json(silent=True) or {}
        answer_text = (data.get("answer_text") or "").strip()
        submit_mode = (data.get("submit_mode") or "text").strip()
        zip_entry = (data.get("zip_entry") or "").strip()
        filename = os.path.basename((data.get("filename") or f"hw_{hw_id}.txt").strip())

    if submit_mode == "docx":
        docx_name = f"practich_{hw_id}.docx"
        docx_path = os.path.join(sol_dir, docx_name)
        if not os.path.isfile(docx_path):
            return jsonify({"ok": False, "error": "Сначала сгенерируйте отчёт .docx кнопкой «Отчёт .docx (с картинками)»."}), 400
        upload_path = docx_path
        filename = docx_name
        if not answer_text:
            answer_text = "Практическая работа во вложенном файле .docx."
    elif zip_entry:
        zip_source = upload_path if (upload_path and zipfile.is_zipfile(upload_path)) else os.path.join(sol_dir, f"upload_{hw_id}.zip")
        if not os.path.isfile(zip_source) or not zipfile.is_zipfile(zip_source):
            return jsonify({"ok": False, "error": "ZIP-архив для выбора файла не найден."}), 400
        with zipfile.ZipFile(zip_source, "r") as zf:
            if zip_entry not in zf.namelist():
                return jsonify({"ok": False, "error": f"Файл «{zip_entry}» не найден внутри ZIP-архива."}), 400
            extracted_name = os.path.basename(zip_entry) or f"hw_{hw_id}_file"
            extracted_path = os.path.join(sol_dir, extracted_name)
            with open(extracted_path, "wb") as out_f:
                out_f.write(zf.read(zip_entry))
        upload_path = extracted_path
        filename = extracted_name
        submit_mode = "file"
        if not answer_text:
            answer_text = f"Решение во вложенном файле {extracted_name}."
    elif submit_mode == "file" and not upload_path:
        upload_path = os.path.join(sol_dir, filename)
        with open(upload_path, "w", encoding="utf-8") as f:
            f.write(answer_text)
        if not answer_text:
            answer_text = "Решение во вложенном файле."

    if not answer_text and not upload_path:
        return jsonify({"ok": False, "error": "Введите текст решения или прикрепите файл."}), 400

    if is_demo:
        server_res = {"status": "demo_ok", "message": "Отправлено в демо-режиме"}
    else:
        assert client is not None
        try:
            server_res = client.submit_homework(
                hw_id,
                answer_text=answer_text or "Решение во вложенном файле.",
                file_path=upload_path if submit_mode in ("file", "docx") else None,
            )
        except JournalError as err:
            return jsonify({"ok": False, "error": str(err)}), 502

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _db() as conn:
        conn.execute(
            """
            INSERT INTO hw_drafts (username, hw_id, solution_text, filename, submitted, submitted_at, updated_at)
            VALUES (?, ?, ?, ?, 1, ?, ?)
            ON CONFLICT(username, hw_id) DO UPDATE SET
                solution_text = CASE WHEN excluded.solution_text != '' THEN excluded.solution_text ELSE hw_drafts.solution_text END,
                submitted = 1,
                submitted_at = excluded.submitted_at,
                updated_at = excluded.updated_at
            """,
            (username, hw_id, answer_text, filename, now, now),
        )
    _log_action(username, hw_id, "Отправка ДЗ", f"Способ: {submit_mode} ({filename})")
    return jsonify({"ok": True, "server": server_res, "submitted_at": now})


@app.route("/api/history", methods=["GET"])
def api_history():
    _, _, username = _get_client_from_session()
    if not username:
        return jsonify({"ok": False, "error": "Требуется авторизация"}), 401

    with _db() as conn:
        rows = conn.execute(
            "SELECT * FROM activity_log WHERE username = ? ORDER BY id DESC LIMIT 40",
            (username,),
        ).fetchall()
    return jsonify({"ok": True, "items": [dict(r) for r in rows]})


@app.route("/api/debug/raw-homeworks", methods=["GET"])
def api_debug_raw_homeworks():
    """Возвращает сырой ответ Journal API для диагностики полей и пагинации (без токена и пароля)."""
    client, is_demo, username = _get_client_from_session()
    if not username:
        return jsonify({"ok": False, "error": "Сначала войдите в Journal"}), 401
    if is_demo or not client:
        return jsonify({"ok": True, "demo": True, "samples": DEMO_HOMEWORKS})

    from journal_client import BASE_API
    report: dict[str, Any] = {}
    for st in (None, 3, 2, 1, 0, 5):
        key = "no_status" if st is None else f"status_{st}"
        pages_out: list[Any] = []
        for pg in (1, 2):
            params: dict[str, Any] = {"page": pg}
            if st is not None:
                params["status"] = st
            try:
                r = client.session.get(f"{BASE_API}/homework/operations/list", params=params, timeout=15)
                body = r.json() if r.headers.get("content-type", "").startswith("application/json") else r.text[:500]
                pages_out.append({"page": pg, "http_status": r.status_code, "body": body})
            except Exception as exc:
                pages_out.append({"page": pg, "error": str(exc)})
        report[key] = pages_out

    return app.response_class(
        response=app.json.dumps(report, ensure_ascii=False, indent=2),
        status=200,
        mimetype="application/json",
        headers={"Content-Disposition": "attachment; filename=journal_raw_debug.json"},
    )


@app.route("/manifest.json", methods=["GET"])
def pwa_manifest():
    return send_file(os.path.join(BASE_DIR, "static", "manifest.json"), mimetype="application/manifest+json")


@app.route("/sw.js", methods=["GET"])
def pwa_sw():
    resp = send_file(os.path.join(BASE_DIR, "static", "sw.js"), mimetype="application/javascript")
    resp.headers["Service-Worker-Allowed"] = "/"
    return resp


if __name__ == "__main__":
    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "5050"))
    app.run(host=host, port=port, debug=False)
