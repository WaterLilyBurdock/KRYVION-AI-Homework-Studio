import getpass
import os
import sys
from dotenv import load_dotenv

from ai_solver import read_attachment_preview, solve_homework_with_ai
from journal_client import DEFAULT_APP_KEY, JournalClient, JournalError


def extract_field(hw: dict, *keys: str, default: str = "") -> str:
    for k in keys:
        val = hw.get(k)
        if val is not None and str(val).strip():
            return str(val).strip()
    return default


def main() -> None:
    load_dotenv()

    print("=== Journal CLI (Top Academy + AI) ===")
    username = os.getenv("JOURNAL_USERNAME", "").strip() or input("Логин Journal: ").strip()
    password = os.getenv("JOURNAL_PASSWORD", "").strip() or getpass.getpass("Пароль Journal: ")
    app_key = os.getenv("JOURNAL_APP_KEY", DEFAULT_APP_KEY).strip()

    ai_url = os.getenv("AI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions").strip()
    ai_model = os.getenv("AI_MODEL", "gemini-2.5-flash").strip()
    ai_key = os.getenv("AI_API_KEY", "").strip()

    client = JournalClient(app_key=app_key)
    try:
        client.login(username, password)
        print("[OK] Вход выполнен успешно.")
    except JournalError as err:
        print(f"[ОШИБКА ВХОДА] {err}")
        sys.exit(1)

    try:
        homeworks = client.get_homeworks()
    except JournalError as err:
        print(f"[ОШИБКА ЗАГРУЗКИ ДЗ] {err}")
        sys.exit(1)

    if not homeworks:
        print("Домашние задания не найдены.")
        return

    print(f"\nНайдено заданий: {len(homeworks)}\n")
    for idx, hw in enumerate(homeworks, start=1):
        hw_id = hw.get("id", "?")
        subj = extract_field(hw, "name_spec", "subject", "spec_name", default="Предмет")
        theme = extract_field(hw, "theme", "title", "comment", default="Без темы")
        deadline = extract_field(hw, "completion_time", "dead_line", "date", default="—")
        print(f"  [{idx}] #{hw_id} | {subj} | {theme} (срок: {deadline})")

    choice_raw = input("\nВведите номер задания для выполнения (или 0 для выхода): ").strip()
    if not choice_raw.isdigit() or int(choice_raw) == 0:
        return
    idx = int(choice_raw) - 1
    if idx < 0 or idx >= len(homeworks):
        print("Неверный номер задания.")
        return

    hw = homeworks[idx]
    hw_id = int(hw["id"])
    subj = extract_field(hw, "name_spec", "subject", "spec_name", default="Предмет")
    theme = extract_field(hw, "theme", "title", default="Домашнее задание")
    desc = extract_field(hw, "comment", "description", "homework_text", default=theme)
    file_url = extract_field(hw, "file_path", "homework_file", "file")

    print(f"\n--- Задание #{hw_id}: {subj} — {theme} ---")
    print(desc)

    att_path = client.download_file(file_url, "downloads") if file_url else None
    att_text = read_attachment_preview(att_path)
    if att_path:
        print(f"[Файл задания скачан]: {att_path}")

    print("\nГенерирую решение через AI...")
    try:
        solution = solve_homework_with_ai(subj, theme, desc, att_text, ai_url, ai_model, ai_key)
    except Exception as err:
        print(f"[ОШИБКА AI] {err}")
        sys.exit(1)

    os.makedirs("solutions", exist_ok=True)
    sol_path = os.path.join("solutions", f"hw_{hw_id}.txt")
    with open(sol_path, "w", encoding="utf-8") as f:
        f.write(solution)

    print("\n================ ПРЕДЛОЖЕННОЕ РЕШЕНИЕ ================")
    print(solution)
    print("=======================================================")
    print(f"Решение сохранено в: {sol_path}")
    print("Вы можете отредактировать этот файл перед отправкой.")

    confirm = input("\nОтправить решение в Journal? [y = отправить текстом / f = отправить файлом / n = отмена]: ").strip().lower()
    if confirm not in ("y", "f"):
        print("Отправка отменена. Решение осталось локально в папке solutions/.")
        return

    with open(sol_path, "r", encoding="utf-8") as f:
        final_text = f.read()

    try:
        if confirm == "f":
            res = client.submit_homework(hw_id, answer_text="Решение во вложенном файле.", file_path=sol_path)
        else:
            res = client.submit_homework(hw_id, answer_text=final_text)
        print(f"[OK] Домашнее задание #{hw_id} отправлено! Ответ сервера: {res}")
    except JournalError as err:
        print(f"[ОШИБКА ОТПРАВКИ] {err}")
        sys.exit(1)


if __name__ == "__main__":
    main()
