# Сборка APK — KRYVION AI Homework Studio

Проект подготовлен к выгрузке в **Android APK** двумя способами (PWA/TWA и Capacitor).

## 1. Запуск бэкенда для мобильного устройства / эмулятора
Сервер по умолчанию слушает `0.0.0.0:5050` (переменная `HOST` и `PORT` в `.env`):
```bash
.venv\Scripts\python.exe app.py
```

## 2. Сборка APK через Capacitor (рекомендуется)
1. Установите Node.js (LTS) и Android Studio (Android SDK).
2. В файле `capacitor.config.json` укажите адрес вашего сервера в `server.url`:
   - Для эмулятора Android Studio: `http://10.0.2.2:5050` (уже задано)
   - Для реального телефона в одной Wi-Fi сети: `http://<IP_вашего_ПК>:5050`
   - Для продакшена: `https://ваш-домен.ru`
3. Создайте пустую папку `www` (для Capacitor CLI) и соберите проект:
```bash
mkdir www
npm install
npx cap add android
npx cap sync android
npx cap open android
```
4. В Android Studio выберите **Build → Build Bundle(s) / APK(s) → Build APK(s)**.

## 3. Быстрая установка как PWA (без Android Studio)
Откройте сайт в Chrome на Android → меню `⋮` → **«Добавить на главный экран»** / **«Установить приложение»**.
Манифест `/manifest.json`, сервис-воркер `/sw.js` и иконки `/static/icon-192.png`, `/static/icon-512.png` уже настроены.
