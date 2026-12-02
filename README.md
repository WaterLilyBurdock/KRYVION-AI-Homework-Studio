# Journal CLI — Top Academy + AI

Консольное приложение на Python для работы с `journal.top-academy.ru`:
1. Авторизуется по логину и паролю (`msapi.top-academy.ru/api/v2/auth/login`).
2. Забирает список домашних заданий и скачивает прикреплённые файлы.
3. Генерирует решение с помощью нейросети (Ollama локально, OpenAI, DeepSeek или Groq).
4. **Показывает решение вам на проверку** и сохраняет в `solutions/hw_<id>.txt`.
5. После вашего подтверждения отправляет ответ или файл в Journal.

## Установка и настройка
```powershell
cd "c:\Users\Влад\OneDrive\Desktop\Sites\journal-cli"
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
```

Заполните `.env` (логин/пароль Journal и параметры AI) и запустите:
```powershell
python main.py
```

> Если на аккаунте включена капча или эндпоинт изменился, CLI честно сообщит об ошибке без попыток обхода. При необходимости обновите `JOURNAL_APP_KEY` из DevTools (`Network -> auth/login`).
